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
    if not tg_user:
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
    if not query:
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
                 = random.choice(rewards)
        u["points"] += r
        u["total_earned"] += r
        save_db()
        return jsonify({"ok": True, "reward": r, "points": u["points"], "type": "shop"})

    if u.get("last_spin") == t:
        return jsonify({"ok": False, "msg": "already"})

    r = random.choice(rewards)
    u["points"] += r
    u["total_earned"] += r
    u["last_spin"] = t
    save_db()
    return jsonify({"ok": True, "reward": r, "points": u["points"], "type": "daily"})


@flask_app.route("/api/shop", methods=["POST", "OPTIONS"])
def api_shop():
    if request.method == "OPTIONS":
        return jsonify({"ok": True})
    try:
        data = request.get_json(force=True) or {}
        uid = int(data.get("user_id", 0))
        item = data.get("item", "")
        uname = data.get("username", "")
    except Exception:
        return jsonify({"ok": False})

    if uid <= 0:
        return jsonify({"ok": False})

    u = get_user(uid, uname)

    if item == "energy":
        if u["points"] < 100:
            return jsonify({"ok": False, "msg": "not_enough"})
        u["points"] -= 100
        u["energy_bonus"] = int(u.get("energy_bonus", 0)) + 500
        save_db()
        return jsonify({"ok": True, "points": u["points"]})

    if item == "spin":
        if u["points"] < 200:
            return jsonify({"ok": False, "msg": "not_enough"})
        u["points"] -= 200
        u["free_spins"] = int(u.get("free_spins", 0)) + 1
        save_db()
        return jsonify({"ok": True, "points": u["points"]})

    if item == "channel":
        if u.get("channel_claimed"):
            return jsonify({"ok": False, "msg": "already"})
        u["channel_claimed"] = True
        u["points"] += 100
        u["total_earned"] += 100
        save_db()
        return jsonify({"ok": True, "points": u["points"], "reward": 100})

    return jsonify({"ok": False})


@flask_app.route("/api/leaderboard")
def api_leaderboard():
    try:
        sorted_users = sorted(users_db.items(), key=lambda x: x[1].get("points", 0), reverse=True)[:10]
        result = []
        for i, (uid, u) in enumerate(sorted_users, 1):
            pts = int(u.get("points", 0))
            result.append({
                "rank": i,
                "username": u.get("username") or f"لاعب {str(uid)[-4:]}",
                "points": pts,
                "usdt": round(pts / POINTS_PER_USDT, 4),
            })
        return jsonify(result)
    except Exception:
        return jsonify([])


def run_web():
    port = int(os.environ.get("PORT", 10000))
    flask_app.run(host="0.0.0.0", port=port, use_reloader=False)


def main_menu():
    keyboard = [
        [InlineKeyboardButton("🎮 العب DiGa", web_app=WebAppInfo(url=WEBAPP_URL))],
        [InlineKeyboardButton("🎬 شاهد إعلان +10 نقاط", callback_data="watch")],
        [
            InlineKeyboardButton("💰 رصيدي", callback_data="balance"),
            InlineKeyboardButton("👥 دعوة +200", callback_data="invite"),
        ],
        [InlineKeyboardButton("💸 سحب USDT", callback_data="withdraw")],
    ]
    return InlineKeyboardMarkup(keyboard)


async def safe_edit(query, text, reply_markup=None, parse_mode=None):
    try:
        await query.edit_message_text(text=text, reply_markup=reply_markup, parse_mode=parse_mode)
    except Exception as e:
        logging.warning(f"edit_message_text skipped: {e}")


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    args = context.args
    u = get_user(user.id, user.username or "")
    if args and args[0].startswith("ref_"):
        try:
            ref_id = int(args[0].replace("ref_", ""))
            if ref_id != user.id and ref_id in users_db and not u.get("referred_by"):
                u["referred_by"] = ref_id
                users_db[ref_id]["points"] += REF_BONUS
                users_db[ref_id]["referrals"] += 1
                users_db[ref_id]["total_earned"] += REF_BONUS
                save_db()
        except Exception:
            pass
    await update.message.reply_text(
        f"👋 مرحبا بيك في *DiGa USDT*\n\n"
        f"🎁 ربحت {START_BONUS} نقطة هدية!\n\n"
        f"🎬 شاهد إعلانات واجمع نقاط\n"
        f"💱 كل {POINTS_PER_USDT} نقطة = 1 USDT\n"
        f"👥 ادعي صحابك واربح {REF_BONUS} نقطة\n"
        f"💸 اسحب كي توصل 1 USDT",
        reply_markup=main_menu(),
        parse_mode="Markdown",
    )


async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    try:
        await query.answer()
    except Exception:
        pass

    user = query.from_user
    u = get_user(user.id, user.username or "")
    data = query.data

    if data == "watch":
        watched = get_daily_ad_count(user.id)
        if watched >= DAILY_LIMIT:
            await safe_edit(query, f"⚠️ وصلت للحد اليومي ({DAILY_LIMIT} إعلان). ارجع غدوة!", reply_markup=main_menu())
            return
        link = MONETAG_LINK if watched % 2 == 0 else ADSTERRA_LINK
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("👀 افتح الإعلان", url=link)],
            [InlineKeyboardButton("✅ شفت الإعلان، اعطيني نقاطي", callback_data="claim")],
            [InlineKeyboardButton("🔙 رجوع", callback_data="back")],
        ])
        await safe_edit(
            query,
            f"🎬 *إعلان رقم {watched + 1}/{DAILY_LIMIT}*\n\n"
            f"1. اضغط افتح الإعلان\n"
            f"2. استنى 20 ثانية\n"
            f"3. ارجع واضغط شفت الإعلان\n\n"
            f"راح تربح {POINTS_PER_AD} نقاط",
            reply_markup=kb,
            parse_mode="Markdown",
        )

    elif data == "claim":
        watched = get_daily_ad_count(user.id)
        if watched >= DAILY_LIMIT:
            await safe_edit(query, "⚠️ وصلت للحد اليومي!", reply_markup=main_menu())
            return
        new_count = inc_daily_ad_count(user.id)
        u["points"] += POINTS_PER_AD
        u["total_earned"] += POINTS_PER_AD
        save_db()
        usdt = u["points"] / POINTS_PER_USDT
        await safe_edit(
            query,
            f"✅ مبروك! ربحت {POINTS_PER_AD} نقاط\n\n"
            f"💰 رصيدك: {u['points']} نقطة = {usdt:.4f} USDT\n"
            f"🎬 شاهدت اليوم: {new_count}/{DAILY_LIMIT}",
            reply_markup=main_menu(),
        )

    elif data == "balance":
        usdt = u["points"] / POINTS_PER_USDT
        await safe_edit(
            query,
            f"💰 *رصيدك*\n\n"
            f"🔹 النقاط: {u['points']}\n"
            f"🔹 بالـ USDT: {usdt:.4f} USDT\n"
            f"🔹 دعوت: {u['referrals']} شخص\n"
            f"🔹 مجموع أرباحك: {u['total_earned']} نقطة",
            reply_markup=main_menu(),
            parse_mode="Markdown",
        )

    elif data == "invite":
        bot_username = context.bot.username
        link = f"https://t.me/{bot_username}?start=ref_{user.id}"
        await safe_edit(
            query,
            f"👥 *دعوة الأصدقاء*\n\n"
            f"ابعث هاذ الرابط:\n`{link}`\n\n"
            f"تربح {REF_BONUS} نقطة على كل واحد.",
            reply_markup=main_menu(),
            parse_mode="Markdown",
        )

    elif data == "withdraw":
        if u["points"] < MIN_WITHDRAW:
            await safe_edit(
                query,
                f"⚠️ مازال ما وصلتش.\nرصيدك: {u['points']} / {MIN_WITHDRAW} نقطة (1 USDT)",
                reply_markup=main_menu(),
            )
            return
        await safe_edit(
            query,
            f"💸 *طلب سحب*\n\n"
            f"رصيدك: {u['points']} نقطة = {u['points'] / POINTS_PER_USDT:.2f} USDT\n\n"
            f"ابعث عنوان محفظتك USDT TRC20 (يبدا بـ T...):",
            parse_mode="Markdown",
        )
        context.user_data["waiting_wallet"] = True

    elif data.startswith("approve_") or data.startswith("reject_"):
        if user.id != ADMIN_ID:
            await safe_edit(query, "❌ انت ماشي آدمن")
            return
        try:
            wid = int(data.split("_")[1])
        except Exception:
            await safe_edit(query, "طلب غير صالح")
            return
        if wid < 0 or wid >= len(pending_withdraw):
            await safe_edit(query, "طلب غير موجود")
            return
        wd = pending_withdraw[wid]
        if wd["status"] != "pending":
            await safe_edit(query, f"هاذ الطلب تم معالجتو: {wd['status']}")
            return
        if data.startswith("approve_"):
            wd["status"] = "approved"
            save_db()
            await safe_edit(query, f"✅ وافقت على سحب #{wid} - {wd['points']} نقطة لـ @{wd['username'] or wd['user_id']}")
            try:
                await context.bot.send_message(
                    chat_id=wd["user_id"],
                    text=f"🎉 مبروك! تم قبول سحبك!\n💸 {wd['points'] / POINTS_PER_USDT:.2f} USDT راح يوصلوك لـ {wd['wallet']} قريبا",
                )
            except Exception:
                pass
        else:
            wd["status"] = "rejected"
            ru = get_user(wd["user_id"])
            ru["points"] += wd["points"]
            save_db()
            await safe_edit(query, f"❌ رفضت سحب #{wid} - رجعت {wd['points']} نقطة لـ @{wd['username'] or wd['user_id']}")
            try:
                await context.bot.send_message(
                    chat_id=wd["user_id"],
                    text=f"❌ تم رفض طلب السحب تاعك. النقاط رجعولك: {wd['points']}",
                )
            except Exception:
                pass

    elif data == "back":
        await safe_edit(query, "اختر من الأسفل:", reply_markup=main_menu())


async def handle_wallet(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.user_data.get("waiting_wallet"):
        return
    wallet = update.message.text.strip()
    user = update.effective_user
    u = get_user(user.id, user.username or "")
    if not wallet.startswith("T") or len(wallet) < 30:
        await update.message.reply_text("❌ العنوان غالط، لازم يبدا بـ T. عاود ابعثو:")
        return
    if u["points"] < MIN_WITHDRAW:
        context.user_data["waiting_wallet"] = False
   u["free_spins"] = free - 1
        r = random.choice(rewards)
        u["points"] += r
        u["total_earned"] += r
        save_db()
        return jsonify({"ok": True, "reward": r, "points": u["points"], "type": "shop"})

    if u.get("last_spin") == t:
        return jsonify({"ok": False, "msg": "already"})

    r = random.choice(rewards)
    u["points"] += r
    u["total_earned"] += r
    u["last_spin"] = t
    save_db()
    return jsonify({"ok": True, "reward": r, "points": u["points"], "type": "daily"})


@flask_app.route("/api/shop", methods=["POST"])
def api_shop():
    try:
        data = request.get_json(force=True) or {}
        uid = int(data.get("user_id", 0))
        item = data.get("item", "")
        uname = data.get("username", "")
    except Exception:
        return jsonify({"ok": False})

    if uid <= 0:
        return jsonify({"ok": False})

    u = get_user(uid, uname)

    if item == "energy":
        if u["points"] < 100:
            return jsonify({"ok": False, "msg": "not_enough"})
        u["points"] -= 100
        u["energy_bonus"] = int(u.get("energy_bonus", 0)) + 500
        save_db()
        return jsonify({"ok": True, "points": u["points"]})

    if item == "spin":
        if u["points"] < 200:
            return jsonify({"ok": False, "msg": "not_enough"})
        u["points"] -= 200
        u["free_spins"] = int(u.get("free_spins", 0)) + 1
        save_db()
        return jsonify({"ok": True, "points": u["points"]})

    if item == "channel":
        if u.get("channel_claimed"):
            return jsonify({"ok": False, "msg": "already"})
        u["channel_claimed"] = True
        u["points"] += 100
        u["total_earned"] += 100
        save_db()
        return jsonify({"ok": True, "points": u["points"], "reward": 100})

    return jsonify({"ok": False})


@flask_app.route("/api/leaderboard")
def api_leaderboard():
    try:
        sorted_users = sorted(users_db.items(), key=lambda x: x[1].get("points", 0), reverse=True)[:10]
        result = []
        for i, (uid, u) in enumerate(sorted_users, 1):
            pts = int(u.get("points", 0))
            result.append({
                "rank": i,
                "username": u.get("username") or f"لاعب {str(uid)[-4:]}",
                "points": pts,
                "usdt": round(pts / POINTS_PER_USDT, 4),
            })
        return jsonify(result)
    except Exception:
        return jsonify([])


def run_web():
    port = int(os.environ.get("PORT", 10000))
    flask_app.run(host="0.0.0.0", port=port, use_reloader=False)


def main_menu():
    keyboard = [
        [InlineKeyboardButton("🎮 العب DiGa", web_app=WebAppInfo(url=WEBAPP_URL))],
        [InlineKeyboardButton("🎬 شاهد إعلان +10 نقاط", callback_data="watch")],
        [InlineKeyboardButton("💰 رصيدي", callback_data="balance"), InlineKeyboardButton("👥 دعوة +200", callback_data="invite")],
        [InlineKeyboardButton("💸 سحب USDT", callback_data="withdraw")],
    ]
    return InlineKeyboardMarkup(keyboard)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    args = context.args
    u = get_user(user.id, user.username or "")
    if args and args[0].startswith("ref_"):
        try:
            ref_id = int(args[0].replace("ref_", ""))
            if ref_id != user.id and ref_id in users_db and not u.get("referred_by"):
                u["referred_by"] = ref_id
                users_db[ref_id]["points"] += REF_BONUS
                users_db[ref_id]["referrals"] += 1
                users_db[ref_id]["total_earned"] += REF_BONUS
                save_db()
        except Exception:
            pass
    await update.message.reply_text(
        f"👋 مرحبا بيك في *DiGa USDT*\n\n"
        f"🎁 ربحت {START_BONUS} نقطة هدية!\n\n"
        f"🎬 شاهد إعلانات واجمع نقاط\n"
        f"💱 كل {POINTS_PER_USDT} نقطة = 1 USDT\n"
        f"👥 ادعي صحابك واربح {REF_BONUS} نقطة\n"
        f"💸 اسحب كي توصل 1 USDT",
        reply_markup=main_menu(),
        parse_mode="Markdown",
    )


async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user = query.from_user
    u = get_user(user.id, user.username or "")
    data = query.data

    if data == "watch":
        watched = get_daily_ad_count(user.id)
        if watched >= DAILY_LIMIT:
            await query.edit_message_text(f"⚠️ وصلت للحد اليومي ({DAILY_LIMIT} إعلان). ارجع غدوة!", reply_markup=main_menu())
            return
        link = MONETAG_LINK if watched % 2 == 0 else ADSTERRA_LINK
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("👀 افتح الإعلان", url=link)],
            [InlineKeyboardButton("✅ شفت الإعلان، اعطيني نقاطي", callback_data="claim")],
            [InlineKeyboardButton("🔙 رجوع", callback_data="back")],
        ])
        await query.edit_message_text(
            f"🎬 *إعلان رقم {watched + 1}/{DAILY_LIMIT}*\n\n"
            f"1. اضغط افتح الإعلان\n"
            f"2. استنى 20 ثانية\n"
            f"3. ارجع واضغط شفت الإعلان\n\n"
            f"راح تربح {POINTS_PER_AD} نقاط",
            reply_markup=kb,
            parse_mode="Markdown",
        )

    elif data == "claim":
        watched = get_daily_ad_count(user.id)
        if watched >= DAILY_LIMIT:
            await query.edit_message_text("⚠️ وصلت للحد اليومي!", reply_markup=main_menu())
            return
        new_count = inc_daily_ad_count(user.id)
        u["points"] += POINTS_PER_AD
        u["total_earned"] += POINTS_PER_AD
        save_db()
        usdt = u["points"] / POINTS_PER_USDT
        await query.edit_message_text(
            f"✅ مبروك! ربحت {POINTS_PER_AD} نقاط\n\n"
            f"💰 رصيدك: {u['points']} نقطة = {usdt:.4f} USDT\n"
            f"🎬 شاهدت اليوم: {new_count}/{DAILY_LIMIT}",
            reply_markup=main_menu(),
        )

    elif data == "balance":
        usdt = u["points"] / POINTS_PER_USDT
        await query.edit_message_text(
            f"💰 *رصيدك*\n\n"
            f"🔹 النقاط: {u['points']}\n"
            f"🔹 بالـ USDT: {usdt:.4f} USDT\n"
            f"🔹 دعوت: {u['referrals']} شخص\n"
            f"🔹 مجموع أرباحك: {u['total_earned']} نقطة",
            reply_markup=main_menu(),
            parse_mode="Markdown",
        )

    elif data == "invite":
        bot_username = context.bot.username
        link = f"https://t.me/{bot_username}?start=ref_{user.id}"
        await query.edit_message_text(
            f"👥 *دعوة الأصدقاء*\n\n"
            f"ابعث هاذ الرابط:\n`{link}`\n\n"
            f"تربح {REF_BONUS} نقطة على كل واحد.",
            reply_markup=main_menu(),
            parse_mode="Markdown",
        )

    elif data == "withdraw":
        if u["points"] < MIN_WITHDRAW:
            await query.edit_message_text(
                f"⚠️ مازال ما وصلتش.\nرصيدك: {u['points']} / {MIN_WITHDRAW} نقطة (1 USDT)",
                reply_markup=main_menu(),
            )
            return
        await query.edit_message_text(
            f"💸 *طلب سحب*\n\n"
            f"رصيدك: {u['points']} نقطة = {u['points'] / POINTS_PER_USDT:.2f} USDT\n\n"
            f"ابعث عنوان محفظتك USDT TRC20 (يبدا بـ T...):",
            parse_mode="Markdown",
        )
        context.user_data["waiting_wallet"] = True

    elif data.startswith("approve_") or data.startswith("reject_"):
        if user.id != ADMIN_ID:
            await query.edit_message_text("❌ انت ماشي آدمن")
            return
        try:
            wid = int(data.split("_")[1])
        except Exception:
            await query.edit_message_text("طلب غير صالح")
            return
        if wid < 0 or wid >= len(pending_withdraw):
            await query.edit_message_text("طلب غير موجود")
            return
        wd = pending_withdraw[wid]
        if wd["status"] != "pending":
            await query.edit_message_text(f"هاذ الطلب تم معالجتو: {wd['status']}")
            return
        if data.startswith("approve_"):
            wd["status"] = "approved"
            save_db()
            await query.edit_message_text(f"✅ وافقت على سحب #{wid} - {wd['points']} نقطة لـ @{wd['username'] or wd['user_id']}")
            try:
                await context.bot.send_message(
                    chat_id=wd["user_id"],
                    text=f"🎉 مبروك! تم قبول سحبك!\n💸 {wd['points'] / POINTS_PER_USDT:.2f} USDT راح يوصلوك لـ {wd['wallet']} قريبا",
                )
            except Exception:
                pass
        else:
            wd["status"] = "rejected"
            ru = get_user(wd["user_id"])
            ru["points"] += wd["points"]
            save_db()
            await query.edit_message_text(f"❌ رفضت سحب #{wid} - رجعت {wd['points']} نقطة لـ @{wd['username'] or wd['user_id']}")
            try:
                await context.bot.send_message(
                    chat_id=wd["user_id"],
                    text=f"❌ تم رفض طلب السحب تاعك. النقاط رجعولك: {wd['points']}",
                )
            except Exception:
                pass

    elif data == "back":
        await query.edit_message_text("اختر من الأسفل:", reply_markup=main_menu())


async def handle_wallet(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.user_data.get("waiting_wallet"):
        return
    wallet = update.message.text.strip()
    user = update.effective_user
    u = get_user(user.id, user.username or "")
    if not wallet.startswith("T") or len(wallet) < 30:
        await update.message.reply_text("❌ العنوان غالط، لازم يبدا بـ T. عاود ابعثو:")
        return
    if u["points"] < MIN_WITHDRAW:
        context.user_data["waiting_wallet"] = False
        await update.message.reply_text("⚠️ رصيدك أقل من الحد الأدنى للسحب.", reply_markup=main_menu())
        return

    pts = u["points"]
    u["points"] = 0
    u["wallet"] = wallet
    wid = len(pending_withdraw)
    pending_withdraw.append({
        "id": wid,
        "user_id": user.id,
        "username": user.username or "",
        "points": pts,
       sonify({"ok":False})

@flask_app.route('/api/leaderboard')
def api_leaderboard():
    try:
        sorted_users = sorted(users_db.items(), key=lambda x: x[1].get("points", 0), reverse=True)[:10]
        result = []
        for i, (uid, u) in enumerate(sorted_users, 1):
            result.append({"rank": i, "username": u.get("username") or f"لاعب {str(uid)[-4:]}", "points": u.get("points", 0), "usdt": round(u.get("points", 0) / POINTS_PER_USDT, 4)})
        return jsonify(result)
    except Exception:
        return jsonify([])

def run_web():
    port = int(os.environ.get("PORT", 10000))
    flask_app.run(host='0.0.0.0', port=port)

threading.Thread(target=run_web, daemon=True).start()

def main_menu():
    keyboard = [
        [InlineKeyboardButton("🎮 العب DiGa", web_app=WebAppInfo(url=WEBAPP_URL))],
        [InlineKeyboardButton("🎬 شاهد إعلان +10 نقاط", callback_data="watch")],
        [InlineKeyboardButton("💰 رصيدي", callback_data="balance"), InlineKeyboardButton("👥 دعوة +200", callback_data="invite")],
        [InlineKeyboardButton("💸 سحب USDT", callback_data="withdraw")],
    ]
    return InlineKeyboardMarkup(keyboard)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    args = context.args
    u = get_user(user.id, user.username or "")
    if args and args[0].startswith("ref_"):
        try:
            ref_id = int(args[0].replace("ref_", ""))
            if ref_id != user.id and ref_id in users_db:
                users_db[ref_id]["points"] += REF_BONUS
                users_db[ref_id]["referrals"] += 1
                users_db[ref_id]["total_earned"] += REF_BONUS
                save_db()
        except Exception:
            pass
    await update.message.reply_text(f"👋 مرحبا بيك في *DiGa USDT*\n\n🎁 ربحت {START_BONUS} نقطة هدية!\n\n🎬 شاهد إعلانات واجمع نقاط\n💱 كل {POINTS_PER_USDT} نقطة = 1 USDT\n👥 ادعي صحابك واربح {REF_BONUS} نقطة\n💸 اسحب كي توصل 1 USDT", reply_markup=main_menu(), parse_mode="Markdown")

async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user = query.from_user
    u = get_user(user.id, user.username or "")
    data = query.data
    if data == "watch":
        today = daily_watched.get(user.id, 0)
        if today >= DAILY_LIMIT:
            await query.edit_message_text(f"⚠️ وصلت للحد اليومي ({DAILY_LIMIT} إعلان). ارجع غدوة!", reply_markup=main_menu())
            return
        link = MONETAG_LINK if today % 2 == 0 else ADSTERRA_LINK
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("👀 افتح الإعلان", url=link)],[InlineKeyboardButton("✅ شفت الإعلان، اعطيني نقاطي", callback_data="claim")],[InlineKeyboardButton("🔙 رجوع", callback_data="back")]])
        await query.edit_message_text(f"🎬 *إعلان رقم {today+1}/{DAILY_LIMIT}*\n\n1. اضغط افتح الإعلان\n2. استنى 20 ثانية\n3. ارجع واضغط شفت الإعلان\n\nراح تربح {POINTS_PER_AD} نقاط", reply_markup=kb, parse_mode="Markdown")
    elif data == "claim":
        today = daily_watched.get(user.id, 0)
        if today >= DAILY_LIMIT:
            await query.edit_message_text("⚠️ وصلت للحد اليومي!", reply_markup=main_menu())
            return
        daily_watched[user.id] = today + 1
        u["points"] += POINTS_PER_AD
        u["total_earned"] += POINTS_PER_AD
        save_db()
        usdt = u["points"] / POINTS_PER_USDT
        await query.edit_message_text(f"✅ مبروك! ربحت {POINTS_PER_AD} نقاط\n\n💰 رصيدك: {u['points']} نقطة = {usdt:.4f} USDT\n🎬 شاهدت اليوم: {today+1}/{DAILY_LIMIT}", reply_markup=main_menu())
    elif data == "balance":
        usdt = u["points"] / POINTS_PER_USDT
        await query.edit_message_text(f"💰 *رصيدك*\n\n🔹 النقاط: {u['points']}\n🔹 بالـ USDT: {usdt:.4f} USDT\n🔹 دعوت: {u['referrals']} شخص\n🔹 مجموع أرباحك: {u['total_earned']} نقطة", reply_markup=main_menu(), parse_mode="Markdown")
    elif data == "invite":
        bot_username = context.bot.username
        link = f"https://t.me/{bot_username}?start=ref_{user.id}"
        await query.edit_message_text(f"👥 *دعوة الأصدقاء*\n\nابعث هاذ الرابط:\n`{link}`\n\nتربح {REF_BONUS} نقطة على كل واحد.", reply_markup=main_menu(), parse_mode="Markdown")
    elif data == "withdraw":
        if u["points"] < MIN_WITHDRAW:
            await query.edit_message_text(f"⚠️ مازال ما وصلتش.\nرصيدك: {u['points']} / {MIN_WITHDRAW} نقطة (1 USDT)", reply_markup=main_menu())
            return
        await query.edit_message_text(f"💸 *طلب سحب*\n\nرصيدك: {u['points']} نقطة = {u['points']/POINTS_PER_USDT:.2f} USDT\n\nابعث عنوان محفظتك USDT TRC20 (يبدا بـ T...):", parse_mode="Markdown")
        context.user_data["waiting_wallet"] = True
    elif data.startswith("approve_") or data.startswith("reject_"):
        if user.id != ADMIN_ID:
            await query.edit_message_text("❌ انت ماشي آدمن")
            return
        wid = int(data.split("_")[1])
        if wid >= len(pending_withdraw):
            await query.edit_message_text("طلب غير موجود")
            return
        wd = pending_withdraw[wid]
        if wd["status"] != "pending":
            await query.edit_message_text(f"هاذ الطلب تم معالجتو: {wd['status']}")
            return
        if data.startswith("approve_"):
            wd["status"] = "approved"
            save_db()
            await query.edit_message_text(f"✅ وافقت على سحب #{wid} - {wd['points']} نقطة لـ @{wd['username']}")
            try:
                await context.bot.send_message(chat_id=wd["user_id"], text=f"🎉 مبروك! تم قبول سحبك!\n💸 {wd['points']/POINTS_PER_USDT:.2f} USDT راح يوصلوك لـ {wd['wallet']} قريبا")
            except Exception:
                pass
        else:
            wd["status"] = "rejected"
            # return points
            ru = get_user(wd["user_id"])
            ru["points"] += wd["points"]
            save_db()
            await query.edit_message_text(f"❌ رفضت سحب #{wid} - رجعت {wd['points']} نقطة لـ @{wd['username']}")
            try:
                await context.bot.send_message(chat_id=wd["user_id"], text=f"❌ تم رفض طلب السحب تاعك. النقاط رجعولك: {wd['points']}")
            except Exception:
                pass
        return
    elif data == "back":
        await query.edit_message_text("اختر من الأسفل:", reply_markup=main_menu())

async def handle_wallet(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.user_data.get("waiting_wallet"):
        return
    wallet = update.message.text.strip()
    user = update.effective_user
    u = get_user(user.id)
    if not wallet.startswith("T") or len(wallet) < 30:
        await update.message.reply_text("❌ العنوان غالط، لازم يبدا بـ T. عاود ابعثو:")
        return
    wid = len(pending_withdraw)
    pending_withdraw.append({"id": wid, "user_id": user.id, "username": user.username, "points": u["points"], "wallet": wallet, "status": "pending"})
    pts = u["points"]
    u["points"] = 0
    save_db()
    context.user_data["waiting_wallet"] = False
    await update.message.reply_text(f"✅ طلبك تسجل!\n💸 {pts/POINTS_PER_USDT:.2f} USDT راح يوصلوك لـ:\n`{wallet}`\n\n⏳ استنى الآدمن يوافق", reply_markup=main_menu(), parse_mode="Markdown")
    # Notify admin
    if ADMIN_ID:
        try:
            kb = InlineKeyboardMarkup([[InlineKeyboardButton("✅ وافق - تم الدفع", callback_data=f"approve_{wid}"), InlineKeyboardButton("❌ ارفض - رجع النقاط", callback_data=f"reject_{wid}")]])
            await context.bot.send_message(chat_id=ADMIN_ID, text=f"🔔 طلب سحب جديد #{wid}\n\n👤 @{user.username or user.id} (ID: {user.id})\n💸 {pts} نقطة = {pts/POINTS_PER_USDT:.2f} USDT\n👛 محفظة: `{wallet}`", reply_markup=kb, parse_mode="Markdown")
        except Exception as e:
            print(f"admin notify: {e}")


async def admin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if user.id != ADMIN_ID:
        await update.message.reply_text("❌ انت ماشي آدمن")
        return
    pending = [w for w in pending_withdraw if w["status"]=="pending"]
    if not pending:
        await update.message.reply_text("✅ ماكاش طلبات سحب معلقة")
        return
    txt = f"📋 طلبات معلقة: {len(pending)}\n\n"
    for w in pending:
        txt += f"#{w['id']} - @{w['username']} - {w['points']} نقطة = {w['points']/POINTS_PER_USDT:.2f} USDT - `{w['wallet']}`\n"
    await update.message.reply_text(txt, parse_mode="Markdown")

if __name__ == "__main__":
    if not BOT_TOKEN:
        print("ERROR: BOT_TOKEN missing")
    else:
        tg_app = ApplicationBuilder().token(BOT_TOKEN).build()
        tg_app.add_handler(CommandHandler("start", start))
        tg_app.add_handler(CommandHandler("admin", admin_cmd))
        tg_app.add_handler(CallbackQueryHandler(button_handler))
        tg_app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_wallet))
        print("DiGa USDT Bot is running...")
        tg_app.run_polling()
