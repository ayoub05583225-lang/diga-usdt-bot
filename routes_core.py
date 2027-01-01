import copy
import datetime as _dt
import json
import re
import time
import urllib.parse
import urllib.request
import uuid

from config import (
    ACHIEVEMENTS_DEF,
    ADSGRAM_BLOCK_ID,
    BOT_TOKEN,
    BOT_USERNAME,
    CHANNEL2,
    CHANNEL_USERNAME,
    DAILY_AD_LIMIT,
    DAILY_EARN_CAP,
    DZD_PER_USDT,
    DZ,
    FAST_WITHDRAW_FEE_RATE,
    GAME_TOPUP_PACKAGES,
    MIN_ADS_FOR_WITHDRAW,
    MIN_WITHDRAW,
    POINTS_PER_USDT,
    THEMES,
    WHEEL_MILESTONE_REWARD,
    rng,
)
from db import duo_track_progress, load_settings, load_withdraws, save_user, save_withdraw, user_lock
from services import (
    achievements,
    ad_ok,
    admin_stats,
    badges_info,
    box_info,
    challenge_info,
    channel_member,
    count_ad,
    display_user,
    earn,
    get_user,
    is_admin_uid,
    is_weekend,
    issue_ad,
    league_info,
    level_info,
    live_events,
    log_move,
    next_checkin,
    pay_referrer,
    pick_wheel,
    rank_info,
    spin_info,
    stage_reward,
    surprise,
    surprise_info,
    themes_info,
    title_of,
    today_str,
    upgrade_costs,
    user_withdraws,
    week_key,
    wheel_refill,
    yesterday_str,
)


def _safe_int(val, default=0):
    try:
        return int(val)
    except Exception:
        return default


def _today_earned_from_ledger(u: dict, t_str: str) -> int:
    return sum(
        _safe_int(x.get("amount"))
        for x in (u.get("ledger") or [])
        if _safe_int(x.get("amount")) > 0
        and _dt.datetime.fromtimestamp(_safe_int(x.get("at")), tz=DZ).strftime("%Y-%m-%d") == t_str
    )


def _can_earn_more(u) -> bool:
    """
    ✅ جديد: التحقق إن كان المستخدم لم يصل للحد اليومي بعد.
    يجب استخدامها قبل أي عملية تستهلك عنصراً (spin, box, stage...)
    حتى لا يخسر المستخدم عناصره مقابل 0 نقطة.
    """
    t = today_str()
    if u.get("earnedDate") != t:
        return True
    return _safe_int(u.get("earnedToday")) < DAILY_EARN_CAP


def _is_maintenance_for(uid: str) -> bool:
    return bool(load_settings().get("maintenance")) and not is_admin_uid(uid)


def handle_core_post(h, path, body, tg, users, u, idem_key=""):
    uid = str(tg["id"])

    if path == "/api/session":
        now_ts = int(time.time())
        changed = False
        if body.get("device"):
            dev = str(body["device"])[:64]
            if u.get("device") != dev:
                u["device"] = dev
                changed = True
        if now_ts - _safe_int(u.get("lastSeen")) >= 15:
            u["lastSeen"] = now_ts
            changed = True
        if changed:
            save_user(u, users)

        ws = load_withdraws()
        is_admin = is_admin_uid(uid)
        settings = load_settings()
        t_str = today_str()
        today_earn = _today_earned_from_ledger(u, t_str)
        box_meta = box_info(u)
        spin_meta = spin_info(u)

        h.send_json(200, {
            "ok": True,
            "requestId": getattr(h, "req_id", ""),
            "serverTime": now_ts,
            "friends": [
                {"name": display_user(x, str(x.get("user_id") or "")), "balance": _safe_int(x.get("balance"))}
                for x in users.values()
                if str(x.get("referredBy") or "") == uid
            ][:30],
            "user": u,
            "balance": _safe_int(u.get("balance")),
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
            "nextCheckinReward": next_checkin(u),
            "spin": spin_meta,
            "mysteryBox": box_meta,
            "dailyChallenge": challenge_info(u),
            "progressHints": {
                "remainingToBox": max(0, 100 - _safe_int(box_meta.get("dailyTaps"))),
                "remainingToGoal": max(0, 500 - today_earn),
                "remainingToMilestone": max(0, 5 - _safe_int(spin_meta.get("milestoneProgress"))),
            },
            "rank": rank_info(_safe_int(u.get("balance"))),
            "achievements": achievements(u),
            "upgradeCosts": upgrade_costs(u),
            "level": level_info(u),
            "league": league_info(u),
            "badges": badges_info(u),
            "themes": themes_info(u),
            "events": live_events(users),
            "online": sum(1 for x in users.values() if now_ts - _safe_int(x.get("lastSeen")) < 3600),
            "isAdmin": is_admin,
            "admin": admin_stats(users) if is_admin else None,
            "ledger": (u.get("ledger") or [])[:20],
            "tournament": sorted(
                [
                    {"name": display_user(x, str(x.get("user_id") or "")), "profit": _safe_int(x.get("weekTradeProfit"))}
                    for x in users.values()
                    if _safe_int(x.get("weekTradeProfit")) > 0
                ],
                key=lambda z: -z["profit"],
            )[:5],
            "winsToday": _safe_int(u.get("winsToday")) if u.get("winsDate") == t_str else 0,
            "title": title_of(u),
            "surprise": surprise_info(u),
            "weekend": is_weekend(),
            "channel2": CHANNEL2,
            "announcement": settings.get("announcement", ""),
            "maintenance": bool(settings.get("maintenance")),
            "publicWithdraws": [
                {
                    "name": str(w.get("user_name") or w.get("name") or "لاعب")[:3] + "***",
                    "amount": w.get("amount"),
                    "status": w.get("status") or "قيد المراجعة",
                }
                for w in ws[:5]
            ],
            "withdraws": user_withdraws(ws, uid),
        })
        return True

    if path != "/api/session" and _is_maintenance_for(uid):
        h.fail(u, "maintenance")
        return True

    if path == "/api/ad/challenge":
        if _safe_int(u.get("adsToday")) >= DAILY_AD_LIMIT:
            h.fail(u, "ad_limit_reached")
            return True
        now_ts = int(time.time())
        if now_ts - _safe_int(u.get("lastAdChallengeAt")) < 3:
            h.fail(u, "rate_limited")
            return True
        u["lastAdChallengeAt"] = now_ts
        purpose = str(body.get("purpose") or "general")[:40]
        h.send_json(200, {
            "ok": True,
            "requestId": getattr(h, "req_id", ""),
            "adToken": issue_ad(uid, purpose),
        })
        return True

    if path == "/api/tap":
        clicks = max(1, min(40, _safe_int(body.get("taps"), 1)))
        now_ts = time.time()
        mult = 2 if now_ts < float(u.get("turboUntil") or 0) else 1
        applied = clicks * mult
        stage = max(1, _safe_int(u.get("currentStage"), 1))
        step = max(400, _safe_int(u.get("stageStep"), 500))
        goal = stage * step
        cur_stage_clicks = _safe_int(u.get("stageClicks"))
        if cur_stage_clicks + applied >= goal:
            u["stageClicks"] = goal
            if not isinstance(u.get("pendingStageBurst"), dict):
                u["pendingStageBurst"] = {"stageNumber": stage, "stageGoal": goal}
        else:
            u["stageClicks"] = cur_stage_clicks + applied
        u["clicks"] = _safe_int(u.get("clicks")) + applied
        u["dailyTaps"] = _safe_int(u.get("dailyTaps")) + applied
        duo_track_progress(uid, taps_inc=applied)
        h.reply(u, users, {"appliedTaps": applied}, idem_key=idem_key)
        return True

    if path == "/api/game-topup":
        game = str(body.get("game") or "").strip().lower()
        pkg_id = str(body.get("package_id") or "").strip()
        player_id = str(body.get("player_id") or "").strip()
        server = str(body.get("server") or "").strip()[:32]

        g_cfg = GAME_TOPUP_PACKAGES.get(game)
        pkg = (g_cfg or {}).get("packages", {}).get(pkg_id)
        if not g_cfg or not pkg or not player_id:
            h.fail(u, "invalid_game_order")
            return True

        regex = g_cfg.get("id_regex")
        if regex and not re.match(regex, player_id):
            h.fail(u, "invalid_player_id")
            return True

        if _safe_int(u.get("totalAdsWatched")) < MIN_ADS_FOR_WITHDRAW:
            h.fail(u, "ads_requirement_not_met", {"requiredAds": MIN_ADS_FOR_WITHDRAW})
            return True

        cost = _safe_int(pkg.get("cost"))
        if cost <= 0:
            h.fail(u, "invalid_game_order")
            return True

        order_id = "gt_" + uuid.uuid4().hex[:10]
        now_ts = int(time.time())
        order = {
            "id": order_id,
            "kind": "game_topup",
            "user_id": uid,
            "user_name": u.get("name") or "لاعب",
            "username": u.get("username") or "",
            "game": game,
            "game_name": g_cfg["name"],
            "package_id": pkg_id,
            "package_label": pkg["label"],
            "player_id": player_id,
            "server": server,
            "amount": cost,
            "status": "pending",
            "note": "",
            "created_at": now_ts,
        }

        with user_lock(uid):
            prev_balance = _safe_int(u.get("balance"))
            if prev_balance < cost:
                h.fail(u, "insufficient_balance")
                return True

            snapshot_ledger = copy.deepcopy(u.get("ledger") or [])
            snapshot_withdraws = copy.deepcopy(u.get("withdraws") or [])

            u["balance"] = prev_balance - cost
            log_move(u, -cost, f"شحن {g_cfg['name']} ({pkg['label']})")
            wd_list = list(snapshot_withdraws)
            wd_list.insert(0, order)
            u["withdraws"] = wd_list[:30]

            if not save_withdraw(order):
                u["balance"] = prev_balance
                u["ledger"] = snapshot_ledger
                u["withdraws"] = snapshot_withdraws
                save_user(u, users)
                h.fail(u, "withdraw_save_failed")
                return True

            save_user(u, users)

        h.reply(
            u,
            users,
            {
                "message": f"تم إرسال طلب شحن {g_cfg['name']} ({pkg['label']}) ✅",
                "order": order,
                "withdraws": user_withdraws(load_withdraws(), uid),
            },
            idem_key=idem_key,
        )
        return True

    if path == "/api/turbo/activate":
        if not ad_ok(u, body, uid, "turbo"):
            h.fail(u, "ad_not_verified")
            return True
        count_ad(u)
        u["turboUntil"] = time.time() + 30
        h.reply(u, users, {"message": "🚀 توربو نشط 30 ثانية"}, idem_key=idem_key)
        return True

    if path == "/api/stage-burst/claim":
        # ✅ حماية: لا نستهلك الانفجار إذا وصل المستخدم للحد اليومي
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
        base = stage_reward(stage)
        boss = 30 if stage % 3 == 0 else 0
        streak = _safe_int(u.get("dailyBurstStreak")) + 1
        u["dailyBurstStreak"] = streak
        sb = 20 if streak == 3 else 40 if streak == 5 else 0
        total = base + boss + sb
        u.update(
            pendingStageBurst=None,
            currentStage=stage + 1,
            stageClicks=0,
            lastStageBurstReward=base + boss,
            lastStageBurstDoubled=False,
        )
        count_ad(u)
        got = earn(u, total, "انفجار مرحلة")
        h.reply(u, users, {"reward": got, "message": f"+{got} نقطة"}, idem_key=idem_key)
        return True

    if path == "/api/stage-burst/double-ad":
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
        h.reply(u, users, {"reward": got, "message": f"+{got} نقطة"}, idem_key=idem_key)
        return True

    if path == "/api/spin":
        # ✅ حماية: لا نخصم لفة إذا كان الحد اليومي مكتملاً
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
        h.reply(
            u,
            users,
            {
                "prize": prize,
                "prizeIndex": idx,
                "reward": total,
                "message": f"+{total} نقطة" + (f" ({note})" if note else ""),
            },
            idem_key=idem_key,
        )
        return True

    if path == "/api/spin/grant-ad":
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
        h.reply(u, users, {"reward": got, "message": f"+{got} نقطة"}, idem_key=idem_key)
        return True

    if path == "/api/mystery-box/open":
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
        h.reply(u, users, {"reward": got, "message": f"+{got} نقطة"}, idem_key=idem_key)
        return True

    if path == "/api/mystery-box/double-ad":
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
        h.reply(u, users, {"reward": got, "message": f"+{got} نقطة"}, idem_key=idem_key)
        return True

    if path == "/api/daily-challenge/claim":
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
        reward = ch["reward"] + bonus
        u["dailyChallengeClaimedDate"] = today_str()
        got = earn(u, reward, "تحدي اليوم")
        h.reply(u, users, {"reward": got, "message": f"+{got} نقطة"}, idem_key=idem_key)
        return True

    if path == "/api/daily-luck-card/claim":
        if not _can_earn_more(u):
            h.fail(u, "daily_cap_reached")
            return True
        if u.get("dailyLuckCardClaimedDate") == today_str():
            h.fail(u, "already_claimed")
            return True
        bonus, _ = surprise(15, 3, 10)
        reward = 20 + bonus
        u["dailyLuckCardClaimedDate"] = today_str()
        got = earn(u, reward, "بطاقة الحظ")
        h.reply(u, users, {"reward": got, "message": f"🃏 +{got} نقطة"}, idem_key=idem_key)
        return True

    if path == "/api/weekly-mission/claim":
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
        h.reply(u, users, {"reward": got, "message": f"+{got} مهمة أسبوعية ✅"}, idem_key=idem_key)
        return True

    if path == "/api/surprise/claim":
        if not _can_earn_more(u):
            h.fail(u, "daily_cap_reached")
            return True
        if not surprise_info(u)["available"]:
            h.fail(u, "not_available")
            return True
        u["surpriseDate"] = today_str()
        got = earn(u, 40, "صندوق المفاجأة")
        h.reply(u, users, {"reward": got, "message": f"🎁 صندوق المفاجأة +{got}"}, idem_key=idem_key)
        return True

    if path == "/api/channel2/claim":
        if not _can_earn_more(u):
            h.fail(u, "daily_cap_reached")
            return True
        if not CHANNEL2 or u.get("channel2Claimed"):
            h.fail(u, "not_available")
            return True
        u["channel2Claimed"] = True
        got = earn(u, 30, "مهمة القناة الثانية")
        h.reply(u, users, {"reward": got, "message": f"+{got} مهمة القناة الثانية"}, idem_key=idem_key)
        return True

    if path == "/api/goal/claim":
        if not _can_earn_more(u):
            h.fail(u, "daily_cap_reached")
            return True
        t_str = today_str()
        if u.get("goalDate") == t_str:
            h.fail(u, "already_claimed")
            return True
        today_earn = _today_earned_from_ledger(u, t_str)
        if today_earn < 500:
            h.fail(u, "goal_not_reached", {"current": today_earn, "target": 500})
            return True
        u["goalDate"] = t_str
        got = earn(u, 100, "هدف يومي")
        h.reply(u, users, {"message": f"+{got} هدف اليوم 🎯"}, idem_key=idem_key)
        return True

    if path == "/api/quest/claim":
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
        prize = 50 * (stage + 1)
        u["questStage"] = stage + 1
        got = earn(u, prize, "مهمة متسلسلة")
        h.reply(u, users, {"message": f"+{got} مرحلة {stage + 1} ✅"}, idem_key=idem_key)
        return True

    if path == "/api/weekly-wheel":
        if not _can_earn_more(u):
            h.fail(u, "daily_cap_reached")
            return True
        wk = week_key()
        if u.get("weeklyWheelWeek") == wk:
            h.fail(u, "already")
            return True
        u["weeklyWheelWeek"] = wk
        prize = rng.choice([100, 150, 200, 300, 500])
        got = earn(u, prize, "عجلة أسبوعية")
        h.reply(u, users, {"message": f"🎡 +{got} من العجلة الأسبوعية"}, idem_key=idem_key)
        return True

    if path == "/api/challenge7/claim":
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
        h.reply(u, users, {"message": f"+{got} صندوق 7 أيام 📦"}, idem_key=idem_key)
        return True

    if path == "/api/random-box":
        if not _can_earn_more(u):
            h.fail(u, "daily_cap_reached")
            return True
        if int(time.time()) - _safe_int(u.get("randomBoxAt")) < 3600:
            h.fail(u, "already")
            return True
        u["randomBoxAt"] = int(time.time())
        prize = rng.choice([30, 50, 80, 120])
        got = earn(u, prize, "صندوق مفاجئ")
        h.reply(u, users, {"message": f"🎁 +{got} من الصندوق المفاجئ"}, idem_key=idem_key)
        return True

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
                data=payload,
                headers={"Content-Type": "application/json"},
            )
            res = json.loads(urllib.request.urlopen(req, timeout=8).read().decode("utf-8"))
            if not res.get("ok") or not res.get("result"):
                h.fail(u, "invoice_failed")
                return True
            h.reply(u, users, {"invoice": res.get("result")}, save=False, idem_key=idem_key)
        except Exception:
            h.fail(u, "invoice_failed")
        return True

    if path == "/api/partner/claim":
        if not _can_earn_more(u):
            h.fail(u, "daily_cap_reached")
            return True
        st = load_settings()
        chan = str(st.get("partnerChannel") or "").strip().lstrip("@")
        if not chan or not BOT_TOKEN:
            h.fail(u, "not_available")
            return True
        if u.get("partnerDone") == chan:
            h.fail(u, "already_claimed")
            return True
        ok = False
        try:
            url = f"https://api.telegram.org/bot{BOT_TOKEN}/getChatMember?chat_id=@{urllib.parse.quote(chan)}&user_id={urllib.parse.quote(uid)}"
            res = json.loads(urllib.request.urlopen(url, timeout=8).read().decode("utf-8"))
            ok = (res.get("result") or {}).get("status") in ("member", "administrator", "creator")
        except Exception:
            ok = False
        if not ok:
            h.fail(u, "join_first")
            return True
        u["partnerDone"] = chan
        got = earn(u, 200, "مهمة شريك")
        h.reply(u, users, {"message": f"+{got} مهمة الشريك 🤝"}, idem_key=idem_key)
        return True

    if path == "/api/streak-freeze/buy":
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
        h.reply(u, users, {"message": "تم تفعيل ثيم " + THEMES[tid]["name"]}, idem_key=idem_key)
        return True

    if path == "/api/achievement/claim":
        if not _can_earn_more(u):
            h.fail(u, "daily_cap_reached")
            return True
        aid = str(body.get("achievementId") or "")
        a = next((x for x in ACHIEVEMENTS_DEF if x["id"] == aid), None)
        claimed_map = dict(u.get("claimedAchievements") or {}) if isinstance(u.get("claimedAchievements"), dict) else {}
        if not a:
            h.fail(u, "not_unlocked")
            return True
        if claimed_map.get(aid):
            h.fail(u, "already_claimed")
            return True
        if _safe_int(u.get(a["metric"])) < _safe_int(a["target"]):
            h.fail(u, "not_unlocked")
            return True
        claimed_map[aid] = True
        u["claimedAchievements"] = claimed_map
        got = earn(u, _safe_int(a["reward"]), "إنجاز")
        h.reply(u, users, {"reward": got, "message": f"+{got} نقطة"}, idem_key=idem_key)
        return True

    if path == "/api/upgrade":
        typ = str(body.get("type") or "")
        costs = upgrade_costs(u)
        if typ == "ad_spin_cap" and _safe_int(u.get("adSpinCap"), 3) < 7 and _safe_int(u.get("balance")) >= costs[typ]:
            u["balance"] = _safe_int(u.get("balance")) - costs[typ]
            log_move(u, -costs[typ], "ترقية عجلة")
            u["adSpinCap"] = _safe_int(u.get("adSpinCap"), 3) + 1
            h.reply(u, users, {"message": "تمت الترقية ✅"}, idem_key=idem_key)
            return True
        if typ == "stage_step" and _safe_int(u.get("stageStep"), 500) > 400 and _safe_int(u.get("balance")) >= costs[typ]:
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
            if u.get("lastCheckinDate") == t:
                h.fail(u, "already_claimed")
                return True
            gap_ok = u.get("lastCheckinDate") == yesterday_str()
            if not gap_ok and _safe_int(u.get("streakFreeze")) > 0 and u.get("lastCheckinDate"):
                u["streakFreeze"] = _safe_int(u.get("streakFreeze")) - 1
                gap_ok = True
            u["checkinStreak"] = _safe_int(u.get("checkinStreak")) + 1 if gap_ok else 1
            reward = min(70, 25 + (u["checkinStreak"] - 1) * 5)
            u["lastCheckinDate"] = t
            got = earn(u, reward, "دخول يومي", apply_weekend=False)
            h.reply(u, users, {"reward": got, "message": f"+{got} نقطة"}, idem_key=idem_key)
            return True
        if task == "join_channel":
            claimed = dict(u.get("claimed") or {}) if isinstance(u.get("claimed"), dict) else {}
            if claimed.get("join_channel"):
                h.fail(u, "already_claimed")
                return True
            if not channel_member(uid):
                h.fail(u, "not_channel_member", {"channel": CHANNEL_USERNAME})
                return True
            claimed["join_channel"] = True
            u["claimed"] = claimed
            got = earn(u, 50, "انضمام للقناة", apply_weekend=False)
            h.reply(u, users, {"reward": got, "message": f"+{got} نقطة"}, idem_key=idem_key)
            return True
        if task == "watch_ad":
            if not _can_earn_more(u):
                h.fail(u, "daily_cap_reached")
                return True
            if not ad_ok(u, body, uid, "task_watch_ad"):
                h.fail(u, "ad_not_verified")
                return True
            count_ad(u)
            got = earn(u, 70 if _safe_int(u.get("checkinStreak")) >= 3 else 50, "مشاهدة إعلان")
            pay_referrer(u, users, got)
            h.reply(u, users, {"reward": got, "message": ("+" + str(got) + " نقطة") if got else "وصلت حد الربح اليومي"}, idem_key=idem_key)
            return True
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
                # ✅ sync_cloud=False لأننا داخل قفل بالفعل
                ref_user = get_user(users, ref, create=False, sync_cloud=False)
                if not ref_user:
                    h.fail(u, "referrer_not_found")
                    return True
                if u.get("device") and u.get("device") == ref_user.get("device"):
                    h.fail(u, "same_device")
                    return True
                ref_prev_bal = _safe_int(ref_user.get("balance"))
                ref_prev_count = _safe_int(ref_user.get("refCount"))
                ref_prev_earn = _safe_int(ref_user.get("refEarn"))
                ref_prev_ledger = copy.deepcopy(ref_user.get("ledger") or [])
                u["referredBy"] = ref
                next_count = ref_prev_count + 1
                bonus = 50 + (next_count * 20 if next_count in (5, 10, 25) else 0)
                ref_user["refCount"] = next_count
                ref_user["refEarn"] = ref_prev_earn + bonus
                ref_user["balance"] = ref_prev_bal + bonus
                log_move(ref_user, bonus, "مكافأة إحالة")
                if not save_user(ref_user, users):
                    u.pop("referredBy", None)
                    ref_user["refCount"] = ref_prev_count
                    ref_user["refEarn"] = ref_prev_earn
                    ref_user["balance"] = ref_prev_bal
                    ref_user["ledger"] = ref_prev_ledger
                    h.fail(u, "referral_save_failed")
                    return True
        h.reply(u, users, {"message": "تم ربط الإحالة ✅"}, idem_key=idem_key)
        return True

    return False
