Const tg = window.Telegram?.WebApp;
try { tg?.ready?.(); tg?.expand?.(); } catch {}

let S = {}, spinI = {}, box = {}, chal = {}, achs = [], costs = {}, bot = '', channel = '@ayoubhub', adBlockId = '65466';
let adIntervalSec = 180, periodicAdTimer = null, periodicAdShowing = false;
let homeMeta = {}, currentDuoChest = null, isMaintenance = false, adminFilter = 'all', leaderTab = 'balance';
let minWithdrawPts = 250000, pointsPerUsdt = 50000, dzdPerUsdt = 240, fastWithdrawFeeRate = 0.02, dailyAdLimit = 20;
let pending = 0, comboCount = 0, lastComboReset = 0, timer = null, spinTimer = null, angle = 0, busy = false, flushing = false, tradeOpening = false;
let tradeSyncing = false, settling = false, clockOffsetSec = 0, lastDuoSync = 0, turboShownAt = 0, lastPriceSeen = null, leaderLoading = false;
let assets = {}, tradePoll = null, tickUiPoll = null, candleTF = 15, tradeDur = 30, payouts = { 15: 0.7, 30: 0.8, 60: 0.9 }, pendingTrades = [];
let chartHover = null, chartScrubbed = false, flashTimer = null;
let soundOn = localStorage.getItem('digaSound') !== '0';
let hapticOn = localStorage.getItem('digaHaptic') !== '0';
let notifyOn = localStorage.getItem('digaNotify') !== '0';
let _modalCallback = null;
const _copyStore = new Map();

const fallbackGameCatalog = {
  freefire: {
    name: "Free Fire (جواهر)", id_label: "Player ID (أرقام فقط)", pattern: /^\d{5,15}$/, popular: "ff_310",
    packages: { ff_100: { label: "100 جوهرة", cost: 60000 }, ff_310: { label: "310 جوهرة", cost: 180000 }, ff_520: { label: "520 جوهرة", cost: 300000 } }
  },
  pes: {
    name: "eFootball / PES (كوينز)", id_label: "Konami ID / Game ID", pattern: /^[a-zA-Z0-9_-]{4,32}$/, popular: "pes_300",
    packages: { pes_130: { label: "130 كوينز", cost: 75000 }, pes_300: { label: "300 كوينز", cost: 170000 }, pes_1040: { label: "1040 كوينز", cost: 550000 } }
  },
  pubg: {
    name: "PUBG Mobile (UC)", id_label: "Character ID (أرقام فقط)", pattern: /^\d{6,15}$/, popular: "pubg_325",
    packages: { pubg_60: { label: "60 UC", cost: 65000 }, pubg_325: { label: "325 UC", cost: 320000 }, pubg_660: { label: "660 UC", cost: 620000 } }
  }
};
let gameCatalog = fallbackGameCatalog;

const $ = id => document.getElementById(id);
const init = () => tg?.initData || '';
const myTgId = () => String(tg?.initDataUnsafe?.user?.id || S.user_id || '');
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const todayDZ = () => new Date(Date.now() + 3600000).toISOString().slice(0, 10);
function getWeekKeyDZ() {
  const d = new Date(Date.now() + 3600000);
  const utc = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate()));
  const dayNum = utc.getUTCDay() || 7;
  utc.setUTCDate(utc.getUTCDate() + 4 - dayNum);
  const yearStart = new Date(Date.UTC(utc.getUTCFullYear(), 0, 1));
  const weekNo = Math.ceil((((utc - yearStart) / 86400000) + 1) / 7);
  return `${utc.getUTCFullYear()}-W${String(weekNo).padStart(2, '0')}`;
}
const isValidUserTarget = v => /^@?[a-zA-Z0-9_]{3,32}$/.test(v) || /^\d{5,15}$/.test(v);
const isSelfTarget = v => {
  const clean = String(v || '').replace(/^@/, '').toLowerCase();
  const meId = myTgId().toLowerCase();
  const meUser = String(S.username || '').replace(/^@/, '').toLowerCase();
  return Boolean(clean && ((meId && clean === meId) || (meUser && clean === meUser)));
};
const makeIdemKey = path => path + ':' + Date.now().toString(36) + ':' + Math.random().toString(36).slice(2, 8);
const makeReqId = () => 'req_' + Date.now().toString(36) + '_' + Math.random().toString(36).slice(2, 7);

const SKELETON_TARGETS = [
  { id: 'balance', h: '42px', w: '190px' },
  { id: 'usdt', h: '16px', w: '92px' },
  { id: 'bankBal', h: '28px', w: '130px' },
  { id: 'board', h: '120px', w: '' }
];
function setLoadingSkeleton(isLoading) {
  SKELETON_TARGETS.forEach(({ id, h, w }) => {
    const el = $(id);
    if (!el) return;
    if (isLoading) {
      if (!el.dataset.prevDisplay) el.dataset.prevDisplay = el.style.display || '';
      el.classList.add('skeleton');
      el.style.minHeight = h;
      if (w) el.style.width = w;
      if (id !== 'board') el.style.display = 'inline-block';
    } else {
      el.classList.remove('skeleton');
      el.style.minHeight = '';
      el.style.width = '';
      if (id !== 'board') el.style.display = el.dataset.prevDisplay || '';
      delete el.dataset.prevDisplay;
    }
  });
}
function syncGiftReadyState(pctStage = 0) {
  const coinBtn = $('coin');
  if (!coinBtn) return;
  const isReady = Boolean(
    S.pendingStageBurst ||
    (!box.openedToday && box.ready) ||
    pctStage >= 100
  );
  coinBtn.classList.toggle('ready', isReady);
  coinBtn.dataset.ready = isReady ? '1' : '0';
}
window.DiGaUI = Object.assign(window.DiGaUI || {}, { setLoadingSkeleton, syncGiftReadyState });
setLoadingSkeleton(true);

async function copyTextSafe(txt) {
  if (!txt) return false;
  try { if (navigator.clipboard?.writeText) { await navigator.clipboard.writeText(txt); return true; } } catch {}
  try {
    const ta = document.createElement('textarea');
    ta.value = txt; ta.style.position = 'fixed'; ta.style.opacity = '0';
    document.body.appendChild(ta); ta.select();
    const ok = document.execCommand('copy'); ta.remove(); return ok;
  } catch { return false; }
}
function registerCopy(txt) {
  if (_copyStore.size > 400) _copyStore.clear();
  const k = 'c_' + Math.random().toString(36).slice(2, 9);
  _copyStore.set(k, String(txt || ''));
  return k;
}
async function copyByKey(k) {
  const txt = _copyStore.get(k) || '';
  toast(await copyTextSafe(txt) ? 'تم النسخ ✅' : 'تعذر النسخ', txt ? 'ok' : 'err');
}

function hideSplash() {
  const sp = $('splash');
  if (!sp || sp.dataset.done) return;
  sp.dataset.done = '1'; sp.style.opacity = '0';
  setTimeout(() => { try { sp.remove(); } catch {} }, 360);
}

function applyTheme(themeId) {
  const allowed = ['holo', 'gold', 'trade', 'arcade', 'nebula', 'matrix', 'solar', 'void'];
  const val = allowed.includes(themeId) ? themeId : 'holo';
  document.body.dataset.theme = val;
}

function loadGamePrefs() {
  try {
    const saved = JSON.parse(localStorage.getItem('digaGamePrefs') || '{}');
    const g = $('gtGame')?.value || 'freefire';
    const gPref = saved[g] || {};
    if ($('gtPlayerId')) $('gtPlayerId').value = gPref.player_id || '';
    if ($('gtServer')) $('gtServer').value = gPref.server || '';
  } catch {}
}
function saveGamePrefs() {
  try {
    const saved = JSON.parse(localStorage.getItem('digaGamePrefs') || '{}');
    const g = $('gtGame')?.value || 'freefire';
    saved[g] = { player_id: ($('gtPlayerId')?.value || '').trim(), server: ($('gtServer')?.value || '').trim() };
    localStorage.setItem('digaGamePrefs', JSON.stringify(saved));
  } catch {}
}
function onGameChange() { renderGamePackages(); loadGamePrefs(); }
function selectPkgCard(pkgId) { const pkgEl = $('gtPkg'); if (pkgEl) pkgEl.value = pkgId; renderGamePackages(); }
function renderGamePackages() {
  const gameEl = $('gtGame'), pkgEl = $('gtPkg'), cardsEl = $('gtPkgCards'), labelEl = $('gtIdLabel');
  if (!gameEl || !pkgEl) return;
  const g = gameCatalog[gameEl.value] || fallbackGameCatalog[gameEl.value];
  if (!g) return;
  if (labelEl) labelEl.textContent = g.id_label || 'Player ID';
  const entries = Object.entries(g.packages || {});
  const prevVal = pkgEl.value;
  pkgEl.innerHTML = entries.map(([id, info]) => `<option value="${esc(id)}">${esc(info.label)}</option>`).join('');
  const activeId = (g.packages && g.packages[prevVal]) ? prevVal : (g.popular || entries[0]?.[0] || '');
  pkgEl.value = activeId;
  if (cardsEl) {
    const bal = S.balance || 0;
    cardsEl.innerHTML = entries.map(([id, info]) => {
      const cost = Number(info.cost || 0), ok = bal >= cost, isSel = id === activeId, isPop = id === g.popular;
      return `<button type="button" class="pkg-card ${isSel ? 'selected' : ''} ${ok ? '' : 'locked'}" onclick="selectPkgCard('${esc(id)}')">
        ${isPop ? '<span class="pkg-tag">الأكثر طلباً</span>' : ''}
        <b>${esc(info.label)}</b>
        <small>${cost.toLocaleString()} نقطة</small>
        <small style="color:${ok ? 'var(--ok)' : 'var(--warn)'}">${ok ? 'متاح' : 'ينقصك ' + Math.max(0, cost - bal).toLocaleString()}</small>
      </button>`;
    }).join('');
  }
}
function validatePlayerId(game, playerId) {
  const g = gameCatalog[game] || fallbackGameCatalog[game];
  return (g?.pattern || /^[a-zA-Z0-9_-]{4,32}$/).test(playerId);
}
async function submitGameTopup() {
  if (isMaintenance) return toast('البوت في وضع صيانة حالياً', 'err');
  const game = $('gtGame')?.value || 'freefire', package_id = $('gtPkg')?.value || '';
  const player_id = ($('gtPlayerId')?.value || '').trim(), server = ($('gtServer')?.value || '').trim();
  if (!validatePlayerId(game, player_id)) {
    if ($('gtStatus')) $('gtStatus').textContent = 'صيغة ID غير مطابقة للعبة المختارة.';
    return toast('تحقق من صيغة ID اللاعب', 'err');
  }
  const g = gameCatalog[game] || fallbackGameCatalog[game], pkg = g?.packages?.[package_id], cost = Number(pkg?.cost || 0);
  if ((S.balance || 0) < cost) {
    if ($('gtStatus')) $('gtStatus').textContent = 'رصيدك غير كافٍ لهذه الباقة.';
    return toast('الرصيد غير كافٍ', 'err');
  }
  const btn = $('gtSubmitBtn');
  if (btn) { btn.disabled = true; btn.classList.add('busy'); }
  openModal('تأكيد شحن لعبة', `<p class="muted">اللعبة: <b>${esc(g?.name || game)}</b><br/>الباقة: <b>${esc(pkg?.label || package_id)}</b><br/>ID: <b>${esc(player_id)}</b><br/>الخصم: <b>${cost.toLocaleString()}</b> نقطة</p>`, async () => {
    closeModal(false);
    if ($('gtStatus')) $('gtStatus').textContent = 'جاري إرسال الطلب...';
    try {
      const d = await post('/api/game-topup', { game, package_id, player_id, server }, { idemKey: makeIdemKey('/api/game-topup') });
      if (d?.ok) { saveGamePrefs(); if ($('gtStatus')) $('gtStatus').textContent = d.message || 'تم إرسال طلب الشحن ✅'; apply(d); renderHome({ ...homeMeta, ...d }); }
      else if ($('gtStatus')) $('gtStatus').textContent = errMsg(d);
    } finally { if (btn) { btn.disabled = false; btn.classList.remove('busy'); } }
  }, () => { if (btn) { btn.disabled = false; btn.classList.remove('busy'); } });
}

function playTone(kind = 'ok') {
  if (!soundOn || document.body.classList.contains('lite')) return;
  try {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return;
    if (!window._actx) window._actx = new AudioCtx();
    const ctx = window._actx;
    if (ctx.state === 'suspended') ctx.resume().catch(() => {});
    const osc = ctx.createOscillator(), gain = ctx.createGain();
    osc.type = kind === 'err' ? 'sawtooth' : 'triangle';
    osc.frequency.value = kind === 'ok' ? 660 : kind === 'err' ? 220 : 480;
    gain.gain.setValueAtTime(0.035, ctx.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.0008, ctx.currentTime + 0.13);
    osc.connect(gain); gain.connect(ctx.destination); osc.start(); osc.stop(ctx.currentTime + 0.14);
  } catch {}
}
function vibe(type = 'impact') {
  if (type === 'ok' || type === 'err') playTone(type);
  if (!hapticOn) return;
  try {
    if (type === 'ok') tg?.HapticFeedback?.notificationOccurred?.('success');
    else if (type === 'err') tg?.HapticFeedback?.notificationOccurred?.('error');
    else tg?.HapticFeedback?.impactOccurred?.('light');
  } catch {}
}

(function networkWatch() {
  const bar = $('offlineBar');
  if (!bar) return;
  const sync = () => { bar.style.display = navigator.onLine ? 'none' : 'block'; };
  addEventListener('offline', sync);
  addEventListener('online', () => { sync(); if (init()) api('/api/session', { device: navigator.userAgent + '|' + screen.width + 'x' + screen.height }).then(d => { if (d?.ok) apply(d); }); });
  sync();
})();

function startTradeLoops() {
  clearInterval(tradePoll);
  clearInterval(tickUiPoll);
  if (document.body.dataset.page === 'trade' && init()) {
    tradeState();
    tradePoll = setInterval(tradeState, 1600);
    tickUiPoll = setInterval(tickTradeUi, 500);
  }
}

document.addEventListener('visibilitychange', () => {
  if (document.hidden) {
    clearInterval(tradePoll); clearInterval(tickUiPoll);
    if (pending) flush();
  } else {
    startPeriodicAdLoop();
    startTradeLoops();
  }
});

function openModal(title, fieldsHtml, onConfirm, onCancel = null) {
  if ($('modalTitle')) $('modalTitle').textContent = title;
  if ($('modalBody')) $('modalBody').innerHTML = fieldsHtml;
  _modalCallback = onConfirm;
  if ($('modalBackdrop')) {
    $('modalBackdrop')._onCancel = onCancel;
    $('modalBackdrop').classList.add('open');
  }
}
function closeModal(fireCancel = true) {
  const bd = $('modalBackdrop');
  const cb = bd?._onCancel;
  if (bd) bd.classList.remove('open');
  _modalCallback = null;
  if (bd) bd._onCancel = null;
  if (fireCancel && typeof cb === 'function') cb();
}
if ($('modalOk')) $('modalOk').onclick = () => { if (_modalCallback) _modalCallback(); };
if ($('modalBackdrop')) $('modalBackdrop').addEventListener('click', e => { if (e.target === $('modalBackdrop')) closeModal(true); });
function openSettings() { $('settingsModal')?.classList.add('open'); }
function closeSettings() { $('settingsModal')?.classList.remove('open'); }
if ($('settingsModal')) $('settingsModal').addEventListener('click', e => { if (e.target === $('settingsModal')) closeSettings(); });
document.addEventListener('keydown', e => { if (e.key === 'Escape') { closeModal(true); closeSettings(); document.body.classList.remove('focus'); } });

function errMsg(d) {
  const m = {
    already_claimed: 'تم الاستلام مسبقاً', already: 'تم تنفيذها مسبقاً', not_ready: 'غير جاهز بعد',
    goal_not_reached: 'لم يكتمل هدف 500 اليومي في السجل بعد',
    not_unlocked: 'الإنجاز غير مكتمل بعد', not_available: 'غير متاح حالياً',
    box_not_ready: 'الصندوق غير جاهز بعد', challenge_not_ready: 'التحدي لم يكتمل بعد',
    challenge_not_found: 'التحدي غير موجود أو منتهي', milestone_not_ready: 'المرحلة لم تكتمل بعد',
    ads_requirement_not_met: 'يجب إكمال الإعلانات المطلوبة أولاً', refs_requirement_not_met: 'يجب إكمال الإحالات المطلوبة أولاً',
    ad_limit_reached: 'تم الوصول للحد اليومي للإعلانات', ad_not_verified: 'تعذر التحقق من الإعلان',
    insufficient_balance: 'الرصيد غير كافٍ', no_balance: 'الرصيد غير كافٍ', forbidden: 'صلاحيات غير كافية',
    join_first: 'اشترك في القناة أولاً', max_trades_open: 'وصلت للحد الأقصى من الصفقات المفتوحة',
    invalid_amount_or_balance: 'المبلغ أو الرصيد غير صالح', invalid_game_order: 'بيانات طلب الشحن غير صالحة',
    invalid_player_id: 'صيغة ID اللاعب غير صحيحة',
    invalid_gift: 'بيانات الهدية أو الرصيد غير صالحة', gift_save_failed: 'تعذر حفظ الهدية، تم التراجع تلقائياً',
    invalid_partner_id: 'ID الصديق غير صالح', duo_not_found: 'الصندوق غير موجود',
    only_partner_can_accept: 'القبول متاح للطرف الثاني فقط', duo_expired: 'انتهت صلاحية الصندوق',
    duo_not_ready: 'لم يكتمل شرط الثنائي بعد', pending_partner: 'بانتظار إكمال الصديق لشرط الصندوق',
    withdraw_save_failed: 'تعذر حفظ طلب السحب، حاول مرة أخرى', maintenance: 'البوت في وضع صيانة حالياً', banned: 'الحساب محظور مؤقتاً',
  };
  const base = (d && d.message) || m[d && d.error] || 'تعذرت العملية';
  return (d && d.requestId) ? `${base} (${d.requestId})` : base;
}

function toast(msg, kind = 'info') {
  if (!notifyOn && kind === 'info' && !msg.includes('ربحت')) return;
  const el = $('toast');
  if (!el) return;
  el.textContent = msg;
  el.style.borderColor = kind === 'err' ? 'var(--err)' : kind === 'ok' ? 'var(--ok)' : 'var(--accent)';
  el.classList.add('show');
  clearTimeout(window._toastT);
  window._toastT = setTimeout(() => { el.classList.remove('show'); }, 2600);
}

function page(p, btn, save = true) {
  if (!['home', 'tasks', 'trade', 'withdraw', 'leader'].includes(p)) p = 'home';
  document.body.dataset.page = p;
  if ($('pageTitle')) $('pageTitle').textContent = ({ home: 'الرئيسية', tasks: 'المهام', trade: 'التداول', withdraw: 'السحب', leader: 'الترتيب' })[p] || '';
  if (save) { try { localStorage.setItem('lastPage', p); } catch {} }
  document.querySelectorAll('.page').forEach(x => x.classList.remove('active'));
  $('p-' + p)?.classList.add('active');
  document.querySelectorAll('.nav button').forEach(x => x.classList.toggle('active', x.dataset.p === p));
  clearInterval(tradePoll); clearInterval(tickUiPoll);
  if (p === 'tasks') duoLoad(true);
  if (p === 'leader') leader();
  if (p === 'withdraw') renderGamePackages();
  if (p === 'trade') {
    drawChart();
    startTradeLoops();
  }
}

async function api(path, body = {}, method = 'POST', extraHeaders = {}) {
  const ctrl = new AbortController();
  const latTimer = setTimeout(() => { if ($('latencyBar')) $('latencyBar').style.display = 'block'; }, 1800);
  const to = setTimeout(() => ctrl.abort(), 9000);
  try {
    const headers = { 'Content-Type': 'application/json', 'X-Telegram-Init-Data': init(), 'X-Request-ID': makeReqId(), ...extraHeaders };
    const opts = { method, headers, signal: ctrl.signal };
    if (method !== 'GET') opts.body = JSON.stringify(body);
    const r = await fetch(path, opts);
    const d = await r.json().catch(() => ({}));
    if (!r.ok) {
      if ($('offlineBar') && (r.status >= 500 || !navigator.onLine)) $('offlineBar').style.display = 'block';
      return { ok: false, error: d.error || `http_${r.status}`, ...d };
    }
    if ($('offlineBar') && navigator.onLine) $('offlineBar').style.display = 'none';
    return d;
  } catch {
    if ($('offlineBar')) $('offlineBar').style.display = 'block';
    return { ok: false, error: 'network_error' };
  } finally {
    clearTimeout(to); clearTimeout(latTimer); if ($('latencyBar')) $('latencyBar').style.display = 'none';
  }
}

async function triggerPeriodicAd() {
  if (periodicAdShowing || document.hidden || isMaintenance || !init()) return;
  if (!window.Adsgram || typeof window.Adsgram.init !== 'function') return;
  periodicAdShowing = true;
  try {
    const ch = await api('/api/ad/challenge', { purpose: 'periodic_ad' });
    if (!ch?.ok || !ch.adToken) return;
    await Promise.race([
      window.Adsgram.init({ blockId: String(adBlockId || '65466') }).show(),
      new Promise((_, rej) => setTimeout(() => rej(new Error('ad_timeout')), 45000)),
    ]);
    await api('/api/ad/periodic-seen', { adToken: ch.adToken });
  } catch {}
  finally { periodicAdShowing = false; }
}

function startPeriodicAdLoop() {
  if (periodicAdTimer) clearInterval(periodicAdTimer);
  const sec = Math.max(30, Number(adIntervalSec) || 180);
  periodicAdTimer = setInterval(triggerPeriodicAd, sec * 1000);
}

async function copyMyId() {
  const id = myTgId();
  if (!id) return toast('المعرّف غير متاح بعد', 'err');
  toast(await copyTextSafe(id) ? 'تم النسخ ✅' : 'تعذر النسخ', 'ok');
}

function renderDuo(chest) {
  currentDuoChest = chest || null;
  const badge = $('duoStatusBadge'), createRow = $('duoCreateRow'), boxEl = $('duoProgressBox');
  const acceptBtn = $('duoAcceptBtn'), claimBtn = $('duoClaimBtn');
  if ($('duoMyId')) $('duoMyId').textContent = myTgId() || '--';
  if (!badge || !createRow || !boxEl) return;
  if (!chest || chest.status === 'expired' || chest.status === 'claimed') {
    badge.textContent = chest?.status === 'claimed' ? 'تم الفتح' : 'جاهز لدعوة';
    createRow.style.display = 'flex'; boxEl.style.display = chest ? 'block' : 'none';
    if (acceptBtn) acceptBtn.style.display = 'none';
    if (claimBtn) claimBtn.style.display = 'none';
    if (chest) {
      if ($('duoMeLine')) $('duoMeLine').textContent = `آخر صندوق: ${chest.status}`;
      if ($('duoPartnerLine')) $('duoPartnerLine').textContent = '';
      if ($('duoTimerLine')) $('duoTimerLine').textContent = '';
      if ($('duoMePct')) $('duoMePct').textContent = '';
      if ($('duoPartnerPct')) $('duoPartnerPct').textContent = '';
    }
    return;
  }
  createRow.style.display = 'none'; boxEl.style.display = 'block';
  badge.textContent = chest.status === 'pending' ? 'بانتظار القبول' : (chest.status === 'ready' ? 'جاهز للفتح!' : 'قيد التنفيذ');
  const uid = myTgId(), isA = uid && uid === String(chest.a_id);
  const myTaps = isA ? chest.a_taps : chest.b_taps, myTrades = isA ? chest.a_trades : chest.b_trades;
  const opTaps = isA ? chest.b_taps : chest.a_taps, opTrades = isA ? chest.b_trades : chest.a_trades;
  const tTaps = Math.max(1, chest.target_taps || 100), tTrades = Math.max(1, chest.target_trades || 1);
  const myPct = Math.min(100, Math.round(((Math.min(myTaps, tTaps) / tTaps + Math.min(myTrades, tTrades) / tTrades) / 2) * 100));
  const opPct = Math.min(100, Math.round(((Math.min(opTaps, tTaps) / tTaps + Math.min(opTrades, tTrades) / tTrades) / 2) * 100));
  if ($('duoMeLine')) $('duoMeLine').textContent = `أنت: ${myTaps}/${chest.target_taps} ضغطة · ${myTrades}/${chest.target_trades} صفقة`;
  if ($('duoPartnerLine')) $('duoPartnerLine').textContent = `الصديق (${isA ? chest.b_id : chest.a_id}): ${opTaps}/${chest.target_taps} ضغطة · ${opTrades}/${chest.target_trades} صفقة`;
  if ($('duoMePct')) $('duoMePct').textContent = myPct + '%';
  if ($('duoPartnerPct')) $('duoPartnerPct').textContent = opPct + '%';
  if ($('duoMeFill')) $('duoMeFill').style.width = myPct + '%';
  if ($('duoPartnerFill')) $('duoPartnerFill').style.width = opPct + '%';
  const hrs = Math.floor((chest.remaining_sec || 0) / 3600), mins = Math.floor(((chest.remaining_sec || 0) % 3600) / 60);
  if ($('duoTimerLine')) $('duoTimerLine').textContent = `الوقت المتبقي: ${hrs}س ${mins}د`;
  if (acceptBtn) acceptBtn.style.display = (chest.status === 'pending' && String(chest.b_id) === uid) ? 'inline-block' : 'none';
  if (claimBtn) claimBtn.style.display = chest.can_claim ? 'inline-block' : 'none';
  updateNotifDot(); renderQuickNext();
}

async function duoLoad(force = false) {
  if (!init()) return;
  const now = Date.now();
  if (!force && now - lastDuoSync < 8000) return;
  lastDuoSync = now;
  const d = await api('/api/duo/status', {}, 'GET');
  if (d && d.ok) renderDuo(d.chest);
}
async function duoCreate() {
  const partner_id = $('duoPartnerInput')?.value.trim() || '';
  if (!partner_id) return toast('أدخل ID الصديق', 'err');
  const d = await api('/api/duo/create', { partner_id });
  if (d && d.ok) { renderDuo(d.chest); toast('تم إرسال الدعوة ✅', 'ok'); } else toast(errMsg(d), 'err');
}
async function duoAccept() {
  if (!currentDuoChest) return;
  const d = await api('/api/duo/accept', { chest_id: currentDuoChest.id });
  if (d && d.ok) { renderDuo(d.chest); toast('تم تفعيل الصندوق ✅', 'ok'); } else toast(errMsg(d), 'err');
}
async function duoClaim() {
  if (!currentDuoChest) return;
  const d = await api('/api/duo/claim', { chest_id: currentDuoChest.id }, 'POST', { 'X-Idempotency-Key': makeIdemKey('/api/duo/claim') });
  if (d && d.ok) {
    apply(d); renderHome({ ...homeMeta, ...d }); renderDuo(d.chest); await duoLoad(true);
    toast(d.message || `+${d.reward || d.chest?.reward_pts || 150} نقطة 🎉`, 'ok');
  } else {
    if (d?.chest) renderDuo(d.chest);
    toast(d?.error === 'pending_partner' ? 'بانتظار إكمال الصديق لشرط الصندوق' : errMsg(d), 'err');
  }
}

function updateNotifDot() {
  const duoReady = Boolean(currentDuoChest && currentDuoChest.can_claim);
  const canClaimAny = duoReady || (!box.openedToday && box.ready) || (chal.completed && !chal.claimed) || (S.lastCheckinDate !== todayDZ()) || (S.dailyLuckCardClaimedDate !== todayDZ());
  if ($('notifDot')) $('notifDot').style.display = canClaimAny ? 'block' : 'none';
}
function renderQuickNext() {
  const txt = $('quickNextTxt'), btn = $('quickNextBtn');
  if (!txt || !btn) return;
  if (currentDuoChest && currentDuoChest.can_claim) { txt.textContent = '🎁 صندوق الثنائي جاهز للفتح (+150)'; btn.textContent = 'فتح'; btn.dataset.act = 'duo'; }
  else if (S.dailyLuckCardClaimedDate !== todayDZ()) { txt.textContent = '🃏 بطاقة حظ اليوم متاحة للكشف'; btn.textContent = 'كشف'; btn.dataset.act = 'luck'; }
  else if (S.lastCheckinDate !== todayDZ()) { txt.textContent = '📅 تسجيل الدخول اليومي جاهز'; btn.textContent = 'استلام'; btn.dataset.act = 'checkin'; }
  else { txt.textContent = '📺 شاهد إعلانًا سريعًا (+50 نقطة)'; btn.textContent = 'مشاهدة'; btn.dataset.act = 'ad'; }
}
function quickNextAction() {
  const act = $('quickNextBtn')?.dataset.act;
  if (act === 'duo') return page('tasks', document.querySelector('[data-p=tasks]'));
  if (act === 'luck') return post('/api/daily-luck-card/claim');
  if (act === 'checkin') return task('daily_checkin');
  return task('watch_ad');
}
async function startQuick60() {
  toast('⚡ بدء جلسة 60 ثانية', 'info');
  if (S.lastCheckinDate !== todayDZ()) await post('/api/task', { taskId: 'daily_checkin' });
  pending += 15;
  await flush();
  page('trade', document.querySelector('[data-p=trade]'));
}

function renderGamification(d) {
  const fd = d.flashDrop;
  if (fd && $('flashDesc') && $('flashClaimBtn') && $('flashTimer')) {
    $('flashDesc').textContent = fd.active
      ? `نافذة نشطة الآن! المكافأة +${fd.reward} نقطة.`
      : 'النافذة القادمة قريباً، تابع العداد.';
    $('flashClaimBtn').disabled = !fd.active;
    clearInterval(flashTimer);
    let rem = Math.max(0, Number(fd.remainingSec || 0));
    const paint = () => {
      const m = String(Math.floor(rem / 60)).padStart(2, '0');
      const s = String(rem % 60).padStart(2, '0');
      if ($('flashTimer')) $('flashTimer').textContent = `${m}:${s}`;
      rem = Math.max(0, rem - 1);
    };
    paint();
    flashTimer = setInterval(paint, 1000);
  }

  const sn = d.season;
  if (sn) {
    if ($('seasonLvl')) $('seasonLvl').textContent = `المستوى ${sn.level || 1}`;
    if ($('seasonFill')) $('seasonFill').style.width = Math.min(100, ((sn.xp || 0) / Math.max(1, sn.xpNeed || 500)) * 100) + '%';
    if ($('seasonXpTxt')) $('seasonXpTxt').textContent = `${sn.xp || 0}/${sn.xpNeed || 500} XP`;
    if ($('seasonClaimBtn')) {
      $('seasonClaimBtn').disabled = !sn.canClaim;
      $('seasonClaimBtn').textContent = sn.canClaim ? `استلام +${sn.reward}` : 'مكتمل';
    }
  }

  const v = d.vault;
  if (v) {
    if ($('vaultStatus')) {
      if (!v.locked) $('vaultStatus').textContent = 'فارغة';
      else if (v.ready) $('vaultStatus').textContent = `جاهزة (+${v.reward})`;
      else $('vaultStatus').textContent = `مقفلة (${Math.ceil((v.remainingSec || 0) / 3600)}س)`;
    }
    if ($('vaultLockBtn')) $('vaultLockBtn').disabled = Boolean(v.locked);
    if ($('vaultClaimBtn')) $('vaultClaimBtn').style.display = (v.locked && v.ready) ? 'block' : 'none';
  }

  const sq = d.squad;
  if ($('squadPts')) $('squadPts').textContent = sq ? `${sq.code} · ${Number(sq.points || 0).toLocaleString()} نقطة` : 'غير منضم';
  if ($('squadMembers')) $('squadMembers').textContent = sq?.members?.length ? `الأعضاء: ${sq.members.join('، ')}` : 'أنشئ فريقاً من 3–5 لاعبين لرفع الإحالات.';

  if (d.riskCard && $('riskSafeBtn') && $('riskHighBtn')) {
    const done = d.riskCard.claimedDate === todayDZ();
    $('riskSafeBtn').disabled = done;
    $('riskHighBtn').disabled = done;
  }

  if (d.bestMoments && $('bestMomentsTxt')) {
    $('bestMomentsTxt').textContent = `🏅 أفضل لحظاتك: أعلى صفقة +${d.bestMoments.bestTradeProfit || 0} · سلسلة انفجارات ${d.bestMoments.bestBurstStreak || 0}`;
  }

  if ($('titlesVault')) {
    const unlocked = (achs || []).filter(a => a.unlocked || a.claimed).map(a => `🏅 ${a.title}`);
    if ((S.tradesWon || 0) >= 3) unlocked.unshift('📈 قناص التداول');
    if ((S.checkinStreak || 0) >= 7) unlocked.unshift('🔥 ملك المواظبة');
    $('titlesVault').innerHTML = unlocked.length ? unlocked.map(t => `<span class="chip" style="display:inline-block;margin:2px">${esc(t)}</span>`).join('') : 'تُفتح تلقائياً بالإنجازات والبطولات';
  }
}

async function lockVault() {
  const amount = Math.floor(+($('vaultAmt')?.value) || 0);
  if (amount < 100) return toast('الحد الأدنى للرهن 100 نقطة', 'err');
  const d = await post('/api/vault/lock', { amount });
  if (d?.ok) renderGamification({ ...homeMeta, ...d });
}
async function squadAction(action) {
  const code = ($('squadCodeInput')?.value || '').trim();
  const path = action === 'create' ? '/api/squad/create' : '/api/squad/join';
  const d = await post(path, { code });
  if (d?.ok) renderGamification({ ...homeMeta, ...d });
}

function apply(d) {
  if (!d || typeof d !== 'object') return;
  if (d.user) S = { ...S, ...d.user };
  if (S.theme) applyTheme(S.theme);
  if (typeof d.balance === 'number') S.balance = d.balance;
  if (typeof d.serverTime === 'number') clockOffsetSec = d.serverTime - Math.floor(Date.now() / 1000);
  if (typeof d.maintenance === 'boolean') isMaintenance = d.maintenance;
  if (d.admin && typeof d.admin.maintenance === 'boolean') isMaintenance = d.admin.maintenance;
  if (typeof d.minWithdraw === 'number' && d.minWithdraw > 0) minWithdrawPts = d.minWithdraw;
  if (typeof d.pointsPerUsdt === 'number' && d.pointsPerUsdt > 0) pointsPerUsdt = d.pointsPerUsdt;
  if (typeof d.dzdPerUsdt === 'number' && d.dzdPerUsdt > 0) dzdPerUsdt = d.dzdPerUsdt;
  if (typeof d.fastWithdrawFeeRate === 'number' && d.fastWithdrawFeeRate >= 0) fastWithdrawFeeRate = d.fastWithdrawFeeRate;
  if (typeof d.dailyAdLimit === 'number' && d.dailyAdLimit > 0) dailyAdLimit = d.dailyAdLimit;
  if (d.adBlockId) { adBlockId = String(d.adBlockId); window.AD_BLOCK_ID = adBlockId; }
  if (typeof d.adIntervalSec === 'number' && d.adIntervalSec >= 30) { adIntervalSec = d.adIntervalSec; window.SESSION_AD_INTERVAL_SEC = adIntervalSec; }
  const cat = d.gameTopupCatalog || d.gameCatalog;
  if (cat && typeof cat === 'object') { gameCatalog = cat; renderGamePackages(); }
  if (d.spin) spinI = d.spin;
  if (d.mysteryBox) box = d.mysteryBox;
  if (d.dailyChallenge) chal = d.dailyChallenge;
  if (d.achievements) achs = d.achievements;
  if (d.upgradeCosts) costs = d.upgradeCosts;
  if (d.rank && $('rank')) $('rank').textContent = d.rank.name;
  if (d.nextCheckinReward && $('checkTxt')) $('checkTxt').textContent = '+' + d.nextCheckinReward;
  homeMeta = { ...homeMeta, ...d };
  render();
  renderGamification(homeMeta);
  if (d.withdraws || d.publicWithdraws || d.ledger || d.admin) renderHome(homeMeta);
}

async function flush() {
  if (flushing || !pending) return;
  flushing = true;
  const n = Math.min(80, pending);
  const d = await api('/api/tap', { taps: n });
  if (d.ok) {
    pending = Math.max(0, pending - n);
    apply(d);
    duoLoad(false);
  } else if (d.error === 'maintenance' || d.error === 'banned') {
    pending = 0;
    toast(errMsg(d), 'err');
  }
  flushing = false;
  if (pending) timer = setTimeout(flush, d.ok ? 160 : 1400);
}
async function awaitTaps() {
  clearTimeout(timer); let g = 0;
  while (pending && g++ < 25) { await flush(); if (pending) await new Promise(r => setTimeout(r, 200)); }
}

function spawnTapFloat(gain) {
  if (document.body.classList.contains('lite')) return;
  const stage = document.querySelector('.coin-stage'); if (!stage) return;
  const el = document.createElement('span');
  el.className = 'tap-float'; el.textContent = `+${gain}`;
  el.style.left = (38 + Math.random() * 24) + '%'; el.style.top = (28 + Math.random() * 18) + '%';
  stage.appendChild(el); setTimeout(() => el.remove(), 720);
}

if ($('coin')) $('coin').onclick = () => {
  if (isMaintenance) return toast('البوت في وضع صيانة حالياً', 'err');
  vibe('impact'); pending += 1;
  comboCount = Math.min(50, comboCount + 1);
  clearTimeout(lastComboReset);
  lastComboReset = setTimeout(() => { comboCount = 0; if ($('comboRing')) $('comboRing').style.setProperty('--combo', '0%'); }, 1800);
  if ($('comboRing')) $('comboRing').style.setProperty('--combo', Math.round((comboCount / 50) * 100) + '%');
  const gain = serverNowSec() < (S.turboUntil || 0) ? 2 : 1;
  S.stageClicks = (S.stageClicks || 0) + gain; S.dailyTaps = (S.dailyTaps || 0) + gain;
  spawnTapFloat(gain); render();
  clearTimeout(timer); timer = setTimeout(flush, 380);
};

async function adToken(purpose) {
  if (!window.Adsgram || typeof window.Adsgram.init !== 'function') { toast('الإعلانات غير متاحة', 'err'); return null; }
  const d = await api('/api/ad/challenge', { purpose });
  if (!d.ok) { toast(errMsg(d), 'err'); return null; }
  try { await window.Adsgram.init({ blockId: adBlockId || '65466' }).show(); return d.adToken; }
  catch { toast('لم يكتمل الإعلان', 'err'); return null; }
}
async function adPost(path, purpose, extra = {}) {
  if (busy) return; busy = true;
  try {
    const t = await adToken(purpose); if (!t) return;
    await awaitTaps();
    const d = await api(path, { ...extra, adToken: t });
    apply(d); vibe(d.ok ? 'ok' : 'err');
    toast(d.ok ? (d.message || 'تمت العملية ✅') : errMsg(d), d.ok ? 'ok' : 'err');
  } finally { busy = false; render(); }
}
async function post(path, body = {}, opts = {}) {
  if (busy) return { ok: false, error: 'busy' }; busy = true;
  try {
    await awaitTaps();
    const hdrs = opts.idemKey ? { 'X-Idempotency-Key': opts.idemKey } : {};
    const d = await api(path, body, 'POST', hdrs);
    apply(d); vibe(d.ok ? 'ok' : 'err');
    toast(d.ok ? (d.message || `+${d.reward || 0} نقطة`) : errMsg(d), d.ok ? 'ok' : 'err');
    return d;
  } finally { busy = false; render(); }
}
async function task(id) {
  if (id === 'watch_ad') return adPost('/api/task', 'task_watch_ad', { taskId: id });
  const d = await post('/api/task', { taskId: id });
  if (id === 'join_channel' && d && !d.ok && channel) tg?.openTelegramLink?.('https://t.me/' + channel.replace('@', ''));
}
async function turbo() { await adPost('/api/turbo/activate', 'turbo'); }
async function boostTrade() { await adPost('/api/trade/boost', 'trade_boost'); }
async function doubleWin() { await adPost('/api/trade/double-win', 'double_win'); }

async function spin() {
  if (busy) return; busy = true;
  const btn = $('spinBtn');
  if (btn) { btn.disabled = true; btn.classList.add('busy'); }
  clearTimeout(spinTimer);
  try {
    await awaitTaps();
    const d = await api('/api/spin');
    if (!d.ok) { apply(d); vibe('err'); toast(errMsg(d), 'err'); busy = false; if (btn) { btn.disabled = false; btn.classList.remove('busy'); } return; }
    const idx = d.prizeIndex || 0, target = 360 - (idx * 45 + 22.5);
    angle += 1800 + ((target - (angle % 360) + 360) % 360);
    if ($('wheel')) $('wheel').style.transform = `rotate(${angle}deg)`;
    spinTimer = setTimeout(() => {
      apply(d); vibe('ok'); toast(d.message || 'تم', 'ok');
      busy = false; if (btn) { btn.disabled = false; btn.classList.remove('busy'); }
    }, 3850);
  } catch {
    busy = false; if (btn) { btn.disabled = false; btn.classList.remove('busy'); }
  }
}

async function copyRef() {
  if (!bot) return toast('رابط الإحالة غير مضبوط', 'err');
  toast(await copyTextSafe($('ref')?.value) ? 'تم النسخ' : 'تعذر النسخ', 'ok');
}
function shareRef() {
  if (!bot) return toast('رابط الإحالة غير مضبوط', 'err');
  const u = 'https://t.me/share/url?url=' + encodeURIComponent($('ref')?.value || '');
  tg?.openTelegramLink ? tg.openTelegramLink(u) : window.open(u, '_blank', 'noopener,noreferrer');
}

function saveWdMethod() { try { localStorage.setItem('digaWdMethod', $('method')?.value || ''); } catch {} }
function loadWdMethod() { try { const m = localStorage.getItem('digaWdMethod'); if (m && $('method')) $('method').value = m; } catch {} }
function validateWalletField() {
  const inp = $('wallet'); if (!inp) return false;
  const val = inp.value.trim(), ok = /^[A-Za-z0-9@._+\-]{4,128}$/.test(val);
  inp.classList.toggle('invalid-field', val.length > 0 && !ok);
  return ok;
}
function preview() {
  const a = Math.max(0, Math.floor(+($('amount')?.value) || 0));
  const fast = !!$('fastWd')?.checked;
  const fee = fast ? Math.floor(a * fastWithdrawFeeRate) : 0;
  const net = Math.max(0, a - fee);
  const u = net / pointsPerUsdt, normalU = a / pointsPerUsdt, diffU = Math.max(0, normalU - u);
  if ($('prev')) $('prev').textContent = u.toFixed(3) + ' USDT' + ($('method')?.value === 'ccp' ? ` (~${Math.round(u * dzdPerUsdt)} د.ج)` : '');
  if ($('wdFeeTxt')) $('wdFeeTxt').textContent = fee.toLocaleString();
  if ($('wdNetTxt')) $('wdNetTxt').textContent = net.toLocaleString();
  if ($('wdDiffTxt')) $('wdDiffTxt').textContent = fast ? `-${diffU.toFixed(3)} USDT` : '0.000 USDT';
}
function withdraw() {
  const method = $('method')?.value || 'binance', wallet = ($('wallet')?.value || '').trim(), amount = +($('amount')?.value) || 0, fast = !!$('fastWd')?.checked;
  if (isMaintenance) return toast('البوت في وضع صيانة حالياً', 'err');
  if (!validateWalletField()) return toast('أدخل بيانات محفظة أو CCP صحيحة', 'err');
  if (amount < minWithdrawPts) return toast(`الحد الأدنى للسحب ${minWithdrawPts.toLocaleString()} نقطة`, 'err');
  const fee = fast ? Math.floor(amount * fastWithdrawFeeRate) : 0, net = Math.max(0, amount - fee);
  const btn = $('wdBtn');
  if (btn) { btn.disabled = true; btn.classList.add('busy'); }
  openModal('تأكيد طلب السحب', `<p class="muted">الطريقة: <b>${esc(method.toUpperCase())}</b><br/>الرسوم: <b>${fee.toLocaleString()}</b><br/>الصافي: <b>${(net / pointsPerUsdt).toFixed(3)} USDT</b></p>`, async () => {
    closeModal(false);
    try {
      const d = await post('/api/withdraw', { method, wallet, amount, fast }, { idemKey: makeIdemKey('/api/withdraw') });
      if (d?.ok) { apply(d); renderHome({ ...homeMeta, ...d }); duoLoad(true); }
    } finally { if (btn) { btn.disabled = false; btn.classList.remove('busy'); } }
  }, () => { if (btn) { btn.disabled = false; btn.classList.remove('busy'); } });
}

function setLeaderTab(tab) {
  leaderTab = ['balance', 'trader', 'refs'].includes(tab) ? tab : 'balance';
  document.querySelectorAll('.lb-tab').forEach(b => b.classList.toggle('sec', b.dataset.lb !== leaderTab));
  leader();
}
async function leader() {
  if (leaderLoading) return; leaderLoading = true;
  try {
    const r = await fetch(`/api/leaderboard?type=${encodeURIComponent(leaderTab)}`);
    if (!r.ok) throw new Error('http_' + r.status);
    const d = await r.json();
    if ($('tickerTxt') && d.leaderboard?.length) {
      $('tickerTxt').textContent = '🏆 ' + d.leaderboard.slice(0, 5).map(u => `${esc(u.name)} · ${Number(u.balance).toLocaleString()}`).join(' ✦ ');
    }
    const unit = leaderTab === 'trader' ? 'ربح' : leaderTab === 'refs' ? 'إحالة' : 'نقطة';
    if ($('board')) $('board').innerHTML = (d.leaderboard || []).map((u, i) => `<div class="task ${i < 3 ? 'top' + (i + 1) : ''} ${u.name === S.name ? 'me' : ''}"><span>#${i + 1} ${esc(u.name)}<br/><span class="muted">${esc(u.rank)}</span></span><b>${Number(u.balance).toLocaleString()} ${unit}</b></div>`).join('') || '<div class="empty-state">لا توجد بيانات ترتيب حالياً</div>';
  } catch { if ($('board')) $('board').innerHTML = '<div class="empty-state">تعذر تحميل الترتيب</div>'; }
  finally { setLoadingSkeleton(false); leaderLoading = false; }
}

function setTF(v, b) { candleTF = v; savePrefs(); if (init()) tradeState(); document.querySelectorAll('.tf').forEach(x => x.classList.toggle('sec', b ? x !== b : Number(x.dataset.tf) !== v)); drawChart(); }
function setDur(v, b) {
  tradeDur = v; savePrefs();
  document.querySelectorAll('.dur-btn').forEach(x => x.classList.add('sec'));
  if (b) b.classList.remove('sec');
  else { const el = document.querySelector(`.dur-btn[data-dur="${v}"]`); if (el) el.classList.remove('sec'); }
  if ($('payoutTxt')) $('payoutTxt').textContent = 'العائد +' + Math.round((payouts[v] || 0.8) * 100) + '%';
  previewProfit();
}
function setAmt(v) { const n = Math.max(0, Number(v) || 0); if ($('tradeAmount')) $('tradeAmount').value = n; if ($('amtSlider')) $('amtSlider').value = Math.min(500, Math.max(10, n || 10)); previewProfit(); checkAfford(); }
function updateRiskMeter() {
  const amt = Math.max(0, +($('tradeAmount')?.value) || 0), bal = Math.max(1, S.balance || 0);
  const pct = S.balance ? Math.min(100, Math.round((amt / bal) * 100)) : 0;
  const fill = $('riskFill'), txt = $('riskTxt');
  if (fill) { fill.style.width = pct + '%'; fill.style.background = pct > 50 ? 'var(--err)' : pct > 25 ? 'var(--warn)' : 'var(--ok)'; }
  if (txt) txt.textContent = pct > 50 ? `مخاطرة عالية (${pct}%)` : `${pct}% من الرصيد`;
}
function previewProfit() {
  const mult = (serverNowSec() < (S.tradeBoostUntil || 0)) ? 1.15 : 1;
  const pr = Math.round((+($('tradeAmount')?.value) || 0) * (payouts[tradeDur] || 0.8) * mult);
  const pct = Math.round((payouts[tradeDur] || 0.8) * 100 * mult);
  if ($('profit')) $('profit').textContent = '+' + pr;
  if ($('buyBtn')) $('buyBtn').innerHTML = `⬆ شراء<small>+${pr} · ${pct}%</small>`;
  if ($('sellBtn')) $('sellBtn').innerHTML = `⬇ بيع<small>+${pr} · ${pct}%</small>`;
  updateRiskMeter(); checkAfford(); savePrefs();
}
function checkAfford() {
  if (tradeOpening || settling || isMaintenance || S.banned) { ['buyBtn', 'sellBtn'].forEach(id => { const b = $(id); if (b) { b.disabled = true; b.classList.add('busy'); } }); return; }
  const amt = +($('tradeAmount')?.value) || 0, ok = amt > 0 && amt <= (S.balance || 0);
  ['buyBtn', 'sellBtn'].forEach(id => { const b = $(id); if (b) { b.disabled = !ok; b.classList.remove('busy'); } });
}
function serverNowSec() { return Math.floor(Date.now() / 1000) + clockOffsetSec; }
function resizeCanvasHiDPI(cv, cssHeight) {
  if (!cv) return null;
  const dpr = Math.min(window.devicePixelRatio || 1, 2), w = Math.max(260, cv.clientWidth || 420), h = cssHeight;
  const targetW = Math.round(w * dpr), targetH = Math.round(h * dpr);
  if (cv.width !== targetW || cv.height !== targetH) { cv.width = targetW; cv.height = targetH; }
  const ctx = cv.getContext('2d'); ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  return { ctx, W: w, H: h };
}
function recenterChart() { chartScrubbed = false; chartHover = null; if ($('recenterBtn')) $('recenterBtn').style.display = 'none'; drawChart(); }
function bindChartHover() {
  const cv = $('chart'); if (!cv || cv._boundHover) return; cv._boundHover = true;
  const update = (e) => { const r = cv.getBoundingClientRect(), pt = e.touches?.[0] || e; chartHover = { x: pt.clientX - r.left, y: pt.clientY - r.top }; chartScrubbed = true; if ($('recenterBtn')) $('recenterBtn').style.display = 'inline-block'; drawChart(); };
  cv.addEventListener('mousemove', update); cv.addEventListener('touchmove', update, { passive: true });
  cv.addEventListener('mouseleave', () => { chartHover = null; drawChart(); }); cv.addEventListener('touchend', () => { chartHover = null; drawChart(); });
}
function tickTradeUi() {
  const now = serverNowSec(), rem = candleTF - (now % candleTF);
  if ($('candleCd')) $('candleCd').textContent = `الشمعة التالية: ${rem}ث`;
  renderPending();
  const strip = $('stickyTradeStrip');
  if (pendingTrades.length) {
    const next = pendingTrades[0], total = Math.max(1, (next.expiresAt || 0) - (next.openedAt || (next.expiresAt - 30))), left = Math.max(0, (next.expiresAt || 0) - now);
    if ($('tradeCountdown')) $('tradeCountdown').style.width = Math.min(100, (left / total) * 100) + '%';
    if (strip) {
      strip.classList.add('active');
      const curA = assets[next.asset], dec = curA?.dec || 2, entry = Number(next.entryPrice || 0), curP = Number(curA?.price || entry);
      const inProfit = next.direction === 'up' ? curP >= entry : curP <= entry;
      strip.classList.toggle('pnl-up', inProfit); strip.classList.toggle('pnl-down', !inProfit);
      if ($('stickyTradeMeta')) $('stickyTradeMeta').textContent = `${next.asset} ${next.direction === 'up' ? '⬆' : '⬇'} · ${next.amount}`;
      if ($('stickyTradePrice')) $('stickyTradePrice').innerHTML = `دخول ${entry.toFixed(dec)} → الآن ${curP.toFixed(dec)} <b style="color:${inProfit ? 'var(--ok)' : 'var(--err)'}">${inProfit ? '▲' : '▼'}</b>`;
      if ($('stickyTradeTimer')) $('stickyTradeTimer').textContent = settling ? 'جاري التسوية…' : `${left}ث`;
    }
    if (left <= 0 && !settling) settleTrade();
  } else { if ($('tradeCountdown')) $('tradeCountdown').style.width = '0%'; if (strip) strip.classList.remove('active', 'pnl-up', 'pnl-down'); }
}
async function tradeState() {
  if (tradeSyncing) return; tradeSyncing = true;
  try {
    const d = await api('/api/trade/state', { asset: $('asset')?.value || 'EURUSD', tf: candleTF });
    if (!d.ok) { if ($('tradeStatus')) $('tradeStatus').textContent = 'السوق غير متصل'; drawChart(); return; }
    if (d.assets && Object.keys(d.assets).length) assets = d.assets;
    const sample = assets[$('asset')?.value || 'EURUSD'];
    if (sample?.serverTime) clockOffsetSec = sample.serverTime - Math.floor(Date.now() / 1000);
    if (d.payouts) payouts = d.payouts;
    pendingTrades = d.pendingTrades || [];
    if (typeof d.balance === 'number') { S.balance = d.balance; render(); }
    if (d.stats && $('winRate')) $('winRate').textContent = `${d.stats.winRate}% (${d.stats.won}/${d.stats.won + d.stats.lost})`;
    const tickerParts = Object.entries(assets).map(([k, v]) => `${esc(v.name)} ${Number(v.price).toFixed(v.dec || 2)}`);
    if ($('priceTickerTxt') && tickerParts.length) $('priceTickerTxt').textContent = tickerParts.join(' • ');
    buildPills(); drawChart(); aiAnalyze(); renderTop(d.topTrades); renderPending(); renderHistory(d.tradeHistory); drawCurve(d.tradeHistory || []); tickTradeUi();
    if (pendingTrades.some(t => serverNowSec() >= t.expiresAt) && !settling) settleTrade();
  } finally { tradeSyncing = false; }
}
function drawCurve(hist) {
  const info = resizeCanvasHiDPI($('curve'), 62); if (!info) return;
  const { ctx, W, H } = info; ctx.clearRect(0, 0, W, H);
  const pts = (hist || []).slice(0, 15).reverse().map(t => t.result === 'win' ? (t.payout - t.amount) : (t.result === 'lose' ? -t.amount : 0));
  if (pts.length < 2) return;
  let acc = 0; const cum = pts.map(v => acc += v);
  const hi = Math.max(...cum, 1), lo = Math.min(...cum, -1), span = Math.max(1, hi - lo);
  ctx.strokeStyle = '#22d3ee'; ctx.lineWidth = 2; ctx.beginPath();
  cum.forEach((v, i) => { const x = (i / (cum.length - 1)) * W; const y = H - ((v - lo) / span) * (H - 12) - 6; i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
  ctx.stroke();
}
function drawMA(ctx, candles, period, color, y, cw) {
  ctx.strokeStyle = color; ctx.lineWidth = 1.4; ctx.beginPath(); let started = false;
  for (let i = 0; i < candles.length; i++) {
    if (i + 1 < period) continue;
    const avg = candles.slice(i + 1 - period, i + 1).reduce((s, c) => s + c.c, 0) / period;
    if (!Number.isFinite(avg)) continue;
    const x = i * cw + cw / 2; if (!started) { ctx.moveTo(x, y(avg)); started = true; } else ctx.lineTo(x, y(avg));
  }
  if (started) ctx.stroke();
}
function drawChart() {
  bindChartHover();
  const assetKey = $('asset')?.value || 'EURUSD';
  let a = assets[assetKey];
  if (!a || !Array.isArray(a.hist) || !a.hist.length) {
    let base = 1.085, hist = [];
    for (let i = 0; i < 60; i++) { base += (Math.random() - 0.49) * 0.0005; hist.push([Date.now() / 1000 - (60 - i) * 15, base]); }
    a = { price: base, dec: 5, hist, candles: [] };
  }
  const dec = a.dec || 2, curPrice = Number(a.price || 0), priceEl = $('price');
  if (priceEl) {
    priceEl.textContent = curPrice.toFixed(dec);
    if (lastPriceSeen !== null && curPrice !== lastPriceSeen && !document.body.classList.contains('lite')) {
      priceEl.classList.remove('price-flash-up', 'price-flash-down'); void priceEl.offsetWidth;
      priceEl.classList.add(curPrice > lastPriceSeen ? 'price-flash-up' : 'price-flash-down');
      clearTimeout(window._pfT); window._pfT = setTimeout(() => priceEl.classList.remove('price-flash-up', 'price-flash-down'), 300);
    }
  }
  lastPriceSeen = curPrice;
  let raw = (Array.isArray(a.candles) && a.candles.length) ? a.candles.slice(-(window._zoomN || 28)) : a.hist.slice(-(window._zoomN || 28)).map(h => { const v = Number(h[1]) || 1; return { o: v, c: v * 1.0002, h: v * 1.0005, l: v * 0.9995 }; });
  const candles = raw.filter(c => c && [c.o, c.c, c.h, c.l].every(Number.isFinite)); if (!candles.length) return;
  const info = resizeCanvasHiDPI($('chart'), 215); if (!info) return;
  const { ctx, W, H } = info, axisW = 58, volH = 30, plotW = Math.max(120, W - axisW), plotH = Math.max(90, H - volH - 12);
  ctx.clearRect(0, 0, W, H); ctx.fillStyle = '#090b18'; ctx.fillRect(0, 0, W, H);
  const maVals = [];
  for (let i = 0; i < candles.length; i++) {
    if (i + 1 >= 7) { const v = candles.slice(i + 1 - 7, i + 1).reduce((s, c) => s + c.c, 0) / 7; if (Number.isFinite(v)) maVals.push(v); }
    if (i + 1 >= 25) { const v = candles.slice(i + 1 - 25, i + 1).reduce((s, c) => s + c.c, 0) / 25; if (Number.isFinite(v)) maVals.push(v); }
  }
  const allPrices = candles.flatMap(c => [c.h, c.l]).concat(maVals);
  const hi = Math.max(...allPrices), lo = Math.min(...allPrices), pad = ((hi - lo) || Math.abs(hi || 1) * 0.002) * 0.14;
  const minP = lo - pad, maxP = hi + pad, span = Math.max(1e-9, maxP - minP), y = p => 8 + (1 - (p - minP) / span) * (plotH - 8), cw = plotW / Math.max(candles.length, 10);
  ctx.font = '10px system-ui'; ctx.textAlign = 'left';
  for (let g = 0; g <= 4; g++) {
    const gy = 8 + (g / 4) * (plotH - 8), gp = maxP - (g / 4) * span;
    ctx.strokeStyle = 'rgba(148,163,255,0.10)'; ctx.lineWidth = 1; ctx.beginPath(); ctx.moveTo(0, gy); ctx.lineTo(plotW, gy); ctx.stroke();
    ctx.fillStyle = '#9aa3c7'; ctx.fillText(gp.toFixed(dec), plotW + 6, gy + 3);
  }
  const vols = candles.map(c => Math.max(0.2, Math.abs(c.c - c.o) / Math.max(1e-9, c.o) * 10000)), maxV = Math.max(...vols, 1);
  candles.forEach((c, i) => { const up = c.c >= c.o, vh = (vols[i] / maxV) * (volH - 4); ctx.fillStyle = up ? 'rgba(74,222,128,0.25)' : 'rgba(248,113,113,0.25)'; ctx.fillRect(i * cw + cw * 0.18, H - vh, Math.max(2, cw * 0.64), vh); });
  const alt = localStorage.getItem('candleAlt') === '1';
  if (window._line) {
    ctx.strokeStyle = '#22d3ee'; ctx.lineWidth = 2; ctx.beginPath();
    candles.forEach((c, i) => { const x = i * cw + cw / 2; i ? ctx.lineTo(x, y(c.c)) : ctx.moveTo(x, y(c.c)); }); ctx.stroke();
  } else {
    candles.forEach((c, i) => {
      const x = i * cw + cw / 2, up = c.c >= c.o;
      ctx.strokeStyle = ctx.fillStyle = up ? (alt ? '#22d3ee' : '#22c55e') : (alt ? '#f472b6' : '#ef4444');
      ctx.beginPath(); ctx.moveTo(x, y(c.h)); ctx.lineTo(x, y(c.l)); ctx.stroke();
      const top = y(Math.max(c.o, c.c)), bot = y(Math.min(c.o, c.c));
      ctx.fillRect(x - Math.max(2, cw * 0.30), top, Math.max(3.5, cw * 0.60), Math.max(2, bot - top));
    });
  }
  drawMA(ctx, candles, 7, '#38bdf8', y, cw); drawMA(ctx, candles, 25, '#f59e0b', y, cw);
  let hiIdx = 0, loIdx = 0; candles.forEach((c, i) => { if (c.h > candles[hiIdx].h) hiIdx = i; if (c.l < candles[loIdx].l) loIdx = i; });
  ctx.fillStyle = '#e2e8f0';
  ctx.fillText(`▲ ${candles[hiIdx].h.toFixed(dec)}`, Math.min(plotW - 52, Math.max(4, hiIdx * cw)), Math.max(12, y(candles[hiIdx].h) - 4));
  ctx.fillText(`▼ ${candles[loIdx].l.toFixed(dec)}`, Math.min(plotW - 52, Math.max(4, loIdx * cw)), Math.min(plotH - 4, y(candles[loIdx].l) + 12));
  const nowSec = serverNowSec();
  pendingTrades.filter(t => t.asset === assetKey).forEach(t => {
    if (!Number.isFinite(+t.entryPrice)) return;
    const ty = y(+t.entryPrice), isUp = t.direction === 'up';
    ctx.strokeStyle = isUp ? '#4ade80' : '#f87171'; ctx.setLineDash([4, 4]); ctx.beginPath(); ctx.moveTo(0, ty); ctx.lineTo(plotW, ty); ctx.stroke(); ctx.setLineDash([]);
    ctx.fillStyle = isUp ? 'rgba(74,222,128,.22)' : 'rgba(248,113,113,.22)'; ctx.fillRect(6, Math.max(4, ty - 14), 76, 13);
    ctx.fillStyle = '#fff'; ctx.fillText(`${isUp ? 'BUY' : 'SELL'} @ ${Number(t.entryPrice).toFixed(dec)}`, 10, Math.max(13, ty - 4));
    const left = Math.max(0, Math.ceil((t.expiresAt || 0) - nowSec));
    const expX = Math.max(16, Math.min(plotW - 12, plotW - (left / Math.max(1, t.duration || 30)) * (plotW * 0.45)));
    ctx.strokeStyle = 'rgba(251,191,36,.65)'; ctx.setLineDash([2, 4]); ctx.beginPath(); ctx.moveTo(expX, 6); ctx.lineTo(expX, plotH); ctx.stroke(); ctx.setLineDash([]);
    ctx.fillStyle = '#fde68a'; ctx.fillText(`${left}ث`, Math.min(plotW - 32, expX + 3), 16);
  });
  const py = Math.max(10, Math.min(plotH - 4, y(curPrice)));
  ctx.strokeStyle = 'rgba(34,211,238,0.65)'; ctx.setLineDash([2, 3]); ctx.beginPath(); ctx.moveTo(0, py); ctx.lineTo(plotW, py); ctx.stroke(); ctx.setLineDash([]);
  ctx.fillStyle = '#0ea5e9'; ctx.fillRect(plotW + 2, py - 9, axisW - 4, 18); ctx.fillStyle = '#fff'; ctx.fillText(curPrice.toFixed(dec), plotW + 6, py + 3);
  if (chartHover && chartHover.x <= plotW && chartHover.y <= plotH) {
    ctx.strokeStyle = 'rgba(255,255,255,0.28)'; ctx.setLineDash([3, 3]); ctx.beginPath(); ctx.moveTo(chartHover.x, 0); ctx.lineTo(chartHover.x, H); ctx.moveTo(0, chartHover.y); ctx.lineTo(plotW, chartHover.y); ctx.stroke(); ctx.setLineDash([]);
    const idx = Math.min(candles.length - 1, Math.max(0, Math.floor(chartHover.x / cw))), c = candles[idx];
    ctx.fillStyle = 'rgba(15,23,42,0.92)'; ctx.fillRect(6, 6, 178, 18); ctx.fillStyle = '#f8fafc';
    ctx.fillText(`O:${c.o.toFixed(dec)} H:${c.h.toFixed(dec)} L:${c.l.toFixed(dec)} C:${c.c.toFixed(dec)}`, 10, 18);
  }
  const first = candles[0].o;
  if ($('trendTxt')) {
    $('trendTxt').textContent = curPrice >= first ? '⬆ صاعد' : '⬇ هابط';
    $('trendTxt').style.color = curPrice >= first ? 'var(--ok)' : 'var(--err)';
  }
}
function aiAnalyze() {
  const a = assets[$('asset')?.value || 'EURUSD']; if (!a || !Array.isArray(a.hist) || a.hist.length < 20) return;
  const p = a.hist.map(x => x[1]).slice(-40); let g = 0, l = 0;
  for (let i = p.length - 14; i < p.length; i++) { const d = p[i] - p[i - 1]; if (d > 0) g += d; else l -= d; }
  const rsi = l ? 100 - 100 / (1 + g / l) : 100;
  if ($('rsiTxt')) $('rsiTxt').textContent = rsi.toFixed(0);
  if ($('aiSignal')) $('aiSignal').textContent = `RSI ${rsi.toFixed(0)} · ${rsi < 30 ? 'تشبع بيعي' : rsi > 70 ? 'تشبع شرائي' : 'متوازن'}`;
}
function renderPending() { const now = serverNowSec(); if ($('pending')) $('pending').innerHTML = pendingTrades.map(t => `<div class="task"><span>${esc(t.asset)} ${t.direction === 'up' ? '⬆' : '⬇'} · ${t.amount}</span><b>${Math.max(0, Math.ceil((t.expiresAt || 0) - now))}ث</b></div>`).join(''); }
function renderHistory(list) { if ($('tradeHistory')) $('tradeHistory').innerHTML = !list?.length ? '' : '<div class="muted" style="margin-top:6px">آخر النتائج</div>' + list.slice(0, 5).map(t => `<div class="task"><span>${esc(t.asset)} ${t.direction === 'up' ? '⬆' : '⬇'} · ${t.amount}</span><b style="color:${t.result === 'win' ? 'var(--ok)' : t.result === 'lose' ? 'var(--err)' : '#e2e8f0'}">${t.result === 'win' ? '+' + (t.payout - t.amount) : t.result === 'lose' ? '-' + t.amount : 'تعادل'}</b></div>`).join(''); }
function renderTop(list) {
  if (!$('topTrades')) return;
  if (!list?.length) { $('topTrades').innerHTML = '<div class="empty-state">لا توجد صفقات رابحة بعد · افتح أول صفقة للظهور هنا</div>'; return; }
  $('topTrades').innerHTML = list.map(t => {
    const safeAsset = /^[A-Z0-9]+$/.test(String(t.asset || '')) ? String(t.asset) : 'EURUSD';
    const safeDir = t.direction === 'down' ? 'down' : 'up';
    const safeAmt = Math.max(10, Number(t.amount) || 50);
    return `<div class="task"><span>${esc(t.name)} · ${esc(safeAsset)}</span><button type="button" class="btn sec copy-trade-btn" style="width:auto" data-asset="${safeAsset}" data-dir="${safeDir}" data-amt="${safeAmt}">نسخ</button></div>`;
  }).join('');
}
async function copyTrade(asset, dir, amount) { if ($('asset')) $('asset').value = asset; setAmt(amount); await tradeState(); openTrade(dir); }
async function openTrade(dir) {
  if (tradeOpening || settling || isMaintenance || S.banned) return;
  const amount = +($('tradeAmount')?.value) || 0; if (amount <= 0) return toast('أدخل مبلغاً صالحاً', 'err');
  tradeOpening = true; checkAfford();
  try {
    await awaitTaps();
    const d = await api('/api/trade/open', { asset: $('asset')?.value || 'EURUSD', direction: dir, amount, duration: tradeDur }, 'POST', { 'X-Idempotency-Key': makeIdemKey('/api/trade/open') });
    if (!d.ok) { vibe('err'); toast(errMsg(d), 'err'); return; }
    apply(d); pendingTrades = d.pendingTrades || []; if ($('tradeStatus')) $('tradeStatus').textContent = d.message; vibe('ok'); renderPending(); tradeState(); duoLoad(false);
  } finally { tradeOpening = false; checkAfford(); }
}
async function settleTrade() {
  if (settling) return; settling = true; checkAfford(); tickTradeUi();
  try {
    const d = await api('/api/trade/settle', { asset: $('asset')?.value || 'EURUSD', tf: candleTF }, 'POST', { 'X-Idempotency-Key': makeIdemKey('/api/trade/settle') }); if (!d.ok) return;
    apply(d); pendingTrades = d.pendingTrades || []; if ($('tradeStatus')) $('tradeStatus').textContent = d.message;
    const pop = $('resultPop');
    if (pop) {
      const net = (d.tradeResults || []).reduce((s, r) => s + (r.payout - r.amount), 0);
      pop.textContent = net > 0 ? `+${net} 🎉` : net === 0 ? 'تعادل' : `${net}`;
      pop.style.color = net > 0 ? 'var(--ok)' : net === 0 ? '#e2e8f0' : 'var(--err)'; pop.style.display = 'flex';
      setTimeout(() => { pop.style.display = 'none'; }, 1400);
      vibe(net > 0 ? 'ok' : net < 0 ? 'err' : 'impact');
    }
    toast(d.message, d.message?.includes('ربحت') ? 'ok' : 'info'); renderPending(); tradeState();
  } finally { settling = false; checkAfford(); tickTradeUi(); }
}
function toggleLine() { window._line = !window._line; drawChart(); }
function zoomChart(d) { window._zoomN = Math.max(8, Math.min(60, (window._zoomN || 28) + d)); drawChart(); }
function candleColors() { const c = localStorage.getItem('candleAlt') === '1'; localStorage.setItem('candleAlt', c ? '0' : '1'); drawChart(); }
function favAsset() { const a = $('asset')?.value; if (!a) return; localStorage.setItem('favAsset', a); if ($('favBtn')) $('favBtn').textContent = '★'; buildPills(); }
function buildPills() {
  const sel = $('asset'), pillsBox = $('assetPills'); if (!sel || !pillsBox) return;
  const fav = localStorage.getItem('favAsset'), opts = [...sel.options].sort((a, b) => (b.value === fav) - (a.value === fav));
  pillsBox.innerHTML = opts.map(o => `<button type="button" class="${o.value === sel.value ? 'on' : ''}" onclick="pickAsset('${o.value}')">${o.value === fav ? '⭐ ' : ''}${esc(o.textContent)}</button>`).join('');
}
function pickAsset(v) { if ($('asset')) $('asset').value = v; if ($('favBtn')) $('favBtn').textContent = localStorage.getItem('favAsset') === v ? '★' : '☆'; buildPills(); savePrefs(); tradeState(); }
function savePrefs() { try { localStorage.setItem('digaTrade', JSON.stringify({ asset: $('asset')?.value, amount: $('tradeAmount')?.value, dur: tradeDur, tf: candleTF })); } catch {} }
function loadPrefs() {
  try {
    const p = JSON.parse(localStorage.getItem('digaTrade') || '{}');
    if (p.asset && $('asset')) $('asset').value = p.asset; if (p.amount && $('tradeAmount')) $('tradeAmount').value = p.amount;
    if (p.dur) setDur(p.dur);
    if (p.tf) { candleTF = p.tf; document.querySelectorAll('.tf').forEach(x => x.classList.toggle('sec', Number(x.dataset.tf) !== candleTF)); }
    previewProfit();
  } catch {}
}
function toggleSound() { soundOn = !soundOn; localStorage.setItem('digaSound', soundOn ? '1' : '0'); if ($('soundBtn')) $('soundBtn').textContent = soundOn ? '🔊' : '🔇'; syncSettingsUI(); }
function liteMode() { document.body.classList.toggle('lite'); toast('تم تبديل الوضع الخفيف', 'info'); }
function support() { tg?.openTelegramLink?.('https://t.me/' + (bot || 'DiGaBot')); }
function chan2() { if (window._chan2) tg?.openTelegramLink?.('https://t.me/' + window._chan2); setTimeout(() => post('/api/channel2/claim'), 2500); }

function challengeCreate() {
  openModal('⚔️ إنشاء تحدي', `<input id="mTo" placeholder="ID الصديق أو @username (اختياري)"/><input id="mAmt" type="number" value="100" min="50" max="1000" placeholder="المبلغ 50-1000"/><div class="muted" style="margin-top:6px">رصيدك الحالي: ${(S.balance || 0).toLocaleString()}</div>`, async () => {
    const rawTo = ($('mTo')?.value || '').trim(), amount = Math.floor(+($('mAmt')?.value || 0));
    if (amount < 50 || amount > 1000) return toast('مبلغ التحدي يجب أن يكون بين 50 و 1000', 'err');
    if (amount > (S.balance || 0)) return toast('رصيدك غير كافٍ لإنشاء التحدي', 'err');
    let to = '';
    if (rawTo) { if (!isValidUserTarget(rawTo)) return toast('أدخل ID صحيحاً أو @username صالحاً', 'err'); if (isSelfTarget(rawTo)) return toast('لا يمكنك تحدي نفسك', 'err'); to = rawTo.startsWith('@') || /^\d+$/.test(rawTo) ? rawTo : '@' + rawTo; }
    closeModal(false); const d = await api('/api/challenge/create', to ? { to, amount } : { amount }); apply(d); toast(d.message || errMsg(d), d.ok ? 'ok' : 'err');
  });
}
function challengeAccept() { openModal('قبول تحدي', `<input id="mCode" placeholder="كود التحدي"/>`, async () => { const code = ($('mCode')?.value || '').trim(); closeModal(false); if (!code) return; const d = await api('/api/challenge/accept', { code }); apply(d); toast(d.message || errMsg(d), d.ok ? 'ok' : 'err'); }); }
function gift() {
  openModal('🎁 إرسال هدية', `<input id="mTo" placeholder="ID الصديق أو @username"/><input id="mAmt" type="number" value="50" min="10" placeholder="عدد النقاط"/><div class="muted" style="margin-top:6px">الحد الأدنى 10 نقاط · رصيدك الحالي: ${(S.balance || 0).toLocaleString()}</div>`, async () => {
    const rawTo = ($('mTo')?.value || '').trim(), amount = Math.floor(+($('mAmt')?.value || 0));
    if (!rawTo || !isValidUserTarget(rawTo)) return toast('أدخل ID صحيحاً أو @username صالحاً', 'err');
    if (amount < 10) return toast('الحد الأدنى للهدية 10 نقاط', 'err');
    if (amount > (S.balance || 0)) return toast('رصيدك غير كافٍ لإرسال هذه الهدية', 'err');
    if (isSelfTarget(rawTo)) return toast('لا يمكنك إرسال هدية لنفسك', 'err');
    const displayTo = rawTo.startsWith('@') || /^\d+$/.test(rawTo) ? rawTo : '@' + rawTo;
    closeModal(false);
    openModal('تأكيد إرسال الهدية', `<p class="muted">المستلم: <b>${esc(displayTo)}</b><br/>المبلغ: <b>${amount.toLocaleString()}</b> نقطة<br/>الرصيد بعد الإرسال: <b>${Math.max(0, (S.balance || 0) - amount).toLocaleString()}</b></p>`, async () => {
      closeModal(false); const d = await api('/api/gift', { to: displayTo, amount }, 'POST', { 'X-Idempotency-Key': makeIdemKey('/api/gift') }); apply(d); toast(d.message || errMsg(d), d.ok ? 'ok' : 'err');
    });
  });
}
function broadcast() { openModal('📢 رسالة جماعية', `<input id="mTxt" placeholder="نص الرسالة"/>`, async () => { const text = ($('mTxt')?.value || '').trim(); closeModal(false); const d = await api('/api/admin/broadcast', { text }); apply(d); toast(d.message || errMsg(d), d.ok ? 'ok' : 'err'); }); }
function announceSet() { openModal('📣 شريط إعلان', `<input id="mAnn" placeholder="اتركه فارغاً للحذف"/>`, async () => { const announcement = $('mAnn')?.value ?? ''; closeModal(false); const d = await api('/api/admin/settings', { announcement }); toast(d.message || errMsg(d), d.ok ? 'ok' : 'err'); }); }
async function maintToggle() {
  const nextState = !isMaintenance, d = await api('/api/admin/settings', { maintenance: nextState });
  if (d.ok) { isMaintenance = typeof d.maintenance === 'boolean' ? d.maintenance : nextState; if ($('maintBtn')) $('maintBtn').textContent = isMaintenance ? '🛠️ إيقاف الصيانة' : '🛠️ وضع صيانة'; }
  toast(d.message || errMsg(d), d.ok ? 'ok' : 'err');
}
function banUser() {
  openModal('🚫 حظر / رفع حظر', `<input id="mUid" placeholder="ID المستخدم أو @username"/>`, async () => {
    const rawTo = ($('mUid')?.value || '').trim(); if (!rawTo || !isValidUserTarget(rawTo)) return toast('أدخل ID صحيحاً أو @username صالحاً', 'err');
    const to = rawTo.startsWith('@') || /^\d+$/.test(rawTo) ? rawTo : '@' + rawTo;
    closeModal(false); const d = await api('/api/admin/ban', { to }); toast(d.message || errMsg(d), d.ok ? 'ok' : 'err');
  });
}
async function backupDl() {
  const d = await api('/api/admin/backup', {}); if (!d.backup) return toast(errMsg(d), 'err');
  const url = URL.createObjectURL(new Blob([JSON.stringify(d.backup, null, 2)], { type: 'application/json' }));
  const a = document.createElement('a'); a.href = url; a.download = 'diga-backup.json'; a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1500);
}
function setAdminFilter(f) { adminFilter = f; document.querySelectorAll('.af').forEach(b => b.classList.toggle('sec', b.dataset.af !== f)); renderHome(homeMeta); }
async function decideWd(id, decision) {
  if (decision === 'rejected') {
    openModal('سبب الرفض (اختياري)', `<input id="mNote" placeholder="مثال: ID غير صحيح"/>`, async () => {
      const reason = ($('mNote')?.value || '').trim(); closeModal(false);
      const d = await api('/api/admin/withdraw-decide', { id, decision, reason, note: reason });
      apply(d); toast(d.message || errMsg(d), d.ok ? 'ok' : 'err');
    });
    return;
  }
  const d = await api('/api/admin/withdraw-decide', { id, decision, reason: '', note: '' });
  apply(d); toast(d.message || errMsg(d), d.ok ? 'ok' : 'err');
}
async function claimRandomBox() { if ($('randomBox')) $('randomBox').style.display = 'none'; await adPost('/api/random-box', 'random_box'); }
async function buyStars(pack) {
  const d = await api('/api/stars/invoice', { pack });
  if (d.invoice && tg?.openInvoice) tg.openInvoice(d.invoice, st => { if (st === 'paid') { toast('⭐ تم الدفع', 'ok'); setTimeout(() => api('/api/session', { device: navigator.userAgent + '|' + screen.width + 'x' + screen.height }).then(res => { if (res?.ok) apply(res); }), 1200); } });
  else toast(errMsg(d), 'err');
}
function shareResult() {
  const c = document.createElement('canvas'); c.width = 720; c.height = 400; const x = c.getContext('2d');
  x.fillStyle = '#0b0d1f'; x.fillRect(0, 0, 720, 400); x.fillStyle = '#22d3ee'; x.font = 'bold 48px system-ui'; x.textAlign = 'center'; x.fillText('◈ DiGa Coin', 360, 120);
  x.fillStyle = '#fff'; x.font = 'bold 42px system-ui'; x.fillText(($('balance')?.textContent || '0') + ' نقطة', 360, 220);
  x.fillStyle = '#9aa3c7'; x.font = '28px system-ui'; x.fillText(`${$('asset')?.value || 'EURUSD'} · ${$('price')?.textContent || ''}`, 360, 290);
  const a = document.createElement('a'); a.download = 'diga-result.png'; a.href = c.toDataURL(); a.click();
}
function shareCard() { shareResult(); shareRef(); }

document.addEventListener('click', e => {
  const achBtn = e.target.closest('.ach-claim');
  if (achBtn && !achBtn.disabled) post('/api/achievement/claim', { achievementId: achBtn.dataset.achId });
  const copyBtn = e.target.closest('[data-copy-key]');
  if (copyBtn) copyByKey(copyBtn.dataset.copyKey);
  const copyTradeBtn = e.target.closest('.copy-trade-btn');
  if (copyTradeBtn) {
    copyTrade(copyTradeBtn.dataset.asset, copyTradeBtn.dataset.dir, Number(copyTradeBtn.dataset.amt) || 50);
  }
});

function renderWdTimeline(status) {
  const st = String(status || 'pending').toLowerCase();
  if (st === 'rejected' || st === 'cancelled') return `<div class="wd-timeline"><span class="done">مراجعة</span><span class="rej">مرفوض</span><span>—</span></div>`;
  const done2 = st === 'approved' || st === 'paid' || st === 'completed' || st === 'sent';
  return `<div class="wd-timeline"><span class="done">مراجعة</span><span class="${done2 ? 'done' : ''}">إرسال</span><span class="${done2 ? 'done' : ''}">مكتمل</span></div>`;
}

function render() {
  setLoadingSkeleton(false);
  const b = S.balance || 0;
  if ($('balance')) $('balance').textContent = b.toLocaleString();
  if ($('usdt')) $('usdt').textContent = (b / pointsPerUsdt).toFixed(3) + ' USDT';
  if ($('tradeBal')) $('tradeBal').textContent = b.toLocaleString();
  if ($('tradeStreakBadge')) $('tradeStreakBadge').textContent = S.tradesWon || 0;
  if ($('bankBal')) $('bankBal').textContent = b.toLocaleString() + ' نقطة';
  if ($('bankUsdt')) $('bankUsdt').textContent = '≈ ' + (b / pointsPerUsdt).toFixed(3) + ' USDT';
  if ($('user')) $('user').textContent = S.name || 'لاعب';
  if ($('duoMyId')) $('duoMyId').textContent = myTgId() || '--';
  if ($('ads')) $('ads').textContent = `${S.adsToday || 0}/${dailyAdLimit}`;
  if ($('todayTrades')) $('todayTrades').textContent = S.tradesWon || 0;
  if ($('todayStreak')) $('todayStreak').textContent = S.checkinStreak || 0;
  if ($('streakDots')) $('streakDots').innerHTML = Array.from({ length: 7 }, (_, i) => `<i class="${i < (S.checkinStreak || 0) % 8 ? 'on' : ''}"></i>`).join('');
  if ($('homeMinWd')) $('homeMinWd').textContent = minWithdrawPts.toLocaleString();
  if ($('wdRulesTxt')) $('wdRulesTxt').textContent = `${pointsPerUsdt.toLocaleString()} نقطة = 1.000 USDT · الحد الأدنى ${minWithdrawPts.toLocaleString()} نقطة · 50 إعلان + 5 إحالات`;
  if ($('wdProgTxt')) $('wdProgTxt').textContent = `${b.toLocaleString()}/${minWithdrawPts.toLocaleString()}`;
  if ($('wdProgFill')) $('wdProgFill').style.width = Math.min(100, (b / Math.max(1, minWithdrawPts)) * 100) + '%';

  const goalDone = S.goalDate === todayDZ();
  if ($('goalBtn')) {
    $('goalBtn').disabled = goalDone;
    $('goalBtn').textContent = goalDone ? 'تم استلام جائزة الهدف ✅' : 'استلام جائزة الهدف (+100)';
  }
  const weekDone = S.weeklyClaimedWeek === getWeekKeyDZ();
  if ($('weeklyBtn')) {
    $('weeklyBtn').disabled = weekDone;
    $('weeklyBtn').textContent = weekDone ? 'تم استلام المهمة الأسبوعية ✅' : '📅 مهمة أسبوعية: 30 إعلان = +300';
  }

  const stage = S.currentStage || 1, goal = stage * (S.stageStep || 500), prog = Math.min(goal, S.stageClicks || 0), pctStage = Math.min(100, Math.round(prog / goal * 100));
  if ($('stageTxt')) $('stageTxt').innerHTML = 'المرحلة ' + stage + (stage % 3 === 0 ? ' <span class="badge-boss">👾 BOSS</span>' : '');
  if ($('stageReward')) $('stageReward').textContent = `الجائزة ${stage * 20}-${stage * 20 + 60 + (stage % 3 === 0 ? 30 : 0)} · ${pctStage}%`;
  if ($('stageFill')) $('stageFill').style.width = pctStage + '%';
  if ($('stageProg')) $('stageProg').textContent = `${prog}/${goal}`;
  if ($('streak')) $('streak').textContent = `انفجارات اليوم ${S.dailyBurstStreak || 0}🔥`;
  if ($('burstBtn')) $('burstBtn').style.display = S.pendingStageBurst ? 'block' : 'none';
  if ($('doubleBtn')) $('doubleBtn').style.display = (!S.pendingStageBurst && !S.lastStageBurstDoubled && S.lastStageBurstReward > 0) ? 'block' : 'none';
  syncGiftReadyState(pctStage);
  const turboLeft = Math.max(0, Math.round((S.turboUntil || 0) - serverNowSec()));
  if (turboLeft > 0 && !turboShownAt) turboShownAt = Date.now();
  if (turboLeft <= 0) turboShownAt = 0;
  if ($('coin')) $('coin').classList.toggle('turbo-active', turboLeft > 0);
  if ($('turboBtn')) $('turboBtn').textContent = turboLeft > 0 ? `🚀 توربو نشط ×2 (${turboLeft}ث)` : '🚀 توربو 30ث ×2 بإعلان';

  if ($('ref')) $('ref').value = bot ? `https://t.me/${bot}?startapp=ref_${S.user_id}` : 'رابط الإحالة غير مضبوط';
  if ($('refTxt')) $('refTxt').textContent = `إحالات ${S.refCount || 0} | أرباح ${S.refEarn || 0}`;
  if ($('chalTxt')) $('chalTxt').textContent = `ضغطات ${chal.tapsToday || 0}/100 | لفات ${chal.spinsToday || 0}/1`;
  if ($('chalBtn')) { $('chalBtn').disabled = !chal.completed || chal.claimed; $('chalBtn').textContent = chal.claimed ? 'تم الاستلام' : 'استلام +25'; }
  if ($('spins')) $('spins').textContent = spinI.totalLeft ?? 1;
  if ($('mile')) $('mile').textContent = `${spinI.milestoneProgress || 0}/5`;
  if ($('mileBtn')) $('mileBtn').disabled = !spinI.milestoneReady;
  if ($('boxTxt')) $('boxTxt').textContent = box.openedToday ? 'مفتوح اليوم' : `ضغطات ${box.dailyTaps || 0}/100`;
  if ($('boxBtn')) $('boxBtn').disabled = !box.ready;
  if ($('boxDouble')) $('boxDouble').disabled = !box.canDoubleWithAd;
  if ($('luckBtn')) $('luckBtn').disabled = S.dailyLuckCardClaimedDate === todayDZ();
  if ($('checkBtn')) $('checkBtn').disabled = S.lastCheckinDate === todayDZ();
  if ($('chanBtn')) $('chanBtn').disabled = !!S.claimed?.join_channel;
  updateNotifDot(); renderQuickNext();

  if ($('achs')) $('achs').innerHTML = achs.map(a => {
    const pct = Math.min(100, Math.round((Number(a.current || 0) / Math.max(1, Number(a.target || 1))) * 100));
    const nearTag = (!a.claimed && pct >= 80) ? `<span class="badge-hot">${pct}%</span>` : '';
    return `<div class="task"><span>${esc(a.title)}${nearTag}<br/><span class="muted">+${a.reward} (${Math.min(a.current, a.target)}/${a.target})</span></span><button type="button" class="btn ach-claim" data-ach-id="${esc(a.id)}" ${a.claimed || !a.unlocked ? 'disabled' : ''}>${a.claimed ? 'مستلم' : 'استلام'}</button></div>`;
  }).join('');

  const reqBalOk = b >= minWithdrawPts, adsWatched = S.totalAdsWatched || 0, refsCount = S.refCount || 0;
  const reqAdsOk = adsWatched >= 50, reqRefOk = refsCount >= 5;
  if ($('reqBal')) { $('reqBal').className = 'chip ' + (reqBalOk ? 'ok-chip' : 'warn-chip'); $('reqBal').innerHTML = `${reqBalOk ? '✅' : '⏳'} الرصيد<br/>${b.toLocaleString()}/${minWithdrawPts.toLocaleString()}`; }
  if ($('reqAds')) { $('reqAds').className = 'chip ' + (reqAdsOk ? 'ok-chip' : 'warn-chip'); $('reqAds').innerHTML = `${reqAdsOk ? '✅' : '⏳'} إعلانات<br/>${adsWatched}/50`; }
  if ($('reqRef')) { $('reqRef').className = 'chip ' + (reqRefOk ? 'ok-chip' : 'warn-chip'); $('reqRef').innerHTML = `${reqRefOk ? '✅' : '⏳'} إحالات<br/>${refsCount}/5`; }

  const fixBox = $('eligFixBox');
  if (fixBox) {
    const gaps = [];
    if (!reqBalOk) gaps.push({ ratio: (minWithdrawPts - b) / Math.max(1, minWithdrawPts), text: `ينقصك ${(minWithdrawPts - b).toLocaleString()} نقطة` });
    if (!reqAdsOk) gaps.push({ ratio: (50 - adsWatched) / 50, text: `${50 - adsWatched} إعلان` });
    if (!reqRefOk) gaps.push({ ratio: (5 - refsCount) / 5, text: `${5 - refsCount} إحالة` });
    if (gaps.length) {
      gaps.sort((x, y) => x.ratio - y.ratio);
      fixBox.style.display = 'flex'; fixBox.className = 'elig-fix row';
      fixBox.innerHTML = `<span>الأقرب للجاهزية: <b>${gaps[0].text}</b></span><button type="button" class="btn sec" onclick="page('tasks',document.querySelector('[data-p=tasks]'))" style="width:auto;min-height:34px;padding:4px 12px;font-size:11px">المهام</button>`;
    } else fixBox.style.display = 'none';
  }
  updateRiskMeter(); checkAfford(); preview();
}

function renderHome(d) {
  if (!d) return;
  if (typeof d.maintenance === 'boolean') isMaintenance = d.maintenance;
  if (d.admin && typeof d.admin.maintenance === 'boolean') isMaintenance = d.admin.maintenance;
  const cat = d.gameTopupCatalog || d.gameCatalog;
  if (cat && typeof cat === 'object') { gameCatalog = cat; renderGamePackages(); }
  if (d.title && $('titleTxt')) $('titleTxt').textContent = d.title;
  if (d.level) {
    const pct = Math.min(100, (d.level.xp || 0) / (d.level.xpNeed || 200) * 100);
    if ($('xpFill')) $('xpFill').style.width = pct + '%';
    if ($('xpTxt')) $('xpTxt').textContent = 'مستوى ' + (d.level.level || 1);
    if ($('avatarWrap')) $('avatarWrap').style.setProperty('--xp', pct + '%');
  }
  if ($('weekendTxt')) $('weekendTxt').textContent = d.weekend ? '🎉 عطلة نهاية الأسبوع ×2: المكافآت مضاعفة!' : '';
  if ($('surpriseBtn')) $('surpriseBtn').style.display = d.surprise?.available ? 'block' : 'none';
  if (d.channel2 && $('chan2Btn')) { window._chan2 = d.channel2; $('chan2Btn').style.display = 'block'; }
  if (d.announcement !== undefined && $('announce')) { $('announce').style.display = d.announcement ? 'block' : 'none'; $('announce').textContent = '📣 ' + d.announcement; }
  if (d.online && $('onlineTxt')) $('onlineTxt').textContent = `🟢 ${d.online} متصل`;
  if ($('weeklyTxt')) $('weeklyTxt').textContent = `إعلانات الأسبوع: ${S.weekAds || 0}/30`;
  if ($('winsTxt')) $('winsTxt').textContent = `أرباح اليوم: ${d.winsToday || 0}/3`;
  if (d.events?.length && $('eventsTxt')) $('eventsTxt').textContent = '✨ ' + d.events[0].text;
  if (d.ledger?.length) {
    const today = todayDZ();
    const todayEarn = d.ledger.filter(x => x.amount > 0 && new Date((x.at || 0) * 1000 + 3600000).toISOString().slice(0, 10) === today).reduce((t, x) => t + x.amount, 0);
    if ($('todayEarn')) $('todayEarn').textContent = '+' + todayEarn;
    if ($('goalTxt')) $('goalTxt').textContent = Math.min(todayEarn, 500) + '/500';
    if ($('goalFill')) $('goalFill').style.width = Math.min(100, todayEarn / 5) + '%';
    if ($('ledgerTxt')) $('ledgerTxt').innerHTML = '<b>آخر الحركات</b>' + d.ledger.slice(0, 5).map(m => `<div class="task"><span>${esc(m.reason)}</span><b style="color:${m.amount > 0 ? 'var(--ok)' : 'var(--err)'}">${m.amount > 0 ? '+' : ''}${m.amount}</b></div>`).join('');
  }
  if (d.tournament?.length && $('tournamentTxt')) $('tournamentTxt').innerHTML = d.tournament.map((t, i) => `<div class="task"><span>${i + 1}. ${esc(t.name)}</span><b style="color:var(--ok)">+${t.profit}</b></div>`).join('');
  if (d.publicWithdraws?.length && $('pubWds')) $('pubWds').innerHTML = d.publicWithdraws.map(w => `<div class="task"><span>${esc(w.name)}</span><span>${Number(w.amount || 0).toLocaleString()} · ${esc(w.status)}</span></div>`).join('');
  if ($('wds')) {
    if (d.withdraws?.length) {
      const isGameItem = w => Boolean(w.game_name || w.type === 'game_topup' || w.kind === 'game_topup');
      const wdItems = d.withdraws.filter(w => !isGameItem(w));
      const gameItems = d.withdraws.filter(w => isGameItem(w));
      const renderItem = w => {
        const isGame = isGameItem(w);
        const label = isGame ? `🎮 ${esc(w.game_name || 'لعبة')} · ${esc(w.package_label || '')}` : `💸 ${Number(w.amount || 0).toLocaleString()} (${esc(w.usdt_amount ?? (Number(w.amount || 0) / pointsPerUsdt).toFixed(3))} USDT)`;
        const target = w.player_id || w.wallet || '';
        const reason = w.reason || w.note || '';
        const copyKey = target ? registerCopy(target) : '';
        const copyBtn = copyKey ? `<button type="button" class="btn sec" style="width:auto;min-height:30px;padding:2px 8px;font-size:11px" data-copy-key="${copyKey}">نسخ</button>` : '';
        const reasonHtml = reason ? `<div class="reason-box">سبب الرفض / ملاحظة: ${esc(reason)}</div>` : '';
        return `<div class="task" style="flex-direction:column;align-items:stretch"><div class="row"><span>${label}</span><span>${esc(w.status || 'pending')}</span></div>${target ? `<div class="row muted" style="margin-top:4px"><span>${esc(target)}</span>${copyBtn}</div>` : ''}${reasonHtml}${renderWdTimeline(w.status)}</div>`;
      };
      $('wds').innerHTML =
        (wdItems.length ? '<div class="hist-section-title"><span>💸 طلبات السحب (USDT / CCP)</span><span>' + wdItems.length + '</span></div>' + wdItems.map(renderItem).join('') : '') +
        (gameItems.length ? '<div class="hist-section-title"><span>🎮 طلبات شحن الألعاب</span><span>' + gameItems.length + '</span></div>' + gameItems.map(renderItem).join('') : '') ||
        '<div class="empty-state">لا توجد طلبات سحب أو شحن بعد</div>';
    } else $('wds').innerHTML = '<div class="empty-state">لا توجد طلبات سحب أو شحن بعد</div>';
  }
  if (d.friends && $('friendsList')) $('friendsList').innerHTML = d.friends.map(f => `<div class="task"><span>👤 ${esc(f.name)}</span><b>${Number(f.balance).toLocaleString()}</b></div>`).join('') || '<div class="empty-state">لا يوجد مدعوون بعد · <button type="button" class="btn sec" onclick="shareRef()" style="width:auto;min-height:34px;padding:4px 12px;margin-top:6px">دعوة صديق</button></div>';
  if (d.user && $('myId')) $('myId').textContent = 'ID: ' + (d.user.user_id || d.user.id || '');
  if (d.isAdmin && d.admin && $('adminCard')) {
    $('adminCard').style.display = 'block';
    if ($('maintBtn')) $('maintBtn').textContent = isMaintenance ? '🛠️ إيقاف الصيانة' : '🛠️ وضع صيانة';
    if ($('adminTxt')) $('adminTxt').textContent = `مستخدمون ${d.admin.users} · إعلانات اليوم ${d.admin.adsToday} · سحب معلق ${d.admin.pendingWithdraws}`;
    const pendingList = (d.admin.recentWithdraws || []).filter(w => {
      if (!['pending', 'قيد المراجعة', null, undefined].includes(w.status)) return false;
      if (adminFilter === 'game') return Boolean(w.game_name || w.type === 'game_topup' || w.kind === 'game_topup');
      if (adminFilter === 'wd') return !(w.game_name || w.type === 'game_topup' || w.kind === 'game_topup');
      return true;
    });
    if ($('adminWds')) $('adminWds').innerHTML = pendingList.map(w => {
      const uname = w.username ? ` (@${esc(String(w.username).replace(/^@/, ''))})` : '';
      const tag = w.game_name ? ` [🎮 ${esc(w.game_name)} · ${esc(w.package_label || '')}]` : ' [💸 سحب]';
      const pid = w.player_id || w.wallet || '';
      const copyKey = pid ? registerCopy(pid) : '';
      const copyBtn = copyKey ? `<button type="button" class="btn sec" style="width:auto;min-height:32px;padding:2px 8px;font-size:11px" data-copy-key="${copyKey}">نسخ ID</button>` : '';
      return `<div class="task" style="flex-direction:column;align-items:stretch"><div class="row"><span>${esc(w.user_name || '')}${uname}${tag} · ${Number(w.amount || 0).toLocaleString()}</span>${copyBtn}</div><div class="row" style="margin-top:6px"><span class="muted">${esc(pid)}</span><span><button type="button" class="btn" style="width:auto;min-height:34px;padding:2px 10px" onclick="decideWd('${esc(w.id)}','approved')">قبول</button> <button type="button" class="btn sec" style="width:auto;min-height:34px;padding:2px 10px" onclick="decideWd('${esc(w.id)}','rejected')">رفض</button></span></div></div>`;
    }).join('') || '<div class="empty-state">لا توجد طلبات معلقة لهذا الفلتر</div>';
  }
  const rq = $('refQr'), rv = $('ref')?.value || '';
  if (rq && rv.startsWith('https://') && rq.dataset.v !== rv) { rq.dataset.v = rv; rq.src = 'https://api.qrserver.com/v1/create-qr-code/?size=200x200&data=' + encodeURIComponent(rv); rq.style.display = 'block'; }
}

function syncSettingsUI() {
  const c0 = document.querySelector('[data-set="0"]'), c1 = document.querySelector('[data-set="1"]'), c2 = document.querySelector('[data-set="2"]');
  if (c0) c0.checked = soundOn; if (c1) c1.checked = hapticOn; if (c2) c2.checked = notifyOn;
  if ($('soundBtn')) $('soundBtn').textContent = soundOn ? '🔊' : '🔇';
}

async function initSession() {
  loadWdMethod(); loadPrefs(); renderGamePackages(); loadGamePrefs();
  try {
    const lastP = localStorage.getItem('lastPage');
    if (lastP && ['home', 'tasks', 'trade', 'withdraw', 'leader'].includes(lastP) && lastP !== 'home') {
      page(lastP, document.querySelector(`[data-p="${lastP}"]`), false);
    }
  } catch {}
  if (!init()) { if ($('user')) $('user').textContent = 'افتح من تيليغرام'; setLoadingSkeleton(false); hideSplash(); return; }
  try {
    const d = await api('/api/session', { device: navigator.userAgent + '|' + screen.width + 'x' + screen.height });
    if (!d.ok) { if ($('user')) $('user').textContent = 'خطأ جلسة'; setLoadingSkeleton(false); hideSplash(); return; }
    bot = d.botUsername || ''; channel = d.channel || channel;
    if (typeof d.maintenance === 'boolean') isMaintenance = d.maintenance;
    if (d.admin && typeof d.admin.maintenance === 'boolean') isMaintenance = d.admin.maintenance;
    homeMeta = d; apply(d); renderHome(d); duoLoad(true);
    window.dispatchEvent(new CustomEvent('diga:session-ready', { detail: d }));
    startPeriodicAdLoop();
    const sp = tg?.initDataUnsafe?.start_param || '';
    if (sp.startsWith('ref_') && !S.referredBy) { const r = await api('/api/referral', { referrerId: sp.slice(4) }); apply(r); }
  } catch { if ($('user')) $('user').textContent = 'أخطاء اتصال'; setLoadingSkeleton(false); }
  finally { hideSplash(); }
}

(function initThemeControls() {
  const accents = [['#22d3ee', '#7c3aed'], ['#38bdf8', '#2563eb'], ['#f472b6', '#9333ea'], ['#34d399', '#0d9488']];
  const sel = $('accentSel');
  if (sel) {
    try { sel.value = localStorage.getItem('accent') || '0'; } catch {}
    const applyAccent = () => {
      const [a, b] = accents[+sel.value] || accents[0];
      document.documentElement.style.setProperty('--accent', a); document.documentElement.style.setProperty('--accent-2', b);
      try { localStorage.setItem('accent', sel.value); } catch {}
    };
    sel.onchange = applyAccent; applyAccent();
  }
  document.querySelectorAll('[data-set]').forEach(cb => {
    cb.onchange = () => {
      const idx = cb.dataset.set;
      try {
        if (idx === '0') { soundOn = cb.checked; localStorage.setItem('digaSound', soundOn ? '1' : '0'); }
        if (idx === '1') { hapticOn = cb.checked; localStorage.setItem('digaHaptic', hapticOn ? '1' : '0'); vibe('impact'); }
        if (idx === '2') { notifyOn = cb.checked; localStorage.setItem('digaNotify', notifyOn ? '1' : '0'); }
      } catch {}
      syncSettingsUI();
    };
  });
  syncSettingsUI();
  const u = tg?.initDataUnsafe?.user;
  if (u?.photo_url && $('avatar') && $('avatarWrap')) { $('avatar').src = u.photo_url; $('avatarWrap').style.display = 'inline-block'; }
})();

addEventListener('beforeunload', () => { if (pending) flush(); clearInterval(tradePoll); clearInterval(tickUiPoll); clearInterval(periodicAdTimer); clearInterval(flashTimer); clearTimeout(spinTimer); });
setTimeout(() => { setLoadingSkeleton(false); hideSplash(); }, 2200);
initSession();
