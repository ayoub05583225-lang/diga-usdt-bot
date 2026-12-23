import hashlib, hmac, json, os, threading, time, urllib.parse, urllib.request, urllib.error, uuid
from datetime import datetime, timezone, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BOT_TOKEN = os.environ.get('BOT_TOKEN', '').strip()
WEBHOOK_SECRET = os.environ.get('WEBHOOK_SECRET', '').strip()
APP_URL = os.environ.get('APP_URL', '').strip().rstrip('/')
PORT = int(os.environ.get('PORT', '8080'))
ALLOW_DEV = os.environ.get('ALLOW_DEV', '0') == '1'
BOT_USERNAME = os.environ.get('BOT_USERNAME', '').strip().lstrip('@')
CHANNEL = os.environ.get('CHANNEL_USERNAME', '@ayoubhub').strip()
SB_URL = os.environ.get('SUPABASE_URL', '').strip().rstrip('/')
SB_KEY = os.environ.get('SUPABASE_KEY', '').strip()
USERS_T = os.environ.get('SUPABASE_USERS_TABLE', 'users')
WD_T = os.environ.get('SUPABASE_WITHDRAWS_TABLE', 'diga_withdraws')
DB = 'diga_db.json'
WDF = 'withdraws.json'
MIN_WITHDRAW = 100000
POINTS_PER_USDT = 100000
DZD = 240
DAILY_AD_LIMIT = 25
AD_REWARD = 25
MIN_ADS = 5
MIN_REFS = 1
CHALLENGE_R = 20
LUCK_R = 20
MILESTONE_R = 25
BOX_R = 30
REF_R = 25
CHANNEL_R = 40
WHEEL = [
    ('w5', '+5', 5, 24),
    ('w10', '+10', 10, 20),
    ('w25', '+25', 25, 15),
    ('w50', '+50', 50, 8),
    ('w90', '+90', 90, 4),
    ('w20', '+20', 20, 12),
    ('w15', '+15', 15, 14),
    ('w8', '+8', 8, 16),
]
CARDS = [(4, '🪙', '+4'), (8, '💎', '+8'), (14, '👑', '+14'), (5, '⭐', '+5'), (0, '💨', 'فارغة')]
ACH = [
    ('taps_100', '100 ضغطة اليوم', 100, 30, 'dailyTaps'),
    ('taps_500', '500 ضغطة اليوم', 500, 90, 'dailyTaps'),
    ('taps_1500', '1500 ضغطة اليوم', 1500, 225, 'dailyTaps'),
    ('ads_10', '10 إعلانات', 10, 50, 'totalAdsWatched'),
    ('ads_50', '50 إعلان', 50, 200, 'totalAdsWatched'),
    ('refs_1', 'إحالة صديق', 1, 40, 'refCount'),
    ('refs_5', '5 إحالات', 5, 150, 'refCount'),
    ('bal_20000', 'الوصول 20,000', 20000, 60, 'balance'),
]
RANKS = [
    (0, '🥉 برونزي'),
    (10000, '🥈 فضي'),
    (25000, '🥇 ذهبي'),
    (50000, '💠 بلاتيني'),
    (100000, '💎 ماسي'),
]
LOCK = threading.RLock()
TOKENS = {}
ARCADE = {}

def today():
    return datetime.now(timezone.utc).strftime('%Y-%m-%d')

def yday():
    return (datetime.now(timezone.utc) - timedelta(days=1)).strftime('%Y-%m-%d')

def rnd(n):
    return int.from_bytes(os.urandom(4), 'big') % n

def surprise(ch=18, lo=4, hi=12):
    return lo + rnd(hi - lo + 1) if rnd(100) < ch else 0

# ---------- Supabase ----------
def sb(method, path, payload=None, params=None, on_conflict=None):
    if not (SB_URL and SB_KEY):
        return (False, None)
    q_params = dict(params or {})
    if on_conflict:
        q_params['on_conflict'] = on_conflict
    q = '?' + urllib.parse.urlencode(q_params) if q_params else ''
    req = urllib.request.Request(
        f'{SB_URL}/rest/v1/{path}{q}',
        data=json.dumps(payload).encode() if payload is not None else None,
        method=method,
        headers={
            'apikey': SB_KEY,
            'Authorization': f'Bearer {SB_KEY}',
            'Content-Type': 'application/json',
            'Prefer': 'resolution=merge-duplicates,return=representation',
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            raw = r.read().decode()
            return (True, json.loads(raw) if raw else None)
    except Exception as e:
        print('[Supabase]', e)
        return (False, None)

def readj(p, d):
    try:
        with open(p, encoding='utf-8') as f:
            x = json.load(f)
            return x if isinstance(x, type(d)) else d
    except Exception:
        return d

def writej(p, x):
    with open(p + '.tmp', 'w', encoding='utf-8') as f:
        json.dump(x, f, ensure_ascii=False)
    os.replace(p + '.tmp', p)

# ---------- User defaults / daily reset ----------
def default(uid, name):
    t = today()
    return dict(
        user_id=str(uid), name=name, balance=0, clicks=0, currentStage=1, stageClicks=0, stageStep=500,
        dailyTaps=0, dailyTapDate=t, adsToday=0, totalAdsWatched=0, lastAdDate=t,
        freeSpinsToday=1, adSpinsEarnedToday=0, lastSpinDate=t, dailySpinsCount=0,
        wheelMilestoneSpins=0, wheelMilestoneReady=False, dailyChallengeClaimedDate='',
        dailyLuckCardClaimedDate='', boxOpenedToday=False, boxDoubledToday=False, lastBoxReward=0, lastBoxDate=t,
        cardsLeftToday=3, cardsAdUsedToday=0, cardsStreakToday=0, arcadeLeftToday=3, arcadeAdUsedToday=0, lastGamesDate=t,
        adSpinCap=3, refCount=0, refEarn=0, referredBy='', checkinStreak=0, lastCheckinDate='',
        claimed={}, claimedAchievements={}, pendingStageBurst=None, lastStageBurstReward=0,
        lastStageBurstDoubled=False, lastStageBurstDate=t, dailyBurstStreak=0, turboUntil=0,
        tapBucket=40.0, lastTapTs=time.time(),
    )

def normalize(u, name=None):
    d = default(u.get('user_id', ''), name or u.get('name') or 'لاعب')
    for k, v in d.items():
        u.setdefault(k, v)
    t = today()
    if name and u.get('name') in ('', 'لاعب'):
        u['name'] = name
    if u['dailyTapDate'] != t:
        u.update(dailyTapDate=t, dailyTaps=0)
    if u['lastAdDate'] != t:
        u.update(lastAdDate=t, adsToday=0)
    if u['lastSpinDate'] != t:
        u.update(lastSpinDate=t, freeSpinsToday=1, adSpinsEarnedToday=0, dailySpinsCount=0)
    if u['lastBoxDate'] != t:
        u.update(lastBoxDate=t, boxOpenedToday=False, boxDoubledToday=False, lastBoxReward=0)
    if u['lastGamesDate'] != t:
        u.update(lastGamesDate=t, cardsLeftToday=3, cardsAdUsedToday=0, cardsStreakToday=0, arcadeLeftToday=3, arcadeAdUsedToday=0)
    if u['lastStageBurstDate'] != t:
        u.update(lastStageBurstDate=t, dailyBurstStreak=0, lastStageBurstReward=0, lastStageBurstDoubled=True)
    if u.get('achDate') != t:
        u['achDate'] = t
        for a in ('taps_100', 'taps_500', 'taps_1500'):
            u['claimedAchievements'].pop(a, None)
    if u.get('lastCheckinDate') not in (t, yday()):
        u['checkinStreak'] = 0
    u['balance'] = max(0, int(u['balance']))
    u['stageStep'] = max(400, min(500, int(u['stageStep'])))
    u['adSpinCap'] = max(3, min(7, int(u['adSpinCap'])))
    return u

# ---------- Load / save ----------
def load_user(uid, name='لاعب', create=True):
    uid = str(uid)
    if SB_URL and SB_KEY:
        ok, rows = sb('GET', USERS_T, params={'select': 'user_id,data', 'user_id': f'eq.{uid}', 'limit': '1'})
        if ok and rows:
            return normalize(rows[0]['data'], name)
        if ok and not create:
            return None
    with LOCK:
        db = readj(DB, {})
        if uid in db:
            return normalize(db[uid], name)
    return normalize(default(uid, name)) if create else None

def save_user(u):
    uid = str(u['user_id'])
    with LOCK:
        db = readj(DB, {})
        db[uid] = u
        writej(DB, db)
    if SB_URL and SB_KEY:
        ok, _ = sb('POST', USERS_T, [{'user_id': uid, 'data': u}], on_conflict='user_id')
        return ok
    return True

def load_wds(uid=None):
    if SB_URL and SB_KEY:
        p = {'select': 'id,data', 'order': 'created_at.desc', 'limit': '100'}
        if uid:
            p['user_id'] = f'eq.{uid}'
        ok, rows = sb('GET', WD_T, params=p)
        if ok and isinstance(rows, list):
            return [r['data'] for r in rows if isinstance(r.get('data'), dict)]
    items = readj(WDF, [])
    return [x for x in items if not uid or str(x.get('user_id')) == str(uid)][:15]

def save_wd(w):
    with LOCK:
        items = [x for x in readj(WDF, []) if x.get('id') != w['id']]
        items.insert(0, w)
        writej(WDF, items[:500])
    if SB_URL and SB_KEY:
        row = {
            'id': w['id'],
            'user_id': str(w['user_id']),
            'data': w,
            'created_at': datetime.now(timezone.utc).isoformat(),
        }
        ok, _ = sb('POST', WD_T, [row], on_conflict='id')
        return ok
    return True

# ---------- Helpers ----------
def rank(b):
    cur = RANKS[0][1]
    nxt = th = None
    for i, (t, n) in enumerate(RANKS):
        if b >= t:
            cur = n
            nxt, th = (RANKS[i + 1][1], RANKS[i + 1][0]) if i + 1 < len(RANKS) else (None, None)
    return {'name': cur, 'nextRank': nxt, 'nextThreshold': th}

def spin_info(u):
    return {
        'totalLeft': u['freeSpinsToday'], 'adSpinsEarnedToday': u['adSpinsEarnedToday'],
        'adSpinsLimit': u['adSpinCap'], 'milestoneTarget': 5,
        'milestoneProgress': min(5, u['wheelMilestoneSpins']),
        'milestoneReady': bool(u['wheelMilestoneReady']), 'milestoneReward': MILESTONE_R,
    }

def box_info(u):
    return {
        'requiredTaps': 100, 'dailyTaps': u['dailyTaps'],
        'ready': not u['boxOpenedToday'] and u['dailyTaps'] >= 100,
        'openedToday': u['boxOpenedToday'], 'doubledToday': u['boxDoubledToday'],
        'canDoubleWithAd': bool(u['boxOpenedToday'] and not u['boxDoubledToday'] and u['lastBoxReward'] > 0),
    }

def games_info(u):
    return {
        'cardsLeft': u['cardsLeftToday'], 'cardsAdLeft': 3 - u['cardsAdUsedToday'],
        'cardsStreak': u['cardsStreakToday'], 'arcadeLeft': u['arcadeLeftToday'],
        'arcadeAdLeft': 3 - u['arcadeAdUsedToday'], 'arcadeMaxReward': 12,
    }

def chal_info(u):
    done = u['dailyTaps'] >= 100 and u['dailySpinsCount'] >= 1
    return {
        'requiredTaps': 100, 'requiredSpins': 1, 'tapsToday': u['dailyTaps'],
        'spinsToday': u['dailySpinsCount'], 'reward': CHALLENGE_R,
        'completed': done, 'claimed': u['dailyChallengeClaimedDate'] == today(),
    }

def ach_payload(u):
    return [
        {
            'id': aid, 'title': title, 'target': target, 'current': int(u.get(metric) or 0),
            'reward': reward, 'unlocked': int(u.get(metric) or 0) >= target,
            'claimed': bool(u['claimedAchievements'].get(aid)),
        }
        for aid, title, target, reward, metric in ACH
    ]

def costs(u):
    return {
        'ad_spin_cap': 200 + max(0, u['adSpinCap'] - 3) * 100,
        'stage_step': 250 + max(0, (500 - u['stageStep']) // 50) * 125,
    }

def checkin_reward(u):
    s = u['checkinStreak'] + 1 if u['lastCheckinDate'] == yday() else max(1, u['checkinStreak']) if u['lastCheckinDate'] == today() else 1
    return min(75, 25 + (s - 1) * 10)

def public(u):
    x = dict(u)
    x.pop('tapBucket', None)
    x.pop('lastTapTs', None)
    return x

# ---------- Telegram auth & Webhook ----------
def verify(init):
    if not init:
        return None
    p = dict(urllib.parse.parse_qsl(init, keep_blank_values=True))
    h = p.pop('hash', '')
    if not BOT_TOKEN:
        if not ALLOW_DEV:
            return None
    else:
        if not h:
            return None
        dcs = '\n'.join(f'{k}={v}' for k, v in sorted(p.items()))
        secret = hmac.new(b'WebAppData', BOT_TOKEN.encode(), hashlib.sha256).digest()
        calc = hmac.new(secret, dcs.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(calc, h):
            return None
        try:
            if abs(time.time() - int(p.get('auth_date', 0))) > 86400:
                return None
        except Exception:
            return None
    try:
        user = json.loads(p.get('user', '{}'))
        uid = str(user['id'])
        name = ((user.get('first_name') or '') + ' ' + (user.get('last_name') or '')).strip() or user.get('username') or 'لاعب'
        return {'id': uid, 'name': name}
    except Exception:
        return None

def tg_api(method, payload):
    if not BOT_TOKEN:
        return False
    req = urllib.request.Request(
        f'https://api.telegram.org/bot{BOT_TOKEN}/{method}',
        data=json.dumps(payload).encode(),
        method='POST',
        headers={'Content-Type': 'application/json'},
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            return json.loads(r.read().decode()).get('ok', False)
    except Exception as e:
        print('[Telegram]', e)
        return False

def handle_webhook(update, base_url):
    msg = update.get('message') or update.get('edited_message')
    if not msg:
        return
    chat_id = msg.get('chat', {}).get('id')
    text = (msg.get('text') or '').strip()
    user = msg.get('from') or {}
    if not chat_id or not text.startswith('/start'):
        return
    parts = text.split(maxsplit=1)
    start_param = parts[1].strip() if len(parts) > 1 else ''
    uid = str(user.get('id') or chat_id)
    name = ((user.get('first_name') or '') + ' ' + (user.get('last_name') or '')).strip() or user.get('username') or 'لاعب'
    with LOCK:
        u = load_user(uid, name, create=True)
        if start_param.startswith('ref_') and not u.get('referredBy'):
            ref = start_param[4:].strip()
            if ref and ref != uid:
                ru = load_user(ref, create=False)
                if ru:
                    u['referredBy'] = ref
                    ru['refCount'] += 1
                    ru['refEarn'] += REF_R
                    ru['balance'] += REF_R
                    save_user(ru)
        save_user(u)

    app_url = APP_URL or base_url
    if start_param:
        sep = '&' if '?' in app_url else '?'
        app_url = f'{app_url}{sep}startapp={urllib.parse.quote(start_param)}'
    keyboard = {'inline_keyboard': [[{'text': '🪙 فتح DiGa Coin', 'web_app': {'url': app_url}}]]}
    tg_api('sendMessage', {
        'chat_id': chat_id,
        'text': f'أهلاً {name} في DiGa Coin! اضغط الزر بالأسفل لفتح التطبيق.',
        'reply_markup': keyboard,
    })

def channel_ok(uid):
    if not CHANNEL:
        return (True, None)
    if not BOT_TOKEN:
        return (False, 'bot_token_missing')
    chat = CHANNEL if CHANNEL.startswith('@') else '@' + CHANNEL
    try:
        url = f'https://api.telegram.org/bot{BOT_TOKEN}/getChatMember?chat_id={urllib.parse.quote(chat)}&user_id={uid}'
        with urllib.request.urlopen(url, timeout=6) as r:
            d = json.loads(r.read())
        return (d.get('result', {}).get('status') in ('creator', 'administrator', 'member', 'restricted'), None)
    except Exception:
        return (False, 'check_failed')

# ---------- One-time ad tokens ----------
def issue_token(uid, purpose):
    tok = 'ad_' + uuid.uuid4().hex
    with LOCK:
        for k in [k for k, v in TOKENS.items() if time.time() - v[2] > 300]:
            TOKENS.pop(k)
        TOKENS[tok] = (str(uid), purpose, time.time())
    return tok

def consume(tok, uid, purpose):
    with LOCK:
        e = TOKENS.pop(str(tok or ''), None)
    if not e:
        return False
    age = time.time() - e[2]
    return e[0] == str(uid) and e[1] == purpose and (8 <= age <= 300)

# ---------- HTTP server / API routes ----------
class H(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *a):
        pass

    def sendj(self, code, obj):
        raw = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(raw)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(raw)

    def body(self):
        try:
            n = int(self.headers.get('Content-Length', 0))
        except Exception:
            n = 0
        if n <= 0 or n > 262144:
            return {}
        try:
            x = json.loads(self.rfile.read(n))
            return x if isinstance(x, dict) else {}
        except Exception:
            return {}

    def auth(self):
        return verify(self.headers.get('X-Telegram-Init-Data', ''))

    def do_GET(self):
        path = self.path.split('?')[0]
        if path == '/health':
            return self.sendj(200, {'ok': True})
        if path in ('/', '/index.html'):
            p = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'index.html')
            if os.path.exists(p):
                raw = open(p, 'rb').read()
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            else:
                self.sendj(404, {'ok': False, 'error': 'index_missing'})
            return
        if path == '/api/leaderboard':
            users = []
            if SB_URL and SB_KEY:
                ok, rows = sb('GET', USERS_T, params={'select': 'data', 'limit': '500'})
                if ok and isinstance(rows, list):
                    users = [r['data'] for r in rows if isinstance(r.get('data'), dict)]
            if not users:
                users = list(readj(DB, {}).values())
            board = [
                {'name': u.get('name', 'لاعب'), 'balance': int(u.get('balance', 0)), 'rank': rank(int(u.get('balance', 0)))['name']}
                for u in sorted(users, key=lambda x: int(x.get('balance', 0)), reverse=True)[:25]
            ]
            return self.sendj(200, {'ok': True, 'leaderboard': board})
        if path == '/api/withdraws':
            tg = self.auth()
            if not tg:
                return self.sendj(401, {'ok': False, 'error': 'unauthorized'})
            return self.sendj(200, {'ok': True, 'withdraws': load_wds(tg['id'])[:15]})
        self.sendj(404, {'ok': False, 'error': 'not_found'})

    def do_POST(self):
        path = self.path.split('?')[0]
        if path == '/tg/webhook':
            if WEBHOOK_SECRET:
                hdr = self.headers.get('X-Telegram-Bot-Api-Secret-Token', '')
                if not hmac.compare_digest(hdr, WEBHOOK_SECRET):
                    return self.sendj(403, {'ok': False, 'error': 'forbidden'})
            host = self.headers.get('Host', f'localhost:{PORT}')
            proto = self.headers.get('X-Forwarded-Proto', 'https' if not host.startswith('localhost') else 'http')
            update = self.body()
            threading.Thread(target=handle_webhook, args=(update, f'{proto}://{host}'), daemon=True).start()
            return self.sendj(200, {'ok': True})

        tg = self.auth()
        if not tg:
            return self.sendj(401, {'ok': False, 'error': 'unauthorized'})
        b = self.body()
        with LOCK:
            u = load_user(tg['id'], tg['name'])
            self.route(path, b, tg, u)

    def err(self, u, code='error', **kw):
        self.sendj(200, {'ok': False, 'error': code, 'user': public(u), 'rank': rank(u['balance']), **kw})

    def ok(self, u, **kw):
        self.sendj(200, {'ok': True, 'user': public(u), 'rank': rank(u['balance']), **kw})

    def ad_ok(self, u, b, purpose):
        if u['adsToday'] >= DAILY_AD_LIMIT:
            self.err(u, 'ad_limit_reached')
            return False
        if not consume(b.get('adToken'), u['user_id'], purpose):
            self.err(u, 'ad_not_verified')
            return False
        u['adsToday'] += 1
        u['totalAdsWatched'] += 1
        return True

    def route(self, path, b, tg, u):
        if path == '/api/session':
            save_user(u)
            return self.ok(
                u, channel=CHANNEL, botUsername=BOT_USERNAME, minWithdraw=MIN_WITHDRAW,
                minAdsForWithdraw=MIN_ADS, minRefsForWithdraw=MIN_REFS, dailyAdLimit=DAILY_AD_LIMIT,
                pointsPerUsdt=POINTS_PER_USDT, dzdPerUsdt=DZD, adReward=AD_REWARD,
                nextCheckinReward=checkin_reward(u), dailyLuckCardReward=LUCK_R,
                spin=spin_info(u), mysteryBox=box_info(u), games=games_info(u),
                dailyChallenge=chal_info(u), achievements=ach_payload(u),
                upgradeCosts=costs(u), withdraws=load_wds(tg['id'])[:15],
            )
        if path == '/api/ad/challenge':
            if u['adsToday'] >= DAILY_AD_LIMIT:
                return self.err(u, 'ad_limit_reached')
            return self.sendj(200, {'ok': True, 'adToken': issue_token(tg['id'], str(b.get('purpose') or 'general'))})
        if path == '/api/tap':
            now = time.time()
            turbo = now < float(u.get('turboUntil') or 0)
            rate = 16 if turbo else 8
            bucket = min(40, float(u.get('tapBucket', 40)) + (now - float(u.get('lastTapTs', now))) * rate)
            req = max(1, min(40, int(b.get('taps') or 1)))
            applied = int(min(req, bucket))
            if applied <= 0:
                u['tapBucket'] = bucket
                u['lastTapTs'] = now
                save_user(u)
                return self.err(u, 'too_fast', mysteryBox=box_info(u), dailyChallenge=chal_info(u), achievements=ach_payload(u))
            u['tapBucket'] = bucket - applied
            u['lastTapTs'] = now
            goal = u['currentStage'] * u['stageStep']
            if not u['pendingStageBurst']:
                u['stageClicks'] = min(goal, u['stageClicks'] + applied)
                if u['stageClicks'] >= goal:
                    boss = u['currentStage'] % 3 == 0
                    u['pendingStageBurst'] = {
                        'stageNumber': u['currentStage'], 'stageGoal': goal,
                        'minReward': u['currentStage'] * 25,
                        'maxReward': u['currentStage'] * 25 + 100 + (50 if boss else 0),
                    }
            u['clicks'] += applied
            u['dailyTaps'] += applied
            save_user(u)
            return self.ok(u, appliedTaps=applied, mysteryBox=box_info(u), dailyChallenge=chal_info(u), achievements=ach_payload(u))
        if path == '/api/turbo/activate':
            if not self.ad_ok(u, b, 'turbo'):
                return
            u['turboUntil'] = time.time() + 30
            save_user(u)
            return self.ok(u, durationSec=30, multiplier=2)
        if path == '/api/stage-burst/claim':
            p = u['pendingStageBurst']
            if not p:
                return self.err(u, 'no_pending_burst')
            if not self.ad_ok(u, b, 'stage_burst'):
                return
            stage = int(p['stageNumber'])
            base = stage * 25 + rnd(101)
            boss = 50 if stage % 3 == 0 else 0
            u['dailyBurstStreak'] += 1
            streak = 40 if u['dailyBurstStreak'] == 3 else 80 if u['dailyBurstStreak'] == 5 else 0
            total = base + boss + streak
            u.update(pendingStageBurst=None, currentStage=stage + 1, stageClicks=0,
                     lastStageBurstReward=base + boss, lastStageBurstDoubled=False, lastStageBurstDate=today())
            u['balance'] += total
            save_user(u)
            return self.ok(u, reward=total, baseReward=base, bossBonus=boss, streakBonus=streak, dailyBurstStreak=u['dailyBurstStreak'], stageNumber=stage)
        if path == '/api/stage-burst/double-ad':
            if u['lastStageBurstDoubled'] or u['lastStageBurstReward'] <= 0 or u['lastStageBurstDate'] != today():
                return self.err(u, 'cannot_double')
            if not self.ad_ok(u, b, 'double_burst'):
                return
            bonus = u['lastStageBurstReward']
            u['lastStageBurstDoubled'] = True
            u['balance'] += bonus
            save_user(u)
            return self.ok(u, bonus=bonus)
        if path == '/api/spin':
            if u['freeSpinsToday'] <= 0:
                return self.err(u, 'no_spins', spin=spin_info(u))
            u['freeSpinsToday'] -= 1
            u['dailySpinsCount'] += 1
            if not u['wheelMilestoneReady']:
                u['wheelMilestoneSpins'] += 1
                if u['wheelMilestoneSpins'] >= 5:
                    u['wheelMilestoneSpins'] = 5
                    u['wheelMilestoneReady'] = True
            totalw = sum(x[3] for x in WHEEL)
            r = rnd(totalw)
            prize = WHEEL[0]
            for x in WHEEL:
                if r < x[3]:
                    prize = x
                    break
                r -= x[3]
            bonus = surprise()
            total = prize[2] + bonus
            u['balance'] += total
            save_user(u)
            return self.ok(u, prize={'id': prize[0], 'label': prize[1], 'coins': prize[2]}, surpriseBonus=bonus,
                           surpriseNote=f'✨ نفحة حظ: +{bonus}' if bonus else '', spin=spin_info(u), dailyChallenge=chal_info(u))
        if path == '/api/spin/grant-ad':
            if u['adSpinsEarnedToday'] >= u['adSpinCap']:
                return self.err(u, 'ad_spin_limit', spin=spin_info(u))
            if not self.ad_ok(u, b, 'ad_spin'):
                return
            u['adSpinsEarnedToday'] += 1
            u['freeSpinsToday'] += 1
            save_user(u)
            return self.ok(u, spin=spin_info(u))
        if path == '/api/spin/claim-milestone':
            if not u['wheelMilestoneReady']:
                return self.err(u, 'milestone_not_ready', spin=spin_info(u))
            if not self.ad_ok(u, b, 'wheel_milestone'):
                return
            u['wheelMilestoneReady'] = False
            u['wheelMilestoneSpins'] = 0
            u['balance'] += MILESTONE_R
            save_user(u)
            return self.ok(u, reward=MILESTONE_R, spin=spin_info(u))
        if path == '/api/mystery-box/open':
            if u['boxOpenedToday'] or u['dailyTaps'] < 100:
                return self.err(u, 'box_not_ready', mysteryBox=box_info(u))
            bonus = surprise(25, 5, 13)
            total = BOX_R + bonus
            u.update(boxOpenedToday=True, lastBoxReward=total)
            u['balance'] += total
            save_user(u)
            return self.ok(u, reward={'label': f'+{total} نقطة', 'coins': total}, surpriseBonus=bonus,
                           surpriseNote=f'✨ +{bonus}' if bonus else '', mysteryBox=box_info(u))
        if path == '/api/mystery-box/double-ad':
            if not box_info(u)['canDoubleWithAd']:
                return self.err(u, 'cannot_double_box', mysteryBox=box_info(u))
            if not self.ad_ok(u, b, 'double_box'):
                return
            bonus = u['lastBoxReward']
            u['boxDoubledToday'] = True
            u['balance'] += bonus
            save_user(u)
            return self.ok(u, bonus=bonus, mysteryBox=box_info(u))
        if path == '/api/daily-challenge/claim':
            c = chal_info(u)
            if c['claimed'] or not c['completed']:
                return self.err(u, 'challenge_not_ready', dailyChallenge=c)
            bonus = surprise(20, 4, 9)
            total = CHALLENGE_R + bonus
            u['dailyChallengeClaimedDate'] = today()
            u['balance'] += total
            save_user(u)
            return self.ok(u, reward=total, surpriseBonus=bonus, surpriseNote=f'✨ +{bonus}' if bonus else '', dailyChallenge=chal_info(u))
        if path == '/api/daily-luck-card/claim':
            if u['dailyLuckCardClaimedDate'] == today():
                return self.err(u, 'already_claimed')
            bonus = surprise(22, 4, 10)
            total = LUCK_R + bonus
            u['dailyLuckCardClaimedDate'] = today()
            u['balance'] += total
            save_user(u)
            return self.ok(u, reward=total, message=f'🃏 بطاقة حظ اليوم: +{total} نقطة')
        if path == '/api/games/cards':
            if u['cardsLeftToday'] <= 0:
                return self.err(u, 'no_card_rounds', games=games_info(u))
            idx = max(0, min(2, int(b.get('cardIndex') or 0)))
            u['cardsLeftToday'] -= 1
            revealed = [CARDS[rnd(len(CARDS))] for _ in range(3)]
            coins, sym, _ = revealed[idx]
            if coins:
                u['cardsStreakToday'] += 1
                streak = min(5, max(0, u['cardsStreakToday'] - 1))
            else:
                u['cardsStreakToday'] = 0
                streak = 0
            total = coins + streak
            u['balance'] += total
            save_user(u)
            return self.ok(u, message=f'+{total} نقطة' if total else 'بطاقة فارغة', symbol=sym,
                           revealedCards=[{'coins': c, 'symbol': s, 'shortLabel': l} for c, s, l in revealed], games=games_info(u))
        if path == '/api/games/arcade/start':
            if u['arcadeLeftToday'] <= 0:
                return self.err(u, 'no_arcade_rounds', games=games_info(u))
            sid = uuid.uuid4().hex
            ARCADE[sid] = (tg['id'], time.time())
            return self.sendj(200, {'ok': True, 'sessionId': sid})
        if path == '/api/games/arcade':
            sid = str(b.get('sessionId') or '')
            e = ARCADE.pop(sid, None)
            if not e or e[0] != tg['id'] or time.time() - e[1] < 14:
                return self.err(u, 'invalid_arcade_session', games=games_info(u))
            if u['arcadeLeftToday'] <= 0:
                return self.err(u, 'no_arcade_rounds', games=games_info(u))
            stars = max(0, min(9, int(b.get('stars') or 0)))
            reward = min(12, stars * 2 if stars < 9 else 12)
            u['arcadeLeftToday'] -= 1
            u['balance'] += reward
            save_user(u)
            return self.ok(u, reward=reward, message=f'جمعت {stars} نجوم — +{reward} نقطة', games=games_info(u))
        if path == '/api/games/grant-ad':
            game = str(b.get('game') or '')
            mp = {'cards': ('cardsAdUsedToday', 'cardsLeftToday'), 'arcade': ('arcadeAdUsedToday', 'arcadeLeftToday')}
            if game not in mp:
                return self.err(u, 'unknown_game', games=games_info(u))
            used, left = mp[game]
            if u[used] >= 3:
                return self.err(u, 'game_ad_limit', games=games_info(u))
            if not self.ad_ok(u, b, 'game_round_' + game):
                return
            u[used] += 1
            u[left] += 1
            save_user(u)
            return self.ok(u, games=games_info(u))
        if path == '/api/achievement/claim':
            aid = str(b.get('achievementId') or '')
            a = next((x for x in ACH if x[0] == aid), None)
            if not a or u['claimedAchievements'].get(aid) or int(u.get(a[4]) or 0) < a[2]:
                return self.err(u, 'not_unlocked', achievements=ach_payload(u))
            u['claimedAchievements'][aid] = True
            u['balance'] += a[3]
            save_user(u)
            return self.ok(u, reward=a[3], achievements=ach_payload(u))
        if path == '/api/upgrade':
            typ = b.get('type')
            c = costs(u)
            if typ == 'ad_spin_cap' and u['adSpinCap'] < 7 and u['balance'] >= c[typ]:
                u['balance'] -= c[typ]
                u['adSpinCap'] += 1
            elif typ == 'stage_step' and u['stageStep'] > 400 and u['balance'] >= c[typ]:
                u['balance'] -= c[typ]
                u['stageStep'] -= 50
            else:
                return self.err(u, 'cannot_upgrade', upgradeCosts=c, spin=spin_info(u))
            save_user(u)
            return self.ok(u, upgradeCosts=costs(u), spin=spin_info(u))
        if path == '/api/task':
            tid = b.get('taskId')
            if tid == 'daily_checkin':
                if u['lastCheckinDate'] == today():
                    return self.err(u, 'already_claimed')
                u['checkinStreak'] = u['checkinStreak'] + 1 if u['lastCheckinDate'] == yday() else 1
                reward = min(75, 25 + (u['checkinStreak'] - 1) * 10)
                u['lastCheckinDate'] = today()
                u['claimed'][f'daily_checkin_{today()}'] = True
                u['balance'] += reward
                save_user(u)
                return self.ok(u, reward=reward, nextCheckinReward=checkin_reward(u))
            if tid == 'join_channel':
                if u['claimed'].get('join_channel'):
                    return self.err(u, 'already_claimed')
                okc, code = channel_ok(tg['id'])
                if not okc:
                    return self.err(u, code or 'not_channel_member', channel=CHANNEL)
                u['claimed']['join_channel'] = True
                u['balance'] += CHANNEL_R
                save_user(u)
                return self.ok(u, reward=CHANNEL_R)
            if tid == 'watch_ad':
                if not self.ad_ok(u, b, 'task_watch_ad'):
                    return
                u['balance'] += AD_REWARD
                save_user(u)
                return self.ok(u, reward=AD_REWARD)
            return self.err(u, 'unknown_task')
        if path == '/api/referral':
            ref = str(b.get('referrerId') or '')
            if not ref or ref == tg['id'] or u['referredBy']:
                return self.err(u, 'invalid_referral')
            ru = load_user(ref, create=False)
            if not ru:
                return self.err(u, 'referrer_not_found')
            u['referredBy'] = ref
            ru['refCount'] += 1
            ru['refEarn'] += REF_R
            ru['balance'] += REF_R
            if not save_user(ru):
                u['referredBy'] = ''
                return self.err(u, 'save_failed')
            save_user(u)
            return self.ok(u)
        if path == '/api/withdraw':
            method = str(b.get('method') or '').lower()
            wallet = str(b.get('wallet') or '').strip()[:200]
            try:
                amount = int(b.get('amount') or 0)
            except Exception:
                amount = 0
            if method not in ('binance', 'ccp') or not wallet or amount < MIN_WITHDRAW or u['balance'] < amount:
                return self.err(u, 'invalid_amount_or_balance')
            if u['totalAdsWatched'] < MIN_ADS:
                return self.err(u, 'ads_requirement_not_met', requiredAds=MIN_ADS)
            if u['refCount'] < MIN_REFS:
                return self.err(u, 'refs_requirement_not_met', requiredRefs=MIN_REFS)
            usdt = round(amount / POINTS_PER_USDT, 3)
            w = {
                'id': f"wd_{int(time.time())}_{tg['id']}_{uuid.uuid4().hex[:6]}",
                'user_id': tg['id'], 'user_name': u['name'], 'method': method, 'wallet': wallet,
                'amount': amount, 'usdt_amount': usdt,
                'dzd_amount': round(usdt * DZD) if method == 'ccp' else None,
                'status': 'pending', 'created_at': int(time.time()),
            }
            if not save_wd(w):
                return self.err(u, 'save_failed')
            u['balance'] -= amount
            if not save_user(u):
                w['status'] = 'cancelled'
                save_wd(w)
                u['balance'] += amount
                return self.err(u, 'save_failed')
            return self.ok(u, withdraw=w)
        self.sendj(404, {'ok': False, 'error': 'not_found'})

if __name__ == '__main__':
    print(f'[DiGa] port={PORT} supabase={bool(SB_URL and SB_KEY)} bot_token={bool(BOT_TOKEN)} webhook_secret={bool(WEBHOOK_SECRET)}')
    ThreadingHTTPServer(('0.0.0.0', PORT), H).serve_forever()
