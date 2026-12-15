import hashlib
import hmac
import json
import os
import random
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from flask import Flask, jsonify, request, send_from_directory

app = Flask(__name__, static_folder=".", static_url_path="")

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
CHANNEL_USERNAME = os.environ.get("CHANNEL_USERNAME", "@ayoubhub").strip()
MIN_WITHDRAW = int(os.environ.get("MIN_WITHDRAW", "25000"))
MIN_ADS_FOR_WITHDRAW = int(os.environ.get("MIN_ADS_FOR_WITHDRAW", "5"))
MIN_REFS_FOR_WITHDRAW = int(os.environ.get("MIN_REFS_FOR_WITHDRAW", "1"))
DAILY_AD_LIMIT = int(os.environ.get("DAILY_AD_LIMIT", "25"))
DAILY_ENERGY_AD_LIMIT = int(os.environ.get("DAILY_ENERGY_AD_LIMIT", "5"))
POINTS_PER_USDT = int(os.environ.get("POINTS_PER_USDT", "25000"))
DZD_PER_USDT = int(os.environ.get("DZD_PER_USDT", "240"))

DAILY_CHALLENGE_TAPS = int(os.environ.get("DAILY_CHALLENGE_TAPS", "3"))
DAILY_CHALLENGE_SPINS = int(os.environ.get("DAILY_CHALLENGE_SPINS", "1"))
DAILY_CHALLENGE_REWARD = int(os.environ.get("DAILY_CHALLENGE_REWARD", "75"))

DB_FILE = os.environ.get("DB_FILE", "diga_db.json")
WITHDRAWS_FILE = os.environ.get("WITHDRAWS_FILE", "withdraws.json")

SUPABASE_URL = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY", "").strip()

ENERGY_REGEN_SECONDS = 5
MAX_TAPS_PER_REQUEST = 25
MIN_TAP_INTERVAL_SEC = 0.25

UPGRADE_COSTS = {
    "click_power": 400,
    "max_energy": 300,
    "ad_spin_cap": 500,
}

WHEEL_PRIZES = [
    {"id": "coins_25", "label": "+25 نقطة", "type": "coins", "amount": 25},
    {"id": "coins_50", "label": "+50 نقطة", "type": "coins", "amount": 50},
    {"id": "coins_100", "label": "+100 نقطة", "type": "coins", "amount": 100},
    {"id": "coins_200", "label": "+200 نقطة", "type": "coins", "amount": 200},
    {"id": "coins_350", "label": "+350 نقطة", "type": "coins", "amount": 350},
    {"id": "refill_energy", "label": "شحن الطاقة بالكامل ⚡", "type": "energy_full", "amount": 0},
    {"id": "coins_15", "label": "+15 نقطة", "type": "coins", "amount": 15},
    {"id": "try_again", "label": "حظ أوفر في المرة القادمة", "type": "none", "amount": 0},
]

ACHIEVEMENTS_CATALOG = [
    {"id": "taps_100", "title": "100 ضغطة على الصندوق", "metric": "clicks", "target": 100, "reward": 120},
    {"id": "taps_500", "title": "500 ضغطة على الصندوق", "metric": "clicks", "target": 500, "reward": 350},
    {"id": "taps_1500", "title": "1,500 ضغطة على الصندوق", "metric": "clicks", "target": 1500, "reward": 900},
    {"id": "ads_10", "title": "مشاهدة 10 إعلانات إجمالاً", "metric": "totalAdsWatched", "target": 10, "reward": 200},
    {"id": "ads_30", "title": "مشاهدة 30 إعلاناً إجمالاً", "metric": "totalAdsWatched", "target": 30, "reward": 550},
    {"id": "refs_1", "title": "إضافة صديق واحد", "metric": "refCount", "target": 1, "reward": 150},
    {"id": "refs_3", "title": "إضافة 3 أصدقاء", "metric": "refCount", "target": 3, "reward": 450},
]

_lock = threading.RLock()
_users = {}
_withdraws = []
_last_tap_ts = {}


def _today_str():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _yesterday_str():
    return datetime.fromtimestamp(time.time() - 86400, tz=timezone.utc).strftime("%Y-%m-%d")


def _compute_rank_info(balance):
    bal = int(balance or 0)
    if bal >= 25000:
        return {"name": "أسطورة DiGa", "nextRank": None, "nextThreshold": None}
    if bal >= 10000:
        return {"name": "محترف DiGa", "nextRank": "أسطورة DiGa", "nextThreshold": 25000}
    if bal >= 5000:
        return {"name": "صياد", "nextRank": "محترف DiGa", "nextThreshold": 10000}
    if bal >= 2500:
        return {"name": "مستكشف", "nextRank": "صياد", "nextThreshold": 5000}
    return {"name": "مبتدئ", "nextRank": "مستكشف", "nextThreshold": 2500}


def _supabase_enabled():
    return bool(SUPABASE_URL and SUPABASE_KEY)


def _supabase_headers():
    return {
        "apikey": SUPABASE_KEY,
        "Authorization": f"Bearer {SUPABASE_KEY}",
        "Content-Type": "application/json",
    }


def _supabase_load_table(table_name):
    if not _supabase_enabled():
        return None
    url = f"{SUPABASE_URL}/rest/v1/{table_name}?select=*"
    req = urllib.request.Request(url, headers=_supabase_headers(), method="GET")
    with urllib.request.urlopen(req, timeout=8) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw) if raw else []


def _supabase_upsert_users(user_list):
    if not _supabase_enabled() or not user_list:
        return
    url = f"{SUPABASE_URL}/rest/v1/diga_users?on_conflict=user_id"
    headers = _supabase_headers()
    headers["Prefer"] = "resolution=merge-duplicates"
    payload = json.dumps(user_list, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=8) as resp:
        resp.read()


def _supabase_insert_withdraw(withdraw_item):
    if not _supabase_enabled() or not withdraw_item:
        return
    url = f"{SUPABASE_URL}/rest/v1/diga_withdraws"
    headers = _supabase_headers()
    headers["Prefer"] = "return=minimal"
    payload = json.dumps(withdraw_item, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=8) as resp:
        resp.read()


def _load_json_file(path, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if data is not None else default
    except Exception:
        return default


def _save_json_file(path, data):
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _init_storage():
    global _users, _withdraws
    with _lock:
        local_users = _load_json_file(DB_FILE, {})
        local_withdraws = _load_json_file(WITHDRAWS_FILE, [])

        users_map = {}
        if isinstance(local_users, dict):
            for k, v in local_users.items():
                if isinstance(v, dict):
                    uid = str(v.get("user_id") or k)
                    v["user_id"] = uid
                    users_map[uid] = v

        withdraws_list = list(local_withdraws) if isinstance(local_withdraws, list) else []

        if _supabase_enabled():
            try:
                sb_users = _supabase_load_table("diga_users")
                if isinstance(sb_users, list):
                    for row in sb_users:
                        if isinstance(row, dict) and row.get("user_id"):
                            uid = str(row["user_id"])
                            payload = row.get("data") if isinstance(row.get("data"), dict) else row
                            clean = dict(payload)
                            clean["user_id"] = uid
                            users_map[uid] = clean
            except Exception:
                pass

            try:
                sb_withdraws = _supabase_load_table("diga_withdraws")
                if isinstance(sb_withdraws, list) and sb_withdraws:
                    parsed = []
                    for row in sb_withdraws:
                        if isinstance(row, dict):
                            item = row.get("data") if isinstance(row.get("data"), dict) else row
                            parsed.append(item)
                    if parsed:
                        withdraws_list = parsed
            except Exception:
                pass

        _users = users_map
        _withdraws = withdraws_list
        _save_json_file(DB_FILE, _users)
        _save_json_file(WITHDRAWS_FILE, _withdraws)


def _persist_users(changed_user_ids=None):
    with _lock:
        _save_json_file(DB_FILE, _users)
        if _supabase_enabled():
            ids = changed_user_ids if changed_user_ids else list(_users.keys())
            rows = []
            for uid in ids:
                u = _users.get(str(uid))
                if u:
                    rows.append({
                        "user_id": str(uid),
                        "balance": int(u.get("balance", 0)),
                        "updated_at": int(time.time()),
                        "data": u,
                    })
            if rows:
                try:
                    _supabase_upsert_users(rows)
                except Exception:
                    pass


def _persist_withdraw(withdraw_item):
    with _lock:
        _save_json_file(WITHDRAWS_FILE, _withdraws)
        if _supabase_enabled() and withdraw_item:
            try:
                _supabase_insert_withdraw({
                    "id": str(withdraw_item.get("id", "")),
                    "user_id": str(withdraw_item.get("user_id", "")),
                    "amount": int(withdraw_item.get("amount", 0)),
                    "status": str(withdraw_item.get("status", "pending")),
                    "created_at": int(withdraw_item.get("created_at", time.time())),
                    "data": withdraw_item,
                })
            except Exception:
                pass


def _default_user(user_id, name="لاعب"):
    today = _today_str()
    return {
        "user_id": str(user_id),
        "name": name or "لاعب",
        "balance": 0,
        "energy": 100,
        "maxEnergy": 100,
        "clickPow": 0,
        "clicks": 0,
        "adsToday": 0,
        "totalAdsWatched": 0,
        "energyAdRefillsToday": 0,
        "boxDoubledToday": False,
        "lastBoxCoinsReward": 0,
        "adSpinCap": 3,
        "refCount": 0,
        "refEarn": 0,
        "referredBy": "",
        "checkinStreak": 0,
        "claimed": {},
        "lastCheckinDate": "",
        "dayKey": today,
        "lastEnergyTs": int(time.time()),
        "freeSpinsToday": 1,
        "adSpinsEarnedToday": 0,
        "spinsTodayCount": 0,
        "dailyChallengeClaimed": False,
        "dailyBoxTaps": 0,
        "dailyBoxOpened": False,
    }


def _sync_user_state(user, tg_name=None):
    now_ts = int(time.time())
    today = _today_str()

    defaults = _default_user(user.get("user_id", ""), tg_name or user.get("name") or "لاعب")
    for k, v in defaults.items():
        if k not in user or user[k] is None:
            user[k] = v

    if tg_name:
        user["name"] = tg_name

    if user.get("dayKey") != today:
        user["dayKey"] = today
        user["adsToday"] = 0
        user["energyAdRefillsToday"] = 0
        user["boxDoubledToday"] = False
        user["lastBoxCoinsReward"] = 0
        user["freeSpinsToday"] = 1
        user["adSpinsEarnedToday"] = 0
        user["spinsTodayCount"] = 0
        user["dailyChallengeClaimed"] = False
        user["dailyBoxTaps"] = 0
        user["dailyBoxOpened"] = False

    max_e = max(1, int(user.get("maxEnergy") or 100))
    cur_e = int(user.get("energy") if user.get("energy") is not None else max_e)
    last_ts = int(user.get("lastEnergyTs") or now_ts)

    if cur_e < max_e and now_ts > last_ts:
        regen = (now_ts - last_ts) // ENERGY_REGEN_SECONDS
        if regen > 0:
            cur_e = min(max_e, cur_e + regen)
            user["lastEnergyTs"] = last_ts + regen * ENERGY_REGEN_SECONDS
    elif cur_e >= max_e:
        cur_e = max_e
        user["lastEnergyTs"] = now_ts

    user["energy"] = cur_e
    user["maxEnergy"] = max_e
    return user


def _verify_telegram_init_data(init_data):
    if not init_data or not BOT_TOKEN:
        return None
    try:
        parsed = dict(urllib.parse.parse_qsl(init_data, keep_blank_values=True))
        received_hash = parsed.pop("hash", "")
        if not received_hash:
            return None

        data_check_arr = [f"{k}={parsed[k]}" for k in sorted(parsed.keys())]
        data_check_string = "\n".join(data_check_arr)

        secret_key = hmac.new(b"WebAppData", BOT_TOKEN.encode("utf-8"), hashlib.sha256).digest()
        computed_hash = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()

        if not hmac.compare_digest(computed_hash, received_hash):
            return None

        auth_date = int(parsed.get("auth_date", "0"))
        if auth_date and (time.time() - auth_date) > 86400 * 7:
            return None

        user_raw = parsed.get("user", "")
        if not user_raw:
            return None
        user_obj = json.loads(user_raw)
        if not user_obj.get("id"):
            return None
        return user_obj
    except Exception:
        return None


def _get_authed_user():
    init_data = request.headers.get("X-Telegram-Init-Data", "").strip()
    if not init_data and request.is_json:
        body = request.get_json(silent=True) or {}
        init_data = str(body.get("initData", "")).strip()

    tg_user = _verify_telegram_init_data(init_data)
    if not tg_user:
        return None, None

    uid = str(tg_user["id"])
    first_name = str(tg_user.get("first_name") or "").strip()
    username = str(tg_user.get("username") or "").strip()
    display_name = first_name or (f"@{username}" if username else f"لاعب {uid[-4:]}")

    with _lock:
        if uid not in _users:
            _users[uid] = _default_user(uid, display_name)
        user = _sync_user_state(_users[uid], display_name)
        return uid, user


def _check_channel_membership(user_id):
    if not BOT_TOKEN:
        return False, "bot_token_missing"
    ch = CHANNEL_USERNAME.strip()
    if not ch:
        return False, "channel_not_configured"
    if not ch.startswith("@") and not ch.startswith("-100"):
        ch = "@" + ch

    query = urllib.parse.urlencode({"chat_id": ch, "user_id": str(user_id)})
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/getChatMember?{query}"
    try:
        with urllib.request.urlopen(url, timeout=8) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        if not payload.get("ok"):
            return False, "check_failed"
        status = (payload.get("result") or {}).get("status", "")
        if status in ("creator", "administrator", "member", "restricted"):
            return True, None
        return False, "not_channel_member"
    except Exception:
        return False, "check_failed"


def _get_next_checkin_reward(user):
    streak = int(user.get("checkinStreak") or 0)
    return 100 + min(streak, 10) * 20


def _get_spin_payload(user):
    free_left = max(0, int(user.get("freeSpinsToday") or 0))
    ad_earned = int(user.get("adSpinsEarnedToday") or 0)
    ad_cap = int(user.get("adSpinCap") or 3)
    return {
        "totalLeft": free_left,
        "adSpinsEarnedToday": ad_earned,
        "adSpinsLimit": ad_cap,
    }


def _get_box_payload(user):
    req_taps = 30
    daily_taps = int(user.get("dailyBoxTaps") or 0)
    opened = bool(user.get("dailyBoxOpened"))
    doubled = bool(user.get("boxDoubledToday"))
    last_coins = int(user.get("lastBoxCoinsReward") or 0)
    ready = (not opened) and (daily_taps >= req_taps)
    return {
        "requiredTaps": req_taps,
        "dailyTaps": daily_taps,
        "ready": ready,
        "openedToday": opened,
        "canDoubleWithAd": bool(opened and not doubled and last_coins > 0),
        "doubledToday": doubled,
    }


def _get_daily_challenge_payload(user):
    req_taps = max(1, DAILY_CHALLENGE_TAPS)
    req_spins = max(1, DAILY_CHALLENGE_SPINS)
    taps_today = int(user.get("dailyBoxTaps") or 0)
    spins_today = int(user.get("spinsTodayCount") or 0)
    claimed = bool(user.get("dailyChallengeClaimed"))
    completed = (taps_today >= req_taps) and (spins_today >= req_spins)
    return {
        "requiredTaps": req_taps,
        "requiredSpins": req_spins,
        "tapsToday": taps_today,
        "spinsToday": spins_today,
        "reward": DAILY_CHALLENGE_REWARD,
        "completed": completed,
        "claimed": claimed,
    }


def _get_achievements_payload(user):
    claimed_map = user.get("claimed") if isinstance(user.get("claimed"), dict) else {}
    out = []
    for item in ACHIEVEMENTS_CATALOG:
        metric = item["metric"]
        target = int(item["target"])
        current = int(user.get(metric) or 0)
        ach_key = f"ach_{item['id']}"
        is_claimed = bool(claimed_map.get(ach_key))
        out.append({
            "id": item["id"],
            "title": item["title"],
            "reward": int(item["reward"]),
            "current": current,
            "target": target,
            "unlocked": current >= target,
            "claimed": is_claimed,
        })
    return out


def _user_withdraws(user_id):
    uid_str = str(user_id)
    items = [w for w in _withdraws if str(w.get("user_id")) == uid_str]
    items.sort(key=lambda x: int(x.get("created_at") or 0), reverse=True)
    return items[:15]


@app.route("/")
def serve_index():
    return send_from_directory(".", "index.html")


@app.route("/api/session", methods=["POST"])
def api_session():
    uid, user = _get_authed_user()
    if not uid:
        return jsonify({"ok": False, "error": "unauthorized"}), 401

    with _lock:
        _persist_users([uid])
        return jsonify({
            "ok": True,
            "user": user,
            "rank": _compute_rank_info(user.get("balance", 0)),
            "channel": CHANNEL_USERNAME,
            "minWithdraw": MIN_WITHDRAW,
            "minAdsForWithdraw": MIN_ADS_FOR_WITHDRAW,
            "minRefsForWithdraw": MIN_REFS_FOR_WITHDRAW,
            "dailyAdLimit": DAILY_AD_LIMIT,
            "dailyEnergyAdLimit": DAILY_ENERGY_AD_LIMIT,
            "pointsPerUsdt": POINTS_PER_USDT,
            "dzdPerUsdt": DZD_PER_USDT,
            "nextCheckinReward": _get_next_checkin_reward(user),
            "spin": _get_spin_payload(user),
            "mysteryBox": _get_box_payload(user),
            "dailyChallenge": _get_daily_challenge_payload(user),
            "achievements": _get_achievements_payload(user),
            "upgradeCosts": UPGRADE_COSTS,
            "withdraws": _user_withdraws(uid),
        })


@app.route("/api/tap", methods=["POST"])
def api_tap():
    uid, user = _get_authed_user()
    if not uid:
        return jsonify({"ok": False, "error": "unauthorized"}), 401

    body = request.get_json(silent=True) or {}
    raw_taps = body.get("taps", 1)
    try:
        taps = int(raw_taps)
    except Exception:
        taps = 1

    if taps < 1 or taps > MAX_TAPS_PER_REQUEST:
        return jsonify({"ok": False, "error": "invalid_taps"}), 400

    now_f = time.monotonic()
    with _lock:
        prev_f = _last_tap_ts.get(uid, 0.0)
        if (now_f - prev_f) < MIN_TAP_INTERVAL_SEC:
            return jsonify({"ok": False, "error": "too_fast", "user": user}), 429
        _last_tap_ts[uid] = now_f

        available_energy = int(user.get("energy") or 0)
        if available_energy <= 0:
            return jsonify({"ok": False, "error": "no_energy", "user": user})

        actual_taps = min(taps, available_energy)
        user["energy"] = available_energy - actual_taps
        user["lastEnergyTs"] = int(time.time())
        user["clicks"] = int(user.get("clicks") or 0) + actual_taps
        user["dailyBoxTaps"] = int(user.get("dailyBoxTaps") or 0) + actual_taps

        _persist_users([uid])
        return jsonify({
            "ok": True,
            "appliedTaps": actual_taps,
            "user": user,
            "rank": _compute_rank_info(user.get("balance", 0)),
            "mysteryBox": _get_box_payload(user),
            "dailyChallenge": _get_daily_challenge_payload(user),
            "achievements": _get_achievements_payload(user),
        })


@app.route("/api/daily-challenge/claim", methods=["POST"])
def api_claim_daily_challenge():
    uid, user = _get_authed_user()
    if not uid:
        return jsonify({"ok": False, "error": "unauthorized"}), 401

    with _lock:
        if user.get("dailyChallengeClaimed"):
            return jsonify({
                "ok": False,
                "error": "already_claimed",
                "user": user,
                "dailyChallenge": _get_daily_challenge_payload(user),
            })

        req_taps = max(1, DAILY_CHALLENGE_TAPS)
        req_spins = max(1, DAILY_CHALLENGE_SPINS)
        taps_today = int(user.get("dailyBoxTaps") or 0)
        spins_today = int(user.get("spinsTodayCount") or 0)

        if taps_today < req_taps or spins_today < req_spins:
            return jsonify({
                "ok": False,
                "error": "requirements_not_met",
                "user": user,
                "dailyChallenge": _get_daily_challenge_payload(user),
            })

        reward = int(DAILY_CHALLENGE_REWARD)
        user["dailyChallengeClaimed"] = True
        user["balance"] = int(user.get("balance") or 0) + reward

        _persist_users([uid])
        return jsonify({
            "ok": True,
            "reward": reward,
            "user": user,
            "rank": _compute_rank_info(user.get("balance", 0)),
            "dailyChallenge": _get_daily_challenge_payload(user),
        })


@app.route("/api/energy/refill-ad", methods=["POST"])
def api_refill_energy_ad():
    uid, user = _get_authed_user()
    if not uid:
        return jsonify({"ok": False, "error": "unauthorized"}), 401

    with _lock:
        used_today = int(user.get("energyAdRefillsToday") or 0)
        if used_today >= DAILY_ENERGY_AD_LIMIT:
            return jsonify({"ok": False, "error": "daily_limit_reached", "user": user})

        max_e = int(user.get("maxEnergy") or 100)
        user["energy"] = max_e
        user["lastEnergyTs"] = int(time.time())
        user["energyAdRefillsToday"] = used_today + 1

        _persist_users([uid])
        return jsonify({"ok": True, "user": user})


@app.route("/api/spin", methods=["POST"])
def api_spin():
    uid, user = _get_authed_user()
    if not uid:
        return jsonify({"ok": False, "error": "unauthorized"}), 401

    with _lock:
        free_left = int(user.get("freeSpinsToday") or 0)
        if free_left <= 0:
            return jsonify({"ok": False, "error": "no_spins", "user": user, "spin": _get_spin_payload(user)})

        user["freeSpinsToday"] = free_left - 1
        user["spinsTodayCount"] = int(user.get("spinsTodayCount") or 0) + 1
        prize = random.choice(WHEEL_PRIZES)

        if prize["type"] == "coins":
            user["balance"] = int(user.get("balance") or 0) + int(prize["amount"])
        elif prize["type"] == "energy_full":
            user["energy"] = int(user.get("maxEnergy") or 100)
            user["lastEnergyTs"] = int(time.time())

        _persist_users([uid])
        return jsonify({
            "ok": True,
            "prize": prize,
            "user": user,
            "rank": _compute_rank_info(user.get("balance", 0)),
            "spin": _get_spin_payload(user),
            "dailyChallenge": _get_daily_challenge_payload(user),
        })


@app.route("/api/spin/grant-ad", methods=["POST"])
def api_spin_grant_ad():
    uid, user = _get_authed_user()
    if not uid:
        return jsonify({"ok": False, "error": "unauthorized"}), 401

    with _lock:
        ad_earned = int(user.get("adSpinsEarnedToday") or 0)
        ad_cap = int(user.get("adSpinCap") or 3)
        if ad_earned >= ad_cap:
            return jsonify({"ok": False, "error": "ad_spin_cap_reached", "user": user, "spin": _get_spin_payload(user)})

        user["adSpinsEarnedToday"] = ad_earned + 1
        user["freeSpinsToday"] = int(user.get("freeSpinsToday") or 0) + 1

        _persist_users([uid])
        return jsonify({
            "ok": True,
            "user": user,
            "spin": _get_spin_payload(user),
        })


@app.route("/api/mystery-box/open", methods=["POST"])
def api_open_mystery_box():
    uid, user = _get_authed_user()
    if not uid:
        return jsonify({"ok": False, "error": "unauthorized"}), 401

    with _lock:
        box = _get_box_payload(user)
        if box["openedToday"]:
            return jsonify({"ok": False, "error": "already_opened", "user": user, "mysteryBox": box})
        if not box["ready"]:
            return jsonify({"ok": False, "error": "not_ready", "user": user, "mysteryBox": box})

        coin_choices = [60, 80, 120, 180, 250]
        chosen_coins = random.choice(coin_choices)
        user["balance"] = int(user.get("balance") or 0) + chosen_coins
        user["dailyBoxOpened"] = True
        user["lastBoxCoinsReward"] = chosen_coins

        _persist_users([uid])
        return jsonify({
            "ok": True,
            "reward": {"coins": chosen_coins, "label": f"+{chosen_coins} نقطة"},
            "user": user,
            "rank": _compute_rank_info(user.get("balance", 0)),
            "mysteryBox": _get_box_payload(user),
        })


@app.route("/api/mystery-box/double-ad", methods=["POST"])
def api_double_mystery_box():
    uid, user = _get_authed_user()
    if not uid:
        return jsonify({"ok": False, "error": "unauthorized"}), 401

    with _lock:
        if not user.get("dailyBoxOpened") or user.get("boxDoubledToday"):
            return jsonify({"ok": False, "error": "cannot_double", "user": user, "mysteryBox": _get_box_payload(user)})

        base_coins = int(user.get("lastBoxCoinsReward") or 0)
        if base_coins <= 0:
            return jsonify({"ok": False, "error": "no_box_coins", "user": user, "mysteryBox": _get_box_payload(user)})

        user["balance"] = int(user.get("balance") or 0) + base_coins
        user["boxDoubledToday"] = True

        _persist_users([uid])
        return jsonify({
            "ok": True,
            "bonus": base_coins,
            "user": user,
            "rank": _compute_rank_info(user.get("balance", 0)),
            "mysteryBox": _get_box_payload(user),
        })


@app.route("/api/achievement/claim", methods=["POST"])
def api_claim_achievement():
    uid, user = _get_authed_user()
    if not uid:
        return jsonify({"ok": False, "error": "unauthorized"}), 401

    body = request.get_json(silent=True) or {}
    ach_id = str(body.get("achievementId") or "").strip()
    target_item = next((a for a in ACHIEVEMENTS_CATALOG if a["id"] == ach_id), None)
    if not target_item:
        return jsonify({"ok": False, "error": "invalid_achievement"}), 400

    with _lock:
        claimed = user.setdefault("claimed", {})
        ach_key = f"ach_{ach_id}"
        if claimed.get(ach_key):
            return jsonify({"ok": False, "error": "already_claimed", "user": user, "achievements": _get_achievements_payload(user)})

        current_val = int(user.get(target_item["metric"]) or 0)
        if current_val < int(target_item["target"]):
            return jsonify({"ok": False, "error": "not_unlocked", "user": user, "achievements": _get_achievements_payload(user)})

        reward = int(target_item["reward"])
        claimed[ach_key] = True
        user["balance"] = int(user.get("balance") or 0) + reward

        _persist_users([uid])
        return jsonify({
            "ok": True,
            "reward": reward,
            "user": user,
            "rank": _compute_rank_info(user.get("balance", 0)),
            "achievements": _get_achievements_payload(user),
        })


@app.route("/api/upgrade", methods=["POST"])
def api_upgrade():
    uid, user = _get_authed_user()
    if not uid:
        return jsonify({"ok": False, "error": "unauthorized"}), 401

    body = request.get_json(silent=True) or {}
    upg_type = str(body.get("type") or "").strip()
    if upg_type not in UPGRADE_COSTS:
        return jsonify({"ok": False, "error": "invalid_upgrade"}), 400

    cost = int(UPGRADE_COSTS[upg_type])
    with _lock:
        bal = int(user.get("balance") or 0)
        if bal < cost:
            return jsonify({"ok": False, "error": "insufficient_balance", "user": user, "upgradeCosts": UPGRADE_COSTS})

        if upg_type == "max_energy":
            cur_max = int(user.get("maxEnergy") or 100)
            if cur_max >= 500:
                return jsonify({"ok": False, "error": "max_reached", "user": user, "upgradeCosts": UPGRADE_COSTS})
            next_max = min(500, cur_max + 50)
            user["balance"] = bal - cost
            user["maxEnergy"] = next_max
            user["energy"] = next_max
            user["lastEnergyTs"] = int(time.time())

        elif upg_type == "ad_spin_cap":
            cur_cap = int(user.get("adSpinCap") or 3)
            if cur_cap >= 7:
                return jsonify({"ok": False, "error": "max_reached", "user": user, "upgradeCosts": UPGRADE_COSTS})
            user["balance"] = bal - cost
            user["adSpinCap"] = min(7, cur_cap + 1)

        elif upg_type == "click_power":
            user["balance"] = bal - cost
            user["clickPow"] = int(user.get("clickPow") or 0) + 1

        _persist_users([uid])
        return jsonify({
            "ok": True,
            "user": user,
            "rank": _compute_rank_info(user.get("balance", 0)),
            "upgradeCosts": UPGRADE_COSTS,
            "spin": _get_spin_payload(user),
            "achievements": _get_achievements_payload(user),
        })


@app.route("/api/task", methods=["POST"])
def api_task():
    uid, user = _get_authed_user()
    if not uid:
        return jsonify({"ok": False, "error": "unauthorized"}), 401

    body = request.get_json(silent=True) or {}
    task_id = str(body.get("taskId") or "").strip()
    today = _today_str()
    yesterday = _yesterday_str()

    with _lock:
        claimed = user.setdefault("claimed", {})

        if task_id == "daily_checkin":
            day_key = f"daily_checkin_{today}"
            if user.get("lastCheckinDate") == today or claimed.get(day_key):
                return jsonify({"ok": False, "error": "already_claimed", "user": user})

            if user.get("lastCheckinDate") == yesterday:
                user["checkinStreak"] = int(user.get("checkinStreak") or 0) + 1
            else:
                user["checkinStreak"] = 1

            reward = _get_next_checkin_reward(user)
            user["lastCheckinDate"] = today
            claimed[day_key] = True
            user["balance"] = int(user.get("balance") or 0) + reward

            _persist_users([uid])
            return jsonify({
                "ok": True,
                "reward": reward,
                "nextCheckinReward": _get_next_checkin_reward(user),
                "user": user,
                "rank": _compute_rank_info(user.get("balance", 0)),
            })

        if task_id == "join_channel":
            if claimed.get("join_channel"):
                return jsonify({"ok": False, "error": "already_claimed", "user": user})

            is_member, err_code = _check_channel_membership(uid)
            if not is_member:
                return jsonify({
                    "ok": False,
                    "error": err_code or "not_channel_member",
                    "channel": CHANNEL_USERNAME,
                    "user": user,
                })

            reward = 150
            claimed["join_channel"] = True
            user["balance"] = int(user.get("balance") or 0) + reward

            _persist_users([uid])
            return jsonify({
                "ok": True,
                "reward": reward,
                "user": user,
                "rank": _compute_rank_info(user.get("balance", 0)),
            })

        if task_id == "watch_ad":
            ads_today = int(user.get("adsToday") or 0)
            if ads_today >= DAILY_AD_LIMIT:
                return jsonify({"ok": False, "error": "ad_limit_reached", "user": user})

            reward = 25
            user["adsToday"] = ads_today + 1
            user["totalAdsWatched"] = int(user.get("totalAdsWatched") or 0) + 1
            user["balance"] = int(user.get("balance") or 0) + reward

            _persist_users([uid])
            return jsonify({
                "ok": True,
                "reward": reward,
                "user": user,
                "rank": _compute_rank_info(user.get("balance", 0)),
            })

        return jsonify({"ok": False, "error": "unknown_task"}), 400


@app.route("/api/referral", methods=["POST"])
def api_referral():
    uid, user = _get_authed_user()
    if not uid:
        return jsonify({"ok": False, "error": "unauthorized"}), 401

    body = request.get_json(silent=True) or {}
    referrer_id = str(body.get("referrerId") or "").strip()

    if not referrer_id or referrer_id == uid:
        return jsonify({"ok": False, "error": "invalid_referrer", "user": user})

    with _lock:
        if user.get("referredBy"):
            return jsonify({"ok": False, "error": "already_referred", "user": user})

        if referrer_id not in _users:
            _users[referrer_id] = _default_user(referrer_id, f"لاعب {referrer_id[-4:]}")

        referrer = _sync_user_state(_users[referrer_id])
        ref_bonus = 100

        user["referredBy"] = referrer_id
        referrer["refCount"] = int(referrer.get("refCount") or 0) + 1
        referrer["refEarn"] = int(referrer.get("refEarn") or 0) + ref_bonus
        referrer["balance"] = int(referrer.get("balance") or 0) + ref_bonus

        _persist_users([uid, referrer_id])
        return jsonify({
            "ok": True,
            "user": user,
            "rank": _compute_rank_info(user.get("balance", 0)),
        })


@app.route("/api/withdraw", methods=["POST"])
def api_withdraw():
    uid, user = _get_authed_user()
    if not uid:
        return jsonify({"ok": False, "error": "unauthorized"}), 401

    body = request.get_json(silent=True) or {}
    method = str(body.get("method") or "binance").strip().lower()
    wallet = str(body.get("wallet") or "").strip()
    try:
        amount = int(body.get("amount", 0))
    except Exception:
        amount = 0

    if method not in ("binance", "ccp"):
        return jsonify({"ok": False, "error": "invalid_method", "user": user})

    if not wallet or len(wallet) < 4 or amount < MIN_WITHDRAW:
        return jsonify({"ok": False, "error": "invalid_input", "user": user})

    with _lock:
        total_ads = int(user.get("totalAdsWatched") or 0)
        if total_ads < MIN_ADS_FOR_WITHDRAW:
            return jsonify({
                "ok": False,
                "error": "ads_requirement_not_met",
                "requiredAds": MIN_ADS_FOR_WITHDRAW,
                "user": user,
            })

        ref_count = int(user.get("refCount") or 0)
        if ref_count < MIN_REFS_FOR_WITHDRAW:
            return jsonify({
                "ok": False,
                "error": "refs_requirement_not_met",
                "requiredRefs": MIN_REFS_FOR_WITHDRAW,
                "user": user,
            })

        bal = int(user.get("balance") or 0)
        if bal < amount:
            return jsonify({"ok": False, "error": "insufficient_balance", "user": user})

        user["balance"] = bal - amount
        usdt_amount = round(amount / max(1, POINTS_PER_USDT), 4)
        dzd_amount = round(usdt_amount * DZD_PER_USDT, 0)
        item = {
            "id": f"wd_{uid}_{int(time.time() * 1000)}",
            "user_id": uid,
            "name": user.get("name") or "لاعب",
            "method": method,
            "wallet": wallet,
            "amount": amount,
            "usdt_amount": usdt_amount,
            "dzd_amount": dzd_amount,
            "status": "pending",
            "created_at": int(time.time()),
        }
        _withdraws.append(item)

        _persist_users([uid])
        _persist_withdraw(item)

        return jsonify({
            "ok": True,
            "withdraw": item,
            "user": user,
            "rank": _compute_rank_info(user.get("balance", 0)),
        })


@app.route("/api/withdraws", methods=["GET"])
def api_withdraws():
    uid, _ = _get_authed_user()
    if not uid:
        return jsonify({"ok": False, "error": "unauthorized"}), 401

    with _lock:
        return jsonify({"ok": True, "withdraws": _user_withdraws(uid)})


@app.route("/api/leaderboard", methods=["GET"])
def api_leaderboard():
    with _lock:
        ranked = sorted(
            _users.values(),
            key=lambda u: int(u.get("balance") or 0),
            reverse=True,
        )[:20]
        board = [
            {
                "name": str(u.get("name") or "لاعب"),
                "balance": int(u.get("balance") or 0),
                "rank": _compute_rank_info(u.get("balance", 0))["name"],
            }
            for u in ranked
        ]
        return jsonify({"ok": True, "leaderboard": board})


_init_storage()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    app.run(host="0.0.0.0", port=port)
