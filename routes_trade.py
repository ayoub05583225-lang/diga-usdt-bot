import copy
import time
import uuid

from config import (
    ASSETS,
    CHALLENGE_LOCK,
    DAILY_EARN_CAP,
    DUO_CHEST_REWARD_PTS,
    DUO_CHEST_TARGET_TAPS,
    DUO_CHEST_TARGET_TRADES,
    DUO_CHEST_TTL_SEC,
    DUO_LOCK,
    MAX_OPEN_TRADES,
    PAYOUT_BY_DURATION,
    TRADE_MAX,
    TRADE_MIN,
)
from db import (
    duo_key,
    duo_serialize,
    duo_track_progress,
    load_duo_chests,
    load_settings,
    save_duo_chest,
    save_user,
    user_lock,
)
from services import (
    CHALLENGES,
    ad_ok,
    audit,
    count_ad,
    display_user,
    earn,
    find_user_by_id_or_username,
    is_admin_uid,
    log_move,
    market_tick,
    pay_referrer,
    record_win_feed,
    tg_send,
    today_str,
    top_trades,
    trade_state_payload,
    week_key,
)

CHALLENGE_TTL_SEC = 1800


def _safe_int(val, default=0):
    try:
        return int(val)
    except Exception:
        return default


def _safe_float(val, default=0.0):
    try:
        return float(val)
    except Exception:
        return default


def _can_earn_more(u) -> bool:
    """
    ✅ جديد: يتحقق إذا كان المستخدم لم يصل بعد للحد اليومي.
    يُستخدم قبل أي عملية تمنح نقاطاً عبر earn() حتى لا يخسر المستخدم مكافآته.
    """
    t = today_str()
    if u.get("earnedDate") != t:
        return True
    return _safe_int(u.get("earnedToday")) < DAILY_EARN_CAP


def _add_balance_direct(u, amount, reason):
    """
    ✅ جديد: إضافة نقاط مباشرة بدون الخضوع لحد الربح اليومي.
    يُستخدم لاسترداد الرهانات (challenge) ومكافآت DUO (لأن المستخدم عمل بجد لها).
    """
    amt = max(0, _safe_int(amount))
    if amt <= 0:
        return 0
    u["balance"] = _safe_int(u.get("balance")) + amt
    log_move(u, amt, reason)
    return amt


def _is_maintenance_for(uid: str) -> bool:
    return bool(load_settings().get("maintenance")) and not is_admin_uid(uid)


def _prune_challenges_locked(now_ts: int):
    expired = [
        k for k, v in CHALLENGES.items()
        if now_ts - _safe_int(v.get("created_at")) > CHALLENGE_TTL_SEC
    ]
    for k in expired:
        CHALLENGES.pop(k, None)


def _duo_payload(uid: str, chest: dict) -> dict:
    payload = duo_serialize(uid, chest)
    if isinstance(payload, dict) and "chest" not in payload:
        payload["chest"] = chest
    return payload


def handle_trade_post(h, path, body, tg, users, u, idem_key=""):
    uid = str(tg["id"])
    now_ts = int(time.time())

    if _is_maintenance_for(uid):
        h.fail(u, "maintenance")
        return True

    if path == "/api/challenge/create":
        to_raw = str(body.get("to") or "").strip()
        to_uid, _ = find_user_by_id_or_username(users, to_raw) if to_raw else ("", None)
        amount = max(50, min(1000, _safe_int(body.get("amount"), 100)))
        with user_lock(uid):
            bal = _safe_int(u.get("balance"))
            if bal < amount:
                h.fail(u, "insufficient_balance")
                return True
            u["balance"] = bal - amount
            log_move(u, -amount, "رهان تحدي")
            code = uuid.uuid4().hex[:6].upper()
            with CHALLENGE_LOCK:
                _prune_challenges_locked(now_ts)
                CHALLENGES[code] = {
                    "from": uid,
                    "to": str(to_uid or ""),
                    "amount": amount,
                    "accepted_by": "",
                    "settled_by": [],
                    "created_at": now_ts,
                }
        h.reply(u, users, {"code": code, "message": f"تم إنشاء التحدي · الكود: {code}"}, save=True, idem_key=idem_key)
        return True

    if path == "/api/challenge/accept":
        code = str(body.get("code") or "").strip().upper()
        from_raw = str(body.get("from") or "").strip()
        from_uid, _ = find_user_by_id_or_username(users, from_raw) if from_raw else ("", None)
        with CHALLENGE_LOCK:
            _prune_challenges_locked(now_ts)
            ch = CHALLENGES.get(code) if code else None
            if not ch and from_uid:
                ch = next(
                    (v for v in CHALLENGES.values() if str(v.get("from")) == str(from_uid) and not v.get("accepted_by")),
                    None,
                )
            if not ch or str(ch.get("from")) == uid:
                h.fail(u, "challenge_not_found")
                return True
            if ch.get("to") and str(ch.get("to")) != uid:
                h.fail(u, "forbidden")
                return True
            if ch.get("accepted_by"):
                h.fail(u, "already")
                return True
            amt = _safe_int(ch.get("amount"), 100)
            with user_lock(uid):
                bal = _safe_int(u.get("balance"))
                if bal < amt:
                    h.fail(u, "insufficient_balance")
                    return True
                u["balance"] = bal - amt
                log_move(u, -amt, "قبول تحدي")
                ch["accepted_by"] = uid
        h.reply(u, users, {"message": "تم قبول التحدي ✅"}, save=True, idem_key=idem_key)
        return True

    if path == "/api/challenge/settle":
        # ✅ إصلاح حرج: استرداد الرهان مباشرة (بدون earn) حتى لا يُفقد عند الحد اليومي
        with CHALLENGE_LOCK:
            _prune_challenges_locked(now_ts)
            ch_key = None
            data = None
            for k, v in CHALLENGES.items():
                if uid in (str(v.get("from")), str(v.get("accepted_by"))) and v.get("accepted_by"):
                    settled = [str(x) for x in (v.get("settled_by") or [])]
                    if uid not in settled:
                        ch_key, data = k, v
                        break
            if not ch_key or not data:
                h.fail(u, "not_ready")
                return True
            amt = _safe_int(data.get("amount"), 50)
            settled = [str(x) for x in (data.get("settled_by") or [])]
            settled.append(uid)
            data["settled_by"] = settled
            if len(settled) >= 2:
                CHALLENGES.pop(ch_key, None)
        with user_lock(uid):
            got = _add_balance_direct(u, amt, "تسوية تحدي")
        h.reply(u, users, {"reward": got, "message": f"⚔️ +{got} نتيجة التحدي"}, save=True, idem_key=idem_key)
        return True

    if path == "/api/duo/create":
        partner_raw = str(body.get("partner_id") or "").strip()
        partner_id, _ = find_user_by_id_or_username(users, partner_raw)
        partner_id = str(partner_id or "")
        if not partner_id or partner_id == uid:
            h.fail(u, "invalid_partner_id")
            return True
        key = duo_key(uid, partner_id)
        created_new = False
        with DUO_LOCK:
            chests = load_duo_chests()
            existing = chests.get(key)
            if existing and existing.get("status") in ("pending", "active", "ready") and now_ts <= _safe_int(existing.get("expires_at")):
                h.reply(u, users, _duo_payload(uid, existing), save=False, idem_key=idem_key)
                return True
            ch = {
                "id": f"duo_{key}_{now_ts}",
                "a_id": uid,
                "b_id": partner_id,
                "status": "pending",
                "created_at": now_ts,
                "expires_at": now_ts + DUO_CHEST_TTL_SEC,
                "target_taps": DUO_CHEST_TARGET_TAPS,
                "target_trades": DUO_CHEST_TARGET_TRADES,
                "reward_pts": DUO_CHEST_REWARD_PTS,
                "a_taps": 0,
                "a_trades": 0,
                "b_taps": 0,
                "b_trades": 0,
                "claimed_by": [],
            }
            save_duo_chest(key, ch)
            created_new = True
        audit(uid, "duo_create", {"partner_id": partner_id, "chest_id": ch["id"]})
        if created_new:
            tg_send(partner_id, f"🎁 دعاك {display_user(u, uid)} لفتح صندوق الثنائي في DiGa Coin!")
        h.reply(u, users, _duo_payload(uid, ch), save=False, idem_key=idem_key)
        return True

    if path == "/api/duo/accept":
        chest_id = str(body.get("chest_id") or "").strip()
        with DUO_LOCK:
            chests = load_duo_chests()
            target_key, target = None, None
            for k, ch in chests.items():
                if ch.get("id") == chest_id or (uid in (str(ch.get("a_id")), str(ch.get("b_id"))) and ch.get("status") == "pending"):
                    target_key, target = k, ch
                    break
            if not target:
                h.fail(u, "duo_not_found")
                return True
            if uid != str(target.get("b_id")):
                h.fail(u, "only_partner_can_accept")
                return True
            if now_ts > _safe_int(target.get("expires_at")):
                target["status"] = "expired"
                save_duo_chest(target_key, target)
                h.fail(u, "duo_expired")
                return True
            target["status"] = "active"
            save_duo_chest(target_key, target)
            snap = dict(target)
        audit(uid, "duo_accept", {"chest_id": snap["id"]})
        h.reply(u, users, _duo_payload(uid, snap), save=False, idem_key=idem_key)
        return True

    if path == "/api/duo/claim":
        chest_id = str(body.get("chest_id") or "").strip()
        # ✅ إصلاح حرج: صندوق DUO يُمنح مباشرة (المستخدم عمل 100 نقرة + صفقة)
        with DUO_LOCK:
            chests = load_duo_chests()
            target_key, target = None, None
            for k, ch in chests.items():
                if ch.get("id") == chest_id or (uid in (str(ch.get("a_id")), str(ch.get("b_id"))) and ch.get("status") == "ready"):
                    target_key, target = k, ch
                    break
            if not target:
                h.fail(u, "duo_not_found")
                return True
            if uid not in (str(target.get("a_id")), str(target.get("b_id"))):
                h.fail(u, "not_member")
                return True
            if now_ts > _safe_int(target.get("expires_at")):
                target["status"] = "expired"
                save_duo_chest(target_key, target)
                h.fail(u, "duo_expired")
                return True
            if target.get("status") != "ready":
                h.fail(u, "duo_not_ready")
                return True
            claimed = [str(x) for x in (target.get("claimed_by") or [])]
            if uid in claimed:
                h.reply(u, users, {"already_claimed": True, **_duo_payload(uid, target)}, save=False, idem_key=idem_key)
                return True
            claimed.append(uid)
            reward = _safe_int(target.get("reward_pts"), DUO_CHEST_REWARD_PTS)
            with user_lock(uid):
                got = _add_balance_direct(u, reward, f"صندوق الثنائي ({target['id']})")
            target["claimed_by"] = claimed
            if len(claimed) >= 2:
                target["status"] = "claimed"
            save_duo_chest(target_key, target)
            snap = dict(target)
        audit(uid, "duo_claim", {"chest_id": snap["id"], "reward": got})
        h.reply(
            u,
            users,
            {"reward": got, "message": f"+{got} صندوق الثنائي 🎉", **_duo_payload(uid, snap)},
            save=True,
            idem_key=idem_key,
        )
        return True

    if path == "/api/trade/state":
        asset = str(body.get("asset") or "EURUSD")
        tf = _safe_int(body.get("tf"), 15)
        with user_lock(uid):
            lo = u.get("limitOrder")
            if lo and lo.get("asset") in ASSETS and _safe_int(lo.get("duration")) in PAYOUT_BY_DURATION:
                price = _safe_float(market_tick(lo["asset"]).get("price"))
                target_p = _safe_float(lo.get("target"))
                amt = _safe_int(lo.get("amount"))
                hit = price >= target_p if lo.get("above") else price <= target_p
                if hit and amt > 0 and _safe_int(u.get("balance")) >= amt and len(u.get("pendingTrades") or []) < MAX_OPEN_TRADES:
                    u["balance"] = _safe_int(u.get("balance")) - amt
                    log_move(u, -amt, "أمر معلق")
                    u["limitOrder"] = None
                    dur = _safe_int(lo.get("duration"), 30)
                    pending = list(u.get("pendingTrades") or [])
                    pending.append({
                        "id": uuid.uuid4().hex,
                        "asset": lo["asset"],
                        "direction": lo["direction"],
                        "amount": amt,
                        "entryPrice": price,
                        "openedAt": now_ts,
                        "expiresAt": now_ts + dur,
                        "duration": dur,
                        "payoutRate": PAYOUT_BY_DURATION[dur],
                    })
                    u["pendingTrades"] = pending
                    save_user(u, users)
        won = _safe_int(u.get("tradesWon"))
        lost = _safe_int(u.get("tradesLost"))
        h.send_json(200, {
            "ok": True,
            "serverTime": now_ts,
            "assets": trade_state_payload(asset, tf),
            "payouts": PAYOUT_BY_DURATION,
            "maxOpen": MAX_OPEN_TRADES,
            "pendingTrades": u.get("pendingTrades") or [],
            "tradeHistory": (u.get("tradeHistory") or [])[:10],
            "topTrades": top_trades(users, u.get("user_id")),
            "stats": {"won": won, "lost": lost, "winRate": round(won * 100 / (won + lost)) if (won + lost) else 0},
            "user": u,
            "balance": _safe_int(u.get("balance")),
        })
        return True

    if path == "/api/trade/open":
        asset = str(body.get("asset") or "EURUSD")
        direction = str(body.get("direction") or "")
        amount = _safe_int(body.get("amount"), 0)
        duration = _safe_int(body.get("duration"), 30)
        tf = _safe_int(body.get("tf"), 15)
        with user_lock(uid):
            if len(u.get("pendingTrades") or []) >= MAX_OPEN_TRADES:
                h.fail(u, "max_trades_open")
                return True
            bal = _safe_int(u.get("balance"))
            if (
                asset not in ASSETS
                or direction not in ("up", "down")
                or duration not in PAYOUT_BY_DURATION
                or amount < TRADE_MIN
                or amount > TRADE_MAX
                or bal < amount
            ):
                h.fail(u, "invalid_trade")
                return True
            price = _safe_float(market_tick(asset).get("price"))
            u["balance"] = bal - amount
            log_move(u, -amount, "فتح صفقة")
            boost_bonus = 0.05 if u.pop("tradeBoost", False) else 0.0
            vip_bonus = 0.02 if bal >= 25000 else (0.01 if bal >= 10000 else 0.0)
            payout_rate = min(1.25, PAYOUT_BY_DURATION[duration] + boost_bonus + vip_bonus)
            tr = {
                "id": uuid.uuid4().hex[:8],
                "asset": asset,
                "direction": direction,
                "amount": amount,
                "duration": duration,
                "payoutRate": payout_rate,
                "entryPrice": price,
                "openedAt": now_ts,
                "expiresAt": now_ts + duration,
            }
            u["pendingTrades"] = list(u.get("pendingTrades") or []) + [tr]
            duo_track_progress(uid, trades_inc=1)
            h.reply(
                u,
                users,
                {"message": "تم فتح الصفقة", "pendingTrades": u["pendingTrades"], "assets": trade_state_payload(asset, tf)},
                idem_key=idem_key,
            )
        return True

    if path == "/api/trade/settle":
        asset = str(body.get("asset") or "EURUSD")
        tf = _safe_int(body.get("tf"), 15)
        # ✅ جمع النتائج أولاً، ثم إرسال الرد خارج القفل
        response_payload = None
        should_save = False
        with user_lock(uid):
            open_trades = list(u.get("pendingTrades") or [])
            now = time.time()
            expired = [t for t in open_trades if now >= _safe_float(t.get("expiresAt"))]
            still = [t for t in open_trades if now < _safe_float(t.get("expiresAt"))]
            if not expired:
                response_payload = {
                    "ok": False,
                    "error": "not_expired",
                    "pendingTrades": still,
                    "assets": trade_state_payload(asset, tf),
                    "user": u,
                    "balance": _safe_int(u.get("balance")),
                }
            else:
                results = []
                for tr in expired:
                    exit_price = _safe_float(market_tick(tr["asset"]).get("price"))
                    entry = _safe_float(tr.get("entryPrice"))
                    rate = _safe_float(tr.get("payoutRate"), 0.8)
                    amt = max(0, _safe_int(tr.get("amount")))
                    if exit_price == entry:
                        result, payout, reason = "draw", amt, "تعادل سعري"
                    elif (exit_price > entry) == (tr.get("direction") == "up"):
                        result = "win"
                        payout = int(amt * (1 + rate))
                        reason = "إغلاق في الاتجاه الصحيح"
                        u["tradesWon"] = _safe_int(u.get("tradesWon")) + 1
                    else:
                        result, payout, reason = "lose", 0, "إغلاق عكس الاتجاه"
                        u["tradesLost"] = _safe_int(u.get("tradesLost")) + 1
                        if _safe_int(u.get("tradesWon")) + _safe_int(u.get("tradesLost")) <= 3:
                            payout, result, reason = amt, "protected", "حماية أول 3 صفقات"
                    u["balance"] = _safe_int(u.get("balance")) + payout
                    if payout > 0:
                        log_move(u, payout, "تسوية صفقة")
                    closed_item = {
                        **tr,
                        "exitPrice": exit_price,
                        "result": result,
                        "reason": reason,
                        "payout": payout,
                        "closedAt": now_ts,
                    }
                    results.append(closed_item)
                    if result == "win":
                        pay_referrer(u, users, max(0, payout - amt))
                        u["lastWinProfit"] = max(0, payout - amt)
                        u["lastWinAt"] = now_ts
                        record_win_feed(uid, u.get("name"), closed_item)
                u["pendingTrades"] = still
                u["tradeHistory"] = (results + list(u.get("tradeHistory") or []))[:20]
                net = sum(_safe_int(r.get("payout")) - _safe_int(r.get("amount")) for r in results)
                t_str = today_str()
                if u.get("winsDate") != t_str:
                    u["winsDate"] = t_str
                    u["winsToday"] = 0
                u["winsToday"] = _safe_int(u.get("winsToday")) + len([r for r in results if r["result"] == "win"])
                u["weekTradeProfit"] = _safe_int(u.get("weekTradeProfit")) + net
                response_payload = {
                    "message": ("ربحت +" if net > 0 else "النتيجة ") + str(net) + " نقطة",
                    "tradeResults": results,
                    "pendingTrades": still,
                    "assets": trade_state_payload(asset, tf),
                }
                should_save = True
        # ✅ الرد خارج القفل (تحسين أداء)
        if response_payload.get("ok") is False:
            h.send_json(200, response_payload)
        else:
            if should_save:
                h.reply(u, users, response_payload, idem_key=idem_key)
            else:
                h.send_json(200, {"ok": True, **response_payload})
        return True

    if path == "/api/trade/close-early":
        # ✅ إضافة pay_referrer + record_win_feed + winsToday
        with user_lock(uid):
            pend = list(u.get("pendingTrades") or [])
            if not pend:
                h.fail(u, "no_trade")
                return True
            tr = pend.pop(0)
            now = time.time()
            price = _safe_float(market_tick(tr["asset"]).get("price"))
            entry = _safe_float(tr.get("entryPrice"))
            winning = (price > entry) == (tr.get("direction") == "up") and price != entry
            total = max(1, _safe_int(tr.get("expiresAt")) - _safe_int(tr.get("openedAt"), _safe_int(tr.get("expiresAt")) - 30))
            left = max(0.0, _safe_float(tr.get("expiresAt")) - now)
            frac = min(1.0, max(0.0, 1.0 - left / total))
            amt = max(0, _safe_int(tr.get("amount")))
            rate = _safe_float(tr.get("payoutRate"), 0.8)
            payout = max(0, int(amt * (1 + rate * frac)) if winning else int(amt * (1 - frac) * 0.5))
            u["balance"] = _safe_int(u.get("balance")) + payout
            log_move(u, payout, "إغلاق مبكر")
            u["pendingTrades"] = pend
            if winning:
                u["tradesWon"] = _safe_int(u.get("tradesWon")) + 1
                result = "win"
            else:
                u["tradesLost"] = _safe_int(u.get("tradesLost")) + 1
                result = "lose"
            u["weekTradeProfit"] = _safe_int(u.get("weekTradeProfit")) + (payout - amt)
            closed_item = {**tr, "exitPrice": price, "result": result, "payout": payout, "closedAt": now_ts}
            u["tradeHistory"] = ([closed_item] + list(u.get("tradeHistory") or []))[:20]
            if winning:
                # ✅ إضافات جديدة
                profit = max(0, payout - amt)
                if profit > 0:
                    pay_referrer(u, users, profit)
                    u["lastWinProfit"] = profit
                    u["lastWinAt"] = now_ts
                record_win_feed(uid, u.get("name"), closed_item)
                t_str = today_str()
                if u.get("winsDate") != t_str:
                    u["winsDate"] = t_str
                    u["winsToday"] = 0
                u["winsToday"] = _safe_int(u.get("winsToday")) + 1
            h.reply(u, users, {"message": f"إغلاق مبكر: +{payout}", "payout": payout, "pendingTrades": pend}, idem_key=idem_key)
        return True

    if path == "/api/trade-mission/claim":
        # ✅ إصلاح: تحقق من الحد اليومي قبل وضع علامة "تم"
        if not _can_earn_more(u):
            h.fail(u, "daily_cap_reached")
            return True
        with user_lock(uid):
            if u.get("winsDate") != today_str() or _safe_int(u.get("winsToday")) < 3 or u.get("tradeMissionDate") == today_str():
                h.fail(u, "not_ready")
                return True
            u["tradeMissionDate"] = today_str()
            got = earn(u, 50, "مهمة تداول")
            h.reply(u, users, {"reward": got, "message": f"+{got} مهمة تداول ✅"}, idem_key=idem_key)
        return True

    if path == "/api/price-alert":
        asset = str(body.get("asset") or "")
        target = _safe_float(body.get("target"), 0.0)
        if asset not in ASSETS or target <= 0:
            h.fail(u, "invalid_alert")
            return True
        with user_lock(uid):
            u["priceAlert"] = {"asset": asset, "target": target, "above": target >= _safe_float(market_tick(asset).get("price"))}
            h.reply(u, users, {"message": "🔔 تم ضبط التنبيه لـ " + ASSETS[asset]["name"]}, idem_key=idem_key)
        return True

    if path == "/api/trade/limit":
        asset = str(body.get("asset") or "")
        direction = str(body.get("direction") or "")
        amount = _safe_int(body.get("amount"), 0)
        target = _safe_float(body.get("target"), 0.0)
        duration = _safe_int(body.get("duration"), 30)
        if asset not in ASSETS or direction not in ("up", "down") or amount < TRADE_MIN or amount > TRADE_MAX or target <= 0 or duration not in PAYOUT_BY_DURATION:
            h.fail(u, "invalid_limit")
            return True
        with user_lock(uid):
            u["limitOrder"] = {
                "asset": asset,
                "direction": direction,
                "amount": amount,
                "target": target,
                "duration": duration,
                "above": target >= _safe_float(market_tick(asset).get("price")),
            }
            h.reply(u, users, {"message": "📌 تم حفظ الأمر المعلق"}, idem_key=idem_key)
        return True

    if path == "/api/gift":
        to_raw = str(body.get("to") or "").strip()
        amount = _safe_int(body.get("amount"), 0)
        to_uid, target = find_user_by_id_or_username(users, to_raw)
        to_uid = str(to_uid or "")
        if not target or not to_uid or to_uid == uid or amount < 10 or _safe_int(u.get("balance")) < amount:
            h.fail(u, "invalid_gift")
            return True

        def _apply_gift():
            prev_sender_bal = _safe_int(u.get("balance"))
            prev_target_bal = _safe_int(target.get("balance"))
            if prev_sender_bal < amount:
                return "invalid_gift"
            prev_sender_ledger = copy.deepcopy(u.get("ledger") or [])
            prev_target_ledger = copy.deepcopy(target.get("ledger") or [])
            u["balance"] = prev_sender_bal - amount
            target["balance"] = prev_target_bal + amount
            log_move(u, -amount, f"هدية إلى {display_user(target, to_uid)}")
            log_move(target, amount, f"هدية من {display_user(u, uid)}")
            if not save_user(target, users) or not save_user(u, users):
                u["balance"] = prev_sender_bal
                u["ledger"] = prev_sender_ledger
                target["balance"] = prev_target_bal
                target["ledger"] = prev_target_ledger
                save_user(target, users)
                save_user(u, users)
                return "gift_save_failed"
            return ""

        first_id, second_id = sorted([uid, to_uid])
        with user_lock(first_id):
            with user_lock(second_id):
                err = _apply_gift()
        if err:
            h.fail(u, err)
            return True
        audit(uid, "gift", {"to": to_uid, "to_username": target.get("username"), "amount": amount})
        tg_send(to_uid, f"🎁 وصلتك هدية {amount} نقطة من {display_user(u, uid)}")
        h.reply(u, users, {"message": f"🎁 تم إرسال الهدية إلى {display_user(target, to_uid)}"}, save=True, idem_key=idem_key)
        return True

    if path == "/api/copy-info":
        ranked = sorted(users.values(), key=lambda x: _safe_int(x.get("tradesWon")), reverse=True)
        top = ranked[0] if ranked else {}
        hist = list(top.get("tradeHistory") or [])[:5]
        h.reply(u, users, {"copyName": top.get("name") or "المتصدر", "copyTrades": hist}, save=False)
        return True

    if path == "/api/tournament/claim":
        # ✅ إصلاح: تحقق من الحد اليومي قبل وضع علامة "تم"
        if not _can_earn_more(u):
            h.fail(u, "daily_cap_reached")
            return True
        wk = week_key()
        with user_lock(uid):
            if u.get("tournamentWeek") == wk:
                h.fail(u, "already")
                return True
            ranked = sorted(
                users.values(),
                key=lambda x: _safe_int(x.get("balance")) - _safe_int(x.get("weekStartBalance")),
                reverse=True,
            )
            ids = [str(x.get("user_id")) for x in ranked]
            pos = ids.index(uid) if uid in ids else 99
            prize = [500, 300, 150][pos] if pos < 3 else 0
            if not prize:
                h.fail(u, "not_ready")
                return True
            u["tournamentWeek"] = wk
            got = earn(u, prize, "بطولة أسبوعية")
            h.reply(u, users, {"message": f"🏆 مركز {pos + 1} +{got}"}, idem_key=idem_key)
        return True

    if path == "/api/trade/boost":
        if not ad_ok(u, body, uid, "trade_boost"):
            h.fail(u, "ad_not_verified")
            return True
        with user_lock(uid):
            count_ad(u)
            u["tradeBoost"] = True
            h.reply(u, users, {"message": "⚡ عائد +5% في صفقتك القادمة"}, idem_key=idem_key)
        return True

    if path == "/api/trade/double-win":
        # ✅ إصلاح: تحقق من الحد اليومي في البداية (قبل الإعلان)
        if not _can_earn_more(u):
            h.fail(u, "daily_cap_reached")
            return True
        with user_lock(uid):
            if u.get("doubleDate") == today_str():
                h.fail(u, "already")
                return True
            profit = _safe_int(u.get("lastWinProfit"))
            if profit <= 0 or now_ts - _safe_int(u.get("lastWinAt")) > 3600:
                h.fail(u, "not_ready")
                return True
        if not ad_ok(u, body, uid, "double_win"):
            h.fail(u, "ad_not_verified")
            return True
        with user_lock(uid):
            if u.get("doubleDate") == today_str():
                h.fail(u, "already")
                return True
            profit = _safe_int(u.get("lastWinProfit"))
            if profit <= 0 or now_ts - _safe_int(u.get("lastWinAt")) > 3600:
                h.fail(u, "not_ready")
                return True
            count_ad(u)
            bonus = min(profit, 50)
            u["doubleDate"] = today_str()
            u["lastWinProfit"] = 0
            got = earn(u, bonus, "مضاعفة ربح")
            h.reply(u, users, {"message": f"×2 +{got} نقطة 🎉"}, idem_key=idem_key)
        return True

    return False
