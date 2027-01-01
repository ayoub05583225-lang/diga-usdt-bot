import copy
import hashlib
import hmac
import json
import time
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta

from config import (
    ACHIEVEMENTS_DEF,
    AD_MIN_SECONDS,
    ADMIN_IDS,
    ASSETS,
    BADGE_ICONS,
    BOT_TOKEN,
    CHANNEL_USERNAME,
    DAILY_AD_LIMIT,
    DAILY_EARN_CAP,
    DB_LOCK,
    DZ,
    FEED_LOCK,
    INIT_DATA_MAX_AGE_SEC,
    MARKET_LOCK,
    RANKS,
    THEMES,
    WHEEL_PRIZES,
    rng,
)
from db import audit, load_cloud_user, load_withdraws, merge_user_dict, save_user, user_lock

CHALLENGES = {}
_RATE_BUCKETS = {}
_IDEMPOTENCY = {}
_SEEN_UPDATES = {}
_SEEN_PAYMENTS = {}
AD_TOKENS = {}
_market = {k: {"price": v["price"], "hist": [], "last": 0} for k, v in ASSETS.items()}
_GLOBAL_WIN_TRADES = []
_top_cache = {"at": 0.0, "data": []}
_events_cache = {"at": 0.0, "data": []}

# ✅ إضافات: كاش لنتيجة التحقق من القناة وللمستخدمين السحابيين
_member_cache = {}       # uid -> (bool, timestamp)
_MEMBER_CACHE_TTL = 300  # 5 دقائق

_cloud_user_cache = {}   # uid -> (dict, timestamp)
_CLOUD_USER_CACHE_TTL = 30  # 30 ثانية

_MAX_IDEM_ENTRIES = 5000
_MAX_AD_TOKENS = 5000
_MAX_SEEN_UPDATES = 5000
_MAX_SEEN_PAYMENTS = 10000


def _safe_int(val, default=0):
    try:
        return int(val)
    except Exception:
        return default


def _prune_dict_by_age(d: dict, ttl_sec: int, now: float, max_entries: int):
    expired = [k for k, v in d.items() if now - float((v or {}).get("at", v) or 0) > ttl_sec]
    for k in expired:
        d.pop(k, None)
    if len(d) > max_entries:
        ordered = sorted(d.items(), key=lambda kv: float((kv[1] or {}).get("at", kv[1]) or 0))
        for k, _ in ordered[: len(d) - max_entries]:
            d.pop(k, None)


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
    uid_s = str(uid or "").strip()
    return bool(uid_s and uid_s in ADMIN_IDS)


def rate_allow(uid, path):
    uid_s = str(uid or "").strip()
    if not uid_s:
        return False
    now = time.time()
    cap = 180 if path in ("/api/tap", "/api/trade/state") else 45
    key = f"{uid_s}:{path}"
    with DB_LOCK:
        stale_keys = [k for k, vals in _RATE_BUCKETS.items() if not vals or now - vals[-1] > 180]
        for k in stale_keys[:500]:
            _RATE_BUCKETS.pop(k, None)
        b = [t for t in _RATE_BUCKETS.get(key, []) if now - t < 60]
        if len(b) >= cap:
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
        _prune_dict_by_age(_SEEN_UPDATES, 600, now, _MAX_SEEN_UPDATES)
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
        _prune_dict_by_age(_SEEN_PAYMENTS, 86400 * 7, now, _MAX_SEEN_PAYMENTS)
        if cid in _SEEN_PAYMENTS:
            return True
        _SEEN_PAYMENTS[cid] = now
        return False


def is_payment_seen(charge_id):
    """
    ✅ جديد: التحقق من معالجة الدفع WITHOUT تعليمه كـ "تم".
    يُستخدم في routes_admin لمعالجة دفعات Telegram Stars بطريقة retry-safe:
    - إذا فشل الحفظ، يمكن إعادة المحاولة (لأن الدفع لم يُعلَّم)
    - إذا نجح الحفظ، نستخدم seen_payment() لتعليمه
    """
    cid = str(charge_id or "").strip()
    if not cid:
        return False
    with DB_LOCK:
        _prune_dict_by_age(_SEEN_PAYMENTS, 86400 * 7, time.time(), _MAX_SEEN_PAYMENTS)
        return cid in _SEEN_PAYMENTS


def idem_get(key):
    if not key:
        return None
    now = time.time()
    with DB_LOCK:
        _prune_dict_by_age(_IDEMPOTENCY, 600, now, _MAX_IDEM_ENTRIES)
        e = _IDEMPOTENCY.get(key)
        if not e:
            return None
        return copy.deepcopy(e["payload"])


def idem_set(key, payload):
    if not key:
        return
    now = time.time()
    with DB_LOCK:
        _prune_dict_by_age(_IDEMPOTENCY, 600, now, _MAX_IDEM_ENTRIES)
        _IDEMPOTENCY[key] = {"at": now, "payload": copy.deepcopy(payload)}


def today_str():
    return datetime.now(DZ).strftime("%Y-%m-%d")


def yesterday_str():
    return (datetime.now(DZ) - timedelta(days=1)).strftime("%Y-%m-%d")


def week_key():
    d = datetime.now(DZ)
    return f"{d.isocalendar()[0]}-W{d.isocalendar()[1]:02d}"


def surprise(chance=10, lo=3, hi=10):
    if rng.randrange(100) >= chance:
        return 0, ""
    b = rng.randint(lo, hi)
    return b, f"مفاجأة: +{b}"


def stage_reward(n):
    return n * 20 + rng.randint(0, 60)


def default_user(uid, name="لاعب", username=""):
    t = today_str()
    now_ts = int(time.time())
    return {
        "user_id": str(uid),
        "name": name or "لاعب",
        "username": norm_username(username),
        "balance": 0,
        "clicks": 0,
        "currentStage": 1,
        "stageClicks": 0,
        "stageStep": 500,
        "dailyBurstStreak": 0,
        "lastStageBurstDate": t,
        "lastStageBurstReward": 0,
        "lastStageBurstDoubled": False,
        "pendingStageBurst": None,
        "dailyTaps": 0,
        "dailyTapDate": t,
        "adsToday": 0,
        "totalAdsWatched": 0,
        "lastAdDate": t,
        "freeSpinsToday": 1,
        "adSpinsEarnedToday": 0,
        "lastSpinDate": t,
        "dailySpinsCount": 0,
        "wheelGrantsToday": 1,
        "lastWheelGrant": now_ts,
        "wheelMilestoneSpins": 0,
        "wheelMilestoneReady": False,
        "dailyChallengeClaimedDate": "",
        "dailyLuckCardClaimedDate": "",
        "boxOpenedToday": False,
        "boxDoubledToday": False,
        "lastBoxCoinsReward": 0,
        "lastBoxDate": t,
        "adSpinCap": 3,
        "refCount": 0,
        "refEarn": 0,
        "referredBy": "",
        "checkinStreak": 0,
        "lastCheckinDate": "",
        "claimed": {},
        "claimedAchievements": {},
        "turboUntil": 0,
        "pendingTrades": [],
        "tradeHistory": [],
        "tradesWon": 0,
        "tradesLost": 0,
        "weekKey": "",
        "weekStartBalance": 0,
        "weekAds": 0,
        "weekTradeProfit": 0,
        "earnedDate": t,
        "earnedToday": 0,
        "ledger": [],
        "ownedThemes": ["holo"],
        "theme": "holo",
    }


def touch_week(u):
    wk = week_key()
    if u.get("weekKey") != wk:
        u["weekKey"] = wk
        u["weekStartBalance"] = _safe_int(u.get("balance"))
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
    u["stageStep"] = max(400, min(500, _safe_int(u.get("stageStep"), 500)))
    u["currentStage"] = max(1, _safe_int(u.get("currentStage"), 1))
    u["stageClicks"] = max(0, _safe_int(u.get("stageClicks")))
    u["adSpinCap"] = max(3, min(7, _safe_int(u.get("adSpinCap"), 3)))
    if not isinstance(u.get("claimed"), dict):
        u["claimed"] = {}
    if not isinstance(u.get("claimedAchievements"), dict):
        u["claimedAchievements"] = {}
    if not isinstance(u.get("ledger"), list):
        u["ledger"] = []
    if u.get("dailyTapDate") != t:
        u.update(dailyTapDate=t, dailyTaps=0)
    if u.get("lastStageBurstDate") != t:
        u.update(lastStageBurstDate=t, dailyBurstStreak=0, lastStageBurstReward=0, lastStageBurstDoubled=False)
    if u.get("lastAdDate") != t:
        u.update(lastAdDate=t, adsToday=0)
    if u.get("earnedDate") != t:
        u.update(earnedDate=t, earnedToday=0)
    if u.get("lastSpinDate") != t:
        u.update(
            lastSpinDate=t,
            freeSpinsToday=1,
            adSpinsEarnedToday=0,
            dailySpinsCount=0,
            wheelGrantsToday=1,
            lastWheelGrant=int(time.time()),
        )
    if u.get("lastBoxDate") != t:
        u.update(lastBoxDate=t, boxOpenedToday=False, boxDoubledToday=False, lastBoxCoinsReward=0)
    if u.get("lastCheckinDate") and u.get("lastCheckinDate") not in (t, yesterday_str()):
        u["checkinStreak"] = 0
    u["balance"] = max(0, _safe_int(u.get("balance")))
    if not isinstance(u.get("pendingTrades"), list):
        u["pendingTrades"] = []
    return touch_week(u)


def get_user(users, uid, name="لاعب", create=True, username="", sync_cloud=True):
    """
    ✅ محسّن: نستخدم cache للمستخدم السحابي (30 ثانية) بدلاً من طلب HTTP في كل مرة.
    """
    uid = str(uid)
    if sync_cloud:
        # ✅ فحص الكاش أولاً
        cached = _cloud_user_cache.get(uid)
        now = time.time()
        if cached and (now - cached[1]) < _CLOUD_USER_CACHE_TTL:
            cloud = cached[0]
        else:
            cloud = load_cloud_user(uid)
            _cloud_user_cache[uid] = (cloud, now)
            # تنظيف الكاش إذا كبر
            if len(_cloud_user_cache) > 2000:
                cutoff = now - _CLOUD_USER_CACHE_TTL
                for k in list(_cloud_user_cache.keys())[:500]:
                    if _cloud_user_cache[k][1] < cutoff:
                        _cloud_user_cache.pop(k, None)
        if cloud:
            old = dict(users.get(uid) or {})
            users[uid] = merge_user_dict(old, cloud)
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
    streak = (
        max(1, _safe_int(u.get("checkinStreak"), 1))
        if u.get("lastCheckinDate") == t
        else _safe_int(u.get("checkinStreak")) + 1
        if u.get("lastCheckinDate") == y
        else 1
    )
    return min(70, 25 + (streak - 1) * 5)


def upgrade_costs(u):
    return {
        "ad_spin_cap": 500 + max(0, _safe_int(u.get("adSpinCap"), 3) - 3) * 250,
        "stage_step": 600 + max(0, (500 - _safe_int(u.get("stageStep"), 500)) // 50) * 300,
    }


def spin_info(u):
    now = int(time.time())
    nxt = max(0, 4 * 3600 - (now - _safe_int(u.get("lastWheelGrant"), now))) if _safe_int(u.get("freeSpinsToday")) <= 0 else 0
    prog = max(0, min(5, _safe_int(u.get("wheelMilestoneSpins"))))
    return {
        "totalLeft": max(0, _safe_int(u.get("freeSpinsToday"))),
        "adSpinsEarnedToday": _safe_int(u.get("adSpinsEarnedToday")),
        "adSpinsLimit": _safe_int(u.get("adSpinCap"), 3),
        "milestoneProgress": prog,
        "milestoneReady": bool(u.get("wheelMilestoneReady")) or prog >= 5,
        "milestoneReward": 30,
        "nextFreeIn": nxt,
    }


def box_info(u):
    opened = bool(u.get("boxOpenedToday"))
    last = _safe_int(u.get("lastBoxCoinsReward"))
    return {
        "requiredTaps": 100,
        "dailyTaps": _safe_int(u.get("dailyTaps")),
        "ready": (not opened and _safe_int(u.get("dailyTaps")) >= 100),
        "openedToday": opened,
        "canDoubleWithAd": bool(opened and not u.get("boxDoubledToday") and last > 0),
    }


def challenge_info(u):
    taps = _safe_int(u.get("dailyTaps"))
    spins = _safe_int(u.get("dailySpinsCount"))
    return {
        "tapsToday": taps,
        "spinsToday": spins,
        "reward": 25,
        "completed": taps >= 100 and spins >= 1,
        "claimed": u.get("dailyChallengeClaimedDate") == today_str(),
    }


def achievements(u):
    out = []
    claimed_map = u.get("claimedAchievements") if isinstance(u.get("claimedAchievements"), dict) else {}
    for a in ACHIEVEMENTS_DEF:
        claimed = bool(claimed_map.get(a["id"]))
        cur = _safe_int(u.get(a["metric"]))
        out.append({**a, "current": cur, "unlocked": claimed or cur >= a["target"], "claimed": claimed})
    return out


def level_info(u):
    xp = (
        _safe_int(u.get("clicks")) // 10
        + _safe_int(u.get("totalAdsWatched")) * 20
        + _safe_int(u.get("refCount")) * 100
        + (_safe_int(u.get("tradesWon")) + _safe_int(u.get("tradesLost"))) * 15
    )
    level = 1
    need = 200
    while xp >= need and level < 50:
        xp -= need
        level += 1
        need = 200 + (level - 1) * 150
    return {"level": level, "xp": xp, "xpNeed": need}


def badges_info(u):
    out = []
    for aid in list(u.get("claimedAchievements") or {}):
        out.append(BADGE_ICONS.get(str(aid).split("_")[0], "🏅"))
    return out[:5]


def league_info(u):
    score = _safe_int(u.get("balance")) - _safe_int(u.get("weekStartBalance"))
    for name, icon, need in [("أسطوري", "👑", 3000), ("ماسي", "💎", 1000), ("بلاتيني", "🔷", 400), ("فضي", "🥈", 100), ("برونزي", "🥉", 0)]:
        if score >= need:
            return {"name": name, "icon": icon, "score": score}
    return {"name": "برونزي", "icon": "🥉", "score": score}


def themes_info(u):
    owned = u.get("ownedThemes") or ["holo"]
    return {
        "current": u.get("theme") or "holo",
        "owned": owned,
        "catalog": [{"id": k, "name": v["name"], "price": v["price"], "owned": k in owned} for k, v in THEMES.items()],
    }


def verify(init_data):
    if not init_data or not BOT_TOKEN:
        return None
    parsed = dict(urllib.parse.parse_qsl(init_data, keep_blank_values=True))
    h = parsed.pop("hash", "")
    if not h:
        return None
    try:
        auth_date = int(parsed.get("auth_date") or "0")
        if auth_date <= 0 or (time.time() - auth_date) > INIT_DATA_MAX_AGE_SEC or (auth_date - time.time()) > 30:
            return None
    except Exception:
        return None
    check = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
    secret = hmac.new(b"WebAppData", BOT_TOKEN.encode("utf-8"), hashlib.sha256).digest()
    if not hmac.compare_digest(hmac.new(secret, check.encode("utf-8"), hashlib.sha256).hexdigest(), h):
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
    """
    ✅ محسّن: يستخدم cache (5 دقائق) لتجنب طلب API في كل مرة.
    """
    if not CHANNEL_USERNAME:
        return True
    if not BOT_TOKEN:
        return False

    # ✅ فحص الكاش
    uid_s = str(uid)
    now = time.time()
    cached = _member_cache.get(uid_s)
    if cached and (now - cached[1]) < _MEMBER_CACHE_TTL:
        return cached[0]

    chat = CHANNEL_USERNAME if CHANNEL_USERNAME.startswith("@") else "@" + CHANNEL_USERNAME
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/getChatMember?chat_id={urllib.parse.quote(chat)}&user_id={urllib.parse.quote(uid_s)}"
    try:
        with urllib.request.urlopen(url, timeout=6) as r:
            p = json.loads(r.read().decode("utf-8"))
        result = bool(p.get("ok")) and (p.get("result") or {}).get("status") in ("creator", "administrator", "member")
    except Exception:
        result = False

    # ✅ حفظ في الكاش
    _member_cache[uid_s] = (result, now)
    if len(_member_cache) > 5000:
        cutoff = now - _MEMBER_CACHE_TTL
        for k in list(_member_cache.keys())[:1000]:
            if _member_cache[k][1] < cutoff:
                _member_cache.pop(k, None)
    return result


def pick_wheel():
    total = sum(p["weight"] for p in WHEEL_PRIZES)
    r = rng.randrange(total)
    acc = 0
    for i, p in enumerate(WHEEL_PRIZES):
        acc += p["weight"]
        if r < acc:
            return i, p
    return 0, WHEEL_PRIZES[0]


def issue_ad(uid, purpose):
    now = time.time()
    with DB_LOCK:
        _prune_dict_by_age(AD_TOKENS, 300, now, _MAX_AD_TOKENS)
        token = "ad_" + uuid.uuid4().hex
        AD_TOKENS[token] = {"uid": str(uid), "purpose": str(purpose), "at": now}
        return token


def consume_ad(token, uid, purpose):
    tok = str(token or "")
    if not tok:
        return False
    now = time.time()
    with DB_LOCK:
        e = AD_TOKENS.get(tok)
        if not e:
            return False
        age = now - float(e.get("at") or 0)
        if age > 300:
            AD_TOKENS.pop(tok, None)
            return False
        if e.get("uid") != str(uid) or e.get("purpose") != str(purpose) or age < AD_MIN_SECONDS:
            return False
        AD_TOKENS.pop(tok, None)
        return True


def count_ad(u):
    u["weekAds"] = _safe_int(u.get("weekAds")) + 1
    u["adsToday"] = _safe_int(u.get("adsToday")) + 1
    u["totalAdsWatched"] = _safe_int(u.get("totalAdsWatched")) + 1


def ad_ok(u, body, uid, purpose):
    return _safe_int(u.get("adsToday")) < DAILY_AD_LIMIT and consume_ad((body or {}).get("adToken"), uid, purpose)


def user_withdraws(items, uid):
    return [w for w in items if str(w.get("user_id")) == str(uid)][:15]


def market_tick(asset):
    with MARKET_LOCK:
        m = _market[asset]
        cfg = ASSETS[asset]
        now = int(time.time())
        floor_v = max(1e-6, float(cfg.get("vol") or 1e-4))
        if not m["hist"]:
            p = max(floor_v, float(cfg.get("price") or 1.0))
            for t in range(now - 9000, now + 1):
                p = max(p + rng.gauss(0, floor_v), floor_v)
                m["hist"].append([t, round(p, cfg["dec"] + 2)])
            m["price"] = m["hist"][-1][1]
            m["last"] = now
            return m
        steps = min(max(0, now - m["last"]), 300)
        for _ in range(steps):
            drift = rng.gauss(0, floor_v) + (float(cfg["price"]) - m["price"]) * 0.002
            m["price"] = max(m["price"] + drift, floor_v)
            m["hist"].append([m["last"] + 1, round(m["price"], cfg["dec"] + 2)])
            m["last"] += 1
        if steps:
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
        rng_val = (max(x[1] for x in hh) - min(x[1] for x in hh)) / (price_now or 1) if hh else 0
        candles = []
        if k == asset:
            step = max(1, _safe_int(tf, 15))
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
            "hot": rng_val > 0.0015,
            "candles": candles,
            "hist": hist_copy[-120:] if k == asset else [],
            "serverTime": now,
        }
    return out


def record_win_feed(uid, name, tr):
    profit = max(0, _safe_int(tr.get("payout")) - _safe_int(tr.get("amount")))
    entry = {
        "uid": str(uid),
        "name": name or "لاعب",
        "asset": tr["asset"],
        "direction": tr["direction"],
        "amount": tr["amount"],
        "payout": tr["payout"],
        "profit": profit,
        "closedAt": _safe_int(tr.get("closedAt"), int(time.time())),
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
                        data.append(
                            {
                                "uid": str(uid),
                                "name": display_user(x, str(uid)),
                                "asset": t["asset"],
                                "direction": t["direction"],
                                "amount": t["amount"],
                                "payout": t["payout"],
                                "closedAt": _safe_int(t.get("closedAt")),
                            }
                        )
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
                        out.append({"text": f"{x.get('name') or 'لاعب'} ربح {t['payout'] - t['amount']} في {t['asset']}", "at": _safe_int(t.get("closedAt"))})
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
    amt = max(0, _safe_int(amount))
    if apply_weekend and is_weekend():
        amt *= 2
    allowed = max(0, min(amt, DAILY_EARN_CAP - _safe_int(u.get("earnedToday"))))
    u["earnedToday"] = _safe_int(u.get("earnedToday")) + allowed
    u["balance"] = max(0, _safe_int(u.get("balance")) + allowed)
    log_move(u, allowed, reason)
    return allowed


def pay_referrer(u, users, amount):
    ref = str((u or {}).get("referredBy") or "").strip()
    uid = str((u or {}).get("user_id") or "").strip()
    amt = _safe_int(amount)
    if not ref or ref == uid or amt <= 0:
        return
    first_id, second_id = sorted([uid, ref])
    with user_lock(first_id):
        with user_lock(second_id):
            r = get_user(users, ref, create=False, sync_cloud=False)
            if not r:
                return
            cut = max(1, int(amt * (0.15 if _safe_int(r.get("refCount")) >= 10 else 0.10)))
            r["balance"] = _safe_int(r.get("balance")) + cut
            r["refEarn"] = _safe_int(r.get("refEarn")) + cut
            log_move(r, cut, "عمولة إحالة")
            save_user(r, users)


def admin_stats(users):
    ws = load_withdraws()
    return {
        "users": len(users),
        "adsToday": sum(_safe_int(x.get("adsToday")) for x in users.values()),
        "balances": sum(_safe_int(x.get("balance")) for x in users.values()),
        "pendingWithdraws": len([w for w in ws if w.get("status") in (None, "pending", "قيد المراجعة")]),
        "recentWithdraws": ws[:10],
    }


def title_of(u):
    n = len(u.get("claimedAchievements") or {})
    return "👑 أسطورة" if n >= 10 else "🎯 قناص" if n >= 6 else "🏹 صياد" if n >= 3 else "🌱 مبتدئ"


def surprise_info(u):
    hour = 8 + int(hashlib.md5((str(u.get("user_id")) + today_str()).encode("utf-8")).hexdigest()[:4], 16) % 12
    now = datetime.now(DZ)
    return {"available": now.hour == hour and u.get("surpriseDate") != today_str(), "hour": hour}


def wheel_refill(u):
    now = int(time.time())
    if _safe_int(u.get("wheelGrantsToday")) < 3 and now - _safe_int(u.get("lastWheelGrant")) >= 4 * 3600 and _safe_int(u.get("freeSpinsToday")) <= 0:
        u["freeSpinsToday"] = 1
        u["wheelGrantsToday"] = _safe_int(u.get("wheelGrantsToday")) + 1
        u["lastWheelGrant"] = now
    return max(0, 4 * 3600 - (now - _safe_int(u.get("lastWheelGrant"), now))) if _safe_int(u.get("freeSpinsToday")) <= 0 else 0


def tg_send(chat, text, reply_markup=None):
    if not BOT_TOKEN or not chat:
        return
    try:
        payload = {"chat_id": chat, "text": text}
        if reply_markup:
            payload["reply_markup"] = reply_markup
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        urllib.request.urlopen(
            urllib.request.Request(
                f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
                data=data,
                headers={"Content-Type": "application/json"},
            ),
            timeout=4,
        )
    except Exception as e:
        print(f"[tg_send] error: {e}")
