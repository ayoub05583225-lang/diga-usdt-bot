import time
import uuid

from config import (
    ASSETS,
    CHALLENGE_LOCK,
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
from db import duo_key, duo_serialize, duo_track_progress, load_duo_chests, save_duo_chest, save_user, user_lock
from services import (
    CHALLENGES,
    audit,
    display_user,
    earn,
    find_user_by_id_or_username,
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


def handle_trade_post(h, path, body, tg, users, u, idem_key=""):
    uid = str(tg["id"])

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
            CHALLENGES[code] = {
                "from": uid,
                "to": str(to_uid or ""),
                "amount": amount,
                "accepted_by": "",
                "created_at": int(time.time()),
            }
        h.reply(u, users, {"code": code, "message": f"تم إنشاء التحدي · الكود: {code}"}, save=False)
        return True

    if path == "/api/challenge/accept":
        code = str(body.get("code") or "").strip().upper()
        from_raw = str(body.get("from") or "").strip()
        from_uid, _ = find_user_by_id_or_username(users, from_raw) if from_raw else ("", None)
        with CHALLENGE_LOCK:
            ch = CHALLENGES.get(code) if code else None
            if not ch and from_uid:
                ch = next((v for v in CHALLENGES.values() if str(v.get("from")) == str(from_uid) and not v.get("accepted_by")), None)
            if not ch or str(ch.get("from")) == uid:
                h.fail(u, "challenge_not_found")
                return True
            if ch.get("to") and str(ch.get("to")) != uid:
                h.fail(u, "forbidden")
                return True
            ch["accepted_by"] = uid
        h.reply(u, users, {"message": "تم قبول التحدي ✅"}, save=False)
        return True

    if path == "/api/challenge/settle":
        with CHALLENGE_LOCK:
            ch_key = next(
                (k for k, v in CHALLENGES.items() if uid in (str(v.get("from")), str(v.get("accepted_by"))) and v.get("accepted_by")),
                None,
            )
            if not ch_key:
                h.fail(u, "not_ready")
                return True
            data = CHALLENGES.pop(ch_key)
        got = earn(u, min(100, int(data.get("amount") or 50) // 2), "نتيجة تحدي")
        h.reply(u, users, {"reward": got, "message": f"⚔️ +{got} نتيجة التحدي"})
        return True

    if path == "/api/duo/create":
        partner_raw = str(body.get("partner_id") or "").strip()
        partner_id, _ = find_user_by_id_or_username(users, partner_raw)
        partner_id = str(partner_id or "")
        if not partner_id or partner_id == uid:
            h.fail(u, "invalid_partner_id")
            return True
        now = int(time.time())
        key = duo_key(uid, partner_id)
        with DUO_LOCK:
            chests = load_duo_chests()
            existing = chests.get(key)
            if existing and existing.get("status") in ("pending", "active", "ready") and now <= int(existing.get("expires_at") or 0):
                h.reply(u, users, duo_serialize(uid, existing), save=False)
                return True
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
            save_duo_chest(key, ch)
        audit(uid, "duo_create", {"partner_id": partner_id, "chest_id": ch["id"]})
        h.reply(u, users, duo_serialize(uid, ch), save=False)
        return True

    if path == "/api/duo/accept":
        chest_id = str(body.get("chest_id") or "").strip()
        now = int(time.time())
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
            if now > int(target.get("expires_at") or 0):
                target["status"] = "expired"
                save_duo_chest(target_key, target)
                h.fail(u, "duo_expired")
                return True
            target["status"] = "active"
            save_duo_chest(target_key, target)
            snap = dict(target)
        audit(uid, "duo_accept", {"chest_id": snap["id"]})
        h.reply(u, users, duo_serialize(uid, snap), save=False)
        return True

    if path == "/api/duo/claim":
        chest_id = str(body.get("chest_id") or "").strip()
        now = int(time.time())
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
            if now > int(target.get("expires_at") or 0):
                target["status"] = "expired"
                save_duo_chest(target_key, target)
                h.fail(u, "duo_expired")
                return True
            if target.get("status") != "ready":
                h.fail(u, "duo_not_ready")
                return True
            claimed = [str(x) for x in (target.get("claimed_by") or [])]
            if uid in claimed:
                h.reply(u, users, {"already_claimed": True, **duo_serialize(uid, target)}, save=False, idem_key=idem_key)
                return True
            claimed.append(uid)
            reward = int(target.get("reward_pts") or DUO_CHEST_REWARD_PTS)
            got = earn(u, reward, f"صندوق الثنائي ({target['id']})")
            target["claimed_by"] = claimed
            if len(claimed) >= 2:
                target["status"] = "claimed"
            save_duo_chest(target_key, target)
            snap = dict(target)
        audit(uid, "duo_claim", {"chest_id": snap["id"], "reward": got})
        h.reply(u, users, {"reward": got, "message": f"+{got} صندوق الثنائي 🎉", **duo_serialize(uid, snap)}, save=True, idem_key=idem_key)
        return True

    if path == "/api/trade/state":
        lo = u.get("limitOrder")
        if lo and lo.get("asset") in ASSETS and int(lo.get("duration") or 0) in PAYOUT_BY_DURATION:
            price = market_tick(lo["asset"])["price"]
            hit = price >= lo["target"] if lo.get("above") else price <= lo["target"]
            if hit and int(u.get("balance") or 0) >= int(lo["amount"]) and len(u.get("pendingTrades") or []) < MAX_OPEN_TRADES:
                u["balance"] = int(u.get("balance") or 0) - int(lo["amount"])
                log_move(u, -int(lo["amount"]), "أمر معلق")
                u["limitOrder"] = None
                now_ts = int(time.time())
                u.setdefault("pendingTrades", []).append({
                    "id": uuid.uuid4().hex,
                    "asset": lo["asset"],
                    "direction": lo["direction"],
                    "amount": int(lo["amount"]),
                    "entryPrice": price,
                    "openedAt": now_ts,
                    "expiresAt": now_ts + int(lo["duration"]),
                    "duration": int(lo["duration"]),
                    "payoutRate": PAYOUT_BY_DURATION[int(lo["duration"])],
                })
                save_user(u, users)
        won = int(u.get("tradesWon") or 0)
        lost = int(u.get("tradesLost") or 0)
        h.send_json(200, {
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
        return True

    if path == "/api/trade/open":
        asset = str(body.get("asset") or "EURUSD")
        direction = str(body.get("direction") or "")
        try:
            amount = int(body.get("amount") or 0)
            duration = int(body.get("duration") or 30)
        except Exception:
            amount, duration = 0, 30
        if len(u.get("pendingTrades") or []) >= MAX_OPEN_TRADES:
            h.fail(u, "max_trades_open")
            return True
        if asset not in ASSETS or direction not in ("up", "down") or duration not in PAYOUT_BY_DURATION or amount < TRADE_MIN or amount > TRADE_MAX or int(u.get("balance") or 0) < amount:
            h.fail(u, "invalid_trade")
            return True
        price = market_tick(asset)["price"]
        now_ts = int(time.time())
        pre_bal = int(u["balance"])
        u["balance"] = pre_bal - amount
        log_move(u, -amount, "فتح صفقة")
        boost_bonus = 0.05 if u.pop("tradeBoost", False) else 0.0
        vip_bonus = 0.02 if pre_bal >= 25000 else (0.01 if pre_bal >= 10000 else 0.0)
        tr = {
            "id": uuid.uuid4().hex[:8],
            "asset": asset,
            "direction": direction,
            "amount": amount,
            "duration": duration,
            "payoutRate": PAYOUT_BY_DURATION[duration] + boost_bonus + vip_bonus,
            "entryPrice": price,
            "openedAt": now_ts,
            "expiresAt": now_ts + duration,
        }
        u["pendingTrades"] = (u.get("pendingTrades") or []) + [tr]
        duo_track_progress(uid, trades_inc=1)
        h.reply(u, users, {"message": "تم فتح الصفقة", "pendingTrades": u["pendingTrades"], "assets": trade_state_payload(asset)}, idem_key=idem_key)
        return True

    if path == "/api/trade/settle":
        open_trades = list(u.get("pendingTrades") or [])
        now = time.time()
        expired = [t for t in open_trades if now >= float(t.get("expiresAt") or 0)]
        still = [t for t in open_trades if now < float(t.get("expiresAt") or 0)]
        if not expired:
            h.send_json(200, {
                "ok": False,
                "error": "not_expired",
                "pendingTrades": still,
                "assets": trade_state_payload(body.get("asset") or "EURUSD", body.get("tf") or 15),
                "user": u,
                "balance": int(u.get("balance") or 0),
            })
            return True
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
            u["balance"] = int(u.get("balance") or 0) + payout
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
        h.reply(u, users, {
            "message": ("ربحت +" if net > 0 else "النتيجة ") + str(net) + " نقطة",
            "tradeResults": results,
            "pendingTrades": still,
            "assets": trade_state_payload(body.get("asset") or "EURUSD", body.get("tf") or 15),
        })
        return True

    if path == "/api/trade/close-early":
        pend = list(u.get("pendingTrades") or [])
        if not pend:
            h.fail(u, "no_trade")
            return True
        tr = pend.pop(0)
        price = market_tick(tr["asset"])["price"]
        winning = (price > tr["entryPrice"]) == (tr["direction"] == "up") and price != tr["entryPrice"]
        total = max(1, int(tr["expiresAt"]) - int(tr.get("openedAt") or (int(tr["expiresAt"]) - 30)))
        left = max(0.0, float(tr["expiresAt"]) - time.time())
        frac = 1.0 - left / total
        amt = max(0, int(tr.get("amount") or 0))
        payout = max(0, int(amt * (1 + float(tr.get("payoutRate") or 0.8) * frac)) if winning else int(amt * (1 - frac) * 0.5))
        u["balance"] = int(u.get("balance") or 0) + payout
        log_move(u, payout, "إغلاق مبكر")
        u["pendingTrades"] = pend
        if winning:
            u["tradesWon"] = int(u.get("tradesWon") or 0) + 1
        else:
            u["tradesLost"] = int(u.get("tradesLost") or 0) + 1
        u["weekTradeProfit"] = int(u.get("weekTradeProfit") or 0) + (payout - amt)
        h.reply(u, users, {"message": f"إغلاق مبكر: +{payout}", "payout": payout})
        return True

    if path == "/api/trade-mission/claim":
        if u.get("winsDate") != today_str() or int(u.get("winsToday") or 0) < 3 or u.get("tradeMissionDate") == today_str():
            h.fail(u, "not_ready")
            return True
        u["tradeMissionDate"] = today_str()
        got = earn(u, 50, "مهمة تداول")
        h.reply(u, users, {"reward": got, "message": f"+{got} مهمة تداول ✅"})
        return True

    if path == "/api/price-alert":
        asset = str(body.get("asset") or "")
        try:
            target = float(body.get("target") or 0)
        except Exception:
            target = 0
        if asset not in ASSETS or target <= 0:
            h.fail(u, "invalid_alert")
            return True
        u["priceAlert"] = {"asset": asset, "target": target, "above": target >= market_tick(asset)["price"]}
        h.reply(u, users, {"message": "🔔 تم ضبط التنبيه لـ " + ASSETS[asset]["name"]})
        return True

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
            h.fail(u, "invalid_limit")
            return True
        u["limitOrder"] = {
            "asset": asset,
            "direction": direction,
            "amount": amount,
            "target": target,
            "duration": duration,
            "above": target >= market_tick(asset)["price"],
        }
        h.reply(u, users, {"message": "📌 تم حفظ الأمر المعلق"})
        return True

    if path == "/api/gift":
        to_raw = str(body.get("to") or "").strip()
        try:
            amount = int(body.get("amount") or 0)
        except Exception:
            amount = 0
        to_uid, target = find_user_by_id_or_username(users, to_raw)
        to_uid = str(to_uid or "")
        if not target or not to_uid or to_uid == uid or amount < 10 or int(u.get("balance") or 0) < amount:
            h.fail(u, "invalid_gift")
            return True
        first_id, second_id = sorted([uid, to_uid])
        with user_lock(first_id):
            with user_lock(second_id):
                prev_sender_bal = int(u.get("balance") or 0)
                prev_target_bal = int(target.get("balance") or 0)
                if prev_sender_bal < amount:
                    h.fail(u, "invalid_gift")
                    return True
                u["balance"] = prev_sender_bal - amount
                target["balance"] = prev_target_bal + amount
                log_move(u, -amount, f"هدية إلى {display_user(target, to_uid)}")
                log_move(target, amount, f"هدية من {display_user(u, uid)}")
                if not save_user(target, users):
                    u["balance"] = prev_sender_bal
                    target["balance"] = prev_target_bal
                    if u.get("ledger"):
                        u["ledger"].pop(0)
                    if target.get("ledger"):
                        target["ledger"].pop(0)
                    h.fail(u, "gift_save_failed")
                    return True
        audit(uid, "gift", {"to": to_uid, "to_username": target.get("username"), "amount": amount})
        tg_send(to_uid, f"🎁 وصلتك هدية {amount} نقطة من {display_user(u, uid)}")
        h.reply(u, users, {"message": f"🎁 تم إرسال الهدية إلى {display_user(target, to_uid)}"}, idem_key=idem_key)
        return True

    if path == "/api/copy-info":
        ranked = sorted(users.values(), key=lambda x: int(x.get("tradesWon") or 0), reverse=True)
        top = ranked[0] if ranked else {}
        hist = (top.get("tradeHistory") or [])[:5]
        h.reply(u, users, {"copyName": top.get("name") or "المتصدر", "copyTrades": hist}, save=False)
        return True

    if path == "/api/tournament/claim":
        wk = week_key()
        if u.get("tournamentWeek") == wk:
            h.fail(u, "already")
            return True
        ranked = sorted(users.values(), key=lambda x: int(x.get("balance") or 0) - int(x.get("weekStartBalance") or 0), reverse=True)
        ids = [str(x.get("user_id")) for x in ranked]
        pos = ids.index(uid) if uid in ids else 99
        prize = [500, 300, 150][pos] if pos < 3 else 0
        if not prize:
            h.fail(u, "not_ready")
            return True
        u["tournamentWeek"] = wk
        got = earn(u, prize, "بطولة أسبوعية")
        h.reply(u, users, {"message": f"🏆 مركز {pos + 1} +{got}"})
        return True

    if path == "/api/trade/boost":
        if not ad_ok(u, body, uid, "trade_boost"):
            h.fail(u, "ad_not_verified")
            return True
        count_ad(u)
        u["tradeBoost"] = True
        h.reply(u, users, {"message": "⚡ عائد +5% في صفقتك القادمة"})
        return True

    if path == "/api/trade/double-win":
        if u.get("doubleDate") == today_str():
            h.fail(u, "already")
            return True
        profit = int(u.get("lastWinProfit") or 0)
        if profit <= 0 or int(time.time()) - int(u.get("lastWinAt") or 0) > 3600:
            h.fail(u, "not_ready")
            return True
        if not ad_ok(u, body, uid, "double_win"):
            h.fail(u, "ad_not_verified")
            return True
        count_ad(u)
        bonus = min(profit, 50)
        u["doubleDate"] = today_str()
        u["lastWinProfit"] = 0
        got = earn(u, bonus, "مضاعفة ربح")
        h.reply(u, users, {"message": f"×2 +{got} نقطة 🎉"})
        return True

    return False
