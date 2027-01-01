import glob
import gzip
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import sys
import threading
import time
import traceback
import urllib.request
import uuid
from datetime import datetime, timezone, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config import (
    ADMIN_ID,
    ADMIN_IDS,
    BOT_TOKEN,
    BOT_USERNAME,
    CHANNEL2,
    CHANNEL_USERNAME,
    DZ,
    GAME_TOPUP_PACKAGES,
    LEADERBOARD_CACHE_SEC,
    MIN_WITHDRAW,
    POINTS_PER_USDT,
    PORT,
    REQUEST_BODY_MAX_BYTES,
    WEBHOOK_SECRET,
)
from db import (
    duo_serialize,
    get_db_health,
    get_or_clean_duo,
    load_all_users,
    load_settings,
    load_withdraws,
    save_user,
    supa_on,
    user_lock,
)
from routes_admin import handle_admin_post, handle_webhook
from routes_core import handle_core_post
from routes_trade import handle_trade_post
from services import (
    achievements,
    admin_stats,
    badges_info,
    box_info,
    challenge_info,
    display_user,
    get_user,
    idem_get,
    idem_set,
    is_admin_uid,
    is_weekend,
    league_info,
    level_info,
    live_events,
    next_checkin,
    norm_username,
    normalize,
    rank_info,
    rate_allow,
    spin_info,
    surprise_info,
    themes_info,
    title_of,
    today_str,
    upgrade_costs,
    user_withdraws,
    verify,
)


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


_LEADER_CACHE_LOCK = threading.Lock()
_LEADER_CACHE = {}


def _body_hash(raw_bytes: bytes) -> str:
    return hashlib.sha256(raw_bytes or b"{}").hexdigest()[:16]


def _idem_scope_key(uid, path: str, idem_key: str, body_digest: str = "") -> str:
    return f"{uid}:{path}:{idem_key}:{body_digest}" if body_digest else f"{uid}:{path}:{idem_key}"


def _build_friends(users: dict, uid: str):
    return [
        {"name": display_user(x, str(x.get("user_id") or "")), "balance": int(x.get("balance") or 0)}
        for x in users.values()
        if str(x.get("referredBy") or "") == uid
    ][:30]


def _optional_config(name: str, default):
    import config as cfg
    return getattr(cfg, name, default)


def _today_earned_from_ledger(u: dict, t_str: str) -> int:
    """
    ✅ جديد: حساب أرباح اليوم فقط من السجل (ledger).
    يُفلتر حسب التاريخ (بتوقيت الجزائر DZ).
    """
    total = 0
    for x in (u.get("ledger") or []):
        amt = int(x.get("amount") or 0)
        if amt <= 0:
            continue
        try:
            ts = int(x.get("at") or 0)
            if ts <= 0:
                continue
            day = datetime.fromtimestamp(ts, tz=DZ).strftime("%Y-%m-%d")
            if day == t_str:
                total += amt
        except Exception:
            continue
    return total


def handle_post_route(h, path, body, tg, users, u, idem_key=""):
    uid = str(tg["id"])

    if path == "/api/session":
        now_ts = int(time.time())
        changed = False
        if body.get("device"):
            dev = str(body["device"])[:64]
            if u.get("device") != dev:
                u["device"] = dev
                changed = True
        if now_ts - int(u.get("lastSeen") or 0) >= 15:
            u["lastSeen"] = now_ts
            changed = True
        if changed:
            save_user(u, users)

        ws = load_withdraws()
        is_admin = is_admin_uid(uid)
        settings = load_settings()
        online_count = sum(1 for x in users.values() if now_ts - int(x.get("lastSeen") or 0) < 3600)
        box_meta = box_info(u)
        spin_meta = spin_info(u)
        t_str = today_str()
        # ✅ الإصلاح الحرِج: نحسب أرباح اليوم فقط (وليس كل التاريخ)
        today_earn = _today_earned_from_ledger(u, t_str)

        tournament = sorted(
            [
                {"name": display_user(x, str(x.get("user_id") or "")), "profit": int(x.get("weekTradeProfit") or 0)}
                for x in users.values()
                if int(x.get("weekTradeProfit") or 0) > 0
            ],
            key=lambda z: -z["profit"],
        )[:5]

        payload = {
            "ok": True,
            "requestId": getattr(h, "req_id", ""),
            "serverTime": now_ts,
            "friends": _build_friends(users, uid),
            "user": u,
            "balance": int(u.get("balance") or 0),
            "botUsername": BOT_USERNAME,
            "channel": CHANNEL_USERNAME,
            "minWithdraw": MIN_WITHDRAW,
            "pointsPerUsdt": POINTS_PER_USDT,
            "dzdPerUsdt": _optional_config("DZD_PER_USDT", 240),
            "fastWithdrawFeeRate": _optional_config("FAST_WITHDRAW_FEE_RATE", 0.02),
            "dailyAdLimit": _optional_config("DAILY_AD_LIMIT", 20),
            "adBlockId": str(_optional_config("ADSGRAM_BLOCK_ID", "65466")),
            "gameCatalog": GAME_TOPUP_PACKAGES,
            "gameTopupCatalog": GAME_TOPUP_PACKAGES,
            "nextCheckinReward": next_checkin(u),
            "spin": spin_meta,
            "mysteryBox": box_meta,
            "dailyChallenge": challenge_info(u),
            "progressHints": {
                "remainingToBox": max(0, 100 - int(box_meta.get("dailyTaps") or 0)),
                # ✅ نستخدم today_earn من السجل (المُفلتر بالتاريخ) بدلاً من earnedToday
                "remainingToGoal": max(0, 500 - today_earn),
                "remainingToMilestone": max(0, 5 - int(spin_meta.get("milestoneProgress") or 0)),
            },
            "rank": rank_info(int(u.get("balance") or 0)),
            "achievements": achievements(u),
            "upgradeCosts": upgrade_costs(u),
            "level": level_info(u),
            "league": league_info(u),
            "badges": badges_info(u),
            "themes": themes_info(u),
            "events": live_events(users),
            "online": online_count,
            "isAdmin": is_admin,
            "admin": admin_stats(users) if is_admin else None,
            "ledger": (u.get("ledger") or [])[:20],
            "tournament": tournament,
            "winsToday": int(u.get("winsToday") or 0) if u.get("winsDate") == t_str else 0,
            "title": title_of(u),
            "surprise": surprise_info(u),
            "weekend": is_weekend(),
            "channel2": CHANNEL2,
            "announcement": settings.get("announcement", ""),
            "maintenance": bool(settings.get("maintenance")),
            "publicWithdraws": [
                {
                    "name": str(w.get("user_name") or w.get("name") or "لاعب")[:3] + "***",
                    "amount": w.get("amount"),
                    "status": w.get("status") or "قيد المراجعة",
                }
                for w in ws[:5]
            ],
            "withdraws": user_withdraws(ws, uid),
        }
        h.send_json(200, payload)
        return True

    if handle_core_post(h, path, body, tg, users, u, idem_key):
        return True
    if handle_trade_post(h, path, body, tg, users, u, idem_key):
        return True
    if handle_admin_post(h, path, body, tg, users, u, idem_key):
        return True
    return False


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    req_id = ""
    _idem_cache_key = ""

    def log_message(self, *a):
        pass

    def _reset_request_ctx(self):
        # ✅ تنقية X-Request-Id لمنع log injection
        incoming = (self.headers.get("X-Request-Id") or "").strip()
        # نسمح فقط بأحرف آمنة (alphanum + -_)
        sanitized = "".join(c for c in incoming if c.isalnum() or c in "-_")[:40]
        self.req_id = sanitized if sanitized else uuid.uuid4().hex[:12]
        self._idem_cache_key = ""
        return self.req_id

    def _ensure_req_id(self):
        if not self.req_id:
            return self._reset_request_ctx()
        return self.req_id

    def _read_body_safely(self, max_bytes):
        """
        ✅ جديد: قراءة الجسم بأمان مع رفض 413 عند تجاوز الحد.
        ترجع: (raw_bytes, None) عند النجاح، أو (None, error_code) عند الفشل.
        """
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except Exception:
            length = 0
        if length < 0:
            return None, "invalid_content_length"
        if length > max_bytes:
            return None, "payload_too_large"
        raw = self.rfile.read(length) if length else b""
        return raw, None

    def send_json(self, code, payload):
        req_id = self._ensure_req_id()
        if isinstance(payload, dict) and "requestId" not in payload and code >= 400:
            payload = {**payload, "requestId": req_id}
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("X-Request-Id", req_id)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", "no-store")
            if len(raw) > 1024 and "gzip" in (self.headers.get("Accept-Encoding") or ""):
                raw = gzip.compress(raw, 6)
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Vary", "Accept-Encoding")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def _send_bytes(self, code, content_type, raw: bytes, cache_control="no-cache"):
        req_id = self._ensure_req_id()
        try:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("X-Request-Id", req_id)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", cache_control)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def do_GET(self):
        self._reset_request_ctx()
        path = self.path.split("?", 1)[0]

        if path == "/healthz":
            # ✅ الإصلاح: نعرض حالة DB الحقيقية
            db_health = {}
            try:
                db_health = get_db_health()
            except Exception:
                pass
            self.send_json(200, {
                "ok": True,
                "service": "diga",
                "ts": int(time.time()),
                "db": db_health,
            })
            return

        if path == "/api/duo/status":
            tg = verify(self.headers.get("X-Telegram-Init-Data", ""))
            if not tg:
                self.send_json(401, {"ok": False, "error": "unauthorized"})
                return
            # ✅ الإصلاح: نستخدم user_lock
            with user_lock(tg["id"]):
                ch = get_or_clean_duo(tg["id"])
                payload = {"ok": True, **duo_serialize(tg["id"], ch)}
            self.send_json(200, payload)
            return

        if path == "/landing":
            html = (
                "<!doctype html><html lang=ar dir=rtl><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
                "<title>DiGa Coin</title><body style='margin:0;background:#05050c;color:#fff;font-family:system-ui;text-align:center;padding:48px 20px'>"
                "<h1 style='font-size:44px'>◈ DiGa Coin</h1><p style='color:#b8b8c8;font-size:18px'>تداول بالنقاط، شاهد إعلانات، واسحب USDT من 250,000 نقطة</p>"
                f"<a href='https://t.me/{BOT_USERNAME}' style='display:inline-block;margin-top:24px;background:linear-gradient(135deg,#7c3aed,#06b6d4);color:#fff;padding:16px 34px;border-radius:18px;font-weight:900;text-decoration:none;font-size:18px'>افتح البوت في تيليغرام</a></body></html>"
            )
            self._send_bytes(200, "text/html; charset=utf-8", html.encode("utf-8"), "public, max-age=300")
            return

        if path in ("/", "/index.html"):
            here = os.path.dirname(os.path.abspath(__file__))
            cands = [os.path.join(here, n) for n in ("index.html", "diga_index_2127.html")] + sorted(
                glob.glob(os.path.join(here, "*.html"))
            )
            p = next((c for c in cands if os.path.exists(c)), "")
            if p:
                with open(p, "rb") as f:
                    raw = f.read()
                self._send_bytes(200, "text/html; charset=utf-8", raw, "no-cache")
            else:
                self.send_json(404, {"ok": False, "error": "index_not_found"})
            return

        if path == "/api/leaderboard":
            weekly = "type=weekly" in self.path
            cache_key = "weekly" if weekly else "all"
            now_m = time.monotonic()
            with _LEADER_CACHE_LOCK:
                cached = _LEADER_CACHE.get(cache_key)
                if cached and cached[0] > now_m:
                    self.send_json(200, cached[1])
                    return

            users = dict(load_all_users())
            normed = [normalize(dict(x)) for x in users.values()]

            def score(x):
                return int(x.get("balance") or 0) - int(x.get("weekStartBalance") or 0) if weekly else int(x.get("balance") or 0)

            ranked = sorted(normed, key=score, reverse=True)[:25]
            payload = {
                "ok": True,
                "weekly": weekly,
                "leaderboard": [
                    {
                        "name": display_user(u, str(u.get("user_id") or "")),
                        "username": norm_username(u.get("username")),
                        "balance": score(u),
                        "rank": rank_info(int(u.get("balance") or 0))["name"],
                        "league": league_info(u),
                        "badges": badges_info(u),
                        "level": level_info(u)["level"],
                    }
                    for u in ranked
                ],
            }
            ttl = max(5, int(LEADERBOARD_CACHE_SEC or 15))
            with _LEADER_CACHE_LOCK:
                _LEADER_CACHE[cache_key] = (now_m + ttl, payload)
            self.send_json(200, payload)
            return

        self.send_json(404, {"ok": False, "error": "not_found"})

    def do_POST(self):
        self._reset_request_ctx()
        path = self.path.split("?", 1)[0]

        if path == "/api/telegram-webhook":
            # ✅ الإصلاح: نتحقق من WEBHOOK_SECRET قبل معالجة الـ webhook
            if WEBHOOK_SECRET:
                incoming_secret = self.headers.get("X-Telegram-Bot-Api-Secret-Token") or ""
                if not hmac.compare_digest(incoming_secret, WEBHOOK_SECRET):
                    self.send_json(403, {"ok": False, "error": "forbidden"})
                    return
            raw_body, err = self._read_body_safely(2 * 1024 * 1024)
            if err:
                self.send_json(413, {"ok": False, "error": err})
                return
            handle_webhook(self, self.headers, raw_body)
            return

        tg = verify(self.headers.get("X-Telegram-Init-Data", ""))
        if not tg:
            self.send_json(401, {"ok": False, "error": "unauthorized"})
            return

        if not rate_allow(tg["id"], path):
            self.send_json(429, {"ok": False, "error": "rate_limited", "message": "⏳ تمهل قليلاً، حاول بعد ثوانٍ"})
            return

        # ✅ الإصلاح: نرفض 413 إذا تجاوز الحد بدلاً من القراءة المبتورة
        raw_body, err = self._read_body_safely(REQUEST_BODY_MAX_BYTES)
        if err:
            if err == "payload_too_large":
                self.send_json(413, {"ok": False, "error": "payload_too_large", "message": "الطلب كبير جداً"})
            else:
                self.send_json(400, {"ok": False, "error": err})
            return
        digest = _body_hash(raw_body)

        idem_key = str(self.headers.get("X-Idempotency-Key") or "").strip()[:80]
        scoped_idem = ""
        if idem_key:
            scoped_idem = _idem_scope_key(tg["id"], path, idem_key, digest)
            cached = idem_get(scoped_idem)
            if cached is None:
                cached = idem_get(_idem_scope_key(tg["id"], path, idem_key))
            if cached is not None:
                self.send_json(200, cached)
                return
        self._idem_cache_key = scoped_idem

        try:
            body = json.loads(raw_body.decode("utf-8") or "{}") if raw_body else {}
        except Exception:
            body = {}
        if not isinstance(body, dict):
            body = {}

        try:
            with user_lock(tg["id"]):
                users = load_all_users()
                u = get_user(users, tg["id"], tg["name"], username=tg.get("username") or "")
                if tg.get("username") and u.get("username") != tg.get("username"):
                    u["username"] = tg.get("username")
                    save_user(u, users)
                st = load_settings()
                if u.get("banned") and not is_admin_uid(tg["id"]):
                    self.send_json(200, {"ok": False, "error": "banned", "message": "🚫 الحساب محظور"})
                    return
                if st.get("maintenance") and not is_admin_uid(tg["id"]) and path not in ("/api/session",):
                    self.send_json(200, {"ok": False, "error": "maintenance", "message": "🛠️ صيانة قصيرة، ارجع بعد قليل"})
                    return

                if handle_post_route(self, path, body, tg, users, u, idem_key):
                    return
                self.send_json(404, {"ok": False, "error": "not_found"})
        except Exception as exc:
            # ✅ الإصلاح: نطبع traceback كامل للتشخيص
            print(f"[DiGa][ERR] req={self.req_id} path={path} uid={tg['id']} err={type(exc).__name__}: {exc}")
            traceback.print_exc()
            self.send_json(500, {"ok": False, "error": "internal_error", "message": "حدث خطأ غير متوقع، حاول مرة أخرى"})

    def send_and_cache(self, idem_key, uid, payload):
        if idem_key:
            key = self._idem_cache_key or f"{uid}:{idem_key}"
            idem_set(key, payload)
        self.send_json(200, payload)

    def reply(self, u, users, extra=None, save=True, idem_key=""):
        if save:
            save_user(u, users)
        p = {
            "ok": True,
            "requestId": self._ensure_req_id(),
            "user": u,
            "balance": int(u.get("balance") or 0),
            "rank": rank_info(int(u.get("balance") or 0)),
            "spin": spin_info(u),
            "mysteryBox": box_info(u),
            "dailyChallenge": challenge_info(u),
            "achievements": achievements(u),
            "upgradeCosts": upgrade_costs(u),
            "nextCheckinReward": next_checkin(u),
            "level": level_info(u),
            "league": league_info(u),
            "badges": badges_info(u),
            "themes": themes_info(u),
            "friends": _build_friends(users, str(u.get("user_id") or "")),
        }
        if extra:
            p.update(extra)
        self.send_and_cache(idem_key, u.get("user_id"), p)

    def fail(self, u, error, extra=None):
        p = {
            "ok": False,
            "error": error,
            "requestId": self._ensure_req_id(),
            "user": u,
            "balance": int(u.get("balance") or 0),
            "spin": spin_info(u),
            "mysteryBox": box_info(u),
            "dailyChallenge": challenge_info(u),
            "achievements": achievements(u),
            "upgradeCosts": upgrade_costs(u),
        }
        if extra:
            p.update(extra)
        self.send_json(200, p)


def setup_webhook():
    base = (os.environ.get("RENDER_EXTERNAL_URL") or os.environ.get("WEBHOOK_URL") or "").strip().rstrip("/")
    if not BOT_TOKEN or not base:
        return
    try:
        # ✅ ملاحظة: pre_checkout_query للتحقق قبل الدفع، message لاستقبال successful_payment
        # إذا كانت المدفوعات عبر Stars لا تُعالج، راجع handle_webhook في routes_admin.py
        payload = {
            "url": base + "/api/telegram-webhook",
            "allowed_updates": ["message", "pre_checkout_query"],
        }
        if WEBHOOK_SECRET:
            payload["secret_token"] = WEBHOOK_SECRET
        data = json.dumps(payload).encode("utf-8")
        urllib.request.urlopen(
            urllib.request.Request(
                f"https://api.telegram.org/bot{BOT_TOKEN}/setWebhook",
                data=data,
                headers={"Content-Type": "application/json"},
            ),
            timeout=10,
        )
    except Exception as exc:
        print(f"[DiGa][WEBHOOK] setup failed: {type(exc).__name__}: {exc}")


if __name__ == "__main__":
    admins_count = len(ADMIN_IDS) or (1 if ADMIN_ID else 0)
    print(f"[DiGa] port={PORT} supabase={'ON' if supa_on() else 'OFF'} admins={admins_count}")
    if not WEBHOOK_SECRET:
        print("[DiGa][WARN] WEBHOOK_SECRET غير مضبوط! أي شخص يمكنه إرسال webhook مزيف.")
    threading.Thread(target=setup_webhook, daemon=True).start()
    ReusableThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
