import hashlib,hmac,json,os,threading,time,urllib.error,urllib.parse,urllib.request,uuid
from datetime import datetime,timezone,timedelta
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer

BOT_TOKEN=os.environ.get("BOT_TOKEN","").strip()
BOT_USERNAME=os.environ.get("BOT_USERNAME","").strip().lstrip("@")
PORT=int(os.environ.get("PORT","8080"))
DB_FILE=os.environ.get("DB_FILE","diga_db.json")
WITHDRAWS_FILE=os.environ.get("WITHDRAWS_FILE","withdraws.json")
SUPABASE_URL=os.environ.get("SUPABASE_URL","").strip().rstrip("/")
SUPABASE_KEY=os.environ.get("SUPABASE_KEY","").strip()
USERS_TABLE=os.environ.get("SUPABASE_USERS_TABLE","users").strip() or "users"
WITHDRAWS_TABLE=os.environ.get("SUPABASE_WITHDRAWS_TABLE","diga_withdraws").strip() or "diga_withdraws"
CHANNEL_USERNAME=os.environ.get("CHANNEL_USERNAME","@ayoubhub").strip()
MIN_WITHDRAW=25000;MIN_ADS_FOR_WITHDRAW=5;MIN_REFS_FOR_WITHDRAW=1
DAILY_AD_LIMIT=20;POINTS_PER_USDT=50000;DZD_PER_USDT=240
DEFAULT_STAGE_STEP=500;MIN_STAGE_STEP=400;STAGE_STEP_DECREMENT=50
DAILY_BOX_TAPS=100;DAILY_CHALLENGE_TAPS=100;DAILY_CHALLENGE_SPINS=1
DAILY_CHALLENGE_REWARD=25;DAILY_LUCK_CARD_REWARD=20
WHEEL_MILESTONE_SPINS=5;WHEEL_MILESTONE_REWARD=30
FREE_GAME_ROUNDS=3;GAME_AD_ROUNDS_LIMIT=3;ARCADE_REWARD_PER_STAR=2;ARCADE_MAX_REWARD=18
AD_MIN_SECONDS=3
CARD_PRIZES=[{"coins":5,"wins":True,"symbol":"🪙","msg":"+5 نقطة"},{"coins":10,"wins":True,"symbol":"💎","msg":"+10 نقطة"},{"coins":20,"wins":True,"symbol":"👑","msg":"+20 نقطة"},{"coins":8,"wins":True,"symbol":"⭐","msg":"+8 نقطة"},{"coins":0,"wins":False,"symbol":"💨","msg":"بطاقة فارغة"}]
WHEEL_PRIZES=[{"label":"+10","coins":10,"weight":24},{"label":"+15","coins":15,"weight":20},{"label":"+25","coins":25,"weight":15},{"label":"+40","coins":40,"weight":8},{"label":"+80","coins":80,"weight":4},{"label":"+20","coins":20,"weight":12},{"label":"+12","coins":12,"weight":14},{"label":"+5","coins":5,"weight":16}]
UPGRADE_BASE_COSTS={"ad_spin_cap":500,"stage_step":600}
ACHIEVEMENTS_DEF=[{"id":"taps_100","title":"100 ضغطة","target":100,"reward":30,"metric":"clicks"},{"id":"taps_500","title":"500 ضغطة","target":500,"reward":80,"metric":"clicks"},{"id":"taps_1500","title":"1,500 ضغطة","target":1500,"reward":200,"metric":"clicks"},{"id":"ads_10","title":"مشاهدة 10 إعلانات","target":10,"reward":50,"metric":"totalAdsWatched"},{"id":"ads_50","title":"مشاهدة 50 إعلاناً","target":50,"reward":200,"metric":"totalAdsWatched"},{"id":"refs_1","title":"إحالة صديق واحد","target":1,"reward":50,"metric":"refCount"},{"id":"refs_5","title":"إحالة 5 أصدقاء","target":5,"reward":250,"metric":"refCount"},{"id":"trades_10","title":"ربح 10 صفقات","target":10,"reward":100,"metric":"tradesWon"},{"id":"trades_50","title":"ربح 50 صفقة","target":50,"reward":400,"metric":"tradesWon"},{"id":"bal_5000","title":"الوصول إلى 5,000 نقطة","target":5000,"reward":50,"metric":"balance"}]
RANKS=[(0,"🥉 برونزي"),(2500,"🥈 فضي"),(5000,"🥇 ذهبي"),(10000,"💠 بلاتيني"),(25000,"💎 ماسي")]
DB_LOCK=threading.RLock();AD_TOKENS={};ARCADE_SESSIONS={}
DZ=timezone(timedelta(hours=1))
def today_str(): return datetime.now(DZ).strftime("%Y-%m-%d")
def yesterday_str(): return (datetime.now(DZ)-timedelta(days=1)).strftime("%Y-%m-%d")
def surprise(chance=10,lo=3,hi=10):
 if int.from_bytes(os.urandom(2),"big")%100>=chance:return 0,""
 b=lo+int.from_bytes(os.urandom(2),"big")%(hi-lo+1);return b,f"مفاجأة: +{b}"
def stage_reward(n): return n*20+int.from_bytes(os.urandom(4),"big")%61
def supa_on(): return bool(SUPABASE_URL and SUPABASE_KEY)
def supa(method,path,payload=None,params=None):
 if not supa_on():return False,None
 q="?" + urllib.parse.urlencode(params) if params else ""
 req=urllib.request.Request(f"{SUPABASE_URL}/rest/v1/{path}{q}",data=json.dumps(payload,ensure_ascii=False).encode() if payload is not None else None,headers={"apikey":SUPABASE_KEY,"Authorization":f"Bearer {SUPABASE_KEY}","Content-Type":"application/json","Prefer":"resolution=merge-duplicates,return=representation"},method=method)
 try:
  with urllib.request.urlopen(req,timeout=8) as r:
   raw=r.read().decode();return True,json.loads(raw) if raw else None
 except Exception as e: print("[Supabase]",e);return False,None
def read_json(p,d):
 try:
  with open(p,encoding="utf-8") as f:
   x=json.load(f);return x if isinstance(x,type(d)) else d
 except Exception:return d
def write_json(p,d):
 tmp=p+".tmp"
 with open(tmp,"w",encoding="utf-8") as f:json.dump(d,f,ensure_ascii=False,indent=2)
 os.replace(tmp,p)
def load_all_users():
 local=read_json(DB_FILE,{})
 if not supa_on():return local
 ok,rows=supa("GET",USERS_TABLE,params={"select":"user_id,data","limit":"5000"})
 if not ok or not isinstance(rows,list):return local
 merged=dict(local)
 for row in rows:
  uid=str(row.get("user_id") or "");data=row.get("data")
  if uid and isinstance(data,dict):
   old=dict(merged.get(uid) or {});old.update(data);old["user_id"]=uid;merged[uid]=old
 return merged
def load_cloud_user(uid):
 if not supa_on():return None
 ok,rows=supa("GET",USERS_TABLE,params={"select":"user_id,data","user_id":f"eq.{uid}","limit":"1"})
 if ok and isinstance(rows,list) and rows and isinstance(rows[0].get("data"),dict):
  d=rows[0]["data"];d["user_id"]=str(uid);return d
 return None
def save_user(u,users=None):
 uid=str(u.get("user_id") or "")
 if not uid:return False
 if users is None:users=read_json(DB_FILE,{})
 users[uid]=u;write_json(DB_FILE,users)
 if supa_on():
  ok,_=supa("POST",USERS_TABLE,payload=[{"user_id":uid,"data":u}]);return ok
 return True
def load_withdraws():
 local=read_json(WITHDRAWS_FILE,[])
 if not supa_on():return local
 ok,rows=supa("GET",WITHDRAWS_TABLE,params={"select":"id,data","order":"created_at.desc","limit":"500"})
 if not ok or not isinstance(rows,list):return local
 out=[];seen=set()
 for r in rows:
  item=r.get("data")
  if isinstance(item,dict) and str(item.get("id")) not in seen:seen.add(str(item.get("id")));out.append(item)
 for item in local:
  if str(item.get("id")) not in seen:out.append(item)
 return out
def save_withdraw(item,items=None):
 if items is None:items=load_withdraws()
 items=[x for x in items if str(x.get("id"))!=str(item.get("id"))];items.insert(0,item);write_json(WITHDRAWS_FILE,items)
 if supa_on():
  ok,_=supa("POST",WITHDRAWS_TABLE,payload={"id":item["id"],"user_id":str(item.get("user_id") or ""),"data":item,"created_at":datetime.now(timezone.utc).isoformat()});return ok
 return True
def default_user(uid,name="لاعب"):
 t=today_str()
 return {"user_id":str(uid),"name":name or "لاعب","balance":0,"clicks":0,"currentStage":1,"stageClicks":0,"stageStep":500,"dailyBurstStreak":0,"lastStageBurstDate":t,"lastStageBurstReward":0,"lastStageBurstDoubled":False,"pendingStageBurst":None,"dailyTaps":0,"dailyTapDate":t,"adsToday":0,"totalAdsWatched":0,"lastAdDate":t,"freeSpinsToday":1,"adSpinsEarnedToday":0,"lastSpinDate":t,"dailySpinsCount":0,"wheelMilestoneSpins":0,"wheelMilestoneReady":False,"dailyChallengeClaimedDate":"","dailyLuckCardClaimedDate":"","boxOpenedToday":False,"boxDoubledToday":False,"lastBoxCoinsReward":0,"lastBoxDate":t,"cardsLeftToday":3,"cardsAdUsedToday":0,"cardsStreakToday":0,"arcadeLeftToday":3,"arcadeAdUsedToday":0,"lastGamesDate":t,"adSpinCap":3,"refCount":0,"refEarn":0,"referredBy":"","checkinStreak":0,"lastCheckinDate":"","claimed":{},"claimedAchievements":{},"turboUntil":0,"pendingTrade":None,"pendingTrades":[],"tradeHistory":[],"weekKey":"","weekStartBalance":0,"tradesWon":0,"tradesLost":0}
def normalize(u,name=None):
 base=default_user(u.get("user_id"),name or u.get("name") or "لاعب")
 for k,v in base.items():u.setdefault(k,v)
 if name and (not u.get("name") or u.get("name")=="لاعب"):u["name"]=name
 t=today_str()
 u["stageStep"]=max(400,min(500,int(u.get("stageStep") or 500)));u["currentStage"]=max(1,int(u.get("currentStage") or 1));u["stageClicks"]=max(0,int(u.get("stageClicks") or 0));u["adSpinCap"]=max(3,min(7,int(u.get("adSpinCap") or 3)))
 if not isinstance(u.get("claimed"),dict):u["claimed"]={}
 if not isinstance(u.get("claimedAchievements"),dict):u["claimedAchievements"]={}
 if u.get("dailyTapDate")!=t:u.update(dailyTapDate=t,dailyTaps=0)
 if u.get("lastStageBurstDate")!=t:u.update(lastStageBurstDate=t,dailyBurstStreak=0,lastStageBurstReward=0,lastStageBurstDoubled=False)
 if u.get("lastAdDate")!=t:u.update(lastAdDate=t,adsToday=0)
 if u.get("lastSpinDate")!=t:u.update(lastSpinDate=t,freeSpinsToday=1,adSpinsEarnedToday=0,dailySpinsCount=0)
 if u.get("lastBoxDate")!=t:u.update(lastBoxDate=t,boxOpenedToday=False,boxDoubledToday=False,lastBoxCoinsReward=0)
 if u.get("lastGamesDate")!=t:u.update(lastGamesDate=t,cardsLeftToday=3,cardsAdUsedToday=0,cardsStreakToday=0,arcadeLeftToday=3,arcadeAdUsedToday=0)
 if u.get("lastCheckinDate") and u.get("lastCheckinDate") not in (t,yesterday_str()):u["checkinStreak"]=0
 u["balance"]=max(0,int(u.get("balance") or 0))
 if not isinstance(u.get("pendingTrades"),list):u["pendingTrades"]=[]
 if isinstance(u.get("pendingTrade"),dict):u["pendingTrades"].append(u["pendingTrade"]);u["pendingTrade"]=None
 return touch_week(u)
def get_user(users,uid,name="لاعب",create=True):
 uid=str(uid);cloud=load_cloud_user(uid)
 if cloud:
  old=dict(users.get(uid) or {});old.update(cloud);users[uid]=old
 if uid not in users:
  if not create:return None
  users[uid]=default_user(uid,name)
 return normalize(users[uid],name)
def games_info(u):return {"cardsLeft":max(0,int(u["cardsLeftToday"])),"cardsStreak":max(0,int(u["cardsStreakToday"])),"arcadeLeft":max(0,int(u["arcadeLeftToday"])),"arcadeMaxReward":18}
def rank_info(b):
 name=RANKS[0][1]
 for th,n in RANKS:
  if b>=th:name=n
 return {"name":name}
def next_checkin(u):
 t,y=today_str(),yesterday_str()
 streak=max(1,int(u.get("checkinStreak") or 1)) if u.get("lastCheckinDate")==t else int(u.get("checkinStreak") or 0)+1 if u.get("lastCheckinDate")==y else 1
 return min(70,25+(streak-1)*5)
def upgrade_costs(u):return {"ad_spin_cap":500+max(0,int(u["adSpinCap"])-3)*250,"stage_step":600+max(0,(500-int(u["stageStep"]))//50)*300}
def spin_info(u):
 prog=max(0,min(5,int(u.get("wheelMilestoneSpins") or 0)))
 return {"totalLeft":max(0,int(u.get("freeSpinsToday") or 0)),"adSpinsEarnedToday":int(u.get("adSpinsEarnedToday") or 0),"adSpinsLimit":int(u["adSpinCap"]),"milestoneProgress":prog,"milestoneReady":bool(u.get("wheelMilestoneReady")) or prog>=5,"milestoneReward":30}
def box_info(u):
 opened=bool(u.get("boxOpenedToday"));last=int(u.get("lastBoxCoinsReward") or 0)
 return {"requiredTaps":100,"dailyTaps":int(u.get("dailyTaps") or 0),"ready":(not opened and int(u.get("dailyTaps") or 0)>=100),"openedToday":opened,"canDoubleWithAd":bool(opened and not u.get("boxDoubledToday") and last>0)}
def challenge_info(u):
 taps=int(u.get("dailyTaps") or 0);spins=int(u.get("dailySpinsCount") or 0)
 return {"tapsToday":taps,"spinsToday":spins,"reward":25,"completed":taps>=100 and spins>=1,"claimed":u.get("dailyChallengeClaimedDate")==today_str()}
def achievements(u):
 out=[]
 for a in ACHIEVEMENTS_DEF:
  claimed=bool(u["claimedAchievements"].get(a["id"]));cur=int(u.get(a["metric"]) or 0)
  out.append({**a,"current":cur,"unlocked":claimed or cur>=a["target"],"claimed":claimed})
 return out
def verify(init_data):
 if not init_data or not BOT_TOKEN:return None
 parsed=dict(urllib.parse.parse_qsl(init_data,keep_blank_values=True));h=parsed.pop("hash","")
 if not h:return None
 check="\n".join(f"{k}={v}" for k,v in sorted(parsed.items()))
 secret=hmac.new(b"WebAppData",BOT_TOKEN.encode(),hashlib.sha256).digest()
 if not hmac.compare_digest(hmac.new(secret,check.encode(),hashlib.sha256).hexdigest(),h):return None
 try:
  user=json.loads(parsed.get("user") or "{}")
  if not user.get("id"):return None
  name=((user.get("first_name") or "")+" "+(user.get("last_name") or "")).strip() or user.get("username") or "لاعب"
  return {"id":str(user["id"]),"name":name}
 except Exception:return None
def channel_member(uid):
 if not CHANNEL_USERNAME:return True
 chat=CHANNEL_USERNAME if CHANNEL_USERNAME.startswith("@") else "@"+CHANNEL_USERNAME
 url=f"https://api.telegram.org/bot{BOT_TOKEN}/getChatMember?chat_id={urllib.parse.quote(chat)}&user_id={urllib.parse.quote(str(uid))}"
 try:
  with urllib.request.urlopen(url,timeout=6) as r:p=json.loads(r.read().decode())
  return bool(p.get("ok")) and (p.get("result") or {}).get("status") in ("creator","administrator","member")
 except Exception:return False
def pick_wheel():
 total=sum(p["weight"] for p in WHEEL_PRIZES);r=int.from_bytes(os.urandom(4),"big")%total;acc=0
 for i,p in enumerate(WHEEL_PRIZES):
  acc+=p["weight"]
  if r<acc:return i,p
 return 0,WHEEL_PRIZES[0]
def issue_ad(uid,purpose):
 now=time.time()
 for k in [k for k,v in AD_TOKENS.items() if now-v["at"]>300]:AD_TOKENS.pop(k,None)
 token="ad_"+uuid.uuid4().hex;AD_TOKENS[token]={"uid":str(uid),"purpose":str(purpose),"at":now};return token
def consume_ad(token,uid,purpose):
 e=AD_TOKENS.pop(str(token or ""),None)
 return bool(e and e["uid"]==str(uid) and e["purpose"]==str(purpose) and AD_MIN_SECONDS<=time.time()-e["at"]<=300)
def count_ad(u):u["adsToday"]=int(u.get("adsToday") or 0)+1;u["totalAdsWatched"]=int(u.get("totalAdsWatched") or 0)+1
def ad_ok(u,body,uid,purpose):return int(u.get("adsToday") or 0)<DAILY_AD_LIMIT and consume_ad(body.get("adToken"),uid,purpose)
def user_withdraws(items,uid):return [w for w in items if str(w.get("user_id"))==str(uid)][:15]

import random as _random
_rng=_random.SystemRandom()
ASSETS={"EURUSD":{"name":"EUR/USD","price":1.0850,"vol":0.00012,"dec":5},"GBPUSD":{"name":"GBP/USD","price":1.2720,"vol":0.00015,"dec":5},"BTCUSD":{"name":"BTC/USD","price":97400.0,"vol":18.0,"dec":1},"XAUUSD":{"name":"XAU/USD","price":2615.0,"vol":0.35,"dec":2},"ETHUSD":{"name":"ETH/USD","price":3420.0,"vol":1.4,"dec":2},"GBPJPY":{"name":"GBP/JPY","price":198.40,"vol":0.02,"dec":3},"US30":{"name":"US30","price":44100.0,"vol":6.0,"dec":1}}
TRADE_PAYOUT=0.80;PAYOUT_BY_DURATION={15:0.70,30:0.80,60:0.90};MAX_OPEN_TRADES=3;TRADE_MIN=10;TRADE_MAX=5000
_market={k:{"price":v["price"],"hist":[],"last":0} for k,v in ASSETS.items()}
def market_tick(asset):
 m=_market[asset];cfg=ASSETS[asset];now=int(time.time())
 if not m["hist"]:
  p=cfg["price"]
  for t in range(now-240,now+1):
   p=max(p+_rng.gauss(0,cfg["vol"]),cfg["vol"]);m["hist"].append([t,round(p,cfg["dec"]+2)])
  m["price"]=m["hist"][-1][1];m["last"]=now;return m
 steps=min(now-m["last"],300)
 for i in range(steps):
  drift=_rng.gauss(0,cfg["vol"])
  # slight mean reversion so price does not run away
  drift+=(cfg["price"]-m["price"])*0.002
  m["price"]=max(m["price"]+drift,cfg["vol"])
  m["hist"].append([m["last"]+i+1,round(m["price"],cfg["dec"]+2)])
 if steps:m["last"]=now;m["hist"]=m["hist"][-300:]
 return m
def trade_state_payload():
 return {k:{"name":v["name"],"price":market_tick(k)["price"],"dec":v["dec"],"hist":_market[k]["hist"][-180:]} for k,v in ASSETS.items()}


def level_info(u):
 xp=int(u.get("clicks") or 0)//10+int(u.get("totalAdsWatched") or 0)*20+int(u.get("refCount") or 0)*100+(int(u.get("tradesWon") or 0)+int(u.get("tradesLost") or 0))*15
 level=1;need=200
 while xp>=need and level<50:
  xp-=need;level+=1;need=200+(level-1)*150
 return {"level":level,"xp":xp,"xpNeed":need}
def week_key():
 d=datetime.now(DZ);return f"{d.isocalendar()[0]}-W{d.isocalendar()[1]:02d}"
def touch_week(u):
 wk=week_key()
 if u.get("weekKey")!=wk:u["weekKey"]=wk;u["weekStartBalance"]=int(u.get("balance") or 0)
 return u

class Handler(BaseHTTPRequestHandler):
 protocol_version="HTTP/1.1"
 def log_message(self,*a):pass
 def send_json(self,code,payload):
  raw=json.dumps(payload,ensure_ascii=False).encode();self.send_response(code);self.send_header("Content-Type","application/json; charset=utf-8");self.send_header("Content-Length",str(len(raw)));self.send_header("Cache-Control","no-store");self.end_headers();self.wfile.write(raw)
 def do_GET(self):
  path=self.path.split("?",1)[0]
  if path in ("/","/index.html"):
   p=os.path.join(os.path.dirname(os.path.abspath(__file__)),"index.html")
   if os.path.exists(p):
    raw=open(p,"rb").read();self.send_response(200);self.send_header("Content-Type","text/html; charset=utf-8");self.send_header("Content-Length",str(len(raw)));self.end_headers();self.wfile.write(raw)
   else:self.send_json(404,{"ok":False,"error":"index_not_found"})
   return
  if path=="/api/leaderboard":
   weekly="type=weekly" in self.path
   with DB_LOCK:users=load_all_users()
   def score(x):
    x=normalize(x);return int(x.get("balance") or 0)-int(x.get("weekStartBalance") or 0) if weekly else int(x.get("balance") or 0)
   ranked=sorted(users.values(),key=score,reverse=True)[:25]
   self.send_json(200,{"ok":True,"weekly":weekly,"leaderboard":[{"name":u.get("name") or "لاعب","balance":score(u),"rank":rank_info(int(u.get("balance") or 0))["name"]} for u in ranked]});return
  self.send_json(404,{"ok":False,"error":"not_found"})
 def do_POST(self):
  path=self.path.split("?",1)[0];tg=verify(self.headers.get("X-Telegram-Init-Data",""))
  if not tg:self.send_json(401,{"ok":False,"error":"unauthorized"});return
  try:length=int(self.headers.get("Content-Length","0"))
  except Exception:length=0
  try:body=json.loads(self.rfile.read(length).decode() or "{}") if length else {}
  except Exception:body={}
  if not isinstance(body,dict):body={}
  with DB_LOCK:
   users=load_all_users();u=get_user(users,tg["id"],tg["name"]);self.handle_post(path,body,tg,users,u)
 def reply(self,u,users,extra=None,save=True):
  if save:save_user(u,users)
  p={"ok":True,"user":u,"rank":rank_info(u["balance"]),"spin":spin_info(u),"mysteryBox":box_info(u),"games":games_info(u),"dailyChallenge":challenge_info(u),"achievements":achievements(u),"upgradeCosts":upgrade_costs(u),"nextCheckinReward":next_checkin(u),"level":level_info(u)}
  if extra:p.update(extra)
  self.send_json(200,p)
 def fail(self,u,error,extra=None):
  p={"ok":False,"error":error,"user":u,"spin":spin_info(u),"mysteryBox":box_info(u),"games":games_info(u),"dailyChallenge":challenge_info(u),"achievements":achievements(u),"upgradeCosts":upgrade_costs(u)}
  if extra:p.update(extra)
  self.send_json(200,p)
 def handle_post(self,path,body,tg,users,u):
  uid=tg["id"]
  if path=="/api/session":
   save_user(u,users);self.send_json(200,{"ok":True,"user":u,"botUsername":BOT_USERNAME,"channel":CHANNEL_USERNAME,"minWithdraw":MIN_WITHDRAW,"pointsPerUsdt":POINTS_PER_USDT,"nextCheckinReward":next_checkin(u),"spin":spin_info(u),"mysteryBox":box_info(u),"games":games_info(u),"dailyChallenge":challenge_info(u),"rank":rank_info(u["balance"]),"achievements":achievements(u),"upgradeCosts":upgrade_costs(u),"level":level_info(u),"withdraws":user_withdraws(load_withdraws(),uid)});return
  if path=="/api/ad/challenge":
   if int(u.get("adsToday") or 0)>=DAILY_AD_LIMIT:self.fail(u,"ad_limit_reached");return
   self.send_json(200,{"ok":True,"adToken":issue_ad(uid,body.get("purpose") or "general")});return
  if path=="/api/tap":
   clicks=max(1,min(40,int(body.get("taps") or 1)));mult=2 if time.time()<float(u.get("turboUntil") or 0) else 1;applied=clicks*mult
   stage=int(u["currentStage"]);goal=stage*int(u["stageStep"])
   if int(u["stageClicks"])+applied>=goal:
    u["stageClicks"]=goal
    if not isinstance(u.get("pendingStageBurst"),dict):u["pendingStageBurst"]={"stageNumber":stage,"stageGoal":goal}
   else:u["stageClicks"]=int(u["stageClicks"])+applied
   u["clicks"]=int(u.get("clicks") or 0)+applied;u["dailyTaps"]=int(u.get("dailyTaps") or 0)+applied
   self.reply(u,users,{"appliedTaps":applied});return
  if path=="/api/turbo/activate":
   if not ad_ok(u,body,uid,"turbo"):self.fail(u,"ad_not_verified");return
   count_ad(u);u["turboUntil"]=time.time()+30;self.reply(u,users,{"message":"🚀 توربو نشط 30 ثانية"});return
  if path=="/api/stage-burst/claim":
   pending=u.get("pendingStageBurst")
   if not isinstance(pending,dict):self.fail(u,"no_pending_burst");return
   if not ad_ok(u,body,uid,"stage_burst"):self.fail(u,"ad_not_verified");return
   stage=int(pending.get("stageNumber") or 1);base=stage_reward(stage);boss=30 if stage%3==0 else 0
   streak=int(u.get("dailyBurstStreak") or 0)+1;u["dailyBurstStreak"]=streak
   sb=20 if streak==3 else 40 if streak==5 else 0;total=base+boss+sb
   u.update(pendingStageBurst=None,currentStage=stage+1,stageClicks=0,lastStageBurstReward=base+boss,lastStageBurstDoubled=False)
   count_ad(u);u["balance"]+=total;self.reply(u,users,{"reward":total,"message":f"+{total} نقطة"});return
  if path=="/api/stage-burst/double-ad":
   bonus=int(u.get("lastStageBurstReward") or 0)
   if u.get("lastStageBurstDoubled") or bonus<=0:self.fail(u,"cannot_double");return
   if not ad_ok(u,body,uid,"double_burst"):self.fail(u,"ad_not_verified");return
   u["lastStageBurstDoubled"]=True;count_ad(u);u["balance"]+=bonus;self.reply(u,users,{"reward":bonus,"message":f"+{bonus} نقطة"});return
  if path=="/api/spin":
   if int(u.get("freeSpinsToday") or 0)<=0:self.fail(u,"no_spins");return
   u["freeSpinsToday"]-=1;u["dailySpinsCount"]=int(u.get("dailySpinsCount") or 0)+1
   if not u.get("wheelMilestoneReady"):
    u["wheelMilestoneSpins"]=min(5,int(u.get("wheelMilestoneSpins") or 0)+1)
    if u["wheelMilestoneSpins"]>=5:u["wheelMilestoneReady"]=True
   idx,prize=pick_wheel();bonus,note=surprise();total=prize["coins"]+bonus;u["balance"]+=total
   self.reply(u,users,{"prize":prize,"prizeIndex":idx,"reward":total,"message":f"+{total} نقطة"+(f" ({note})" if note else "")});return
  if path=="/api/spin/grant-ad":
   if int(u.get("adSpinsEarnedToday") or 0)>=int(u["adSpinCap"]):self.fail(u,"ad_spin_limit");return
   if not ad_ok(u,body,uid,"ad_spin"):self.fail(u,"ad_not_verified");return
   count_ad(u);u["adSpinsEarnedToday"]=int(u.get("adSpinsEarnedToday") or 0)+1;u["freeSpinsToday"]=int(u.get("freeSpinsToday") or 0)+1;self.reply(u,users,{"message":"لفة إضافية ✅"});return
  if path=="/api/spin/claim-milestone":
   if not spin_info(u)["milestoneReady"]:self.fail(u,"milestone_not_ready");return
   if not ad_ok(u,body,uid,"wheel_milestone"):self.fail(u,"ad_not_verified");return
   u.update(wheelMilestoneReady=False,wheelMilestoneSpins=0);count_ad(u);u["balance"]+=30;self.reply(u,users,{"reward":30,"message":"+30 نقطة"});return
  if path=="/api/mystery-box/open":
   if not box_info(u)["ready"]:self.fail(u,"box_not_ready");return
   bonus,note=surprise(15,5,15);reward=30+bonus;u.update(boxOpenedToday=True,lastBoxCoinsReward=reward);u["balance"]+=reward;self.reply(u,users,{"reward":reward,"message":f"+{reward} نقطة"});return
  if path=="/api/mystery-box/double-ad":
   bonus=int(u.get("lastBoxCoinsReward") or 0)
   if not box_info(u)["canDoubleWithAd"]:self.fail(u,"cannot_double_box");return
   if not ad_ok(u,body,uid,"double_box"):self.fail(u,"ad_not_verified");return
   u["boxDoubledToday"]=True;count_ad(u);u["balance"]+=bonus;self.reply(u,users,{"reward":bonus,"message":f"+{bonus} نقطة"});return
  if path=="/api/daily-challenge/claim":
   ch=challenge_info(u)
   if ch["claimed"] or not ch["completed"]:self.fail(u,"challenge_not_ready");return
   bonus,note=surprise(15,3,10);reward=25+bonus;u["dailyChallengeClaimedDate"]=today_str();u["balance"]+=reward;self.reply(u,users,{"reward":reward,"message":f"+{reward} نقطة"});return
  if path=="/api/daily-luck-card/claim":
   if u.get("dailyLuckCardClaimedDate")==today_str():self.fail(u,"already_claimed");return
   bonus,note=surprise(15,3,10);reward=20+bonus;u["dailyLuckCardClaimedDate"]=today_str();u["balance"]+=reward;self.reply(u,users,{"reward":reward,"message":f"🃏 +{reward} نقطة"});return
  if path=="/api/games/cards":
   if int(u.get("cardsLeftToday") or 0)<=0:self.fail(u,"no_card_rounds");return
   idx=max(0,min(2,int(body.get("cardIndex") or 0)));u["cardsLeftToday"]-=1
   revealed=[CARD_PRIZES[int.from_bytes(os.urandom(2),"big")%len(CARD_PRIZES)] for _ in range(3)];prize=revealed[idx]
   if prize["wins"]:u["cardsStreakToday"]=int(u.get("cardsStreakToday") or 0)+1;sb=min(6,max(0,u["cardsStreakToday"]-1)*2)
   else:u["cardsStreakToday"]=0;sb=0
   total=prize["coins"]+sb;u["balance"]+=total;self.reply(u,users,{"reward":total,"symbol":prize["symbol"],"revealedCards":revealed,"message":prize["msg"]+(f" +{sb} سلسلة" if sb else "")});return
  if path=="/api/games/arcade/start":
   if int(u.get("arcadeLeftToday") or 0)<=0:self.fail(u,"no_arcade_rounds");return
   sid=uuid.uuid4().hex;ARCADE_SESSIONS[sid]={"uid":uid,"at":time.time()}
   self.send_json(200,{"ok":True,"sessionId":sid,"games":games_info(u)});return
  if path=="/api/games/arcade":
   sess=ARCADE_SESSIONS.pop(str(body.get("sessionId") or ""),None)
   if not sess or sess["uid"]!=uid or not (10<=time.time()-sess["at"]<=60):self.fail(u,"invalid_session");return
   if int(u.get("arcadeLeftToday") or 0)<=0:self.fail(u,"no_arcade_rounds");return
   stars=max(0,min(9,int(body.get("stars") or 0)));reward=min(18,stars*2);u["arcadeLeftToday"]-=1;u["balance"]+=reward;self.reply(u,users,{"reward":reward,"message":f"جمعت {stars} نجوم — +{reward} نقطة"});return
  if path=="/api/games/grant-ad":
   game=str(body.get("game") or "").lower();mp={"cards":("cardsAdUsedToday","cardsLeftToday"),"arcade":("arcadeAdUsedToday","arcadeLeftToday")}
   if game not in mp:self.fail(u,"unknown_game");return
   used,left=mp[game]
   if int(u.get(used) or 0)>=3:self.fail(u,"game_ad_limit");return
   if not ad_ok(u,body,uid,"game_round_"+game):self.fail(u,"ad_not_verified");return
   count_ad(u);u[used]=int(u.get(used) or 0)+1;u[left]=int(u.get(left) or 0)+1;self.reply(u,users,{"message":"جولة إضافية ✅"});return
  if path=="/api/trade/state":
   won=int(u.get("tradesWon") or 0);lost=int(u.get("tradesLost") or 0)
   self.send_json(200,{"ok":True,"assets":trade_state_payload(),"payouts":PAYOUT_BY_DURATION,"maxOpen":MAX_OPEN_TRADES,"pendingTrades":u.get("pendingTrades") or [],"tradeHistory":(u.get("tradeHistory") or [])[:10],"stats":{"won":won,"lost":lost,"winRate":round(won*100/(won+lost)) if won+lost else 0},"user":u});return
  if path=="/api/trade/open":
   asset=str(body.get("asset") or "EURUSD");direction=str(body.get("direction") or "")
   try:amount=int(body.get("amount") or 0);duration=int(body.get("duration") or 30)
   except Exception:amount=0;duration=30
   if len(u.get("pendingTrades") or [])>=MAX_OPEN_TRADES:self.fail(u,"max_trades_open");return
   if asset not in ASSETS or direction not in ("up","down") or duration not in PAYOUT_BY_DURATION or amount<TRADE_MIN or amount>TRADE_MAX or u["balance"]<amount:self.fail(u,"invalid_trade");return
   price=market_tick(asset)["price"];u["balance"]-=amount
   tr={"id":uuid.uuid4().hex[:8],"asset":asset,"direction":direction,"amount":amount,"duration":duration,"payoutRate":PAYOUT_BY_DURATION[duration],"entryPrice":price,"openedAt":int(time.time()),"expiresAt":int(time.time())+duration}
   u["pendingTrades"]=(u.get("pendingTrades") or [])+[tr]
   self.reply(u,users,{"message":"تم فتح الصفقة","pendingTrades":u["pendingTrades"],"assets":trade_state_payload()});return
  if path=="/api/trade/settle":
   open_trades=u.get("pendingTrades") or [];now=time.time()
   expired=[t for t in open_trades if now>=t["expiresAt"]];still=[t for t in open_trades if now<t["expiresAt"]]
   if not expired:self.send_json(200,{"ok":False,"error":"not_expired","pendingTrades":still,"assets":trade_state_payload(),"user":u});return
   results=[]
   for tr in expired:
    exit_price=market_tick(tr["asset"])["price"];entry=tr["entryPrice"];rate=float(tr.get("payoutRate") or TRADE_PAYOUT)
    if exit_price==entry:result="draw";payout=tr["amount"]
    elif (exit_price>entry)==(tr["direction"]=="up"):result="win";payout=int(tr["amount"]*(1+rate));u["tradesWon"]=int(u.get("tradesWon") or 0)+1
    else:result="lose";payout=0;u["tradesLost"]=int(u.get("tradesLost") or 0)+1
    u["balance"]+=payout
    results.append({**tr,"exitPrice":exit_price,"result":result,"payout":payout,"closedAt":int(now)})
   u["pendingTrades"]=still;u["tradeHistory"]=(results+(u.get("tradeHistory") or []))[:20]
   net=sum(r["payout"]-r["amount"] for r in results)
   msg=("ربحت +" if net>0 else "النتيجة ")+str(net)+" نقطة"
   self.reply(u,users,{"message":msg,"tradeResults":results,"pendingTrades":still,"assets":trade_state_payload()});return
  if path=="/api/achievement/claim":
   aid=str(body.get("achievementId") or "");a=next((x for x in ACHIEVEMENTS_DEF if x["id"]==aid),None)
   if not a or u["claimedAchievements"].get(aid) or int(u.get(a["metric"]) or 0)<a["target"]:self.fail(u,"not_unlocked");return
   u["claimedAchievements"][aid]=True;u["balance"]+=a["reward"];self.reply(u,users,{"reward":a["reward"],"message":f"+{a['reward']} نقطة"});return
  if path=="/api/upgrade":
   typ=str(body.get("type") or "");costs=upgrade_costs(u)
   if typ=="ad_spin_cap" and int(u["adSpinCap"])<7 and u["balance"]>=costs[typ]:u["balance"]-=costs[typ];u["adSpinCap"]+=1;self.reply(u,users,{"message":"تمت الترقية ✅"});return
   if typ=="stage_step" and int(u["stageStep"])>400 and u["balance"]>=costs[typ]:u["balance"]-=costs[typ];u["stageStep"]-=50;self.reply(u,users,{"message":"تمت الترقية ✅"});return
   self.fail(u,"cannot_upgrade");return
  if path=="/api/task":
   task=str(body.get("taskId") or "");t=today_str()
   if task=="daily_checkin":
    if u.get("lastCheckinDate")==t:self.fail(u,"already_claimed");return
    u["checkinStreak"]=int(u.get("checkinStreak") or 0)+1 if u.get("lastCheckinDate")==yesterday_str() else 1
    reward=min(70,25+(u["checkinStreak"]-1)*5);u["lastCheckinDate"]=t;u["balance"]+=reward;self.reply(u,users,{"reward":reward,"message":f"+{reward} نقطة"});return
   if task=="join_channel":
    if u["claimed"].get("join_channel"):self.fail(u,"already_claimed");return
    if not channel_member(uid):self.fail(u,"not_channel_member",{"channel":CHANNEL_USERNAME});return
    u["claimed"]["join_channel"]=True;u["balance"]+=50;self.reply(u,users,{"reward":50,"message":"+50 نقطة"});return
   if task=="watch_ad":
    if not ad_ok(u,body,uid,"task_watch_ad"):self.fail(u,"ad_not_verified");return
    count_ad(u);u["balance"]+=50;self.reply(u,users,{"reward":50,"message":"+50 نقطة"});return
   self.fail(u,"unknown_task");return
  if path=="/api/referral":
   ref=str(body.get("referrerId") or "").strip()
   if not ref or ref==uid or u.get("referredBy"):self.fail(u,"invalid_referral");return
   ref_user=get_user(users,ref,create=False)
   if not ref_user:self.fail(u,"referrer_not_found");return
   u["referredBy"]=ref;ref_user["refCount"]=int(ref_user.get("refCount") or 0)+1;ref_user["refEarn"]=int(ref_user.get("refEarn") or 0)+100;ref_user["balance"]+=100
   save_user(ref_user,users);self.reply(u,users,{"message":"تم ربط الإحالة ✅"});return
  if path=="/api/withdraw":
   method=str(body.get("method") or "").lower();wallet=str(body.get("wallet") or "").strip()
   try:amount=int(body.get("amount") or 0)
   except Exception:amount=0
   if method not in ("binance","ccp") or not wallet or amount<MIN_WITHDRAW or u["balance"]<amount:self.fail(u,"invalid_amount_or_balance");return
   if int(u.get("totalAdsWatched") or 0)<5:self.fail(u,"ads_requirement_not_met");return
   if int(u.get("refCount") or 0)<1:self.fail(u,"refs_requirement_not_met");return
   item={"id":f"wd_{uuid.uuid4().hex}","user_id":uid,"user_name":u.get("name"),"method":method,"wallet":wallet,"amount":amount,"usdt_amount":round(amount/POINTS_PER_USDT,3),"dzd_amount":round(amount/POINTS_PER_USDT*DZD_PER_USDT) if method=="ccp" else None,"status":"pending","created_at":int(time.time())}
   if not save_withdraw(item):self.fail(u,"withdraw_save_failed");return
   u["balance"]-=amount;self.reply(u,users,{"withdraw":item,"message":"تم إرسال السحب ✅"});return
  self.send_json(404,{"ok":False,"error":"not_found"})

if __name__=="__main__":
 if not BOT_TOKEN:print("[DiGa] WARNING: BOT_TOKEN missing, all logins will be rejected")
 if not BOT_USERNAME:print("[DiGa] WARNING: BOT_USERNAME missing, referral link will not work")
 print(f"[DiGa] port={PORT} supabase={'ON' if supa_on() else 'OFF'}")
 ThreadingHTTPServer(("0.0.0.0",PORT),Handler).serve_forever()
