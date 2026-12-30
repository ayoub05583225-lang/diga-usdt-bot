import glob
import gzip
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import sys
import threading
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config import (
    ADMIN_ID,
    ADMIN_IDS,
    BOT_TOKEN,
    BOT_USERNAME,
    CHANNEL2,
    CHANNEL_USERNAME,
    GAME_TOPUP_PACKAGES,
    MIN_WITHDRAW,
    POINTS_PER_USDT,
    PORT,
    WEBHOOK_SECRET,
)
from db import (
    duo_serialize,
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


def handle_post_route(h, path, body, tg, users, u, idem_key=""):
    uid = str(tg["id"])

    if path == "/api/session":
        now_ts = int(time.time())
        if body.get("device"):
            u["device"] = str(body["device"])[:64]
        u["lastSeen"] = now_ts
        save_user(u, users)
        ws = load_withdraws()
        is_admin = is_admin_uid(uid)
        settings = load_settings()

        h.send_json(200, {
            "ok": True,
            "friends": [
                {"name": display_user(x, str(x.get("user_id") or "")), "balance": int(x.get("balance") or 0)}
                for x in users.values()
                if str(x.get("referredBy") or "") == uid
            ][:30],
            "user": u,
            "balance": int(u.get("balance") or 0),
            "botUsername": BOT_USERNAME,
            "channel": CHANNEL_USERNAME,
            "minWithdraw": MIN_WITHDRAW,
            "pointsPerUsdt": POINTS_PER_USDT,
            "gameCatalog": GAME_TOPUP_PACKAGES,
            "gameTopupCatalog": GAME_TOPUP_PACKAGES,
            "nextCheckinReward": next_checkin(u),
            "spin": spin_info(u),
            "mysteryBox": box_info(u),
            "dailyChallenge": challenge_info(u),
            "rank": rank_info(int(u.get("balance") or 0)),
            "achievements": achievements(u),
            "upgradeCosts": upgrade_costs(u),
            "level": level_info(u),
            "league": league_info(u),
            "badges": badges_info(u),
            "themes": themes_info(u),
            "events": live_events(users),
            "online": len([x for x in users.values() if now_ts - int(x.get("lastSeen") or 0) < 3600]),
            "isAdmin": is_admin,
            "admin": admin_stats(users) if is_admin else None,
            "ledger": (u.get("ledger") or [])[:20],
            "tournament": sorted(
                [
                    {"name": display_user(x, str(x.get("user_id") or "")), "profit": int(x.get("weekTradeProfit") or 0)}
                    for x in users.values()
                    if int(x.get("weekTradeProfit") or 0) > 0
                ],
                key=lambda z: -z["profit"],
            )[:5],
            "winsToday": int(u.get("winsToday") or 0) if u.get("winsDate") == today_str() else 0,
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
        })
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

    def log_message(self, *a):
        pass

    def send_json(self, code, payload):
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        if len(raw) > 1024 and "gzip" in (self.headers.get("Accept-Encoding") or ""):
            raw = gzip.compress(raw, 6)
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/healthz":
            self.send_json(200, {"ok": True, "service": "diga"})
            return
        if path == "/api/duo/status":
            tg = verify(self.headers.get("X-Telegram-Init-Data", ""))
            if not tg:
                self.send_json(401, {"ok": False, "error": "unauthorized"})
                return
            ch = get_or_clean_duo(tg["id"])
            self.send_json(200, {"ok": True, **duo_serialize(tg["id"], ch)})
            return
        if path == "/landing":
            html = (
                "<!doctype html><html lang=ar dir=rtl><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
                "<title>DiGa Coin</title><body style='margin:0;background:#05050c;color:#fff;font-family:system-ui;text-align:center;padding:48px 20px'>"
                "<h1 style='font-size:44px'>◈ DiGa Coin</h1><p style='color:#b8b8c8;font-size:18px'>تداول بالنقاط، شاهد إعلانات، واسحب USDT من 250,000 نقطة</p>"
                f"<a href='https://t.me/{BOT_USERNAME}' style='display:inline-block;margin-top:24px;background:linear-gradient(135deg,#7c3aed,#06b6d4);color:#fff;padding:16px 34px;border-radius:18px;font-weight:900;text-decoration:none;font-size:18px'>افتح البوت في تيليغرام</a></body></html>"
            )
            raw = html.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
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
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            else:
                self.send_json(404, {"ok": False, "error": "index_not_found"})
            return
        if path == "/api/leaderboard":
            weekly = "type=weekly" in self.path
            users = dict(load_all_users())

            def score(x):
                x = normalize(dict(x))
                return int(x.get("balance") or 0) - int(x.get("weekStartBalance") or 0) if weekly else int(x.get("balance") or 0)

            ranked = sorted(users.values(), key=score, reverse=True)[:25]
            self.send_json(200, {
                "ok": True,
                "weekly": weekly,
                "leaderboard": [
                    {
                        "name": display_user(u, str(u.get("user_id") or "")),
                        "username": norm_username(u.get("username")),
                        "balance": score(u),
                        "rank": rank_info(int(u.get("balance") or 0))["name"],
                        "league": league_info(normalize(dict(u))),
                        "badges": badges_info(u),
                        "level": level_info(u)["level"],
                    }
                    for u in ranked
                ],
            })
            return
        self.send_json(404, {"ok": False, "error": "not_found"})

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path == "/api/telegram-webhook":
            try:
                length = max(0, min(2 * 1024 * 1024, int(self.headers.get("Content-Length", "0"))))
            except Exception:
                length = 0
            raw_body = self.rfile.read(length) if length else b""
            handle_webhook(self, self.headers, raw_body)
            return

        tg = verify(self.headers.get("X-Telegram-Init-Data", ""))
        if not tg:
            self.send_json(401, {"ok": False, "error": "unauthorized"})
            return
        if not rate_allow(tg["id"], path):
            self.send_json(429, {"ok": False, "error": "rate_limited", "message": "⏳ تمهل قليلاً، حاول بعد ثوانٍ"})
            return
        idem_key = str(self.headers.get("X-Idempotency-Key") or "").strip()
        if idem_key:
            cached = idem_get(f"{tg['id']}:{idem_key}")
            if cached is not None:
                self.send_json(200, cached)
                return
        try:
            length = max(0, min(1024 * 1024, int(self.headers.get("Content-Length", "0"))))
        except Exception:
            length = 0
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8") or "{}") if length else {}
        except Exception:
            body = {}
        if not isinstance(body, dict):
            body = {}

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

    def send_and_cache(self, idem_key, uid, payload):
        if idem_key:
            idem_set(f"{uid}:{idem_key}", payload)
        self.send_json(200, payload)

    def reply(self, u, users, extra=None, save=True, idem_key=""):
        if save:
            save_user(u, users)
        p = {
            "ok": True,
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
            "friends": [
                {"name": display_user(x, str(x.get("user_id") or "")), "balance": int(x.get("balance") or 0)}
                for x in users.values()
                if str(x.get("referredBy") or "") == str(u.get("user_id"))
            ][:30],
        }
        if extra:
            p.update(extra)
        self.send_and_cache(idem_key, u.get("user_id"), p)

    def fail(self, u, error, extra=None):
        p = {
            "ok": False,
            "error": error,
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
        payload = {"url": base + "/api/telegram-webhook", "allowed_updates": ["message", "pre_checkout_query"]}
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
    except Exception:
        pass


if __name__ == "__main__":
    admins_count = len(ADMIN_IDS) or (1 if ADMIN_ID else 0)
    print(f"[DiGa] port={PORT} supabase={'ON' if supa_on() else 'OFF'} admins={admins_count}")
    threading.Thread(target=setup_webhook, daemon=True).start()
    ReusableThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
