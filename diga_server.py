import hashlib
import hmac
import json
import logging
import os
import random
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from flask import Flask, jsonify, request, send_from_directory
from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
    Update,
    WebAppInfo,
)
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

# =====================================================================
# 1) الإعدادات العامة لخادم DiGa Coin وبوت تيليغرام
# =====================================================================
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("diga_server")

BASE_DIR = Path(__file__).resolve().parent
INDEX_HTML_FILE = BASE_DIR / "index.html"
DATA_FILE = Path(os.getenv("DATA_FILE", str(BASE_DIR / "diga_users_data.json")))

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
WEBAPP_URL = os.getenv("WEBAPP_URL", "https://example.com").strip()
CHANNEL_USERNAME = os.getenv("CHANNEL_USERNAME", "@ayoubhub").strip()
SERVER_HOST = os.getenv("HOST", "0.0.0.0")
SERVER_PORT = int(os.getenv("PORT", "5000"))

DAILY_AD_LIMIT = int(os.getenv("DAILY_AD_LIMIT", "25"))
MIN_WITHDRAW = int(os.getenv("MIN_WITHDRAW", "25000"))
MIN_ADS_FOR_WITHDRAW = int(os.getenv("MIN_ADS_FOR_WITHDRAW", "5"))
MIN_REFS_FOR_WITHDRAW = int(os.getenv("MIN_REFS_FOR_WITHDRAW", "1"))
POINTS_PER_USDT = int(os.getenv("POINTS_PER_USDT", "25000"))
DZD_PER_USDT = int(os.getenv("DZD_PER_USDT", "240"))
DAILY_LUCK_CARD_REWARD = int(os.getenv("DAILY_LUCK_CARD_REWARD", "80"))
AD_WATCH_REWARD = int(os.getenv("AD_WATCH_REWARD", "100"))
REFERRAL_REWARD = int(os.getenv("REFERRAL_REWARD", "100"))
CHANNEL_JOIN_REWARD = int(os.getenv("CHANNEL_JOIN_REWARD", "150"))

UPGRADE_COSTS: Dict[str, int] = {
    "click_power": 400,
    "ad_spin_cap": 500,
    "stage_step": 600,
}

WHEEL_PRIZES: List[Dict[str, Any]] = [
    {"id": "coins_25",  "label": "+25 نقطة",  "reward": 25},
    {"id": "coins_50",  "label": "+50 نقطة",  "reward": 50},
    {"id": "coins_100", "label": "+100 نقطة", "reward": 100},
    {"id": "coins_200", "label": "+200 نقطة", "reward": 200},
    {"id": "coins_350", "label": "+350 نقطة", "reward": 350},
    {"id": "coins_75",  "label": "+75 نقطة",  "reward": 75},
    {"id": "coins_40",  "label": "+40 نقطة",  "reward": 40},
    {"id": "coins_15",  "label": "+15 نقطة",  "reward": 15},
]

# =====================================================================
# 2) سلم الإنجازات المتدرجة (x1 -> x10 -> x100)
# =====================================================================
ACHIEVEMENT_LADDER_TIERS: Dict[str, List[Dict[str, Any]]] = {
    "ads": [
        {"id": "ads_1",   "title": "مشاهدة إعلان واحد", "tier": "x1 (1/3)",   "target": 1,     "reward": 20},
        {"id": "ads_10",  "title": "مشاهدة 10 إعلانات", "tier": "x10 (2/3)",  "target": 10,    "reward": 200},
        {"id": "ads_100", "title": "مشاهدة 100 إعلان", "tier": "x100 (3/3)", "target": 100,   "reward": 2000},
    ],
    "taps": [
        {"id": "taps_100",   "title": "إنجاز الضغطات",   "tier": "x1 (1/3)",   "target": 100,   "reward": 50},
        {"id": "taps_1000",  "title": "إنجاز الضغطات",   "tier": "x10 (2/3)",  "target": 1000,  "reward": 500},
        {"id": "taps_10000", "title": "إنجاز الضغطات",   "tier": "x100 (3/3)", "target": 10000, "reward": 5000},
    ],
    "refs": [
        {"id": "refs_1",   "title": "دعوة الأصدقاء",    "tier": "x1 (1/3)",   "target": 1,     "reward": 100},
        {"id": "refs_10",  "title": "دعوة الأصدقاء",    "tier": "x10 (2/3)",  "target": 10,    "reward": 1000},
        {"id": "refs_100", "title": "دعوة الأصدقاء",    "tier": "x100 (3/3)", "target": 100,   "reward": 10000},
    ],
}


def today_utc_key() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def compute_rank(balance: int) -> Dict[str, Any]:
    bal = int(balance or 0)
    if bal >= 25000:
        return {"name": "💎 ماسي", "nextRank": None, "nextThreshold": None}
    if bal >= 10000:
        return {"name": "💠 بلاتيني", "nextRank": "💎 ماسي", "nextThreshold": 25000}
    if bal >= 5000:
        return {"name": "🥇 ذهبي", "nextRank": "💠 بلاتيني", "nextThreshold": 10000}
    if bal >= 2500:
        return {"name": "🥈 فضي", "nextRank": "🥇 ذهبي", "nextThreshold": 5000}
    return {"name": "🥉 برونزي", "nextRank": "🥈 فضي", "nextThreshold": 2500}


def _user_metric_for_track(user: Dict[str, Any], track: str) -> int:
    if track == "ads":
        return max(int(user.get("totalAdsWatched") or 0), int(user.get("adsToday") or 0))
    if track == "taps":
        return int(user.get("clicks") or 0)
    if track == "refs":
        return int(user.get("refCount") or 0)
    return 0


def build_user_achievements(user: Dict[str, Any]) -> List[Dict[str, Any]]:
    claimed_map = user.get("claimed") if isinstance(user.get("claimed"), dict) else {}
    output: List[Dict[str, Any]] = []
    for track, tiers in ACHIEVEMENT_LADDER_TIERS.items():
        current_val = _user_metric_for_track(user, track)
        chosen_tier = None
        for tier_def in tiers:
            if not bool(claimed_map.get(tier_def["id"])):
                chosen_tier = tier_def
                break
        if chosen_tier is None:
            chosen_tier = tiers[-1]
        target_val = int(chosen_tier["target"])
        output.append({
            "id": chosen_tier["id"],
            "track": track,
            "title": chosen_tier["title"],
            "tierLabel": chosen_tier["tier"],
            "target": target_val,
            "current": current_val,
            "reward": int(chosen_tier["reward"]),
            "unlocked": bool(current_val >= target_val),
            "claimed": bool(claimed_map.get(chosen_tier["id"])),
        })
    return output


def claim_user_achievement(user: Dict[str, Any], achievement_id: str) -> Dict[str, Any]:
    claimed_map = user.setdefault("claimed", {})
    if not isinstance(claimed_map, dict):
        claimed_map = {}
        user["claimed"] = claimed_map

    if claimed_map.get(achievement_id):
        return {"ok": False, "error": "already_claimed"}

    for track, tiers in ACHIEVEMENT_LADDER_TIERS.items():
        for idx, tier_def in enumerate(tiers):
            if tier_def["id"] == achievement_id:
                if idx > 0 and not claimed_map.get(tiers[idx - 1]["id"]):
                    return {"ok": False, "error": "previous_tier_not_claimed"}
                current_val = _user_metric_for_track(user, track)
                if current_val < int(tier_def["target"]):
                    return {"ok": False, "error": "not_unlocked"}
                reward_pts = int(tier_def["reward"])
                claimed_map[achievement_id] = True
                user["balance"] = int(user.get("balance") or 0) + reward_pts
                return {
                    "ok": True,
                    "reward": reward_pts,
                    "achievementId": achievement_id,
                    "achievements": build_user_achievements(user),
                }
    return {"ok": False, "error": "achievement_not_found"}


# =====================================================================
# 3) إدارة قاعدة البيانات والتهيئة اليومية للمستخدمين
# =====================================================================
def load_db() -> Dict[str, Any]:
    if not DATA_FILE.exists():
        return {"users": {}, "ad_challenges": {}}
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, dict):
                data.setdefault("users", {})
                data.setdefault("ad_challenges", {})
                return data
    except Exception as exc:
        logger.error("Failed to load DB: %s", exc)
    return {"users": {}, "ad_challenges": {}}


def save_db(db: Dict[str, Any]) -> None:
    try:
        DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(DATA_FILE, "w", encoding="utf-8") as f:
            json.dump(db, f, ensure_ascii=False, indent=2)
    except Exception as exc:
        logger.error("Failed to save DB: %s", exc)


def ensure_user_record(db: Dict[str, Any], user_id: str, name: str = "لاعب") -> Dict[str, Any]:
    users = db.setdefault("users", {})
    uid = str(user_id).strip()
    today = today_utc_key()

    if uid not in users:
        users[uid] = {
            "user_id": uid,
            "name": (name or "لاعب").strip(),
            "balance": 0,
            "clickPow": 0,
            "clicks": 0,
            "currentStage": 1,
            "stageClicks": 0,
            "stageStep": 500,
            "dailyBurstStreak": 0,
            "lastStageBurstReward": 0,
            "lastStageBurstDoubled": False,
            "pendingStageBurst": None,
            "adsToday": 0,
            "totalAdsWatched": 0,
            "adSpinCap": 3,
            "adSpinsEarnedToday": 0,
            "freeSpinsLeft": 1,
            "adSpinsLeft": 0,
            "wheelTotalSpins": 0,
            "wheelMilestoneProgress": 0,
            "wheelMilestoneReady": False,
            "boxTapsToday": 0,
            "boxOpenedToday": False,
            "boxDoubledToday": False,
            "lastBoxCoinsReward": 0,
            "cardsLeftToday": 3,
            "cardsAdLeftToday": 3,
            "cardsStreak": 0,
            "arcadeLeftToday": 3,
            "arcadeAdLeftToday": 3,
            "challengeTapsToday": 0,
            "challengeSpinsToday": 0,
            "challengeClaimedToday": False,
            "dailyLuckCardClaimedDate": "",
            "lastActiveDate": today,
            "lastCheckinDate": "",
            "checkinStreak": 0,
            "refCount": 0,
            "refEarn": 0,
            "referredBy": "",
            "claimed": {},
            "withdraws": [],
        }
    else:
        u = users[uid]
        if name and name != "لاعب":
            u["name"] = name.strip()
        u.setdefault("clickPow", 0)
        u.setdefault("clicks", 0)
        u.setdefault("currentStage", 1)
        u.setdefault("stageClicks", 0)
        u.setdefault("stageStep", 500)
        u.setdefault("dailyBurstStreak", 0)
        u.setdefault("lastStageBurstReward", 0)
        u.setdefault("lastStageBurstDoubled", False)
        u.setdefault("pendingStageBurst", None)
        u.setdefault("adsToday", 0)
        u.setdefault("totalAdsWatched", 0)
        u.setdefault("adSpinCap", 3)
        u.setdefault("adSpinsEarnedToday", 0)
        u.setdefault("freeSpinsLeft", 1)
        u.setdefault("adSpinsLeft", 0)
        u.setdefault("wheelTotalSpins", 0)
        u.setdefault("wheelMilestoneProgress", 0)
        u.setdefault("wheelMilestoneReady", False)
        u.setdefault("boxTapsToday", 0)
        u.setdefault("boxOpenedToday", False)
        u.setdefault("boxDoubledToday", False)
        u.setdefault("lastBoxCoinsReward", 0)
        u.setdefault("cardsLeftToday", 3)
        u.setdefault("cardsAdLeftToday", 3)
        u.setdefault("cardsStreak", 0)
        u.setdefault("arcadeLeftToday", 3)
        u.setdefault("arcadeAdLeftToday", 3)
        u.setdefault("challengeTapsToday", 0)
        u.setdefault("challengeSpinsToday", 0)
        u.setdefault("challengeClaimedToday", False)
        u.setdefault("dailyLuckCardClaimedDate", "")
        u.setdefault("lastCheckinDate", "")
        u.setdefault("checkinStreak", 0)
        u.setdefault("refCount", 0)
        u.setdefault("refEarn", 0)
        u.setdefault("referredBy", "")
        u.setdefault("claimed", {})
        u.setdefault("withdraws", [])

        if u.get("lastActiveDate") != today:
            u["lastActiveDate"] = today
            u["adsToday"] = 0
            u["dailyBurstStreak"] = 0
            u["lastStageBurstDoubled"] = False
            u["adSpinsEarnedToday"] = 0
            u["freeSpinsLeft"] = 1
            u["boxTapsToday"] = 0
            u["boxOpenedToday"] = False
            u["boxDoubledToday"] = False
            u["lastBoxCoinsReward"] = 0
            u["cardsLeftToday"] = 3
            u["cardsAdLeftToday"] = 3
            u["arcadeLeftToday"] = 3
            u["arcadeAdLeftToday"] = 3
            u["challengeTapsToday"] = 0
            u["challengeSpinsToday"] = 0
            u["challengeClaimedToday"] = False

    return users[uid]


def get_next_checkin_reward(user: Dict[str, Any]) -> int:
    streak = int(user.get("checkinStreak") or 0)
    return min(300, 100 + streak * 25)


def build_state_bundle(user: Dict[str, Any]) -> Dict[str, Any]:
    box_taps = int(user.get("boxTapsToday") or 0)
    box_opened = bool(user.get("boxOpenedToday"))
    box_doubled = bool(user.get("boxDoubledToday"))
    box_ready = (not box_opened) and (box_taps >= 100)

    c_taps = min(100, int(user.get("challengeTapsToday") or 0))
    c_spins = min(1, int(user.get("challengeSpinsToday") or 0))
    c_claimed = bool(user.get("challengeClaimedToday"))
    c_completed = (c_taps >= 100) and (c_spins >= 1)

    free_spins = int(user.get("freeSpinsLeft") or 0)
    ad_spins = int(user.get("adSpinsLeft") or 0)
    milestone_target = 5
    milestone_prog = int(user.get("wheelMilestoneProgress") or 0)
    milestone_ready = bool(user.get("wheelMilestoneReady")) or (milestone_prog >= milestone_target)

    return {
        "user": user,
        "channel": CHANNEL_USERNAME,
        "minWithdraw": MIN_WITHDRAW,
        "minAdsForWithdraw": MIN_ADS_FOR_WITHDRAW,
        "minRefsForWithdraw": MIN_REFS_FOR_WITHDRAW,
        "dailyAdLimit": DAILY_AD_LIMIT,
        "pointsPerUsdt": POINTS_PER_USDT,
        "dzdPerUsdt": DZD_PER_USDT,
        "nextCheckinReward": get_next_checkin_reward(user),
        "dailyLuckCardReward": DAILY_LUCK_CARD_REWARD,
        "upgradeCosts": UPGRADE_COSTS,
        "rank": compute_rank(int(user.get("balance") or 0)),
        "achievements": build_user_achievements(user),
        "spin": {
            "totalLeft": free_spins + ad_spins,
            "freeLeft": free_spins,
            "adLeft": ad_spins,
            "adSpinsEarnedToday": int(user.get("adSpinsEarnedToday") or 0),
            "adSpinsLimit": int(user.get("adSpinCap") or 3),
            "milestoneTarget": milestone_target,
            "milestoneProgress": milestone_prog,
            "milestoneReady": milestone_ready,
            "milestoneReward": 100,
        },
        "mysteryBox": {
            "requiredTaps": 100,
            "dailyTaps": box_taps,
            "ready": box_ready,
            "openedToday": box_opened,
            "doubledToday": box_doubled,
            "canDoubleWithAd": box_opened and (not box_doubled) and int(user.get("lastBoxCoinsReward") or 0) > 0,
        },
        "games": {
            "cardsLeft": int(user.get("cardsLeftToday") or 0),
            "cardsAdLeft": int(user.get("cardsAdLeftToday") or 0),
            "cardsStreak": int(user.get("cardsStreak") or 0),
            "arcadeLeft": int(user.get("arcadeLeftToday") or 0),
            "arcadeAdLeft": int(user.get("arcadeAdLeftToday") or 0),
            "arcadeMaxReward": 45,
        },
        "dailyChallenge": {
            "requiredTaps": 100,
            "requiredSpins": 1,
            "tapsToday": c_taps,
            "spinsToday": c_spins,
            "reward": 75,
            "completed": c_completed,
            "claimed": c_claimed,
        },
        "withdraws": list(reversed((user.get("withdraws") or [])[-15:])),
    }


# =====================================================================
# 4) التحقق من جلسة Telegram WebApp وتحدي الإعلانات
# =====================================================================
def verify_telegram_init_data(init_data: str) -> Optional[Dict[str, Any]]:
    if not init_data:
        return None
    try:
        parsed = dict(urllib.parse.parse_qsl(init_data, keep_blank_values=True))
    except Exception:
        return None

    received_hash = parsed.pop("hash", "")
    if not BOT_TOKEN:
        # في حال عدم ضبط BOT_TOKEN أثناء التطوير المحلي، نقبل بيانات الاختبار إن وُجد user
        raw_user = parsed.get("user")
        if raw_user:
            try:
                u_obj = json.loads(urllib.parse.unquote(raw_user))
                if isinstance(u_obj, dict) and u_obj.get("id"):
                    return u_obj
            except Exception:
                pass
        return None

    if not received_hash:
        return None

    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
    secret_key = hmac.new(b"WebAppData", BOT_TOKEN.encode("utf-8"), hashlib.sha256).digest()
    computed_hash = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()

    if not hmac.compare_digest(computed_hash, received_hash):
        return None

    raw_user = parsed.get("user")
    if not raw_user:
        return None
    try:
        u_obj = json.loads(raw_user)
        if isinstance(u_obj, dict) and u_obj.get("id"):
            return u_obj
    except Exception:
        pass
    return None


def _resolve_api_user(db: Dict[str, Any], payload: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    body = payload if isinstance(payload, dict) else {}
    init_data = (
        request.headers.get("X-Telegram-Init-Data")
        or body.get("initData")
        or ""
    ).strip()

    tg_user = verify_telegram_init_data(init_data)
    if tg_user:
        uid = str(tg_user["id"]).strip()
        full_name = (
            f"{tg_user.get('first_name', '')} {tg_user.get('last_name', '')}".strip()
            or tg_user.get("username")
            or "لاعب"
        )
        return ensure_user_record(db, uid, name=full_name)

    # دعم التوافق المباشر مع استدعاءات API المحلية التي تمرر userId / X-User-Id
    uid = (
        request.headers.get("X-User-Id")
        or request.args.get("userId")
        or body.get("userId")
        or body.get("user_id")
        or ""
    ).strip()
    if uid and not BOT_TOKEN:
        name = str(body.get("name") or request.args.get("name") or "لاعب").strip()
        return ensure_user_record(db, uid, name=name)

    return None


def issue_ad_challenge(db: Dict[str, Any], uid: str, purpose: str) -> str:
    challenges = db.setdefault("ad_challenges", {})
    now = time.time()
    # تنظيف التحديات المنتهية (أكثر من 10 دقائق)
    expired = [k for k, v in challenges.items() if now - float(v.get("created_at") or 0) > 600]
    for k in expired:
        challenges.pop(k, None)

    token = hashlib.sha256(f"{uid}:{purpose}:{now}:{random.random()}".encode("utf-8")).hexdigest()[:32]
    challenges[token] = {
        "uid": str(uid),
        "purpose": str(purpose),
        "created_at": now,
        "used": False,
    }
    return token


def consume_ad_challenge(db: Dict[str, Any], uid: str, ad_token: str) -> bool:
    token = str(ad_token or "").strip()
    if not token:
        return False
    challenges = db.setdefault("ad_challenges", {})
    entry = challenges.get(token)
    if not isinstance(entry, dict):
        return False
    if entry.get("used") or str(entry.get("uid")) != str(uid):
        return False
    if time.time() - float(entry.get("created_at") or 0) > 600:
        challenges.pop(token, None)
        return False
    entry["used"] = True
    return True


def _record_ad_watch(user: Dict[str, Any]) -> bool:
    if int(user.get("adsToday") or 0) >= DAILY_AD_LIMIT:
        return False
    user["adsToday"] = int(user.get("adsToday") or 0) + 1
    user["totalAdsWatched"] = int(user.get("totalAdsWatched") or 0) + 1
    return True


# =====================================================================
# 5) مسارات Flask لخادم DiGa Coin
# =====================================================================
app = Flask(__name__, static_folder=str(BASE_DIR))


@app.get("/")
def serve_index():
    if INDEX_HTML_FILE.exists():
        return send_from_directory(str(BASE_DIR), "index.html")
    return jsonify({"ok": True, "service": "diga_server", "status": "running"})


@app.route("/api/session", methods=["GET", "POST"])
def api_session():
    body = request.get_json(silent=True) or {}
    db = load_db()
    user = _resolve_api_user(db, body)
    if user is None:
        return jsonify({"ok": False, "error": "unauthorized_session"}), 401
    save_db(db)
    bundle = build_state_bundle(user)
    bundle["ok"] = True
    return jsonify(bundle)


@app.post("/api/tap")
def api_tap():
    body = request.get_json(silent=True) or {}
    db = load_db()
    user = _resolve_api_user(db, body)
    if user is None:
        return jsonify({"ok": False, "error": "unauthorized_session"}), 401

    taps = max(1, min(100, int(body.get("taps") or 1)))
    step = max(400, min(500, int(user.get("stageStep") or 500)))
    stage_num = max(1, int(user.get("currentStage") or 1))
    stage_goal = stage_num * step

    user["clicks"] = int(user.get("clicks") or 0) + taps
    user["boxTapsToday"] = int(user.get("boxTapsToday") or 0) + taps
    user["challengeTapsToday"] = int(user.get("challengeTapsToday") or 0) + taps

    if not user.get("pendingStageBurst"):
        new_stage_clicks = int(user.get("stageClicks") or 0) + taps
        if new_stage_clicks >= stage_goal:
            user["stageClicks"] = stage_goal
            is_boss = (stage_num % 3 == 0)
            min_r = stage_num * 100
            max_r = stage_num * 100 + 400 + (200 if is_boss else 0)
            user["pendingStageBurst"] = {
                "stageNumber": stage_num,
                "stageGoal": stage_goal,
                "minReward": min_r,
                "maxReward": max_r,
                "isBoss": is_boss,
            }
        else:
            user["stageClicks"] = new_stage_clicks

    save_db(db)
    bundle = build_state_bundle(user)
    bundle["ok"] = True
    return jsonify(bundle)


@app.post("/api/ad/challenge")
def api_ad_challenge():
    body = request.get_json(silent=True) or {}
    db = load_db()
    user = _resolve_api_user(db, body)
    if user is None:
        return jsonify({"ok": False, "error": "unauthorized_session"}), 401

    if int(user.get("adsToday") or 0) >= DAILY_AD_LIMIT:
        return jsonify({"ok": False, "error": "daily_ad_limit_reached"}), 400

    purpose = str(body.get("purpose") or "general").strip()
    token = issue_ad_challenge(db, user["user_id"], purpose)
    save_db(db)
    return jsonify({"ok": True, "adToken": token})


@app.post("/api/ad/watch")
def api_ad_watch():
    body = request.get_json(silent=True) or {}
    db = load_db()
    user = _resolve_api_user(db, body)
    if user is None:
        return jsonify({"ok": False, "error": "unauthorized_session"}), 401

    if not _record_ad_watch(user):
        return jsonify({"ok": False, "error": "daily_ad_limit_reached"}), 400

    reward = AD_WATCH_REWARD
    user["balance"] = int(user.get("balance") or 0) + reward
    save_db(db)
    bundle = build_state_bundle(user)
    bundle["ok"] = True
    bundle["reward"] = reward
    return jsonify(bundle)


@app.post("/api/turbo/activate")
def api_turbo_activate():
    body = request.get_json(silent=True) or {}
    db = load_db()
    user = _resolve_api_user(db, body)
    if user is None:
        return jsonify({"ok": False, "error": "unauthorized_session"}), 401

    if not consume_ad_challenge(db, user["user_id"], str(body.get("adToken") or "")):
        return jsonify({"ok": False, "error": "invalid_ad_token"}), 400

    if not _record_ad_watch(user):
        return jsonify({"ok": False, "error": "daily_ad_limit_reached"}), 400

    save_db(db)
    bundle = build_state_bundle(user)
    bundle["ok"] = True
    bundle["durationSeconds"] = 30
    return jsonify(bundle)


@app.post("/api/stage-burst/claim")
def api_stage_burst_claim():
    body = request.get_json(silent=True) or {}
    db = load_db()
    user = _resolve_api_user(db, body)
    if user is None:
        return jsonify({"ok": False, "error": "unauthorized_session"}), 401

    pending = user.get("pendingStageBurst")
    if not isinstance(pending, dict):
        return jsonify({"ok": False, "error": "no_pending_burst"}), 400

    if not consume_ad_challenge(db, user["user_id"], str(body.get("adToken") or "")):
        return jsonify({"ok": False, "error": "invalid_ad_token"}), 400

    if not _record_ad_watch(user):
        return jsonify({"ok": False, "error": "daily_ad_limit_reached"}), 400

    min_r = int(pending.get("minReward") or 100)
    max_r = int(pending.get("maxReward") or 500)
    is_boss = bool(pending.get("isBoss"))
    base_reward = random.randint(min_r, max_r)

    user["dailyBurstStreak"] = int(user.get("dailyBurstStreak") or 0) + 1
    streak_bonus = 25 * min(10, int(user["dailyBurstStreak"]))
    boss_bonus = 100 if is_boss else 0
    total_reward = base_reward + streak_bonus + boss_bonus

    user["balance"] = int(user.get("balance") or 0) + total_reward
    user["lastStageBurstReward"] = total_reward
    user["lastStageBurstDoubled"] = False
    user["pendingStageBurst"] = None
    user["currentStage"] = int(user.get("currentStage") or 1) + 1
    user["stageClicks"] = 0

    save_db(db)
    bundle = build_state_bundle(user)
    bundle["ok"] = True
    bundle["reward"] = total_reward
    bundle["streakBonus"] = streak_bonus
    bundle["bossBonus"] = boss_bonus
    return jsonify(bundle)


@app.post("/api/stage-burst/double-ad")
def api_stage_burst_double():
    body = request.get_json(silent=True) or {}
    db = load_db()
    user = _resolve_api_user(db, body)
    if user is None:
        return jsonify({"ok": False, "error": "unauthorized_session"}), 401

    last_r = int(user.get("lastStageBurstReward") or 0)
    if last_r <= 0 or bool(user.get("lastStageBurstDoubled")):
        return jsonify({"ok": False, "error": "cannot_double_burst"}), 400

    if not consume_ad_challenge(db, user["user_id"], str(body.get("adToken") or "")):
        return jsonify({"ok": False, "error": "invalid_ad_token"}), 400

    if not _record_ad_watch(user):
        return jsonify({"ok": False, "error": "daily_ad_limit_reached"}), 400

    user["balance"] = int(user.get("balance") or 0) + last_r
    user["lastStageBurstDoubled"] = True
    save_db(db)
    bundle = build_state_bundle(user)
    bundle["ok"] = True
    bundle["bonus"] = last_r
    return jsonify(bundle)


@app.post("/api/daily-challenge/claim")
def api_daily_challenge_claim():
    body = request.get_json(silent=True) or {}
    db = load_db()
    user = _resolve_api_user(db, body)
    if user is None:
        return jsonify({"ok": False, "error": "unauthorized_session"}), 401

    if user.get("challengeClaimedToday"):
        return jsonify({"ok": False, "error": "already_claimed"}), 400

    if int(user.get("challengeTapsToday") or 0) < 100 or int(user.get("challengeSpinsToday") or 0) < 1:
        return jsonify({"ok": False, "error": "challenge_incomplete"}), 400

    reward = 75
    user["challengeClaimedToday"] = True
    user["balance"] = int(user.get("balance") or 0) + reward
    save_db(db)
    bundle = build_state_bundle(user)
    bundle["ok"] = True
    bundle["reward"] = reward
    return jsonify(bundle)


@app.post("/api/daily-luck-card/claim")
def api_daily_luck_card():
    body = request.get_json(silent=True) or {}
    db = load_db()
    user = _resolve_api_user(db, body)
    if user is None:
        return jsonify({"ok": False, "error": "unauthorized_session"}), 401

    today = today_utc_key()
    if user.get("dailyLuckCardClaimedDate") == today:
        return jsonify({"ok": False, "error": "already_claimed_today"}), 400

    reward = DAILY_LUCK_CARD_REWARD
    user["dailyLuckCardClaimedDate"] = today
    user["balance"] = int(user.get("balance") or 0) + reward
    save_db(db)
    bundle = build_state_bundle(user)
    bundle["ok"] = True
    bundle["reward"] = reward
    bundle["message"] = f"🃏 فتحت بطاقة الحظ وربحت +{reward} نقطة!"
    return jsonify(bundle)


@app.post("/api/spin")
def api_spin():
    body = request.get_json(silent=True) or {}
    db = load_db()
    user = _resolve_api_user(db, body)
    if user is None:
        return jsonify({"ok": False, "error": "unauthorized_session"}), 401

    free_left = int(user.get("freeSpinsLeft") or 0)
    ad_left = int(user.get("adSpinsLeft") or 0)
    if free_left <= 0 and ad_left <= 0:
        return jsonify({"ok": False, "error": "no_spins_left"}), 400

    if free_left > 0:
        user["freeSpinsLeft"] = free_left - 1
    else:
        user["adSpinsLeft"] = ad_left - 1

    prize = random.choice(WHEEL_PRIZES)
    reward = int(prize["reward"])
    user["balance"] = int(user.get("balance") or 0) + reward
    user["challengeSpinsToday"] = int(user.get("challengeSpinsToday") or 0) + 1
    user["wheelTotalSpins"] = int(user.get("wheelTotalSpins") or 0) + 1

    if not user.get("wheelMilestoneReady"):
        prog = int(user.get("wheelMilestoneProgress") or 0) + 1
        if prog >= 5:
            user["wheelMilestoneProgress"] = 5
            user["wheelMilestoneReady"] = True
        else:
            user["wheelMilestoneProgress"] = prog

    save_db(db)
    bundle = build_state_bundle(user)
    bundle["ok"] = True
    bundle["prize"] = prize
    bundle["reward"] = reward
    return jsonify(bundle)


@app.post("/api/spin/grant-ad")
def api_spin_grant_ad():
    body = request.get_json(silent=True) or {}
    db = load_db()
    user = _resolve_api_user(db, body)
    if user is None:
        return jsonify({"ok": False, "error": "unauthorized_session"}), 401

    cap = int(user.get("adSpinCap") or 3)
    earned = int(user.get("adSpinsEarnedToday") or 0)
    if earned >= cap:
        return jsonify({"ok": False, "error": "ad_spin_cap_reached"}), 400

    if not consume_ad_challenge(db, user["user_id"], str(body.get("adToken") or "")):
        return jsonify({"ok": False, "error": "invalid_ad_token"}), 400

    if not _record_ad_watch(user):
        return jsonify({"ok": False, "error": "daily_ad_limit_reached"}), 400

    user["adSpinsEarnedToday"] = earned + 1
    user["adSpinsLeft"] = int(user.get("adSpinsLeft") or 0) + 1
    save_db(db)
    bundle = build_state_bundle(user)
    bundle["ok"] = True
    return jsonify(bundle)


@app.post("/api/spin/claim-milestone")
def api_spin_claim_milestone():
    body = request.get_json(silent=True) or {}
    db = load_db()
    user = _resolve_api_user(db, body)
    if user is None:
        return jsonify({"ok": False, "error": "unauthorized_session"}), 401

    if not user.get("wheelMilestoneReady") and int(user.get("wheelMilestoneProgress") or 0) < 5:
        return jsonify({"ok": False, "error": "milestone_not_ready"}), 400

    if not consume_ad_challenge(db, user["user_id"], str(body.get("adToken") or "")):
        return jsonify({"ok": False, "error": "invalid_ad_token"}), 400

    if not _record_ad_watch(user):
        return jsonify({"ok": False, "error": "daily_ad_limit_reached"}), 400

    reward = 100
    user["balance"] = int(user.get("balance") or 0) + reward
    user["wheelMilestoneProgress"] = 0
    user["wheelMilestoneReady"] = False
    save_db(db)
    bundle = build_state_bundle(user)
    bundle["ok"] = True
    bundle["reward"] = reward
    return jsonify(bundle)


@app.post("/api/mystery-box/open")
def api_mystery_box_open():
    body = request.get_json(silent=True) or {}
    db = load_db()
    user = _resolve_api_user(db, body)
    if user is None:
        return jsonify({"ok": False, "error": "unauthorized_session"}), 401

    if user.get("boxOpenedToday"):
        return jsonify({"ok": False, "error": "already_opened_today"}), 400

    if int(user.get("boxTapsToday") or 0) < 100:
        return jsonify({"ok": False, "error": "box_not_ready"}), 400

    reward = random.choice([150, 200, 250, 300, 500])
    user["boxOpenedToday"] = True
    user["boxDoubledToday"] = False
    user["lastBoxCoinsReward"] = reward
    user["balance"] = int(user.get("balance") or 0) + reward
    save_db(db)
    bundle = build_state_bundle(user)
    bundle["ok"] = True
    bundle["reward"] = {"label": f"+{reward} نقطة", "amount": reward}
    return jsonify(bundle)


@app.post("/api/mystery-box/double-ad")
def api_mystery_box_double():
    body = request.get_json(silent=True) or {}
    db = load_db()
    user = _resolve_api_user(db, body)
    if user is None:
        return jsonify({"ok": False, "error": "unauthorized_session"}), 401

    last_r = int(user.get("lastBoxCoinsReward") or 0)
    if not user.get("boxOpenedToday") or user.get("boxDoubledToday") or last_r <= 0:
        return jsonify({"ok": False, "error": "cannot_double_box"}), 400

    if not consume_ad_challenge(db, user["user_id"], str(body.get("adToken") or "")):
        return jsonify({"ok": False, "error": "invalid_ad_token"}), 400

    if not _record_ad_watch(user):
        return jsonify({"ok": False, "error": "daily_ad_limit_reached"}), 400

    user["balance"] = int(user.get("balance") or 0) + last_r
    user["boxDoubledToday"] = True
    save_db(db)
    bundle = build_state_bundle(user)
    bundle["ok"] = True
    bundle["bonus"] = last_r
    return jsonify(bundle)


@app.post("/api/games/cards")
def api_games_cards():
    body = request.get_json(silent=True) or {}
    db = load_db()
    user = _resolve_api_user(db, body)
    if user is None:
        return jsonify({"ok": False, "error": "unauthorized_session"}), 401

    if int(user.get("cardsLeftToday") or 0) <= 0:
        return jsonify({"ok": False, "error": "no_card_rounds"}), 400

    card_idx = int(body.get("cardIndex") or 0)
    if card_idx not in (0, 1, 2):
        card_idx = 0

    user["cardsLeftToday"] = int(user.get("cardsLeftToday") or 0) - 1
    streak = int(user.get("cardsStreak") or 0) + 1
    user["cardsStreak"] = streak

    base_pts = random.choice([20, 35, 50, 75])
    streak_bonus = min(60, streak * 10)
    total_pts = base_pts + streak_bonus
    user["balance"] = int(user.get("balance") or 0) + total_pts

    pool = [
        {"symbol": "💎", "shortLabel": f"+{base_pts}"},
        {"symbol": "🔥", "shortLabel": f"+{streak_bonus}"},
        {"symbol": "🪙", "shortLabel": "+25"},
    ]
    random.shuffle(pool)
    pool[card_idx] = {"symbol": "👑", "shortLabel": f"+{total_pts}"}

    save_db(db)
    bundle = build_state_bundle(user)
    bundle["ok"] = True
    bundle["reward"] = total_pts
    bundle["symbol"] = "👑"
    bundle["revealedCards"] = pool
    bundle["message"] = f"ربحت +{total_pts} نقطة (سلسلة {streak}🔥)"
    return jsonify(bundle)


@app.post("/api/games/arcade")
def api_games_arcade():
    body = request.get_json(silent=True) or {}
    db = load_db()
    user = _resolve_api_user(db, body)
    if user is None:
        return jsonify({"ok": False, "error": "unauthorized_session"}), 401

    if int(user.get("arcadeLeftToday") or 0) <= 0:
        return jsonify({"ok": False, "error": "no_arcade_rounds"}), 400

    stars = max(0, min(9, int(body.get("stars") or 0)))
    level = max(1, min(3, int(body.get("level") or 1)))
    reward = min(45, stars * 5 + (level - 1) * 5)

    user["arcadeLeftToday"] = int(user.get("arcadeLeftToday") or 0) - 1
    user["balance"] = int(user.get("balance") or 0) + reward
    save_db(db)
    bundle = build_state_bundle(user)
    bundle["ok"] = True
    bundle["reward"] = reward
    bundle["message"] = f"جمعت {stars} نجوم وربحت +{reward} نقطة!"
    return jsonify(bundle)


@app.post("/api/games/grant-ad")
def api_games_grant_ad():
    body = request.get_json(silent=True) or {}
    db = load_db()
    user = _resolve_api_user(db, body)
    if user is None:
        return jsonify({"ok": False, "error": "unauthorized_session"}), 401

    game_name = str(body.get("game") or "").strip()
    if game_name not in ("cards", "arcade"):
        return jsonify({"ok": False, "error": "invalid_game"}), 400

    ad_field = "cardsAdLeftToday" if game_name == "cards" else "arcadeAdLeftToday"
    play_field = "cardsLeftToday" if game_name == "cards" else "arcadeLeftToday"
    if int(user.get(ad_field) or 0) <= 0:
        return jsonify({"ok": False, "error": "no_ad_rounds_left"}), 400

    if not consume_ad_challenge(db, user["user_id"], str(body.get("adToken") or "")):
        return jsonify({"ok": False, "error": "invalid_ad_token"}), 400

    if not _record_ad_watch(user):
        return jsonify({"ok": False, "error": "daily_ad_limit_reached"}), 400

    user[ad_field] = int(user.get(ad_field) or 0) - 1
    user[play_field] = int(user.get(play_field) or 0) + 1
    save_db(db)
    bundle = build_state_bundle(user)
    bundle["ok"] = True
    return jsonify(bundle)


@app.post("/api/upgrade")
def api_upgrade():
    body = request.get_json(silent=True) or {}
    db = load_db()
    user = _resolve_api_user(db, body)
    if user is None:
        return jsonify({"ok": False, "error": "unauthorized_session"}), 401

    upg_type = str(body.get("type") or "").strip()
    cost = UPGRADE_COSTS.get(upg_type)
    if not cost or int(user.get("balance") or 0) < cost:
        return jsonify({"ok": False, "error": "insufficient_balance"}), 400

    if upg_type == "ad_spin_cap":
        cur_cap = int(user.get("adSpinCap") or 3)
        if cur_cap >= 7:
            return jsonify({"ok": False, "error": "max_cap"}), 400
        user["balance"] = int(user.get("balance") or 0) - cost
        user["adSpinCap"] = cur_cap + 1
    elif upg_type == "stage_step":
        cur_step = int(user.get("stageStep") or 500)
        if cur_step <= 400:
            return jsonify({"ok": False, "error": "min_step"}), 400
        user["balance"] = int(user.get("balance") or 0) - cost
        user["stageStep"] = max(400, cur_step - 25)
    elif upg_type == "click_power":
        user["balance"] = int(user.get("balance") or 0) - cost
        user["clickPow"] = int(user.get("clickPow") or 0) + 1
    else:
        return jsonify({"ok": False, "error": "unknown_upgrade"}), 400

    save_db(db)
    bundle = build_state_bundle(user)
    bundle["ok"] = True
    return jsonify(bundle)


@app.post("/api/task")
def api_task():
    body = request.get_json(silent=True) or {}
    db = load_db()
    user = _resolve_api_user(db, body)
    if user is None:
        return jsonify({"ok": False, "error": "unauthorized_session"}), 401

    task_id = str(body.get("taskId") or "").strip()
    claimed_map = user.setdefault("claimed", {})
    today = today_utc_key()

    if task_id == "daily_checkin":
        if user.get("lastCheckinDate") == today or claimed_map.get(f"daily_checkin_{today}"):
            return jsonify({"ok": False, "error": "already_checked_in"}), 400
        reward = get_next_checkin_reward(user)
        user["lastCheckinDate"] = today
        user["checkinStreak"] = int(user.get("checkinStreak") or 0) + 1
        claimed_map[f"daily_checkin_{today}"] = True
        user["balance"] = int(user.get("balance") or 0) + reward
        save_db(db)
        bundle = build_state_bundle(user)
        bundle["ok"] = True
        bundle["reward"] = reward
        return jsonify(bundle)

    if task_id == "join_channel":
        if claimed_map.get("join_channel"):
            return jsonify({"ok": False, "error": "already_claimed"}), 400
        reward = CHANNEL_JOIN_REWARD
        claimed_map["join_channel"] = True
        user["balance"] = int(user.get("balance") or 0) + reward
        save_db(db)
        bundle = build_state_bundle(user)
        bundle["ok"] = True
        bundle["reward"] = reward
        return jsonify(bundle)

    if task_id == "watch_ad":
        if not consume_ad_challenge(db, user["user_id"], str(body.get("adToken") or "")):
            return jsonify({"ok": False, "error": "invalid_ad_token"}), 400
        if not _record_ad_watch(user):
            return jsonify({"ok": False, "error": "daily_ad_limit_reached"}), 400
        reward = AD_WATCH_REWARD
        user["balance"] = int(user.get("balance") or 0) + reward
        save_db(db)
        bundle = build_state_bundle(user)
        bundle["ok"] = True
        bundle["reward"] = reward
        return jsonify(bundle)

    return jsonify({"ok": False, "error": "unknown_task"}), 400


@app.post("/api/achievement/claim")
def api_claim_achievement():
    body = request.get_json(silent=True) or {}
    achievement_id = str(body.get("achievementId") or "").strip()
    db = load_db()
    user = _resolve_api_user(db, body)
    if user is None:
        return jsonify({"ok": False, "error": "unauthorized_session"}), 401

    result = claim_user_achievement(user, achievement_id)
    if not result.get("ok"):
        bundle = build_state_bundle(user)
        bundle["ok"] = False
        bundle["error"] = result.get("error", "cannot_claim")
        return jsonify(bundle), 400

    save_db(db)
    bundle = build_state_bundle(user)
    bundle["ok"] = True
    bundle["reward"] = result["reward"]
    bundle["achievementId"] = result["achievementId"]
    bundle["achievements"] = result["achievements"]
    return jsonify(bundle)


@app.post("/api/referral")
def api_referral():
    body = request.get_json(silent=True) or {}
    db = load_db()
    user = _resolve_api_user(db, body)
    if user is None:
        return jsonify({"ok": False, "error": "unauthorized_session"}), 401

    ref_id = str(body.get("referrerId") or "").strip()
    if not ref_id or ref_id == user["user_id"] or user.get("referredBy"):
        return jsonify({"ok": False, "error": "invalid_referral"}), 400

    users = db.setdefault("users", {})
    if ref_id not in users:
        return jsonify({"ok": False, "error": "referrer_not_found"}), 404

    user["referredBy"] = ref_id
    referrer = users[ref_id]
    referrer["refCount"] = int(referrer.get("refCount") or 0) + 1
    referrer["refEarn"] = int(referrer.get("refEarn") or 0) + REFERRAL_REWARD
    referrer["balance"] = int(referrer.get("balance") or 0) + REFERRAL_REWARD
    save_db(db)

    bundle = build_state_bundle(user)
    bundle["ok"] = True
    return jsonify(bundle)


@app.get("/api/withdraws")
def api_withdraws():
    db = load_db()
    user = _resolve_api_user(db)
    if user is None:
        return jsonify({"ok": False, "error": "unauthorized_session"}), 401
    return jsonify({
        "ok": True,
        "withdraws": list(reversed((user.get("withdraws") or [])[-15:])),
    })


@app.post("/api/withdraw")
def api_withdraw():
    body = request.get_json(silent=True) or {}
    db = load_db()
    user = _resolve_api_user(db, body)
    if user is None:
        return jsonify({"ok": False, "error": "unauthorized_session"}), 401

    method = str(body.get("method") or "binance").strip().lower()
    if method not in ("binance", "ccp"):
        return jsonify({"ok": False, "error": "invalid_method"}), 400

    wallet = str(body.get("wallet") or "").strip()
    amount = int(body.get("amount") or 0)
    if not wallet or amount < MIN_WITHDRAW:
        return jsonify({"ok": False, "error": "invalid_amount_or_wallet"}), 400

    if int(user.get("balance") or 0) < amount:
        return jsonify({"ok": False, "error": "insufficient_balance"}), 400

    if int(user.get("totalAdsWatched") or 0) < MIN_ADS_FOR_WITHDRAW:
        return jsonify({
            "ok": False,
            "error": "ads_requirement_not_met",
            "requiredAds": MIN_ADS_FOR_WITHDRAW,
        }), 400

    if int(user.get("refCount") or 0) < MIN_REFS_FOR_WITHDRAW:
        return jsonify({
            "ok": False,
            "error": "refs_requirement_not_met",
            "requiredRefs": MIN_REFS_FOR_WITHDRAW,
        }), 400

    user["balance"] = int(user.get("balance") or 0) - amount
    usdt_amount = round(amount / max(1, POINTS_PER_USDT), 4)
    w_entry = {
        "id": f"wd_{int(time.time())}_{random.randint(100, 999)}",
        "method": method,
        "wallet": wallet,
        "amount": amount,
        "usdt_amount": usdt_amount,
        "status": "pending",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    w_list = user.setdefault("withdraws", [])
    w_list.append(w_entry)
    save_db(db)

    bundle = build_state_bundle(user)
    bundle["ok"] = True
    bundle["withdraw"] = w_entry
    return jsonify(bundle)


@app.get("/api/leaderboard")
def api_leaderboard():
    db = load_db()
    users = db.get("users") or {}
    ranked = sorted(
        users.values(),
        key=lambda u: int(u.get("balance") or 0),
        reverse=True,
    )[:15]
    items = [
        {
            "name": u.get("name") or "لاعب",
            "balance": int(u.get("balance") or 0),
            "rank": compute_rank(int(u.get("balance") or 0))["name"],
        }
        for u in ranked
    ]
    return jsonify({"ok": True, "leaderboard": items})


# =====================================================================
# 6) واجهة بوت تيليغرام المدمجة مع نفس قاعدة البيانات
# =====================================================================
def main_reply_keyboard() -> ReplyKeyboardMarkup:
    app_btn = KeyboardButton(
        text="🪙 فتح DiGa Coin",
        web_app=WebAppInfo(url=WEBAPP_URL),
    )
    return ReplyKeyboardMarkup(
        [
            [app_btn],
            ["💰 رصيدي", "🏅 إنجازاتي"],
            ["👥 رابط الإحالة", "📢 القناة"],
        ],
        resize_keyboard=True,
    )


def achievements_keyboard(achievements: List[Dict[str, Any]]) -> InlineKeyboardMarkup:
    rows: List[List[InlineKeyboardButton]] = []
    for ach in achievements:
        ach_id = str(ach["id"])
        reward = int(ach["reward"])
        if ach.get("claimed"):
            btn_text = f"✅ {ach['title']} ({ach['tierLabel']}) — مستلم"
            cb_data = "ach_noop"
        elif ach.get("unlocked"):
            btn_text = f"🎁 استلام +{reward:,} نقطة ({ach['tierLabel']})"
            cb_data = f"claim_ach:{ach_id}"
        else:
            btn_text = f"⏳ {ach['current']:,}/{ach['target']:,} ({ach['tierLabel']})"
            cb_data = "ach_noop"
        rows.append([InlineKeyboardButton(btn_text, callback_data=cb_data)])

    rows.append([InlineKeyboardButton("🔄 تحديث الإنجازات", callback_data="refresh_ach")])
    return InlineKeyboardMarkup(rows)


def format_achievements_text(user: Dict[str, Any], achievements: List[Dict[str, Any]]) -> str:
    lines = [
        f"🏅 <b>إنجازات {user.get('name', 'لاعب')}</b> (سلم ×1 ⬅️ ×10 ⬅️ ×100)",
        f"💰 الرصيد الحالي: <b>{int(user.get('balance') or 0):,}</b> نقطة",
        "",
    ]
    for ach in achievements:
        status_icon = "✅" if ach.get("claimed") else ("🟢" if ach.get("unlocked") else "⏳")
        lines.append(
            f"{status_icon} <b>{ach['title']}</b> [{ach['tierLabel']}]\n"
            f"   التقدم: <b>{int(ach['current']):,} / {int(ach['target']):,}</b> | المكافأة: <b>+{int(ach['reward']):,}</b> نقطة"
        )
    return "\n".join(lines)


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_user or not update.message:
        return

    db = load_db()
    full_name = (update.effective_user.full_name or update.effective_user.username or "لاعب").strip()
    user = ensure_user_record(db, str(update.effective_user.id), name=full_name)

    if context.args and not user.get("referredBy"):
        arg0 = str(context.args[0]).strip()
        if arg0.startswith("ref_"):
            ref_id = arg0.replace("ref_", "", 1).strip()
            if ref_id and ref_id != user["user_id"] and ref_id in db["users"]:
                user["referredBy"] = ref_id
                referrer = db["users"][ref_id]
                referrer["refCount"] = int(referrer.get("refCount") or 0) + 1
                referrer["refEarn"] = int(referrer.get("refEarn") or 0) + REFERRAL_REWARD
                referrer["balance"] = int(referrer.get("balance") or 0) + REFERRAL_REWARD

    save_db(db)
    welcome_text = (
        f"أهلاً بك يا <b>{user['name']}</b> في <b>DiGa Coin</b> 🪙\n\n"
        f"• الرصيد: <b>{int(user['balance']):,}</b> نقطة\n"
        f"• الإعلانات: <b>{int(user['totalAdsWatched']):,}</b> | الإحالات: <b>{int(user['refCount']):,}</b>\n"
        f"• سلم الإنجازات يعمل بنظام <b>×1 ⬅️ ×10 ⬅️ ×100</b>."
    )
    await update.message.reply_text(welcome_text, parse_mode="HTML", reply_markup=main_reply_keyboard())


async def cmd_achievements(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_user or not update.message:
        return
    db = load_db()
    full_name = (update.effective_user.full_name or update.effective_user.username or "لاعب").strip()
    user = ensure_user_record(db, str(update.effective_user.id), name=full_name)
    save_db(db)
    achs = build_user_achievements(user)
    await update.message.reply_text(
        format_achievements_text(user, achs),
        parse_mode="HTML",
        reply_markup=achievements_keyboard(achs),
    )


async def handle_text_buttons(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_user or not update.message or not update.message.text:
        return
    txt = update.message.text.strip()
    db = load_db()
    full_name = (update.effective_user.full_name or update.effective_user.username or "لاعب").strip()
    user = ensure_user_record(db, str(update.effective_user.id), name=full_name)
    save_db(db)

    if txt == "💰 رصيدي":
        await update.message.reply_text(
            f"💰 رصيدك الحالي: <b>{int(user['balance']):,}</b> نقطة\n"
            f"🖱️ الضغطات: <b>{int(user['clicks']):,}</b> | 📺 الإعلانات: <b>{int(user['totalAdsWatched']):,}</b> | 👥 الإحالات: <b>{int(user['refCount']):,}</b>",
            parse_mode="HTML",
        )
    elif txt == "🏅 إنجازاتي":
        achs = build_user_achievements(user)
        await update.message.reply_text(
            format_achievements_text(user, achs),
            parse_mode="HTML",
            reply_markup=achievements_keyboard(achs),
        )
    elif txt == "👥 رابط الإحالة":
        bot_username = context.bot.username or "YourBot"
        ref_link = f"https://t.me/{bot_username}?start=ref_{user['user_id']}"
        await update.message.reply_text(
            f"👥 رابط الإحالة الخاص بك:\n<code>{ref_link}</code>\n\nإحالاتك: <b>{int(user['refCount']):,}</b> | أرباح الإحالة: <b>{int(user['refEarn']):,}</b> نقطة",
            parse_mode="HTML",
        )
    elif txt == "📢 القناة":
        ch = CHANNEL_USERNAME.lstrip("@")
        await update.message.reply_text(f"📢 قناة البوت الرسمية: https://t.me/{ch}")


async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or not query.from_user:
        return
    data = query.data or ""
    if data == "ach_noop":
        await query.answer("تابع التقدم لإكمال هذا المستوى أولاً.", show_alert=False)
        return

    db = load_db()
    full_name = (query.from_user.full_name or query.from_user.username or "لاعب").strip()
    user = ensure_user_record(db, str(query.from_user.id), name=full_name)

    if data == "refresh_ach":
        save_db(db)
        achs = build_user_achievements(user)
        await query.answer("تم تحديث الإنجازات.")
        await query.edit_message_text(
            format_achievements_text(user, achs),
            parse_mode="HTML",
            reply_markup=achievements_keyboard(achs),
        )
        return

    if data.startswith("claim_ach:"):
        ach_id = data.split(":", 1)[1].strip()
        res = claim_user_achievement(user, ach_id)
        if not res.get("ok"):
            await query.answer("لا يمكن استلام هذا الإنجاز حالياً.", show_alert=True)
            return
        save_db(db)
        achs = res["achievements"]
        reward = int(res["reward"])
        await query.answer(f"🎉 تم استلام +{reward:,} نقطة!", show_alert=True)
        await query.edit_message_text(
            format_achievements_text(user, achs),
            parse_mode="HTML",
            reply_markup=achievements_keyboard(achs),
        )


def run_bot() -> None:
    if not BOT_TOKEN:
        raise RuntimeError("يرجى ضبط متغير البيئة BOT_TOKEN قبل تشغيل البوت.")
    tg_app = Application.builder().token(BOT_TOKEN).build()
    tg_app.add_handler(CommandHandler("start", cmd_start))
    tg_app.add_handler(CommandHandler("achievements", cmd_achievements))
    tg_app.add_handler(CallbackQueryHandler(handle_callback))
    tg_app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text_buttons))
    logger.info("diga_server Telegram Bot is running...")
    tg_app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "bot":
        run_bot()
    else:
        app.run(host=SERVER_HOST, port=SERVER_PORT)
