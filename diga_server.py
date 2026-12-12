from flask import Flask, request, jsonify, send_from_directory
import json, os
app = Flask(__name__)

# CORS manual - بدون flask-cors باش ما يطيحش في Python 3.14
@app.after_request
def _cors(resp):
    resp.headers['Access-Control-Allow-Origin'] = '*'
    resp.headers['Access-Control-Allow-Headers'] = 'Content-Type, Authorization'
    resp.headers['Access-Control-Allow-Methods'] = 'GET, POST, OPTIONS'
    return resp

@app.route('/api/save', methods=['OPTIONS'])
def _opt_save():
    return '', 204
@app.route('/api/withdraw', methods=['OPTIONS'])
def _opt_wd():
    return '', 204
@app.route('/api/referral', methods=['OPTIONS'])
def _opt_ref():
    return '', 204
DB = "diga_db.json"
def load():
    try:
        with open(DB, encoding="utf-8") as f: return json.load(f)
    except: return {}
def save_db(d):
    with open(DB, "w", encoding="utf-8") as f: json.dump(d, f, ensure_ascii=False)

# IMPORTANT: "/" must return the Mini App HTML, NOT JSON
# Old server returned {"status":"ok"} -> Telegram showed black page, no buttons
@app.route("/")
def home():
    # Serve the Mini App
    if os.path.exists("index.html"):
        with open("index.html", encoding="utf-8") as f:
            return f.read(), 200, {"Content-Type": "text/html; charset=utf-8"}
    return "<h1>index.html not found - upload index.html to GitHub</h1>", 404

@app.route("/health")
def health():
    return jsonify({"service": "DiGa USDT Bot & API", "status": "ok"})

@app.route("/api/save", methods=["POST"])
def api_save():
    d = request.json or {}
    uid = d.get("user_id")
    if not uid: return jsonify({"ok": False}), 400
    db = load()
    db[uid] = {"user_id": uid, "name": d.get("name","لاعب"), "balance": int(d.get("balance",0)), "energy": int(d.get("energy",100)), "ads": int(d.get("ads",0)), "clicks": int(d.get("clicks",0)), "clickPow": int(d.get("clickPow",1)), "claimed": d.get("claimed",{}), "weekly": int(d.get("weekly",0)), "weekId": d.get("weekId",""), "lastDate": d.get("lastDate",""), "wheelDate": d.get("wheelDate",""), "chestDate": d.get("chestDate",""), "chestStreak": int(d.get("chestStreak",0)), "weeklyPrizeClaimed": d.get("weeklyPrizeClaimed","")}
    save_db(db)
    return jsonify({"ok": True})

@app.route("/api/withdraw", methods=["POST"])
def api_withdraw():
    d = request.json or {}
    try:
        with open("withdraws.json", "a", encoding="utf-8") as f: f.write(json.dumps(d, ensure_ascii=False)+"\n")
    except: pass
    # هنا تقدر تبعث رسالة للمسؤول 5706639074 عبر Telegram Bot API
    return jsonify({"ok": True})
@app.route("/api/referral", methods=["POST"])
def api_referral():
    d=request.json or {}
    ref=d.get("referrer"); new=d.get("new_user")
    if not ref or not new: return jsonify({"ok":False}),400
    db=load()
    if ref in db:
        db[ref]["refCount"]=db[ref].get("refCount",0)+1
        db[ref]["refEarn"]=db[ref].get("refEarn",0)+100
        db[ref]["balance"]=db[ref].get("balance",0)+100
        save_db(db)
    return jsonify({"ok":True})
@app.route("/api/leaderboard_weekly")
def api_lb_weekly():
    db=load()
    arr=sorted(db.values(), key=lambda x: x.get("weekly",0), reverse=True)[:10]
    return jsonify(arr)
@app.route("/api/stats")
def api_stats():
    db=load()
    total=len(db)
    total_bal=sum(int(v.get("balance",0)) for v in db.values())
    total_weekly=sum(int(v.get("weekly",0)) for v in db.values())
    return jsonify({"total_users": total, "total_balance": total_bal, "total_weekly": total_weekly, "users": list(db.values())[:100]})

@app.route("/api/leaderboard")
def api_lb():
    db = load()
    arr = sorted(db.values(), key=lambda x: x.get("balance",0), reverse=True)[:20]
    return jsonify(arr)

@app.route("/api/user/<uid>")
def api_user(uid):
    db = load()
    return jsonify(db.get(uid, {}))

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT",5000)))
