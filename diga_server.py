from flask import Flask, request, jsonify
from flask_cors import CORS
import json, os
app = Flask(__name__)
CORS(app)
DB = "diga_db.json"
def load():
    try:
        with open(DB, encoding="utf-8") as f: return json.load(f)
    except: return {}
def save_db(d):
    with open(DB, "w", encoding="utf-8") as f: json.dump(d, f, ensure_ascii=False)
@app.route("/")
def home():
    return open("index.html", encoding="utf-8").read()
@app.route("/api/save", methods=["POST"])
def api_save():
    d = request.json or {}
    uid = d.get("user_id")
    if not uid: return jsonify({"ok": False}), 400
    db = load()
    db[uid] = {"user_id": uid, "name": d.get("name","لاعب"), "balance": int(d.get("balance",0)), "energy": int(d.get("energy",100)), "ads": int(d.get("ads",0)), "clicks": int(d.get("clicks",0)), "clickPow": int(d.get("clickPow",1)), "claimed": d.get("claimed",{}), "lastDate": d.get("lastDate",""), "wheelDate": d.get("wheelDate","")}
    save_db(db)
    return jsonify({"ok": True})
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
