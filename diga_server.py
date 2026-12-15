import hashlib
import hmac
import json
import os
import random
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from flask import Flask, jsonify, request

app = Flask(__name__)

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
CHANNEL_USERNAME = os.environ.get("CHANNEL_USERNAME", "@ayoubhub").strip()
SUPABASE_URL = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY", "").strip()
ALLOW_INSECURE_DEV = os.environ.get("ALLOW_INSECURE_DEV", "0").strip() == "1"

DB_FILE = "diga_db.json"
WITHDRAWS_FILE = "withdraws.json"

MAX_TAPS_PER_REQUEST = 25
MIN_TAP_INTERVAL_SEC = 0.15
AD_REWARD_COOLDOWN_SEC = 5
MAX_ENERGY_DEFAULT = 100
ENERGY_REGEN_PER_SEC = 0.2
DAILY_ENERGY_AD_LIMIT = 5
REFERRAL_BONUS = 100
DAILY_AD_REWARD = 25
DAILY_AD_LIMIT = 25
MIN_WITHDRAW = 2500
MIN_ADS_FOR_WITHDRAW = 5
MIN_REFS_FOR_WITHDRAW = 1

DAILY_CHECKIN_BASE = 100
DAILY_CHECKIN_STEP = 25
DAILY_CHECKIN_MAX = 250

UPGRADE_BASE_COST_POWER = 400
UPGRADE_BASE_COST_ENERGY = 300
UPGRADE_BASE_COST_SPIN_CAP = 500
ENERGY_STEP_UPGRADE = 50
MAX_CLICK_POW = 3
MAX_ENERGY_CAP = 500
DEFAULT_AD_SPIN_CAP = 3
MAX_AD_SPIN_CAP = 7

DAILY_FREE_SPINS = 1

MYSTERY_BOX_REQUIRED_TAPS = 30
MYSTERY_BOX_REWARDS = [
    {"id": "box_40", "label": "+40 نقطة", "type": "coins", "amount": 40, "weight": 45},
    {"id": "box_90", "label": "+90 نقطة", "type": "coins", "amount": 90, "weight": 25},
    {"id": "box_energy", "label": "شحن كامل للطاقة ⚡", "type": "energy", "amount": 0, "weight": 30},
]

ACHIEVEMENTS = {
    "taps_100": {"title": "أول 100 نقرة", "reward": 150, "target": 100},
    "taps_500": {"title": "500 نقرة", "reward": 300, "target": 500},
    "taps_1500": {"title": "1,500 نقرة", "reward": 600, "target": 1500},
    "power_5": {"title": "قوة نقرة 5", "reward": 200, "target": 5},
    "power_10": {"title": "قوة نقرة 10", "reward": 450, "target": 10},
    "first_ref": {"title": "أول إحالة ناجحة", "reward": 250, "target": 1},
    "refs_3": {"title": "3 إحالات ناجحة", "reward": 500, "target": 3},
}

SPIN_PRIZES = [
    {"id": "coins_25", "label": "+25 نقطة", "type": "coins", "amount": 25, "weight": 20},
    {"id": "coins_50", "label": "+50 نقطة", "type": "coins", "amount": 50, "weight": 20},
    {"id": "coins_100", "label": "+100 نقطة", "type": "coins", "amount": 100, "weight": 12},
    {"id": "coins_200", "label": "+200 نقطة", "type": "coins", "amount": 200, "weight": 6},
    {"id": "coins_350", "label": "+350 نقطة", "type": "coins", "amount": 350, "weight": 3},
    {"id": "refill_energy", "label": "شحن طاقة ⚡", "type": "energy", "amount": 0, "weight": 12},
    {"id": "coins_15", "label": "+15 نقطة", "type": "coins", "amount": 15, "weight": 8},
    {"id": "try_again", "label": "حظ أوفر", "type": "none", "amount": 0, "weight": 7},
]

TASKS = {
    "join_channel": {"title": "الانضمام إلى القناة", "reward": 150},
    "daily_checkin": {"title": "تسجيل الدخول اليومي", "reward": DAILY_CHECKIN_BASE},
    "watch_ad": {"title": "مشاهدة إعلان اليوم", "reward": DAILY_AD_REWARD},
}

_LOCKS_GUARD = threading.Lock()
_USER_LOCKS: dict[str, threading.RLock] = {}


def get_user_lock(uid: str) -> threading.RLock:
    key = str(uid)
    with _LOCKS_GUARD:
        lock = _USER_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _USER_LOCKS[key] = lock
        return lock


def today_key() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


def yesterday_key() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(time.time() - 86400))


def parse_int(value, default=None):
    try:
        if isinstance(value, bool) or value is None:
            return default
        return int(value)
    except (ValueError, TypeError):
        return default


def extract_tg_name(tg_user: dict | None, fallback: str = "لاعب") -> str:
    if not isinstance(tg_user, dict):
        return fallback
    full_name = " ".join(
        str(part).strip()
        for part in [tg_user.get("first_name", ""), tg_user.get("last_name", "")]
        if str(part).strip()
    ).strip()
    username = str(tg_user.get("username") or "").strip()
    return (full_name or username or fallback)[:60]


def calc_checkin_reward(streak: int) -> int:
    s = max(1, int(streak))
    return min(DAILY_CHECKIN_MAX, DAILY_CHECKIN_BASE + (s - 1) * DAILY_CHECKIN_STEP)


def get_upgrade_costs(rec: dict) -> tuple[int, int, int]:
    cur_pow = int(rec.get("clickPow", 1))
    cur_max_energy = int(rec.get("maxEnergy", MAX_ENERGY_DEFAULT))
    cur_spin_cap = int(rec.get("adSpinCap", DEFAULT_AD_SPIN_CAP))

    power_level = max(0, cur_pow - 1)
    energy_level = max(0, (cur_max_energy - MAX_ENERGY_DEFAULT) // ENERGY_STEP_UPGRADE)
    spin_cap_level = max(0, cur_spin_cap - DEFAULT_AD_SPIN_CAP)

    cost_power = int(UPGRADE_BASE_COST_POWER * (1.8 ** power_level))
    cost_energy = int(UPGRADE_BASE_COST_ENERGY * (1.6 ** energy_level))
    cost_spin_cap = int(UPGRADE_BASE_COST_SPIN_CAP * (1.5 ** spin_cap_level))
    return cost_power, cost_energy, cost_spin_cap


def get_spin_state(rec: dict) -> dict:
    today = today_key()
    spins_date = str(rec.get("spinsDate", today))
    same_day = spins_date == today
    free_used = int(rec.get("freeSpinsUsedToday", 0)) if same_day else 0
    ad_spins_earned = int(rec.get("adSpinsEarnedToday", 0)) if same_day else 0
    ad_spins_used = int(rec.get("adSpinsUsedToday", 0)) if same_day else 0
    spin_cap = max(DEFAULT_AD_SPIN_CAP, min(MAX_AD_SPIN_CAP, int(rec.get("adSpinCap", DEFAULT_AD_SPIN_CAP))))
    free_left = max(0, DAILY_FREE_SPINS - free_used)
    ad_left = max(0, ad_spins_earned - ad_spins_used)
    return {
        "spinsDate": today,
        "freeLeft": free_left,
        "adSpinsLeft": ad_left,
        "totalLeft": free_left + ad_left,
        "adSpinsEarnedToday": ad_spins_earned,
        "adSpinsLimit": spin_cap,
    }


def get_mystery_box_state(rec: dict) -> dict:
    today = today_key()
    same_day = str(rec.get("boxDate", today)) == today
    daily_taps = int(rec.get("dailyTaps", 0)) if same_day else 0
    opened = bool(rec.get("boxOpenedToday", False)) if same_day else False
    doubled = bool(rec.get("boxDoubledToday", False)) if same_day else False
    last_coins = int(rec.get("lastBoxCoinsReward", 0)) if same_day else 0
    return {
        "requiredTaps": MYSTERY_BOX_REQUIRED_TAPS,
        "dailyTaps": daily_taps,
        "ready": (not opened) and (daily_taps >= MYSTERY_BOX_REQUIRED_TAPS),
        "openedToday": opened,
        "doubledToday": doubled,
        "canDoubleWithAd": opened and (not doubled) and (last_coins > 0),
    }


def get_achievements_state(rec: dict) -> list[dict]:
    claimed_ach = rec.get("claimedAchievements")
    if not isinstance(claimed_ach, dict):
        claimed_ach = {}
    clicks = int(rec.get("clicks", 0))
    click_pow = int(rec.get("clickPow", 1))
    ref_count = int(rec.get("refCount", 0))

    progress_map = {
        "taps_100": clicks,
        "taps_500": clicks,
        "taps_1500": clicks,
        "power_5": click_pow,
        "power_10": click_pow,
        "first_ref": ref_count,
        "refs_3": ref_count,
    }

    result = []
    for ach_id, cfg in ACHIEVEMENTS.items():
        cur = progress_map.get(ach_id, 0)
        is_claimed = bool(claimed_ach.get(ach_id))
        result.append({
            "id": ach_id,
            "title": cfg["title"],
            "reward": cfg["reward"],
            "current": cur,
            "target": cfg["target"],
            "unlocked": cur >= cfg["target"],
            "claimed": is_claimed,
        })
    return result


def pick_weighted_reward(items: list[dict]) -> dict:
    total_w = sum(max(0, float(item.get("weight", 0))) for item in items)
    if total_w <= 0:
        return items[0]
    r = random.uniform(0, total_w)
    upto = 0.0
    for item in items:
        upto += max(0.0, float(item.get("weight", 0)))
        if r <= upto:
            return item
    return items[0]


def pick_spin_prize() -> dict:
    return pick_weighted_reward(SPIN_PRIZES)


@app.after_request
def add_cors_headers(resp):
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type, X-Telegram-Init-Data"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return resp


@app.route("/<path:_>", methods=["OPTIONS"])
@app.route("/", methods=["OPTIONS"])
def options_handler(_=""):
    return "", 204


def verify_telegram_init_data(init_data: str) -> dict | None:
    if not init_data:
        return None

    if not BOT_TOKEN:
        if not ALLOW_INSECURE_DEV:
            return None
        try:
            parsed = urllib.parse.parse_qs(init_data, keep_blank_values=True)
            raw_user = parsed.get("user", [None])[0]
            if raw_user:
                u = json.loads(raw_user)
                if isinstance(u, dict) and "id" in u:
                    return u
        except Exception:
            return None
        return None

    try:
        parsed = dict(urllib.parse.parse_qsl(init_data, strict_parsing=True))
        received_hash = parsed.pop("hash", None)
        if not received_hash:
            return None

        auth_date = int(parsed.get("auth_date", "0"))
        if abs(int(time.time()) - auth_date) > 86400:
            return None

        data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
        secret_key = hmac.new(b"WebAppData", BOT_TOKEN.encode("utf-8"), hashlib.sha256).digest()
        calculated_hash = hmac.new(
            secret_key, data_check_string.encode("utf-8"), hashlib.sha256
        ).hexdigest()

        if not hmac.compare_digest(calculated_hash, received_hash):
            return None

        user_raw = parsed.get("user")
        if not user_raw:
            return None
        user_obj = json.loads(user_raw)
        if not isinstance(user_obj, dict) or "id" not in user_obj:
            return None
        return user_obj
    except Exception:
        return None


def get_authenticated_user() -> dict | None:
    init_data = request.headers.get("X-Telegram-Init-Data", "")
    if not init_data and request.is_json:
        body = request.get_json(silent=True) or {}
        init_data = str(body.get("initData", ""))
    return verify_telegram_init_data(init_data)


def normalize_chat_id(channel: str) -> str:
    c = (channel or "").strip()
    if not c:
        return ""
    if c.startswith("https://t.me/"):
        c = c.replace("https://t.me/", "", 1).split("/")[0].split("?")[0]
    elif c.startswith("http://t.me/"):
        c = c.replace("http://t.me/", "", 1).split("/")[0].split("?")[0]
    elif c.startswith("t.me/"):
        c = c.replace("t.me/", "", 1).split("/")[0].split("?")[0]
    if c and not c.startswith("@") and not c.lstrip("-").isdigit():
        c = "@" + c
    return c


def is_user_channel_member(user_id: str) -> tuple[bool, str]:
    chat_id = normalize_chat_id(CHANNEL_USERNAME)
    if not chat_id:
        return False, "channel_not_configured"
    if not BOT_TOKEN:
        return False, "bot_token_missing"

    try:
        params = urllib.parse.urlencode({"chat_id": chat_id, "user_id": str(user_id)})
        url = f"https://api.telegram.org/bot{BOT_TOKEN}/getChatMember?{params}"
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))

        if not data.get("ok"):
            return False, "telegram_api_error"

        status = (data.get("result") or {}).get("status", "")
        if status in ("member", "administrator", "creator", "restricted"):
            return True, "ok"
        return False, "not_channel_member"
    except urllib.error.HTTPError as exc:
        print("Telegram getChatMember HTTP error:", exc.code)
        return False, "channel_check_failed"
    except Exception as exc:
        print("Telegram getChatMember error:", exc)
        return False, "channel_check_failed"


def sb_enabled() -> bool:
    return bool(SUPABASE_URL and SUPABASE_KEY)


def sb_headers() -> dict:
    return {
        "apikey": SUPABASE_KEY,
        "Authorization": f"Bearer {SUPABASE_KEY}",
        "Content-Type": "application/json",
        "Prefer": "resolution=merge-duplicates",
    }


def sb_get_user(uid: str) -> dict | None:
    if not sb_enabled():
        return None
    try:
        query = urllib.parse.quote(str(uid))
        url = f"{SUPABASE_URL}/rest/v1/users?user_id=eq.{query}&select=user_id,data"
        req = urllib.request.Request(url, headers=sb_headers(), method="GET")
        with urllib.request.urlopen(req, timeout=8) as resp:
            rows = json.loads(resp.read().decode("utf-8"))
        if not rows:
            return None
        raw_data = rows[0].get("data") or {}
        if isinstance(raw_data, str):
            raw_data = json.loads(raw_data)
        return normalize_user_record(str(uid), raw_data)
    except Exception as exc:
        print("Supabase get user error:", exc)
        return None


def sb_upsert_user(uid: str, record: dict) -> bool:
    if not sb_enabled():
        return False
    try:
        url = f"{SUPABASE_URL}/rest/v1/users?on_conflict=user_id"
        payload = json.dumps({"user_id": str(uid), "data": record}).encode("utf-8")
        req = urllib.request.Request(url, data=payload, headers=sb_headers(), method="POST")
        with urllib.request.urlopen(req, timeout=8):
            return True
    except Exception as exc:
        print("Supabase upsert user error:", exc)
        return False


def sb_list_top_users(limit: int = 20) -> list[dict]:
    if not sb_enabled():
        return []
    try:
        safe_limit = max(1, min(200, int(limit) * 5))
        url = f"{SUPABASE_URL}/rest/v1/users?select=user_id,data&limit={safe_limit}"
        req = urllib.request.Request(url, headers=sb_headers(), method="GET")
        with urllib.request.urlopen(req, timeout=8) as resp:
            rows = json.loads(resp.read().decode("utf-8"))
        out = []
        for row in rows:
            uid = str(row.get("user_id", ""))
            if not uid:
                continue
            raw_data = row.get("data") or {}
            if isinstance(raw_data, str):
                try:
                    raw_data = json.loads(raw_data)
                except Exception:
                    raw_data = {}
            out.append(normalize_user_record(uid, raw_data))
        out.sort(key=lambda item: int(item.get("balance", 0)), reverse=True)
        return out[: max(1, min(100, int(limit)))]
    except Exception as exc:
        print("Supabase list top users error:", exc)
        return []


def sb_insert_withdraw(entry: dict) -> bool:
    if not sb_enabled():
        return False
    try:
        url = f"{SUPABASE_URL}/rest/v1/withdraws"
        payload = json.dumps(entry).encode("utf-8")
        req = urllib.request.Request(url, data=payload, headers=sb_headers(), method="POST")
        with urllib.request.urlopen(req, timeout=8):
            return True
    except Exception as exc:
        print("Supabase insert withdraw error:", exc)
        return False


def sb_list_user_withdraws(uid: str, limit: int = 15) -> list[dict] | None:
    if not sb_enabled():
        return None
    try:
        query = urllib.parse.quote(str(uid))
        safe_limit = max(1, min(50, int(limit)))
        url = (
            f"{SUPABASE_URL}/rest/v1/withdraws"
            f"?user_id=eq.{query}&select=user_id,wallet,amount,status,created_at&limit={safe_limit}"
        )
        req = urllib.request.Request(url, headers=sb_headers(), method="GET")
        with urllib.request.urlopen(req, timeout=8) as resp:
            rows = json.loads(resp.read().decode("utf-8"))
        if not isinstance(rows, list):
            return []
        rows.sort(key=lambda item: int(item.get("created_at", 0)), reverse=True)
        return rows[:safe_limit]
    except Exception as exc:
        print("Supabase list user withdraws error:", exc)
        return None


def list_user_withdraws(uid: str, limit: int = 15) -> list[dict]:
    uid = str(uid)
    sb_rows = sb_list_user_withdraws(uid, limit=limit)
    if sb_rows is not None:
        return sb_rows
    if not os.path.exists(WITHDRAWS_FILE):
        return []
    out = []
    try:
        with open(WITHDRAWS_FILE, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except Exception:
                    continue
                if isinstance(item, dict) and str(item.get("user_id", "")) == uid:
                    out.append(item)
        out.sort(key=lambda item: int(item.get("created_at", 0)), reverse=True)
        return out[: max(1, min(50, int(limit)))]
    except Exception:
        return []


def read_local_db() -> dict[str, dict]:
    if not os.path.exists(DB_FILE):
        return {}
    try:
        with open(DB_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return {}
        return {str(k): normalize_user_record(str(k), v) for k, v in data.items()}
    except Exception:
        return {}


def write_local_db(db: dict[str, dict]) -> None:
    try:
        with open(DB_FILE, "w", encoding="utf-8") as f:
            json.dump(db, f, ensure_ascii=False)
    except Exception as exc:
        print("Local DB write error:", exc)


def normalize_user_record(uid: str, d: dict | None = None, name: str = "لاعب") -> dict:
    d = d or {}
    now_ts = int(time.time())
    today = today_key()

    ads_date = str(d.get("adsDate", today))
    ads_today = int(d.get("adsToday", 0)) if ads_date == today else 0
    total_ads = max(ads_today, int(d.get("totalAdsWatched", ads_today)))
    energy_ad_refills = int(d.get("energyAdRefillsToday", 0)) if ads_date == today else 0

    checkin_date = str(d.get("lastCheckinDate", ""))
    checkin_streak = max(0, int(d.get("checkinStreak", 0)))
    claimed = d.get("claimed", {})
    if not isinstance(claimed, dict):
        claimed = {}

    spins_date = str(d.get("spinsDate", today))
    same_spin_day = spins_date == today

    box_date = str(d.get("boxDate", today))
    same_box_day = box_date == today

    max_energy = max(MAX_ENERGY_DEFAULT, min(MAX_ENERGY_CAP, int(d.get("maxEnergy", MAX_ENERGY_DEFAULT))))
    energy = max(0, min(max_energy, int(d.get("energy", max_energy))))
    energy_updated_at = int(d.get("energyUpdatedAt", d.get("lastSeen", now_ts)))

    return {
        "user_id": str(uid),
        "name": str(d.get("name") or name or "لاعب")[:60],
        "balance": max(0, int(d.get("balance", 0))),
        "energy": energy,
        "maxEnergy": max_energy,
        "clickPow": max(1, min(MAX_CLICK_POW, int(d.get("clickPow", 1)))),
        "clicks": max(0, int(d.get("clicks", 0))),
        "adsToday": max(0, ads_today),
        "totalAdsWatched": max(0, total_ads),
        "energyAdRefillsToday": max(0, energy_ad_refills),
        "adsDate": today,
        "lastAdTs": float(d.get("lastAdTs", 0.0)),
        "lastCheckinDate": checkin_date,
        "checkinStreak": checkin_streak,
        "claimed": claimed,
        "spinsDate": today,
        "adSpinCap": max(DEFAULT_AD_SPIN_CAP, min(MAX_AD_SPIN_CAP, int(d.get("adSpinCap", DEFAULT_AD_SPIN_CAP)))),
        "freeSpinsUsedToday": max(0, int(d.get("freeSpinsUsedToday", 0))) if same_spin_day else 0,
        "adSpinsEarnedToday": max(0, int(d.get("adSpinsEarnedToday", 0))) if same_spin_day else 0,
        "adSpinsUsedToday": max(0, int(d.get("adSpinsUsedToday", 0))) if same_spin_day else 0,
        "dailyTaps": max(0, int(d.get("dailyTaps", 0))) if same_box_day else 0,
        "boxDate": today,
        "boxOpenedToday": bool(d.get("boxOpenedToday", False)) if same_box_day else False,
        "boxDoubledToday": bool(d.get("boxDoubledToday", False)) if same_box_day else False,
        "lastBoxCoinsReward": max(0, int(d.get("lastBoxCoinsReward", 0))) if same_box_day else 0,
        "claimedAchievements": d.get("claimedAchievements") if isinstance(d.get("claimedAchievements"), dict) else {},
        "referredBy": str(d.get("referredBy", "")),
        "refCount": max(0, int(d.get("refCount", 0))),
        "refEarn": max(0, int(d.get("refEarn", 0))),
        "lastSeen": int(d.get("lastSeen", now_ts)),
        "energyUpdatedAt": energy_updated_at,
        "lastTapTs": float(d.get("lastTapTs", 0.0)),
    }


def apply_energy_regen(rec: dict) -> dict:
    now_ts = int(time.time())
    last_energy_ts = int(rec.get("energyUpdatedAt", rec.get("lastSeen", now_ts)))
    elapsed = max(0, now_ts - last_energy_ts)
    current_energy = int(rec.get("energy", MAX_ENERGY_DEFAULT))
    max_energy = int(rec.get("maxEnergy", MAX_ENERGY_DEFAULT))

    if current_energy >= max_energy:
        rec["energy"] = max_energy
        rec["energyUpdatedAt"] = now_ts
    elif elapsed > 0:
        gained = int(elapsed * ENERGY_REGEN_PER_SEC)
        if gained > 0:
            rec["energy"] = min(max_energy, current_energy + gained)
            rec["energyUpdatedAt"] = last_energy_ts + int(gained / ENERGY_REGEN_PER_SEC)

    rec["lastSeen"] = now_ts
    return rec


def user_exists(uid: str) -> bool:
    uid = str(uid)
    if sb_enabled() and sb_get_user(uid) is not None:
        return True
    return uid in read_local_db()


def load_single_user(uid: str, name: str = "لاعب") -> dict:
    uid = str(uid)
    rec = sb_get_user(uid)
    if rec is None:
        local_db = read_local_db()
        rec = local_db.get(uid)
    if rec is None:
        rec = normalize_user_record(uid, {}, name=name)
    elif name and name != "لاعب":
        rec["name"] = str(name)[:60]
    return apply_energy_regen(rec)


def persist_single_user(rec: dict) -> None:
    uid = str(rec["user_id"])
    saved_sb = sb_upsert_user(uid, rec)
    if not saved_sb:
        local_db = read_local_db()
        local_db[uid] = rec
        write_local_db(local_db)


@app.route("/")
def home():
    if os.path.exists("index.html"):
        with open("index.html", "r", encoding="utf-8") as f:
            return f.read(), 200, {"Content-Type": "text/html; charset=utf-8"}
    return "<h1>index.html not found</h1>", 404


@app.route("/health")
def health():
    return jsonify({
        "service": "DiGa Coin",
        "status": "ok",
        "supabase_configured": sb_enabled(),
        "strict_telegram_auth": bool(BOT_TOKEN),
        "channel_configured": bool(normalize_chat_id(CHANNEL_USERNAME)),
    })


@app.route("/api/session", methods=["POST"])
def api_session():
    tg_user = get_authenticated_user()
    if not tg_user:
        return jsonify({"ok": False, "error": "unauthorized"}), 401

    uid = str(tg_user["id"])
    full_name = extract_tg_name(tg_user, fallback="لاعب")

    with get_user_lock(uid):
        rec = load_single_user(uid, name=full_name)
        persist_single_user(rec)
        cost_power, cost_energy, cost_spin_cap = get_upgrade_costs(rec)
        next_streak = (int(rec.get("checkinStreak", 0)) + 1) if rec.get("lastCheckinDate") == yesterday_key() else 1

        return jsonify({
            "ok": True,
            "user": rec,
            "channel": CHANNEL_USERNAME,
            "minWithdraw": MIN_WITHDRAW,
            "minAdsForWithdraw": MIN_ADS_FOR_WITHDRAW,
            "minRefsForWithdraw": MIN_REFS_FOR_WITHDRAW,
            "dailyAdLimit": DAILY_AD_LIMIT,
            "dailyEnergyAdLimit": DAILY_ENERGY_AD_LIMIT,
            "nextCheckinReward": calc_checkin_reward(next_streak),
            "spin": get_spin_state(rec),
            "mysteryBox": get_mystery_box_state(rec),
            "achievements": get_achievements_state(rec),
            "withdraws": list_user_withdraws(uid, limit=15),
            "tasks": TASKS,
            "upgradeCosts": {
                "click_power": cost_power,
                "max_energy": cost_energy,
                "ad_spin_cap": cost_spin_cap,
            },
        })


@app.route("/api/tap", methods=["POST"])
def api_tap():
    tg_user = get_authenticated_user()
    if not tg_user:
        return jsonify({"ok": False, "error": "unauthorized"}), 401

    payload = request.get_json(silent=True) or {}
    taps = parse_int(payload.get("taps", 1), default=0)
    if taps < 1 or taps > MAX_TAPS_PER_REQUEST:
        return jsonify({"ok": False, "error": "invalid_taps"}), 400

    uid = str(tg_user["id"])
    with get_user_lock(uid):
        rec = load_single_user(uid, name=extract_tg_name(tg_user, fallback="لاعب"))

        now_ts = time.time()
        if now_ts - float(rec.get("lastTapTs", 0.0)) < MIN_TAP_INTERVAL_SEC:
            return jsonify({"ok": False, "error": "too_fast", "user": rec}), 429

        available_energy = int(rec.get("energy", 0))
        actual_taps = min(taps, available_energy)
        if actual_taps <= 0:
            return jsonify({"ok": False, "error": "no_energy", "user": rec}), 400

        earned = actual_taps * int(rec.get("clickPow", 1))
        rec["energy"] = available_energy - actual_taps
        rec["energyUpdatedAt"] = int(now_ts)
        rec["clicks"] = int(rec.get("clicks", 0)) + actual_taps
        rec["boxDate"] = today_key()
        rec["dailyTaps"] = int(rec.get("dailyTaps", 0)) + actual_taps
        rec["balance"] = int(rec.get("balance", 0)) + earned
        rec["lastTapTs"] = now_ts
        rec["lastSeen"] = int(now_ts)

        persist_single_user(rec)
        return jsonify({
            "ok": True,
            "earned": earned,
            "appliedTaps": actual_taps,
            "user": rec,
            "mysteryBox": get_mystery_box_state(rec),
            "achievements": get_achievements_state(rec),
        })


@app.route("/api/energy/refill-ad", methods=["POST"])
def api_energy_refill_ad():
    tg_user = get_authenticated_user()
    if not tg_user:
        return jsonify({"ok": False, "error": "unauthorized"}), 401

    uid = str(tg_user["id"])
    with get_user_lock(uid):
        rec = load_single_user(uid, name=extract_tg_name(tg_user, fallback="لاعب"))
        now_ts = time.time()
        if now_ts - float(rec.get("lastAdTs", 0.0)) < AD_REWARD_COOLDOWN_SEC:
            return jsonify({"ok": False, "error": "ad_cooldown", "user": rec}), 429

        today = today_key()
        rec["adsDate"] = today
        refills_today = int(rec.get("energyAdRefillsToday", 0))
        if refills_today >= DAILY_ENERGY_AD_LIMIT:
            return jsonify({"ok": False, "error": "energy_ad_limit_reached", "user": rec}), 400

        rec["lastAdTs"] = now_ts
        rec["energyAdRefillsToday"] = refills_today + 1
        rec["totalAdsWatched"] = int(rec.get("totalAdsWatched", 0)) + 1
        rec["energy"] = int(rec.get("maxEnergy", MAX_ENERGY_DEFAULT))
        rec["energyUpdatedAt"] = int(now_ts)
        persist_single_user(rec)

        return jsonify({"ok": True, "user": rec})


@app.route("/api/task", methods=["POST"])
def api_task():
    tg_user = get_authenticated_user()
    if not tg_user:
        return jsonify({"ok": False, "error": "unauthorized"}), 401

    payload = request.get_json(silent=True) or {}
    task_id = str(payload.get("taskId", "")).strip()
    if task_id not in TASKS:
        return jsonify({"ok": False, "error": "unknown_task"}), 400

    uid = str(tg_user["id"])
    with get_user_lock(uid):
        rec = load_single_user(uid, name=extract_tg_name(tg_user, fallback="لاعب"))
        today = today_key()
        reward = TASKS[task_id]["reward"]

        if task_id == "daily_checkin":
            if rec.get("lastCheckinDate") == today:
                return jsonify({"ok": False, "error": "already_claimed_today", "user": rec}), 400
            streak = (int(rec.get("checkinStreak", 0)) + 1) if rec.get("lastCheckinDate") == yesterday_key() else 1
            reward = calc_checkin_reward(streak)
            rec["checkinStreak"] = streak
            rec["lastCheckinDate"] = today
            rec["balance"] = int(rec.get("balance", 0)) + reward
        elif task_id == "watch_ad":
            now_ts = time.time()
            if now_ts - float(rec.get("lastAdTs", 0.0)) < AD_REWARD_COOLDOWN_SEC:
                return jsonify({"ok": False, "error": "ad_cooldown", "user": rec}), 429
            if int(rec.get("adsToday", 0)) >= DAILY_AD_LIMIT:
                return jsonify({"ok": False, "error": "daily_ad_limit_reached", "user": rec}), 400
            rec["lastAdTs"] = now_ts
            rec["adsToday"] = int(rec.get("adsToday", 0)) + 1
            rec["totalAdsWatched"] = int(rec.get("totalAdsWatched", 0)) + 1
            rec["adsDate"] = today
            rec["balance"] = int(rec.get("balance", 0)) + reward
        elif task_id == "join_channel":
            claimed = rec.get("claimed", {})
            if not isinstance(claimed, dict):
                claimed = {}
            if claimed.get(task_id):
                return jsonify({"ok": False, "error": "already_claimed", "user": rec}), 400

            joined, reason = is_user_channel_member(uid)
            if not joined:
                return jsonify({
                    "ok": False,
                    "error": reason,
                    "channel": CHANNEL_USERNAME,
                    "user": rec,
                }), 400

            claimed[task_id] = True
            rec["claimed"] = claimed
            rec["balance"] = int(rec.get("balance", 0)) + reward
        else:
            claimed = rec.get("claimed", {})
            if not isinstance(claimed, dict):
                claimed = {}
            if claimed.get(task_id):
                return jsonify({"ok": False, "error": "already_claimed", "user": rec}), 400
            claimed[task_id] = True
            rec["claimed"] = claimed
            rec["balance"] = int(rec.get("balance", 0)) + reward

        persist_single_user(rec)
        return jsonify({"ok": True, "reward": reward, "user": rec})


@app.route("/api/spin/grant-ad", methods=["POST"])
def api_spin_grant_ad():
    tg_user = get_authenticated_user()
    if not tg_user:
        return jsonify({"ok": False, "error": "unauthorized"}), 401

    uid = str(tg_user["id"])
    with get_user_lock(uid):
        rec = load_single_user(uid, name=extract_tg_name(tg_user, fallback="لاعب"))
        now_ts = time.time()
        if now_ts - float(rec.get("lastAdTs", 0.0)) < AD_REWARD_COOLDOWN_SEC:
            return jsonify({"ok": False, "error": "ad_cooldown", "spin": get_spin_state(rec)}), 429

        today = today_key()
        rec["spinsDate"] = today
        rec["lastAdTs"] = now_ts
        rec["totalAdsWatched"] = int(rec.get("totalAdsWatched", 0)) + 1

        earned_today = int(rec.get("adSpinsEarnedToday", 0))
        spin_cap = max(DEFAULT_AD_SPIN_CAP, min(MAX_AD_SPIN_CAP, int(rec.get("adSpinCap", DEFAULT_AD_SPIN_CAP))))
        if earned_today >= spin_cap:
            return jsonify({"ok": False, "error": "ad_spin_limit_reached", "spin": get_spin_state(rec)}), 400

        rec["adSpinsEarnedToday"] = earned_today + 1
        persist_single_user(rec)
        return jsonify({"ok": True, "user": rec, "spin": get_spin_state(rec)})


@app.route("/api/spin", methods=["POST"])
def api_spin():
    tg_user = get_authenticated_user()
    if not tg_user:
        return jsonify({"ok": False, "error": "unauthorized"}), 401

    uid = str(tg_user["id"])
    with get_user_lock(uid):
        rec = load_single_user(uid, name=extract_tg_name(tg_user, fallback="لاعب"))
        today = today_key()
        rec["spinsDate"] = today

        free_used = int(rec.get("freeSpinsUsedToday", 0))
        ad_earned = int(rec.get("adSpinsEarnedToday", 0))
        ad_used = int(rec.get("adSpinsUsedToday", 0))

        if free_used < DAILY_FREE_SPINS:
            rec["freeSpinsUsedToday"] = free_used + 1
        elif ad_used < ad_earned:
            rec["adSpinsUsedToday"] = ad_used + 1
        else:
            return jsonify({"ok": False, "error": "no_spins_left", "user": rec, "spin": get_spin_state(rec)}), 400

        prize = pick_spin_prize()
        if prize["type"] == "coins":
            rec["balance"] = int(rec.get("balance", 0)) + int(prize["amount"])
        elif prize["type"] == "energy":
            rec["energy"] = int(rec.get("maxEnergy", MAX_ENERGY_DEFAULT))
            rec["energyUpdatedAt"] = int(time.time())

        persist_single_user(rec)
        return jsonify({
            "ok": True,
            "prize": prize,
            "user": rec,
            "spin": get_spin_state(rec),
        })


@app.route("/api/mystery-box/open", methods=["POST"])
def api_open_mystery_box():
    tg_user = get_authenticated_user()
    if not tg_user:
        return jsonify({"ok": False, "error": "unauthorized"}), 401

    uid = str(tg_user["id"])
    with get_user_lock(uid):
        rec = load_single_user(uid, name=extract_tg_name(tg_user, fallback="لاعب"))
        today = today_key()
        rec["boxDate"] = today
        daily_taps = int(rec.get("dailyTaps", 0))

        if rec.get("boxOpenedToday"):
            return jsonify({"ok": False, "error": "already_opened_today", "mysteryBox": get_mystery_box_state(rec)}), 400
        if daily_taps < MYSTERY_BOX_REQUIRED_TAPS:
            return jsonify({"ok": False, "error": "not_enough_taps", "mysteryBox": get_mystery_box_state(rec)}), 400

        chosen = pick_weighted_reward(MYSTERY_BOX_REWARDS)
        coins_amt = 0

        if chosen["type"] == "coins":
            coins_amt = int(chosen["amount"])
            rec["balance"] = int(rec.get("balance", 0)) + coins_amt
        elif chosen["type"] == "energy":
            rec["energy"] = int(rec.get("maxEnergy", MAX_ENERGY_DEFAULT))
            rec["energyUpdatedAt"] = int(time.time())

        rec["boxOpenedToday"] = True
        rec["boxDoubledToday"] = False
        rec["lastBoxCoinsReward"] = coins_amt
        persist_single_user(rec)

        return jsonify({
            "ok": True,
            "reward": chosen,
            "user": rec,
            "mysteryBox": get_mystery_box_state(rec),
        })


@app.route("/api/mystery-box/double-ad", methods=["POST"])
def api_double_mystery_box_ad():
    tg_user = get_authenticated_user()
    if not tg_user:
        return jsonify({"ok": False, "error": "unauthorized"}), 401

    uid = str(tg_user["id"])
    with get_user_lock(uid):
        rec = load_single_user(uid, name=extract_tg_name(tg_user, fallback="لاعب"))
        now_ts = time.time()
        if now_ts - float(rec.get("lastAdTs", 0.0)) < AD_REWARD_COOLDOWN_SEC:
            return jsonify({"ok": False, "error": "ad_cooldown", "mysteryBox": get_mystery_box_state(rec)}), 429

        today = today_key()
        rec["boxDate"] = today
        if not rec.get("boxOpenedToday"):
            return jsonify({"ok": False, "error": "box_not_opened", "mysteryBox": get_mystery_box_state(rec)}), 400
        if rec.get("boxDoubledToday"):
            return jsonify({"ok": False, "error": "already_doubled", "mysteryBox": get_mystery_box_state(rec)}), 400

        bonus = int(rec.get("lastBoxCoinsReward", 0))
        if bonus <= 0:
            return jsonify({"ok": False, "error": "no_coins_to_double", "mysteryBox": get_mystery_box_state(rec)}), 400

        rec["lastAdTs"] = now_ts
        rec["totalAdsWatched"] = int(rec.get("totalAdsWatched", 0)) + 1
        rec["boxDoubledToday"] = True
        rec["balance"] = int(rec.get("balance", 0)) + bonus
        persist_single_user(rec)

        return jsonify({
            "ok": True,
            "bonus": bonus,
            "user": rec,
            "mysteryBox": get_mystery_box_state(rec),
        })


@app.route("/api/achievement/claim", methods=["POST"])
def api_claim_achievement():
    tg_user = get_authenticated_user()
    if not tg_user:
        return jsonify({"ok": False, "error": "unauthorized"}), 401

    payload = request.get_json(silent=True) or {}
    ach_id = str(payload.get("achievementId", "")).strip()
    if ach_id not in ACHIEVEMENTS:
        return jsonify({"ok": False, "error": "unknown_achievement"}), 400

    uid = str(tg_user["id"])
    with get_user_lock(uid):
        rec = load_single_user(uid, name=extract_tg_name(tg_user, fallback="لاعب"))
        claimed_ach = rec.get("claimedAchievements")
        if not isinstance(claimed_ach, dict):
            claimed_ach = {}

        if claimed_ach.get(ach_id):
            return jsonify({"ok": False, "error": "already_claimed", "achievements": get_achievements_state(rec)}), 400

        items = {item["id"]: item for item in get_achievements_state(rec)}
        target_item = items.get(ach_id)
        if not target_item or not target_item.get("unlocked"):
            return jsonify({"ok": False, "error": "not_unlocked", "achievements": get_achievements_state(rec)}), 400

        reward = int(ACHIEVEMENTS[ach_id]["reward"])
        claimed_ach[ach_id] = True
        rec["claimedAchievements"] = claimed_ach
        rec["balance"] = int(rec.get("balance", 0)) + reward
        persist_single_user(rec)

        return jsonify({
            "ok": True,
            "reward": reward,
            "user": rec,
            "achievements": get_achievements_state(rec),
        })


@app.route("/api/upgrade", methods=["POST"])
def api_upgrade():
    tg_user = get_authenticated_user()
    if not tg_user:
        return jsonify({"ok": False, "error": "unauthorized"}), 401

    payload = request.get_json(silent=True) or {}
    upgrade_type = str(payload.get("type", "")).strip()
    if upgrade_type not in ("click_power", "max_energy", "ad_spin_cap"):
        return jsonify({"ok": False, "error": "invalid_upgrade_type"}), 400

    uid = str(tg_user["id"])
    with get_user_lock(uid):
        rec = load_single_user(uid, name=extract_tg_name(tg_user, fallback="لاعب"))
        cost_power, cost_energy, cost_spin_cap = get_upgrade_costs(rec)
        balance = int(rec.get("balance", 0))

        if upgrade_type == "click_power":
            cur_pow = int(rec.get("clickPow", 1))
            if cur_pow >= MAX_CLICK_POW:
                return jsonify({"ok": False, "error": "max_level_reached", "user": rec}), 400
            if balance < cost_power:
                return jsonify({"ok": False, "error": "insufficient_balance", "user": rec}), 400
            rec["balance"] = balance - cost_power
            rec["clickPow"] = cur_pow + 1
        elif upgrade_type == "max_energy":
            cur_max = int(rec.get("maxEnergy", MAX_ENERGY_DEFAULT))
            if cur_max >= MAX_ENERGY_CAP:
                return jsonify({"ok": False, "error": "max_level_reached", "user": rec}), 400
            if balance < cost_energy:
                return jsonify({"ok": False, "error": "insufficient_balance", "user": rec}), 400
            rec["balance"] = balance - cost_energy
            rec["maxEnergy"] = min(MAX_ENERGY_CAP, cur_max + ENERGY_STEP_UPGRADE)
            rec["energy"] = min(rec["maxEnergy"], int(rec.get("energy", 0)) + ENERGY_STEP_UPGRADE)
            rec["energyUpdatedAt"] = int(time.time())
        else:
            cur_cap = int(rec.get("adSpinCap", DEFAULT_AD_SPIN_CAP))
            if cur_cap >= MAX_AD_SPIN_CAP:
                return jsonify({"ok": False, "error": "max_level_reached", "user": rec}), 400
            if balance < cost_spin_cap:
                return jsonify({"ok": False, "error": "insufficient_balance", "user": rec}), 400
            rec["balance"] = balance - cost_spin_cap
            rec["adSpinCap"] = min(MAX_AD_SPIN_CAP, cur_cap + 1)

        persist_single_user(rec)
        new_cost_power, new_cost_energy, new_cost_spin_cap = get_upgrade_costs(rec)
        return jsonify({
            "ok": True,
            "user": rec,
            "spin": get_spin_state(rec),
            "achievements": get_achievements_state(rec),
            "upgradeCosts": {
                "click_power": new_cost_power,
                "max_energy": new_cost_energy,
                "ad_spin_cap": new_cost_spin_cap,
            },
        })


@app.route("/api/referral", methods=["POST"])
def api_referral():
    tg_user = get_authenticated_user()
    if not tg_user:
        return jsonify({"ok": False, "error": "unauthorized"}), 401

    payload = request.get_json(silent=True) or {}
    referrer_id = str(payload.get("referrerId", "")).strip()
    new_uid = str(tg_user["id"])

    if not referrer_id or referrer_id == new_uid:
        return jsonify({"ok": False, "error": "invalid_referrer"}), 400

    first_lock, second_lock = sorted([new_uid, referrer_id])
    with get_user_lock(first_lock):
        with get_user_lock(second_lock):
            new_user_rec = load_single_user(new_uid, name=extract_tg_name(tg_user, fallback="لاعب"))
            if new_user_rec.get("referredBy"):
                return jsonify({"ok": False, "error": "already_referred", "user": new_user_rec}), 400

            if not user_exists(referrer_id):
                return jsonify({"ok": False, "error": "referrer_not_found"}), 404

            ref_user_rec = load_single_user(referrer_id)
            new_user_rec["referredBy"] = referrer_id
            ref_user_rec["refCount"] = int(ref_user_rec.get("refCount", 0)) + 1
            ref_user_rec["refEarn"] = int(ref_user_rec.get("refEarn", 0)) + REFERRAL_BONUS
            ref_user_rec["balance"] = int(ref_user_rec.get("balance", 0)) + REFERRAL_BONUS

            persist_single_user(new_user_rec)
            persist_single_user(ref_user_rec)

            return jsonify({"ok": True, "bonus": REFERRAL_BONUS, "user": new_user_rec})


@app.route("/api/withdraws", methods=["GET"])
def api_withdraws():
    tg_user = get_authenticated_user()
    if not tg_user:
        return jsonify({"ok": False, "error": "unauthorized"}), 401
    uid = str(tg_user["id"])
    return jsonify({"ok": True, "withdraws": list_user_withdraws(uid, limit=15)})


@app.route("/api/withdraw", methods=["POST"])
def api_withdraw():
    tg_user = get_authenticated_user()
    if not tg_user:
        return jsonify({"ok": False, "error": "unauthorized"}), 401

    payload = request.get_json(silent=True) or {}
    wallet = str(payload.get("wallet", "")).strip()
    amount = parse_int(payload.get("amount", 0), default=0)

    if len(wallet) < 6:
        return jsonify({"ok": False, "error": "invalid_wallet"}), 400
    if amount < MIN_WITHDRAW:
        return jsonify({"ok": False, "error": "below_minimum"}), 400

    uid = str(tg_user["id"])
    with get_user_lock(uid):
        rec = load_single_user(uid, name=extract_tg_name(tg_user, fallback="لاعب"))
        if int(rec.get("totalAdsWatched", 0)) < MIN_ADS_FOR_WITHDRAW:
            return jsonify({
                "ok": False,
                "error": "ads_requirement_not_met",
                "requiredAds": MIN_ADS_FOR_WITHDRAW,
                "user": rec,
            }), 400
        if int(rec.get("refCount", 0)) < MIN_REFS_FOR_WITHDRAW:
            return jsonify({
                "ok": False,
                "error": "refs_requirement_not_met",
                "requiredRefs": MIN_REFS_FOR_WITHDRAW,
                "user": rec,
            }), 400
        if int(rec.get("balance", 0)) < amount:
            return jsonify({"ok": False, "error": "insufficient_balance"}), 400

        rec["balance"] = int(rec.get("balance", 0)) - amount
        persist_single_user(rec)

        withdraw_entry = {
            "user_id": uid,
            "name": rec.get("name", "لاعب"),
            "wallet": wallet,
            "amount": amount,
            "status": "pending",
            "created_at": int(time.time()),
        }

        if not sb_insert_withdraw(withdraw_entry):
            try:
                with open(WITHDRAWS_FILE, "a", encoding="utf-8") as f:
                    f.write(json.dumps(withdraw_entry, ensure_ascii=False) + "\n")
            except Exception as exc:
                print("Withdraw local save error:", exc)

        return jsonify({"ok": True, "withdraw": withdraw_entry, "user": rec})


@app.route("/api/leaderboard")
def api_leaderboard():
    if sb_enabled():
        top_users = sb_list_top_users(limit=20)
    else:
        local_map = read_local_db()
        top_users = sorted(
            local_map.values(),
            key=lambda item: int(item.get("balance", 0)),
            reverse=True,
        )[:20]

    sanitized = [
        {
            "user_id": u.get("user_id"),
            "name": u.get("name", "لاعب"),
            "balance": int(u.get("balance", 0)),
        }
        for u in top_users
    ]
    return jsonify({"ok": True, "leaderboard": sanitized})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
