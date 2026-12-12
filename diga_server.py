from flask import Flask, request, jsonify
import json, os, urllib.request, urllib.error

app = Flask(__name__)
@app.after_request
def _cors(resp):
    resp.headers['Access-Control-Allow-Origin'] = '*'
    resp.headers['Access-Control-Allow-Headers'] = 'Content-Type, Authorization'
    resp.headers['Access-Control-Allow-Methods'] = 'GET, POST, OPTIONS'
    return resp
@app.route('/api/save', methods=['OPTIONS'])
def _o1(): return '', 204
@app.route('/api/withdraw', methods=['OPTIONS'])
def _o2(): return '', 204
@app.route('/api/referral', methods=['OPTIONS'])
def _o3(): return '', 204

SUPABASE_URL = os.environ.get("SUPABASE_URL","").rstrip("/")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY","")
DB = "diga_db.json"

def _sb_headers():
    return {"apikey": SUPABASE_KEY, "Authorization": "Bearer "+SUPABASE_KEY, "Content-Type": "application/json", "Prefer": "resolution=merge-duplicates"}

def sb_load():
    if not SUPABASE_URL or not SUPABASE_KEY: return None
    try:
        req = urllib.request.Request(SUPABASE_URL+"/rest/v1/users?select=user_id,data", headers={"apikey": SUPABASE_KEY, "Authorization": "Bearer "+SUPABASE_KEY})
        with urllib.request.urlopen(req, timeout=8) as r:
            rows = json.loads(r.read().decode())
        out={}
        for row in rows:
            d=row.get("data") or {}
            if isinstance(d, str):
                try: d=json.loads(d)
                except: d={}
            out[row["user_id"]]=d
        return out
    except Exception as e:
        print("Supabase load error:", e)
        return None

def sb_save_one(uid, data):
    if not SUPABASE_URL or not SUPABASE_KEY: return False
    try:
        payload=json.dumps({"user_id": uid, "data": data}).encode()
        req=urllib.request.Request(SUPABASE_URL+"/rest/v1/users", data=payload, headers=_sb_headers(), method="POST")
        with urllib.request.urlopen(req, timeout=8) as r:
            return True
    except Exception as e:
        print("Supabase save error:", e)
        return False

def load():
    sb = sb_load()
    if sb is not None: return sb
    try:
        with open(DB, encoding="utf-8") as f: return json.load(f)
    except: return {}

def save_db(d):
    # save local backup too
    try:
        with open(DB,"w",encoding="utf-8") as f: json.dump(d,f,ensure_ascii=False)
    except: pass

@app.route("/")
def home():
    if os.path.exists("index.html"):
        with open("index.html",encoding="utf-8") as f: return f.read(),200,{"Content-Type":"text/html; charset=utf-8"}
    return "<h1>index.html not found</h1>",404
@app.route("/health")
def health(): return jsonify({"service":"DiGa","status":"ok","supabase": bool(SUPABASE_URL and SUPABASE_KEY)})

@app.route("/api/save", methods=["POST"])
def api_save():
    d=request.json or {}
    uid=d.get("user_id")
    if not uid: return jsonify({"ok":False}),400
    rec={"user_id":uid,"name":d.get("name","لاعب"),"balance":int(d.get("balance",0)),"energy":int(d.get("energy",100)),"ads":int(d.get("ads",0)),"clicks":int(d.get("clicks",0)),"clickPow":int(d.get("clickPow",1)),"claimed":d.get("claimed",{}),"weekly":int(d.get("weekly",0)),"weekId":d.get("weekId",""),"lastDate":d.get("lastDate",""),"wheelDate":d.get("wheelDate",""),"chestDate":d.get("chestDate",""),"chestStreak":int(d.get("chestStreak",0)),"weeklyPrizeClaimed":d.get("weeklyPrizeClaimed","")}
    # try Supabase first
    if not sb_save_one(uid, rec):
        db=load(); db[uid]=rec; save_db(db)
    else:
        # also local backup
        try:
            db=load(); db[uid]=rec; save_db(db)
        except: pass
    return jsonify({"ok":True})

@app.route("/api/withdraw", methods=["POST"])
def api_wd():
    d=request.json or {}
    try:
        with open("withdraws.json","a",encoding="utf-8") as f: f.write(json.dumps(d,ensure_ascii=False)+"\n")
    except: pass
    return jsonify({"ok":True})

@app.route("/api/referral", methods=["POST"])
def api_ref():
    d=request.json or {}
    ref=d.get("referrer"); new=d.get("new_user")
    if not ref or not new: return jsonify({"ok":False}),400
    db=load()
    if ref in db:
        db[ref]["refCount"]=db[ref].get("refCount",0)+1
        db[ref]["refEarn"]=db[ref].get("refEarn",0)+100
        db[ref]["balance"]=db[ref].get("balance",0)+100
        sb_save_one(ref, db[ref]); save_db(db)
    return jsonify({"ok":True})

@app.route("/api/leaderboard_weekly")
def lbw():
    db=load(); arr=sorted(db.values(), key=lambda x: x.get("weekly",0), reverse=True)[:10]; return jsonify(arr)
@app.route("/api/leaderboard")
def lb():
    db=load(); arr=sorted(db.values(), key=lambda x: x.get("balance",0), reverse=True)[:20]; return jsonify(arr)
@app.route("/api/stats")
def stats():
    db=load(); return jsonify({"total_users":len(db),"total_balance":sum(int(v.get("balance",0)) for v in db.values()),"total_weekly":sum(int(v.get("weekly",0)) for v in db.values()),"users":list(db.values())[:100]})
@app.route("/api/user/<uid>")
def user(uid):
    db=load(); return jsonify(db.get(uid,{}))

if __name__=="__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT",5000)))
