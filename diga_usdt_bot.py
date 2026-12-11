import os, json, logging, threading
from flask import Flask, request, jsonify
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from telegram.ext import ApplicationBuilder, CommandHandler, CallbackQueryHandler, ContextTypes, MessageHandler, filters

BOT_TOKEN = os.environ.get("BOT_TOKEN")
ADMIN_ID = int(os.environ.get("ADMIN_ID", "5706639074"))
MONETAG_LINK = "https://otieu.com/4/10754408"
ADSTERRA_LINK = "https://otieu.com/4/10754408"
WEBAPP_URL = "https://diga-miniapp.onrender.com"
POINTS_PER_AD = 10
DAILY_LIMIT = 25
POINTS_PER_USDT = 10000
MIN_WITHDRAW = 10000
START_BONUS = 50
REF_BONUS = 200

DB_FILE = "users.json"
users_db = {}
daily_watched = {}
pending_withdraw = []

def load_db():
    try:
        if os.path.exists(DB_FILE):
            with open(DB_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                for k, v in data.items():
                    users_db[int(k)] = v
    except Exception as e:
        print(f"load_db: {e}")

def save_db():
    try:
        with open(DB_FILE, "w", encoding="utf-8") as f:
            json.dump({str(k): v for k, v in users_db.items()}, f)
    except Exception as e:
        print(f"save_db: {e}")

load_db()
logging.basicConfig(level=logging.INFO)

def get_user(user_id, username=""):
    if user_id not in users_db:
        users_db[user_id] = {"points": START_BONUS, "username": username, "referrals": 0, "total_earned": START_BONUS, "wallet": ""}
        save_db()
    return users_db[user_id]

flask_app = Flask(__name__)

@flask_app.after_request
def add_cors(response):
    response.headers['Access-Control-Allow-Origin'] = '*'
    response.headers['Access-Control-Allow-Headers'] = 'Content-Type'
    response.headers['Access-Control-Allow-Methods'] = 'GET, POST, OPTIONS'
    return response

@flask_app.route('/')
def home():
    return "DiGa USDT Bot is running!"

@flask_app.route('/api/balance')
def api_balance():
    user_id = request.args.get('user_id')
    if not user_id:
        return jsonify({"points": 0, "usdt": 0})
    try:
        uid = int(user_id)
        if uid == 0:
            return jsonify({"points": 0, "usdt": 0})
        u = get_user(uid)
        return jsonify({"points": u["points"], "usdt": u["points"] / POINTS_PER_USDT})
    except Exception:
        return jsonify({"points": 0, "usdt": 0})

@flask_app.route('/api/add', methods=['POST'])
def api_add():
    try:
        data = request.get_json(force=True) or {}
        user_id = int(data.get('user_id', 0))
        pts = int(data.get('points', 0))
    except Exception:
        return jsonify({"ok": False})
    if user_id and 0 < pts <= 100:
        u = get_user(user_id)
        u["points"] += pts
        u["total_earned"] += pts
        u["tap_today"] = u.get("tap_today", 0) + pts if pts < 20 else u.get("tap_today", 0)
        save_db()
        return jsonify({"ok": True, "points": u["points"]})
    return jsonify({"ok": False})


@flask_app.route('/api/tasks')
def api_tasks():
    user_id = request.args.get('user_id')
    if not user_id:
        return jsonify([])
    try:
        uid = int(user_id)
        u = get_user(uid)
        # daily key
        import datetime
        today = datetime.date.today().isoformat()
        claimed = u.get("tasks_claimed", {})
        if claimed.get("date") != today:
            claimed = {"date": today, "checkin": False, "tap100": False, "watch5": False}
            u["tasks_claimed"] = claimed
            u["tap_today"] = 0
            save_db()
        tasks = [
            {"id": "checkin", "title": "دخول يومي", "desc": "ادخل اليوم", "reward": 20, "progress": 1, "target": 1, "done": claimed.get("checkin", False)},
            {"id": "tap100", "title": "100 تكليكة", "desc": "كليكي 100 مرة على العملة", "reward": 50, "progress": min(u.get("tap_today", 0), 100), "target": 100, "done": claimed.get("tap100", False)},
            {"id": "watch5", "title": "شاهد 5 إعلانات", "desc": "شاهد 5 إعلانات اليوم", "reward": 100, "progress": min(daily_watched.get(uid, 0), 5), "target": 5, "done": claimed.get("watch5", False)},
        ]
        return jsonify(tasks)
    except Exception as e:
        return jsonify([])

@flask_app.route('/api/claim', methods=['POST'])
def api_claim():
    try:
        data = request.get_json(force=True) or {}
        uid = int(data.get('user_id', 0))
        tid = data.get('task_id', '')
    except Exception:
        return jsonify({"ok": False})
    if not uid or not tid:
        return jsonify({"ok": False})
    u = get_user(uid)
    import datetime
    today = datetime.date.today().isoformat()
    claimed = u.get("tasks_claimed", {})
    if claimed.get("date") != today:
        claimed = {"date": today, "checkin": False, "tap100": False, "watch5": False}
        u["tasks_claimed"] = claimed
    if claimed.get(tid):
        return jsonify({"ok": False, "msg": "already"})
    reward = 0
    can = False
    if tid == "checkin":
        can = True; reward = 20
    elif tid == "tap100" and u.get("tap_today", 0) >= 100:
        can = True; reward = 50
    elif tid == "watch5" and daily_watched.get(uid, 0) >= 5:
        can = True; reward = 100
    if not can:
        return jsonify({"ok": False, "msg": "not done"})
    claimed[tid] = True
    u["tasks_claimed"] = claimed
    u["points"] += reward
    u["total_earned"] += reward
    save_db()
    return jsonify({"ok": True, "points": u["points"], "reward": reward})


@flask_app.route('/api/profile')
def api_profile():
    try:
        uid = int(request.args.get('user_id', 0))
        if not uid: return jsonify({"points":0,"level":"برونزي","streak":0})
        u = get_user(uid)
        total = u.get("total_earned", 0)
        if total >= 10000: level = "الماسي 💎"
        elif total >= 5000: level = "ذهبي 🥇"
        elif total >= 1000: level = "فضي 🥈"
        else: level = "برونزي 🥉"
        # streak
        today = datetime.date.today().isoformat()
        last = u.get("last_login", "")
        streak = u.get("streak", 0)
        if last != today:
            # check if yesterday
            y = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
            if last == y: streak += 1
            else: streak = 1
            u["last_login"] = today
            u["streak"] = streak
            if streak % 7 == 0:
                u["points"] += 500
                u["total_earned"] += 500
            save_db()
        return jsonify({"points": u["points"], "usdt": u["points"]/10000, "level": level, "total": total, "streak": streak, "username": u.get("username","")})
    except Exception as e:
        return jsonify({"points":0,"level":"برونزي","streak":0})

@flask_app.route('/api/wheel', methods=['POST'])
def api_wheel():
    try:
        data = request.get_json(force=True) or {}
        uid = int(data.get('user_id',0))
    except: return jsonify({"ok":False})
    if not uid: return jsonify({"ok":False})
    u = get_user(uid)
    today = datetime.date.today().isoformat()
    if u.get("last_spin") == today and u.get("free_spins",0) <= 0:
        return jsonify({"ok":False,"msg":"already"})
    rewards = [10,20,50,10,100,20,500,10,30,5]
    r = random.choice(rewards)
    u["points"] += r
    u["total_earned"] += r
    u["last_spin"] = today
    if u.get("free_spins",0) > 0:
        u["free_spins"] -= 1
    else:
        u["last_spin"] = today
    save_db()
    return jsonify({"ok":True,"reward":r,"points":u["points"]})

@flask_app.route('/api/shop', methods=['POST'])
def api_shop():
    try:
        data = request.get_json(force=True) or {}
        uid = int(data.get('user_id',0))
        item = data.get('item','')
    except: return jsonify({"ok":False})
    if not uid: return jsonify({"ok":False})
    u = get_user(uid)
    if item == "energy":
        if u["points"] < 100: return jsonify({"ok":False,"msg":"not enough"})
        u["points"] -= 100
        u["energy_bonus"] = u.get("energy_bonus",0) + 500
        save_db()
        return jsonify({"ok":True,"points":u["points"]})
    if item == "spin":
        if u["points"] < 200: return jsonify({"ok":False,"msg":"not enough"})
        u["points"] -= 200
        u["free_spins"] = u.get("free_spins",0) + 1
        save_db()
        return jsonify({"ok":True,"points":u["points"]})
    if item == "channel":
        # check channel join reward - simplified: claim once
        if u.get("channel_claimed"):
            return jsonify({"ok":False,"msg":"already"})
        u["channel_claimed"] = True
        u["points"] += 100
        u["total_earned"] += 100
        save_db()
        return jsonify({"ok":True,"points":u["points"],"reward":100})
    return jsonify({"ok":False})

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
عث عنوان محفظتك USDT TRC20 (يبدا بـ T...):", parse_mode="Markdown")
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
        
