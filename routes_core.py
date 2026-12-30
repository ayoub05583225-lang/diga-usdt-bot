import datetime as _dt
import json
import re
import time
import urllib.parse
import urllib.request
import uuid

from config import (
    ACHIEVEMENTS_DEF,
    BOT_TOKEN,
    BOT_USERNAME,
    CHANNEL2,
    CHANNEL_USERNAME,
    DAILY_AD_LIMIT,
    DZ,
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


def handle_core_post(h, path, body, tg, users, u, idem_key=""):
    uid = str(tg["id"])

    if path == "/api/session":
        if body.get("device"):
            u["device"] = str(body["device"])[:64]
        u["lastSeen"] = int(time.time())
        save_user(u, users)
        ws = load_withdraws()
        is_admin = is_admin_uid(uid)
        settings = load_settings()
        h.send_json(200, {
            "ok": True,
            "friends": [
                {"name": display_user(x, str(x.get("user_id") or "")), "balance": int(x.get("balance") or 0)}
                for x in users.values()
                if str(x.get("referredBy") or "") == uid
            ][:30],
            "user": u,
            "balance": int(u.get("balance") or 0),
            "botUsername": BOT_USERNAME,
            "channel": CHANNEL_USERNAME,
            "minWithdraw": MIN_WITHDRAW,
            "pointsPerUsdt": POINTS_PER_USDT,
            "gameCatalog": GAME_TOPUP_PACKAGES,
            "nextCheckinReward": next_checkin(u),
            "spin": spin_info(u),
            "mysteryBox": box_info(u),
            "dailyChallenge": challenge_info(u),
            "rank": rank_info(u["balance"]),
            "achievements": achievements(u),
            "upgradeCosts": upgrade_costs(u),
            "level": level_info(u),
            "league": league_info(u),
            "badges": badges_info(u),
            "themes": themes_info(u),
            "events": live_events(users),
            "online": len([x for x in users.values() if int(time.time()) - int(x.get("lastSeen") or 0) < 3600]),
            "isAdmin": is_admin,
            "admin": admin_stats(users) if is_admin else None,
            "ledger": (u.get("ledger") or [])[:20],
            "tournament": sorted(
                [
                    {"name": display_user(x, str(x.get("user_id") or "")), "profit": int(x.get("weekTradeProfit") or 0)}
                    for x in users.values()
                    if int(x.get("weekTradeProfit") or 0) > 0
                ],
                key=lambda z: -z["profit"],
            )[:5],
            "winsToday": int(u.get("winsToday") or 0) if u.get("winsDate") == today_str() else 0,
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

    if path == "/api/ad/challenge":
        if int(u.get("adsToday") or 0) >= DAILY_AD_LIMIT:
            h.fail(u, "ad_limit_reached")
            return True
        h.send_json(200, {"ok": True, "adToken": issue_ad(uid, body.get("purpose") or "general")})
        return True

    if path == "/api/tap":
        clicks = max(1, min(40, int(body.get("taps") or 1)))
        mult = 2 if time.time() < float(u.get("turboUntil") or 0) else 1
        applied = clicks * mult
        stage = int(u["currentStage"])
        goal = stage * int(u["stageStep"])
        if int(u["stageClicks"]) + applied >= goal:
            u["stageClicks"] = goal
            if not isinstance(u.get("pendingStageBurst"), dict):
                u["pendingStageBurst"] = {"stageNumber": stage, "stageGoal": goal}
        else:
            u["stageClicks"] = int(u["stageClicks"]) + applied
        u["clicks"] = int(u.get("clicks") or 0) + applied
        u["dailyTaps"] = int(u.get("dailyTaps") or 0) + applied
        duo_track_progress(uid, taps_inc=applied)
        h.reply(u, users, {"appliedTaps": applied})
        return True

    if path == "/api/game-topup":
        if bool(load_settings().get("maintenance")) and not is_admin_uid(uid):
            h.fail(u, "maintenance")
            return True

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

        if int(u.get("totalAdsWatched") or 0) < MIN_ADS_FOR_WITHDRAW:
            h.fail(u, "ads_requirement_not_met", {"requiredAds": MIN_ADS_FOR_WITHDRAW})
            return True

        cost = int(pkg["cost"])
        if int(u.get("balance") or 0) < cost:
            h.fail(u, "insufficient_balance")
            return True

        now_ts = int(time.time())
        order_id = "gt_" + uuid.uuid4().hex[:10]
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

        prev_balance = int(u.get("balance") or 0)
        u["balance"] = prev_balance - cost
        log_move(u, -cost, f"شحن {g_cfg['name']} ({pkg['label']})")
        u.setdefault("withdraws", [])
        if isinstance(u["withdraws"], list):
            u["withdraws"].insert(0, order)
            u["withdraws"] = u["withdraws"][:30]

        saved = save_withdraw(order)
        if not saved:
            u["balance"] = prev_balance
            if isinstance(u.get("ledger"), list) and u["ledger"]:
                u["ledger"].pop(0)
            if isinstance(u.get("withdraws"), list):
                u["withdraws"] = [x for x in u["withdraws"] if x.get("id") != order_id]
            h.fail(u, "withdraw_save_failed")
            return True

        ws = load_withdraws()
        h.reply(
            u,
            users,
            {
                "message": f"تم إرسال طلب شحن {g_cfg['name']} ({pkg['label']}) ✅",
                "order": order,
                "withdraws": user_withdraws(ws, uid),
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
        h.reply(u, users, {"message": "🚀 توربو نشط 30 ثانية"})
        return True

    if path == "/api/stage-burst/claim":
        pending = u.get("pendingStageBurst")
        if not isinstance(pending, dict):
            h.fail(u, "no_pending_burst")
            return True
        if not ad_ok(u, body, uid, "stage_burst"):
            h.fail(u, "ad_not_verified")
            return True
        stage = int(pending.get("stageNumber") or 1)
        base = stage_reward(stage)
        boss = 30 if stage % 3 == 0 else 0
        streak = int(u.get("dailyBurstStreak") or 0) + 1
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
        h.reply(u, users, {"reward": got, "message": f"+{got} نقطة"})
        return True

    if path == "/api/stage-burst/double-ad":
        bonus = int(u.get("lastStageBurstReward") or 0)
        if u.get("lastStageBurstDoubled") or bonus <= 0:
            h.fail(u, "cannot_double")
            return True
        if not ad_ok(u, body, uid, "double_burst"):
            h.fail(u, "ad_not_verified")
            return True
        u["lastStageBurstDoubled"] = True
        count_ad(u)
        got = earn(u, bonus, "مضاعفة مرحلة")
        h.reply(u, users, {"reward": got, "message": f"+{got} نقطة"})
        return True

    if path == "/api/spin":
        wheel_refill(u)
        if int(u.get("freeSpinsToday") or 0) <= 0:
            h.fail(u, "no_spins")
            return True
        u["freeSpinsToday"] -= 1
        u["dailySpinsCount"] = int(u.get("dailySpinsCount") or 0) + 1
        if not u.get("wheelMilestoneReady"):
            u["wheelMilestoneSpins"] = min(5, int(u.get("wheelMilestoneSpins") or 0) + 1)
            if u["wheelMilestoneSpins"] >= 5:
                u["wheelMilestoneReady"] = True
        idx, prize = pick_wheel()
        bonus, note = surprise()
        total = earn(u, prize["coins"] + bonus, "عجلة الحظ")
        h.reply(
            u,
            users,
            {
                "prize": prize,
                "prizeIndex": idx,
                "reward": total,
                "message": f"+{total} نقطة" + (f" ({note})" if note else ""),
            },
        )
        return True

    if path == "/api/spin/grant-ad":
        if int(u.get("adSpinsEarnedToday") or 0) >= int(u["adSpinCap"]):
            h.fail(u, "ad_spin_limit")
            return True
        if not ad_ok(u, body, uid, "ad_spin"):
            h.fail(u, "ad_not_verified")
            return True
        count_ad(u)
        u["adSpinsEarnedToday"] = int(u.get("adSpinsEarnedToday") or 0) + 1
        u["freeSpinsToday"] = int(u.get("freeSpinsToday") or 0) + 1
        h.reply(u, users, {"message": "لفة إضافية ✅"})
        return True

    if path == "/api/spin/claim-milestone":
        if not spin_info(u)["milestoneReady"]:
            h.fail(u, "milestone_not_ready")
            return True
        if not ad_ok(u, body, uid, "wheel_milestone"):
            h.fail(u, "ad_not_verified")
            return True
        u.update(wheelMilestoneReady=False, wheelMilestoneSpins=0)
        count_ad(u)
        got = earn(u, WHEEL_MILESTONE_REWARD, "جائزة 5 لفات")
        h.reply(u, users, {"reward": got, "message": f"+{got} نقطة"})
        return True

    if path == "/api/mystery-box/open":
        if not box_info(u)["ready"]:
            h.fail(u, "box_not_ready")
            return True
        bonus, _ = surprise(15, 5, 15)
        reward = 30 + bonus
        u.update(boxOpenedToday=True, lastBoxCoinsReward=reward)
        got = earn(u, reward, "صندوق اليوم")
        h.reply(u, users, {"reward": got, "message": f"+{got} نقطة"})
        return True

    if path == "/api/mystery-box/double-ad":
        bonus = int(u.get("lastBoxCoinsReward") or 0)
        if not box_info(u)["canDoubleWithAd"]:
            h.fail(u, "cannot_double_box")
            return True
        if not ad_ok(u, body, uid, "double_box"):
            h.fail(u, "ad_not_verified")
            return True
        u["boxDoubledToday"] = True
        count_ad(u)
        got = earn(u, bonus, "مضاعفة الصندوق")
        h.reply(u, users, {"reward": got, "message": f"+{got} نقطة"})
        return True

    if path == "/api/daily-challenge/claim":
        ch = challenge_info(u)
        if ch["claimed"] or not ch["completed"]:
            h.fail(u, "challenge_not_ready")
            return True
        bonus, _ = surprise(15, 3, 10)
        reward = ch["reward"] + bonus
        u["dailyChallengeClaimedDate"] = today_str()
        got = earn(u, reward, "تحدي اليوم")
        h.reply(u, users, {"reward": got, "message": f"+{got} نقطة"})
        return True

    if path == "/api/daily-luck-card/claim":
        if u.get("dailyLuckCardClaimedDate") == today_str():
            h.fail(u, "already_claimed")
            return True
        bonus, _ = surprise(15, 3, 10)
        reward = 20 + bonus
        u["dailyLuckCardClaimedDate"] = today_str()
        got = earn(u, reward, "بطاقة الحظ")
        h.reply(u, users, {"reward": got, "message": f"🃏 +{got} نقطة"})
        return True

    if path == "/api/weekly-mission/claim":
        if int(u.get("weekAds") or 0) < 30 or u.get("weeklyClaimedWeek") == week_key():
            h.fail(u, "not_ready")
            return True
        u["weeklyClaimedWeek"] = week_key()
        got = earn(u, 300, "مهمة أسبوعية")
        h.reply(u, users, {"reward": got, "message": f"+{got} مهمة أسبوعية ✅"})
        return True

    if path == "/api/surprise/claim":
        if not surprise_info(u)["available"]:
            h.fail(u, "not_available")
            return True
        u["surpriseDate"] = today_str()
        got = earn(u, 40, "صندوق المفاجأة")
        h.reply(u, users, {"reward": got, "message": f"🎁 صندوق المفاجأة +{got}"})
        return True

    if path == "/api/channel2/claim":
        if not CHANNEL2 or u.get("channel2Claimed"):
            h.fail(u, "not_available")
            return True
        u["channel2Claimed"] = True
        got = earn(u, 30, "مهمة القناة الثانية")
        h.reply(u, users, {"reward": got, "message": f"+{got} مهمة القناة الثانية"})
        return True

    if path == "/api/goal/claim":
        today_earn = sum(
            int(x.get("amount") or 0)
            for x in (u.get("ledger") or [])
            if int(x.get("amount") or 0) > 0
            and _dt.datetime.fromtimestamp(int(x.get("at") or 0), tz=DZ).strftime("%Y-%m-%d") == today_str()
        )
        if today_earn < 500 or u.get("goalDate") == today_str():
            h.fail(u, "not_ready")
            return True
        u["goalDate"] = today_str()
        got = earn(u, 100, "هدف يومي")
        h.reply(u, users, {"message": f"+{got} هدف اليوم 🎯"})
        return True

    if path == "/api/quest/claim":
        stage = int(u.get("questStage") or 0)
        needs = [3, 10, 25, 50, 100]
        if stage >= len(needs) or int(u.get("totalAdsWatched") or 0) + int(u.get("tradesWon") or 0) < needs[stage]:
            h.fail(u, "not_ready")
            return True
        prize = 50 * (stage + 1)
        u["questStage"] = stage + 1
        got = earn(u, prize, "مهمة متسلسلة")
        h.reply(u, users, {"message": f"+{got} مرحلة {stage + 1} ✅"})
        return True

    if path == "/api/weekly-wheel":
        wk = week_key()
        if u.get("weeklyWheelWeek") == wk:
            h.fail(u, "already")
            return True
        u["weeklyWheelWeek"] = wk
        prize = rng.choice([100, 150, 200, 300, 500])
        got = earn(u, prize, "عجلة أسبوعية")
        h.reply(u, users, {"message": f"🎡 +{got} من العجلة الأسبوعية"})
        return True

    if path == "/api/challenge7/claim":
        if int(u.get("checkinStreak") or 0) < 7 or u.get("challenge7Date") == today_str():
            h.fail(u, "not_ready")
            return True
        u["challenge7Date"] = today_str()
        got = earn(u, 400, "تحدي 7 أيام")
        h.reply(u, users, {"message": f"+{got} صندوق 7 أيام 📦"})
        return True

    if path == "/api/random-box":
        if int(time.time()) - int(u.get("randomBoxAt") or 0) < 3600:
            h.fail(u, "already")
            return True
        u["randomBoxAt"] = int(time.time())
        prize = rng.choice([30, 50, 80, 120])
        got = earn(u, prize, "صندوق مفاجئ")
        h.reply(u, users, {"message": f"🎁 +{got} من الصندوق المفاجئ"})
        return True

    if path == "/api/stars/invoice":
        pack = int(body.get("pack") or 0)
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
            h.reply(u, users, {"invoice": res.get("result")}, save=False, idem_key=idem_key)
        except Exception:
            h.fail(u, "invoice_failed")
        return True

    if path == "/api/partner/claim":
        st = load_settings()
        chan = str(st.get("partnerChannel") or "").strip().lstrip("@")
        if not chan or not BOT_TOKEN or u.get("partnerDone") == chan:
            h.fail(u, "not_ready")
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
        h.reply(u, users, {"message": f"+{got} مهمة الشريك 🤝"})
        return True

    if path == "/api/streak-freeze/buy":
        if int(u.get("balance") or 0) < 100:
            h.fail(u, "no_balance")
            return True
        u["balance"] = int(u.get("balance") or 0) - 100
        log_move(u, -100, "تجميد سلسلة")
        u["streakFreeze"] = int(u.get("streakFreeze") or 0) + 1
        h.reply(u, users, {"message": "🧊 تم تفعيل تجميد السلسلة"})
        return True

    if path == "/api/theme":
        tid = str(body.get("theme") or "")
        if tid not in THEMES:
            h.fail(u, "invalid_theme")
            return True
        owned = list(u.get("ownedThemes") or ["holo"])
        if tid not in owned:
            price = int(THEMES[tid]["price"])
            if int(u.get("balance") or 0) < price:
                h.fail(u, "insufficient_balance")
                return True
            u["balance"] = int(u.get("balance") or 0) - price
            log_move(u, -price, "شراء ثيم")
            owned.append(tid)
            u["ownedThemes"] = owned
        u["theme"] = tid
        h.reply(u, users, {"message": "تم تفعيل ثيم " + THEMES[tid]["name"]})
        return True

    if path == "/api/achievement/claim":
        aid = str(body.get("achievementId") or "")
        a = next((x for x in ACHIEVEMENTS_DEF if x["id"] == aid), None)
        if not a or u["claimedAchievements"].get(aid) or int(u.get(a["metric"]) or 0) < a["target"]:
            h.fail(u, "not_unlocked")
            return True
        u["claimedAchievements"][aid] = True
        got = earn(u, a["reward"], "إنجاز")
        h.reply(u, users, {"reward": got, "message": f"+{got} نقطة"})
        return True

    if path == "/api/upgrade":
        typ = str(body.get("type") or "")
        costs = upgrade_costs(u)
        if typ == "ad_spin_cap" and int(u["adSpinCap"]) < 7 and int(u.get("balance") or 0) >= costs[typ]:
            u["balance"] = int(u.get("balance") or 0) - costs[typ]
            log_move(u, -costs[typ], "ترقية عجلة")
            u["adSpinCap"] += 1
            h.reply(u, users, {"message": "تمت الترقية ✅"})
            return True
        if typ == "stage_step" and int(u["stageStep"]) > 400 and int(u.get("balance") or 0) >= costs[typ]:
            u["balance"] = int(u.get("balance") or 0) - costs[typ]
            log_move(u, -costs[typ], "ترقية مراحل")
            u["stageStep"] -= 50
            h.reply(u, users, {"message": "تمت الترقية ✅"})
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
            if not gap_ok and int(u.get("streakFreeze") or 0) > 0 and u.get("lastCheckinDate"):
                u["streakFreeze"] = int(u["streakFreeze"]) - 1
                gap_ok = True
            u["checkinStreak"] = int(u.get("checkinStreak") or 0) + 1 if gap_ok else 1
            reward = min(70, 25 + (u["checkinStreak"] - 1) * 5)
            u["lastCheckinDate"] = t
            got = earn(u, reward, "دخول يومي", apply_weekend=False)
            h.reply(u, users, {"reward": got, "message": f"+{got} نقطة"})
            return True
        if task == "join_channel":
            if u["claimed"].get("join_channel"):
                h.fail(u, "already_claimed")
                return True
            if not channel_member(uid):
                h.fail(u, "not_channel_member", {"channel": CHANNEL_USERNAME})
                return True
            u["claimed"]["join_channel"] = True
            got = earn(u, 50, "انضمام للقناة", apply_weekend=False)
            h.reply(u, users, {"reward": got, "message": f"+{got} نقطة"})
            return True
        if task == "watch_ad":
            if not ad_ok(u, body, uid, "task_watch_ad"):
                h.fail(u, "ad_not_verified")
                return True
            count_ad(u)
            got = earn(u, 70 if int(u.get("checkinStreak") or 0) >= 3 else 50, "مشاهدة إعلان")
            pay_referrer(u, users, got)
            h.reply(u, users, {"reward": got, "message": ("+" + str(got) + " نقطة") if got else "وصلت حد الربح اليومي"})
            return True
        h.fail(u, "unknown_task")
        return True

    if path == "/api/referral":
        ref = str(body.get("referrerId") or "").strip()
        if not ref or ref == uid or u.get("referredBy"):
            h.fail(u, "invalid_referral")
            return True
        with user_lock(ref):
            ref_user = get_user(users, ref, create=False)
            if not ref_user:
                h.fail(u, "referrer_not_found")
                return True
            if u.get("device") and u.get("device") == ref_user.get("device"):
                h.fail(u, "same_device")
                return True
            u["referredBy"] = ref
            ref_user["refCount"] = int(ref_user.get("refCount") or 0) + 1
            bonus = 50 + (ref_user["refCount"] * 20 if ref_user["refCount"] in (5, 10, 25) else 0)
            ref_user["refEarn"] = int(ref_user.get("refEarn") or 0) + bonus
            ref_user["balance"] = int(ref_user.get("balance") or 0) + bonus
            log_move(ref_user, bonus, "مكافأة إحالة")
            save_user(ref_user, users)
        h.reply(u, users, {"message": "تم ربط الإحالة ✅"})
        return True

    return False
