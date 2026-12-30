import glob
import gzip
import hmac
import json
import os
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config import (
    ACHIEVEMENTS_DEF,
    ADMIN_ID,
    ASSETS,
    BOT_TOKEN,
    BOT_USERNAME,
    CHALLENGE_LOCK,
    CHANNEL2,
    CHANNEL_USERNAME,
    DAILY_AD_LIMIT,
    DUO_CHEST_REWARD_PTS,
    DUO_CHEST_TARGET_TAPS,
    DUO_CHEST_TARGET_TRADES,
    DUO_CHEST_TTL_SEC,
    DUO_LOCK,
    DZ,
    DZD_PER_USDT,
    GAME_TOPUP_PACKAGES,
    MAX_OPEN_TRADES,
    MIN_ADS_FOR_WITHDRAW,
    MIN_REFS_FOR_WITHDRAW,
    MIN_WITHDRAW,
    PAYOUT_BY_DURATION,
    POINTS_PER_USDT,
    PORT,
    THEMES,
    TRADE_MAX,
    TRADE_MIN,
    WEBHOOK_SECRET,
    WHEEL_MILESTONE_REWARD,
    WITHDRAW_LOCK,
    WITHDRAWS_FILE,
    rng,
)
from db import (
    audit,
    duo_key,
    duo_serialize,
    duo_track_progress,
    get_or_clean_duo,
    load_all_users,
    load_cloud_user,
    load_duo_chests,
    load_settings,
    load_withdraws,
    save_duo_chest,
    save_settings,
    save_user,
    save_withdraw,
    supa_on,
    supa_rpc,
    user_lock,
    write_json,
)
from services import (
    CHALLENGES,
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
    find_user_by_id_or_username,
    get_user,
    idem_get,
    idem_set,
    is_admin_uid,
    is_weekend,
    issue_ad,
    league_info,
    level_info,
    live_events,
    log_move,
    market_tick,
    next_checkin,
    norm_username,
    normalize,
    pay_referrer,
    pick_wheel,
    rank_info,
    rate_allow,
    record_win_feed,
    seen_payment,
    seen_update,
    spin_info,
    stage_reward,
    surprise,
    surprise_info,
    tg_send,
    themes_info,
    title_of,
    today_str,
    top_trades,
    trade_state_payload,
    upgrade_costs,
    user_withdraws,
    verify,
    week_key,
    wheel_refill,
    yesterday_str,
)


def handle_webhook(h, headers, raw_body):
    if WEBHOOK_SECRET:
        hdr = headers.get("X-Telegram-Bot-Api-Secret-Token", "")
        if not hmac.compare_digest(hdr, WEBHOOK_SECRET):
            h.send_json(403, {"ok": False, "error": "forbidden"})
            return
    try:
        upd = json.loads(raw_body.decode() or "{}") if raw_body else {}
    except Exception:
        upd = {}
    if seen_update(upd.get("update_id")):
        h.send_json(200, {"ok": True, "dedup": True})
        return
    msg = upd.get("message") or {}
    txt = str(msg.get("text") or "").strip()
    chat_id = (msg.get("chat") or {}).get("id")
    from_u = msg.get("from") or {}
    if chat_id:
        users = load_all_users()
        existing = users.get(str(chat_id))
        uname = norm_username(from_u.get("username"))
        if existing and uname and existing.get("username") != uname:
            with user_lock(chat_id):
                u_cur = get_user(users, str(chat_id), from_u.get("first_name") or "لاعب", create=False, username=uname)
                if u_cur:
                    u_cur["username"] = uname
                    save_user(u_cur, users)
    if chat_id and txt.startswith("/start"):
        base = (os.environ.get("RENDER_EXTERNAL_URL") or os.environ.get("WEBHOOK_URL") or "").strip().rstrip("/")
        kb = {"inline_keyboard": [[{"text": "🚀 فتح DiGa Coin", "web_app": {"url": base + "/"}}]]} if base else None
        tg_send(chat_id, "مرحباً بك في DiGa Coin 👋\nبوت مهام ونقاط وتجربة تداول مصغّرة على تيليغرام.", kb)
    pc = upd.get("pre_checkout_query")
    if pc and BOT_TOKEN:
        try:
            data = json.dumps({"pre_checkout_query_id": pc["id"], "ok": True}).encode()
            urllib.request.urlopen(
                urllib.request.Request(
                    f"https://api.telegram.org/bot{BOT_TOKEN}/answerPreCheckoutQuery",
                    data=data,
                    headers={"Content-Type": "application/json"},
                ),
                timeout=8,
            )
        except Exception:
            pass
    pay = msg.get("successful_payment") or {}
    payload = str(pay.get("invoice_payload") or "")
    charge_id = pay.get("telegram_payment_charge_id")
    if payload.startswith("points:") and not seen_payment(charge_id):
        try:
            _, uid2, pts = payload.split(":")
            pts = int(pts)
            if 0 < pts <= 1000000:
                with user_lock(uid2):
                    users = load_all_users()
                    buyer = get_user(users, uid2, create=False)
                    if buyer:
                        buyer["balance"] = int(buyer.get("balance") or 0) + pts
                        log_move(buyer, pts, "شراء بالنجوم")
                        save_user(buyer, users)
                        audit(uid2, "stars_paid", {"pts": pts, "charge_id": charge_id})
                tg_send(uid2, f"⭐ وصلتك {pts} نقطة، شكرا!")
        except Exception:
            pass
    h.send_json(200, {"ok": True})


def handle_post_route(h, path, body, tg, users, u, idem_key=""):
    uid = tg["id"]

    if path == "/api/session":
        if body.get("device"):
            u["device"] = str(body["device"])[:64]
        u["lastSeen"] = int(time.time())
        save_user(u, users)
        ws = load_withdraws()
        is_admin = is_admin_uid(uid)
        h.send_json(200, {
            "ok": True,
            "friends": [{"name": display_user(x, str(x.get("user_id") or "")), "balance": int(x.get("balance") or 0)} for x in users.values() if str(x.get("referredBy") or "") == str(uid)][:30],
            "user": u,
            "balance": int(u.get("balance") or 0),
            "botUsername": BOT_USERNAME,
            "channel": CHANNEL_USERNAME,
            "minWithdraw": MIN_WITHDRAW,
            "pointsPerUsdt": POINTS_PER_USDT,
            "gameTopupCatalog": GAME_TOPUP_PACKAGES,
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
            "tournament": sorted([{"name": display_user(x, str(x.get("user_id") or "")), "profit": int(x.get("weekTradeProfit") or 0)} for x in users.values() if int(x.get("weekTradeProfit") or 0) > 0], key=lambda z: -z["profit"])[:5],
            "winsToday": int(u.get("winsToday") or 0) if u.get("winsDate") == today_str() else 0,
            "title": title_of(u),
            "surprise": surprise_info(u),
            "weekend": is_weekend(),
            "channel2": CHANNEL2,
            "announcement": load_settings().get("announcement", ""),
            "maintenance": bool(load_settings().get("maintenance")),
            "publicWithdraws": [{"name": str(w.get("user_name") or w.get("name") or "لاعب")[:3] + "***", "amount": w.get("amount"), "status": w.get("status") or "قيد المراجعة"} for w in ws[:5]],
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
        u.update(pendingStageBurst=None, currentStage=stage + 1, stageClicks=0, lastStageBurstReward=base + boss, lastStageBurstDoubled=False)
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
        h.reply(u, users, {"prize": prize, "prizeIndex": idx, "reward": total, "message": f"+{total} نقطة" + (f" ({note})" if note else "")})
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
        h.reply(u, users, {"reward": got, "message": "+" + str(got) + " مهمة أسبوعية ✅"})
        return True

    if path == "/api/surprise/claim":
        if not surprise_info(u)["available"]:
            h.fail(u, "not_available")
            return True
        u["surpriseDate"] = today_str()
        got = earn(u, 40, "صندوق المفاجأة")
        h.reply(u, users, {"reward": got, "message": "🎁 صندوق المفاجأة +" + str(got)})
        return True

    if path == "/api/channel2/claim":
        if not CHANNEL2 or u.get("channel2Claimed"):
            h.fail(u, "not_available")
            return True
        u["channel2Claimed"] = True
        got = earn(u, 30, "مهمة القناة الثانية")
        h.reply(u, users, {"reward": got, "message": "+" + str(got) + " مهمة القناة الثانية"})
        return True

    if path == "/api/goal/claim":
        today_earn = sum(x["amount"] for x in (u.get("ledger") or []) if x["amount"] > 0 and datetime.fromtimestamp(x["at"], tz=DZ).strftime("%Y-%m-%d") == today_str())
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
            data = json.dumps({"title": f"{packs[pack]} نقطة DiGa", "description": "نقاط داخل البوت", "payload": f"points:{uid}:{packs[pack]}", "currency": "XTR", "prices": [{"label": "نقاط", "amount": pack}]}).encode()
            req = urllib.request.Request(f"https://api.telegram.org/bot{BOT_TOKEN}/createInvoiceLink", data=data, headers={"Content-Type": "application/json"})
            res = json.loads(urllib.request.urlopen(req, timeout=8).read())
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
            url = f"https://api.telegram.org/bot{BOT_TOKEN}/getChatMember?chat_id=@{urllib.parse.quote(chan)}&user_id={urllib.parse.quote(str(uid))}"
            res = json.loads(urllib.request.urlopen(url, timeout=8).read())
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
        if u["balance"] < 100:
            h.fail(u, "no_balance")
            return True
        u["balance"] -= 100
        log_move(u, -100, "تجميد سلسلة")
        u["streakFreeze"] = int(u.get("streakFreeze") or 0) + 1
        h.reply(u, users, {"message": "🧊 تم تفعيل تجميد السلسلة"})
        return True

    if path == "/api/theme":
        tid = str(body.get("theme") or "")
        if tid not in THEMES:
            h.fail(u, "invalid_theme")
            return True
        owned = u.get("ownedThemes") or ["holo"]
        if tid not in owned:
            price = THEMES[tid]["price"]
            if u["balance"] < price:
                h.fail(u, "insufficient_balance")
                return True
            u["balance"] -= price
            log_move(u, -price, "شراء ثيم")
            owned = owned + [tid]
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
        if typ == "ad_spin_cap" and int(u["adSpinCap"]) < 7 and u["balance"] >= costs[typ]:
            u["balance"] -= costs[typ]
            log_move(u, -costs[typ], "ترقية عجلة")
            u["adSpinCap"] += 1
            h.reply(u, users, {"message": "تمت الترقية ✅"})
            return True
        if typ == "stage_step" and int(u["stageStep"]) > 400 and u["balance"] >= costs[typ]:
            u["balance"] -= costs[typ]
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
        ref_user["balance"] += bonus
        log_move(ref_user, bonus, "مكافأة إحالة")
        save_user(ref_user, users)
        h.reply(u, users, {"message": "تم ربط الإحالة ✅"})
        return True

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
            CHALLENGES[code] = {"from": uid, "to": to_uid or "", "amount": amount, "accepted_by": "", "created_at": int(time.time())}
        h.reply(u, users, {"code": code, "message": f"تم إنشاء التحدي · الكود: {code}"}, save=False)
        return True

    if path == "/api/challenge/accept":
        code = str(body.get("code") or "").strip().upper()
        from_raw = str(body.get("from") or "").strip()
        from_uid, _ = find_user_by_id_or_username(users, from_raw) if from_raw else ("", None)
        with CHALLENGE_LOCK:
            ch = CHALLENGES.get(code) if code else None
            if not ch and from_uid:
                ch = next((v for v in CHALLENGES.values() if v.get("from") == from_uid and not v.get("accepted_by")), None)
            if not ch or ch.get("from") == uid:
                h.fail(u, "challenge_not_found")
                return True
            if ch.get("to") and ch.get("to") != uid:
                h.fail(u, "forbidden")
                return True
            ch["accepted_by"] = uid
        h.reply(u, users, {"message": "تم قبول التحدي ✅"}, save=False)
        return True

    if path == "/api/challenge/settle":
        with CHALLENGE_LOCK:
            ch = next((k for k, v in CHALLENGES.items() if uid in (v.get("from"), v.get("accepted_by")) and v.get("accepted_by")), None)
            if not ch:
                h.fail(u, "not_ready")
                return True
            data = CHALLENGES.pop(ch)
        got = earn(u, min(100, int(data.get("amount") or 50) // 2), "نتيجة تحدي")
        h.reply(u, users, {"reward": got, "message": f"⚔️ +{got} نتيجة التحدي"})
        return True

    if path == "/api/duo/create":
        partner_raw = str(body.get("partner_id") or "").strip()
        partner_id, _ = find_user_by_id_or_username(users, partner_raw)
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
                if ch.get("id") == chest_id or (uid in (ch.get("a_id"), ch.get("b_id")) and ch.get("status") == "pending"):
                    target_key, target = k, ch
                    break
            if not target:
                h.fail(u, "duo_not_found")
                return True
            if uid != target.get("b_id"):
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
                if ch.get("id") == chest_id or (uid in (ch.get("a_id"), ch.get("b_id")) and ch.get("status") == "ready"):
                    target_key, target = k, ch
                    break
            if not target:
                h.fail(u, "duo_not_found")
                return True
            if uid not in (target.get("a_id"), target.get("b_id")):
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
            claimed = list(target.get("claimed_by") or [])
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
            if hit and u["balance"] >= lo["amount"] and len(u.get("pendingTrades") or []) < MAX_OPEN_TRADES:
                u["balance"] -= lo["amount"]
                log_move(u, -lo["amount"], "أمر معلق")
                u["limitOrder"] = None
                u.setdefault("pendingTrades", []).append({
                    "id": uuid.uuid4().hex, "asset": lo["asset"], "direction": lo["direction"],
                    "amount": lo["amount"], "entryPrice": price, "openedAt": int(time.time()),
                    "expiresAt": int(time.time()) + lo["duration"], "duration": lo["duration"],
                    "payoutRate": PAYOUT_BY_DURATION[lo["duration"]],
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
        if asset not in ASSETS or direction not in ("up", "down") or duration not in PAYOUT_BY_DURATION or amount < TRADE_MIN or amount > TRADE_MAX or u["balance"] < amount:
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
            "id": uuid.uuid4().hex[:8], "asset": asset, "direction": direction,
            "amount": amount, "duration": duration,
            "payoutRate": PAYOUT_BY_DURATION[duration] + boost_bonus + vip_bonus,
            "entryPrice": price, "openedAt": now_ts, "expiresAt": now_ts + duration,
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
            h.send_json(200, {"ok": False, "error": "not_expired", "pendingTrades": still, "assets": trade_state_payload(body.get("asset") or "EURUSD", body.get("tf") or 15), "user": u, "balance": int(u.get("balance") or 0)})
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
            u["balance"] += payout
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
        h.reply(u, users, {"message": ("ربحت +" if net > 0 else "النتيجة ") + str(net) + " نقطة", "tradeResults": results, "pendingTrades": still, "assets": trade_state_payload(body.get("asset") or "EURUSD", body.get("tf") or 15)})
        return True

    if path == "/api/trade/close-early":
        pend = list(u.get("pendingTrades") or [])
        if not pend:
            h.fail(u, "no_trade")
            return True
        tr = pend.pop(0)
        price = market_tick(tr["asset"])["price"]
        winning = (price > tr["entryPrice"]) == (tr["direction"] == "up") and price != tr["entryPrice"]
        total = max(1, tr["expiresAt"] - tr.get("openedAt", tr["expiresAt"] - 30))
        left = max(0, tr["expiresAt"] - time.time())
        frac = 1 - left / total
        amt = max(0, int(tr.get("amount") or 0))
        payout = int(amt * (1 + float(tr.get("payoutRate") or 0.8) * frac)) if winning else int(amt * (1 - frac) * 0.5)
        u["balance"] += payout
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
        h.reply(u, users, {"reward": got, "message": "+" + str(got) + " مهمة تداول ✅"})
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
        u["limitOrder"] = {"asset": asset, "direction": direction, "amount": amount, "target": target, "duration": duration, "above": target >= market_tick(asset)["price"]}
        h.reply(u, users, {"message": "📌 تم حفظ الأمر المعلق"})
        return True

    if path == "/api/gift":
        to_raw = str(body.get("to") or "").strip()
        try:
            amount = int(body.get("amount") or 0)
        except Exception:
            amount = 0
        to_uid, target = find_user_by_id_or_username(users, to_raw)
        if not target or not to_uid or to_uid == str(uid) or amount < 10 or u["balance"] < amount:
            h.fail(u, "invalid_gift")
            return True
        prev_sender_bal = int(u["balance"])
        prev_target_bal = int(target.get("balance") or 0)
        u["balance"] = prev_sender_bal - amount
        target["balance"] = prev_target_bal + amount
        log_move(u, -amount, f"هدية إلى {display_user(target, to_uid)}")
        log_move(target, amount, f"هدية من {display_user(u, str(uid))}")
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
        tg_send(to_uid, f"🎁 وصلتك هدية {amount} نقطة من {display_user(u, str(uid))}")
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
        pos = ids.index(str(uid)) if str(uid) in ids else 99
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

    if path == "/api/admin/withdraw-decide":
        if not is_admin_uid(uid):
            h.fail(u, "forbidden")
            return True
        wid = str(body.get("id") or "")
        decision = str(body.get("decision") or "")
        reason = str(body.get("reason") or "")
        if decision not in ("approved", "rejected"):
            h.fail(u, "invalid_decision")
            return True

        used_rpc = False
        rpc_data = {}
        owner_id = ""
        amount_val = 0
        if supa_on():
            ok_rpc, rpc_res = supa_rpc("decide_withdraw_rpc", {
                "p_withdraw_id": wid,
                "p_admin_id": str(uid),
                "p_decision": decision,
                "p_reason": reason,
            })
            rpc_data = rpc_res if isinstance(rpc_res, dict) else {}
            if ok_rpc:
                used_rpc = True
                if not rpc_data.get("ok"):
                    err_msg = rpc_data.get("error") or "rpc_rejected"
                    tg_send(ADMIN_ID, f"⚠️ رفض/خطأ RPC قرار سحب: {wid} | {err_msg}")
                    h.fail(u, err_msg)
                    return True
                amount_val = int(rpc_data.get("amount") or 0)
            else:
                tg_send(ADMIN_ID, f"⚠️ فشل اتصال RPC قرار سحب: {wid}")

        with WITHDRAW_LOCK:
            items = load_withdraws()
            item = next((w for w in items if str(w.get("id")) == wid), None)
            if not used_rpc:
                if not item:
                    h.fail(u, "not_found")
                    return True
                if item.get("status") not in (None, "pending", "قيد المراجعة"):
                    h.fail(u, "already_decided")
                    return True
                item["status"] = decision
                save_withdraw(item, items)
            elif item:
                item["status"] = decision
                items_sorted = [item] + [x for x in items if str(x.get("id")) != wid]
                write_json(WITHDRAWS_FILE, items_sorted[:2000])
            owner_id = str((item or {}).get("user_id") or rpc_data.get("user_id") or "")
            if not amount_val:
                amount_val = int((item or {}).get("amount") or 0)

        audit(uid, "withdraw_decide", {"id": wid, "decision": decision, "rpc": used_rpc})
        if decision == "rejected" and owner_id:
            with user_lock(owner_id):
                owner = get_user(users, owner_id, create=False)
                if owner:
                    prev_bal = int(owner.get("balance") or 0)
                    if not used_rpc:
                        owner["balance"] = prev_bal + amount_val
                        log_move(owner, amount_val, "استرجاع سحب مرفوض")
                    else:
                        cloud_bal = rpc_data.get("balance")
                        if cloud_bal is None:
                            cloud_owner = load_cloud_user(owner_id)
                            cloud_bal = cloud_owner.get("balance") if isinstance(cloud_owner, dict) else None
                        if cloud_bal is not None:
                            new_bal = int(cloud_bal)
                            if new_bal != prev_bal:
                                log_move(owner, new_bal - prev_bal, "مزامنة استرجاع سحب")
                            owner["balance"] = new_bal
                        else:
                            owner["balance"] = prev_bal + amount_val
                            log_move(owner, amount_val, "استرجاع سحب مرفوض")
                    save_user(owner, users)
            tg_send(owner_id, f"❌ تم رفض طلب السحب ({amount_val} نقطة) وإرجاع الرصيد إلى حسابك.")
        elif decision == "approved" and owner_id:
            tg_send(owner_id, f"✅ تمت الموافقة على طلب السحب ({amount_val} نقطة).")
        h.reply(u, users, {"message": "تم: " + decision, "admin": admin_stats(users)})
        return True

    if path == "/api/admin/broadcast":
        if not is_admin_uid(uid):
            h.fail(u, "forbidden")
            return True
        text = str(body.get("text") or "").strip()[:500]
        if not text or not BOT_TOKEN:
            h.fail(u, "empty")
            return True
        targets = list(users.keys())[:500]

        def _send_all():
            for idx, t in enumerate(targets):
                tg_send(t, text)
                if (idx + 1) % 25 == 0:
                    time.sleep(1.0)

        threading.Thread(target=_send_all, daemon=True).start()
        audit(uid, "broadcast", {"queued": len(targets)})
        h.reply(u, users, {"message": f"تمت جدولة الإرسال لـ {len(targets)} مستخدم 📣"})
        return True

    if path == "/api/admin/settings":
        if not is_admin_uid(uid):
            h.fail(u, "forbidden")
            return True
        st = load_settings()
        if "announcement" in body:
            st["announcement"] = str(body.get("announcement") or "")[:200]
        if "maintenance" in body:
            st["maintenance"] = bool(body.get("maintenance"))
        save_settings(st)
        audit(uid, "settings", st)
        h.reply(u, users, {"message": "تم الحفظ ✅", "announcement": st.get("announcement", "")})
        return True

    if path == "/api/admin/backup":
        if not is_admin_uid(uid):
            h.fail(u, "forbidden")
            return True
        h.send_json(200, {"ok": True, "backup": {k: {"name": v.get("name"), "username": v.get("username"), "balance": v.get("balance")} for k, v in users.items()}})
        return True

    if path == "/api/admin/ban":
        if not is_admin_uid(uid):
            h.fail(u, "forbidden")
            return True
        to_uid, target = find_user_by_id_or_username(users, str(body.get("to") or ""))
        if not target or not to_uid:
            h.fail(u, "not_found")
            return True
        target["banned"] = not target.get("banned")
        save_user(target, users)
        audit(uid, "ban", {"to": to_uid, "banned": target["banned"]})
        h.reply(u, users, {"message": ("🚫 حظر " if target["banned"] else "✅ رفع الحظر عن ") + display_user(target, to_uid)})
        return True

    if path == "/api/game-topup":
        game = str(body.get("game") or "").strip().lower()
        pkg_id = str(body.get("package_id") or "").strip()
        player_id = str(body.get("player_id") or "").strip()
        server_zone = str(body.get("server") or "").strip()[:32]

        g_cfg = GAME_TOPUP_PACKAGES.get(game)
        pkg = (g_cfg or {}).get("packages", {}).get(pkg_id)
        if not g_cfg or not pkg or len(player_id) < 4 or len(player_id) > 32:
            h.fail(u, "invalid_game_order")
            return True

        cost = int(pkg["cost"])
        if int(u.get("balance") or 0) < cost:
            h.fail(u, "insufficient_balance")
            return True
        if int(u.get("totalAdsWatched") or 0) < MIN_ADS_FOR_WITHDRAW:
            h.fail(u, "ads_requirement_not_met")
            return True

        order_id = f"gt_{uuid.uuid4().hex}"
        idem_rpc = idem_key or f"{uid}:game:{game}:{pkg_id}:{player_id}:{int(time.time()) // 30}"
        item = {
            "id": order_id,
            "type": "game_topup",
            "user_id": uid,
            "user_name": display_user(u, str(uid)),
            "username": u.get("username") or "",
            "game": game,
            "game_name": g_cfg["name"],
            "package_id": pkg_id,
            "package_label": pkg["label"],
            "player_id": player_id,
            "server": server_zone,
            "method": f"game_{game}",
            "wallet": player_id,
            "amount": cost,
            "status": "pending",
            "created_at": int(time.time()),
        }

        if supa_on():
            ok_rpc, rpc_res = supa_rpc("request_withdraw_rpc", {
                "p_withdraw_id": order_id,
                "p_user_id": str(uid),
                "p_amount": cost,
                "p_method": f"game_{game}",
                "p_address": player_id,
                "p_idempotency_key": str(idem_rpc),
            })
            rpc_data = rpc_res if isinstance(rpc_res, dict) else {}
            if not ok_rpc or not rpc_data.get("ok"):
                err_msg = rpc_data.get("error") or "game_topup_rpc_failed"
                tg_send(ADMIN_ID, f"⚠️ فشل RPC شحن لعبة: {order_id} | {err_msg}")
                h.fail(u, err_msg)
                return True
            new_bal = rpc_data.get("balance")
            u["balance"] = int(new_bal) if new_bal is not None else max(0, int(u["balance"]) - cost)
            log_move(u, -cost, f"شحن {g_cfg['name']} ({pkg['label']})")
            save_withdraw(item)
        else:
            prev_bal = int(u["balance"])
            u["balance"] = prev_bal - cost
            log_move(u, -cost, f"شحن {g_cfg['name']} ({pkg['label']})")
            if not save_withdraw(item):
                u["balance"] = prev_bal
                if u.get("ledger"):
                    u["ledger"].pop(0)
                save_user(u, users)
                h.fail(u, "topup_save_failed")
                return True

        audit(uid, "game_topup_request", {"id": order_id, "game": game, "package_id": pkg_id, "amount": cost})
        if ADMIN_ID and BOT_TOKEN:
            msg_admin = (
                f"🎮 طلب شحن لعبة جديد\n"
                f"اللاعب: {display_user(u, str(uid))}\n"
                f"اللعبة: {g_cfg['name']} — {pkg['label']}\n"
                f"ID: `{player_id}`" + (f" ({server_zone})" if server_zone else "") + "\n"
                f"الخصم: {cost} نقطة"
            )
            threading.Thread(target=tg_send, args=(ADMIN_ID, msg_admin), daemon=True).start()

        h.reply(u, users, {"order": item, "message": f"تم إرسال طلب شحن {pkg['label']} ✅"}, idem_key=idem_key)
        return True

    if path == "/api/withdraw":
        method = str(body.get("method") or "").lower()
        wallet = str(body.get("wallet") or "").strip()
        try:
            amount = int(body.get("amount") or 0)
        except Exception:
            amount = 0
        if method not in ("binance", "ccp") or len(wallet) < 4 or amount < MIN_WITHDRAW or u["balance"] < amount:
            h.fail(u, "invalid_amount_or_balance")
            return True
        if int(u.get("totalAdsWatched") or 0) < MIN_ADS_FOR_WITHDRAW:
            h.fail(u, "ads_requirement_not_met")
            return True
        if int(u.get("refCount") or 0) < MIN_REFS_FOR_WITHDRAW:
            h.fail(u, "refs_requirement_not_met")
            return True
        fee = int(amount * 0.02) if body.get("fast") else 0
        net_amount = max(0, amount - fee)
        withdraw_id = f"wd_{uuid.uuid4().hex}"
        idem_rpc = idem_key or f"{uid}:{method}:{wallet}:{amount}:{int(time.time()) // 30}"
        item = {
            "id": withdraw_id,
            "user_id": uid,
            "user_name": display_user(u, str(uid)),
            "username": u.get("username") or "",
            "method": method,
            "wallet": wallet,
            "amount": amount,
            "fee": fee,
            "fast": bool(fee),
            "usdt_amount": round(net_amount / POINTS_PER_USDT, 3),
            "dzd_amount": round(net_amount / POINTS_PER_USDT * DZD_PER_USDT) if method == "ccp" else None,
            "status": "pending",
            "created_at": int(time.time()),
        }

        if supa_on():
            ok_rpc, rpc_res = supa_rpc("request_withdraw_rpc", {
                "p_withdraw_id": withdraw_id,
                "p_user_id": str(uid),
                "p_amount": int(amount),
                "p_method": method,
                "p_address": wallet,
                "p_idempotency_key": str(idem_rpc),
            })
            rpc_data = rpc_res if isinstance(rpc_res, dict) else {}
            if not ok_rpc or not rpc_data.get("ok"):
                err_msg = rpc_data.get("error") or "withdraw_rpc_failed"
                tg_send(ADMIN_ID, f"withdraw RPC failed: {withdraw_id} | {err_msg}")
                h.fail(u, err_msg)
                return True

            new_bal = rpc_data.get("balance")
            if new_bal is not None:
                u["balance"] = int(new_bal)
            else:
                u["balance"] = max(0, int(u["balance"]) - amount)
            log_move(u, -amount, "سحب" + (" سريع" if fee else ""))
            save_withdraw(item)
        else:
            prev_bal = int(u["balance"])
            u["balance"] = prev_bal - amount
            log_move(u, -amount, "سحب" + (" سريع" if fee else ""))
            if not save_withdraw(item):
                u["balance"] = prev_bal
                if u.get("ledger"):
                    u["ledger"].pop(0)
                save_user(u, users)
                h.fail(u, "withdraw_save_failed")
                return True

        audit(uid, "withdraw_request", {"id": item["id"], "amount": amount, "method": method})
        if ADMIN_ID and BOT_TOKEN:
            threading.Thread(
                target=tg_send,
                args=(ADMIN_ID, f"💸 طلب سحب جديد\n{display_user(u, str(uid))} · {amount} نقطة · {method}" + (" ⚡سريع" if fee else "")),
                daemon=True,
            ).start()
        h.reply(u, users, {"withdraw": item, "message": "تم إرسال السحب ✅"}, idem_key=idem_key)
        return True

    return False


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def send_json(self, code, payload):
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        if len(raw) > 1024 and "gzip" in (self.headers.get("Accept-Encoding") or ""):
            raw = gzip.compress(raw, 6)
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/healthz":
            self.send_json(200, {"ok": True, "service": "diga"})
            return
        if path == "/api/duo/status":
            tg = verify(self.headers.get("X-Telegram-Init-Data", ""))
            if not tg:
                self.send_json(401, {"ok": False, "error": "unauthorized"})
                return
            ch = get_or_clean_duo(tg["id"])
            self.send_json(200, {"ok": True, **duo_serialize(tg["id"], ch)})
            return
        if path == "/landing":
            html = (
                "<!doctype html><html lang=ar dir=rtl><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
                "<title>DiGa Coin</title><body style='margin:0;background:#05050c;color:#fff;font-family:system-ui;text-align:center;padding:48px 20px'>"
                "<h1 style='font-size:44px'>◈ DiGa Coin</h1><p style='color:#b8b8c8;font-size:18px'>تداول بالنقاط، شاهد إعلانات، واسحب USDT من 250,000 نقطة</p>"
                f"<a href='https://t.me/{BOT_USERNAME}' style='display:inline-block;margin-top:24px;background:linear-gradient(135deg,#7c3aed,#06b6d4);color:#fff;padding:16px 34px;border-radius:18px;font-weight:900;text-decoration:none;font-size:18px'>افتح البوت في تيليغرام</a></body></html>"
            )
            raw = html.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        if path in ("/", "/index.html"):
            here = os.path.dirname(os.path.abspath(__file__))
            cands = [os.path.join(here, n) for n in ("index.html", "diga_index_2127.html")] + sorted(glob.glob(os.path.join(here, "*.html")))
            p = next((c for c in cands if os.path.exists(c)), "")
            if p:
                with open(p, "rb") as f:
                    raw = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            else:
                self.send_json(404, {"ok": False, "error": "index_not_found"})
            return
        if path == "/api/leaderboard":
            weekly = "type=weekly" in self.path
            users = dict(load_all_users())

            def score(x):
                x = normalize(dict(x))
                return int(x.get("balance") or 0) - int(x.get("weekStartBalance") or 0) if weekly else int(x.get("balance") or 0)

            ranked = sorted(users.values(), key=score, reverse=True)[:25]
            self.send_json(200, {
                "ok": True,
                "weekly": weekly,
                "leaderboard": [
                    {
                        "name": display_user(u, str(u.get("user_id") or "")),
                        "username": norm_username(u.get("username")),
                        "balance": score(u),
                        "rank": rank_info(int(u.get("balance") or 0))["name"],
                        "league": league_info(normalize(dict(u))),
                        "badges": badges_info(u),
                        "level": level_info(u)["level"],
                    }
                    for u in ranked
                ],
            })
            return
        self.send_json(404, {"ok": False, "error": "not_found"})

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path == "/api/telegram-webhook":
            try:
                length = max(0, min(2 * 1024 * 1024, int(self.headers.get("Content-Length", "0"))))
            except Exception:
                length = 0
            raw_body = self.rfile.read(length) if length else b""
            handle_webhook(self, self.headers, raw_body)
            return

        tg = verify(self.headers.get("X-Telegram-Init-Data", ""))
        if not tg:
            self.send_json(401, {"ok": False, "error": "unauthorized"})
            return
        if not rate_allow(tg["id"], path):
            self.send_json(429, {"ok": False, "error": "rate_limited", "message": "⏳ تمهل قليلاً، حاول بعد ثوانٍ"})
            return
        idem_key = str(self.headers.get("X-Idempotency-Key") or "").strip()
        if idem_key:
            cached = idem_get(f"{tg['id']}:{idem_key}")
            if cached is not None:
                self.send_json(200, cached)
                return
        try:
            length = max(0, min(1024 * 1024, int(self.headers.get("Content-Length", "0"))))
        except Exception:
            length = 0
        try:
            body = json.loads(self.rfile.read(length).decode() or "{}") if length else {}
        except Exception:
            body = {}
        if not isinstance(body, dict):
            body = {}

        with user_lock(tg["id"]):
            users = load_all_users()
            u = get_user(users, tg["id"], tg["name"], username=tg.get("username") or "")
            if tg.get("username") and u.get("username") != tg.get("username"):
                u["username"] = tg.get("username")
                save_user(u, users)
            st = load_settings()
            if u.get("banned") and not is_admin_uid(tg["id"]):
                self.send_json(200, {"ok": False, "error": "banned", "message": "🚫 الحساب محظور"})
                return
            if st.get("maintenance") and not is_admin_uid(tg["id"]) and path not in ("/api/session",):
                self.send_json(200, {"ok": False, "error": "maintenance", "message": "🛠️ صيانة قصيرة، ارجع بعد قليل"})
                return

            if handle_post_route(self, path, body, tg, users, u, idem_key):
                return
            self.send_json(404, {"ok": False, "error": "not_found"})

    def send_and_cache(self, idem_key, uid, payload):
        if idem_key:
            idem_set(f"{uid}:{idem_key}", payload)
        self.send_json(200, payload)

    def reply(self, u, users, extra=None, save=True, idem_key=""):
        if save:
            save_user(u, users)
        p = {
            "ok": True,
            "user": u,
            "balance": int(u.get("balance") or 0),
            "rank": rank_info(u["balance"]),
            "spin": spin_info(u),
            "mysteryBox": box_info(u),
            "dailyChallenge": challenge_info(u),
            "achievements": achievements(u),
            "upgradeCosts": upgrade_costs(u),
            "nextCheckinReward": next_checkin(u),
            "level": level_info(u),
            "league": league_info(u),
            "badges": badges_info(u),
            "themes": themes_info(u),
            "friends": [{"name": display_user(x, str(x.get("user_id") or "")), "balance": int(x.get("balance") or 0)} for x in users.values() if str(x.get("referredBy") or "") == str(u.get("user_id"))][:30],
        }
        if extra:
            p.update(extra)
        self.send_and_cache(idem_key, u.get("user_id"), p)

    def fail(self, u, error, extra=None):
        p = {
            "ok": False,
            "error": error,
            "user": u,
            "balance": int(u.get("balance") or 0),
            "spin": spin_info(u),
            "mysteryBox": box_info(u),
            "dailyChallenge": challenge_info(u),
            "achievements": achievements(u),
            "upgradeCosts": upgrade_costs(u),
        }
        if extra:
            p.update(extra)
        self.send_json(200, p)


def setup_webhook():
    base = (os.environ.get("RENDER_EXTERNAL_URL") or os.environ.get("WEBHOOK_URL") or "").strip().rstrip("/")
    if not BOT_TOKEN or not base:
        return
    try:
        payload = {"url": base + "/api/telegram-webhook", "allowed_updates": ["message", "pre_checkout_query"]}
        if WEBHOOK_SECRET:
            payload["secret_token"] = WEBHOOK_SECRET
        data = json.dumps(payload).encode()
        urllib.request.urlopen(
            urllib.request.Request(
                f"https://api.telegram.org/bot{BOT_TOKEN}/setWebhook",
                data=data,
                headers={"Content-Type": "application/json"},
            ),
            timeout=10,
        )
    except Exception:
        pass


if __name__ == "__main__":
    print(f"[DiGa] port={PORT} supabase={'ON' if supa_on() else 'OFF'}")
    threading.Thread(target=setup_webhook, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
