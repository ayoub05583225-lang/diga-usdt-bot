import os
import json
import logging
import threading
import datetime
import random
from flask import Flask, request, jsonify
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    CallbackQueryHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

# --- الإعدادات ---
BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
ADMIN_ID = int(os.environ.get("ADMIN_ID", "5706639074"))
WEBAPP_URL = os.environ.get("WEBAPP_URL", "https://diga-miniapp.onrender.com").strip()
AD_LINK = os.environ.get("AD_LINK", "https://otieu.com/4/10754408").strip()

POINTS_PER_AD = 10
DAILY_AD_LIMIT = 25
POINTS_PER_USDT = 10000
MIN_WITHDRAW = 10000
START_BONUS = 50
REF_BONUS = 200

DB_FILE = "users.json"
db_lock = threading.Lock()

state = {
    "users": {},
    "daily_watched": {},
    "pending_withdraw": [],
}

logging.basicConfig(
    format="%(asctime)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)


def today_key() -> str:
    return datetime.date.today().isoformat()


def load_state():
    if not os.path.exists(DB_FILE):
        return
    try:
        with open(DB_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and "users" in data:
            state["users"] = {int(k): v for k, v in data.get("users", {}).items()}
            state["daily_watched"] = data.get("daily_watched", {})
            state["pending_withdraw"] = data.get("pending_withdraw", [])
    except Exception as e:
        logging.error(f"Failed to load DB: {e}")


def save_state():
    with db_lock:
        try:
            payload = {
                "users": {str(k): v for k, v in state["users"].items()},
                "daily_watched": state["daily_watched"],
                "pending_withdraw": state["pending_withdraw"],
            }
            tmp_path = f"{DB_FILE}.tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            os.replace(tmp_path, DB_FILE)
        except Exception as e:
            logging.error(f"Failed to save DB: {e}")


load_state()


def get_user(uid: int, username: str = "") -> dict:
    uid = int(uid)
    changed = False
    if uid not in state["users"]:
        state["users"][uid] = {
            "points": START_BONUS,
            "username": username or "",
            "referrals": 0,
            "referred_by": None,
            "total_earned": START_BONUS,
            "wallet": "",
            "tap_today": 0,
            "tasks_claimed": {
                "date": today_key(),
                "checkin": False,
                "tap100": False,
                "watch5": False,
            },
            "last_login": "",
            "streak": 0,
            "last_spin": "",
            "free_spins": 0,
            "energy_bonus": 0,
            "channel_claimed": False,
        }
        changed = True
    elif username and state["users"][uid].get("username") != username:
        state["users"][uid]["username"] = username
        changed = True

    if changed:
        save_state()
    return state["users"][uid]


def refresh_daily_user_data(u: dict) -> bool:
    t = today_key()
    claimed = u.get("tasks_claimed", {})
    if claimed.get("date") != t:
        u["tasks_claimed"] = {
            "date": t,
            "checkin": False,
            "tap100": False,
            "watch5": False,
        }
        u["tap_today"] = 0
        return True
    return False


def get_watched_today(uid: int) -> int:
    t = today_key()
    return int(state["daily_watched"].get(t, {}).get(str(uid), 0))


def add_watched_today(uid: int) -> int:
    t = today_key()
    if t not in state["daily_watched"]:
        state["daily_watched"][t] = {}
    key = str(uid)
    state["daily_watched"][t][key] = int(state["daily_watched"][t].get(key, 0)) + 1
    return state["daily_watched"][t][key]


def calc_level(total_earned: int) -> str:
    if total_earned >= 10000:
        return "الماسي 💎"
    if total_earned >= 5000:
        return "ذهبي 🥇"
    if total_earned >= 1000:
        return "فضي 🥈"
    return "برونزي 🥉"


# --- Flask API ---
app = Flask(__name__)


@app.after_request
def cors_headers(response):
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return response


@app.route("/")
def health():
    return jsonify({"status": "ok", "service": "DiGa USDT Bot & API"})


@app.route("/api/balance", methods=["GET", "OPTIONS"])
def api_balance():
    if request.method == "OPTIONS":
        return "", 204
    try:
        uid = int(request.args.get("user_id", "0"))
    except ValueError:
        uid = 0
    if uid <= 0:
        return jsonify({"points": 0, "usdt": 0})
    uname = request.args.get("username", "")
    u = get_user(uid, uname)
    return jsonify({
        "points": int(u["points"]),
        "usdt": round(int(u["points"]) / POINTS_PER_USDT, 4),
    })


@app.route("/api/profile", methods=["GET", "OPTIONS"])
def api_profile():
    if request.method == "OPTIONS":
        return "", 204
    try:
        uid = int(request.args.get("user_id", "0"))
    except ValueError:
        uid = 0
    if uid <= 0:
        return jsonify({"points": 0, "usdt": 0, "level": "برونزي 🥉", "streak": 0})

    uname = request.args.get("username", "")
    u = get_user(uid, uname)
    t = today_key()
    last_login = u.get("last_login", "")
    streak = int(u.get("streak", 0))
    changed = False

    if last_login != t:
        yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
        streak = (streak + 1) if last_login == yesterday else 1
        u["last_login"] = t
        u["streak"] = streak
        changed = True
        if streak % 7 == 0:
            u["points"] += 500
            u["total_earned"] += 500

    if refresh_daily_user_data(u) or changed:
        save_state()

    total = int(u.get("total_earned", 0))
    return jsonify({
        "points": int(u["points"]),
        "usdt": round(int(u["points"]) / POINTS_PER_USDT, 4),
        "level": calc_level(total),
        "total": total,
        "streak": streak,
        "username": u.get("username", ""),
    })


@app.route("/api/add", methods=["POST", "OPTIONS"])
def api_add():
    if request.method == "OPTIONS":
        return "", 204
    data = request.get_json(silent=True) or {}
    try:
        uid = int(data.get("user_id", 0))
        pts = int(data.get("points", 0))
    except (TypeError, ValueError):
        return jsonify({"ok": False})

    uname = str(data.get("username", "") or "")
    if uid <= 0 or pts <= 0 or pts > 50:
        return jsonify({"ok": False})

    u = get_user(uid, uname)
    refresh_daily_user_data(u)
    u["points"] += pts
    u["total_earned"] += pts
    u["tap_today"] = int(u.get("tap_today", 0)) + pts
    save_state()
    return jsonify({"ok": True, "points": int(u["points"])})


@app.route("/api/tasks", methods=["GET", "OPTIONS"])
def api_tasks():
    if request.method == "OPTIONS":
        return "", 204
    try:
        uid = int(request.args.get("user_id", "0"))
    except ValueError:
        uid = 0
    if uid <= 0:
        return jsonify([])

    u = get_user(uid)
    if refresh_daily_user_data(u):
        save_state()

    claimed = u["tasks_claimed"]
    watched = get_watched_today(uid)
    taps = int(u.get("tap_today", 0))

    return jsonify([
        {
            "id": "checkin",
            "title": "دخول يومي",
            "desc": "ادخل اليوم",
            "reward": 20,
            "progress": 1,
            "target": 1,
            "done": bool(claimed.get("checkin", False)),
        },
        {
            "id": "tap100",
            "title": "100 تكليكة",
            "desc": "كليكي 100 مرة على العملة",
            "reward": 50,
            "progress": min(taps, 100),
            "target": 100,
            "done": bool(claimed.get("tap100", False)),
        },
        {
            "id": "watch5",
            "title": "شاهد 5 إعلانات",
            "desc": "شاهد 5 إعلانات اليوم",
            "reward": 100,
            "progress": min(watched, 5),
            "target": 5,
            "done": bool(claimed.get("watch5", False)),
        },
    ])


@app.route("/api/claim", methods=["POST", "OPTIONS"])
def api_claim():
    if request.method == "OPTIONS":
        return "", 204
    data = request.get_json(silent=True) or {}
    try:
        uid = int(data.get("user_id", 0))
    except (TypeError, ValueError):
        return jsonify({"ok": False})

    tid = str(data.get("task_id", "") or "")
    uname = str(data.get("username", "") or "")
    if uid <= 0 or not tid:
        return jsonify({"ok": False})

    u = get_user(uid, uname)
    refresh_daily_user_data(u)
    claimed = u["tasks_claimed"]

    if claimed.get(tid):
        return jsonify({"ok": False, "msg": "already"})

    reward = 0
    eligible = False
    if tid == "checkin":
        eligible, reward = True, 20
    elif tid == "tap100" and int(u.get("tap_today", 0)) >= 100:
        eligible, reward = True, 50
    elif tid == "watch5" and get_watched_today(uid) >= 5:
        eligible, reward = True, 100

    if not eligible:
        return jsonify({"ok": False, "msg": "not_done"})

    claimed[tid] = True
    u["points"] += reward
    u["total_earned"] += reward
    save_state()
    return jsonify({"ok": True, "points": int(u["points"]), "reward": reward})


@app.route("/api/wheel", methods=["POST", "OPTIONS"])
def api_wheel():
    if request.method == "OPTIONS":
        return "", 204
    data = request.get_json(silent=True) or {}
    try:
        uid = int(data.get("user_id", 0))
    except (TypeError, ValueError):
        return jsonify({"ok": False})

    uname = str(data.get("username", "") or "")
    if uid <= 0:
        return jsonify({"ok": False})

    u = get_user(uid, uname)
    t = today_key()
    rewards = [5, 10, 20, 30, 50, 100, 500]
    free_spins = int(u.get("free_spins", 0))

    if free_spins > 0:
        u["free_spins"] = free_spins - 1
        win = random.choice(rewards)
        u["points"] += win
        u["total_earned"] += win
        save_state()
        return jsonify({"ok": True, "reward": win, "points": int(u["points"]), "type": "shop"})

    if u.get("last_spin") == t:
        return jsonify({"ok": False, "msg": "already"})

    win = random.choice(rewards)
    u["points"] += win
    u["total_earned"] += win
    u["last_spin"] = t
    save_state()
    return jsonify({"ok": True, "reward": win, "points": int(u["points"]), "type": "daily"})


@app.route("/api/shop", methods=["POST", "OPTIONS"])
def api_shop():
    if request.method == "OPTIONS":
        return "", 204
    data = request.get_json(silent=True) or {}
    try:
        uid = int(data.get("user_id", 0))
    except (TypeError, ValueError):
        return jsonify({"ok": False})

    item = str(data.get("item", "") or "")
    uname = str(data.get("username", "") or "")
    if uid <= 0:
        return jsonify({"ok": False})

    u = get_user(uid, uname)

    if item == "energy":
        if int(u["points"]) < 100:
            return jsonify({"ok": False, "msg": "not_enough"})
        u["points"] -= 100
        u["energy_bonus"] = int(u.get("energy_bonus", 0)) + 500
        save_state()
        return jsonify({"ok": True, "points": int(u["points"])})

    if item == "spin":
        if int(u["points"]) < 200:
            return jsonify({"ok": False, "msg": "not_enough"})
        u["points"] -= 200
        u["free_spins"] = int(u.get("free_spins", 0)) + 1
        save_state()
        return jsonify({"ok": True, "points": int(u["points"])})

    if item == "channel":
        if u.get("channel_claimed"):
            return jsonify({"ok": False, "msg": "already"})
        u["channel_claimed"] = True
        u["points"] += 100
        u["total_earned"] += 100
        save_state()
        return jsonify({"ok": True, "points": int(u["points"]), "reward": 100})

    return jsonify({"ok": False})


@app.route("/api/leaderboard", methods=["GET", "OPTIONS"])
def api_leaderboard():
    if request.method == "OPTIONS":
        return "", 204
    ranked = sorted(
        state["users"].items(),
        key=lambda item: int(item[1].get("points", 0)),
        reverse=True,
    )[:10]
    out = []
    for idx, (uid, u) in enumerate(ranked, start=1):
        pts = int(u.get("points", 0))
        out.append({
            "rank": idx,
            "username": u.get("username") or f"لاعب_{str(uid)[-4:]}",
            "points": pts,
            "usdt": round(pts / POINTS_PER_USDT, 4),
        })
    return jsonify(out)


def run_flask():
    port = int(os.environ.get("PORT", "10000"))
    app.run(host="0.0.0.0", port=port, use_reloader=False)


# --- Telegram Bot ---
def main_menu_keyboard() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton("🎮 العب DiGa", web_app=WebAppInfo(url=WEBAPP_URL))],
        [InlineKeyboardButton(f"🎬 شاهد إعلان +{POINTS_PER_AD}", callback_data="watch")],
        [
            InlineKeyboardButton("💰 رصيدي", callback_data="balance"),
            InlineKeyboardButton(f"👥 دعوة +{REF_BONUS}", callback_data="invite"),
        ],
        [InlineKeyboardButton("💸 سحب USDT", callback_data="withdraw")],
    ]
    return InlineKeyboardMarkup(rows)


async def safe_edit(query, text: str, reply_markup=None, parse_mode=None):
    try:
        await query.edit_message_text(
            text=text,
            reply_markup=reply_markup,
            parse_mode=parse_mode,
        )
    except Exception as e:
        logging.debug(f"edit_message_text ignored: {e}")


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    tg_user = update.effective_user
    if not tg_user or not update.message:
        return
    u = get_user(tg_user.id, tg_user.username or "")

    if context.args and context.args[0].startswith("ref_"):
        try:
            ref_id = int(context.args[0].replace("ref_", "", 1))
            if (
                ref_id != tg_user.id
                and ref_id in state["users"]
                and u.get("referred_by") is None
            ):
                u["referred_by"] = ref_id
                state["users"][ref_id]["points"] += REF_BONUS
                state["users"][ref_id]["referrals"] += 1
                state["users"][ref_id]["total_earned"] += REF_BONUS
                save_state()
        except ValueError:
            pass

    await update.message.reply_text(
        f"👋 مرحباً بك في *DiGa USDT*\n\n"
        f"🎁 رصيد البداية: *{START_BONUS}* نقطة\n"
        f"💱 كل *{POINTS_PER_USDT}* نقطة = *1 USDT*\n"
        f"👥 مكافأة الإحالة: *{REF_BONUS}* نقطة\n"
        f"💸 الحد الأدنى للسحب: *{MIN_WITHDRAW}* نقطة (1 USDT)",
        reply_markup=main_menu_keyboard(),
        parse_mode="Markdown",
    )


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not query or not query.from_user:
        return
    try:
        await query.answer()
    except Exception:
        pass

    tg_user = query.from_user
    u = get_user(tg_user.id, tg_user.username or "")
    action = query.data or ""

    if action == "watch":
        watched = get_watched_today(tg_user.id)
        if watched >= DAILY_AD_LIMIT:
            await safe_edit(
                query,
                f"⚠️ بلغت الحد اليومي ({DAILY_AD_LIMIT} إعلان). عد غداً.",
                reply_markup=main_menu_keyboard(),
            )
            return
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("👀 افتح الإعلان", url=AD_LINK)],
            [InlineKeyboardButton("✅ استلم النقاط", callback_data="claim_ad")],
            [InlineKeyboardButton("🔙 رجوع", callback_data="back")],
        ])
        await safe_edit(
            query,
            f"🎬 *إعلان {watched + 1}/{DAILY_AD_LIMIT}*\n\n"
            f"1. افتح رابط الإعلان وانتظر 20 ثانية\n"
            f"2. اضغط *استلم النقاط* للحصول على *{POINTS_PER_AD}* نقاط",
            reply_markup=kb,
            parse_mode="Markdown",
        )

    elif action == "claim_ad":
        watched = get_watched_today(tg_user.id)
        if watched >= DAILY_AD_LIMIT:
            await safe_edit(query, "⚠️ بلغت الحد اليومي للإعلانات.", reply_markup=main_menu_keyboard())
            return
        new_count = add_watched_today(tg_user.id)
        u["points"] += POINTS_PER_AD
        u["total_earned"] += POINTS_PER_AD
        save_state()
        usdt_val = int(u["points"]) / POINTS_PER_USDT
        await safe_edit(
            query,
            f"✅ تمت إضافة *{POINTS_PER_AD}* نقاط إلى رصيدك\n\n"
            f"💰 الرصيد: *{u['points']}* نقطة (*{usdt_val:.4f}* USDT)\n"
            f"🎬 إعلانات اليوم: *{new_count}/{DAILY_AD_LIMIT}*",
            reply_markup=main_menu_keyboard(),
            parse_mode="Markdown",
        )

    elif action == "balance":
        usdt_val = int(u["points"]) / POINTS_PER_USDT
        await safe_edit(
            query,
            f"💰 *تفاصيل رصيدك*\n\n"
            f"• النقاط الحالية: *{u['points']}*\n"
            f"• القيمة التقديرية: *{usdt_val:.4f} USDT*\n"
            f"• الإحالات: *{u['referrals']}*\n"
            f"• إجمالي المكتسب: *{u['total_earned']}* نقطة",
            reply_markup=main_menu_keyboard(),
            parse_mode="Markdown",
        )

    elif action == "invite":
        bot_uname = context.bot.username or "diga_usdt_bot"
        ref_link = f"https://t.me/{bot_uname}?start=ref_{tg_user.id}"
        await safe_edit(
            query,
            f"👥 *رابط الدعوة الخاص بك*\n\n`{ref_link}`\n\n"
            f"تربح *{REF_BONUS}* نقطة عن كل صديق ينضم عبر الرابط.",
            reply_markup=main_menu_keyboard(),
            parse_mode="Markdown",
        )

    elif action == "withdraw":
        if int(u["points"]) < MIN_WITHDRAW:
            await safe_edit(
                query,
                f"⚠️ الحد الأدنى للسحب هو *{MIN_WITHDRAW}* نقطة (1 USDT).\n"
                f"رصيدك الحالي: *{u['points']}* نقطة.",
                reply_markup=main_menu_keyboard(),
                parse_mode="Markdown",
            )
            return
        context.user_data["waiting_wallet"] = True
        await safe_edit(
            query,
            f"💸 *طلب سحب*\n\n"
            f"رصيدك: *{u['points']}* نقطة (*{int(u['points']) / POINTS_PER_USDT:.2f} USDT*)\n\n"
            f"أرسل الآن عنوان محفظة *USDT (TRC20)* الذي يبدأ بحرف `T`:",
            parse_mode="Markdown",
        )

    elif action.startswith("approve_") or action.startswith("reject_"):
        if tg_user.id != ADMIN_ID:
            await safe_edit(query, "❌ هذا الإجراء مخصص للأدمن فقط.")
            return
        try:
            wid = int(action.split("_", 1)[1])
        except ValueError:
            await safe_edit(query, "❌ رقم طلب غير صالح.")
            return

        if wid < 0 or wid >= len(state["pending_withdraw"]):
            await safe_edit(query, "❌ الطلب غير موجود.")
            return

        wd = state["pending_withdraw"][wid]
        if wd.get("status") != "pending":
            await safe_edit(query, f"ℹ️ تمت معالجة الطلب مسبقاً ({wd.get('status')}).")
            return

        target_uid = int(wd["user_id"])
        target_pts = int(wd["points"])
        target_label = f"@{wd['username']}" if wd.get("username") else str(target_uid)

        if action.startswith("approve_"):
            wd["status"] = "approved"
            save_state()
            await safe_edit(query, f"✅ تم تأكيد السحب #{wid} ({target_pts} نقطة) للمستخدم {target_label}.")
            try:
                await context.bot.send_message(
                    chat_id=target_uid,
                    text=(
                        f"🎉 تم قبول طلب السحب الخاص بك!\n"
                        f"💸 المبلغ: *{target_pts / POINTS_PER_USDT:.2f} USDT*\n"
                        f"👛 المحفظة: `{wd['wallet']}`"
                    ),
                    parse_mode="Markdown",
                )
            except Exception:
                pass
        else:
            wd["status"] = "rejected"
            ru = get_user(target_uid)
            ru["points"] += target_pts
            save_state()
            await safe_edit(query, f"❌ تم رفض السحب #{wid} وإرجاع {target_pts} نقطة إلى {target_label}.")
            try:
                await context.bot.send_message(
                    chat_id=target_uid,
                    text=f"❌ تم رفض طلب السحب وأُعيدت *{target_pts}* نقطة إلى رصيدك.",
                    parse_mode="Markdown",
                )
            except Exception:
                pass

    elif action == "back":
        await safe_edit(query, "القائمة الرئيسية:", reply_markup=main_menu_keyboard())


async def on_text_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.user_data.get("waiting_wallet"):
        return
    if not update.message or not update.effective_user:
        return

    wallet = (update.message.text or "").strip()
    tg_user = update.effective_user
    u = get_user(tg_user.id, tg_user.username or "")

    if not wallet.startswith("T") or len(wallet) < 30:
        await update.message.reply_text(
            "❌ عنوان TRC20 غير صحيح، يجب أن يبدأ بحرف `T`. أرسل العنوان مجدداً:",
            parse_mode="Markdown",
        )
        return

    if int(u["points"]) < MIN_WITHDRAW:
        context.user_data["waiting_wallet"] = False
        await update.message.reply_text("⚠️ رصيدك أقل من الحد الأدنى للسحب.", reply_markup=main_menu_keyboard())
        return

    pts = int(u["points"])
    u["points"] = 0
    u["wallet"] = wallet

    wid = len(state["pending_withdraw"])
    state["pending_withdraw"].append({
        "id": wid,
        "user_id": tg_user.id,
        "username": tg_user.username or "",
        "points": pts,
        "wallet": wallet,
        "status": "pending",
    })
    save_state()
    context.user_data["waiting_wallet"] = False

    await update.message.reply_text(
        f"✅ تم تسجيل طلب السحب #{wid}\n"
        f"💸 المبلغ: *{pts / POINTS_PER_USDT:.2f} USDT*\n"
        f"👛 المحفظة: `{wallet}`\n\n"
        f"⏳ بانتظار مراجعة الأدمن.",
        reply_markup=main_menu_keyboard(),
        parse_mode="Markdown",
    )

    if ADMIN_ID:
        kb = InlineKeyboardMarkup([[
            InlineKeyboardButton("✅ قبول", callback_data=f"approve_{wid}"),
            InlineKeyboardButton("❌ رفض وإرجاع النقاط", callback_data=f"reject_{wid}"),
        ]])
        uname_display = f"@{tg_user.username}" if tg_user.username else "بدون يوزر"
        try:
            await context.bot.send_message(
                chat_id=ADMIN_ID,
                text=(
                    f"🔔 *طلب سحب جديد #{wid}*\n\n"
                    f"• المستخدم: {uname_display} (`{tg_user.id}`)\n"
                    f"• النقاط: *{pts}* (*{pts / POINTS_PER_USDT:.2f} USDT*)\n"
                    f"• المحفظة: `{wallet}`"
                ),
                reply_markup=kb,
                parse_mode="Markdown",
            )
        except Exception as e:
            logging.error(f"Failed to notify admin: {e}")


async def cmd_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.effective_user:
        return
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("❌ هذا الأمر مخصص للأدمن فقط.")
        return

    pending = [w for w in state["pending_withdraw"] if w.get("status") == "pending"]
    if not pending:
        await update.message.reply_text("✅ لا توجد طلبات سحب معلقة حالياً.")
        return

    lines = [f"📋 *الطلبات المعلقة ({len(pending)}):*\n"]
    for w in pending:
        label = f"@{w['username']}" if w.get("username") else str(w["user_id"])
        lines.append(
            f"#{w['id']} | {label} | *{w['points']}* نقطة ({int(w['points']) / POINTS_PER_USDT:.2f} USDT) | `{w['wallet']}`"
        )
    await update.message.reply_text("\n".join(lines), parse_mode="Markdown")


def main():
    if not BOT_TOKEN:
        logging.error("BOT_TOKEN environment variable is missing.")
        return

    threading.Thread(target=run_flask, daemon=True).start()

    tg_app = ApplicationBuilder().token(BOT_TOKEN).build()
    tg_app.add_handler(CommandHandler("start", cmd_start))
    tg_app.add_handler(CommandHandler("admin", cmd_admin))
    tg_app.add_handler(CallbackQueryHandler(on_callback))
    tg_app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text_message))

    logging.info("Starting DiGa USDT Bot & API...")
    tg_app.run_polling(drop_pending_updates=True, stop_signals=None)


if __name__ == "__main__":
    main()
