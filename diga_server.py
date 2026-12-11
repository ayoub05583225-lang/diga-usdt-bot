from flask import Flask, request, jsonify, send_from_directory
import json, os
app = Flask(__name__)
DB = "diga_db.json"
def load_db():
    if not os.path.exists(DB):
        return {}
    try:
        with open(DB, encoding="utf-8") as f:
            return json.load(f)
    except:
        return {}
def save_db(db):
    with open(DB, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False)
@app.route("/")
def home():
    return send_from_directory(".", "index.html")
@app.route("/api/load")
def api_load():
    uid = request.args.get("uid", "guest")
    db = load_db()
    return jsonify(db.get(uid, {}))
@app.route("/api/save", methods=["POST"])
def api_save():
    d = request.get_json(force=True) or {}
    uid = d.get("uid", "guest")
    data = d.get("data", {})
    db = load_db()
    db[uid] = data
    save_db(db)
    return jsonify({"ok": True})
if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
