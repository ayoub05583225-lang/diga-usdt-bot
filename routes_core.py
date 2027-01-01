import copy
import json
import re
import time
import urllib.request
import uuid

import config
from config import (
    ACHIEVEMENTS_DEF, ADSGRAM_BLOCK_ID, BOT_TOKEN, BOT_USERNAME, CHANNEL2,
    CHANNEL_USERNAME, DAILY_AD_LIMIT, DAILY_BOX_TAPS, DAILY_EARN_CAP,
    DZD_PER_USDT, FAST_WITHDRAW_FEE_RATE, GAME_TOPUP_PACKAGES,
    MIN_ADS_FOR_WITHDRAW, MIN_WITHDRAW, POINTS_PER_USDT, THEMES,
    WHEEL_MILESTONE_REWARD, rng,
)
from db import duo_track_progress, load_settings, load_withdraws, save_user, save_withdraw, user_lock
from services import (
    achievements, ad_ok, admin_stats, badges_info, box_info, challenge_info,
    channel_member, count_ad, display_user, earn, get_user, is_admin_uid,
    is_weekend, issue_ad, league_info, level_info, live_events, log_move,
    next_checkin, pay_referrer, pick_wheel, rank_info, spin_info,
    stage_reward, surprise, surprise_info, themes_info, title_of, today_str,
    upgrade_costs, user_withdraws, week_key, wheel_refill, yesterday_str,
)

TAP_BATCH_MAX = int(getattr(config, "TAP_BATCH_MAX", 80))
AD_REWARD_POINTS = int(getattr(config, "AD_REWARD_POINTS", 50))
DAILY_GOAL_POINTS = int(getattr(config, "DAILY_GOAL_POINTS", 500))
AD_PURPOSES = {
    "general", "turbo", "stage_burst", "double_burst", "ad_spin",
    "wheel_milestone", "double_box", "task_watch_ad", "random_box",
    "duo_claim", "trade_double",
}


def _safe_int(val, default=0):
    try:
        return int(val)
    except Exception:
        return default


def _earned_today(u):
    return _safe_int(u.get("earnedToday")) if u.get("earnedDate") == today_str() else 0


def _can_earn_more(u):
    return _earned_today(u) < DAILY_EARN_CAP


def _is_maintenance_for(uid):
    return bool(load_settings().get("maintenance")) and not is_admin_uid(uid)


def _reward(h, u, users, got, idem_key, message=None, extra=None):
    payload = {"reward": got, "message": message or f"+{got} نقطة"}
    if extra:
        payload.update(extra)
    h.reply(u, users, payload, idem_key=idem_key)
    return True


def handle_core_post(h, path, body, tg, users, u, idem_key=""):
    uid = str(tg["id"])
    body = body or {}

    if path == "/api/session":
        now_ts = int(time.time())
        changed = False
        with user_lock(uid):
            if body.get("device"):
                dev = str(body["device"])[:64]
                if u.get("device") != dev:
                    u["device"] = dev
                    changed = True
            if now_ts - _safe_int(u.get("lastSeen")) >= 15:
                u["lastSeen"] = now_ts
                changed = True
            if changed:
                save_user(u, users, sync=False)
            public_user = {k: v for k, v in u.items()
                           if k not in ("device", "withdraws")}
            balance = _safe_int(u.get("balance"))
            earned_t = _earned_today(u)
            box_meta = box_info(u)
            spin_meta = spin_info(u)
            next_chk = next_checkin(u)
            chal_meta = challenge_info(u)
            rk = rank_info(balance)
            ach = achievements(u)
            upg = upgrade_costs(u)
            lvl = level_info(u)
            lg = league_info(u)
            bdg = badges_info(u)
            thm = themes_info(u)
            ledger = (u.get("ledger") or [])[:20]
            wins_today = _safe_int(u.get("winsToday")) if u.get("winsDate") == today_str() else 0
            ttl_name = title_of(u)
            surp = surprise_info(u)
        ws = load_withdraws()
        is_admin = is_admin_uid(uid)
        settings = load_settings()
        friends = []
        tournament = []
        online = 0
        for x in users.values():
            if not isinstance(x, dict):
                continue
            if now_ts - _safe_int(x.get("lastSeen")) < 3600:
                online += 1
            if len(friends) < 30 and str(x.get("referredBy") or "") == uid:
                friends.append({"name": display_user(x, str(x.get("user_id") or "")),
                                "balance": _safe_int(x.get("balance"))})
            profit = _safe_int(x.get("weekTradeProfit"))
            if profit > 0:
                tournament.append({"name": display_user(x, str(x.get("user_id") or "")),
                                   "profit": profit})
        tournament.sort(key=lambda z: -z["profit"])
        h.send_json(200, {
            "ok": True,
            "requestId": getattr(h, "req_id", ""),
            "serverTime": now_ts,
            "friends": friends,
            "user": public_user,
            "balance": balance,
            "botUsername": BOT_USERNAME,
            "channel": CHANNEL_USERNAME,
            "minWithdraw": MIN_WITHDRAW,
            "pointsPerUsdt": POINTS_PER_USDT,
            "dzdPerUsdt": DZD_PER_USDT,
            "fastWithdrawFeeRate": FAST_WITHDRAW_FEE_RATE,
            "dailyAdLimit": DAILY_AD_LIMIT,
            "adBlockId": ADSGRAM_BLOCK_ID,
            "gameCatalog": GAME_TOPUP_PACKAGES,
            "gameTopupCatalog": GAME_TOPUP_PACKAGES,
            "nextCheckinReward": next_chk,
            "spin": spin_meta,
            "mysteryBox": box_meta,
            "dailyChallenge": chal_meta,
            "progressHints": {
                "remainingToBox": max(0, DAILY_BOX_TAPS - _safe_int(box_meta.get("dailyTaps"))),
                "remainingToGoal": max(0, DAILY_GOAL_POINTS - earned_t),
                "remainingToMilestone": max(0, 5 - _safe_int(spin_meta.get("milestoneProgress"))),
            },
            "rank": rk,
            "achievements": ach,
            "upgradeCosts": upg,
            "level": lvl,
            "league": lg,
            "badges": bdg,
            "themes": thm,
            "events": live_events(users),
            "online": online,
            "isAdmin": is_admin,
            "admin": admin_stats(users) if is_admin else None,
            "ledger": ledger,
            "tournament": tournament[:5],
            "winsToday": wins_today,
            "title": ttl_name,
            "surprise": surp,
            "weekend": is_weekend(),
            "channel2": CHANNEL2,
            "announcement": settings.get("announcement", ""),
            "maintenance": bool(settings.get("maintenance")),
            "publicWithdraws": [
                {"name": str(w.get("user_name") or w.get("name") or "لاعب")[:3] + "***",
                 "amount": w.get("amount"),
                 "status": w.get("status") or "قيد المراجعة"}
                for w in ws
                if str(w.get("status") or "").lower() in ("approved", "paid", "done", "تم")
            ][:5],
            "withdraws": user_withdraws(ws, uid),
        })
        return True

    if _is_maintenance_for(uid):
        h.fail(u, "maintenance")
        return True

    if path == "/api/ad/challenge":
        purpose = str(body.get("purpose") or "general")[:40]
        if purpose not in AD_PURPOSES:
            h.fail(u, "invalid_purpose")
            return True
        now_ts = int(time.time())
        with user_lock(uid):
            if _safe_int(u.get("adsToday")) >= DAILY_AD_LIMIT:
                h.fail(u, "ad_limit_reached")
                return True
            if now_ts - _safe_int(u.get("lastAdChallengeAt")) < 3:
                h.fail(u, "rate_limited")
                return True
            u["lastAdChallengeAt"] = now_ts
            save_user(u, users, sync=False)
        h.send_json(200, {"ok": True, "requestId": getattr(h, "req_id", ""),
                          "adToken": issue_ad(uid, purpose)})
        return True

    if path == "/api/tap":
        clicks = max(1, min(TAP_BATCH_MAX, _safe_int(body.get("taps"), 1)))
        with user_lock(uid):
            mult = 2 if time.time() < float(u.get("turboUntil") or 0) else 1
            applied = clicks * mult
            stage = max(1, _safe_int(u.get("currentStage"), 1))
            step = max(400, _safe_int(u.get("stageStep"), 500))
            goal = stage * step
            u["stageClicks"] = _safe_int(u.get("stageClicks")) + applied
            if u["stageClicks"] >= goal and not isinstance(u.get("pendingStageBurst"), dict):
                u["pendingStageBurst"] = {"stageNumber": stage, "stageGoal": goal}
            u["clicks"] = _safe_int(u.get("clicks")) + applied
            u["dailyTaps"] = _safe_int(u.get("dailyTaps")) + applied
        duo_track_progress(uid, taps_inc=applied)
        h.reply(u, users, {"appliedTaps": applied}, idem_key=idem_key)
        return True

    if path == "/api/game-topup":
        game = str(body.get("game") or "").strip().lower()
        pkg_id = str(body.get("package_id") or "").strip()
        player_id = str(body.get("player_id") or "").strip()[:64]
        server = str(body.get("server") or "").strip()[:32]
        g_cfg = GAME_TOPUP_PACKAGES.get(game)
        pkg = (g_cfg or {}).get("packages", {}).get(pkg_id)
        if not g_cfg or not pkg or not player_id:
            h.fail(u, "invalid_game_order")
            return True
        regex = g_cfg.get("id_regex")
        if regex and not re.fullmatch(regex, player_id):
            h.fail(u, "invalid_player_id")
            return True
        if _safe_int(u.get("totalAdsWatched")) < MIN_ADS_FOR_WITHDRAW:
            h.fail(u, "ads_requirement_not_met", {"requiredAds": MIN_ADS_FOR_WITHDRAW})
            return True
        cost = _safe_int(pkg.get("cost"))
        if cost <= 0:
            h.fail(u, "invalid_game_order")
            return True
        order = {
            "id": "gt_" + uuid.uuid4().hex[:10], "kind": "game_topup",
            "user_id": uid, "user_name": u.get("name") or "لاعب",
            "username": u.get("username") or "", "game": game,
            "game_name": g_cfg["name"], "package_id": pkg_id,
            "package_label": pkg["label"], "player_id": player_id,
            "server": server, "amount": cost, "status": "pending",
            "note": "", "created_at": int(time.time()),
        }
        with user_lock(uid):
            prev_balance = _safe_int(u.get("balance"))
            if prev_balance < cost:
                h.fail(u, "insufficient_balance")
                return True
            snapshot_ledger = copy.deepcopy(u.get("ledger") or [])
            u["balance"] = prev_balance - cost
            log_move(u, -cost, f"شحن {g_cfg['name']} ({pkg['label']})")
            if not save_withdraw(order) or not save_user(u, users):
                u["balance"] = prev_balance
                u["ledger"] = snapshot_ledger
                order["status"] = "cancelled"
                save_withdraw(order)
                save_user(u, users, sync=False)
                h.fail(u, "withdraw_save_failed")
                return True
        h.reply(u, users, {
            "message": f"تم إرسال طلب شحن {g_cfg['name']} ({pkg['label']}) ✅",
            "order": order,
            "withdraws": user_withdraws(load_withdraws(), uid),
        }, save=False, idem_key=idem_key)
        return True

    if path == "/api/turbo/activate":
        with user_lock(uid):
            if not ad_ok(u, body, uid, "turbo"):
                h.fail(u, "ad_not_verified")
                return True
            count_ad(u)
            u["turboUntil"] = time.time() + 30
        h.reply(u, users, {"message": "🚀 توربو نشط 30 ثانية"}, idem_key=idem_key)
        return True

    if path == "/api/stage-burst/claim":
        with user_lock(uid):
            if not _can_earn_more(u):
                h.fail(u, "daily_cap_reached")
                return True
            pending = u.get("pendingStageBurst")
            if not isinstance(pending, dict):
                h.fail(u, "no_pending_burst")
                return True
            if not ad_ok(u, body, uid, "stage_burst"):
                h.fail(u, "ad_not_verified")
                return True
            stage = max(1, _safe_int(pending.get("stageNumber"), 1))
            goal = _safe_int(pending.get("stageGoal")) or stage * max(400, _safe_int(u.get("stageStep"), 500))
            base = stage_reward(stage)
            boss = 30 if stage % 3 == 0 else 0
            streak = _safe_int(u.get("dailyBurstStreak")) + 1
            u["dailyBurstStreak"] = streak
            sb = 20 if streak == 3 else 40 if streak == 5 else 0
            remaining = max(0, _safe_int(u.get("stageClicks")) - goal)
            next_stage = stage + 1
            next_goal = next_stage * max(400, _safe_int(u.get("stageStep"), 500))
            u.update(
                currentStage=next_stage,
                stageClicks=remaining,
                pendingStageBurst=({"stageNumber": next_stage, "stageGoal": next_goal}
                                   if remaining >= next_goal else None),
                lastStageBurstReward=base + boss,
                lastStageBurstDoubled=False,
            )
            count_ad(u)
            got = earn(u, base + boss + sb, "انفجار مرحلة")
        return _reward(h, u, users, got, idem_key)

    if path == "/api/stage-burst/double-ad":
        with user_lock(uid):
            if not _can_earn_more(u):
                h.fail(u, "daily_cap_reached")
                return True
            bonus = _safe_int(u.get("lastStageBurstReward"))
            if u.get("lastStageBurstDoubled") or bonus <= 0:
                h.fail(u, "cannot_double")
                return True
            if not ad_ok(u, body, uid, "double_burst"):
                h.fail(u, "ad_not_verified")
                return True
            u["lastStageBurstDoubled"] = True
            count_ad(u)
            got = earn(u, bonus, "مضاعفة مرحلة")
        return _reward(h, u, users, got, idem_key)

    if path == "/api/spin":
        with user_lock(uid):
            if not _can_earn_more(u):
                h.fail(u, "daily_cap_reached")
                return True
            wheel_refill(u)
            if _safe_int(u.get("freeSpinsToday")) <= 0:
                h.fail(u, "no_spins")
                return True
            u["freeSpinsToday"] = _safe_int(u.get("freeSpinsToday")) - 1
            u["dailySpinsCount"] = _safe_int(u.get("dailySpinsCount")) + 1
            if not u.get("wheelMilestoneReady"):
                u["wheelMilestoneSpins"] = min(5, _safe_int(u.get("wheelMilestoneSpins")) + 1)
                if u["wheelMilestoneSpins"] >= 5:
                    u["wheelMilestoneReady"] = True
            idx, prize = pick_wheel()
            bonus, note = surprise()
            total = earn(u, _safe_int(prize.get("coins")) + bonus, "عجلة الحظ")
        h.reply(u, users, {
            "prize": prize, "prizeIndex": idx, "reward": total,
            "message": f"+{total} نقطة" + (f" ({note})" if note else ""),
        }, idem_key=idem_key)
        return True

    if path == "/api/spin/grant-ad":
        with user_lock(uid):
            if _safe_int(u.get("adSpinsEarnedToday")) >= _safe_int(u.get("adSpinCap"), 3):
                h.fail(u, "ad_spin_limit")
                return True
            if not ad_ok(u, body, uid, "ad_spin"):
                h.fail(u, "ad_not_verified")
                return True
            count_ad(u)
            u["adSpinsEarnedToday"] = _safe_int(u.get("adSpinsEarnedToday")) + 1
            u["freeSpinsToday"] = _safe_int(u.get("freeSpinsToday")) + 1
        h.reply(u, users, {"message": "لفة إضافية ✅"}, idem_key=idem_key)
        return True

    if path == "/api/spin/claim-milestone":
        with user_lock(uid):
            if not _can_earn_more(u):
                h.fail(u, "daily_cap_reached")
                return True
            if not spin_info(u)["milestoneReady"]:
                h.fail(u, "milestone_not_ready")
                return True
            if not ad_ok(u, body, uid, "wheel_milestone"):
                h.fail(u, "ad_not_verified")
                return True
            u.update(wheelMilestoneReady=False, wheelMilestoneSpins=0)
            count_ad(u)
            got = earn(u, WHEEL_MILESTONE_REWARD, "جائزة 5 لفات")
        return _reward(h, u, users, got, idem_key)

    if path == "/api/mystery-box/open":
        with user_lock(uid):
            if not _can_earn_more(u):
                h.fail(u, "daily_cap_reached")
                return True
            if not box_info(u)["ready"]:
                h.fail(u, "box_not_ready")
                return True
            bonus, _ = surprise(15, 5, 15)
            reward = 30 + bonus
            u.update(boxOpenedToday=True, lastBoxCoinsReward=reward)
            got = earn(u, reward, "صندوق اليوم")
        return _reward(h, u, users, got, idem_key)

    if path == "/api/mystery-box/double-ad":
        with user_lock(uid):
            if not _can_earn_more(u):
                h.fail(u, "daily_cap_reached")
                return True
            bonus = _safe_int(u.get("lastBoxCoinsReward"))
            if not box_info(u)["canDoubleWithAd"]:
                h.fail(u, "cannot_double_box")
                return True
            if not ad_ok(u, body, uid, "double_box"):
                h.fail(u, "ad_not_verified")
                return True
            u["boxDoubledToday"] = True
            count_ad(u)
            got = earn(u, bonus, "مضاعفة الصندوق")
        return _reward(h, u, users, got, idem_key)

    if path == "/api/daily-challenge/claim":
        with user_lock(uid):
            if not _can_earn_more(u):
                h.fail(u, "daily_cap_reached")
                return True
            ch = challenge_info(u)
            if ch["claimed"]:
                h.fail(u, "already_claimed")
                return True
            if not ch["completed"]:
                h.fail(u, "challenge_not_ready")
                return True
            bonus, _ = surprise(15, 3, 10)
            u["dailyChallengeClaimedDate"] = today_str()
            got = earn(u, ch["reward"] + bonus, "تحدي اليوم")
        return _reward(h, u, users, got, idem_key)

    if path == "/api/daily-luck-card/claim":
        with user_lock(uid):
            if not _can_earn_more(u):
                h.fail(u, "daily_cap_reached")
                return True
            if u.get("dailyLuckCardClaimedDate") == today_str():
                h.fail(u, "already_claimed")
                return True
            bonus, _ = surprise(15, 3, 10)
            u["dailyLuckCardClaimedDate"] = today_str()
            got = earn(u, 20 + bonus, "بطاقة الحظ")
        return _reward(h, u, users, got, idem_key, f"🃏 +{got} نقطة")

    if path == "/api/weekly-mission/claim":
        with user_lock(uid):
            if not _can_earn_more(u):
                h.fail(u, "daily_cap_reached")
                return True
            if u.get("weeklyClaimedWeek") == week_key():
                h.fail(u, "already_claimed")
                return True
            if _safe_int(u.get("weekAds")) < 30:
                h.fail(u, "not_ready", {"current": _safe_int(u.get("weekAds")), "target": 30})
                return True
            u["weeklyClaimedWeek"] = week_key()
            got = earn(u, 300, "مهمة أسبوعية")
        return _reward(h, u, users, got, idem_key, f"+{got} مهمة أسبوعية ✅")

    if path == "/api/surprise/claim":
        with user_lock(uid):
            if not _can_earn_more(u):
                h.fail(u, "daily_cap_reached")
                return True
            if not surprise_info(u)["available"]:
                h.fail(u, "not_available")
                return True
            u["surpriseDate"] = today_str()
            got = earn(u, 40, "صندوق المفاجأة")
        return _reward(h, u, users, got, idem_key, f"🎁 صندوق المفاجأة +{got}")

    if path == "/api/channel2/claim":
        if not CHANNEL2 or not channel_member(uid, CHANNEL2):
            h.fail(u, "join_first" if CHANNEL2 else "not_available",
                   {"channel": CHANNEL2} if CHANNEL2 else None)
            return True
        with user_lock(uid):
            if not _can_earn_more(u):
                h.fail(u, "daily_cap_reached")
                return True
            if u.get("channel2Claimed"):
                h.fail(u, "not_available")
                return True
            u["channel2Claimed"] = True
            got = earn(u, 30, "مهمة القناة الثانية")
        return _reward(h, u, users, got, idem_key, f"+{got} مهمة القناة الثانية")

    if path == "/api/goal/claim":
        with user_lock(uid):
            if not _can_earn_more(u):
                h.fail(u, "daily_cap_reached")
                return True
            if u.get("goalDate") == today_str():
                h.fail(u, "already_claimed")
                return True
            today_earn = _earned_today(u)
            if today_earn < DAILY_GOAL_POINTS:
                h.fail(u, "goal_not_reached",
                       {"current": today_earn, "target": DAILY_GOAL_POINTS})
                return True
            u["goalDate"] = today_str()
            got = earn(u, 100, "هدف يومي")
        return _reward(h, u, users, got, idem_key, f"+{got} هدف اليوم 🎯")

    if path == "/api/quest/claim":
        with user_lock(uid):
            if not _can_earn_more(u):
                h.fail(u, "daily_cap_reached")
                return True
            stage = _safe_int(u.get("questStage"))
            needs = [3, 10, 25, 50, 100]
            if stage >= len(needs):
                h.fail(u, "already_claimed")
                return True
            if _safe_int(u.get("totalAdsWatched")) + _safe_int(u.get("tradesWon")) < needs[stage]:
                h.fail(u, "not_ready")
                return True
            u["questStage"] = stage + 1
            got = earn(u, 50 * (stage + 1), "مهمة متسلسلة")
        return _reward(h, u, users, got, idem_key, f"+{got} مرحلة {stage + 1} ✅")

    if path == "/api/weekly-wheel":
        with user_lock(uid):
            if not _can_earn_more(u):
                h.fail(u, "daily_cap_reached")
                return True
            if u.get("weeklyWheelWeek") == week_key():
                h.fail(u, "already")
                return True
            u["weeklyWheelWeek"] = week_key()
            got = earn(u, rng.choice([100, 150, 200, 300, 500]), "عجلة أسبوعية")
        return _reward(h, u, users, got, idem_key, f"🎡 +{got} من العجلة الأسبوعية")

    if path == "/api/challenge7/claim":
        with user_lock(uid):
            if not _can_earn_more(u):
                h.fail(u, "daily_cap_reached")
                return True
            if u.get("challenge7Date") == today_str():
                h.fail(u, "already_claimed")
                return True
            if _safe_int(u.get("checkinStreak")) < 7:
                h.fail(u, "not_ready")
                return True
            u["challenge7Date"] = today_str()
            got = earn(u, 400, "تحدي 7 أيام")
        return _reward(h, u, users, got, idem_key, f"+{got} صندوق 7 أيام 📦")

    if path == "/api/random-box":
        with user_lock(uid):
            if not _can_earn_more(u):
                h.fail(u, "daily_cap_reached")
                return True
            if int(time.time()) - _safe_int(u.get("randomBoxAt")) < 3600:
                h.fail(u, "already")
                return True
            if not ad_ok(u, body, uid, "random_box"):
                h.fail(u, "ad_not_verified")
                return True
            count_ad(u)
            u["randomBoxAt"] = int(time.time())
            got = earn(u, rng.choice([30, 50, 80, 120]), "صندوق مفاجئ")
        return _reward(h, u, users, got, idem_key, f"🎁 +{got} من الصندوق المفاجئ")

    if path == "/api/stars/invoice":
        pack = _safe_int(body.get("pack"))
        packs = {50: 5000, 120: 15000, 250: 40000}
        if pack not in packs or not BOT_TOKEN:
            h.fail(u, "invalid")
            return True
        try:
            payload = json.dumps({
                "title": f"{packs[pack]} نقطة DiGa",
                "description": "نقاط داخل البوت",
                "payload": f"points:{uid}:{packs[pack]}",
                "currency": "XTR",
                "prices": [{"label": "نقاط", "amount": pack}],
            }).encode("utf-8")
            req = urllib.request.Request(
                f"https://api.telegram.org/bot{BOT_TOKEN}/createInvoiceLink",
                data=payload, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=8) as r:
                res = json.loads(r.read().decode("utf-8"))
            if not res.get("ok") or not res.get("result"):
                h.fail(u, "invoice_failed")
                return True
            h.reply(u, users, {"invoice": res.get("result")},
                    save=False, idem_key=idem_key)
        except Exception:
            h.fail(u, "invoice_failed")
        return True

    if path == "/api/partner/claim":
        chan = str(load_settings().get("partnerChannel") or "").strip().lstrip("@")
        if not chan or not BOT_TOKEN:
            h.fail(u, "not_available")
            return True
        if not channel_member(uid, chan):
            h.fail(u, "join_first")
            return True
        with user_lock(uid):
            if not _can_earn_more(u):
                h.fail(u, "daily_cap_reached")
                return True
            if u.get("partnerDone") == chan:
                h.fail(u, "already_claimed")
                return True
            u["partnerDone"] = chan
            got = earn(u, 200, "مهمة شريك")
        return _reward(h, u, users, got, idem_key, f"+{got} مهمة الشريك 🤝")

    if path == "/api/streak-freeze/buy":
        with user_lock(uid):
            if _safe_int(u.get("balance")) < 100:
                h.fail(u, "no_balance")
                return True
            u["balance"] = _safe_int(u.get("balance")) - 100
            log_move(u, -100, "تجميد سلسلة")
            u["streakFreeze"] = _safe_int(u.get("streakFreeze")) + 1
        h.reply(u, users, {"message": "🧊 تم تفعيل تجميد السلسلة"}, idem_key=idem_key)
        return True

    if path == "/api/theme":
        tid = str(body.get("theme") or "")
        if tid not in THEMES:
            h.fail(u, "invalid_theme")
            return True
        with user_lock(uid):
            owned = list(u.get("ownedThemes") or ["holo"])
            if tid not in owned:
                price = _safe_int(THEMES[tid].get("price"))
                if _safe_int(u.get("balance")) < price:
                    h.fail(u, "insufficient_balance")
                    return True
                u["balance"] = _safe_int(u.get("balance")) - price
                log_move(u, -price, "شراء ثيم")
                owned.append(tid)
                u["ownedThemes"] = owned
            u["theme"] = tid
        h.reply(u, users, {"message": "تم تفعيل ثيم " + THEMES[tid]["name"]},
                idem_key=idem_key)
        return True

    if path == "/api/achievement/claim":
        aid = str(body.get("achievementId") or "")
        a = next((x for x in ACHIEVEMENTS_DEF if x.get("id") == aid), None)
        with user_lock(uid):
            if not _can_earn_more(u):
                h.fail(u, "daily_cap_reached")
                return True
            claimed_map = dict(u.get("claimedAchievements") or {}) \
                if isinstance(u.get("claimedAchievements"), dict) else {}
            if not a:
                h.fail(u, "not_unlocked")
                return True
            if claimed_map.get(aid):
                h.fail(u, "already_claimed")
                return True
            if _safe_int(u.get(a.get("metric"))) < _safe_int(a.get("target")):
                h.fail(u, "not_unlocked")
                return True
            claimed_map[aid] = True
            u["claimedAchievements"] = claimed_map
            got = earn(u, _safe_int(a.get("reward")), "إنجاز")
        return _reward(h, u, users, got, idem_key)

    if path == "/api/upgrade":
        typ = str(body.get("type") or "")
        with user_lock(uid):
            costs = upgrade_costs(u)
            if typ == "ad_spin_cap" and _safe_int(u.get("adSpinCap"), 3) < 7 \
                    and _safe_int(u.get("balance")) >= costs[typ]:
                u["balance"] = _safe_int(u.get("balance")) - costs[typ]
                log_move(u, -costs[typ], "ترقية عجلة")
                u["adSpinCap"] = _safe_int(u.get("adSpinCap"), 3) + 1
                h.reply(u, users, {"message": "تمت الترقية ✅"}, idem_key=idem_key)
                return True
            if typ == "stage_step" and _safe_int(u.get("stageStep"), 500) > 400 \
                    and _safe_int(u.get("balance")) >= costs[typ]:
                u["balance"] = _safe_int(u.get("balance")) - costs[typ]
                log_move(u, -costs[typ], "ترقية مراحل")
                u["stageStep"] = _safe_int(u.get("stageStep"), 500) - 50
                h.reply(u, users, {"message": "تمت الترقية ✅"}, idem_key=idem_key)
                return True
        h.fail(u, "cannot_upgrade")
        return True

    if path == "/api/task":
        task = str(body.get("taskId") or "")
        t = today_str()
        if task == "daily_checkin":
            with user_lock(uid):
                if u.get("lastCheckinDate") == t:
                    h.fail(u, "already_claimed")
                    return True
                if not _can_earn_more(u):
                    h.fail(u, "daily_cap_reached")
                    return True
                gap_ok = u.get("lastCheckinDate") == yesterday_str()
                if not gap_ok and _safe_int(u.get("streakFreeze")) > 0 and u.get("lastCheckinDate"):
                    u["streakFreeze"] = _safe_int(u.get("streakFreeze")) - 1
                    gap_ok = True
                u["checkinStreak"] = _safe_int(u.get("checkinStreak")) + 1 if gap_ok else 1
                reward = min(70, 25 + (u["checkinStreak"] - 1) * 5)
                u["lastCheckinDate"] = t
                got = earn(u, reward, "دخول يومي", apply_weekend=False)
            return _reward(h, u, users, got, idem_key)
        if task == "join_channel":
            if not channel_member(uid):
                h.fail(u, "not_channel_member", {"channel": CHANNEL_USERNAME})
                return True
            with user_lock(uid):
                claimed = dict(u.get("claimed") or {}) \
                    if isinstance(u.get("claimed"), dict) else {}
                if claimed.get("join_channel"):
                    h.fail(u, "already_claimed")
                    return True
                if not _can_earn_more(u):
                    h.fail(u, "daily_cap_reached")
                    return True
                claimed["join_channel"] = True
                u["claimed"] = claimed
                got = earn(u, 50, "انضمام للقناة", apply_weekend=False)
            return _reward(h, u, users, got, idem_key)
        if task == "watch_ad":
            with user_lock(uid):
                if not _can_earn_more(u):
                    h.fail(u, "daily_cap_reached")
                    return True
                if not ad_ok(u, body, uid, "task_watch_ad"):
                    h.fail(u, "ad_not_verified")
                    return True
                count_ad(u)
                base = AD_REWARD_POINTS + (20 if _safe_int(u.get("checkinStreak")) >= 3 else 0)
                got = earn(u, base, "مشاهدة إعلان")
            pay_referrer(u, users, got)
            return _reward(h, u, users, got, idem_key,
                           f"+{got} نقطة" if got else "وصلت حد الربح اليومي")
        h.fail(u, "unknown_task")
        return True

    if path == "/api/referral":
        ref = str(body.get("referrerId") or "").strip()
        if not ref or ref == uid or u.get("referredBy"):
            h.fail(u, "invalid_referral")
            return True
        first_id, second_id = sorted([uid, ref])
        with user_lock(first_id):
            with user_lock(second_id):
                if u.get("referredBy"):
                    h.fail(u, "invalid_referral")
                    return True
                ref_user = get_user(users, ref, create=False, sync_cloud=False)
                if not ref_user:
                    h.fail(u, "referrer_not_found")
                    return True
                if u.get("device") and u.get("device") == ref_user.get("device"):
                    h.fail(u, "same_device")
                    return True
                snapshot = {k: copy.deepcopy(ref_user.get(k))
                            for k in ("balance", "refCount", "refEarn", "ledger")}
                next_count = _safe_int(ref_user.get("refCount")) + 1
                bonus = 50 + (next_count * 20 if next_count in (5, 10, 25) else 0)
                ref_user["refCount"] = next_count
                ref_user["refEarn"] = _safe_int(ref_user.get("refEarn")) + bonus
                ref_user["balance"] = _safe_int(ref_user.get("balance")) + bonus
                log_move(ref_user, bonus, "مكافأة إحالة")
                u["referredBy"] = ref
                if not save_user(ref_user, users) or not save_user(u, users):
                    u.pop("referredBy", None)
                    ref_user.update(snapshot)
                    save_user(ref_user, users, sync=False)
                    save_user(u, users, sync=False)
                    h.fail(u, "referral_save_failed")
                    return True
        h.reply(u, users, {"message": "تم ربط الإحالة ✅"},
                save=False, idem_key=idem_key)
        return True

    return False
