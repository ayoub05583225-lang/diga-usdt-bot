import copy
import hashlib
import hmac
import json
import threading
import time
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta

from config import (
    ACHIEVEMENTS_DEF,
    AD_MIN_SECONDS,
    AD_TOKEN_TTL_SEC,
    ADMIN_IDS,
    ASSETS,
    BADGE_ICONS,
    BOT_TOKEN,
    CHANNEL_USERNAME,
    DAILY_AD_LIMIT,
    DAILY_BOX_TAPS,
    DAILY_CHALLENGE_REWARD,
    DAILY_EARN_CAP,
    DZ,
    FEED_LOCK,
    INIT_DATA_MAX_AGE_SEC,
    MARKET_LOCK,
    MARKET_TICK_MAX_STEPS,
    RANKS,
    THEMES,
    WHEEL_MILESTONE_REWARD,
    WHEEL_PRIZES,
    rng,
)
from db import (
    load_all_users,
    load_cloud_user,
    load_withdraws,
    mark_payment_db,
    merge_user_dict,
    payment_seen_db,
    save_user,
    user_lock,
)

CHALLENGES = {}
_RATE_BUCKETS = {}
_IDEMPOTENCY = {}
_SEEN_UPDATES = {}
_SEEN_PAYMENTS = {}
AD_TOKENS = {}
_market = {k: {"price": v["price"], "hist": [], "last": 0} for k, v in ASSETS.items()}
_GLOBAL_WIN_TRADES = []
_top_cache = {"at": 0.0, "data": None}
_events_cache = {"at": 0.0, "data": None}
_member_cache = {}
_cloud_user_cache = {}
_STATE_LOCK = threading.RLock()
_RATE_CLEAN_AT = 0.0

_MAX_IDEM_ENTRIES = 5000
_MAX_AD_TOKENS = 5000
_MAX_SEEN_UPDATES = 5000
_MAX_SEEN_PAYMENTS = 10000
_HIST_MAX = 3600


def _safe_int(val, default=0):
    try:
        return int(val)
    except Exception:
        return default


def _entry_at(v):
    if isinstance(v, dict):
        try:
            return float(v.get("at") or 0)
        except Exception:
            return 0.0
    try:
        return float(v or 0)
    except Exception:
        return 0.0


def _prune_dict_by_age(d, ttl_sec, now, max_entries):
    expired = [k for k, v in d.items() if now - _entry_at(v) > ttl_sec]
    for k in expired:
        d.pop(k, None)
    if len(d) > max_entries:
        ordered = sorted(d.items(), key=lambda kv: _entry_at(kv[1]))
        for k, _ in ordered[: len(d) - max_entries]:
            d.pop(k, None)


def norm_username(raw):
    return str(raw or "").strip().lstrip("@").lower()


def display_user(u, uid):
    uname = norm_username((u or {}).get("username"))
    name = str((u or {}).get("name") or "لاعب").strip() or "لاعب"
    return f"{name} (@{uname})" if uname else name


def find_user_by_id_or_username(users, query):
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
    global _RATE_CLEAN_AT
    uid_s = str(uid or "").strip()
    if not uid_s:
        return False
    now = time.time()
    cap = 180 if path in ("/api/tap", "/api/trade/state") else 45
    key = f"{uid_s}:{path}"
    with _STATE_LOCK:
        if now - _RATE_CLEAN_AT > 60:
            _RATE_CLEAN_AT = now
            stale = [k for k, vals in _RATE_BUCKETS.items()
                     if not vals or now - vals[-1] > 180]
            for k in stale:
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
    key = str(update_id)
    now = time.time()
    with _STATE_LOCK:
        _prune_dict_by_age(_SEEN_UPDATES, 600, now, _MAX_SEEN_UPDATES)
        if key in _SEEN_UPDATES:
            return True
        _SEEN_UPDATES[key] = now
        return False


def is_payment_seen(charge_id):
    cid = str(charge_id or "").strip()
    if not cid:
        return False
    with _STATE_LOCK:
        _prune_dict_by_age(_SEEN_PAYMENTS, 86400 * 7, time.time(), _MAX_SEEN_PAYMENTS)
        if cid in _SEEN_PAYMENTS:
            return True
    return payment_seen_db(cid) is True


def seen_payment(charge_id, uid="", points=0):
    cid = str(charge_id or "").strip()
    if not cid:
        return False
    now = time.time()
    with _STATE_LOCK:
        _prune_dict_by_age(_SEEN_PAYMENTS, 86400 * 7, now, _MAX_SEEN_PAYMENTS)
        already = cid in _SEEN_PAYMENTS
        _SEEN_PAYMENTS[cid] = now
    if not mark_payment_db(cid, uid=uid, points=points):
        print(f"[payments] warning: failed to persist charge_id={cid}")
    return already


def idem_get(key):
    if not key:
        return None
    with _STATE_LOCK:
        _prune_dict_by_age(_IDEMPOTENCY, 600, time.time(), _MAX_IDEM_ENTRIES)
        e = _IDEMPOTENCY.get(key)
        return copy.deepcopy(e["payload"]) if e else None


def idem_set(key, payload):
    if not key:
        return
    with _STATE_LOCK:
        _prune_dict_by_age(_IDEMPOTENCY, 600, time.time(), _MAX_IDEM_ENTRIES)
        _IDEMPOTENCY[key] = {"at": time.time(), "payload": copy.deepcopy(payload)}


def today_str():
    return datetime.now(DZ).strftime("%Y-%m-%d")


def yesterday_str():
    return (datetime.now(DZ) - timedelta(days=1)).strftime("%Y-%m-%d")


def week_key():
    d = datetime.now(DZ)
    iso = d.isocalendar()
    return f"{iso[0]}-W{iso[1]:02d}"


def surprise(chance=10, lo=3, hi=10):
    if rng.randrange(100) >= chance:
        return 0, ""
    b = rng.randint(lo, hi)
    return b, f"مفاجأة: +{b}"


def stage_reward(n):
    return n * 20 + rng.randint(0, 60)


def default_user(uid, name="لاعب", username=""):
    t = today_str()
    return {
        "user_id": str(uid), "name": name or "لاعب",
        "username": norm_username(username), "balance": 0, "clicks": 0,
        "currentStage": 1, "stageClicks": 0, "stageStep": 500,
        "dailyBurstStreak": 0, "lastStageBurstDate": t,
        "lastStageBurstReward": 0, "lastStageBurstDoubled": False,
        "pendingStageBurst": None, "dailyTaps": 0, "dailyTapDate": t,
        "adsToday": 0, "totalAdsWatched": 0, "lastAdDate": t,
        "freeSpinsToday": 1, "adSpinsEarnedToday": 0, "lastSpinDate": t,
        "dailySpinsCount": 0, "wheelGrantsToday": 1,
        "lastWheelGrant": int(time.time()), "wheelMilestoneSpins": 0,
        "wheelMilestoneReady": False, "dailyChallengeClaimedDate": "",
        "dailyLuckCardClaimedDate": "", "boxOpenedToday": False,
        "boxDoubledToday": False, "lastBoxCoinsReward": 0, "lastBoxDate": t,
        "adSpinCap": 3, "refCount": 0, "refEarn": 0, "referredBy": "",
        "checkinStreak": 0, "lastCheckinDate": "", "streakFreeze": 0,
        "claimed": {}, "claimedAchievements": {}, "turboUntil": 0,
        "pendingTrades": [], "tradeHistory": [], "tradesWon": 0,
        "tradesLost": 0, "weekKey": "", "weekStartBalance": 0,
        "weekAds": 0, "weekTradeProfit": 0, "earnedDate": t,
        "earnedToday": 0, "ledger": [], "ownedThemes": ["holo"],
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
    base = default_user(u.get("user_id"), name or u.get("name") or "لاعب",
                        username or u.get("username") or "")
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
        u.update(lastStageBurstDate=t, dailyBurstStreak=0,
                 lastStageBurstReward=0, lastStageBurstDoubled=False)
    if u.get("lastAdDate") != t:
        u.update(lastAdDate=t, adsToday=0)
    if u.get("earnedDate") != t:
        u.update(earnedDate=t, earnedToday=0)
    if u.get("lastSpinDate") != t:
        u.update(lastSpinDate=t, freeSpinsToday=1, adSpinsEarnedToday=0,
                 dailySpinsCount=0, wheelGrantsToday=1,
                 lastWheelGrant=int(time.time()))
    if u.get("lastBoxDate") != t:
        u.update(lastBoxDate=t, boxOpenedToday=False,
                 boxDoubledToday=False, lastBoxCoinsReward=0)
    u["balance"] = max(0, _safe_int(u.get("balance")))
    if not isinstance(u.get("pendingTrades"), list):
        u["pendingTrades"] = []
    if not isinstance(u.get("tradeHistory"), list):
        u["tradeHistory"] = []
    return touch_week(u)


def invalidate_cloud_user(uid):
    with _STATE_LOCK:
        _cloud_user_cache.pop(str(uid), None)


def get_user(users, uid, name="لاعب", create=True, username="", sync_cloud=True):
    uid = str(uid)
    if sync_cloud and uid not in users:
        now = time.time()
        with _STATE_LOCK:
            cached = _cloud_user_cache.get(uid)
        if cached and now - cached[1] < 30:
            cloud = cached[0]
        else:
            cloud = load_cloud_user(uid)
            with _STATE_LOCK:
                _cloud_user_cache[uid] = (cloud, now)
                if len(_cloud_user_cache) > 2000:
                    for k in [k for k, v in _cloud_user_cache.items() if now - v[1] >= 30]:
                        _cloud_user_cache.pop(k, None)
        if cloud:
            users[uid] = merge_user_dict(users.get(uid), cloud)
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
    last = u.get("lastCheckinDate")
    if last == t:
        streak = max(1, _safe_int(u.get("checkinStreak"), 1))
    elif last == y or (last and _safe_int(u.get("streakFreeze")) > 0):
        streak = _safe_int(u.get("checkinStreak")) + 1
    else:
        streak = 1
    return min(70, 25 + (streak - 1) * 5)


def upgrade_costs(u):
    return {
        "ad_spin_cap": 500 + max(0, _safe_int(u.get("adSpinCap"), 3) - 3) * 250,
        "stage_step": 600 + max(0, (500 - _safe_int(u.get("stageStep"), 500)) // 50) * 300,
    }


def spin_info(u):
    now = int(time.time())
    left = max(0, _safe_int(u.get("freeSpinsToday")))
    nxt = max(0, 4 * 3600 - (now - _safe_int(u.get("lastWheelGrant"), now))) if left <= 0 else 0
    prog = max(0, min(5, _safe_int(u.get("wheelMilestoneSpins"))))
    return {
        "totalLeft": left,
        "adSpinsEarnedToday": _safe_int(u.get("adSpinsEarnedToday")),
        "adSpinsLimit": _safe_int(u.get("adSpinCap"), 3),
        "milestoneProgress": prog,
        "milestoneReady": bool(u.get("wheelMilestoneReady")) or prog >= 5,
        "milestoneReward": WHEEL_MILESTONE_REWARD,
        "nextFreeIn": nxt,
    }


def box_info(u):
    opened = bool(u.get("boxOpenedToday"))
    last = _safe_int(u.get("lastBoxCoinsReward"))
    return {
        "requiredTaps": DAILY_BOX_TAPS,
        "dailyTaps": _safe_int(u.get("dailyTaps")),
        "ready": (not opened and _safe_int(u.get("dailyTaps")) >= DAILY_BOX_TAPS),
        "openedToday": opened,
        "canDoubleWithAd": bool(opened and not u.get("boxDoubledToday") and last > 0),
    }


def challenge_info(u):
    taps = _safe_int(u.get("dailyTaps"))
    spins = _safe_int(u.get("dailySpinsCount"))
    return {
        "tapsToday": taps, "spinsToday": spins,
        "reward": DAILY_CHALLENGE_REWARD,
        "completed": taps >= DAILY_BOX_TAPS and spins >= 1,
        "claimed": u.get("dailyChallengeClaimedDate") == today_str(),
    }


def achievements(u):
    out = []
    claimed_map = u.get("claimedAchievements") if isinstance(u.get("claimedAchievements"), dict) else {}
    for a in ACHIEVEMENTS_DEF:
        claimed = bool(claimed_map.get(a.get("id")))
        cur = _safe_int(u.get(a.get("metric")))
        out.append({**a, "current": cur,
                    "unlocked": claimed or cur >= _safe_int(a.get("target")),
                    "claimed": claimed})
    return out


def level_info(u):
    xp = (_safe_int(u.get("clicks")) // 10
          + _safe_int(u.get("totalAdsWatched")) * 20
          + _safe_int(u.get("refCount")) * 100
          + (_safe_int(u.get("tradesWon")) + _safe_int(u.get("tradesLost"))) * 15)
    level, need = 1, 200
    while xp >= need and level < 50:
        xp -= need
        level += 1
        need = 200 + (level - 1) * 150
    return {"level": level, "xp": xp, "xpNeed": need}


def badges_info(u):
    claimed = u.get("claimedAchievements") or {}
    if not isinstance(claimed, dict):
        return []
    return [BADGE_ICONS.get(str(aid).split("_")[0], "🏅") for aid in claimed][:5]


def league_info(u):
    score = _safe_int(u.get("balance")) - _safe_int(u.get("weekStartBalance"))
    for name, icon, need in [("أسطوري", "👑", 3000), ("ماسي", "💎", 1000),
                             ("بلاتيني", "🔷", 400), ("فضي", "🥈", 100),
                             ("برونزي", "🥉", 0)]:
        if score >= need:
            return {"name": name, "icon": icon, "score": score}
    return {"name": "برونزي", "icon": "🥉", "score": score}


def themes_info(u):
    owned = u.get("ownedThemes") or ["holo"]
    return {
        "current": u.get("theme") or "holo",
        "owned": owned,
        "catalog": [{"id": k, "name": v.get("name", k),
                     "price": _safe_int(v.get("price")), "owned": k in owned}
                    for k, v in THEMES.items()],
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
        if auth_date <= 0 or (time.time() - auth_date) > INIT_DATA_MAX_AGE_SEC \
                or (auth_date - time.time()) > 30:
            return None
    except Exception:
        return None
    check = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
    secret = hmac.new(b"WebAppData", BOT_TOKEN.encode("utf-8"), hashlib.sha256).digest()
    if not hmac.compare_digest(
            hmac.new(secret, check.encode("utf-8"), hashlib.sha256).hexdigest(), h):
        return None
    try:
        user = json.loads(parsed.get("user") or "{}")
        if not user.get("id"):
            return None
        name = ((user.get("first_name") or "") + " "
                + (user.get("last_name") or "")).strip() \
            or user.get("username") or "لاعب"
        return {"id": str(user["id"]), "name": name,
                "username": norm_username(user.get("username"))}
    except Exception:
        return None


def channel_member(uid, channel=None):
    chan = (channel or CHANNEL_USERNAME or "").strip()
    if not chan:
        return True
    if not BOT_TOKEN:
        return False
    if not chan.startswith("@"):
        chan = "@" + chan
    uid_s = str(uid)
    key = f"{chan}:{uid_s}"
    now = time.time()
    with _STATE_LOCK:
        cached = _member_cache.get(key)
    if cached:
        ttl = 300 if cached[0] else 15
        if now - cached[1] < ttl:
            return cached[0]
    url = (f"https://api.telegram.org/bot{BOT_TOKEN}/getChatMember"
           f"?chat_id={urllib.parse.quote(chan)}&user_id={urllib.parse.quote(uid_s)}")
    try:
        with urllib.request.urlopen(url, timeout=6) as r:
            p = json.loads(r.read().decode("utf-8"))
        result = bool(p.get("ok")) and (p.get("result") or {}).get("status") in (
            "creator", "administrator", "member", "restricted")
    except Exception:
        result = False
    with _STATE_LOCK:
        _member_cache[key] = (result, now)
        if len(_member_cache) > 5000:
            for k in [k for k, v in _member_cache.items() if now - v[1] >= 300]:
                _member_cache.pop(k, None)
    return result


def pick_wheel():
    total = sum(_safe_int(p.get("weight")) for p in WHEEL_PRIZES)
    if total <= 0:
        return 0, WHEEL_PRIZES[0]
    r = rng.randrange(total)
    acc = 0
    for i, p in enumerate(WHEEL_PRIZES):
        acc += _safe_int(p.get("weight"))
        if r < acc:
            return i, p
    return 0, WHEEL_PRIZES[0]


def issue_ad(uid, purpose):
    now = time.time()
    uid_s, purpose_s = str(uid), str(purpose)
    with _STATE_LOCK:
        _prune_dict_by_age(AD_TOKENS, AD_TOKEN_TTL_SEC, now, _MAX_AD_TOKENS)
        old = [k for k, v in AD_TOKENS.items()
               if v.get("uid") == uid_s and v.get("purpose") == purpose_s]
        for k in old:
            AD_TOKENS.pop(k, None)
        token = "ad_" + uuid.uuid4().hex
        AD_TOKENS[token] = {"uid": uid_s, "purpose": purpose_s, "at": now}
        return token


def consume_ad(token, uid, purpose):
    tok = str(token or "")
    if not tok:
        return False
    now = time.time()
    with _STATE_LOCK:
        e = AD_TOKENS.get(tok)
        if not e:
            return False
        age = now - _entry_at(e)
        if age > AD_TOKEN_TTL_SEC:
            AD_TOKENS.pop(tok, None)
            return False
        if e.get("uid") != str(uid) or e.get("purpose") != str(purpose) \
                or age < AD_MIN_SECONDS:
            return False
        AD_TOKENS.pop(tok, None)
        return True


def count_ad(u):
    u["weekAds"] = _safe_int(u.get("weekAds")) + 1
    u["adsToday"] = _safe_int(u.get("adsToday")) + 1
    u["totalAdsWatched"] = _safe_int(u.get("totalAdsWatched")) + 1


def ad_ok(u, body, uid, purpose):
    return _safe_int(u.get("adsToday")) < DAILY_AD_LIMIT and \
        consume_ad((body or {}).get("adToken"), uid, purpose)


def user_withdraws(items, uid):
    return [w for w in items if str(w.get("user_id")) == str(uid)][:15]


def market_tick(asset):
    with MARKET_LOCK:
        m = _market[asset]
        cfg = ASSETS[asset]
        now = int(time.time())
        vol = max(1e-6, float(cfg.get("vol") or 1e-4))
        dec = _safe_int(cfg.get("dec"), 2) + 2
        if not m["hist"]:
            p = max(vol, float(cfg.get("price") or 1.0))
            for t in range(now - _HIST_MAX + 1, now + 1):
                p = max(p + rng.gauss(0, vol), vol)
                m["hist"].append([t, round(p, dec)])
            m["price"] = m["hist"][-1][1]
            m["last"] = now
            return m
        lag = now - m["last"]
        if lag <= 0:
            return m
        steps = min(lag, MARKET_TICK_MAX_STEPS)
        start = now - steps
        for i in range(1, steps + 1):
            drift = rng.gauss(0, vol) + (float(cfg["price"]) - m["price"]) * 0.002
            m["price"] = max(m["price"] + drift, vol)
            m["hist"].append([start + i, round(m["price"], dec)])
        m["last"] = now
        if len(m["hist"]) > _HIST_MAX:
            m["hist"] = m["hist"][-_HIST_MAX:]
        return m


def trade_state_payload(asset=None, tf=15):
    out = {}
    now = int(time.time())
    step = max(1, _safe_int(tf, 15))
    for k, v in ASSETS.items():
        m = market_tick(k)
        with MARKET_LOCK:
            price_now = m["price"]
            hist = m["hist"]
            hh = hist[-60:]
            tail = list(hist[-120:]) if k == asset else []
            window = list(hist[-(28 * step + step):]) if k == asset else []
        rng_val = (max(x[1] for x in hh) - min(x[1] for x in hh)) / (price_now or 1) if hh else 0
        candles = []
        if k == asset:
            start = (now // step - 27) * step
            buckets = {}
            for t, val in window:
                b = (t // step) * step
                if b < start:
                    continue
                c = buckets.get(b)
                if c:
                    c["c"] = val
                    c["h"] = max(c["h"], val)
                    c["l"] = min(c["l"], val)
                else:
                    buckets[b] = {"t": b, "o": val, "c": val, "h": val, "l": val}
            candles = [buckets[b] for b in sorted(buckets)][-28:]
        out[k] = {
            "name": v["name"], "price": price_now, "dec": v["dec"],
            "hot": rng_val > 0.0015, "candles": candles,
            "hist": tail, "serverTime": now,
        }
    return out


def record_win_feed(uid, name, tr):
    entry = {
        "uid": str(uid), "name": name or "لاعب",
        "asset": tr.get("asset"), "direction": tr.get("direction"),
        "amount": _safe_int(tr.get("amount")),
        "payout": _safe_int(tr.get("payout")),
        "profit": max(0, _safe_int(tr.get("payout")) - _safe_int(tr.get("amount"))),
        "closedAt": _safe_int(tr.get("closedAt"), int(time.time())),
    }
    with FEED_LOCK:
        _GLOBAL_WIN_TRADES.insert(0, entry)
        del _GLOBAL_WIN_TRADES[50:]
        _top_cache["at"] = 0.0
        _events_cache["at"] = 0.0


def _win_rows(users):
    if _GLOBAL_WIN_TRADES:
        return list(_GLOBAL_WIN_TRADES[:20])
    data = []
    for uid, x in users.items():
        for t in (x.get("tradeHistory") or [])[:3]:
            if isinstance(t, dict) and t.get("result") == "win":
                data.append({
                    "uid": str(uid), "name": display_user(x, str(uid)),
                    "asset": t.get("asset"), "direction": t.get("direction"),
                    "amount": _safe_int(t.get("amount")),
                    "payout": _safe_int(t.get("payout")),
                    "closedAt": _safe_int(t.get("closedAt")),
                })
    return sorted(data, key=lambda t: -t["closedAt"])[:20]


def top_trades(users, me):
    now = time.time()
    with FEED_LOCK:
        if _top_cache["data"] is None or now - _top_cache["at"] >= 15:
            _top_cache["data"] = _win_rows(users)
            _top_cache["at"] = now
        data = _top_cache["data"]
    return [x for x in data if str(x.get("uid")) != str(me)][:8]


def live_events(users):
    now = time.time()
    with FEED_LOCK:
        if _events_cache["data"] is None or now - _events_cache["at"] >= 15:
            rows = _win_rows(users)
            _events_cache["data"] = [
                {"text": f"{x.get('name') or 'لاعب'} ربح "
                         f"{_safe_int(x.get('payout')) - _safe_int(x.get('amount'))} "
                         f"في {x.get('asset')}",
                 "at": _safe_int(x.get("closedAt"))}
                for x in rows[:6]
            ]
            _events_cache["at"] = now
        return list(_events_cache["data"])


def log_move(u, amount, reason):
    if not amount:
        return
    ledger = u.setdefault("ledger", [])
    if not isinstance(ledger, list):
        ledger = u["ledger"] = []
    ledger.insert(0, {"amount": int(amount), "reason": reason,
                      "at": int(time.time())})
    del ledger[50:]


def is_weekend():
    return datetime.now(DZ).weekday() in (4, 5)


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

    def _pay():
        first_id, second_id = sorted([uid, ref])
        with user_lock(first_id):
            with user_lock(second_id):
                latest_users = load_all_users()
                r = get_user(latest_users, ref, create=False, sync_cloud=True)
                if not r:
                    return
                cut = max(1, int(amt * (0.15 if _safe_int(r.get("refCount")) >= 10 else 0.10)))
                r["balance"] = _safe_int(r.get("balance")) + cut
                r["refEarn"] = _safe_int(r.get("refEarn")) + cut
                log_move(r, cut, "عمولة إحالة")
                save_user(r, latest_users, sync=True)

    threading.Thread(target=_pay, daemon=True).start()


def admin_stats(users):
    ws = load_withdraws()
    return {
        "users": len(users),
        "adsToday": sum(_safe_int(x.get("adsToday")) for x in users.values()),
        "balances": sum(_safe_int(x.get("balance")) for x in users.values()),
        "pendingWithdraws": len([w for w in ws
                                 if w.get("status") in (None, "pending", "قيد المراجعة")]),
        "recentWithdraws": ws[:10],
    }


def title_of(u):
    claimed = u.get("claimedAchievements") or {}
    n = len(claimed) if isinstance(claimed, dict) else 0
    return "👑 أسطورة" if n >= 10 else "🎯 قناص" if n >= 6 else \
        "🏹 صياد" if n >= 3 else "🌱 مبتدئ"


def surprise_info(u):
    hour = 8 + int(hashlib.md5(
        (str(u.get("user_id")) + today_str()).encode("utf-8")
    ).hexdigest()[:4], 16) % 12
    now = datetime.now(DZ)
    return {"available": now.hour == hour and u.get("surpriseDate") != today_str(),
            "hour": hour}


def wheel_refill(u):
    now = int(time.time())
    if _safe_int(u.get("wheelGrantsToday")) < 3 \
            and now - _safe_int(u.get("lastWheelGrant")) >= 4 * 3600 \
            and _safe_int(u.get("freeSpinsToday")) <= 0:
        u["freeSpinsToday"] = 1
        u["wheelGrantsToday"] = _safe_int(u.get("wheelGrantsToday")) + 1
        u["lastWheelGrant"] = now
    if _safe_int(u.get("freeSpinsToday")) > 0:
        return 0
    return max(0, 4 * 3600 - (now - _safe_int(u.get("lastWheelGrant"), now)))


def tg_send(chat, text, reply_markup=None, sync=False):
    if not BOT_TOKEN or not chat:
        return

    def _send():
        try:
            payload = {"chat_id": chat, "text": text}
            if reply_markup:
                payload["reply_markup"] = reply_markup
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            with urllib.request.urlopen(
                urllib.request.Request(
                    f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
                    data=data, headers={"Content-Type": "application/json"}),
                timeout=4,
            ):
                pass
        except Exception as e:
            print(f"[tg_send] error: {e}")

    if sync:
        _send()
    else:
        threading.Thread(target=_send, daemon=True).start()
