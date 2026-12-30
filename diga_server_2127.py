import glob
import gzip
import hashlib
import hmac
import json
import os
import random as _random
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
BOT_USERNAME = os.environ.get("BOT_USERNAME", "").strip().lstrip("@")
WEBHOOK_SECRET = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "").strip()
PORT = int(os.environ.get("PORT", "8080"))
DB_FILE = os.environ.get("DB_FILE", "diga_db.json")
WITHDRAWS_FILE = os.environ.get("WITHDRAWS_FILE", "withdraws.json")
AUDIT_FILE = os.environ.get("AUDIT_FILE", "diga_audit.json")
DUO_FILE = os.environ.get("DUO_FILE", "diga_duo.json")

SUPABASE_URL = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY", "").strip()
USERS_TABLE = os.environ.get("SUPABASE_USERS_TABLE", "users").strip() or "users"
WITHDRAWS_TABLE = os.environ.get("SUPABASE_WITHDRAWS_TABLE", "diga_withdraws").strip() or "diga_withdraws"
AUDIT_TABLE = os.environ.get("SUPABASE_AUDIT_TABLE", "diga_audit").strip() or "diga_audit"
DUO_TABLE = os.environ.get("SUPABASE_DUO_TABLE", "diga_duo").strip() or "diga_duo"

CHANNEL_USERNAME = os.environ.get("CHANNEL_USERNAME", "@ayoubhub").strip()
ADMIN_ID = os.environ.get("ADMIN_ID", "").strip()
CHANNEL2 = os.environ.get("CHANNEL2_USERNAME", "").strip().lstrip("@")

MIN_WITHDRAW = 250000
MIN_ADS_FOR_WITHDRAW = 50
MIN_REFS_FOR_WITHDRAW = 5
DAILY_AD_LIMIT = 20
POINTS_PER_USDT = 50000
DZD_PER_USDT = 240
DAILY_BOX_TAPS = 100
DAILY_CHALLENGE_REWARD = 25
DAILY_LUCK_CARD_REWARD = 20
WHEEL_MILESTONE_REWARD = 30
AD_MIN_SECONDS = 3
DAILY_EARN_CAP = 2000
INIT_DATA_MAX_AGE_SEC = 24 * 3600

DUO_CHEST_TARGET_TAPS = 100
DUO_CHEST_TARGET_TRADES = 1
DUO_CHEST_REWARD_PTS = 150
DUO_CHEST_TTL_SEC = 24 * 3600

WHEEL_PRIZES = [
    {"label": "+10", "coins": 10, "weight": 24},
    {"label": "+15", "coins": 15, "weight": 20},
    {"label": "+25", "coins": 25, "weight": 15},
    {"label": "+40", "coins": 40, "weight": 8},
    {"label": "+80", "coins": 80, "weight": 4},
    {"label": "+20", "coins": 20, "weight": 12},
    {"label": "+12", "coins": 12, "weight": 14},
    {"label": "+5", "coins": 5, "weight": 16},
]
ACHIEVEMENTS_DEF = [
    {"id": "taps_100", "title": "100 ضغطة", "target": 100, "reward": 30, "metric": "clicks"},
    {"id": "taps_500", "title": "500 ضغطة", "target": 500, "reward": 80, "metric": "clicks"},
    {"id": "taps_1500", "title": "1,500 ضغطة", "target": 1500, "reward": 200, "metric": "clicks"},
    {"id": "ads_10", "title": "مشاهدة 10 إعلانات", "target": 10, "reward": 50, "metric": "totalAdsWatched"},
    {"id": "ads_50", "title": "مشاهدة 50 إعلاناً", "target": 50, "reward": 200, "metric": "totalAdsWatched"},
    {"id": "refs_1", "title": "إحالة صديق واحد", "target": 1, "reward": 50, "metric": "refCount"},
    {"id": "refs_5", "title": "إحالة 5 أصدقاء", "target": 5, "reward": 250, "metric": "refCount"},
    {"id": "trades_10", "title": "ربح 10 صفقات", "target": 10, "reward": 100, "metric": "tradesWon"},
    {"id": "trades_50", "title": "ربح 50 صفقة", "target": 50, "reward": 400, "metric": "tradesWon"},
    {"id": "bal_5000", "title": "الوصول إلى 5,000 نقطة", "target": 5000, "reward": 50, "metric": "balance"},
]
RANKS = [(0, "🥉 برونزي"), (2500, "🥈 فضي"), (5000, "🥇 ذهبي"), (10000, "💠 بلاتيني"), (25000, "💎 ماسي")]

DB_LOCK = threading.RLock()
WITHDRAW_LOCK = threading.RLock()
MARKET_LOCK = threading.RLock()
DUO_LOCK = threading.RLock()
FEED_LOCK = threading.RLock()
CHALLENGE_LOCK = threading.RLock()

DUO_CHESTS = None
CHALLENGES = {}
_USERS_CACHE = None
_USERS_CACHE_AT = 0.0
_USER_LOCKS = {}
_RATE_BUCKETS = {}
_IDEMPOTENCY = {}
_SEEN_UPDATES = {}
_SEEN_PAYMENTS = {}
AD_TOKENS = {}
DZ = timezone(timedelta(hours=1))
_rng = _random.SystemRandom()

_GLOBAL_WIN_TRADES = []
_top_cache = {"at": 0.0, "data": []}
_events_cache = {"at": 0.0, "data": []}


def norm_username(raw) -> str:
    return str(raw or "").strip().lstrip("@").lower()


def display_user(u: dict, uid: str) -> str:
    uname = norm_username((u or {}).get("username"))
    name = str((u or {}).get("name") or uid).strip()
    return f"{name} (@{uname})" if uname else f"{name} [{uid}]"


def find_user_by_id_or_username(users: dict, query: str):
    q = str(query or "").strip()
    if not q:
        return None, None
    if q in users:
        return q, users[q]
    uname = norm_username(q)
    if uname:
        for k, v in users.items():
            if norm_username((v or {}).get("username")) == uname:
                return k, v
    return None, None


def is_admin_uid(uid):
    return bool(ADMIN_ID and str(uid).strip() == ADMIN_ID)


def user_lock(uid):
    uid_s = str(uid)
    with DB_LOCK:
        if len(_USER_LOCKS) > 10000:
            _USER_LOCKS.clear()
        lk = _USER_LOCKS.get(uid_s)
        if lk is None:
            lk = _USER_LOCKS[uid_s] = threading.RLock()
        return lk


def rate_allow(uid, path):
    if path in ("/api/tap", "/api/trade/state"):
        return True
    now = time.time()
    key = f"{uid}:{path}"
    with DB_LOCK:
        b = [t for t in _RATE_BUCKETS.get(key, []) if now - t < 60]
        if len(b) >= 45:
            _RATE_BUCKETS[key] = b
            return False
        b.append(now)
        _RATE_BUCKETS[key] = b
        return True


def seen_update(update_id):
    if update_id is None:
        return False
    uid_s = str(update_id)
    now = time.time()
    with DB_LOCK:
        for k in [k for k, v in _SEEN_UPDATES.items() if now - v > 600]:
            _SEEN_UPDATES.pop(k, None)
        if uid_s in _SEEN_UPDATES:
            return True
        _SEEN_UPDATES[uid_s] = now
        return False


def seen_payment(charge_id):
    cid = str(charge_id or "").strip()
    if not cid:
        return False
    now = time.time()
    with DB_LOCK:
        for k in [k for k, v in _SEEN_PAYMENTS.items() if now - v > 86400 * 7]:
            _SEEN_PAYMENTS.pop(k, None)
        if cid in _SEEN_PAYMENTS:
            return True
        _SEEN_PAYMENTS[cid] = now
        return False


def idem_get(key):
    if not key:
        return None
    with DB_LOCK:
        e = _IDEMPOTENCY.get(key)
        if not e:
            return None
        if time.time() - e["at"] > 600:
            _IDEMPOTENCY.pop(key, None)
            return None
        return e["payload"]


def idem_set(key, payload):
    if not key:
        return
    now = time.time()
    with DB_LOCK:
        for k in [k for k, v in _IDEMPOTENCY.items() if now - v["at"] > 600]:
            _IDEMPOTENCY.pop(k, None)
        _IDEMPOTENCY[key] = {"at": now, "payload": payload}


def today_str():
    return datetime.now(DZ).strftime("%Y-%m-%d")


def yesterday_str():
    return (datetime.now(DZ) - timedelta(days=1)).strftime("%Y-%m-%d")


def surprise(chance=10, lo=3, hi=10):
    if _rng.randrange(100) >= chance:
        return 0, ""
    b = _rng.randint(lo, hi)
    return b, f"مفاجأة: +{b}"


def stage_reward(n):
    return n * 20 + _rng.randint(0, 60)


def supa_on():
    return bool(SUPABASE_URL and SUPABASE_KEY)


def supa(method, path, payload=None, params=None, prefer="resolution=merge-duplicates,return=representation", retries=2):
    if not supa_on():
        return False, None
    q = "?" + urllib.parse.urlencode(params) if params else ""
    headers = {
        "apikey": SUPABASE_KEY,
        "Authorization": f"Bearer {SUPABASE_KEY}",
        "Content-Type": "application/json",
    }
    if method in ("POST", "PATCH"):
        headers["Prefer"] = prefer
    body_bytes = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
    for attempt in range(retries + 1):
        req = urllib.request.Request(
            f"{SUPABASE_URL}/rest/v1/{path}{q}",
            data=body_bytes,
            headers=headers,
            method=method,
        )
        try:
            with urllib.request.urlopen(req, timeout=8) as r:
                raw = r.read().decode()
                return True, json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            print(f"[Supabase] HTTP {e.code} on {method} {path}")
            if 400 <= e.code < 500 and e.code != 429:
                return False, None
        except Exception as e:
            print(f"[Supabase] {type(e).__name__}: {e}")
        if attempt < retries:
            time.sleep(0.25 * (attempt + 1))
    return False, None


def supa_rpc(fn_name, payload):
    if not supa_on():
        return False, {"ok": False, "error": "supabase_disabled"}
    ok, data = supa("POST", f"rpc/{fn_name}", payload=payload, prefer="return=representation", retries=1)
    if not ok:
        return False, {"ok": False, "error": "rpc_failed"}
    if isinstance(data, list) and data:
        first = data[0]
        if isinstance(first, dict):
            if "ok" in first:
                return True, first
            for v in first.values():
                if isinstance(v, dict) and "ok" in v:
                    return True, v
            return True, first
    if isinstance(data, dict):
        return True, data
    return True, {"ok": True}


def read_json(p, d):
    try:
        with open(p, encoding="utf-8") as f:
            x = json.load(f)
            return x if isinstance(x, type(d)) else d
    except Exception:
        return d


def write_json(p, d):
    parent = os.path.dirname(os.path.abspath(p))
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = f"{p}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
    os.replace(tmp, p)


def _push_audit_supabase(entry):
    payload = {
        "uid": str(entry["uid"]),
        "action": str(entry["action"]),
        "meta": entry.get("meta") or {},
        "created_at": datetime.fromtimestamp(int(entry["at"]), tz=timezone.utc).isoformat(),
    }
    supa("POST", AUDIT_TABLE, payload=payload, prefer="return=minimal")


def audit(uid, action, meta=None):
    entry = {"at": int(time.time()), "uid": str(uid), "action": str(action), "meta": meta or {}}
    try:
        with DB_LOCK:
            items = read_json(AUDIT_FILE, [])
            items.insert(0, entry)
            write_json(AUDIT_FILE, items[:1000])
    except Exception:
        pass
    if supa_on():
        threading.Thread(target=_push_audit_supabase, args=(entry,), daemon=True).start()


def _merge_user_dict(old, new):
    old_ts = float(old.get("_updated_at") or old.get("lastSeen") or 0)
    new_ts = float(new.get("_updated_at") or new.get("lastSeen") or 0)
    if old_ts > new_ts:
        merged = dict(new)
        merged.update(old)
        return merged
    merged = dict(old)
    merged.update(new)
    return merged


def _load_all_users_uncached():
    local = read_json(DB_FILE, {})
    if not isinstance(local, dict):
        local = {}
    if not supa_on():
        return local
    ok, rows = supa("GET", USERS_TABLE, params={"select": "user_id,data", "limit": "5000"})
    if not ok or not isinstance(rows, list):
        return local
    merged = dict(local)
    for row in rows:
        uid = str(row.get("user_id") or "")
        data = row.get("data")
        if uid and isinstance(data, dict):
            old = dict(merged.get(uid) or {})
            comb = _merge_user_dict(old, data)
            comb["user_id"] = uid
            merged[uid] = comb
    return merged


def load_all_users(force=False):
    global _USERS_CACHE, _USERS_CACHE_AT
    with DB_LOCK:
        now = time.time()
        if force or _USERS_CACHE is None or (supa_on() and now - _USERS_CACHE_AT > 15):
            _USERS_CACHE = _load_all_users_uncached()
            _USERS_CACHE_AT = now
        return _USERS_CACHE


def load_cloud_user(uid):
    if not supa_on():
        return None
    ok, rows = supa("GET", USERS_TABLE, params={"select": "user_id,data", "user_id": f"eq.{uid}", "limit": "1"})
    if ok and isinstance(rows, list) and rows and isinstance(rows[0].get("data"), dict):
        d = rows[0]["data"]
        d["user_id"] = str(uid)
        return d
    return None


def save_user(u, users=None):
    global _USERS_CACHE, _USERS_CACHE_AT
    uid = str(u.get("user_id") or "")
    if not uid:
        return False
    u["_updated_at"] = round(time.time(), 3)
    with DB_LOCK:
        if users is None:
            users = load_all_users()
        users[uid] = u
        _USERS_CACHE = users
        _USERS_CACHE_AT = time.time()
        write_json(DB_FILE, users)
    if supa_on():
        ok, _ = supa("POST", USERS_TABLE, payload=[{"user_id": uid, "data": u}])
        return ok
    return True


def load_withdraws():
    with WITHDRAW_LOCK:
        local = read_json(WITHDRAWS_FILE, [])
        if not isinstance(local, list):
            local = []
        if not supa_on():
            return local
        ok, rows = supa("GET", WITHDRAWS_TABLE, params={"select": "id,data", "order": "created_at.desc", "limit": "500"})
        if not ok or not isinstance(rows, list):
            return local
        out, seen = [], set()
        for r in rows:
            item = r.get("data")
            if isinstance(item, dict) and str(item.get("id")) not in seen:
                seen.add(str(item.get("id")))
                out.append(item)
        for item in local:
            if str(item.get("id")) not in seen:
                out.append(item)
        return out


def save_withdraw(item, items=None):
    with WITHDRAW_LOCK:
        if items is None:
            items = read_json(WITHDRAWS_FILE, [])
            if not isinstance(items, list):
                items = []
        items = [x for x in items if str(x.get("id")) != str(item.get("id"))]
        items.insert(0, item)
        write_json(WITHDRAWS_FILE, items[:2000])
    if supa_on():
        ok, _ = supa(
            "POST",
            WITHDRAWS_TABLE,
            payload={
                "id": item["id"],
                "user_id": str(item.get("user_id") or ""),
                "data": item,
                "created_at": datetime.fromtimestamp(int(item.get("created_at") or time.time()), tz=timezone.utc).isoformat(),
            },
        )
        return ok
    return True


def _duo_key(a, b):
    x, y = sorted([str(a).strip(), str(b).strip()])
    return f"{x}:{y}"


def _load_duo_chests():
    global DUO_CHESTS
    if DUO_CHESTS is not None:
        return DUO_CHESTS
    local = read_json(DUO_FILE, {})
    merged = dict(local) if isinstance(local, dict) else {}
    if supa_on():
        ok, rows = supa("GET", DUO_TABLE, params={"select": "duo_key,data", "limit": "2000"})
        if ok and isinstance(rows, list):
            for r in rows:
                k = str(r.get("duo_key") or "")
                d = r.get("data")
                if k and isinstance(d, dict):
                    merged[k] = d
    DUO_CHESTS = merged
    return DUO_CHESTS


def _save_duo_chest(key, ch):
    with DUO_LOCK:
        chests = _load_duo_chests()
        chests[key] = ch
        try:
            write_json(DUO_FILE, chests)
        except Exception:
            pass
    if supa_on():
        ok, _ = supa("POST", DUO_TABLE, [{"duo_key": key, "data": ch}])
        if not ok:
            print(f"[Duo] failed to persist chest {key}")


def _get_or_clean_duo(uid):
    uid = str(uid)
    now = int(time.time())
    with DUO_LOCK:
        chests = _load_duo_chests()
        for key, ch in chests.items():
            if uid in (ch.get("a_id"), ch.get("b_id")):
                if ch.get("status") == "active" and now > int(ch.get("expires_at") or 0):
                    ch["status"] = "expired"
                    _save_duo_chest(key, ch)
                if ch.get("status") in ("pending", "active", "ready"):
                    return dict(ch)
        latest = None
        for ch in chests.values():
            if uid in (ch.get("a_id"), ch.get("b_id")):
                if not latest or int(ch.get("created_at") or 0) > int(latest.get("created_at") or 0):
                    latest = ch
        return dict(latest) if latest else None


def duo_track_progress(uid, taps_inc=0, trades_inc=0):
    uid = str(uid)
    now = int(time.time())
    with DUO_LOCK:
        chests = _load_duo_chests()
        for key, ch in chests.items():
            if ch.get("status") != "active":
                continue
            if now > int(ch.get("expires_at") or 0):
                ch["status"] = "expired"
                _save_duo_chest(key, ch)
                continue
            side = "a" if uid == ch.get("a_id") else ("b" if uid == ch.get("b_id") else None)
            if not side:
                continue
            ch[f"{side}_taps"] = int(ch.get(f"{side}_taps") or 0) + max(0, int(taps_inc))
            ch[f"{side}_trades"] = int(ch.get(f"{side}_trades") or 0) + max(0, int(trades_inc))
            a_done = int(ch.get("a_taps") or 0) >= int(ch.get("target_taps") or DUO_CHEST_TARGET_TAPS) and int(ch.get("a_trades") or 0) >= int(ch.get("target_trades") or DUO_CHEST_TARGET_TRADES)
            b_done = int(ch.get("b_taps") or 0) >= int(ch.get("target_taps") or DUO_CHEST_TARGET_TAPS) and int(ch.get("b_trades") or 0) >= int(ch.get("target_trades") or DUO_CHEST_TARGET_TRADES)
            if a_done and b_done:
                ch["status"] = "ready"
            _save_duo_chest(key, ch)


def duo_serialize(uid, ch):
    if not ch:
        return {"chest": None}
    uid = str(uid)
    now = int(time.time())
    return {
        "chest": {
            "id": ch["id"],
            "a_id": ch["a_id"],
            "b_id": ch["b_id"],
            "status": ch["status"],
            "target_taps": ch["target_taps"],
            "target_trades": ch["target_trades"],
            "reward_pts": ch["reward_pts"],
            "a_taps": ch["a_taps"],
            "a_trades": ch["a_trades"],
            "b_taps": ch["b_taps"],
            "b_trades": ch["b_trades"],
            "remaining_sec": max(0, int(ch["expires_at"]) - now),
            "claimed_by": list(ch.get("claimed_by") or []),
            "can_claim": ch["status"] == "ready" and uid not in (ch.get("claimed_by") or []),
        }
    }


def default_user(uid, name="لاعب", username=""):
    t = today_str()
    return {
        "user_id": str(uid), "name": name or "لاعب", "username": norm_username(username),
        "balance": 0, "clicks": 0, "currentStage": 1, "stageClicks": 0, "stageStep": 500,
        "dailyBurstStreak": 0, "lastStageBurstDate": t, "lastStageBurstReward": 0,
        "lastStageBurstDoubled": False, "pendingStageBurst": None, "dailyTaps": 0,
        "dailyTapDate": t, "adsToday": 0, "totalAdsWatched": 0, "lastAdDate": t,
        "freeSpinsToday": 1, "adSpinsEarnedToday": 0, "lastSpinDate": t, "dailySpinsCount": 0,
        "wheelMilestoneSpins": 0, "wheelMilestoneReady": False, "dailyChallengeClaimedDate": "",
        "dailyLuckCardClaimedDate": "", "boxOpenedToday": False, "boxDoubledToday": False,
        "lastBoxCoinsReward": 0, "lastBoxDate": t, "adSpinCap": 3, "refCount": 0,
        "refEarn": 0, "referredBy": "", "checkinStreak": 0, "lastCheckinDate": "",
        "claimed": {}, "claimedAchievements": {}, "turboUntil": 0, "pendingTrades": [],
        "tradeHistory": [], "tradesWon": 0, "tradesLost": 0, "weekKey": "",
        "weekStartBalance": 0, "ownedThemes": ["holo"], "theme": "holo",
    }


def week_key():
    d = datetime.now(DZ)
    return f"{d.isocalendar()[0]}-W{d.isocalendar()[1]:02d}"


def touch_week(u):
    wk = week_key()
    if u.get("weekKey") != wk:
        u["weekKey"] = wk
        u["weekStartBalance"] = int(u.get("balance") or 0)
        u["weekAds"] = 0
        u["weekTradeProfit"] = 0
    return u


def normalize(u, name=None, username=None):
    base = default_user(u.get("user_id"), name or u.get("name") or "لاعب", username or u.get("username") or "")
    for k, v in base.items():
        u.setdefault(k, v)
    if name and (not u.get("name") or u.get("name") == "لاعب"):
        u["name"] = str(name)[:64]
    uname = norm_username(username)
    if uname:
        u["username"] = uname
    t = today_str()
    u["stageStep"] = max(400, min(500, int(u.get("stageStep") or 500)))
    u["currentStage"] = max(1, int(u.get("currentStage") or 1))
    u["stageClicks"] = max(0, int(u.get("stageClicks") or 0))
    u["adSpinCap"] = max(3, min(7, int(u.get("adSpinCap") or 3)))
    if not isinstance(u.get("claimed"), dict):
        u["claimed"] = {}
    if not isinstance(u.get("claimedAchievements"), dict):
        u["claimedAchievements"] = {}
    if u.get("dailyTapDate") != t:
        u.update(dailyTapDate=t, dailyTaps=0)
    if u.get("lastStageBurstDate") != t:
        u.update(lastStageBurstDate=t, dailyBurstStreak=0, lastStageBurstReward=0, lastStageBurstDoubled=False)
    if u.get("lastAdDate") != t:
        u.update(lastAdDate=t, adsToday=0)
    if u.get("lastSpinDate") != t:
        u.update(lastSpinDate=t, freeSpinsToday=1, adSpinsEarnedToday=0, dailySpinsCount=0, wheelGrantsToday=1, lastWheelGrant=int(time.time()))
    if u.get("lastBoxDate") != t:
        u.update(lastBoxDate=t, boxOpenedToday=False, boxDoubledToday=False, lastBoxCoinsReward=0)
    if u.get("lastCheckinDate") and u.get("lastCheckinDate") not in (t, yesterday_str()):
        u["checkinStreak"] = 0
    u["balance"] = max(0, int(u.get("balance") or 0))
    if not isinstance(u.get("pendingTrades"), list):
        u["pendingTrades"] = []
    return touch_week(u)


def get_user(users, uid, name="لاعب", create=True, username=""):
    uid = str(uid)
    cloud = None if uid in users else load_cloud_user(uid)
    if cloud:
        old = dict(users.get(uid) or {})
        users[uid] = _merge_user_dict(old, cloud)
    if uid not in users:
        if not create:
            return None
        users[uid] = default_user(uid, name, username)
    return normalize(users[uid], name, username)


def rank_info(b):
    name = RANKS[0][1]
    for th, n in RANKS:
        if b >= th:
            name = n
    return {"name": name}


def next_checkin(u):
    t, y = today_str(), yesterday_str()
    streak = max(1, int(u.get("checkinStreak") or 1)) if u.get("lastCheckinDate") == t else int(u.get("checkinStreak") or 0) + 1 if u.get("lastCheckinDate") == y else 1
    return min(70, 25 + (streak - 1) * 5)


def upgrade_costs(u):
    return {
        "ad_spin_cap": 500 + max(0, int(u["adSpinCap"]) - 3) * 250,
        "stage_step": 600 + max(0, (500 - int(u["stageStep"])) // 50) * 300,
    }


def spin_info(u):
    now = int(time.time())
    nxt = max(0, 4 * 3600 - (now - int(u.get("lastWheelGrant") or now))) if int(u.get("freeSpinsToday") or 0) <= 0 else 0
    prog = max(0, min(5, int(u.get("wheelMilestoneSpins") or 0)))
    return {
        "totalLeft": max(0, int(u.get("freeSpinsToday") or 0)),
        "adSpinsEarnedToday": int(u.get("adSpinsEarnedToday") or 0),
        "adSpinsLimit": int(u["adSpinCap"]),
        "milestoneProgress": prog,
        "milestoneReady": bool(u.get("wheelMilestoneReady")) or prog >= 5,
        "milestoneReward": 30,
        "nextFreeIn": nxt,
    }


def box_info(u):
    opened = bool(u.get("boxOpenedToday"))
    last = int(u.get("lastBoxCoinsReward") or 0)
    return {
        "requiredTaps": 100,
        "dailyTaps": int(u.get("dailyTaps") or 0),
        "ready": (not opened and int(u.get("dailyTaps") or 0) >= 100),
        "openedToday": opened,
        "canDoubleWithAd": bool(opened and not u.get("boxDoubledToday") and last > 0),
    }


def challenge_info(u):
    taps = int(u.get("dailyTaps") or 0)
    spins = int(u.get("dailySpinsCount") or 0)
    return {"tapsToday": taps, "spinsToday": spins, "reward": 25, "completed": taps >= 100 and spins >= 1, "claimed": u.get("dailyChallengeClaimedDate") == today_str()}


def achievements(u):
    out = []
    for a in ACHIEVEMENTS_DEF:
        claimed = bool(u["claimedAchievements"].get(a["id"]))
        cur = int(u.get(a["metric"]) or 0)
        out.append({**a, "current": cur, "unlocked": claimed or cur >= a["target"], "claimed": claimed})
    return out


def verify(init_data):
    if not init_data or not BOT_TOKEN:
        return None
    parsed = dict(urllib.parse.parse_qsl(init_data, keep_blank_values=True))
    h = parsed.pop("hash", "")
    if not h:
        return None
    try:
        auth_date = int(parsed.get("auth_date") or "0")
        if auth_date <= 0 or (time.time() - auth_date) > INIT_DATA_MAX_AGE_SEC:
            return None
    except Exception:
        return None
    check = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
    secret = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    if not hmac.compare_digest(hmac.new(secret, check.encode(), hashlib.sha256).hexdigest(), h):
        return None
    try:
        user = json.loads(parsed.get("user") or "{}")
        if not user.get("id"):
            return None
        name = ((user.get("first_name") or "") + " " + (user.get("last_name") or "")).strip() or user.get("username") or "لاعب"
        return {"id": str(user["id"]), "name": name, "username": norm_username(user.get("username"))}
    except Exception:
        return None


def channel_member(uid):
    if not CHANNEL_USERNAME:
        return True
    if not BOT_TOKEN:
        return False
    chat = CHANNEL_USERNAME if CHANNEL_USERNAME.startswith("@") else "@" + CHANNEL_USERNAME
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/getChatMember?chat_id={urllib.parse.quote(chat)}&user_id={urllib.parse.quote(str(uid))}"
    try:
        with urllib.request.urlopen(url, timeout=6) as r:
            p = json.loads(r.read().decode())
        return bool(p.get("ok")) and (p.get("result") or {}).get("status") in ("creator", "administrator", "member")
    except Exception:
        return False


def pick_wheel():
    total = sum(p["weight"] for p in WHEEL_PRIZES)
    r = _rng.randrange(total)
    acc = 0
    for i, p in enumerate(WHEEL_PRIZES):
        acc += p["weight"]
        if r < acc:
            return i, p
    return 0, WHEEL_PRIZES[0]


def issue_ad(uid, purpose):
    now = time.time()
    with DB_LOCK:
        for k in [k for k, v in AD_TOKENS.items() if now - v["at"] > 300]:
            AD_TOKENS.pop(k, None)
        token = "ad_" + uuid.uuid4().hex
        AD_TOKENS[token] = {"uid": str(uid), "purpose": str(purpose), "at": now}
        return token


def consume_ad(token, uid, purpose):
    with DB_LOCK:
        e = AD_TOKENS.pop(str(token or ""), None)
    return bool(e and e["uid"] == str(uid) and e["purpose"] == str(purpose) and AD_MIN_SECONDS <= time.time() - e["at"] <= 300)


def count_ad(u):
    u["weekAds"] = int(u.get("weekAds") or 0) + 1
    u["adsToday"] = int(u.get("adsToday") or 0) + 1
    u["totalAdsWatched"] = int(u.get("totalAdsWatched") or 0) + 1


def ad_ok(u, body, uid, purpose):
    return int(u.get("adsToday") or 0) < DAILY_AD_LIMIT and consume_ad(body.get("adToken"), uid, purpose)


def user_withdraws(items, uid):
    return [w for w in items if str(w.get("user_id")) == str(uid)][:15]


ASSETS = {
    "EURUSD": {"name": "EUR/USD", "price": 1.0850, "vol": 0.00012, "dec": 5},
    "GBPUSD": {"name": "GBP/USD", "price": 1.2720, "vol": 0.00015, "dec": 5},
    "BTCUSD": {"name": "BTC/USD", "price": 97400.0, "vol": 18.0, "dec": 1},
    "ETHUSD": {"name": "ETH/USD", "price": 3420.0, "vol": 1.4, "dec": 2},
    "XAUUSD": {"name": "XAU/USD", "price": 2615.0, "vol": 0.35, "dec": 2},
    "GBPJPY": {"name": "GBP/JPY", "price": 198.40, "vol": 0.02, "dec": 3},
    "US30": {"name": "US30", "price": 44100.0, "vol": 6.0, "dec": 1},
}
PAYOUT_BY_DURATION = {15: 0.70, 30: 0.80, 60: 0.90}
TRADE_MIN = 10
TRADE_MAX = 5000
MAX_OPEN_TRADES = 3
_market = {k: {"price": v["price"], "hist": [], "last": 0} for k, v in ASSETS.items()}


def market_tick(asset):
    with MARKET_LOCK:
        m = _market[asset]
        cfg = ASSETS[asset]
        now = int(time.time())
        if not m["hist"]:
            p = cfg["price"]
            for t in range(now - 9000, now + 1):
                p = max(p + _rng.gauss(0, cfg["vol"]), cfg["vol"])
                m["hist"].append([t, round(p, cfg["dec"] + 2)])
            m["price"] = m["hist"][-1][1]
            m["last"] = now
            return m
        steps = min(max(0, now - m["last"]), 300)
        for i in range(steps):
            drift = _rng.gauss(0, cfg["vol"]) + (cfg["price"] - m["price"]) * 0.002
            m["price"] = max(m["price"] + drift, cfg["vol"])
            m["hist"].append([m["last"] + i + 1, round(m["price"], cfg["dec"] + 2)])
        if steps:
            m["last"] = now
            m["hist"] = m["hist"][-9000:]
        return m


def trade_state_payload(asset=None, tf=15):
    out = {}
    now = int(time.time())
    for k, v in ASSETS.items():
        m = market_tick(k)
        with MARKET_LOCK:
            hist_copy = list(m["hist"])
            price_now = m["price"]
        hh = hist_copy[-60:]
        rng = (max(x[1] for x in hh) - min(x[1] for x in hh)) / (price_now or 1) if hh else 0
        candles = []
        if k == asset:
            step = max(1, int(tf or 15))
            start = (now // step - 27) * step
            buckets = {}
            for t, val in hist_copy:
                b = (t // step) * step
                if b < start:
                    continue
                c = buckets.get(b)
                if c:
                    c["c"] = val
                    c["h"] = max(c["h"], c["o"], val)
                    c["l"] = min(c["l"], c["o"], val)
                else:
                    buckets[b] = {"t": b, "o": val, "c": val, "h": val, "l": val}
            candles = [buckets[b] for b in sorted(buckets)][-28:]
        out[k] = {
            "name": v["name"],
            "price": price_now,
            "dec": v["dec"],
            "hot": rng > 0.0015,
            "candles": candles,
            "hist": hist_copy[-120:] if k == asset else [],
            "serverTime": now,
        }
    return out


def level_info(u):
    xp = int(u.get("clicks") or 0) // 10 + int(u.get("totalAdsWatched") or 0) * 20 + int(u.get("refCount") or 0) * 100 + (int(u.get("tradesWon") or 0) + int(u.get("tradesLost") or 0)) * 15
    level = 1
    need = 200
    while xp >= need and level < 50:
        xp -= need
        level += 1
        need = 200 + (level - 1) * 150
    return {"level": level, "xp": xp, "xpNeed": need}


THEMES = {
    "holo": {"name": "هولوغرام", "price": 0},
    "nebula": {"name": "سديم وردي", "price": 500},
    "matrix": {"name": "ماتريكس", "price": 800},
    "solar": {"name": "شمسي فاتح", "price": 1200},
    "void": {"name": "فراغ أسود", "price": 2000},
}
BADGE_ICONS = {"clicks": "👆", "ads": "📺", "refs": "👥", "bal": "💎", "trades": "📈"}


def badges_info(u):
    out = []
    for aid in list(u.get("claimedAchievements") or {}):
        out.append(BADGE_ICONS.get(str(aid).split("_")[0], "🏅"))
    return out[:5]


def league_info(u):
    score = int(u.get("balance") or 0) - int(u.get("weekStartBalance") or 0)
    for name, icon, need in [("أسطوري", "👑", 3000), ("ماسي", "💎", 1000), ("بلاتيني", "🔷", 400), ("فضي", "🥈", 100), ("برونزي", "🥉", 0)]:
        if score >= need:
            return {"name": name, "icon": icon, "score": score}
    return {"name": "برونزي", "icon": "🥉", "score": score}


def themes_info(u):
    owned = u.get("ownedThemes") or ["holo"]
    return {"current": u.get("theme") or "holo", "owned": owned, "catalog": [{"id": k, "name": v["name"], "price": v["price"], "owned": k in owned} for k, v in THEMES.items()]}


def record_win_feed(uid, name, tr):
    profit = max(0, int(tr.get("payout") or 0) - int(tr.get("amount") or 0))
    entry = {
        "uid": str(uid),
        "name": name or "لاعب",
        "asset": tr["asset"],
        "direction": tr["direction"],
        "amount": tr["amount"],
        "payout": tr["payout"],
        "profit": profit,
        "closedAt": int(tr.get("closedAt") or time.time()),
    }
    with FEED_LOCK:
        _GLOBAL_WIN_TRADES.insert(0, entry)
        del _GLOBAL_WIN_TRADES[50:]


def top_trades(users, me):
    now = time.time()
    with FEED_LOCK:
        if now - _top_cache["at"] < 15 and _top_cache["data"]:
            return [x for x in _top_cache["data"] if str(x.get("uid")) != str(me)][:8]
        if _GLOBAL_WIN_TRADES:
            data = list(_GLOBAL_WIN_TRADES[:20])
        else:
            data = []
            for uid, x in users.items():
                for t in (x.get("tradeHistory") or [])[:3]:
                    if t.get("result") == "win":
                        data.append({"uid": str(uid), "name": x.get("name") or "لاعب", "asset": t["asset"], "direction": t["direction"], "amount": t["amount"], "payout": t["payout"], "closedAt": t.get("closedAt", 0)})
            data = sorted(data, key=lambda t: -t["closedAt"])[:20]
        _top_cache["at"] = now
        _top_cache["data"] = data
    return [x for x in data if str(x.get("uid")) != str(me)][:8]


def live_events(users):
    now = time.time()
    with FEED_LOCK:
        if now - _events_cache["at"] < 15 and _events_cache["data"]:
            return list(_events_cache["data"])
        if _GLOBAL_WIN_TRADES:
            res = [{"text": f"{x['name']} ربح {x['payout'] - x['amount']} في {x['asset']}", "at": x["closedAt"]} for x in _GLOBAL_WIN_TRADES[:6]]
        else:
            out = []
            for x in users.values():
                for t in (x.get("tradeHistory") or [])[:2]:
                    if t.get("result") == "win":
                        out.append({"text": f"{x.get('name') or 'لاعب'} ربح {t['payout'] - t['amount']} في {t['asset']}", "at": t.get("closedAt", 0)})
            res = sorted(out, key=lambda e: -e["at"])[:6]
        _events_cache["at"] = now
        _events_cache["data"] = res
        return list(res)


def log_move(u, amount, reason):
    if not amount:
        return
    u.setdefault("ledger", []).insert(0, {"amount": int(amount), "reason": reason, "at": int(time.time())})
    u["ledger"] = u["ledger"][:50]


def is_weekend():
    return datetime.now(DZ).weekday() >= 5


def earn(u, amount, reason="مكافأة", apply_weekend=True):
    t = today_str()
    if u.get("earnedDate") != t:
        u["earnedDate"] = t
        u["earnedToday"] = 0
    if apply_weekend and is_weekend():
        amount *= 2
    allowed = max(0, min(int(amount), DAILY_EARN_CAP - int(u.get("earnedToday") or 0)))
    u["earnedToday"] = int(u.get("earnedToday") or 0) + allowed
    u["balance"] = int(u.get("balance") or 0) + allowed
    log_move(u, allowed, reason)
    return allowed


def pay_referrer(u, users, amount):
    ref = u.get("referredBy")
    if not ref or amount <= 0:
        return
    r = get_user(users, str(ref), create=False)
    if r:
        cut = max(1, int(amount * (0.15 if int(r.get("refCount") or 0) >= 10 else 0.10)))
        r["balance"] = int(r.get("balance") or 0) + cut
        r["refEarn"] = int(r.get("refEarn") or 0) + cut
        log_move(r, cut, "عمولة إحالة")
        save_user(r, users)


def admin_stats(users):
    ws = load_withdraws()
    return {
        "users": len(users),
        "adsToday": sum(int(x.get("adsToday") or 0) for x in users.values()),
        "balances": sum(int(x.get("balance") or 0) for x in users.values()),
        "pendingWithdraws": len([w for w in ws if w.get("status") in (None, "pending", "قيد المراجعة")]),
        "recentWithdraws": ws[:10],
    }


def title_of(u):
    n = len(u.get("claimedAchievements") or {})
    return "👑 أسطورة" if n >= 10 else "🎯 قناص" if n >= 6 else "🏹 صياد" if n >= 3 else "🌱 مبتدئ"


def surprise_info(u):
    hour = 8 + int(hashlib.md5((str(u.get("user_id")) + today_str()).encode()).hexdigest()[:4], 16) % 12
    now = datetime.now(DZ)
    return {"available": now.hour == hour and u.get("surpriseDate") != today_str(), "hour": hour}


def wheel_refill(u):
    now = int(time.time())
    if int(u.get("wheelGrantsToday") or 0) < 3 and now - int(u.get("lastWheelGrant") or 0) >= 4 * 3600 and int(u.get("freeSpinsToday") or 0) <= 0:
        u["freeSpinsToday"] = 1
        u["wheelGrantsToday"] = int(u.get("wheelGrantsToday") or 0) + 1
        u["lastWheelGrant"] = now
    return max(0, 4 * 3600 - (now - int(u.get("lastWheelGrant") or now))) if int(u.get("freeSpinsToday") or 0) <= 0 else 0


SETTINGS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "diga_settings.json")


def load_settings():
    d = read_json(SETTINGS_FILE, {})
    return d if isinstance(d, dict) else {}


def save_settings(d):
    try:
        write_json(SETTINGS_FILE, d)
    except Exception:
        pass


def tg_send(chat, text, reply_markup=None):
    if not BOT_TOKEN or not chat:
        return
    try:
        payload = {"chat_id": chat, "text": text}
        if reply_markup:
            payload["reply_markup"] = reply_markup
        data = json.dumps(payload).encode()
        urllib.request.urlopen(
            urllib.request.Request(
                f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
                data=data,
                headers={"Content-Type": "application/json"},
            ),
            timeout=4,
        )
    except Exception:
        pass


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def send_json(self, code, payload):
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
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
            ch = _get_or_clean_duo(tg["id"])
            self.send_json(200, {"ok": True, **duo_serialize(tg["id"], ch)})
            return
        if path == "/landing":
            html = (
                "<!doctype html><html lang=ar dir=rtl><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
                "<title>DiGa Coin</title><body style='margin:0;background:#05050c;color:#fff;font-family:system-ui;text-align:center;padding:48px 20px'>"
                "<h1 style='font-size:44px'>◈ DiGa Coin</h1><p style='color:#b8b8c8;font-size:18px'>تداول بالنقاط، شاهد إعلانات، واسحب USDT من 250,000 نقطة</p>"
                f"<a href='https://t.me/{BOT_USERNAME}' style='display:inline-block;margin-top:24px;background:linear-gradient(135deg,#7c3aed,#06b6d4);color:#fff;padding:16px 34px;border-radius:18px;font-weight:900;text-decoration:none;font-size:18px'>افتح البوت في تيليغرام</a></body></html>"
            )
            raw = html.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        if path in ("/", "/index.html"):
            here = os.path.dirname(os.path.abspath(__file__))
            cands = [os.path.join(here, n) for n in ("index.html", "diga_index_2127.html")] + sorted(glob.glob(os.path.join(here, "*.html")))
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
            if WEBHOOK_SECRET:
                hdr = self.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
                if not hmac.compare_digest(hdr, WEBHOOK_SECRET):
                    self.send_json(403, {"ok": False, "error": "forbidden"})
                    return
            try:
                length = max(0, min(2 * 1024 * 1024, int(self.headers.get("Content-Length", "0"))))
            except Exception:
                length = 0
            try:
                upd = json.loads(self.rfile.read(length).decode() or "{}") if length else {}
            except Exception:
                upd = {}
            if seen_update(upd.get("update_id")):
                self.send_json(200, {"ok": True, "dedup": True})
                return
            msg = upd.get("message") or {}
            txt = str(msg.get("text") or "").strip()
            chat_id = (msg.get("chat") or {}).get("id")
            from_u = msg.get("from") or {}
            if chat_id:
                users = load_all_users()
                existing = users.get(str(chat_id))
                uname = norm_username(from_u.get("username"))
                if existing and uname and existing.get("username") != uname:
                    with user_lock(chat_id):
                        u_cur = get_user(users, str(chat_id), from_u.get("first_name") or "لاعب", create=False, username=uname)
                        if u_cur:
                            u_cur["username"] = uname
                            save_user(u_cur, users)
            if chat_id and txt.startswith("/start"):
                base = (os.environ.get("RENDER_EXTERNAL_URL") or os.environ.get("WEBHOOK_URL") or "").strip().rstrip("/")
                kb = {"inline_keyboard": [[{"text": "🚀 فتح DiGa Coin", "web_app": {"url": base + "/"}}]]} if base else None
                tg_send(chat_id, "مرحباً بك في DiGa Coin 👋\nبوت مهام ونقاط وتجربة تداول مصغّرة على تيليغرام.", kb)
            pc = upd.get("pre_checkout_query")
            if pc and BOT_TOKEN:
                try:
                    data = json.dumps({"pre_checkout_query_id": pc["id"], "ok": True}).encode()
                    urllib.request.urlopen(
                        urllib.request.Request(
                            f"https://api.telegram.org/bot{BOT_TOKEN}/answerPreCheckoutQuery",
                            data=data,
                            headers={"Content-Type": "application/json"},
                        ),
                        timeout=8,
                    )
                except Exception:
                    pass
            pay = msg.get("successful_payment") or {}
            payload = str(pay.get("invoice_payload") or "")
            charge_id = pay.get("telegram_payment_charge_id")
            if payload.startswith("points:") and not seen_payment(charge_id):
                try:
                    _, uid2, pts = payload.split(":")
                    pts = int(pts)
                    if 0 < pts <= 1000000:
                        with user_lock(uid2):
                            users = load_all_users()
                            buyer = get_user(users, uid2, create=False)
                            if buyer:
                                buyer["balance"] = int(buyer.get("balance") or 0) + pts
                                log_move(buyer, pts, "شراء بالنجوم")
                                save_user(buyer, users)
                                audit(uid2, "stars_paid", {"pts": pts, "charge_id": charge_id})
                        tg_send(uid2, f"⭐ وصلتك {pts} نقطة، شكرا!")
                except Exception:
                    pass
            self.send_json(200, {"ok": True})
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
            body = json.loads(self.rfile.read(length).decode() or "{}") if length else {}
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
            self.handle_post(path, body, tg, users, u, idem_key)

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
            "rank": rank_info(u["balance"]),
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
            "friends": [{"name": display_user(x, str(x.get("user_id") or "")), "balance": int(x.get("balance") or 0)} for x in users.values() if str(x.get("referredBy") or "") == str(u.get("user_id"))][:30],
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

    def handle_post(self, path, body, tg, users, u, idem_key=""):
        uid = tg["id"]

        if path == "/api/challenge/create":
            to_raw = str(body.get("to") or "").strip()
            to_uid, _ = find_user_by_id_or_username(users, to_raw) if to_raw else ("", None)
            try:
                amount = int(body.get("amount") or 100)
            except Exception:
                amount = 100
            amount = max(50, min(1000, amount))
            code = uuid.uuid4().hex[:6].upper()
            with CHALLENGE_LOCK:
                CHALLENGES[code] = {"from": uid, "to": to_uid or "", "amount": amount, "accepted_by": "", "created_at": int(time.time())}
            self.reply(u, users, {"code": code, "message": f"تم إنشاء التحدي · الكود: {code}"}, save=False)
            return

        if path == "/api/challenge/accept":
            code = str(body.get("code") or "").strip().upper()
            from_raw = str(body.get("from") or "").strip()
            from_uid, _ = find_user_by_id_or_username(users, from_raw) if from_raw else ("", None)
            with CHALLENGE_LOCK:
                ch = CHALLENGES.get(code) if code else None
                if not ch and from_uid:
                    ch = next((v for v in CHALLENGES.values() if v.get("from") == from_uid and not v.get("accepted_by")), None)
                if not ch or ch.get("from") == uid:
                    self.fail(u, "challenge_not_found")
                    return
                if ch.get("to") and ch.get("to") != uid:
                    self.fail(u, "forbidden")
                    return
                ch["accepted_by"] = uid
            self.reply(u, users, {"message": "تم قبول التحدي ✅"}, save=False)
            return

        if path == "/api/challenge/settle":
            with CHALLENGE_LOCK:
                ch = next((k for k, v in CHALLENGES.items() if uid in (v.get("from"), v.get("accepted_by")) and v.get("accepted_by")), None)
                if not ch:
                    self.fail(u, "not_ready")
                    return
                data = CHALLENGES.pop(ch)
            got = earn(u, min(100, int(data.get("amount") or 50) // 2), "نتيجة تحدي")
            self.reply(u, users, {"reward": got, "message": f"⚔️ +{got} نتيجة التحدي"})
            return

        if path == "/api/duo/create":
            partner_raw = str(body.get("partner_id") or "").strip()
            partner_id, _ = find_user_by_id_or_username(users, partner_raw)
            if not partner_id or partner_id == uid:
                self.fail(u, "invalid_partner_id")
                return
            now = int(time.time())
            key = _duo_key(uid, partner_id)
            with DUO_LOCK:
                chests = _load_duo_chests()
                existing = chests.get(key)
                if existing and existing.get("status") in ("pending", "active", "ready") and now <= int(existing.get("expires_at") or 0):
                    self.reply(u, users, duo_serialize(uid, existing), save=False)
                    return
                ch = {
                    "id": f"duo_{key}_{now}",
                    "a_id": uid,
                    "b_id": partner_id,
                    "status": "pending",
                    "created_at": now,
                    "expires_at": now + DUO_CHEST_TTL_SEC,
                    "target_taps": DUO_CHEST_TARGET_TAPS,
                    "target_trades": DUO_CHEST_TARGET_TRADES,
                    "reward_pts": DUO_CHEST_REWARD_PTS,
                    "a_taps": 0,
                    "a_trades": 0,
                    "b_taps": 0,
                    "b_trades": 0,
                    "claimed_by": [],
                }
                _save_duo_chest(key, ch)
            audit(uid, "duo_create", {"partner_id": partner_id, "chest_id": ch["id"]})
            self.reply(u, users, duo_serialize(uid, ch), save=False)
            return

        if path == "/api/duo/accept":
            chest_id = str(body.get("chest_id") or "").strip()
            now = int(time.time())
            with DUO_LOCK:
                chests = _load_duo_chests()
                target_key, target = None, None
                for k, ch in chests.items():
                    if ch.get("id") == chest_id or (uid in (ch.get("a_id"), ch.get("b_id")) and ch.get("status") == "pending"):
                        target_key, target = k, ch
                        break
                if not target:
                    self.fail(u, "duo_not_found")
                    return
                if uid != target.get("b_id"):
                    self.fail(u, "only_partner_can_accept")
                    return
                if now > int(target.get("expires_at") or 0):
                    target["status"] = "expired"
                    _save_duo_chest(target_key, target)
                    self.fail(u, "duo_expired")
                    return
                target["status"] = "active"
                _save_duo_chest(target_key, target)
                snap = dict(target)
            audit(uid, "duo_accept", {"chest_id": snap["id"]})
            self.reply(u, users, duo_serialize(uid, snap), save=False)
            return

        if path == "/api/duo/claim":
            chest_id = str(body.get("chest_id") or "").strip()
            now = int(time.time())
            with DUO_LOCK:
                chests = _load_duo_chests()
                target_key, target = None, None
                for k, ch in chests.items():
                    if ch.get("id") == chest_id or (uid in (ch.get("a_id"), ch.get("b_id")) and ch.get("status") == "ready"):
                        target_key, target = k, ch
                        break
                if not target:
                    self.fail(u, "duo_not_found")
                    return
                if uid not in (target.get("a_id"), target.get("b_id")):
                    self.fail(u, "not_member")
                    return
                if now > int(target.get("expires_at") or 0):
                    target["status"] = "expired"
                    _save_duo_chest(target_key, target)
                    self.fail(u, "duo_expired")
                    return
                if target.get("status") != "ready":
                    self.fail(u, "duo_not_ready")
                    return
                claimed = list(target.get("claimed_by") or [])
                if uid in claimed:
                    self.reply(u, users, {"already_claimed": True, **duo_serialize(uid, target)}, save=False, idem_key=idem_key)
                    return
                claimed.append(uid)
                reward = int(target.get("reward_pts") or DUO_CHEST_REWARD_PTS)
                got = earn(u, reward, f"صندوق الثنائي ({target['id']})")
                target["claimed_by"] = claimed
                if len(claimed) >= 2:
                    target["status"] = "claimed"
                _save_duo_chest(target_key, target)
                snap = dict(target)
            audit(uid, "duo_claim", {"chest_id": snap["id"], "reward": got})
            self.reply(u, users, {"reward": got, "message": f"+{got} صندوق الثنائي 🎉", **duo_serialize(uid, snap)}, save=True, idem_key=idem_key)
            return

        if path == "/api/session":
            if body.get("device"):
                u["device"] = str(body["device"])[:64]
            u["lastSeen"] = int(time.time())
            save_user(u, users)
            ws = load_withdraws()
            is_admin = is_admin_uid(uid)
            self.send_json(200, {
                "ok": True,
                "friends": [{"name": display_user(x, str(x.get("user_id") or "")), "balance": int(x.get("balance") or 0)} for x in users.values() if str(x.get("referredBy") or "") == str(uid)][:30],
                "user": u,
                "balance": int(u.get("balance") or 0),
                "botUsername": BOT_USERNAME,
                "channel": CHANNEL_USERNAME,
                "minWithdraw": MIN_WITHDRAW,
                "pointsPerUsdt": POINTS_PER_USDT,
                "nextCheckinReward": next_checkin(u),
                "spin": spin_info(u),
                "mysteryBox": box_info(u),
                "dailyChallenge": challenge_info(u),
                "rank": rank_info(u["balance"]),
                "achievements": achievements(u),
                "upgradeCosts": upgrade_costs(u),
                "level": level_info(u),
                "league": league_info(u),
                "badges": badges_info(u),
                "themes": themes_info(u),
                "events": live_events(users),
                "online": len([x for x in users.values() if int(time.time()) - int(x.get("lastSeen") or 0) < 3600]),
                "isAdmin": is_admin,
                "admin": admin_stats(users) if is_admin else None,
                "ledger": (u.get("ledger") or [])[:20],
                "tournament": sorted([{"name": display_user(x, str(x.get("user_id") or "")), "profit": int(x.get("weekTradeProfit") or 0)} for x in users.values() if int(x.get("weekTradeProfit") or 0) > 0], key=lambda z: -z["profit"])[:5],
                "winsToday": int(u.get("winsToday") or 0) if u.get("winsDate") == today_str() else 0,
                "title": title_of(u),
                "surprise": surprise_info(u),
                "weekend": is_weekend(),
                "channel2": CHANNEL2,
                "announcement": load_settings().get("announcement", ""),
                "maintenance": bool(load_settings().get("maintenance")),
                "publicWithdraws": [{"name": str(w.get("user_name") or w.get("name") or "لاعب")[:3] + "***", "amount": w.get("amount"), "status": w.get("status") or "قيد المراجعة"} for w in ws[:5]],
                "withdraws": user_withdraws(ws, uid),
            })
            return

        if path == "/api/ad/challenge":
            if int(u.get("adsToday") or 0) >= DAILY_AD_LIMIT:
                self.fail(u, "ad_limit_reached")
                return
            self.send_json(200, {"ok": True, "adToken": issue_ad(uid, body.get("purpose") or "general")})
            return

        if path == "/api/tap":
            clicks = max(1, min(40, int(body.get("taps") or 1)))
            mult = 2 if time.time() < float(u.get("turboUntil") or 0) else 1
            applied = clicks * mult
            stage = int(u["currentStage"])
            goal = stage * int(u["stageStep"])
            if int(u["stageClicks"]) + applied >= goal:
                u["stageClicks"] = goal
                if not isinstance(u.get("pendingStageBurst"), dict):
                    u["pendingStageBurst"] = {"stageNumber": stage, "stageGoal": goal}
            else:
                u["stageClicks"] = int(u["stageClicks"]) + applied
            u["clicks"] = int(u.get("clicks") or 0) + applied
            u["dailyTaps"] = int(u.get("dailyTaps") or 0) + applied
            duo_track_progress(uid, taps_inc=applied)
            self.reply(u, users, {"appliedTaps": applied})
            return

        if path == "/api/turbo/activate":
            if not ad_ok(u, body, uid, "turbo"):
                self.fail(u, "ad_not_verified")
                return
            count_ad(u)
            u["turboUntil"] = time.time() + 30
            self.reply(u, users, {"message": "🚀 توربو نشط 30 ثانية"})
            return

        if path == "/api/stage-burst/claim":
            pending = u.get("pendingStageBurst")
            if not isinstance(pending, dict):
                self.fail(u, "no_pending_burst")
                return
            if not ad_ok(u, body, uid, "stage_burst"):
                self.fail(u, "ad_not_verified")
                return
            stage = int(pending.get("stageNumber") or 1)
            base = stage_reward(stage)
            boss = 30 if stage % 3 == 0 else 0
            streak = int(u.get("dailyBurstStreak") or 0) + 1
            u["dailyBurstStreak"] = streak
            sb = 20 if streak == 3 else 40 if streak == 5 else 0
            total = base + boss + sb
            u.update(pendingStageBurst=None, currentStage=stage + 1, stageClicks=0, lastStageBurstReward=base + boss, lastStageBurstDoubled=False)
            count_ad(u)
            got = earn(u, total, "انفجار مرحلة")
            self.reply(u, users, {"reward": got, "message": f"+{got} نقطة"})
            return

        if path == "/api/stage-burst/double-ad":
            bonus = int(u.get("lastStageBurstReward") or 0)
            if u.get("lastStageBurstDoubled") or bonus <= 0:
                self.fail(u, "cannot_double")
                return
            if not ad_ok(u, body, uid, "double_burst"):
                self.fail(u, "ad_not_verified")
                return
            u["lastStageBurstDoubled"] = True
            count_ad(u)
            got = earn(u, bonus, "مضاعفة مرحلة")
            self.reply(u, users, {"reward": got, "message": f"+{got} نقطة"})
            return

        if path == "/api/spin":
            wheel_refill(u)
            if int(u.get("freeSpinsToday") or 0) <= 0:
                self.fail(u, "no_spins")
                return
            u["freeSpinsToday"] -= 1
            u["dailySpinsCount"] = int(u.get("dailySpinsCount") or 0) + 1
            if not u.get("wheelMilestoneReady"):
                u["wheelMilestoneSpins"] = min(5, int(u.get("wheelMilestoneSpins") or 0) + 1)
                if u["wheelMilestoneSpins"] >= 5:
                    u["wheelMilestoneReady"] = True
            idx, prize = pick_wheel()
            bonus, note = surprise()
            total = earn(u, prize["coins"] + bonus, "عجلة الحظ")
            self.reply(u, users, {"prize": prize, "prizeIndex": idx, "reward": total, "message": f"+{total} نقطة" + (f" ({note})" if note else "")})
            return

        if path == "/api/spin/grant-ad":
            if int(u.get("adSpinsEarnedToday") or 0) >= int(u["adSpinCap"]):
                self.fail(u, "ad_spin_limit")
                return
            if not ad_ok(u, body, uid, "ad_spin"):
                self.fail(u, "ad_not_verified")
                return
            count_ad(u)
            u["adSpinsEarnedToday"] = int(u.get("adSpinsEarnedToday") or 0) + 1
            u["freeSpinsToday"] = int(u.get("freeSpinsToday") or 0) + 1
            self.reply(u, users, {"message": "لفة إضافية ✅"})
            return

        if path == "/api/spin/claim-milestone":
            if not spin_info(u)["milestoneReady"]:
                self.fail(u, "milestone_not_ready")
                return
            if not ad_ok(u, body, uid, "wheel_milestone"):
                self.fail(u, "ad_not_verified")
                return
            u.update(wheelMilestoneReady=False, wheelMilestoneSpins=0)
            count_ad(u)
            got = earn(u, WHEEL_MILESTONE_REWARD, "جائزة 5 لفات")
            self.reply(u, users, {"reward": got, "message": f"+{got} نقطة"})
            return

        if path == "/api/mystery-box/open":
            if not box_info(u)["ready"]:
                self.fail(u, "box_not_ready")
                return
            bonus, _ = surprise(15, 5, 15)
            reward = 30 + bonus
            u.update(boxOpenedToday=True, lastBoxCoinsReward=reward)
            got = earn(u, reward, "صندوق اليوم")
            self.reply(u, users, {"reward": got, "message": f"+{got} نقطة"})
            return

        if path == "/api/mystery-box/double-ad":
            bonus = int(u.get("lastBoxCoinsReward") or 0)
            if not box_info(u)["canDoubleWithAd"]:
                self.fail(u, "cannot_double_box")
                return
            if not ad_ok(u, body, uid, "double_box"):
                self.fail(u, "ad_not_verified")
                return
            u["boxDoubledToday"] = True
            count_ad(u)
            got = earn(u, bonus, "مضاعفة الصندوق")
            self.reply(u, users, {"reward": got, "message": f"+{got} نقطة"})
            return

        if path == "/api/daily-challenge/claim":
            ch = challenge_info(u)
            if ch["claimed"] or not ch["completed"]:
                self.fail(u, "challenge_not_ready")
                return
            bonus, _ = surprise(15, 3, 10)
            reward = DAILY_CHALLENGE_REWARD + bonus
            u["dailyChallengeClaimedDate"] = today_str()
            got = earn(u, reward, "تحدي اليوم")
            self.reply(u, users, {"reward": got, "message": f"+{got} نقطة"})
            return

        if path == "/api/daily-luck-card/claim":
            if u.get("dailyLuckCardClaimedDate") == today_str():
                self.fail(u, "already_claimed")
                return
            bonus, _ = surprise(15, 3, 10)
            reward = DAILY_LUCK_CARD_REWARD + bonus
            u["dailyLuckCardClaimedDate"] = today_str()
            got = earn(u, reward, "بطاقة الحظ")
            self.reply(u, users, {"reward": got, "message": f"🃏 +{got} نقطة"})
            return

        if path == "/api/trade/state":
            lo = u.get("limitOrder")
            if lo and lo.get("asset") in ASSETS and int(lo.get("duration") or 0) in PAYOUT_BY_DURATION:
                price = market_tick(lo["asset"])["price"]
                hit = price >= lo["target"] if lo.get("above") else price <= lo["target"]
                if hit and u["balance"] >= lo["amount"] and len(u.get("pendingTrades") or []) < MAX_OPEN_TRADES:
                    u["balance"] -= lo["amount"]
                    log_move(u, -lo["amount"], "أمر معلق")
                    u["limitOrder"] = None
                    u.setdefault("pendingTrades", []).append({
                        "id": uuid.uuid4().hex, "asset": lo["asset"], "direction": lo["direction"],
                        "amount": lo["amount"], "entryPrice": price, "openedAt": int(time.time()),
                        "expiresAt": int(time.time()) + lo["duration"], "duration": lo["duration"],
                        "payoutRate": PAYOUT_BY_DURATION[lo["duration"]],
                    })
                    save_user(u, users)
            won = int(u.get("tradesWon") or 0)
            lost = int(u.get("tradesLost") or 0)
            self.send_json(200, {
                "ok": True,
                "assets": trade_state_payload(body.get("asset") or "EURUSD", body.get("tf") or 15),
                "payouts": PAYOUT_BY_DURATION,
                "maxOpen": MAX_OPEN_TRADES,
                "pendingTrades": u.get("pendingTrades") or [],
                "tradeHistory": (u.get("tradeHistory") or [])[:10],
                "topTrades": top_trades(users, u.get("user_id")),
                "stats": {"won": won, "lost": lost, "winRate": round(won * 100 / (won + lost)) if won + lost else 0},
                "user": u,
                "balance": int(u.get("balance") or 0),
            })
            return

        if path == "/api/trade/open":
            asset = str(body.get("asset") or "EURUSD")
            direction = str(body.get("direction") or "")
            try:
                amount = int(body.get("amount") or 0)
                duration = int(body.get("duration") or 30)
            except Exception:
                amount, duration = 0, 30
            if len(u.get("pendingTrades") or []) >= MAX_OPEN_TRADES:
                self.fail(u, "max_trades_open")
                return
            if asset not in ASSETS or direction not in ("up", "down") or duration not in PAYOUT_BY_DURATION or amount < TRADE_MIN or amount > TRADE_MAX or u["balance"] < amount:
                self.fail(u, "invalid_trade")
                return
            price = market_tick(asset)["price"]
            now_ts = int(time.time())
            pre_bal = int(u["balance"])
            u["balance"] = pre_bal - amount
            log_move(u, -amount, "فتح صفقة")
            boost_bonus = 0.05 if u.pop("tradeBoost", False) else 0.0
            vip_bonus = 0.02 if pre_bal >= 25000 else (0.01 if pre_bal >= 10000 else 0.0)
            tr = {
                "id": uuid.uuid4().hex[:8], "asset": asset, "direction": direction,
                "amount": amount, "duration": duration,
                "payoutRate": PAYOUT_BY_DURATION[duration] + boost_bonus + vip_bonus,
                "entryPrice": price, "openedAt": now_ts, "expiresAt": now_ts + duration,
            }
            u["pendingTrades"] = (u.get("pendingTrades") or []) + [tr]
            duo_track_progress(uid, trades_inc=1)
            self.reply(u, users, {"message": "تم فتح الصفقة", "pendingTrades": u["pendingTrades"], "assets": trade_state_payload(asset)}, idem_key=idem_key)
            return

        if path == "/api/trade/settle":
            open_trades = list(u.get("pendingTrades") or [])
            now = time.time()
            expired = [t for t in open_trades if now >= float(t.get("expiresAt") or 0)]
            still = [t for t in open_trades if now < float(t.get("expiresAt") or 0)]
            if not expired:
                self.send_json(200, {"ok": False, "error": "not_expired", "pendingTrades": still, "assets": trade_state_payload(body.get("asset") or "EURUSD", body.get("tf") or 15), "user": u, "balance": int(u.get("balance") or 0)})
                return
            results = []
            for tr in expired:
                exit_price = market_tick(tr["asset"])["price"]
                entry = tr["entryPrice"]
                rate = float(tr.get("payoutRate") or 0.8)
                amt = max(0, int(tr.get("amount") or 0))
                if exit_price == entry:
                    result, payout = "draw", amt
                elif (exit_price > entry) == (tr["direction"] == "up"):
                    result = "win"
                    payout = int(amt * (1 + rate))
                    u["tradesWon"] = int(u.get("tradesWon") or 0) + 1
                else:
                    result, payout = "lose", 0
                    u["tradesLost"] = int(u.get("tradesLost") or 0) + 1
                    if int(u.get("tradesWon") or 0) + int(u.get("tradesLost") or 0) <= 3:
                        payout, result = amt, "protected"
                u["balance"] += payout
                if payout > 0:
                    log_move(u, payout, "تسوية صفقة")
                closed_item = {**tr, "exitPrice": exit_price, "result": result, "payout": payout, "closedAt": int(now)}
                results.append(closed_item)
                if result == "win":
                    pay_referrer(u, users, max(0, payout - amt))
                    u["lastWinProfit"] = max(0, payout - amt)
                    u["lastWinAt"] = int(now)
                    record_win_feed(uid, u.get("name"), closed_item)
            u["pendingTrades"] = still
            u["tradeHistory"] = (results + (u.get("tradeHistory") or []))[:20]
            net = sum(int(r.get("payout") or 0) - int(r.get("amount") or 0) for r in results)
            if u.get("winsDate") != today_str():
                u["winsDate"] = today_str()
                u["winsToday"] = 0
            u["winsToday"] = int(u.get("winsToday") or 0) + len([r for r in results if r["result"] == "win"])
            u["weekTradeProfit"] = int(u.get("weekTradeProfit") or 0) + net
            self.reply(u, users, {"message": ("ربحت +" if net > 0 else "النتيجة ") + str(net) + " نقطة", "tradeResults": results, "pendingTrades": still, "assets": trade_state_payload(body.get("asset") or "EURUSD", body.get("tf") or 15)})
            return

        if path == "/api/trade/close-early":
            pend = list(u.get("pendingTrades") or [])
            if not pend:
                self.fail(u, "no_trade")
                return
            tr = pend.pop(0)
            price = market_tick(tr["asset"])["price"]
            winning = (price > tr["entryPrice"]) == (tr["direction"] == "up") and price != tr["entryPrice"]
            total = max(1, tr["expiresAt"] - tr.get("openedAt", tr["expiresAt"] - 30))
            left = max(0, tr["expiresAt"] - time.time())
            frac = 1 - left / total
            amt = max(0, int(tr.get("amount") or 0))
            payout = int(amt * (1 + float(tr.get("payoutRate") or 0.8) * frac)) if winning else int(amt * (1 - frac) * 0.5)
            u["balance"] += payout
            log_move(u, payout, "إغلاق مبكر")
            u["pendingTrades"] = pend
            if winning:
                u["tradesWon"] = int(u.get("tradesWon") or 0) + 1
            else:
                u["tradesLost"] = int(u.get("tradesLost") or 0) + 1
            u["weekTradeProfit"] = int(u.get("weekTradeProfit") or 0) + (payout - amt)
            self.reply(u, users, {"message": f"إغلاق مبكر: +{payout}", "payout": payout})
            return

        if path == "/api/admin/withdraw-decide":
            if not is_admin_uid(uid):
                self.fail(u, "forbidden")
                return
            wid = str(body.get("id") or "")
            decision = str(body.get("decision") or "")
            reason = str(body.get("reason") or "")
            if decision not in ("approved", "rejected"):
                self.fail(u, "invalid_decision")
                return

            used_rpc = False
            rpc_data = {}
            owner_id = ""
            amount_val = 0
            if supa_on():
                ok_rpc, rpc_res = supa_rpc("decide_withdraw_rpc", {
                    "p_withdraw_id": wid,
                    "p_admin_id": str(uid),
                    "p_decision": decision,
                    "p_reason": reason,
                })
                rpc_data = rpc_res if isinstance(rpc_res, dict) else {}
                if ok_rpc:
                    used_rpc = True
                    if not rpc_data.get("ok"):
                        err_msg = rpc_data.get("error") or "rpc_rejected"
                        tg_send(ADMIN_ID, f"⚠️ رفض/خطأ RPC قرار سحب: {wid} | {err_msg}")
                        self.fail(u, err_msg)
                        return
                    amount_val = int(rpc_data.get("amount") or 0)
                else:
                    tg_send(ADMIN_ID, f"⚠️ فشل اتصال RPC قرار سحب: {wid}")

            with WITHDRAW_LOCK:
                items = load_withdraws()
                item = next((w for w in items if str(w.get("id")) == wid), None)
                if not used_rpc:
                    if not item:
                        self.fail(u, "not_found")
                        return
                    if item.get("status") not in (None, "pending", "قيد المراجعة"):
                        self.fail(u, "already_decided")
                        return
                    item["status"] = decision
                    save_withdraw(item, items)
                elif item:
                    item["status"] = decision
                    items_sorted = [item] + [x for x in items if str(x.get("id")) != wid]
                    write_json(WITHDRAWS_FILE, items_sorted[:2000])
                owner_id = str((item or {}).get("user_id") or rpc_data.get("user_id") or "")
                if not amount_val:
                    amount_val = int((item or {}).get("amount") or 0)

            audit(uid, "withdraw_decide", {"id": wid, "decision": decision, "rpc": used_rpc})
            if decision == "rejected" and owner_id:
                with user_lock(owner_id):
                    owner = get_user(users, owner_id, create=False)
                    if owner:
                        prev_bal = int(owner.get("balance") or 0)
                        if not used_rpc:
                            owner["balance"] = prev_bal + amount_val
                            log_move(owner, amount_val, "استرجاع سحب مرفوض")
                        else:
                            cloud_bal = rpc_data.get("balance")
                            if cloud_bal is None:
                                cloud_owner = load_cloud_user(owner_id)
                                cloud_bal = cloud_owner.get("balance") if isinstance(cloud_owner, dict) else None
                            if cloud_bal is not None:
                                new_bal = int(cloud_bal)
                                if new_bal != prev_bal:
                                    log_move(owner, new_bal - prev_bal, "مزامنة استرجاع سحب")
                                owner["balance"] = new_bal
                            else:
                                owner["balance"] = prev_bal + amount_val
                                log_move(owner, amount_val, "استرجاع سحب مرفوض")
                        save_user(owner, users)
                tg_send(owner_id, f"❌ تم رفض طلب السحب ({amount_val} نقطة) وإرجاع الرصيد إلى حسابك.")
            elif decision == "approved" and owner_id:
                tg_send(owner_id, f"✅ تمت الموافقة على طلب السحب ({amount_val} نقطة).")
            self.reply(u, users, {"message": "تم: " + decision, "admin": admin_stats(users)})
            return

        if path == "/api/admin/broadcast":
            if not is_admin_uid(uid):
                self.fail(u, "forbidden")
                return
            text = str(body.get("text") or "").strip()[:500]
            if not text or not BOT_TOKEN:
                self.fail(u, "empty")
                return
            targets = list(users.keys())[:500]
            def _send_all():
                for idx, t in enumerate(targets):
                    tg_send(t, text)
                    if (idx + 1) % 25 == 0:
                        time.sleep(1.0)
            threading.Thread(target=_send_all, daemon=True).start()
            audit(uid, "broadcast", {"queued": len(targets)})
            self.reply(u, users, {"message": f"تمت جدولة الإرسال لـ {len(targets)} مستخدم 📣"})
            return

        if path == "/api/withdraw":
            method = str(body.get("method") or "").lower()
            wallet = str(body.get("wallet") or "").strip()
            try:
                amount = int(body.get("amount") or 0)
            except Exception:
                amount = 0
            if method not in ("binance", "ccp") or len(wallet) < 4 or amount < MIN_WITHDRAW or u["balance"] < amount:
                self.fail(u, "invalid_amount_or_balance")
                return
            if int(u.get("totalAdsWatched") or 0) < MIN_ADS_FOR_WITHDRAW:
                self.fail(u, "ads_requirement_not_met")
                return
            if int(u.get("refCount") or 0) < MIN_REFS_FOR_WITHDRAW:
                self.fail(u, "refs_requirement_not_met")
                return
            fee = int(amount * 0.02) if body.get("fast") else 0
            net_amount = max(0, amount - fee)
            withdraw_id = f"wd_{uuid.uuid4().hex}"
            idem_rpc = idem_key or f"{uid}:{method}:{wallet}:{amount}:{int(time.time()) // 30}"
            item = {
                "id": withdraw_id,
                "user_id": uid,
                "user_name": display_user(u, str(uid)),
                "username": u.get("username") or "",
                "method": method,
                "wallet": wallet,
                "amount": amount,
                "fee": fee,
                "fast": bool(fee),
                "usdt_amount": round(net_amount / POINTS_PER_USDT, 3),
                "dzd_amount": round(net_amount / POINTS_PER_USDT * DZD_PER_USDT) if method == "ccp" else None,
                "status": "pending",
                "created_at": int(time.time()),
            }

            if supa_on():
                ok_rpc, rpc_res = supa_rpc("request_withdraw_rpc", {
                    "p_withdraw_id": withdraw_id,
                    "p_user_id": str(uid),
                    "p_amount": int(amount),
                    "p_method": method,
                    "p_address": wallet,
                    "p_idempotency_key": str(idem_rpc),
                })
                rpc_data = rpc_res if isinstance(rpc_res, dict) else {}
                if not ok_rpc or not rpc_data.get("ok"):
                    err_msg = rpc_data.get("error") or "withdraw_rpc_failed"
                    tg_send(ADMIN_ID, f"withdraw RPC failed: {withdraw_id} | {err_msg}")
                    self.fail(u, err_msg)
                    return

                new_bal = rpc_data.get("balance")
                if new_bal is not None:
                    u["balance"] = int(new_bal)
                else:
                    u["balance"] = max(0, int(u["balance"]) - amount)
                log_move(u, -amount, "سحب" + (" سريع" if fee else ""))
                save_withdraw(item)
            else:
                prev_bal = int(u["balance"])
                u["balance"] = prev_bal - amount
                log_move(u, -amount, "سحب" + (" سريع" if fee else ""))
                if not save_withdraw(item):
                    u["balance"] = prev_bal
                    if u.get("ledger"):
                        u["ledger"].pop(0)
                    save_user(u, users)
                    self.fail(u, "withdraw_save_failed")
                    return

            audit(uid, "withdraw_request", {"id": item["id"], "amount": amount, "method": method})
            if ADMIN_ID and BOT_TOKEN:
                threading.Thread(
                    target=tg_send,
                    args=(ADMIN_ID, f"💸 طلب سحب جديد\n{display_user(u, str(uid))} · {amount} نقطة · {method}" + (" ⚡سريع" if fee else "")),
                    daemon=True,
                ).start()
            self.reply(u, users, {"withdraw": item, "message": "تم إرسال السحب ✅"}, idem_key=idem_key)
            return

        if path == "/api/weekly-mission/claim":
            if int(u.get("weekAds") or 0) < 30 or u.get("weeklyClaimedWeek") == week_key():
                self.fail(u, "not_ready")
                return
            u["weeklyClaimedWeek"] = week_key()
            got = earn(u, 300, "مهمة أسبوعية")
            self.reply(u, users, {"reward": got, "message": "+" + str(got) + " مهمة أسبوعية ✅"})
            return
        if path == "/api/surprise/claim":
            if not surprise_info(u)["available"]:
                self.fail(u, "not_available")
                return
            u["surpriseDate"] = today_str()
            got = earn(u, 40, "صندوق المفاجأة")
            self.reply(u, users, {"reward": got, "message": "🎁 صندوق المفاجأة +" + str(got)})
            return
        if path == "/api/channel2/claim":
            if not CHANNEL2 or u.get("channel2Claimed"):
                self.fail(u, "not_available")
                return
            u["channel2Claimed"] = True
            got = earn(u, 30, "مهمة القناة الثانية")
            self.reply(u, users, {"reward": got, "message": "+" + str(got) + " مهمة القناة الثانية"})
            return
        if path == "/api/trade-mission/claim":
            if u.get("winsDate") != today_str() or int(u.get("winsToday") or 0) < 3 or u.get("tradeMissionDate") == today_str():
                self.fail(u, "not_ready")
                return
            u["tradeMissionDate"] = today_str()
            got = earn(u, 50, "مهمة تداول")
            self.reply(u, users, {"reward": got, "message": "+" + str(got) + " مهمة تداول ✅"})
            return
        if path == "/api/price-alert":
            asset = str(body.get("asset") or "")
            try:
                target = float(body.get("target") or 0)
            except Exception:
                target = 0
            if asset not in ASSETS or target <= 0:
                self.fail(u, "invalid_alert")
                return
            u["priceAlert"] = {"asset": asset, "target": target, "above": target >= market_tick(asset)["price"]}
            self.reply(u, users, {"message": "🔔 تم ضبط التنبيه لـ " + ASSETS[asset]["name"]})
            return
        if path == "/api/trade/limit":
            asset = str(body.get("asset") or "")
            direction = str(body.get("direction") or "")
            try:
                amount = int(body.get("amount") or 0)
                target = float(body.get("target") or 0)
                duration = int(body.get("duration") or 30)
            except Exception:
                amount, target, duration = 0, 0, 30
            if asset not in ASSETS or direction not in ("up", "down") or amount < TRADE_MIN or amount > TRADE_MAX or target <= 0 or duration not in PAYOUT_BY_DURATION:
                self.fail(u, "invalid_limit")
                return
            u["limitOrder"] = {"asset": asset, "direction": direction, "amount": amount, "target": target, "duration": duration, "above": target >= market_tick(asset)["price"]}
            self.reply(u, users, {"message": "📌 تم حفظ الأمر المعلق"})
            return
        if path == "/api/streak-freeze/buy":
            if u["balance"] < 100:
                self.fail(u, "no_balance")
                return
            u["balance"] -= 100
            log_move(u, -100, "تجميد سلسلة")
            u["streakFreeze"] = int(u.get("streakFreeze") or 0) + 1
            self.reply(u, users, {"message": "🧊 تم تفعيل تجميد السلسلة"})
            return
        if path == "/api/gift":
            to_raw = str(body.get("to") or "").strip()
            try:
                amount = int(body.get("amount") or 0)
            except Exception:
                amount = 0
            to_uid, target = find_user_by_id_or_username(users, to_raw)
            if not target or not to_uid or to_uid == str(uid) or amount < 10 or u["balance"] < amount:
                self.fail(u, "invalid_gift")
                return
            prev_sender_bal = int(u["balance"])
            prev_target_bal = int(target.get("balance") or 0)
            u["balance"] = prev_sender_bal - amount
            target["balance"] = prev_target_bal + amount
            log_move(u, -amount, f"هدية إلى {display_user(target, to_uid)}")
            log_move(target, amount, f"هدية من {display_user(u, str(uid))}")
            if not save_user(target, users):
                u["balance"] = prev_sender_bal
                target["balance"] = prev_target_bal
                if u.get("ledger"):
                    u["ledger"].pop(0)
                if target.get("ledger"):
                    target["ledger"].pop(0)
                self.fail(u, "gift_save_failed")
                return
            audit(uid, "gift", {"to": to_uid, "to_username": target.get("username"), "amount": amount})
            tg_send(to_uid, f"🎁 وصلتك هدية {amount} نقطة من {display_user(u, str(uid))}")
            self.reply(u, users, {"message": f"🎁 تم إرسال الهدية إلى {display_user(target, to_uid)}"}, idem_key=idem_key)
            return
        if path == "/api/admin/settings":
            if not is_admin_uid(uid):
                self.fail(u, "forbidden")
                return
            st = load_settings()
            if "announcement" in body:
                st["announcement"] = str(body.get("announcement") or "")[:200]
            if "maintenance" in body:
                st["maintenance"] = bool(body.get("maintenance"))
            save_settings(st)
            audit(uid, "settings", st)
            self.reply(u, users, {"message": "تم الحفظ ✅", "announcement": st.get("announcement", "")})
            return
        if path == "/api/admin/backup":
            if not is_admin_uid(uid):
                self.fail(u, "forbidden")
                return
            self.send_json(200, {"ok": True, "backup": {k: {"name": v.get("name"), "username": v.get("username"), "balance": v.get("balance")} for k, v in users.items()}})
            return
        if path == "/api/admin/ban":
            if not is_admin_uid(uid):
                self.fail(u, "forbidden")
                return
            to_uid, target = find_user_by_id_or_username(users, str(body.get("to") or ""))
            if not target or not to_uid:
                self.fail(u, "not_found")
                return
            target["banned"] = not target.get("banned")
            save_user(target, users)
            audit(uid, "ban", {"to": to_uid, "banned": target["banned"]})
            self.reply(u, users, {"message": ("🚫 حظر " if target["banned"] else "✅ رفع الحظر عن ") + display_user(target, to_uid)})
            return
        if path == "/api/goal/claim":
            today_earn = sum(x["amount"] for x in (u.get("ledger") or []) if x["amount"] > 0 and datetime.fromtimestamp(x["at"], tz=DZ).strftime("%Y-%m-%d") == today_str())
            if today_earn < 500 or u.get("goalDate") == today_str():
                self.fail(u, "not_ready")
                return
            u["goalDate"] = today_str()
            got = earn(u, 100, "هدف يومي")
            self.reply(u, users, {"message": f"+{got} هدف اليوم 🎯"})
            return
        if path == "/api/quest/claim":
            stage = int(u.get("questStage") or 0)
            needs = [3, 10, 25, 50, 100]
            if stage >= len(needs) or int(u.get("totalAdsWatched") or 0) + int(u.get("tradesWon") or 0) < needs[stage]:
                self.fail(u, "not_ready")
                return
            prize = 50 * (stage + 1)
            u["questStage"] = stage + 1
            got = earn(u, prize, "مهمة متسلسلة")
            self.reply(u, users, {"message": f"+{got} مرحلة {stage + 1} ✅"})
            return
        if path == "/api/weekly-wheel":
            wk = week_key()
            if u.get("weeklyWheelWeek") == wk:
                self.fail(u, "already")
                return
            u["weeklyWheelWeek"] = wk
            prize = _rng.choice([100, 150, 200, 300, 500])
            got = earn(u, prize, "عجلة أسبوعية")
            self.reply(u, users, {"message": f"🎡 +{got} من العجلة الأسبوعية"})
            return
        if path == "/api/challenge7/claim":
            if int(u.get("checkinStreak") or 0) < 7 or u.get("challenge7Date") == today_str():
                self.fail(u, "not_ready")
                return
            u["challenge7Date"] = today_str()
            got = earn(u, 400, "تحدي 7 أيام")
            self.reply(u, users, {"message": f"+{got} صندوق 7 أيام 📦"})
            return
        if path == "/api/copy-info":
            ranked = sorted(users.values(), key=lambda x: int(x.get("tradesWon") or 0), reverse=True)
            top = ranked[0] if ranked else {}
            hist = (top.get("tradeHistory") or [])[:5]
            self.reply(u, users, {"copyName": top.get("name") or "المتصدر", "copyTrades": hist}, save=False)
            return
        if path == "/api/tournament/claim":
            wk = week_key()
            if u.get("tournamentWeek") == wk:
                self.fail(u, "already")
                return
            ranked = sorted(users.values(), key=lambda x: int(x.get("balance") or 0) - int(x.get("weekStartBalance") or 0), reverse=True)
            ids = [str(x.get("user_id")) for x in ranked]
            pos = ids.index(str(uid)) if str(uid) in ids else 99
            prize = [500, 300, 150][pos] if pos < 3 else 0
            if not prize:
                self.fail(u, "not_ready")
                return
            u["tournamentWeek"] = wk
            got = earn(u, prize, "بطولة أسبوعية")
            self.reply(u, users, {"message": f"🏆 مركز {pos + 1} +{got}"})
            return
        if path == "/api/random-box":
            if int(time.time()) - int(u.get("randomBoxAt") or 0) < 3600:
                self.fail(u, "already")
                return
            u["randomBoxAt"] = int(time.time())
            prize = _rng.choice([30, 50, 80, 120])
            got = earn(u, prize, "صندوق مفاجئ")
            self.reply(u, users, {"message": f"🎁 +{got} من الصندوق المفاجئ"})
            return
        if path == "/api/stars/invoice":
            pack = int(body.get("pack") or 0)
            packs = {50: 5000, 120: 15000, 250: 40000}
            if pack not in packs or not BOT_TOKEN:
                self.fail(u, "invalid")
                return
            try:
                data = json.dumps({"title": f"{packs[pack]} نقطة DiGa", "description": "نقاط داخل البوت", "payload": f"points:{uid}:{packs[pack]}", "currency": "XTR", "prices": [{"label": "نقاط", "amount": pack}]}).encode()
                req = urllib.request.Request(f"https://api.telegram.org/bot{BOT_TOKEN}/createInvoiceLink", data=data, headers={"Content-Type": "application/json"})
                res = json.loads(urllib.request.urlopen(req, timeout=8).read())
                self.reply(u, users, {"invoice": res.get("result")}, save=False, idem_key=idem_key)
            except Exception:
                self.fail(u, "invoice_failed")
            return
        if path == "/api/partner/claim":
            st = load_settings()
            chan = str(st.get("partnerChannel") or "").strip().lstrip("@")
            if not chan or not BOT_TOKEN or u.get("partnerDone") == chan:
                self.fail(u, "not_ready")
                return
            ok = False
            try:
                url = f"https://api.telegram.org/bot{BOT_TOKEN}/getChatMember?chat_id=@{urllib.parse.quote(chan)}&user_id={urllib.parse.quote(str(uid))}"
                res = json.loads(urllib.request.urlopen(url, timeout=8).read())
                ok = (res.get("result") or {}).get("status") in ("member", "administrator", "creator")
            except Exception:
                ok = False
            if not ok:
                self.fail(u, "join_first")
                return
            u["partnerDone"] = chan
            got = earn(u, 200, "مهمة شريك")
            self.reply(u, users, {"message": f"+{got} مهمة الشريك 🤝"})
            return
        if path == "/api/trade/boost":
            if not ad_ok(u, body, uid, "trade_boost"):
                self.fail(u, "ad_not_verified")
                return
            count_ad(u)
            u["tradeBoost"] = True
            self.reply(u, users, {"message": "⚡ عائد +5% في صفقتك القادمة"})
            return
        if path == "/api/trade/double-win":
            if u.get("doubleDate") == today_str():
                self.fail(u, "already")
                return
            profit = int(u.get("lastWinProfit") or 0)
            if profit <= 0 or int(time.time()) - int(u.get("lastWinAt") or 0) > 3600:
                self.fail(u, "not_ready")
                return
            if not ad_ok(u, body, uid, "double_win"):
                self.fail(u, "ad_not_verified")
                return
            count_ad(u)
            bonus = min(profit, 50)
            u["doubleDate"] = today_str()
            u["lastWinProfit"] = 0
            got = earn(u, bonus, "مضاعفة ربح")
            self.reply(u, users, {"message": f"×2 +{got} نقطة 🎉"})
            return
        if path == "/api/theme":
            tid = str(body.get("theme") or "")
            if tid not in THEMES:
                self.fail(u, "invalid_theme")
                return
            owned = u.get("ownedThemes") or ["holo"]
            if tid not in owned:
                price = THEMES[tid]["price"]
                if u["balance"] < price:
                    self.fail(u, "insufficient_balance")
                    return
                u["balance"] -= price
                log_move(u, -price, "شراء ثيم")
                owned = owned + [tid]
                u["ownedThemes"] = owned
            u["theme"] = tid
            self.reply(u, users, {"message": "تم تفعيل ثيم " + THEMES[tid]["name"]})
            return
        if path == "/api/achievement/claim":
            aid = str(body.get("achievementId") or "")
            a = next((x for x in ACHIEVEMENTS_DEF if x["id"] == aid), None)
            if not a or u["claimedAchievements"].get(aid) or int(u.get(a["metric"]) or 0) < a["target"]:
                self.fail(u, "not_unlocked")
                return
            u["claimedAchievements"][aid] = True
            got = earn(u, a["reward"], "إنجاز")
            self.reply(u, users, {"reward": got, "message": f"+{got} نقطة"})
            return
        if path == "/api/upgrade":
            typ = str(body.get("type") or "")
            costs = upgrade_costs(u)
            if typ == "ad_spin_cap" and int(u["adSpinCap"]) < 7 and u["balance"] >= costs[typ]:
                u["balance"] -= costs[typ]
                log_move(u, -costs[typ], "ترقية عجلة")
                u["adSpinCap"] += 1
                self.reply(u, users, {"message": "تمت الترقية ✅"})
                return
            if typ == "stage_step" and int(u["stageStep"]) > 400 and u["balance"] >= costs[typ]:
                u["balance"] -= costs[typ]
                log_move(u, -costs[typ], "ترقية مراحل")
                u["stageStep"] -= 50
                self.reply(u, users, {"message": "تمت الترقية ✅"})
                return
            self.fail(u, "cannot_upgrade")
            return
        if path == "/api/task":
            task = str(body.get("taskId") or "")
            t = today_str()
            if task == "daily_checkin":
                if u.get("lastCheckinDate") == t:
                    self.fail(u, "already_claimed")
                    return
                gap_ok = u.get("lastCheckinDate") == yesterday_str()
                if not gap_ok and int(u.get("streakFreeze") or 0) > 0 and u.get("lastCheckinDate"):
                    u["streakFreeze"] = int(u["streakFreeze"]) - 1
                    gap_ok = True
                u["checkinStreak"] = int(u.get("checkinStreak") or 0) + 1 if gap_ok else 1
                reward = min(70, 25 + (u["checkinStreak"] - 1) * 5)
                u["lastCheckinDate"] = t
                got = earn(u, reward, "دخول يومي", apply_weekend=False)
                self.reply(u, users, {"reward": got, "message": f"+{got} نقطة"})
                return
            if task == "join_channel":
                if u["claimed"].get("join_channel"):
                    self.fail(u, "already_claimed")
                    return
                if not channel_member(uid):
                    self.fail(u, "not_channel_member", {"channel": CHANNEL_USERNAME})
                    return
                u["claimed"]["join_channel"] = True
                got = earn(u, 50, "انضمام للقناة", apply_weekend=False)
                self.reply(u, users, {"reward": got, "message": f"+{got} نقطة"})
                return
            if task == "watch_ad":
                if not ad_ok(u, body, uid, "task_watch_ad"):
                    self.fail(u, "ad_not_verified")
                    return
                count_ad(u)
                got = earn(u, 70 if int(u.get("checkinStreak") or 0) >= 3 else 50, "مشاهدة إعلان")
                pay_referrer(u, users, got)
                self.reply(u, users, {"reward": got, "message": ("+" + str(got) + " نقطة") if got else "وصلت حد الربح اليومي"})
                return
            self.fail(u, "unknown_task")
            return
        if path == "/api/referral":
            ref = str(body.get("referrerId") or "").strip()
            if not ref or ref == uid or u.get("referredBy"):
                self.fail(u, "invalid_referral")
                return
            ref_user = get_user(users, ref, create=False)
            if not ref_user:
                self.fail(u, "referrer_not_found")
                return
            if u.get("device") and u.get("device") == ref_user.get("device"):
                self.fail(u, "same_device")
                return
            u["referredBy"] = ref
            ref_user["refCount"] = int(ref_user.get("refCount") or 0) + 1
            bonus = 50 + (ref_user["refCount"] * 20 if ref_user["refCount"] in (5, 10, 25) else 0)
            ref_user["refEarn"] = int(ref_user.get("refEarn") or 0) + bonus
            ref_user["balance"] += bonus
            log_move(ref_user, bonus, "مكافأة إحالة")
            save_user(ref_user, users)
            self.reply(u, users, {"message": "تم ربط الإحالة ✅"})
            return
        self.send_json(404, {"ok": False, "error": "not_found"})


def setup_webhook():
    base = (os.environ.get("RENDER_EXTERNAL_URL") or os.environ.get("WEBHOOK_URL") or "").strip().rstrip("/")
    if not BOT_TOKEN or not base:
        return
    try:
        payload = {"url": base + "/api/telegram-webhook", "allowed_updates": ["message", "pre_checkout_query"]}
        if WEBHOOK_SECRET:
            payload["secret_token"] = WEBHOOK_SECRET
        data = json.dumps(payload).encode()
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
    print(f"[DiGa] port={PORT} supabase={'ON' if supa_on() else 'OFF'}")
    threading.Thread(target=setup_webhook, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
