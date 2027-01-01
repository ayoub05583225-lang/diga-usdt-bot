Import gzip
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
import sys
import threading
import time
import traceback
import urllib.request
import uuid
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config as cfg
from config import (
    ADMIN_ID, ADMIN_IDS, BOT_TOKEN, BOT_USERNAME, CHANNEL2,
    CHANNEL_USERNAME, DZ, GAME_TOPUP_PACKAGES, LEADERBOARD_CACHE_SEC,
    MIN_WITHDRAW, POINTS_PER_USDT, PORT, REQUEST_BODY_MAX_BYTES,
    WEBHOOK_SECRET,
)
from db import (
    duo_serialize, get_or_clean_duo, load_all_users,
    load_settings, load_withdraws, save_user, supa_on, user_lock,
)
from routes_admin import handle_admin_post, handle_webhook
from routes_core import handle_core_post
from routes_trade import handle_trade_post
from services import (
    achievements, admin_stats, badges_info, box_info, challenge_info,
    display_user, get_user, idem_get, idem_set, is_admin_uid, is_weekend,
    league_info, level_info, live_events, next_checkin,
    rank_info, rate_allow, spin_info, surprise_info,
    themes_info, title_of, today_str, upgrade_costs, user_withdraws,
    verify,
)


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True
    request_queue_size = 128


_LEADER_CACHE_LOCK = threading.Lock()
_LEADER_CACHE = {}
_INDEX_CACHE = {"path": "", "mtime": 0.0, "raw": b""}
_INDEX_LOCK = threading.Lock()
_STATS_CACHE = {"at": 0.0, "online": 0, "tournament": []}
_STATS_LOCK = threading.Lock()
_SQUADS_LOCK = threading.Lock()
_SQUADS = {}


def _safe_int(val, default=0):
    try:
        return int(val)
    except Exception:
        return default


def _body_hash(raw_bytes):
    return hashlib.sha256(raw_bytes or b"{}").hexdigest()[:16]


def _public_user(u):
    if not isinstance(u, dict):
        return {}
    return {k: v for k, v in u.items() if k not in ("device", "withdraws")}


def _build_friends(users, uid):
    return [
        {"name": display_user(x, str(x.get("user_id") or "")),
         "balance": _safe_int(x.get("balance"))}
        for x in users.values()
        if isinstance(x, dict) and str(x.get("referredBy") or "") == uid
    ][:30]


def _today_earned_from_ledger(u, t_str):
    total = 0
    for x in (u.get("ledger") or []):
        if not isinstance(x, dict):
            continue
        amt = _safe_int(x.get("amount"))
        ts = _safe_int(x.get("at"))
        if amt <= 0 or ts <= 0:
            continue
        try:
            if datetime.fromtimestamp(ts, tz=DZ).strftime("%Y-%m-%d") == t_str:
                total += amt
        except Exception:
            continue
    return total


def _global_stats(users, now_ts):
    with _STATS_LOCK:
        if now_ts - _STATS_CACHE["at"] < 15:
            return _STATS_CACHE["online"], list(_STATS_CACHE["tournament"])
    online = sum(
        1 for x in users.values()
        if isinstance(x, dict) and now_ts - _safe_int(x.get("lastSeen")) < 3600
    )
    tournament = sorted(
        ({"name": display_user(x, str(x.get("user_id") or "")),
          "profit": _safe_int(x.get("weekTradeProfit"))}
         for x in users.values()
         if isinstance(x, dict) and _safe_int(x.get("weekTradeProfit")) > 0),
        key=lambda z: -z["profit"],
    )[:5]
    with _STATS_LOCK:
        _STATS_CACHE.update(at=now_ts, online=online, tournament=tournament)
    return online, list(tournament)


def _flash_drop_info(now_ts):
    window_sec = 900
    period_sec = 3600
    rem = period_sec - (now_ts % period_sec)
    active = (now_ts % period_sec) < window_sec
    slot = now_ts // period_sec
    return {
        "active": active,
        "remainingSec": rem if active else (period_sec - window_sec + rem),
        "reward": 120 + (slot % 3) * 30,
        "slot": slot,
    }


def _season_info(u):
    xp = max(0, _safe_int(u.get("seasonXp")) + _safe_int(u.get("totalAdsWatched")) * 25)
    level = (xp // 500) + 1
    need = 500
    prog = xp % need
    claimed_lvl = _safe_int(u.get("seasonClaimedLevel"))
    return {
        "level": level,
        "xp": prog,
        "xpNeed": need,
        "canClaim": level > claimed_lvl,
        "reward": 150 * level,
    }


def _vault_info(u, now_ts):
    v = u.get("vault") if isinstance(u.get("vault"), dict) else {}
    amt = _safe_int(v.get("amount"))
    unlock_at = _safe_int(v.get("unlockAt"))
    if amt <= 0:
        return {"locked": False, "amount": 0, "ready": False, "remainingSec": 0}
    rem = max(0, unlock_at - now_ts)
    return {
        "locked": True,
        "amount": amt,
        "ready": rem == 0,
        "remainingSec": rem,
        "reward": int(amt * 0.08),
    }


def _squad_info(uid, users):
    uid_s = str(uid)
    with _SQUADS_LOCK:
        for code, sq in _SQUADS.items():
            if uid_s in sq["members"]:
                pts = sum(
                    _safe_int(users.get(m, {}).get("balance")) // 1000
                    for m in sq["members"]
                )
                return {
                    "code": code,
                    "points": pts,
                    "members": [
                        display_user(users.get(m, {}), m) for m in sq["members"]
                    ],
                }
    return None


def _add_ledger(u, reason, amount, now_ts):
    ledger = list(u.get("ledger") or [])
    ledger.insert(0, {"reason": reason, "amount": int(amount), "at": now_ts})
    u["ledger"] = ledger[:40]


def _session_payload(h, uid, users, u):
    now_ts = int(time.time())
    if now_ts - _safe_int(u.get("lastSeen")) >= 60:
        u["lastSeen"] = now_ts
        save_user(u, users, sync=False)
    ws = load_withdraws()
    is_admin = is_admin_uid(uid)
    settings = load_settings()
    box_meta = box_info(u)
    spin_meta = spin_info(u)
    t_str = today_str()
    today_earn = _today_earned_from_ledger(u, t_str)
    online_count, tournament = _global_stats(users, now_ts)
    bal = _safe_int(u.get("balance"))
    return {
        "ok": True,
        "requestId": getattr(h, "req_id", ""),
        "serverTime": now_ts,
        "friends": _build_friends(users, uid),
        "user": _public_user(u),
        "balance": bal,
        "botUsername": BOT_USERNAME,
        "channel": CHANNEL_USERNAME,
        "minWithdraw": MIN_WITHDRAW,
        "pointsPerUsdt": POINTS_PER_USDT,
        "dzdPerUsdt": getattr(cfg, "DZD_PER_USDT", 240),
        "fastWithdrawFeeRate": getattr(cfg, "FAST_WITHDRAW_FEE_RATE", 0.02),
        "dailyAdLimit": getattr(cfg, "DAILY_AD_LIMIT", 20),
        "adBlockId": str(getattr(cfg, "ADSGRAM_BLOCK_ID", "65466")),
        "adIntervalSec": int(getattr(cfg, "AD_INTERVAL_SEC", 180)),
        "gameCatalog": GAME_TOPUP_PACKAGES,
        "gameTopupCatalog": GAME_TOPUP_PACKAGES,
        "nextCheckinReward": next_checkin(u),
        "spin": spin_meta,
        "mysteryBox": box_meta,
        "dailyChallenge": challenge_info(u),
        "flashDrop": _flash_drop_info(now_ts),
        "season": _season_info(u),
        "vault": _vault_info(u, now_ts),
        "squad": _squad_info(uid, users),
        "riskCard": {"claimedDate": u.get("riskCardDate") or ""},
        "bestMoments": {
            "bestTradeProfit": _safe_int(u.get("bestTradeProfit")),
            "bestBurstStreak": _safe_int(u.get("dailyBurstStreak")),
            "fastestStage": _safe_int(u.get("currentStage"), 1),
        },
        "progressHints": {
            "remainingToBox": max(0, 100 - _safe_int(box_meta.get("dailyTaps"))),
            "remainingToGoal": max(0, 500 - today_earn),
            "remainingToMilestone": max(
                0, 5 - _safe_int(spin_meta.get("milestoneProgress"))),
        },
        "rank": rank_info(bal),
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
        "winsToday": _safe_int(u.get("winsToday"))
        if u.get("winsDate") == t_str else 0,
        "title": title_of(u),
        "surprise": surprise_info(u),
        "weekend": is_weekend(),
        "channel2": settings.get("partnerChannel") or CHANNEL2,
        "announcement": settings.get("announcement", ""),
        "maintenance": bool(settings.get("maintenance")),
        "publicWithdraws": [
            {"name": str(w.get("user_name") or w.get("name") or "لاعب")[:3] + "***",
             "amount": w.get("amount"),
             "status": w.get("status") or "قيد المراجعة"}
            for w in ws[:5] if isinstance(w, dict)
        ],
        "withdraws": user_withdraws(ws, uid),
    }


def _handle_gamification_post(h, path, body, tg, users, u, idem_key=""):
    now_ts = int(time.time())
    uid_s = str(tg["id"])
    t_str = today_str()

    if path == "/api/flash-drop/claim":
        fd = _flash_drop_info(now_ts)
        if not fd["active"]:
            h.fail(u, "not_ready", {"message": "ساعة الذروة غير مفعلة الآن"})
            return True
        if _safe_int(u.get("lastFlashSlot")) == fd["slot"]:
            h.fail(u, "already_claimed", {"message": "تم اقتناص هذه الجولة مسبقاً"})
            return True
        u["lastFlashSlot"] = fd["slot"]
        u["balance"] = _safe_int(u.get("balance")) + fd["reward"]
        _add_ledger(u, "ساعة الذروة", fd["reward"], now_ts)
        h.reply(u, users, {"reward": fd["reward"], "flashDrop": fd,
                            "message": f"⚡ اقتنصت +{fd['reward']} نقطة!"},
                idem_key=idem_key)
        return True

    if path == "/api/season/claim":
        sn = _season_info(u)
        if not sn["canClaim"]:
            h.fail(u, "not_ready", {"message": "لا توجد مكافأة موسم جاهزة"})
            return True
        u["seasonClaimedLevel"] = sn["level"]
        u["balance"] = _safe_int(u.get("balance")) + sn["reward"]
        _add_ledger(u, f"موسم مستوى {sn['level']}", sn["reward"], now_ts)
        h.reply(u, users, {"reward": sn["reward"], "season": _season_info(u),
                            "message": f"🏅 استلمت +{sn['reward']} نقطة!"},
                idem_key=idem_key)
        return True

    if path == "/api/vault/lock":
        amt = _safe_int(body.get("amount"))
        if amt < 100 or amt > _safe_int(u.get("balance")):
            h.fail(u, "invalid_amount_or_balance",
                   {"message": "أدخل مبلغاً صالحاً (الحد الأدنى 100)"})
            return True
        v = _vault_info(u, now_ts)
        if v["locked"]:
            h.fail(u, "already", {"message": "الخزنة مقفلة بالفعل"})
            return True
        u["balance"] = _safe_int(u.get("balance")) - amt
        u["vault"] = {"amount": amt, "unlockAt": now_ts + 86400}
        _add_ledger(u, "رهن الخزنة 24س", -amt, now_ts)
        h.reply(u, users, {"vault": _vault_info(u, now_ts),
                            "message": f"🏦 تم رهن {amt} نقطة لـ 24 ساعة"},
                idem_key=idem_key)
        return True

    if path == "/api/vault/claim":
        v = _vault_info(u, now_ts)
        if not v["locked"] or not v["ready"]:
            h.fail(u, "not_ready", {"message": "الخزنة لم تكتمل بعد"})
            return True
        total = v["amount"] + v["reward"]
        u["balance"] = _safe_int(u.get("balance")) + total
        u["vault"] = {}
        _add_ledger(u, "فك الخزنة + فائدة", total, now_ts)
        h.reply(u, users, {"vault": _vault_info(u, now_ts),
                            "message": f"🏦 استلمت {total} نقطة!"},
                idem_key=idem_key)
        return True

    if path == "/api/boost/buy":
        btype = str(body.get("type") or "")
        if btype == "trade_2x_10m":
            cost = 300
            if _safe_int(u.get("balance")) < cost:
                h.fail(u, "insufficient_balance")
                return True
            u["balance"] = _safe_int(u.get("balance")) - cost
            u["tradeBoostUntil"] = now_ts + 600
            _add_ledger(u, "مضاعف تداول 10د", -cost, now_ts)
            h.reply(u, users, {"message": "📈 تم تفعيل مضاعف التداول لـ 10 دقائق"},
                    idem_key=idem_key)
            return True
        if btype == "fee_waiver_1":
            cost = 500
            if _safe_int(u.get("balance")) < cost:
                h.fail(u, "insufficient_balance")
                return True
            u["balance"] = _safe_int(u.get("balance")) - cost
            u["feeWaiverCredits"] = _safe_int(u.get("feeWaiverCredits")) + 1
            _add_ledger(u, "إلغاء عمولة سحب", -cost, now_ts)
            h.reply(u, users, {"message": "🎟️ حصلت على تذكرة إلغاء عمولة واحدة"},
                    idem_key=idem_key)
            return True
        h.fail(u, "not_available")
        return True

    if path in ("/api/squad/create", "/api/squad/join"):
        raw_code = "".join(
            c for c in str(body.get("code") or "").upper()
            if c.isalnum() or c in "-_")[:16]
        with _SQUADS_LOCK:
            if path == "/api/squad/create":
                code = raw_code or f"SQ{uuid.uuid4().hex[:6].upper()}"
                if code in _SQUADS:
                    h.fail(u, "already", {"message": "الكود مستخدم بالفعل"})
                    return True
                for sq in _SQUADS.values():
                    sq["members"].discard(uid_s)
                _SQUADS[code] = {"members": {uid_s}}
                msg = f"🛡️ تم إنشاء الفريق {code}"
            else:
                if not raw_code or raw_code not in _SQUADS:
                    h.fail(u, "not_available", {"message": "الفريق غير موجود"})
                    return True
                sq = _SQUADS[raw_code]
                if len(sq["members"]) >= 5 and uid_s not in sq["members"]:
                    h.fail(u, "not_available", {"message": "الفريق مكتمل (5 أعضاء)"})
                    return True
                for other in _SQUADS.values():
                    other["members"].discard(uid_s)
                sq["members"].add(uid_s)
                msg = f"🛡️ انضممت للفريق {raw_code}"
        h.reply(u, users, {"squad": _squad_info(uid_s, users), "message": msg},
                idem_key=idem_key)
        return True

    if path == "/api/risk-card/claim":
        if u.get("riskCardDate") == t_str:
            h.fail(u, "already_claimed")
            return True
        mode = "high" if body.get("mode") == "high" else "safe"
        if mode == "safe":
            reward = 75
        else:
            reward = 220 if (now_ts % 2 == 0) else 15
        u["riskCardDate"] = t_str
        u["balance"] = _safe_int(u.get("balance")) + reward
        _add_ledger(u, f"بطاقة مخاطر ({mode})", reward, now_ts)
        h.reply(u, users, {
            "reward": reward,
            "riskCard": {"claimedDate": t_str},
            "message": f"🎲 نتيجة البطاقة: +{reward} نقطة",
        }, idem_key=idem_key)
        return True

    if path == "/api/coop/join":
        code = "".join(
            c for c in str(body.get("code") or "").upper()
            if c.isalnum() or c in "-_")[:16]
        if len(code) < 3:
            h.fail(u, "not_available", {"message": "أدخل كوداً صالحاً"})
            return True
        used = list(u.get("coopCodes") or [])
        if code in used:
            h.fail(u, "already_claimed", {"message": "استخدمت هذا الكود مسبقاً"})
            return True
        used.append(code)
        u["coopCodes"] = used[-30:]
        reward = 60
        u["balance"] = _safe_int(u.get("balance")) + reward
        _add_ledger(u, f"مهمة تعاونية {code}", reward, now_ts)
        h.reply(u, users, {"reward": reward,
                            "message": f"🤝 تم تفعيل الكود +{reward} نقطة"},
                idem_key=idem_key)
        return True

    return False


def handle_post_route(h, path, body, tg, users, u, idem_key=""):
    if path == "/api/session":
        dev = str(body.get("device") or "")[:64]
        if dev and u.get("device") != dev:
            u["device"] = dev
            save_user(u, users, sync=False)
        h.send_json(200, _session_payload(h, str(tg["id"]), users, u))
        return True
    if _handle_gamification_post(h, path, body, tg, users, u, idem_key):
        return True
    if handle_core_post(h, path, body, tg, users, u, idem_key):
        return True
    if handle_trade_post(h, path, body, tg, users, u, idem_key):
        return True
    if handle_admin_post(h, path, body, tg, users, u, idem_key):
        return True
    return False


def _index_bytes():
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        os.path.join(here, "index.html"),
        os.path.join(here, "diga_index_2127.html"),
        os.path.join(here, "static", "index.html"),
        os.path.join(here, "public", "index.html"),
    ]
    for p in candidates:
        if not os.path.exists(p):
            continue
        mtime = os.path.getmtime(p)
        with _INDEX_LOCK:
            if _INDEX_CACHE["path"] == p and _INDEX_CACHE["mtime"] == mtime:
                return _INDEX_CACHE["raw"]
            with open(p, "rb") as f:
                raw = f.read()
            _INDEX_CACHE.update(path=p, mtime=mtime, raw=raw)
            return raw
    return None


def _resolve_static_file(req_path):
    here = os.path.realpath(os.path.dirname(os.path.abspath(__file__)))
    rel = req_path.lstrip("/")
    if not rel:
        return None, None

    for folder in ("static", "public"):
        base = os.path.realpath(os.path.join(here, folder))
        candidate = os.path.realpath(os.path.join(base, rel))
        if candidate.startswith(base + os.sep) and os.path.isfile(candidate):
            ctype, _ = mimetypes.guess_type(candidate)
            return candidate, (ctype or "application/octet-stream")

    allowed_root = {"style.css", "app.js"}
    if rel in allowed_root:
        candidate = os.path.realpath(os.path.join(here, rel))
        if os.path.isfile(candidate):
            ctype = (
                "text/css; charset=utf-8"
                if rel.endswith(".css")
                else "application/javascript; charset=utf-8"
            )
            return candidate, ctype

    return None, None


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 30
    req_id = ""
    _idem_cache_key = ""

    def log_message(self, *a):
        pass

    def _reset_request_ctx(self):
        incoming = (self.headers.get("X-Request-ID") or "").strip()
        sanitized = "".join(
            c for c in incoming if c.isalnum() or c in "-_")[:40]
        self.req_id = sanitized or uuid.uuid4().hex[:12]
        self._idem_cache_key = ""
        return self.req_id

    def _ensure_req_id(self):
        return self.req_id or self._reset_request_ctx()

    def _read_body_safely(self, max_bytes):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except Exception:
            return None, "invalid_content_length"
        if length < 0:
            return None, "invalid_content_length"
        if length > max_bytes:
            self.close_connection = True
            return None, "payload_too_large"
        raw = self.rfile.read(length) if length else b""
        if len(raw) < length:
            return None, "incomplete_body"
        return raw, None

    def send_json(self, code, payload):
        req_id = self._ensure_req_id()
        if isinstance(payload, dict) and "requestId" not in payload \
                and code >= 400:
            payload = {**payload, "requestId": req_id}
        raw = json.dumps(payload, ensure_ascii=False,
                         separators=(",", ":")).encode("utf-8")
        self._send_bytes(code, "application/json; charset=utf-8", raw,
                         "no-store", gzip_ok=True)

    def _send_bytes(self, code, content_type, raw, cache_control="no-cache",
                    gzip_ok=False, etag=None):
        req_id = self._ensure_req_id()
        try:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("X-Request-ID", req_id)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", cache_control)
            if etag:
                self.send_header("ETag", etag)
            if gzip_ok and len(raw) > 1024 and "gzip" in (
                    self.headers.get("Accept-Encoding") or ""):
                raw = gzip.compress(raw, 6)
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Vary", "Accept-Encoding")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        self._reset_request_ctx()
        path = self.path.split("?", 1)[0]
        try:
            self._get(path)
        except Exception as exc:
            print(f"[DiGa][ERR] req={self.req_id} GET {path} "
                  f"{type(exc).__name__}: {exc}")
            traceback.print_exc()
            self.send_json(500, {"ok": False, "error": "internal_error"})

    def _get(self, path):
        if path == "/healthz":
            self.send_json(200, {"ok": True, "service": "diga",
                                 "ts": int(time.time())})
            return
        if path == "/api/duo/status":
            tg = verify(self.headers.get("X-Telegram-Init-Data", ""))
            if not tg:
                self.send_json(401, {"ok": False, "error": "unauthorized"})
                return
            with user_lock(tg["id"]):
                ch = get_or_clean_duo(tg["id"])
                payload = {"ok": True, **duo_serialize(tg["id"], ch)}
            self.send_json(200, payload)
            return
        if path == "/landing":
            bot = "".join(c for c in str(BOT_USERNAME or "")
                          if c.isalnum() or c == "_")
            html = (
                "<!doctype html><html lang=ar dir=rtl><meta charset=utf-8>"
                "<meta name=viewport content='width=device-width,initial=1'>"
                "<title>DiGa Coin</title><body style='margin:0;background:#05050c;"
                "color:#fff;font-family:system-ui;text-align:center;padding:48px 20px'>"
                "<h1 style='font-size:44px'>◈ DiGa Coin</h1>"
                "<p style='color:#b8b8c8;font-size:18px'>تداول بالنقاط، شاهد إعلانات، "
                f"واسحب USDT من {MIN_WITHDRAW:,} نقطة</p>"
                + (f"<a href='https://t.me/{bot}' style='display:inline-block;"
                   "margin-top:24px;background:linear-gradient(135deg,#7c3aed,#06b6d4);"
                   "color:#fff;padding:16px 34px;border-radius:18px;font-weight:900;"
                   "text-decoration:none;font-size:18px'>افتح البوت في تيليغرام</a>"
                   if bot else "")
                + "</body></html>"
            )
            self._send_bytes(200, "text/html; charset=utf-8",
                             html.encode("utf-8"), "public, max-age=300")
            return
        if path in ("/", "/index.html"):
            raw = _index_bytes()
            if raw is None:
                self.send_json(404, {"ok": False, "error": "index_not_found"})
            else:
                etag = f'"{hashlib.md5(raw).hexdigest()}"'
                self._send_bytes(200, "text/html; charset=utf-8", raw,
                                 "no-cache, must-revalidate", gzip_ok=True, etag=etag)
            return
        if path == "/api/leaderboard":
            lb_type = "balance"
            if "type=" in self.path:
                lb_type = self.path.split("type=", 1)[1].split("&", 1)[0] or "balance"
            weekly = lb_type == "weekly"
            cache_key = lb_type
            now_m = time.monotonic()
            with _LEADER_CACHE_LOCK:
                cached = _LEADER_CACHE.get(cache_key)
                if cached and cached[0] > now_m:
                    self.send_json(200, cached[1])
                    return
            users = load_all_users()

            def score(x):
                if lb_type == "trader":
                    return _safe_int(x.get("weekTradeProfit"))
                if lb_type == "refs":
                    return _safe_int(x.get("refCount"))
                bal = _safe_int(x.get("balance"))
                return bal - _safe_int(x.get("weekStartBalance")) \
                    if weekly else bal

            ranked = sorted(
                (x for x in users.values() if isinstance(x, dict)),
                key=score, reverse=True)[:25]
            payload = {
                "ok": True, "type": lb_type, "weekly": weekly,
                "leaderboard": [
                    {"name": display_user(dict(u), str(u.get("user_id") or "")),
                     "balance": score(u),
                     "rank": rank_info(_safe_int(u.get("balance")))["name"],
                     "league": league_info(u),
                     "badges": badges_info(u),
                     "level": level_info(u)["level"]}
                    for u in ranked
                ],
            }
            ttl = max(5.0, float(LEADERBOARD_CACHE_SEC or 15))
            with _LEADER_CACHE_LOCK:
                _LEADER_CACHE[cache_key] = (now_m + ttl, payload)
            self.send_json(200, payload)
            return

        static_path, ctype = _resolve_static_file(path)
        if static_path:
            with open(static_path, "rb") as f:
                raw = f.read()
            etag = f'"{hashlib.md5(raw).hexdigest()}"'
            cache_hdr = "no-cache, must-revalidate" if path in ("/style.css", "/app.js") else "public, max-age=300"
            self._send_bytes(200, ctype, raw, cache_hdr, gzip_ok=True, etag=etag)
            return

        self.send_json(404, {"ok": False, "error": "not_found"})

    def do_POST(self):
        self._reset_request_ctx()
        path = self.path.split("?", 1)[0]
        if path == "/api/telegram-webhook":
            raw_body, err = self._read_body_safely(2 * 1024 * 1024)
            if err:
                code = 413 if err == "payload_too_large" else 400
                self.send_json(code, {"ok": False, "error": err})
                return
            try:
                handle_webhook(self, self.headers, raw_body)
            except Exception as exc:
                print(f"[DiGa][ERR] webhook {type(exc).__name__}: {exc}")
                traceback.print_exc()
                self.send_json(500, {"ok": False, "error": "internal_error"})
            return

        tg = verify(self.headers.get("X-Telegram-Init-Data", ""))
        if not tg:
            self.close_connection = True
            self.send_json(401, {"ok": False, "error": "unauthorized"})
            return
        if not rate_allow(tg["id"], path):
            self.close_connection = True
            self.send_json(429, {"ok": False, "error": "rate_limited",
                                 "message": "⏳ تمهل قليلاً، حاول بعد ثوانٍ"})
            return
        raw_body, err = self._read_body_safely(REQUEST_BODY_MAX_BYTES)
        if err:
            code = 413 if err == "payload_too_large" else 400
            self.send_json(code, {"ok": False, "error": err})
            return
        try:
            body = json.loads(raw_body.decode("utf-8") or "{}") \
                if raw_body else {}
        except Exception:
            body = {}
        if not isinstance(body, dict):
            body = {}

        idem_key = str(self.headers.get("X-Idempotency-Key") or "").strip()[:80]
        if idem_key:
            self._idem_cache_key = (
                f"{tg['id']}:{path}:{idem_key}:{_body_hash(raw_body)}")

        try:
            with user_lock(tg["id"]):
                if self._idem_cache_key:
                    cached = idem_get(self._idem_cache_key)
                    if cached is not None:
                        self.send_json(200, cached)
                        return
                users = load_all_users()
                u = get_user(users, tg["id"], tg["name"],
                             username=tg.get("username") or "")
                if tg.get("username") and u.get("username") != tg["username"]:
                    u["username"] = tg["username"]
                    save_user(u, users, sync=False)
                if u.get("banned") and not is_admin_uid(tg["id"]):
                    self.send_json(200, {"ok": False, "error": "banned",
                                         "message": "🚫 الحساب محظور"})
                    return
                st = load_settings()
                if st.get("maintenance") and not is_admin_uid(tg["id"]) \
                        and path != "/api/session":
                    self.send_json(200, {
                        "ok": False, "error": "maintenance",
                        "message": "🛠️ صيانة قصيرة، ارجع بعد قليل"})
                    return
                if handle_post_route(self, path, body, tg, users, u,
                                     idem_key):
                    return
                self.send_json(404, {"ok": False, "error": "not_found"})
        except Exception as exc:
            print(f"[DiGa][ERR] req={self.req_id} path={path} uid={tg['id']} "
                  f"err={type(exc).__name__}: {exc}")
            traceback.print_exc()
            self.send_json(500, {"ok": False, "error": "internal_error",
                                 "message": "حدث خطأ غير متوقع، حاول مرة أخرى"})

    def send_and_cache(self, idem_key, uid, payload):
        if idem_key and self._idem_cache_key:
            idem_set(self._idem_cache_key, payload)
        self.send_json(200, payload)

    def _state_payload(self, u, users=None):
        now_ts = int(time.time())
        bal = _safe_int(u.get("balance"))
        uid_s = str(u.get("user_id") or "")
        p = {
            "ok": True, "requestId": self._ensure_req_id(),
            "user": _public_user(u), "balance": bal, "rank": rank_info(bal),
            "spin": spin_info(u), "mysteryBox": box_info(u),
            "dailyChallenge": challenge_info(u),
            "flashDrop": _flash_drop_info(now_ts),
            "season": _season_info(u),
            "vault": _vault_info(u, now_ts),
            "riskCard": {"claimedDate": u.get("riskCardDate") or ""},
            "achievements": achievements(u), "upgradeCosts": upgrade_costs(u),
            "nextCheckinReward": next_checkin(u), "level": level_info(u),
            "league": league_info(u), "badges": badges_info(u),
            "themes": themes_info(u),
        }
        if users is not None:
            p["friends"] = _build_friends(users, uid_s)
            p["squad"] = _squad_info(uid_s, users)
        return p

    def reply(self, u, users, extra=None, save=True, idem_key=""):
        if save:
            save_user(u, users)
        p = self._state_payload(u, users)
        if extra:
            p.update(extra)
        self.send_and_cache(idem_key, u.get("user_id"), p)

    def fail(self, u, error, extra=None):
        p = self._state_payload(u)
        p.update(ok=False, error=error)
        if extra:
            p.update(extra)
        self.send_json(200, p)


def setup_webhook():
    base = (os.environ.get("RENDER_EXTERNAL_URL")
            or os.environ.get("WEBHOOK_URL") or "").strip().rstrip("/")
    if not BOT_TOKEN or not base.startswith("https://"):
        print("[DiGa][WEBHOOK] ما تضبطش: BOT_TOKEN ولا رابط https ناقص")
        return
    if not WEBHOOK_SECRET:
        print("[DiGa][WEBHOOK] WEBHOOK_SECRET ناقص، الويبهوك يرفض كلش")
        return
    payload = {
        "url": base + "/api/telegram-webhook",
        "allowed_updates": ["message", "pre_checkout_query"],
        "secret_token": WEBHOOK_SECRET,
        "max_connections": 20,
    }
    data = json.dumps(payload).encode("utf-8")
    for attempt in range(2):
        try:
            with urllib.request.urlopen(
                    urllib.request.Request(
                        f"https://api.telegram.org/bot{BOT_TOKEN}/setWebhook",
                        data=data,
                        headers={"Content-Type": "application/json"}),
                    timeout=10) as r:
                res = json.loads(r.read().decode("utf-8") or "{}")
            print(f"[DiGa][WEBHOOK] set ok={res.get('ok')} "
                  f"{res.get('description') or ''}")
            return
        except Exception as exc:
            if attempt == 0:
                time.sleep(2)
                continue
            print(f"[DiGa][WEBHOOK] setup failed: {type(exc).__name__}: {exc}")


if __name__ == "__main__":
    admins_count = len(ADMIN_IDS) or (1 if ADMIN_ID else 0)
    print(f"[DiGa] port={PORT} supabase={'ON' if supa_on() else 'OFF'} "
          f"admins={admins_count}")
    if not WEBHOOK_SECRET:
        print("[DiGa][WARN] WEBHOOK_SECRET غير مضبوط، الويبهوك مرفوض.")
    threading.Thread(target=setup_webhook, daemon=True).start()
    ReusableThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
