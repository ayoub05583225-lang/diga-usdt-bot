import logging
import os
import random as _random
import threading
from datetime import timedelta, timezone

logger = logging.getLogger(__name__)


def _env_int(name: str, default: int, min_val=None, max_val=None) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        val = default
    else:
        try:
            val = int(raw)
        except ValueError:
            logger.warning("قيمة غير صالحة للمتغير %s، سيتم استخدام الافتراضي %s", name, default)
            val = default
    if min_val is not None:
        val = max(min_val, val)
    if max_val is not None:
        val = min(max_val, val)
    return val


def _env_float(name: str, default: float, min_val=None, max_val=None) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        val = default
    else:
        try:
            val = float(raw)
        except ValueError:
            logger.warning("قيمة غير صالحة للمتغير %s، سيتم استخدام الافتراضي %s", name, default)
            val = default
    if min_val is not None:
        val = max(min_val, val)
    if max_val is not None:
        val = min(max_val, val)
    return val


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on", "y")


# ==================== البوت ====================
BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
BOT_USERNAME = os.environ.get("BOT_USERNAME", "").strip().lstrip("@")
WEBHOOK_SECRET = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "").strip()
ADSGRAM_BLOCK_ID = os.environ.get("ADSGRAM_BLOCK_ID", "65466").strip() or "65466"
PORT = _env_int("PORT", 8080, 1, 65535)

# ==================== ملفات التخزين المحلي (احتياطي فقط) ====================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_FILE = os.environ.get("DB_FILE", os.path.join(BASE_DIR, "diga_db.json"))
WITHDRAWS_FILE = os.environ.get("WITHDRAWS_FILE", os.path.join(BASE_DIR, "withdraws.json"))
AUDIT_FILE = os.environ.get("AUDIT_FILE", os.path.join(BASE_DIR, "diga_audit.json"))
DUO_FILE = os.environ.get("DUO_FILE", os.path.join(BASE_DIR, "diga_duo.json"))
SETTINGS_FILE = os.environ.get("SETTINGS_FILE", os.path.join(BASE_DIR, "diga_settings.json"))

# ==================== Supabase ====================
SUPABASE_URL = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY", "").strip()
USERS_TABLE = os.environ.get("SUPABASE_USERS_TABLE", "users").strip() or "users"
WITHDRAWS_TABLE = os.environ.get("SUPABASE_WITHDRAWS_TABLE", "diga_withdraws").strip() or "diga_withdraws"
AUDIT_TABLE = os.environ.get("SUPABASE_AUDIT_TABLE", "diga_audit").strip() or "diga_audit"
DUO_TABLE = os.environ.get("SUPABASE_DUO_TABLE", "diga_duo").strip() or "diga_duo"

USE_SUPABASE = bool(SUPABASE_URL and SUPABASE_KEY)

# ==================== القنوات والمديرون ====================
CHANNEL_USERNAME = os.environ.get("CHANNEL_USERNAME", "@ayoubhub").strip()
CHANNEL2 = os.environ.get("CHANNEL2_USERNAME", "").strip().lstrip("@")
if CHANNEL2 and not CHANNEL2.startswith("@"):
    CHANNEL2 = "@" + CHANNEL2

ADMIN_IDS = {
    x.strip()
    for x in os.environ.get("ADMIN_ID", "").split(",")
    if x.strip()
}
ADMIN_ID = next(iter(ADMIN_IDS), "")


def get_all_admins() -> set:
    """إرجاع كل المديرين (استخدمها في routes_admin بدلاً من ADMIN_ID)."""
    return set(ADMIN_IDS)


def is_admin(user_id) -> bool:
    return str(user_id) in ADMIN_IDS


# ==================== شروط السحب ====================
# النقاط: 50,000 نقطة = 1 USDT
POINTS_PER_USDT = _env_int("POINTS_PER_USDT", 50000, 1)
DZD_PER_USDT = _env_int("DZD_PER_USDT", 240, 1)
MIN_WITHDRAW_USDT = 5  # الحد الأدنى للسحب بالدولار
MIN_WITHDRAW = _env_int("MIN_WITHDRAW", MIN_WITHDRAW_USDT * POINTS_PER_USDT, 1)
MIN_ADS_FOR_WITHDRAW = _env_int("MIN_ADS_FOR_WITHDRAW", 50, 0)
MIN_REFS_FOR_WITHDRAW = _env_int("MIN_REFS_FOR_WITHDRAW", 5, 0)
FAST_WITHDRAW_FEE_RATE = _env_float("FAST_WITHDRAW_FEE_RATE", 0.02, 0.0, 0.5)

# ==================== الإعلانات والنقاط اليومية ====================
DAILY_AD_LIMIT = _env_int("DAILY_AD_LIMIT", 20, 1)
AD_MIN_SECONDS = _env_int("AD_MIN_SECONDS", 3, 0, 60)
# تم رفع الحد اليومي إلى 4000 حسب طلبك
DAILY_EARN_CAP = _env_int("DAILY_EARN_CAP", 4000, 100)
DAILY_BOX_TAPS = _env_int("DAILY_BOX_TAPS", 100, 1)
DAILY_CHALLENGE_REWARD = _env_int("DAILY_CHALLENGE_REWARD", 25, 1)
DAILY_LUCK_CARD_REWARD = _env_int("DAILY_LUCK_CARD_REWARD", 20, 1)
WHEEL_MILESTONE_REWARD = _env_int("WHEEL_MILESTONE_REWARD", 30, 1)
INIT_DATA_MAX_AGE_SEC = _env_int("INIT_DATA_MAX_AGE_SEC", 24 * 3600, 60)

# ==================== الأداء والموثوقية ====================
IDEMPOTENCY_TTL_SEC = _env_int("IDEMPOTENCY_TTL_SEC", 600, 30, 86400)
REQUEST_BODY_MAX_BYTES = _env_int("REQUEST_BODY_MAX_BYTES", 1024 * 1024, 4096, 10 * 1024 * 1024)
LEADERBOARD_CACHE_SEC = _env_float("LEADERBOARD_CACHE_SEC", 6.0, 1.0, 60.0)
MARKET_TICK_MAX_STEPS = _env_int("MARKET_TICK_MAX_STEPS", 300, 1, 1800)
REQUIRE_REJECT_REASON = _env_bool("REQUIRE_REJECT_REASON", False)

# ==================== متجر الألعاب ====================
GAME_TOPUP_PACKAGES = {
    "freefire": {
        "name": "Free Fire (جواهر)",
        "id_label": "Player ID (أرقام فقط)",
        "id_regex": r"^\d{5,15}$",
        "popular": "ff_310",
        "packages": {
            "ff_100": {"label": "100 جوهرة", "cost": 60000},
            "ff_310": {"label": "310 جوهرة", "cost": 180000},
            "ff_520": {"label": "520 جوهرة", "cost": 300000},
        },
    },
    "pes": {
        "name": "eFootball / PES (كوينز)",
        "id_label": "Konami ID / Game ID",
        "id_regex": r"^[a-zA-Z0-9_-]{4,32}$",
        "popular": "pes_300",
        "packages": {
            "pes_130": {"label": "130 كوينز", "cost": 75000},
            "pes_300": {"label": "300 كوينز", "cost": 170000},
            "pes_1040": {"label": "1040 كوينز", "cost": 550000},
        },
    },
    "pubg": {
        "name": "PUBG Mobile (UC)",
        "id_label": "Character ID (أرقام فقط)",
        "id_regex": r"^\d{6,15}$",
        "popular": "pubg_325",
        "packages": {
            "pubg_60": {"label": "60 UC", "cost": 65000},
            "pubg_325": {"label": "325 UC", "cost": 320000},
            "pubg_660": {"label": "660 UC", "cost": 620000},
        },
    },
}

# ==================== صندوق DUO ====================
DUO_CHEST_TARGET_TAPS = _env_int("DUO_CHEST_TARGET_TAPS", 100, 1)
DUO_CHEST_TARGET_TRADES = _env_int("DUO_CHEST_TARGET_TRADES", 1, 0)
DUO_CHEST_REWARD_PTS = _env_int("DUO_CHEST_REWARD_PTS", 150, 1)
DUO_CHEST_TTL_SEC = _env_int("DUO_CHEST_TTL_SEC", 24 * 3600, 300)

# ==================== عجلة الحظ ====================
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
WHEEL_TOTAL_WEIGHT = sum(p["weight"] for p in WHEEL_PRIZES)  # 113

# ==================== الإنجازات ====================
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

# ==================== الرتب ====================
RANKS = [
    (0, "🥉 برونزي"),
    (2500, "🥈 فضي"),
    (5000, "🥇 ذهبي"),
    (10000, "💠 بلاتيني"),
    (25000, "💎 ماسي"),
]

# ==================== التداول (محاكاة/لعبة) ====================
# ملاحظة: هذه أسعار محاكاة، ليست حقيقية. البوت لعبة تداول وليست تداولاً مالياً.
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
TRADE_MIN = _env_int("TRADE_MIN", 10, 1)
TRADE_MAX = max(TRADE_MIN, _env_int("TRADE_MAX", 5000, TRADE_MIN))
MAX_OPEN_TRADES = _env_int("MAX_OPEN_TRADES", 3, 1, 10)

# ==================== السمات ====================
THEMES = {
    "holo": {"name": "هولوغرام", "price": 0},
    "nebula": {"name": "سديم وردي", "price": 500},
    "matrix": {"name": "ماتريكس", "price": 800},
    "solar": {"name": "شمسي فاتح", "price": 1200},
    "void": {"name": "فراغ أسود", "price": 2000},
}
BADGE_ICONS = {"clicks": "👆", "ads": "📺", "refs": "👥", "bal": "💎", "trades": "📈"}

# ==================== الأقفال ====================
DB_LOCK = threading.RLock()
WITHDRAW_LOCK = threading.RLock()
MARKET_LOCK = threading.RLock()
DUO_LOCK = threading.RLock()
FEED_LOCK = threading.RLock()
CHALLENGE_LOCK = threading.RLock()

DZ = timezone(timedelta(hours=1))
rng = _random.SystemRandom()


# ==================== فحص سلامة الإعدادات ====================
def validate_config() -> list:
    """فحص الإعدادات عند بدء التشغيل. ترجع قائمة بالتحذيرات."""
    warnings = []
    if not BOT_TOKEN:
        warnings.append("❌ BOT_TOKEN غير مضبوط - البوت لن يعمل!")
    if not USE_SUPABASE:
        warnings.append(
            "⚠️ Supabase غير مضبوط! البيانات ستُحفظ في ملفات JSON محلية "
            "وستضيع عند إعادة النشر على استضافة مثل Render. "
            "اضبط SUPABASE_URL و SUPABASE_KEY."
        )
    if not ADMIN_IDS:
        warnings.append("⚠️ ADMIN_ID غير مضبوط - لن تتمكن من استخدام لوحة الإدارة.")
    if MIN_WITHDRAW < POINTS_PER_USDT:
        warnings.append("⚠️ MIN_WITHDRAW أقل من قيمة 1 USDT.")
    daily_usdt = DAILY_EARN_CAP / POINTS_PER_USDT
    days_to_withdraw = (MIN_WITHDRAW / DAILY_EARN_CAP) if DAILY_EARN_CAP else 999
    logger.info(
        "💰 الربح اليومي الأقصى: %s نقطة ≈ %.4f USDT",
        DAILY_EARN_CAP, daily_usdt,
    )
    logger.info(
        "⏳ الوقت المتوقع للوصول للحد الأدنى للسحب: %.1f يوم",
        days_to_withdraw,
    )
    if days_to_withdraw > 30:
        warnings.append(
            f"⚠️ المستخدم يحتاج {days_to_withdraw:.0f} يوماً تقريباً للسحب. "
            "فكّر في زيادة الربح اليومي أو تقليل الحد الأدنى."
        )
    for w in warnings:
        logger.warning(w)
    return warnings
