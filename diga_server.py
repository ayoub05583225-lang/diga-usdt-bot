import hashlib
import hmac
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
PORT = int(os.environ.get("PORT", "8080"))
DB_FILE = os.environ.get("DB_FILE", "diga_db.json")
WITHDRAWS_FILE = os.environ.get("WITHDRAWS_FILE", "withdraws.json")
SUPABASE_URL = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY", "").strip()
USERS_TABLE = os.environ.get("SUPABASE_USERS_TABLE", "users").strip() or "users"
WITHDRAWS_TABLE = os.environ.get("SUPABASE_WITHDRAWS_TABLE", "diga_withdraws").strip() or "diga_withdraws"
CHANNEL_USERNAME = os.environ.get("CHANNEL_USERNAME", "@ayoubhub").strip()
ALLOWED_ORIGIN = os.environ.get("ALLOWED_ORIGIN", "").strip()
MAX_AUTH_AGE_SEC = int(os.environ.get("MAX_AUTH_AGE_SEC", "86400"))

MIN_WITHDRAW = int(os.environ.get("MIN_WITHDRAW", "25000"))
MIN_ADS_FOR_WITHDRAW = int(os.environ.get("MIN_ADS_FOR_WITHDRAW", "5"))
MIN_REFS_FOR_WITHDRAW = int(os.environ.get("MIN_REFS_FOR_WITHDRAW", "1"))
DAILY_AD_LIMIT = int(os.environ.get("DAILY_AD_LIMIT", "25"))
POINTS_PER_USDT = int(os.environ.get("POINTS_PER_USDT", "25000"))
DZD_PER_USDT = float(os.environ.get("DZD_PER_USDT", "240"))

DEFAULT_STAGE_STEP = 500
MIN_STAGE_STEP = 400
STAGE_STEP_DECREMENT = 50
DAILY_BOX_TAPS = 100
DAILY_CHALLENGE_TAPS = 100
DAILY_CHALLENGE_SPINS = 1
DAILY_CHALLENGE_REWARD = 75
DAILY_LUCK_CARD_REWARD = 80
DAILY_TOP_TAP_ACH_IDS = {"taps_100", "taps_500", "taps_1500"}

WHEEL_MILESTONE_SPINS = 5
WHEEL_MILESTONE_REWARD = 100

FREE_GAME_ROUNDS = 3
GAME_AD_ROUNDS_LIMIT = 3
ARCADE_REWARD_PER_STAR = 5
ARCADE_MAX_REWARD = 45

CARD_PRIZES = [
    {"coins": 15, "wins_streak": True, "symbol": "🪙", "shortLabel": "+15", "msg": "+15 نقطة"},
    {"coins": 30, "wins_streak": True, "symbol": "💎", "shortLabel": "+30", "msg": "+30 نقطة"},
    {"coins": 55, "wins_streak": True, "symbol": "👑", "shortLabel": "+55", "msg": "+55 نقطة"},
    {"coins": 20, "wins_streak": True, "symbol": "⭐", "shortLabel": "+20", "msg": "+20 نقطة"},
    {"coins": 0, "wins_streak": False, "symbol": "💨", "shortLabel": "فارغة", "msg": "بطاقة فارغة (تصفير السلسلة)"},
]

WHEEL_PRIZES = [
    {"id": "coins_25", "label": "+25 نقطة", "coins": 25, "weight": 24},
    {"id": "coins_50", "label": "+50 نقطة", "coins": 50, "weight": 20},
    {"id": "coins_100", "label": "+100 نقطة", "coins": 100, "weight": 15},
    {"id": "coins_200", "label": "+200 نقطة", "coins": 200, "weight": 8},
    {"id": "coins_350", "label": "+350 نقطة", "coins": 350, "weight": 4},
    {"id": "coins_75", "label": "+75 نقطة", "coins": 75, "weight": 12},
    {"id": "coins_40", "label": "+40 نقطة", "coins": 40, "weight": 14},
    {"id": "coins_15", "label": "+15 نقطة", "coins": 15, "weight": 16},
]

SURPRISE_MESSAGES = [
    "✨ نفحة حظ غير متوقعة",
    "🎉 مفاجأة ديجا الإضافية",
    "🔥 ضربة حظ إضافية",
]

UPGRADE_BASE_COSTS = {
    "ad_spin_cap": 500,
    "stage_step": 600,
}

ACHIEVEMENTS_DEF = [
    {"id": "taps_100", "title": "100 ضغطة على الصندوق (بطل الصندوق)", "target": 100, "reward": 120, "metric": "clicks"},
    {"id": "taps_500", "title": "500 ضغطة على الصندوق (أسطورة الضغط)", "target": 500, "reward": 350, "metric": "clicks"},
    {"id": "taps_1500", "title": "1,500 ضغطة (ماكينة الصندوق)", "target": 1500, "reward": 900, "metric": "clicks"},
    {"id": "ads_10", "title": "مشاهدة 10 إعلانات (صائد الإعلانات)", "target": 10, "reward": 200, "metric": "totalAdsWatched"},
    {"id": "ads_50", "title": "مشاهدة 50 إعلاناً (محترف الشاشات)", "target": 50, "reward": 800, "metric": "totalAdsWatched"},
    {"id": "refs_1", "title": "إحالة صديق واحد (مفتتح الدعوات)", "target": 1, "reward": 150, "metric": "refCount"},
    {"id": "refs_5", "title": "إحالة 5 أصدقاء (قائد الشبكة)", "target": 5, "reward": 600, "metric": "refCount"},
    {"id": "bal_5000", "title": "الوصول إلى 5,000 نقطة (خزنة واعدة)", "target": 5000, "reward": 250, "metric": "balance"},
]

RANKS = [
    (0, "🥉 برونزي"),
    (2500, "🥈 فضي"),
    (5000, "🥇 ذهبي"),
    (10000, "💠 بلاتيني"),
    (25000, "💎 ماسي"),
]

STATE_GUARD = threading.Lock()
USERS_CACHE = {}
WITHDRAWS_CACHE = []
USERS_LOADED = False
WITHDRAWS_LOADED = False
LEADER_CACHE = {"expires_at": 0.0, "board": []}
INDEX_HTML_CACHE = {"mtime": 0.0, "content": None}

USER_LOCKS_GUARD = threading.Lock()
USER_LOCKS = {}
AD_TOKENS_LOCK = threading.Lock()
AD_TOKENS = {}


def get_user_lock(user_id):
    uid = str(user_id)
    with USER_LOCKS_GUARD:
        lk = USER_LOCKS.get(uid)
        if lk is None:
            lk = threading.Lock()
            USER_LOCKS[uid] = lk
        return lk


def issue_ad_token(user_id, purpose):
    now = time.time()
    token = f"ad_{uuid.uuid4().hex}"
    with AD_TOKENS_LOCK:
        expired = [k for k, v in AD_TOKENS.items() if now - v.get("created_at", 0) > 300]
        for k in expired:
            AD_TOKENS.pop(k, None)
        AD_TOKENS[token] = {
            "user_id": str(user_id),
            "purpose": str(purpose),
            "created_at": now,
        }
    return token


def consume_ad_token(token, user_id, purpose):
    if not token:
        return False
    now = time.time()
    with AD_TOKENS_LOCK:
        entry = AD_TOKENS.pop(str(token), None)
    if not entry:
        return False
    if now - entry.get("created_at", 0) > 300:
        return False
    if str(entry.get("user_id")) != str(user_id):
        return False
    if str(entry.get("purpose")) != str(purpose):
        return False
    return True


def today_str():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def yesterday_str():
    return datetime.fromtimestamp(time.time() - 86400, tz=timezone.utc).strftime("%Y-%m-%d")


def roll_random_surprise(chance_percent=18, min_bonus=15, max_bonus=45):
    roll = int.from_bytes(os.urandom(2), "big") % 100
    if roll >= chance_percent:
        return 0, ""
    span = max(1, max_bonus - min_bonus + 1)
    bonus = min_bonus + (int.from_bytes(os.urandom(2), "big") % span)
    prefix = SURPRISE_MESSAGES[int.from_bytes(os.urandom(1), "big") % len(SURPRISE_MESSAGES)]
    return bonus, f"{prefix}: +{bonus}"


def compute_stage_burst_reward(stage_number):
    n = max(1, int(stage_number))
    low = n * 100
    high = n * 100 + 400
    span = max(1, high - low + 1)
    return low + (int.from_bytes(os.urandom(4), "big") % span)


def supabase_enabled():
    return bool(SUPABASE_URL and SUPABASE_KEY)


def supabase_request(method, path, payload=None, params=None):
    if not supabase_enabled():
        return False, None
    query = ""
    if params:
        query = "?" + urllib.parse.urlencode(params)
    url = f"{SUPABASE_URL}/rest/v1/{path}{query}"
    headers = {
        "apikey": SUPABASE_KEY,
        "Authorization": f"Bearer {SUPABASE_KEY}",
        "Content-Type": "application/json",
        "Prefer": "resolution=merge-duplicates,return=representation",
    }
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            raw = resp.read().decode("utf-8")
            parsed = json.loads(raw) if raw else None
            return True, parsed
    except urllib.error.HTTPError as e:
        try:
            err_body = e.read().decode("utf-8", errors="replace")
        except Exception:
            err_body = str(e)
        print(f"[Supabase HTTPError {e.code}] {path}: {err_body}")
        return False, None
    except Exception as e:
        print(f"[Supabase Error] {path}: {e}")
        return False, None


def read_local_json(path, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, type(default)) else default
    except Exception as e:
        print(f"[Local JSON Read Error] {path}: {e}")
        return default


def write_local_json(path, data):
    tmp_path = f"{path}.tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, path)
    except Exception as e:
        print(f"[Local JSON Write Error] {path}: {e}")


def ensure_users_cache_loaded(force_cloud=False):
    global USERS_LOADED, USERS_CACHE
    with STATE_GUARD:
        if USERS_LOADED and not force_cloud:
            return USERS_CACHE
        local_users = read_local_json(DB_FILE, {})
        merged = dict(local_users) if isinstance(local_users, dict) else {}
        if supabase_enabled():
            ok, rows = supabase_request("GET", USERS_TABLE, params={"select": "user_id,data", "limit": "5000"})
            if ok and isinstance(rows, list):
                for row in rows:
                    uid = str(row.get("user_id") or "")
                    u_data = row.get("data")
                    if uid and isinstance(u_data, dict):
                        existing = dict(merged.get(uid) or {})
                        existing.update(u_data)
                        existing["user_id"] = uid
                        merged[uid] = existing
                if merged:
                    write_local_json(DB_FILE, merged)
        USERS_CACHE = merged
        USERS_LOADED = True
        return USERS_CACHE


def load_single_user_from_cloud(user_id):
    if not supabase_enabled() or not user_id:
        return None
    ok, rows = supabase_request(
        "GET",
        USERS_TABLE,
        params={"select": "user_id,data", "user_id": f"eq.{user_id}", "limit": "1"},
    )
    if ok and isinstance(rows, list) and len(rows) > 0:
        u_data = rows[0].get("data")
        if isinstance(u_data, dict):
            u_data.setdefault("user_id", str(user_id))
            return u_data
    return None


def save_user(user_obj, all_users_cache=None):
    uid = str(user_obj.get("user_id") or "")
    if not uid:
        return False

    with STATE_GUARD:
        target_cache = all_users_cache if isinstance(all_users_cache, dict) else USERS_CACHE
        target_cache[uid] = user_obj
        USERS_CACHE[uid] = user_obj
        write_local_json(DB_FILE, USERS_CACHE)
        LEADER_CACHE["expires_at"] = 0.0

    if supabase_enabled():
        ok, _ = supabase_request(
            "POST",
            USERS_TABLE,
            payload=[{"user_id": uid, "data": user_obj}],
        )
        if not ok:
            print(f"[Sync Warning] User {uid} saved locally; cloud upsert failed.")
            return False
    return True


def ensure_withdraws_cache_loaded(force_cloud=False):
    global WITHDRAWS_LOADED, WITHDRAWS_CACHE
    with STATE_GUARD:
        if WITHDRAWS_LOADED and not force_cloud:
            return WITHDRAWS_CACHE
        local_list = read_local_json(WITHDRAWS_FILE, [])
        items = list(local_list) if isinstance(local_list, list) else []
        if supabase_enabled():
            ok, rows = supabase_request(
                "GET",
                WITHDRAWS_TABLE,
                params={"select": "id,data", "order": "created_at.desc", "limit": "500"},
            )
            if ok and isinstance(rows, list):
                cloud_items = []
                seen_ids = set()
                for r in rows:
                    item = r.get("data")
                    if isinstance(item, dict):
                        wid = str(item.get("id") or r.get("id") or "")
                        if wid and wid not in seen_ids:
                            seen_ids.add(wid)
                            cloud_items.append(item)
                for item in items:
                    wid = str(item.get("id") or "")
                    if wid and wid not in seen_ids:
                        seen_ids.add(wid)
                        cloud_items.append(item)
                items = cloud_items
                if items:
                    write_local_json(WITHDRAWS_FILE, items)
        WITHDRAWS_CACHE = items
        WITHDRAWS_LOADED = True
        return WITHDRAWS_CACHE


def save_withdraw_item(withdraw_item, all_withdraws_cache=None):
    wid = str(withdraw_item.get("id") or "")
    if not wid:
        return False

    with STATE_GUARD:
        items = list(all_withdraws_cache if isinstance(all_withdraws_cache, list) else WITHDRAWS_CACHE)
        existing_idx = next((i for i, x in enumerate(items) if str(x.get("id")) == wid), None)
        if existing_idx is not None:
            items[existing_idx] = withdraw_item
        else:
            items.insert(0, withdraw_item)
        WITHDRAWS_CACHE[:] = items
        if isinstance(all_withdraws_cache, list):
            all_withdraws_cache[:] = items
        write_local_json(WITHDRAWS_FILE, WITHDRAWS_CACHE)

    if supabase_enabled():
        ok, _ = supabase_request(
            "POST",
            WITHDRAWS_TABLE,
            payload={
                "id": wid,
                "user_id": str(withdraw_item.get("user_id") or ""),
                "data": withdraw_item,
                "created_at": datetime.now(timezone.utc).isoformat(),
            },
        )
        return ok
    return True


def create_default_user(user_id, name="لاعب"):
    t_key = today_str()
    return {
        "user_id": str(user_id),
        "name": name or "لاعب",
        "balance": 0,
        "lastTapAt": 0,
        "clicks": 0,
        "currentStage": 1,
        "stageClicks": 0,
        "stageStep": DEFAULT_STAGE_STEP,
        "dailyBurstStreak": 0,
        "lastStageBurstDate": t_key,
        "lastStageBurstReward": 0,
        "lastStageBurstDoubled": False,
        "pendingStageBurst": None,
        "dailyTaps": 0,
        "dailyTapDate": t_key,
        "adsToday": 0,
        "totalAdsWatched": 0,
        "lastAdDate": t_key,
        "freeSpinsToday": 1,
        "adSpinsEarnedToday": 0,
        "lastSpinDate": t_key,
        "dailySpinsCount": 0,
        "wheelMilestoneSpins": 0,
        "wheelMilestoneReady": False,
        "dailyChallengeClaimedDate": "",
        "dailyLuckCardClaimedDate": "",
        "boxOpenedToday": False,
        "boxDoubledToday": False,
        "lastBoxCoinsReward": 0,
        "lastBoxDate": t_key,
        "cardsLeftToday": FREE_GAME_ROUNDS,
        "cardsAdUsedToday": 0,
        "cardsStreakToday": 0,
        "arcadeLeftToday": FREE_GAME_ROUNDS,
        "arcadeAdUsedToday": 0,
        "lastGamesDate": t_key,
        "adSpinCap": 3,
        "refCount": 0,
        "refEarn": 0,
        "referredBy": "",
        "checkinStreak": 0,
        "lastCheckinDate": "",
        "claimed": {},
        "claimedAchievements": {},
        "dailyTopTapAchDate": t_key,
    }


def normalize_user_state(u, name_hint=None):
    t_key = today_str()
    y_key = yesterday_str()

    u.setdefault("balance", 0)
    u.setdefault("lastTapAt", 0)
    u.setdefault("clicks", 0)
    u.setdefault("stageStep", DEFAULT_STAGE_STEP)
    u["stageStep"] = max(MIN_STAGE_STEP, min(DEFAULT_STAGE_STEP, int(u.get("stageStep") or DEFAULT_STAGE_STEP)))
    u.setdefault("currentStage", 1)
    u["currentStage"] = max(1, int(u.get("currentStage") or 1))
    u.setdefault("stageClicks", 0)
    u["stageClicks"] = max(0, int(u.get("stageClicks") or 0))
    u.setdefault("dailyBurstStreak", 0)
    u.setdefault("lastStageBurstDate", t_key)
    u.setdefault("lastStageBurstReward", 0)
    u.setdefault("lastStageBurstDoubled", False)
    u.setdefault("pendingStageBurst", None)
    u.setdefault("dailyTaps", 0)
    u.setdefault("dailyTapDate", t_key)
    u.setdefault("adsToday", 0)
    u.setdefault("totalAdsWatched", 0)
    u.setdefault("lastAdDate", t_key)
    u.setdefault("freeSpinsToday", 1)
    u.setdefault("adSpinsEarnedToday", 0)
    u.setdefault("lastSpinDate", t_key)
    u.setdefault("dailySpinsCount", 0)
    u.setdefault("wheelMilestoneSpins", 0)
    u.setdefault("wheelMilestoneReady", False)
    u.setdefault("dailyChallengeClaimedDate", "")
    u.setdefault("dailyLuckCardClaimedDate", "")
    u.setdefault("boxOpenedToday", False)
    u.setdefault("boxDoubledToday", False)
    u.setdefault("lastBoxCoinsReward", 0)
    u.setdefault("lastBoxDate", t_key)
    u.setdefault("cardsLeftToday", FREE_GAME_ROUNDS)
    u.setdefault("cardsAdUsedToday", 0)
    u.setdefault("cardsStreakToday", 0)
    u.setdefault("arcadeLeftToday", FREE_GAME_ROUNDS)
    u.setdefault("arcadeAdUsedToday", 0)
    u.setdefault("lastGamesDate", t_key)
    u.setdefault("adSpinCap", 3)
    u["adSpinCap"] = max(3, min(7, int(u.get("adSpinCap") or 3)))
    u.setdefault("refCount", 0)
    u.setdefault("refEarn", 0)
    u.setdefault("referredBy", "")
    u.setdefault("checkinStreak", 0)
    u.setdefault("lastCheckinDate", "")
    if not isinstance(u.get("claimed"), dict):
        u["claimed"] = {}
    if not isinstance(u.get("claimedAchievements"), dict):
        u["claimedAchievements"] = {}
    u.setdefault("dailyTopTapAchDate", t_key)

    if name_hint and (not u.get("name") or u.get("name") == "لاعب"):
        u["name"] = name_hint

    if u.get("dailyTapDate") != t_key:
        u["dailyTapDate"] = t_key
        u["dailyTaps"] = 0

    if u.get("lastStageBurstDate") != t_key:
        u["lastStageBurstDate"] = t_key
        u["dailyBurstStreak"] = 0
        u["lastStageBurstReward"] = 0
        u["lastStageBurstDoubled"] = False

    if u.get("lastAdDate") != t_key:
        u["lastAdDate"] = t_key
        u["adsToday"] = 0

    if u.get("lastSpinDate") != t_key:
        u["lastSpinDate"] = t_key
        u["freeSpinsToday"] = 1
        u["adSpinsEarnedToday"] = 0
        u["dailySpinsCount"] = 0

    if u.get("lastBoxDate") != t_key:
        u["lastBoxDate"] = t_key
        u["boxOpenedToday"] = False
        u["boxDoubledToday"] = False
        u["lastBoxCoinsReward"] = 0

    if u.get("lastGamesDate") != t_key:
        u["lastGamesDate"] = t_key
        u["cardsLeftToday"] = FREE_GAME_ROUNDS
        u["cardsAdUsedToday"] = 0
        u["cardsStreakToday"] = 0
        u["arcadeLeftToday"] = FREE_GAME_ROUNDS
        u["arcadeAdUsedToday"] = 0

    if u.get("dailyTopTapAchDate") != t_key:
        u["dailyTopTapAchDate"] = t_key
        for ach_id in DAILY_TOP_TAP_ACH_IDS:
            u["claimedAchievements"].pop(ach_id, None)

    if u.get("lastCheckinDate") and u.get("lastCheckinDate") not in (t_key, y_key):
        u["checkinStreak"] = 0

    u["balance"] = max(0, int(u.get("balance") or 0))
    return u


def get_or_create_user(users, user_id, name="لاعب", allow_create=True, sync_cloud=False):
    uid = str(user_id)
    if sync_cloud and supabase_enabled() and uid not in users:
        cloud_u = load_single_user_from_cloud(uid)
        if isinstance(cloud_u, dict):
            existing = dict(users.get(uid) or {})
            existing.update(cloud_u)
            existing["user_id"] = uid
            users[uid] = existing

    if uid not in users:
        if not allow_create:
            return None
        users[uid] = create_default_user(uid, name=name)

    return normalize_user_state(users[uid], name_hint=name)


def get_games_info(u):
    return {
        "cardsLeft": max(0, int(u.get("cardsLeftToday") or 0)),
        "cardsAdLeft": max(0, GAME_AD_ROUNDS_LIMIT - int(u.get("cardsAdUsedToday") or 0)),
        "cardsStreak": max(0, int(u.get("cardsStreakToday") or 0)),
        "arcadeLeft": max(0, int(u.get("arcadeLeftToday") or 0)),
        "arcadeAdLeft": max(0, GAME_AD_ROUNDS_LIMIT - int(u.get("arcadeAdUsedToday") or 0)),
        "arcadeMaxReward": ARCADE_MAX_REWARD,
    }


def get_rank_info(balance):
    bal = int(balance or 0)
    current_name = RANKS[0][1]
    next_rank = None
    next_threshold = None

    for idx, (threshold, r_name) in enumerate(RANKS):
        if bal >= threshold:
            current_name = r_name
            if idx + 1 < len(RANKS):
                next_rank = RANKS[idx + 1][1]
                next_threshold = RANKS[idx + 1][0]
            else:
                next_rank = None
                next_threshold = None

    return {
        "name": current_name,
        "nextRank": next_rank,
        "nextThreshold": next_threshold,
    }


def get_next_checkin_reward(u):
    t_key = today_str()
    y_key = yesterday_str()
    if u.get("lastCheckinDate") == t_key:
        streak = max(1, int(u.get("checkinStreak") or 1))
    elif u.get("lastCheckinDate") == y_key:
        streak = int(u.get("checkinStreak") or 0) + 1
    else:
        streak = 1
    return min(300, 100 + (streak - 1) * 25)


def get_upgrade_costs(u):
    spin_steps = max(0, (int(u.get("adSpinCap") or 3) - 3))
    step_reductions = max(0, (DEFAULT_STAGE_STEP - int(u.get("stageStep") or DEFAULT_STAGE_STEP)) // STAGE_STEP_DECREMENT)
    return {
        "ad_spin_cap": UPGRADE_BASE_COSTS["ad_spin_cap"] + spin_steps * 250,
        "stage_step": UPGRADE_BASE_COSTS["stage_step"] + step_reductions * 300,
    }


def get_spin_info(u):
    cap = int(u.get("adSpinCap") or 3)
    earned_today = int(u.get("adSpinsEarnedToday") or 0)
    free_left = int(u.get("freeSpinsToday") or 0)
    milestone_prog = max(0, min(WHEEL_MILESTONE_SPINS, int(u.get("wheelMilestoneSpins") or 0)))
    milestone_ready = bool(u.get("wheelMilestoneReady")) or (milestone_prog >= WHEEL_MILESTONE_SPINS)
    return {
        "totalLeft": max(0, free_left),
        "adSpinsEarnedToday": earned_today,
        "adSpinsLimit": cap,
        "milestoneTarget": WHEEL_MILESTONE_SPINS,
        "milestoneProgress": milestone_prog,
        "milestoneReady": milestone_ready,
        "milestoneReward": WHEEL_MILESTONE_REWARD,
    }


def get_box_info(u):
    taps = int(u.get("dailyTaps") or 0)
    opened = bool(u.get("boxOpenedToday"))
    doubled = bool(u.get("boxDoubledToday"))
    last_coins = int(u.get("lastBoxCoinsReward") or 0)
    ready = (not opened) and (taps >= DAILY_BOX_TAPS)
    return {
        "requiredTaps": DAILY_BOX_TAPS,
        "dailyTaps": taps,
        "ready": ready,
        "openedToday": opened,
        "doubledToday": doubled,
        "canDoubleWithAd": bool(opened and not doubled and last_coins > 0),
    }


def get_daily_challenge_info(u):
    t_key = today_str()
    taps_today = int(u.get("dailyTaps") or 0)
    spins_today = int(u.get("dailySpinsCount") or 0)
    claimed = u.get("dailyChallengeClaimedDate") == t_key
    completed = (taps_today >= DAILY_CHALLENGE_TAPS) and (spins_today >= DAILY_CHALLENGE_SPINS)
    return {
        "requiredTaps": DAILY_CHALLENGE_TAPS,
        "requiredSpins": DAILY_CHALLENGE_SPINS,
        "tapsToday": taps_today,
        "spinsToday": spins_today,
        "reward": DAILY_CHALLENGE_REWARD,
        "completed": completed,
        "claimed": claimed,
    }


def get_achievements_payload(u):
    claimed_map = u.get("claimedAchievements") or {}
    out = []
    for ach in ACHIEVEMENTS_DEF:
        is_claimed = bool(claimed_map.get(ach["id"]))
        if ach["id"] in DAILY_TOP_TAP_ACH_IDS and is_claimed:
            continue
        metric = ach["metric"]
        current = int(u.get(metric) or 0)
        target = int(ach["target"])
        unlocked = is_claimed or (current >= target)
        out.append({
            "id": ach["id"],
            "title": ach["title"],
            "target": target,
            "current": min(current, target) if not unlocked else max(current, target),
            "reward": int(ach["reward"]),
            "unlocked": unlocked,
            "claimed": is_claimed,
        })
    return out


def verify_telegram_init_data(init_data):
    if not init_data or not BOT_TOKEN:
        return None
    parsed = dict(urllib.parse.parse_qsl(init_data, keep_blank_values=True))
    received_hash = parsed.pop("hash", "")
    if not received_hash:
        return None

    try:
        auth_date = int(parsed.get("auth_date") or "0")
    except ValueError:
        return None
    if auth_date <= 0 or (time.time() - auth_date) > MAX_AUTH_AGE_SEC:
        return None

    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
    secret_key = hmac.new(b"WebAppData", BOT_TOKEN.encode("utf-8"), hashlib.sha256).digest()
    computed_hash = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(computed_hash, received_hash):
        return None

    user_raw = parsed.get("user")
    if not user_raw:
        return None
    try:
        user_obj = json.loads(user_raw)
        if not isinstance(user_obj, dict) or not user_obj.get("id"):
            return None
        first_name = (user_obj.get("first_name") or "").strip()
        last_name = (user_obj.get("last_name") or "").strip()
        full_name = (first_name + " " + last_name).strip() or user_obj.get("username") or "لاعب"
        return {
            "id": str(user_obj["id"]),
            "name": full_name,
        }
    except Exception:
        return None


def check_channel_membership(tg_user_id):
    if not CHANNEL_USERNAME:
        return True, None, "channel_not_configured"
    if not BOT_TOKEN:
        return False, CHANNEL_USERNAME, "bot_token_missing"

    chat_id = CHANNEL_USERNAME if CHANNEL_USERNAME.startswith("@") else f"@{CHANNEL_USERNAME}"
    url = (
        f"https://api.telegram.org/bot{BOT_TOKEN}/getChatMember"
        f"?chat_id={urllib.parse.quote(chat_id)}&user_id={urllib.parse.quote(str(tg_user_id))}"
    )
    try:
        with urllib.request.urlopen(url, timeout=6) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            if not payload.get("ok"):
                return False, chat_id, "not_channel_member"
            status = (payload.get("result") or {}).get("status", "")
            if status in ("creator", "administrator", "member", "restricted"):
                return True, chat_id, None
            return False, chat_id, "not_channel_member"
    except Exception:
        return False, chat_id, "check_failed"


def pick_wheel_prize():
    total_w = sum(p["weight"] for p in WHEEL_PRIZES)
    r = int.from_bytes(os.urandom(4), "big") % max(1, total_w)
    acc = 0
    for p in WHEEL_PRIZES:
        acc += p["weight"]
        if r < acc:
            return p
    return WHEEL_PRIZES[0]


def user_withdraws_list(all_withdraws, user_id):
    uid = str(user_id)
    return [w for w in all_withdraws if str(w.get("user_id")) == uid][:15]


def get_cached_index_html():
    index_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html")
    if not os.path.exists(index_path):
        return None
    mtime = os.path.getmtime(index_path)
    if INDEX_HTML_CACHE["content"] is None or INDEX_HTML_CACHE["mtime"] != mtime:
        with open(index_path, "r", encoding="utf-8") as f:
            INDEX_HTML_CACHE["content"] = f.read()
            INDEX_HTML_CACHE["mtime"] = mtime
    return INDEX_HTML_CACHE["content"]


class GameHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):
        pass

    def add_cors_headers(self):
        if ALLOWED_ORIGIN:
            self.send_header("Access-Control-Allow-Origin", ALLOWED_ORIGIN)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Telegram-Init-Data")
            self.send_header("Vary", "Origin")

    def do_OPTIONS(self):
        self.send_response(204)
        self.add_cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def send_json(self, code, payload, cache_control="no-store"):
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.add_cors_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", cache_control)
        self.end_headers()
        self.wfile.write(raw)

    def send_html(self, code, html_text):
        raw = html_text.encode("utf-8")
        self.send_response(code)
        self.add_cors_headers()
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def read_json_body(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0 or length > 65536:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def auth_tg_user(self):
        init_data = self.headers.get("X-Telegram-Init-Data", "")
        return verify_telegram_init_data(init_data)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            html_content = get_cached_index_html()
            if html_content is not None:
                self.send_html(200, html_content)
            else:
                self.send_html(404, "<h1>index.html not found</h1>")
            return

        if path == "/api/leaderboard":
            now = time.time()
            with STATE_GUARD:
                if LEADER_CACHE["expires_at"] > now:
                    board = list(LEADER_CACHE["board"])
                else:
                    users = ensure_users_cache_loaded()
                    ranked = sorted(
                        users.values(),
                        key=lambda x: int(x.get("balance") or 0),
                        reverse=True,
                    )[:25]
                    board = [
                        {
                            "name": u.get("name") or "لاعب",
                            "balance": int(u.get("balance") or 0),
                            "rank": get_rank_info(u.get("balance") or 0)["name"],
                        }
                        for u in ranked
                    ]
                    LEADER_CACHE["board"] = board
                    LEADER_CACHE["expires_at"] = now + 10.0
            self.send_json(200, {"ok": True, "leaderboard": board}, cache_control="public, max-age=10")
            return

        if path == "/api/withdraws":
            tg_user = self.auth_tg_user()
            if not tg_user:
                self.send_json(401, {"ok": False, "error": "unauthorized"})
                return
            withdraws = ensure_withdraws_cache_loaded()
            self.send_json(200, {"ok": True, "withdraws": user_withdraws_list(withdraws, tg_user["id"])})
            return

        self.send_json(404, {"ok": False, "error": "not_found"})

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        tg_user = self.auth_tg_user()
        if not tg_user:
            self.send_json(401, {"ok": False, "error": "unauthorized"})
            return

        body = self.read_json_body()
        user_lock = get_user_lock(tg_user["id"])

        with user_lock:
            users = ensure_users_cache_loaded()
            u = get_or_create_user(
                users,
                tg_user["id"],
                name=tg_user["name"],
                allow_create=True,
                sync_cloud=(path == "/api/session"),
            )
            self._handle_authed_post(path, body, tg_user, users, u)

    def _handle_authed_post(self, path, body, tg_user, users, u):
        if path == "/api/session":
            save_user(u, users)
            withdraws = ensure_withdraws_cache_loaded()
            self.send_json(200, {
                "ok": True,
                "user": u,
                "channel": CHANNEL_USERNAME,
                "minWithdraw": MIN_WITHDRAW,
                "minAdsForWithdraw": MIN_ADS_FOR_WITHDRAW,
                "minRefsForWithdraw": MIN_REFS_FOR_WITHDRAW,
                "dailyAdLimit": DAILY_AD_LIMIT,
                "pointsPerUsdt": POINTS_PER_USDT,
                "dzdPerUsdt": DZD_PER_USDT,
                "nextCheckinReward": get_next_checkin_reward(u),
                "dailyLuckCardReward": DAILY_LUCK_CARD_REWARD,
                "spin": get_spin_info(u),
                "mysteryBox": get_box_info(u),
                "games": get_games_info(u),
                "dailyChallenge": get_daily_challenge_info(u),
                "rank": get_rank_info(u["balance"]),
                "achievements": get_achievements_payload(u),
                "upgradeCosts": get_upgrade_costs(u),
                "withdraws": user_withdraws_list(withdraws, tg_user["id"]),
            })
            return

        if path == "/api/ad/challenge":
            if int(u.get("adsToday") or 0) >= DAILY_AD_LIMIT:
                self.send_json(200, {"ok": False, "error": "ad_limit_reached", "user": u})
                return
            purpose = str(body.get("purpose") or "general").strip()
            token = issue_ad_token(tg_user["id"], purpose)
            self.send_json(200, {"ok": True, "adToken": token})
            return

        if path == "/api/turbo/activate":
            if int(u.get("adsToday") or 0) >= DAILY_AD_LIMIT:
                self.send_json(200, {"ok": False, "error": "ad_limit_reached", "user": u})
                return
            if not consume_ad_token(body.get("adToken"), tg_user["id"], "turbo"):
                self.send_json(200, {"ok": False, "error": "ad_not_verified", "user": u})
                return
            u["adsToday"] = int(u.get("adsToday") or 0) + 1
            u["totalAdsWatched"] = int(u.get("totalAdsWatched") or 0) + 1
            save_user(u, users)
            self.send_json(200, {
                "ok": True,
                "durationSec": 30,
                "multiplier": 2,
                "user": u,
                "rank": get_rank_info(u["balance"]),
            })
            return

        if path == "/api/daily-luck-card/claim":
            t_key = today_str()
            if u.get("dailyLuckCardClaimedDate") == t_key:
                self.send_json(200, {"ok": False, "error": "already_claimed", "user": u})
                return
            bonus, note = roll_random_surprise(chance_percent=22, min_bonus=15, max_bonus=40)
            reward = DAILY_LUCK_CARD_REWARD + bonus
            u["dailyLuckCardClaimedDate"] = t_key
            u["balance"] = int(u.get("balance") or 0) + reward
            save_user(u, users)
            msg = f"🃏 بطاقة حظ اليوم: +{reward} نقطة" + (f" ({note})" if note else "")
            self.send_json(200, {
                "ok": True,
                "reward": reward,
                "message": msg,
                "user": u,
                "rank": get_rank_info(u["balance"]),
            })
            return

        if path == "/api/games/cards":
            if int(u.get("cardsLeftToday") or 0) <= 0:
                self.send_json(200, {"ok": False, "error": "no_card_rounds", "user": u, "games": get_games_info(u)})
                return
            try:
                picked_idx = int(body.get("cardIndex") or 0)
            except Exception:
                picked_idx = 0
            picked_idx = max(0, min(2, picked_idx))

            u["cardsLeftToday"] = int(u["cardsLeftToday"]) - 1
            revealed = [
                CARD_PRIZES[int.from_bytes(os.urandom(2), "big") % len(CARD_PRIZES)],
                CARD_PRIZES[int.from_bytes(os.urandom(2), "big") % len(CARD_PRIZES)],
                CARD_PRIZES[int.from_bytes(os.urandom(2), "big") % len(CARD_PRIZES)],
            ]
            prize = revealed[picked_idx]

            streak_bonus = 0
            if prize.get("wins_streak"):
                u["cardsStreakToday"] = int(u.get("cardsStreakToday") or 0) + 1
                streak_bonus = min(20, max(0, int(u["cardsStreakToday"]) - 1) * 5)
            else:
                u["cardsStreakToday"] = 0

            total_coins = int(prize["coins"]) + streak_bonus
            if total_coins > 0:
                u["balance"] = int(u.get("balance") or 0) + total_coins

            bonus_txt = f" (+{streak_bonus} مكافأة سلسلة)" if streak_bonus > 0 else ""
            msg = f"{prize['msg']}{bonus_txt}"
            save_user(u, users)
            self.send_json(200, {
                "ok": True,
                "message": msg,
                "symbol": prize["symbol"],
                "revealedCards": revealed,
                "user": u,
                "games": get_games_info(u),
                "rank": get_rank_info(u["balance"]),
            })
            return

        if path == "/api/games/arcade":
            if int(u.get("arcadeLeftToday") or 0) <= 0:
                self.send_json(200, {"ok": False, "error": "no_arcade_rounds", "user": u, "games": get_games_info(u)})
                return
            try:
                stars = int(body.get("stars") or 0)
            except Exception:
                stars = 0
            stars = max(0, min(9, stars))
            reward = min(ARCADE_MAX_REWARD, stars * ARCADE_REWARD_PER_STAR)
            u["arcadeLeftToday"] = int(u["arcadeLeftToday"]) - 1
            if reward > 0:
                u["balance"] = int(u.get("balance") or 0) + reward
            save_user(u, users)
            self.send_json(200, {
                "ok": True,
                "reward": reward,
                "message": f"جمعت {stars} نجوم — +{reward} نقطة",
                "user": u,
                "games": get_games_info(u),
                "rank": get_rank_info(u["balance"]),
            })
            return

        if path == "/api/games/grant-ad":
            game_key = str(body.get("game") or "").strip().lower()
            field_map = {
                "cards": ("cardsAdUsedToday", "cardsLeftToday"),
                "arcade": ("arcadeAdUsedToday", "arcadeLeftToday"),
            }
            if game_key not in field_map:
                self.send_json(200, {"ok": False, "error": "unknown_game", "user": u, "games": get_games_info(u)})
                return
            used_field, left_field = field_map[game_key]
            used_today = int(u.get(used_field) or 0)
            if used_today >= GAME_AD_ROUNDS_LIMIT:
                self.send_json(200, {"ok": False, "error": "game_ad_limit", "user": u, "games": get_games_info(u)})
                return
            if int(u.get("adsToday") or 0) >= DAILY_AD_LIMIT:
                self.send_json(200, {"ok": False, "error": "ad_limit_reached", "user": u, "games": get_games_info(u)})
                return
            if not consume_ad_token(body.get("adToken"), tg_user["id"], "game_round_" + game_key):
                self.send_json(200, {"ok": False, "error": "ad_not_verified", "user": u, "games": get_games_info(u)})
                return
            u["adsToday"] = int(u.get("adsToday") or 0) + 1
            u["totalAdsWatched"] = int(u.get("totalAdsWatched") or 0) + 1
            u[used_field] = used_today + 1
            u[left_field] = int(u.get(left_field) or 0) + 1
            save_user(u, users)
            self.send_json(200, {"ok": True, "user": u, "games": get_games_info(u)})
            return

        if path == "/api/tap":
            now = int(time.time())
            step = int(u.get("stageStep") or DEFAULT_STAGE_STEP)
            stage_num = max(1, int(u.get("currentStage") or 1))
            stage_goal = stage_num * step
            is_boss = (stage_num % 3 == 0)
            requested_taps = int(body.get("taps") or 1)
            applied_taps = max(1, min(40, requested_taps))

            prev_stage_clicks = max(0, int(u.get("stageClicks") or 0))
            next_stage_clicks = prev_stage_clicks + applied_taps

            if next_stage_clicks >= stage_goal:
                u["stageClicks"] = stage_goal
                if not isinstance(u.get("pendingStageBurst"), dict):
                    u["pendingStageBurst"] = {
                        "stageNumber": stage_num,
                        "stageGoal": stage_goal,
                        "minReward": stage_num * 100,
                        "maxReward": stage_num * 100 + 400 + (200 if is_boss else 0),
                    }
            else:
                u["stageClicks"] = next_stage_clicks

            u["lastTapAt"] = now
            u["clicks"] = max(0, int(u.get("clicks") or 0)) + applied_taps
            u["dailyTaps"] = int(u.get("dailyTaps") or 0) + applied_taps
            save_user(u, users)

            self.send_json(200, {
                "ok": True,
                "appliedTaps": applied_taps,
                "user": u,
                "mysteryBox": get_box_info(u),
                "dailyChallenge": get_daily_challenge_info(u),
                "rank": get_rank_info(u["balance"]),
                "achievements": get_achievements_payload(u),
            })
            return

        if path == "/api/stage-burst/claim":
            pending = u.get("pendingStageBurst")
            if not isinstance(pending, dict) or not pending.get("stageNumber"):
                self.send_json(200, {"ok": False, "error": "no_pending_burst", "user": u})
                return
            if int(u.get("adsToday") or 0) >= DAILY_AD_LIMIT:
                self.send_json(200, {"ok": False, "error": "ad_limit_reached", "user": u})
                return
            if not consume_ad_token(body.get("adToken"), tg_user["id"], "stage_burst"):
                self.send_json(200, {"ok": False, "error": "ad_not_verified", "user": u})
                return

            stage_num = int(pending.get("stageNumber") or 1)
            base_reward = compute_stage_burst_reward(stage_num)
            boss_bonus = 200 if (stage_num % 3 == 0) else 0

            t_key = today_str()
            if u.get("lastStageBurstDate") != t_key:
                u["lastStageBurstDate"] = t_key
                u["dailyBurstStreak"] = 0

            next_streak = int(u.get("dailyBurstStreak") or 0) + 1
            u["dailyBurstStreak"] = next_streak

            streak_bonus = 0
            if next_streak == 3:
                streak_bonus = 150
            elif next_streak == 5:
                streak_bonus = 300

            total_reward = base_reward + boss_bonus + streak_bonus
            u["pendingStageBurst"] = None
            u["currentStage"] = stage_num + 1
            u["stageClicks"] = 0
            u["lastStageBurstReward"] = base_reward + boss_bonus
            u["lastStageBurstDoubled"] = False
            u["adsToday"] = int(u.get("adsToday") or 0) + 1
            u["totalAdsWatched"] = int(u.get("totalAdsWatched") or 0) + 1
            u["balance"] = int(u.get("balance") or 0) + total_reward
            save_user(u, users)

            self.send_json(200, {
                "ok": True,
                "reward": total_reward,
                "baseReward": base_reward,
                "bossBonus": boss_bonus,
                "streakBonus": streak_bonus,
                "dailyBurstStreak": next_streak,
                "stageNumber": stage_num,
                "user": u,
                "rank": get_rank_info(u["balance"]),
            })
            return

        if path == "/api/stage-burst/double-ad":
            if bool(u.get("lastStageBurstDoubled")):
                self.send_json(200, {"ok": False, "error": "already_doubled", "user": u})
                return
            bonus = int(u.get("lastStageBurstReward") or 0)
            if bonus <= 0:
                self.send_json(200, {"ok": False, "error": "no_burst_to_double", "user": u})
                return
            if int(u.get("adsToday") or 0) >= DAILY_AD_LIMIT:
                self.send_json(200, {"ok": False, "error": "ad_limit_reached", "user": u})
                return
            if not consume_ad_token(body.get("adToken"), tg_user["id"], "double_burst"):
                self.send_json(200, {"ok": False, "error": "ad_not_verified", "user": u})
                return

            u["lastStageBurstDoubled"] = True
            u["adsToday"] = int(u.get("adsToday") or 0) + 1
            u["totalAdsWatched"] = int(u.get("totalAdsWatched") or 0) + 1
            u["balance"] = int(u.get("balance") or 0) + bonus
            save_user(u, users)

            self.send_json(200, {
                "ok": True,
                "bonus": bonus,
                "user": u,
                "rank": get_rank_info(u["balance"]),
            })
            return

        if path == "/api/spin":
            if int(u.get("freeSpinsToday") or 0) <= 0:
                self.send_json(200, {"ok": False, "error": "no_spins", "user": u, "spin": get_spin_info(u)})
                return
            u["freeSpinsToday"] = int(u["freeSpinsToday"]) - 1
            u["dailySpinsCount"] = int(u.get("dailySpinsCount") or 0) + 1

            if not bool(u.get("wheelMilestoneReady")):
                next_prog = int(u.get("wheelMilestoneSpins") or 0) + 1
                if next_prog >= WHEEL_MILESTONE_SPINS:
                    u["wheelMilestoneSpins"] = WHEEL_MILESTONE_SPINS
                    u["wheelMilestoneReady"] = True
                else:
                    u["wheelMilestoneSpins"] = next_prog

            prize = pick_wheel_prize()
            bonus, note = roll_random_surprise(chance_percent=18, min_bonus=15, max_bonus=45)
            total_coins = int(prize["coins"]) + bonus
            if total_coins > 0:
                u["balance"] = int(u.get("balance") or 0) + total_coins
            save_user(u, users)
            self.send_json(200, {
                "ok": True,
                "prize": prize,
                "surpriseBonus": bonus,
                "surpriseNote": note,
                "user": u,
                "spin": get_spin_info(u),
                "dailyChallenge": get_daily_challenge_info(u),
                "rank": get_rank_info(u["balance"]),
            })
            return

        if path == "/api/spin/claim-milestone":
            sp_info = get_spin_info(u)
            if not sp_info["milestoneReady"]:
                self.send_json(200, {"ok": False, "error": "milestone_not_ready", "user": u, "spin": sp_info})
                return
            if int(u.get("adsToday") or 0) >= DAILY_AD_LIMIT:
                self.send_json(200, {"ok": False, "error": "ad_limit_reached", "user": u, "spin": sp_info})
                return
            if not consume_ad_token(body.get("adToken"), tg_user["id"], "wheel_milestone"):
                self.send_json(200, {"ok": False, "error": "ad_not_verified", "user": u, "spin": sp_info})
                return
            reward = WHEEL_MILESTONE_REWARD
            u["wheelMilestoneReady"] = False
            u["wheelMilestoneSpins"] = 0
            u["adsToday"] = int(u.get("adsToday") or 0) + 1
            u["totalAdsWatched"] = int(u.get("totalAdsWatched") or 0) + 1
            u["balance"] = int(u.get("balance") or 0) + reward
            save_user(u, users)
            self.send_json(200, {
                "ok": True,
                "reward": reward,
                "user": u,
                "spin": get_spin_info(u),
                "rank": get_rank_info(u["balance"]),
            })
            return

        if path == "/api/spin/grant-ad":
            cap = int(u.get("adSpinCap") or 3)
            earned = int(u.get("adSpinsEarnedToday") or 0)
            if earned >= cap:
                self.send_json(200, {"ok": False, "error": "ad_spin_limit", "user": u, "spin": get_spin_info(u)})
                return
            if int(u.get("adsToday") or 0) >= DAILY_AD_LIMIT:
                self.send_json(200, {"ok": False, "error": "ad_limit_reached", "user": u, "spin": get_spin_info(u)})
                return
            if not consume_ad_token(body.get("adToken"), tg_user["id"], "ad_spin"):
                self.send_json(200, {"ok": False, "error": "ad_not_verified", "user": u, "spin": get_spin_info(u)})
                return
            u["adsToday"] = int(u.get("adsToday") or 0) + 1
            u["totalAdsWatched"] = int(u.get("totalAdsWatched") or 0) + 1
            u["adSpinsEarnedToday"] = earned + 1
            u["freeSpinsToday"] = int(u.get("freeSpinsToday") or 0) + 1
            save_user(u, users)
            self.send_json(200, {"ok": True, "user": u, "spin": get_spin_info(u)})
            return

        if path == "/api/mystery-box/open":
            box = get_box_info(u)
            if box["openedToday"] or not box["ready"]:
                self.send_json(200, {"ok": False, "error": "box_not_ready", "user": u, "mysteryBox": box})
                return
            base_coins = 120
            bonus, note = roll_random_surprise(chance_percent=25, min_bonus=20, max_bonus=50)
            coins_reward = base_coins + bonus
            u["boxOpenedToday"] = True
            u["lastBoxCoinsReward"] = coins_reward
            u["balance"] = int(u.get("balance") or 0) + coins_reward
            save_user(u, users)
            self.send_json(200, {
                "ok": True,
                "reward": {"label": f"+{coins_reward} نقطة", "coins": coins_reward},
                "surpriseBonus": bonus,
                "surpriseNote": note,
                "user": u,
                "mysteryBox": get_box_info(u),
                "rank": get_rank_info(u["balance"]),
            })
            return

        if path == "/api/mystery-box/double-ad":
            box = get_box_info(u)
            bonus = int(u.get("lastBoxCoinsReward") or 0)
            if not box["canDoubleWithAd"] or bonus <= 0:
                self.send_json(200, {"ok": False, "error": "cannot_double_box", "user": u, "mysteryBox": box})
                return
            if int(u.get("adsToday") or 0) >= DAILY_AD_LIMIT:
                self.send_json(200, {"ok": False, "error": "ad_limit_reached", "user": u, "mysteryBox": box})
                return
            if not consume_ad_token(body.get("adToken"), tg_user["id"], "double_box"):
                self.send_json(200, {"ok": False, "error": "ad_not_verified", "user": u, "mysteryBox": box})
                return
            u["adsToday"] = int(u.get("adsToday") or 0) + 1
            u["totalAdsWatched"] = int(u.get("totalAdsWatched") or 0) + 1
            u["boxDoubledToday"] = True
            u["balance"] = int(u.get("balance") or 0) + bonus
            save_user(u, users)
            self.send_json(200, {
                "ok": True,
                "bonus": bonus,
                "user": u,
                "mysteryBox": get_box_info(u),
                "rank": get_rank_info(u["balance"]),
            })
            return

        if path == "/api/daily-challenge/claim":
            ch = get_daily_challenge_info(u)
            if ch["claimed"] or not ch["completed"]:
                self.send_json(200, {"ok": False, "error": "challenge_not_ready", "user": u, "dailyChallenge": ch})
                return
            bonus, note = roll_random_surprise(chance_percent=20, min_bonus=15, max_bonus=35)
            reward = int(ch["reward"]) + bonus
            u["dailyChallengeClaimedDate"] = today_str()
            u["balance"] = int(u.get("balance") or 0) + reward
            save_user(u, users)
            self.send_json(200, {
                "ok": True,
                "reward": reward,
                "surpriseBonus": bonus,
                "surpriseNote": note,
                "user": u,
                "dailyChallenge": get_daily_challenge_info(u),
                "rank": get_rank_info(u["balance"]),
            })
            return

        if path == "/api/achievement/claim":
            ach_id = str(body.get("achievementId") or "")
            ach_def = next((a for a in ACHIEVEMENTS_DEF if a["id"] == ach_id), None)
            if not ach_def:
                self.send_json(200, {"ok": False, "error": "invalid_achievement", "user": u})
                return
            claimed_map = u.setdefault("claimedAchievements", {})
            if claimed_map.get(ach_id):
                self.send_json(200, {"ok": False, "error": "already_claimed", "user": u})
                return
            current_val = int(u.get(ach_def["metric"]) or 0)
            if current_val < int(ach_def["target"]):
                self.send_json(200, {"ok": False, "error": "not_unlocked", "user": u})
                return
            reward = int(ach_def["reward"])
            claimed_map[ach_id] = True
            if ach_id in DAILY_TOP_TAP_ACH_IDS:
                u["dailyTopTapAchDate"] = today_str()
            u["balance"] = int(u.get("balance") or 0) + reward
            save_user(u, users)
            self.send_json(200, {
                "ok": True,
                "reward": reward,
                "user": u,
                "achievements": get_achievements_payload(u),
                "rank": get_rank_info(u["balance"]),
            })
            return

        if path == "/api/upgrade":
            upg_type = str(body.get("type") or "")
            costs = get_upgrade_costs(u)
            if upg_type == "ad_spin_cap":
                cur_cap = int(u.get("adSpinCap") or 3)
                cost = int(costs["ad_spin_cap"])
                if cur_cap >= 7 or int(u.get("balance") or 0) < cost:
                    self.send_json(200, {"ok": False, "error": "cannot_upgrade", "user": u, "upgradeCosts": costs})
                    return
                u["balance"] = int(u["balance"]) - cost
                u["adSpinCap"] = min(7, cur_cap + 1)
                save_user(u, users)
                self.send_json(200, {
                    "ok": True,
                    "user": u,
                    "spin": get_spin_info(u),
                    "upgradeCosts": get_upgrade_costs(u),
                    "rank": get_rank_info(u["balance"]),
                })
                return

            if upg_type == "stage_step":
                cur_step = int(u.get("stageStep") or DEFAULT_STAGE_STEP)
                cost = int(costs["stage_step"])
                if cur_step <= MIN_STAGE_STEP or int(u.get("balance") or 0) < cost:
                    self.send_json(200, {"ok": False, "error": "cannot_upgrade", "user": u, "upgradeCosts": costs})
                    return
                u["balance"] = int(u["balance"]) - cost
                u["stageStep"] = max(MIN_STAGE_STEP, cur_step - STAGE_STEP_DECREMENT)
                save_user(u, users)
                self.send_json(200, {
                    "ok": True,
                    "user": u,
                    "spin": get_spin_info(u),
                    "upgradeCosts": get_upgrade_costs(u),
                    "rank": get_rank_info(u["balance"]),
                })
                return

            self.send_json(200, {"ok": False, "error": "unknown_upgrade", "user": u})
            return

        if path == "/api/task":
            task_id = str(body.get("taskId") or "")
            t_key = today_str()
            y_key = yesterday_str()

            if task_id == "daily_checkin":
                checkin_key = f"daily_checkin_{t_key}"
                if u.get("lastCheckinDate") == t_key or u.get("claimed", {}).get(checkin_key):
                    self.send_json(200, {"ok": False, "error": "already_claimed", "user": u})
                    return
                if u.get("lastCheckinDate") == y_key:
                    u["checkinStreak"] = int(u.get("checkinStreak") or 0) + 1
                else:
                    u["checkinStreak"] = 1
                reward = min(300, 100 + (int(u["checkinStreak"]) - 1) * 25)
                u["lastCheckinDate"] = t_key
                u.setdefault("claimed", {})[checkin_key] = True
                u["balance"] = int(u.get("balance") or 0) + reward
                save_user(u, users)
                self.send_json(200, {
                    "ok": True,
                    "reward": reward,
                    "nextCheckinReward": get_next_checkin_reward(u),
                    "user": u,
                    "rank": get_rank_info(u["balance"]),
                })
                return

            if task_id == "join_channel":
                if u.get("claimed", {}).get("join_channel"):
                    self.send_json(200, {"ok": False, "error": "already_claimed", "user": u})
                    return
                ok_member, ch_label, err_code = check_channel_membership(tg_user["id"])
                if not ok_member:
                    self.send_json(200, {
                        "ok": False,
                        "error": err_code or "not_channel_member",
                        "channel": ch_label,
                        "user": u,
                    })
                    return
                reward = 150
                u.setdefault("claimed", {})["join_channel"] = True
                u["balance"] = int(u.get("balance") or 0) + reward
                save_user(u, users)
                self.send_json(200, {
                    "ok": True,
                    "reward": reward,
                    "user": u,
                    "rank": get_rank_info(u["balance"]),
                })
                return

            if task_id == "watch_ad":
                if int(u.get("adsToday") or 0) >= DAILY_AD_LIMIT:
                    self.send_json(200, {"ok": False, "error": "ad_limit_reached", "user": u})
                    return
                if not consume_ad_token(body.get("adToken"), tg_user["id"], "task_watch_ad"):
                    self.send_json(200, {"ok": False, "error": "ad_not_verified", "user": u})
                    return
                reward = 100
                u["adsToday"] = int(u.get("adsToday") or 0) + 1
                u["totalAdsWatched"] = int(u.get("totalAdsWatched") or 0) + 1
                u["balance"] = int(u.get("balance") or 0) + reward
                save_user(u, users)
                self.send_json(200, {
                    "ok": True,
                    "reward": reward,
                    "user": u,
                    "rank": get_rank_info(u["balance"]),
                })
                return

            self.send_json(200, {"ok": False, "error": "unknown_task", "user": u})
            return

        if path == "/api/referral":
            ref_id = str(body.get("referrerId") or "").strip()
            if not ref_id or ref_id == str(tg_user["id"]) or u.get("referredBy"):
                self.send_json(200, {"ok": False, "error": "invalid_referral", "user": u})
                return
            ref_user = get_or_create_user(users, ref_id, allow_create=False, sync_cloud=True)
            if not ref_user:
                self.send_json(200, {"ok": False, "error": "referrer_not_found", "user": u})
                return
            bonus = 100
            u["referredBy"] = ref_id
            ref_user["refCount"] = int(ref_user.get("refCount") or 0) + 1
            ref_user["refEarn"] = int(ref_user.get("refEarn") or 0) + bonus
            ref_user["balance"] = int(ref_user.get("balance") or 0) + bonus
            save_user(u, users)
            save_user(ref_user, users)
            self.send_json(200, {"ok": True, "user": u, "rank": get_rank_info(u["balance"])})
            return

        if path == "/api/withdraw":
            method = str(body.get("method") or "binance").strip().lower()
            wallet = str(body.get("wallet") or "").strip()
            try:
                amount = int(body.get("amount") or 0)
            except Exception:
                amount = 0

            if method not in ("binance", "ccp"):
                self.send_json(200, {"ok": False, "error": "invalid_method", "user": u})
                return
            if not wallet or amount < MIN_WITHDRAW or int(u.get("balance") or 0) < amount:
                self.send_json(200, {"ok": False, "error": "invalid_amount_or_balance", "user": u})
                return
            if int(u.get("totalAdsWatched") or 0) < MIN_ADS_FOR_WITHDRAW:
                self.send_json(200, {
                    "ok": False,
                    "error": "ads_requirement_not_met",
                    "requiredAds": MIN_ADS_FOR_WITHDRAW,
                    "user": u,
                })
                return
            if int(u.get("refCount") or 0) < MIN_REFS_FOR_WITHDRAW:
                self.send_json(200, {
                    "ok": False,
                    "error": "refs_requirement_not_met",
                    "requiredRefs": MIN_REFS_FOR_WITHDRAW,
                    "user": u,
                })
                return

            prev_balance = int(u["balance"])
            u["balance"] = prev_balance - amount
            save_user(u, users)

            withdraws = ensure_withdraws_cache_loaded()
            usdt_amount = round(amount / max(1, POINTS_PER_USDT), 3)
            dzd_amount = round(usdt_amount * DZD_PER_USDT, 0) if method == "ccp" else None
            w_item = {
                "id": f"wd_{int(time.time())}_{tg_user['id']}",
                "user_id": str(tg_user["id"]),
                "user_name": u.get("name") or "لاعب",
                "method": method,
                "wallet": wallet,
                "amount": amount,
                "usdt_amount": usdt_amount,
                "dzd_amount": dzd_amount,
                "status": "pending",
                "created_at": int(time.time()),
            }
            saved_ok = save_withdraw_item(w_item, withdraws)
            if not saved_ok and supabase_enabled():
                u["balance"] = prev_balance
                save_user(u, users)
                self.send_json(200, {"ok": False, "error": "withdraw_save_failed", "user": u})
                return

            self.send_json(200, {
                "ok": True,
                "withdraw": w_item,
                "user": u,
                "rank": get_rank_info(u["balance"]),
            })
            return

        self.send_json(404, {"ok": False, "error": "not_found"})


def run_server():
    users = ensure_users_cache_loaded(force_cloud=True)
    withdraws = ensure_withdraws_cache_loaded(force_cloud=True)
    print(
        f"[DiGa Server] Starting on port {PORT} | "
        f"Supabase={'ON' if supabase_enabled() else 'OFF'} | "
        f"Table={USERS_TABLE} | Users={len(users)} | Withdraws={len(withdraws)}"
    )
    server = ThreadingHTTPServer(("0.0.0.0", PORT), GameHandler)
    server.serve_forever()


if __name__ == "__main__":
    run_server()
