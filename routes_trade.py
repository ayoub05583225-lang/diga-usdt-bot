import copy
import time
import uuid

from config import (
    ASSETS, CHALLENGE_LOCK, DAILY_EARN_CAP, DUO_CHEST_REWARD_PTS,
    DUO_CHEST_TARGET_TAPS, DUO_CHEST_TARGET_TRADES, DUO_CHEST_TTL_SEC,
    MAX_OPEN_TRADES, PAYOUT_BY_DURATION, TRADE_MAX, TRADE_MIN,
)
from db import (
    audit, duo_key, duo_pair_lock, duo_serialize, duo_track_progress,
    load_duo_chests, load_settings, save_duo_chest, save_user, user_lock,
)
from services import (
    CHALLENGES, ad_ok, count_ad, display_user, earn, find_user_by_id_or_username,
    get_user, is_admin_uid, log_move, market_tick, pay_referrer,
    record_win_feed, tg_send, today_str, top_trades, trade_state_payload,
    week_key,
)

CHALLENGE_TTL_SEC = 1800
GIFT_MAX = 10000
_MAINTENANCE_ALLOWED = {"/api/trade/state", "/api/trade/settle",
                        "/api/trade/close-early"}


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


def _can_earn_more(u):
    return u.get("earnedDate") != today_str() or \
        _safe_int(u.get("earnedToday")) < DAILY_EARN_CAP


def _add_balance_direct(u, amount, reason):
    amt = max(0, _safe_int(amount))
    if amt <= 0:
        return 0
    u["balance"] = _safe_int(u.get("balance")) + amt
    log_move(u, amt, reason)
    return amt


def _is_maintenance_for(uid):
    return bool(load_settings().get("maintenance")) and not is_admin_uid(uid)


def _refund_challenge(users, ch):
    amt = _safe_int(ch.get("amount"))
    parties = [str(ch.get("from") or "")]
    if ch.get("accepted_by"):
        settled = [str(x) for x in (ch.get("settled_by") or [])]
        parties = [p for p in parties + [str(ch["accepted_by"])]
                   if p not in settled]
    for pid in parties:
        if not pid:
            continue
        with user_lock(pid):
            target = get_user(users, pid, create=False, sync_cloud=False)
            if target:
                _add_balance_direct(target, amt, "استرجاع تحدي منتهي")
                save_user(target, users, sync=False)


def _prune_challenges(users, now_ts):
    expired = []
    with CHALLENGE_LOCK:
        for k, v in list(CHALLENGES.items()):
            if now_ts - _safe_int(v.get("created_at")) > CHALLENGE_TTL_SEC:
                expired.append(CHALLENGES.pop(k))
    for ch in expired:
        _refund_challenge(users, ch)


def _duo_payload(uid, chest):
    return duo_serialize(uid, chest)


def _find_duo(uid, chest_id):
    chests = load_duo_chests()
    fallback = None
    for k, ch in chests.items():
        if not isinstance(ch, dict):
            continue
        if chest_id and ch.get("id") == chest_id:
            return k, ch
        if uid in (str(ch.get("a_id")), str(ch.get("b_id"))) and \
                ch.get("status") in ("pending", "ready"):
            fallback = fallback or (k, ch)
    return fallback or (None, None)


def _public_user(u):
    return {k: v for k, v in u.items() if k not in ("device", "withdraws")}


def handle_trade_post(h, path, body, tg, users, u, idem_key=""):
    uid = str(tg["id"])
    body = body or {}
    now_ts = int(time.time())

    if path not in _MAINTENANCE_ALLOWED and _is_maintenance_for(uid):
        h.fail(u, "maintenance")
        return True

    if path == "/api/challenge/create":
        _prune_challenges(users, now_ts)
        to_raw = str(body.get("to") or "").strip()
        to_uid, _ = find_user_by_id_or_username(users, to_raw) if to_raw else ("", None)
        if to_raw and not to_uid:
            h.fail(u, "user_not_found")
            return True
        if str(to_uid or "") == uid:
            h.fail(u, "invalid_partner_id")
            return True
        amount = max(50, min(1000, _safe_int(body.get("amount"), 100)))
        with user_lock(uid):
            if _safe_int(u.get("balance")) < amount:
                h.fail(u, "insufficient_balance")
                return True
            u["balance"] = _safe_int(u.get("balance")) - amount
            log_move(u, -amount, "رهان تحدي")
            if not save_user(u, users):
                u["balance"] = _safe_int(u.get("balance")) + amount
                h.fail(u, "save_failed")
                return True
        code = uuid.uuid4().hex[:6].upper()
        with CHALLENGE_LOCK:
            while code in CHALLENGES:
                code = uuid.uuid4().hex[:6].upper()
            CHALLENGES[code] = {
                "from": uid, "to": str(to_uid or ""), "amount": amount,
                "accepted_by": "", "settled_by": [], "created_at": now_ts,
            }
        h.reply(u, users, {"code": code,
                           "message": f"تم إنشاء التحدي · الكود: {code}"},
                save=False, idem_key=idem_key)
        return True

    if path == "/api/challenge/accept":
        _prune_challenges(users, now_ts)
        code = str(body.get("code") or "").strip().upper()
        from_raw = str(body.get("from") or "").strip()
        from_uid, _ = find_user_by_id_or_username(users, from_raw) if from_raw else ("", None)
        with CHALLENGE_LOCK:
            ch = CHALLENGES.get(code) if code else None
            if not ch and from_uid:
                ch = next((v for v in CHALLENGES.values()
                           if str(v.get("from")) == str(from_uid)
                           and not v.get("accepted_by")), None)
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
            ch["accepted_by"] = uid
        with user_lock(uid):
            if _safe_int(u.get("balance")) < amt:
                with CHALLENGE_LOCK:
                    if ch.get("accepted_by") == uid:
                        ch["accepted_by"] = ""
                h.fail(u, "insufficient_balance")
                return True
            u["balance"] = _safe_int(u.get("balance")) - amt
            log_move(u, -amt, "قبول تحدي")
            if not save_user(u, users):
                u["balance"] = _safe_int(u.get("balance")) + amt
                with CHALLENGE_LOCK:
                    if ch.get("accepted_by") == uid:
                        ch["accepted_by"] = ""
                h.fail(u, "save_failed")
                return True
        h.reply(u, users, {"message": "تم قبول التحدي ✅"},
                save=False, idem_key=idem_key)
        return True

    if path == "/api/challenge/settle":
        _prune_challenges(users, now_ts)
        amt = None
        with CHALLENGE_LOCK:
            for k, v in list(CHALLENGES.items()):
                if uid in (str(v.get("from")), str(v.get("accepted_by"))) \
                        and v.get("accepted_by"):
                    settled = [str(x) for x in (v.get("settled_by") or [])]
                    if uid not in settled:
                        settled.append(uid)
                        v["settled_by"] = settled
                        amt = _safe_int(v.get("amount"), 50)
                        if len(settled) >= 2:
                            CHALLENGES.pop(k, None)
                        break
        if amt is None:
            h.fail(u, "not_ready")
            return True
        with user_lock(uid):
            got = _add_balance_direct(u, amt, "تسوية تحدي")
        h.reply(u, users, {"reward": got,
                           "message": f"⚔️ +{got} نتيجة التحدي"},
                idem_key=idem_key)
        return True

    if path == "/api/duo/create":
        partner_raw = str(body.get("partner_id") or "").strip()
        partner_id, _ = find_user_by_id_or_username(users, partner_raw)
        partner_id = str(partner_id or "")
        if not partner_id or partner_id == uid:
            h.fail(u, "invalid_partner_id")
            return True
        key = duo_key(uid, partner_id)
        with duo_pair_lock(key):
            existing = load_duo_chests().get(key)
            if existing and existing.get("status") in ("pending", "active", "ready") \
                    and now_ts <= _safe_int(existing.get("expires_at")):
                h.reply(u, users, _duo_payload(uid, existing),
                        save=False, idem_key=idem_key)
                return True
            ch = {
                "id": f"duo_{key}_{now_ts}", "a_id": uid, "b_id": partner_id,
                "status": "pending", "created_at": now_ts,
                "expires_at": now_ts + DUO_CHEST_TTL_SEC,
                "target_taps": DUO_CHEST_TARGET_TAPS,
                "target_trades": DUO_CHEST_TARGET_TRADES,
                "reward_pts": DUO_CHEST_REWARD_PTS,
                "a_taps": 0, "a_trades": 0, "b_taps": 0, "b_trades": 0,
                "claimed_by": [],
            }
            save_duo_chest(key, ch)
        audit(uid, "duo_create", {"partner_id": partner_id, "chest_id": ch["id"]})
        tg_send(partner_id,
                f"🎁 دعاك {display_user(u, uid)} لفتح صندوق الثنائي في DiGa Coin!")
        h.reply(u, users, _duo_payload(uid, ch), save=False, idem_key=idem_key)
        return True

    if path == "/api/duo/accept":
        chest_id = str(body.get("chest_id") or "").strip()
        key, target = _find_duo(uid, chest_id)
        if not target:
            h.fail(u, "duo_not_found")
            return True
        with duo_pair_lock(key):
            target = load_duo_chests().get(key) or target
            if uid != str(target.get("b_id")):
                h.fail(u, "only_partner_can_accept")
                return True
            if target.get("status") != "pending":
                h.reply(u, users, _duo_payload(uid, target),
                        save=False, idem_key=idem_key)
                return True
            if now_ts > _safe_int(target.get("expires_at")):
                target["status"] = "expired"
                save_duo_chest(key, target, sync=False)
                h.fail(u, "duo_expired")
                return True
            target["status"] = "active"
            save_duo_chest(key, target)
            snap = dict(target)
        audit(uid, "duo_accept", {"chest_id": snap["id"]})
        h.reply(u, users, _duo_payload(uid, snap), save=False, idem_key=idem_key)
        return True

    if path == "/api/duo/claim":
        chest_id = str(body.get("chest_id") or "").strip()
        key, target = _find_duo(uid, chest_id)
        if not target:
            h.fail(u, "duo_not_found")
            return True
        got = 0
        with duo_pair_lock(key):
            target = load_duo_chests().get(key) or target
            if uid not in (str(target.get("a_id")), str(target.get("b_id"))):
                h.fail(u, "not_member")
                return True
            if now_ts > _safe_int(target.get("expires_at")) \
                    and target.get("status") == "ready":
                target["status"] = "expired"
                save_duo_chest(key, target, sync=False)
                h.fail(u, "duo_expired")
                return True
            if target.get("status") not in ("ready", "claimed"):
                h.fail(u, "duo_not_ready")
                return True
            claimed = [str(x) for x in (target.get("claimed_by") or [])]
            if uid in claimed:
                h.reply(u, users,
                        {"already_claimed": True, **_duo_payload(uid, target)},
                        save=False, idem_key=idem_key)
                return True
            reward = _safe_int(target.get("reward_pts"), DUO_CHEST_REWARD_PTS)
            prev_status = target.get("status")
            claimed.append(uid)
            target["claimed_by"] = claimed
            if len(claimed) >= 2:
                target["status"] = "claimed"
            save_duo_chest(key, target)
            with user_lock(uid):
                prev_bal = _safe_int(u.get("balance"))
                prev_ledger = copy.deepcopy(u.get("ledger") or [])
                got = _add_balance_direct(
                    u, reward, f"صندوق الثنائي ({target['id']})")
                if not save_user(u, users):
                    u["balance"] = prev_bal
                    u["ledger"] = prev_ledger
                    target["claimed_by"] = [x for x in claimed if x != uid]
                    target["status"] = prev_status
                    save_duo_chest(key, target)
                    h.fail(u, "save_failed")
                    return True
            snap = dict(target)
        audit(uid, "duo_claim", {"chest_id": snap["id"], "reward": got})
        h.reply(u, users,
                {"reward": got, "message": f"+{got} صندوق الثنائي 🎉",
                 **_duo_payload(uid, snap)},
                save=False, idem_key=idem_key)
        return True

    if path == "/api/trade/state":
        asset = str(body.get("asset") or "EURUSD")
        if asset not in ASSETS:
            asset = next(iter(ASSETS))
        tf = _safe_int(body.get("tf"), 15)
        with user_lock(uid):
            lo = u.get("limitOrder")
            if isinstance(lo, dict) and lo.get("asset") in ASSETS \
                    and lo.get("direction") in ("up", "down") \
                    and _safe_int(lo.get("duration")) in PAYOUT_BY_DURATION:
                price = _safe_float(market_tick(lo["asset"]).get("price"))
                target_p = _safe_float(lo.get("target"))
                amt = _safe_int(lo.get("amount"))
                hit = price >= target_p if lo.get("above") else price <= target_p
                if hit and TRADE_MIN <= amt <= TRADE_MAX \
                        and _safe_int(u.get("balance")) >= amt \
                        and len(u.get("pendingTrades") or []) < MAX_OPEN_TRADES:
                    dur = _safe_int(lo.get("duration"), 30)
                    u["balance"] = _safe_int(u.get("balance")) - amt
                    log_move(u, -amt, "أمر معلق")
                    u["limitOrder"] = None
                    u["pendingTrades"] = list(u.get("pendingTrades") or []) + [{
                        "id": uuid.uuid4().hex, "asset": lo["asset"],
                        "direction": lo["direction"], "amount": amt,
                        "entryPrice": price, "openedAt": now_ts,
                        "expiresAt": now_ts + dur, "duration": dur,
                        "payoutRate": PAYOUT_BY_DURATION[dur],
                    }]
                    save_user(u, users, sync=False)
            pending = list(u.get("pendingTrades") or [])
            history = list(u.get("tradeHistory") or [])[:10]
            balance = _safe_int(u.get("balance"))
            public_user = _public_user(u)
        won, lost = _safe_int(u.get("tradesWon")), _safe_int(u.get("tradesLost"))
        h.send_json(200, {
            "ok": True, "serverTime": now_ts,
            "assets": trade_state_payload(asset, tf),
            "payouts": PAYOUT_BY_DURATION, "maxOpen": MAX_OPEN_TRADES,
            "pendingTrades": pending, "tradeHistory": history,
            "topTrades": top_trades(users, uid),
            "stats": {"won": won, "lost": lost,
                      "winRate": round(won * 100 / (won + lost)) if (won + lost) else 0},
            "user": public_user, "balance": balance,
        })
        return True

    if path == "/api/trade/open":
        asset = str(body.get("asset") or "EURUSD")
        direction = str(body.get("direction") or "")
        amount = _safe_int(body.get("amount"), 0)
        duration = _safe_int(body.get("duration"), 30)
        tf = _safe_int(body.get("tf"), 15)
        with user_lock(uid):
            bal = _safe_int(u.get("balance"))
            if len(u.get("pendingTrades") or []) >= MAX_OPEN_TRADES:
                h.fail(u, "max_trades_open")
                return True
            if asset not in ASSETS or direction not in ("up", "down") \
                    or duration not in PAYOUT_BY_DURATION \
                    or amount < TRADE_MIN or amount > TRADE_MAX or bal < amount:
                h.fail(u, "invalid_trade")
                return True
            price = _safe_float(market_tick(asset).get("price"))
            u["balance"] = bal - amount
            log_move(u, -amount, "فتح صفقة")
            boost_bonus = 0.05 if u.pop("tradeBoost", False) else 0.0
            vip_bonus = 0.02 if bal >= 25000 else (0.01 if bal >= 10000 else 0.0)
            tr = {
                "id": uuid.uuid4().hex, "asset": asset, "direction": direction,
                "amount": amount, "duration": duration,
                "payoutRate": min(1.25, PAYOUT_BY_DURATION[duration]
                                  + boost_bonus + vip_bonus),
                "entryPrice": price, "openedAt": now_ts,
                "expiresAt": now_ts + duration,
            }
            u["pendingTrades"] = list(u.get("pendingTrades") or []) + [tr]
            pending = list(u["pendingTrades"])
        duo_track_progress(uid, trades_inc=1)
        h.reply(u, users, {"message": "تم فتح الصفقة",
                           "pendingTrades": pending,
                           "assets": trade_state_payload(asset, tf)},
                idem_key=idem_key)
        return True

    if path == "/api/trade/settle":
        asset = str(body.get("asset") or "EURUSD")
        if asset not in ASSETS:
            asset = next(iter(ASSETS))
        tf = _safe_int(body.get("tf"), 15)
        with user_lock(uid):
            open_trades = [t for t in (u.get("pendingTrades") or [])
                           if isinstance(t, dict)]
            now = time.time()
            expired = [t for t in open_trades
                       if now >= _safe_float(t.get("expiresAt"))]
            still = [t for t in open_trades
                     if now < _safe_float(t.get("expiresAt"))]
            if not expired:
                payload = {"ok": False, "error": "not_expired",
                           "pendingTrades": still,
                           "assets": trade_state_payload(asset, tf),
                           "user": _public_user(u),
                           "balance": _safe_int(u.get("balance"))}
                h.send_json(200, payload)
                return True
            results = []
            for tr in expired:
                tr_asset = tr.get("asset") if tr.get("asset") in ASSETS else asset
                exit_price = _safe_float(market_tick(tr_asset).get("price"))
                entry = _safe_float(tr.get("entryPrice"))
                rate = min(1.25, max(0.0, _safe_float(tr.get("payoutRate"), 0.8)))
                amt = max(0, _safe_int(tr.get("amount")))
                if exit_price == entry:
                    result, payout, reason = "draw", amt, "تعادل سعري"
                elif (exit_price > entry) == (tr.get("direction") == "up"):
                    result, reason = "win", "إغلاق في الاتجاه الصحيح"
                    payout = int(amt * (1 + rate))
                    u["tradesWon"] = _safe_int(u.get("tradesWon")) + 1
                else:
                    result, payout, reason = "lose", 0, "إغلاق عكس الاتجاه"
                    u["tradesLost"] = _safe_int(u.get("tradesLost")) + 1
                    if _safe_int(u.get("tradesWon")) + _safe_int(u.get("tradesLost")) <= 3:
                        payout, result, reason = amt, "protected", "حماية أول 3 صفقات"
                if payout > 0:
                    u["balance"] = _safe_int(u.get("balance")) + payout
                    log_move(u, payout, "تسوية صفقة")
                closed_item = {**tr, "exitPrice": exit_price, "result": result,
                               "reason": reason, "payout": payout,
                               "closedAt": now_ts}
                results.append(closed_item)
                if result == "win":
                    profit = max(0, payout - amt)
                    pay_referrer(u, users, profit)
                    u["lastWinProfit"] = profit
                    u["lastWinAt"] = now_ts
                    record_win_feed(uid, u.get("name"), closed_item)
            u["pendingTrades"] = still
            u["tradeHistory"] = (results + list(u.get("tradeHistory") or []))[:20]
            net = sum(_safe_int(r.get("payout")) - _safe_int(r.get("amount"))
                      for r in results)
            if u.get("winsDate") != today_str():
                u["winsDate"] = today_str()
                u["winsToday"] = 0
            u["winsToday"] = _safe_int(u.get("winsToday")) + \
                len([r for r in results if r["result"] == "win"])
            u["weekTradeProfit"] = _safe_int(u.get("weekTradeProfit")) + net
            payload = {
                "message": ("ربحت +" if net > 0 else "النتيجة ") + str(net) + " نقطة",
                "tradeResults": results, "pendingTrades": still,
                "assets": trade_state_payload(asset, tf),
            }
        h.reply(u, users, payload, idem_key=idem_key)
        return True

    if path == "/api/trade/close-early":
        trade_id = str(body.get("trade_id") or body.get("id") or "")
        with user_lock(uid):
            pend = [t for t in (u.get("pendingTrades") or [])
                    if isinstance(t, dict)]
            if not pend:
                h.fail(u, "no_trade")
                return True
            idx = next((i for i, t in enumerate(pend)
                        if str(t.get("id")) == trade_id), 0)
            tr = pend.pop(idx)
            now = time.time()
            if now >= _safe_float(tr.get("expiresAt")):
                pend.insert(idx, tr)
                h.fail(u, "already_expired")
                return True
            tr_asset = tr.get("asset") if tr.get("asset") in ASSETS else next(iter(ASSETS))
            price = _safe_float(market_tick(tr_asset).get("price"))
            entry = _safe_float(tr.get("entryPrice"))
            winning = price != entry and \
                (price > entry) == (tr.get("direction") == "up")
            total = max(1, _safe_int(tr.get("expiresAt"))
                        - _safe_int(tr.get("openedAt")))
            left = max(0.0, _safe_float(tr.get("expiresAt")) - now)
            frac = min(1.0, max(0.0, 1.0 - left / total))
            amt = max(0, _safe_int(tr.get("amount")))
            rate = min(1.25, max(0.0, _safe_float(tr.get("payoutRate"), 0.8)))
            payout = max(0, int(amt * (1 + rate * frac)) if winning
                         else int(amt * (1 - frac) * 0.5))
            if payout > 0:
                u["balance"] = _safe_int(u.get("balance")) + payout
                log_move(u, payout, "إغلاق مبكر")
            u["pendingTrades"] = pend
            result = "win" if winning else "lose"
            u["tradesWon" if winning else "tradesLost"] = \
                _safe_int(u.get("tradesWon" if winning else "tradesLost")) + 1
            u["weekTradeProfit"] = _safe_int(u.get("weekTradeProfit")) + (payout - amt)
            closed_item = {**tr, "exitPrice": price, "result": result,
                           "payout": payout, "closedAt": now_ts}
            u["tradeHistory"] = ([closed_item]
                                 + list(u.get("tradeHistory") or []))[:20]
            if winning:
                profit = max(0, payout - amt)
                if profit > 0:
                    pay_referrer(u, users, profit)
                    u["lastWinProfit"] = profit
                    u["lastWinAt"] = now_ts
                record_win_feed(uid, u.get("name"), closed_item)
                if u.get("winsDate") != today_str():
                    u["winsDate"] = today_str()
                    u["winsToday"] = 0
                u["winsToday"] = _safe_int(u.get("winsToday")) + 1
            payload = {"message": f"إغلاق مبكر: +{payout}", "payout": payout,
                       "pendingTrades": list(pend)}
        h.reply(u, users, payload, idem_key=idem_key)
        return True

    if path == "/api/trade-mission/claim":
        if not _can_earn_more(u):
            h.fail(u, "daily_cap_reached")
            return True
        with user_lock(uid):
            if u.get("winsDate") != today_str() \
                    or _safe_int(u.get("winsToday")) < 3 \
                    or u.get("tradeMissionDate") == today_str():
                h.fail(u, "not_ready")
                return True
            u["tradeMissionDate"] = today_str()
            got = earn(u, 50, "مهمة تداول")
        h.reply(u, users, {"reward": got, "message": f"+{got} مهمة تداول ✅"},
                idem_key=idem_key)
        return True

    if path == "/api/price-alert":
        asset = str(body.get("asset") or "")
        target = _safe_float(body.get("target"), 0.0)
        if asset not in ASSETS or target <= 0:
            h.fail(u, "invalid_alert")
            return True
        with user_lock(uid):
            u["priceAlert"] = {
                "asset": asset, "target": target,
                "above": target >= _safe_float(market_tick(asset).get("price")),
            }
        h.reply(u, users,
                {"message": "🔔 تم ضبط التنبيه لـ " + ASSETS[asset]["name"]},
                idem_key=idem_key)
        return True

    if path == "/api/trade/limit":
        asset = str(body.get("asset") or "")
        direction = str(body.get("direction") or "")
        amount = _safe_int(body.get("amount"), 0)
        target = _safe_float(body.get("target"), 0.0)
        duration = _safe_int(body.get("duration"), 30)
        if asset not in ASSETS or direction not in ("up", "down") \
                or amount < TRADE_MIN or amount > TRADE_MAX or target <= 0 \
                or duration not in PAYOUT_BY_DURATION:
            h.fail(u, "invalid_limit")
            return True
        with user_lock(uid):
            u["limitOrder"] = {
                "asset": asset, "direction": direction, "amount": amount,
                "target": target, "duration": duration,
                "above": target >= _safe_float(market_tick(asset).get("price")),
            }
        h.reply(u, users, {"message": "📌 تم حفظ الأمر المعلق"},
                idem_key=idem_key)
        return True

    if path == "/api/gift":
        to_raw = str(body.get("to") or "").strip()
        amount = _safe_int(body.get("amount"), 0)
        to_uid, target = find_user_by_id_or_username(users, to_raw)
        to_uid = str(to_uid or "")
        if not target or not to_uid or to_uid == uid \
                or amount < 10 or amount > GIFT_MAX:
            h.fail(u, "invalid_gift")
            return True
        first_id, second_id = sorted([uid, to_uid])
        err = ""
        with user_lock(first_id):
            with user_lock(second_id):
                if _safe_int(u.get("balance")) < amount:
                    err = "invalid_gift"
                else:
                    snapshot = {
                        "u_bal": _safe_int(u.get("balance")),
                        "t_bal": _safe_int(target.get("balance")),
                        "u_ledger": copy.deepcopy(u.get("ledger") or []),
                        "t_ledger": copy.deepcopy(target.get("ledger") or []),
                    }
                    u["balance"] = snapshot["u_bal"] - amount
                    target["balance"] = snapshot["t_bal"] + amount
                    log_move(u, -amount, f"هدية إلى {display_user(target, to_uid)}")
                    log_move(target, amount, f"هدية من {display_user(u, uid)}")
                    if not save_user(target, users) or not save_user(u, users):
                        u["balance"], u["ledger"] = snapshot["u_bal"], snapshot["u_ledger"]
                        target["balance"], target["ledger"] = \
                            snapshot["t_bal"], snapshot["t_ledger"]
                        save_user(target, users, sync=False)
                        save_user(u, users, sync=False)
                        err = "gift_save_failed"
        if err:
            h.fail(u, err)
            return True
        audit(uid, "gift", {"to": to_uid,
                            "to_username": target.get("username"),
                            "amount": amount})
        tg_send(to_uid, f"🎁 وصلتك هدية {amount} نقطة من {display_user(u, uid)}")
        h.reply(u, users,
                {"message": f"🎁 تم إرسال الهدية إلى {display_user(target, to_uid)}"},
                save=False, idem_key=idem_key)
        return True

    if path == "/api/copy-info":
        ranked = sorted(
            (x for x in users.values() if isinstance(x, dict)),
            key=lambda x: _safe_int(x.get("tradesWon")), reverse=True)
        top = ranked[0] if ranked else {}
        h.reply(u, users, {
            "copyName": display_user(top, str(top.get("user_id") or "")),
            "copyTrades": list(top.get("tradeHistory") or [])[:5],
        }, save=False)
        return True

    if path == "/api/tournament/claim":
        if not _can_earn_more(u):
            h.fail(u, "daily_cap_reached")
            return True
        wk = week_key()
        with user_lock(uid):
            if u.get("tournamentWeek") == wk:
                h.fail(u, "already")
                return True
            ranked = sorted(
                (x for x in users.values() if isinstance(x, dict)),
                key=lambda x: _safe_int(x.get("weekTradeProfit")),
                reverse=True)
            ids = [str(x.get("user_id")) for x in ranked]
            pos = ids.index(uid) if uid in ids else 99
            prize = [500, 300, 150][pos] if pos < 3 else 0
            if not prize or _safe_int(u.get("weekTradeProfit")) <= 0:
                h.fail(u, "not_ready")
                return True
            u["tournamentWeek"] = wk
            got = earn(u, prize, "بطولة أسبوعية")
        h.reply(u, users, {"message": f"🏆 مركز {pos + 1} +{got}"},
                idem_key=idem_key)
        return True

    if path == "/api/trade/boost":
        if u.get("tradeBoost"):
            h.fail(u, "already")
            return True
        if not ad_ok(u, body, uid, "trade_boost"):
            h.fail(u, "ad_not_verified")
            return True
        with user_lock(uid):
            count_ad(u)
            u["tradeBoost"] = True
        h.reply(u, users, {"message": "⚡ عائد +5% في صفقتك القادمة"},
                idem_key=idem_key)
        return True

    if path == "/api/trade/double-win":
        if not _can_earn_more(u):
            h.fail(u, "daily_cap_reached")
            return True
        if u.get("doubleDate") == today_str():
            h.fail(u, "already")
            return True
        if _safe_int(u.get("lastWinProfit")) <= 0 \
                or now_ts - _safe_int(u.get("lastWinAt")) > 3600:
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
            u["doubleDate"] = today_str()
            u["lastWinProfit"] = 0
            got = earn(u, min(profit, 50), "مضاعفة ربح")
        h.reply(u, users, {"message": f"×2 +{got} نقطة 🎉"},
                idem_key=idem_key)
        return True

    return False
