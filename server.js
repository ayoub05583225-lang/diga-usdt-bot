const express = require("express");
const crypto = require("crypto");
const path = require("path");

const app = express();
app.use(express.json());
app.use(express.static(__dirname));

const ECONOMY = {
  pointsPerUsdt: Number(process.env.POINTS_PER_USDT || 100000),
  dzdPerUsdt: Number(process.env.DZD_PER_USDT || 240),
  dailyAdLimit: Number(process.env.DAILY_AD_LIMIT || 25),
  adRewardPoints: Number(process.env.AD_REWARD_POINTS || 25),
  minWithdrawPoints: Number(process.env.MIN_WITHDRAW_POINTS || 100000),
  minAdsForWithdraw: Number(process.env.MIN_ADS_FOR_WITHDRAW || 5),
  minRefsForWithdraw: Number(process.env.MIN_REFS_FOR_WITHDRAW || 1),
  maxTapsPerMinute: 420,
  adChallengeTtlMs: 5 * 60 * 1000
};

const WHEEL = [
  { id: "coins_5", label: "+5", reward: 5, weight: 22 },
  { id: "coins_10", label: "+10", reward: 10, weight: 22 },
  { id: "coins_15", label: "+15", reward: 15, weight: 18 },
  { id: "coins_25", label: "+25", reward: 25, weight: 14 },
  { id: "coins_40", label: "+40", reward: 40, weight: 6 },
  { id: "coins_8", label: "+8", reward: 8, weight: 8 },
  { id: "coins_12", label: "+12", reward: 12, weight: 7 },
  { id: "coins_20", label: "+20", reward: 20, weight: 3 }
];

const usersDb = new Map();
const withdrawsDb = [];
const adChallenges = new Map();
const tapBuckets = new Map();

const todayKey = () => new Date().toISOString().slice(0, 10);
const randomInt = (min, max) => Math.floor(Math.random() * (max - min + 1)) + min;

function verifyTelegramInitData(initData, botToken) {
  if (!initData || !botToken) return null;
  const params = new URLSearchParams(initData);
  const hash = params.get("hash");
  if (!hash) return null;
  params.delete("hash");
  const authDate = Number(params.get("auth_date") || 0);
  if (!authDate || Date.now() / 1000 - authDate > 86400) return null;
  const checkString = [...params.entries()].sort(([a], [b]) => a.localeCompare(b))
    .map(([k, v]) => `${k}=${v}`).join("\n");
  const secret = crypto.createHmac("sha256", "WebAppData").update(botToken).digest();
  const computed = crypto.createHmac("sha256", secret).update(checkString).digest("hex");
  const a = Buffer.from(computed), b = Buffer.from(hash);
  if (a.length !== b.length || !crypto.timingSafeEqual(a, b)) return null;
  try { return JSON.parse(params.get("user")); } catch { return null; }
}

function getOrCreateUser(tgUser) {
  const id = String(tgUser.id), today = todayKey();
  let u = usersDb.get(id);
  if (!u) {
    u = {
      user_id: id,
      name: [tgUser.first_name, tgUser.last_name].filter(Boolean).join(" ") || tgUser.username || "لاعب",
      balance: 0, adPointsEarned: 0, clicks: 0,
      currentStage: 1, stageClicks: 0, stageStep: 500,
      dailyBurstStreak: 0, lastStageBurstReward: 0, lastStageBurstDoubled: false, pendingStageBurst: null,
      adsToday: 0, totalAdsWatched: 0, adSpinCap: 3, adSpinsEarnedToday: 0, spinsLeft: 1,
      milestoneProgress: 0, milestoneReady: false,
      refCount: 0, refEarn: 0, referredBy: "",
      checkinStreak: 0, lastCheckinDate: "", dailyLuckCardClaimedDate: "", claimed: {},
      boxDailyTaps: 0, boxOpenedToday: false, boxDoubledToday: false, lastBoxCoinsReward: 0,
      cardsLeft: 3, cardsAdLeft: 3, cardsStreak: 0, arcadeLeft: 3, arcadeAdLeft: 3,
      challengeTapsToday: 0, challengeSpinsToday: 0, challengeClaimed: false,
      turboUntil: 0, dayKey: today
    };
    usersDb.set(id, u);
  }
  if (u.dayKey !== today) {
    const yesterday = new Date(Date.now() - 86400000).toISOString().slice(0, 10);
    if (u.lastCheckinDate && u.lastCheckinDate !== yesterday && u.lastCheckinDate !== today) u.checkinStreak = 0;
    Object.assign(u, {
      dayKey: today, adsToday: 0, adSpinsEarnedToday: 0, spinsLeft: 1,
      boxDailyTaps: 0, boxOpenedToday: false, boxDoubledToday: false, lastBoxCoinsReward: 0,
      cardsLeft: 3, cardsAdLeft: 3, arcadeLeft: 3, arcadeAdLeft: 3,
      challengeTapsToday: 0, challengeSpinsToday: 0, challengeClaimed: false, dailyBurstStreak: 0
    });
  }
  return u;
}

function auth(req, res, next) {
  const tgUser = verifyTelegramInitData(req.header("X-Telegram-Init-Data") || "", process.env.BOT_TOKEN || "");
  if (!tgUser) return res.status(401).json({ ok: false, error: "unauthorized" });
  req.user = getOrCreateUser(tgUser);
  next();
}

function computeRank(balance) {
  const b = Number(balance || 0);
  if (b >= 100000) return { name: "💎 ماسي", nextRank: null, nextThreshold: null };
  if (b >= 40000) return { name: "💠 بلاتيني", nextRank: "💎 ماسي", nextThreshold: 100000 };
  if (b >= 20000) return { name: "🥇 ذهبي", nextRank: "💠 بلاتيني", nextThreshold: 40000 };
  if (b >= 10000) return { name: "🥈 فضي", nextRank: "🥇 ذهبي", nextThreshold: 20000 };
  return { name: "🥉 برونزي", nextRank: "🥈 فضي", nextThreshold: 10000 };
}

const spinInfo = u => ({
  totalLeft: u.spinsLeft, adSpinsEarnedToday: u.adSpinsEarnedToday, adSpinsLimit: u.adSpinCap,
  milestoneTarget: 5, milestoneProgress: u.milestoneProgress, milestoneReady: u.milestoneReady, milestoneReward: 50
});
const boxInfo = u => ({
  requiredTaps: 100, dailyTaps: u.boxDailyTaps,
  ready: !u.boxOpenedToday && u.boxDailyTaps >= 100, openedToday: u.boxOpenedToday,
  canDoubleWithAd: u.boxOpenedToday && !u.boxDoubledToday && u.lastBoxCoinsReward > 0, doubledToday: u.boxDoubledToday
});
const gamesInfo = u => ({
  cardsLeft: u.cardsLeft, cardsAdLeft: u.cardsAdLeft, cardsStreak: u.cardsStreak,
  arcadeLeft: u.arcadeLeft, arcadeAdLeft: u.arcadeAdLeft, arcadeMaxReward: 25
});
const challengeInfo = u => ({
  requiredTaps: 100, requiredSpins: 1, tapsToday: u.challengeTapsToday, spinsToday: u.challengeSpinsToday,
  reward: 35, completed: u.challengeTapsToday >= 100 && u.challengeSpinsToday >= 1, claimed: u.challengeClaimed
});

function achievements(u) {
  const defs = [
    { id: "taps_100", title: "100 نقرة اليوم", target: 100, current: u.challengeTapsToday, reward: 10, daily: true },
    { id: "taps_500", title: "500 نقرة اليوم", target: 500, current: u.challengeTapsToday, reward: 30, daily: true },
    { id: "taps_1500", title: "1500 نقرة اليوم", target: 1500, current: u.challengeTapsToday, reward: 80, daily: true },
    { id: "ads_10", title: "شاهد 10 إعلانات", target: 10, current: u.totalAdsWatched, reward: 50 },
    { id: "ads_50", title: "شاهد 50 إعلاناً", target: 50, current: u.totalAdsWatched, reward: 200 },
    { id: "refs_1", title: "إحالة واحدة", target: 1, current: u.refCount, reward: 100 },
    { id: "refs_5", title: "5 إحالات", target: 5, current: u.refCount, reward: 500 },
    { id: "stage_3", title: "الوصول للمرحلة 3", target: 3, current: u.currentStage, reward: 100 }
  ];
  return defs.map(d => {
    const key = d.daily ? `${d.id}_${todayKey()}` : d.id;
    return { ...d, current: Math.min(d.current, d.target), unlocked: d.current >= d.target, claimed: Boolean(u.claimed[key]) };
  });
}

function payload(u) {
  return {
    ok: true, channel: process.env.CHANNEL_HANDLE || "@ayoubhub",
    botUsername: process.env.BOT_USERNAME || "",
    minWithdraw: ECONOMY.minWithdrawPoints, minAdsForWithdraw: ECONOMY.minAdsForWithdraw,
    minRefsForWithdraw: ECONOMY.minRefsForWithdraw, dailyAdLimit: ECONOMY.dailyAdLimit,
    pointsPerUsdt: ECONOMY.pointsPerUsdt, dzdPerUsdt: ECONOMY.dzdPerUsdt,
    adRewardPoints: ECONOMY.adRewardPoints,
    nextCheckinReward: 40 + Math.min(u.checkinStreak, 7) * 10, dailyLuckCardReward: 35,
    upgradeCosts: { ad_spin_cap: 2000, stage_step: 2500 },
    rank: computeRank(u.balance), user: u, spin: spinInfo(u), mysteryBox: boxInfo(u),
    games: gamesInfo(u), dailyChallenge: challengeInfo(u), achievements: achievements(u),
    withdraws: withdrawsDb.filter(w => w.user_id === u.user_id).slice(0, 15)
  };
}

function consumeAdToken(token, userId, purpose) {
  const e = adChallenges.get(token);
  if (!e || e.used) return false;
  if (Date.now() > e.expiresAt) { adChallenges.delete(token); return false; }
  if (e.userId !== String(userId) || e.purpose !== purpose) return false;
  e.used = true;
  return true;
}

// يتحقق من الحد اليومي + التوكن، ويحسب الإعلان. يرجع true إذا نجح
function useAd(req, res, purpose) {
  const u = req.user;
  if (u.adsToday >= ECONOMY.dailyAdLimit) {
    res.status(429).json({ ok: false, error: "daily_ad_limit_reached", user: u });
    return false;
  }
  if (!consumeAdToken(req.body?.adToken, u.user_id, purpose)) {
    res.status(400).json({ ok: false, error: "ad_token_invalid", user: u });
    return false;
  }
  u.adsToday += 1; u.totalAdsWatched += 1;
  return true;
}

app.post("/api/session", auth, (req, res) => res.json(payload(req.user)));

app.post("/api/ad/challenge", auth, (req, res) => {
  if (req.user.adsToday >= ECONOMY.dailyAdLimit)
    return res.status(429).json({ ok: false, error: "daily_ad_limit_reached" });
  const adToken = crypto.randomBytes(24).toString("hex");
  adChallenges.set(adToken, {
    userId: req.user.user_id, purpose: String(req.body?.purpose || "general"),
    expiresAt: Date.now() + ECONOMY.adChallengeTtlMs, used: false
  });
  res.json({ ok: true, adToken });
});

app.post("/api/referral", auth, (req, res) => {
  const u = req.user, refId = String(req.body?.referrerId || "");
  if (u.referredBy || !refId || refId === u.user_id)
    return res.json({ ok: false, error: "invalid_referral", user: u });
  const referrer = usersDb.get(refId);
  if (!referrer) return res.json({ ok: false, error: "referrer_not_found", user: u });
  u.referredBy = refId;
  referrer.refCount += 1; referrer.refEarn += 100; referrer.balance += 100;
  res.json({ ok: true, user: u, rank: computeRank(u.balance) });
});

app.post("/api/tap", auth, (req, res) => {
  const u = req.user;
  const taps = Math.max(0, Math.min(40, Math.floor(Number(req.body?.taps || 0))));
  if (!taps) return res.status(400).json({ ok: false, error: "invalid_taps" });
  const now = Date.now();
  const bucket = tapBuckets.get(u.user_id) || { windowStart: now, count: 0 };
  if (now - bucket.windowStart > 60000) { bucket.windowStart = now; bucket.count = 0; }
  if (bucket.count + taps > ECONOMY.maxTapsPerMinute)
    return res.status(429).json({ ok: false, error: "too_fast" });
  bucket.count += taps; tapBuckets.set(u.user_id, bucket);

  const gain = taps * (now < u.turboUntil ? 2 : 1);
  u.clicks += gain; u.boxDailyTaps += taps; u.challengeTapsToday += taps;
  const stageGoal = u.currentStage * u.stageStep;
  if (!u.pendingStageBurst) {
    u.stageClicks = Math.min(stageGoal, u.stageClicks + gain);
    if (u.stageClicks >= stageGoal) {
      const boss = u.currentStage % 3 === 0;
      u.pendingStageBurst = {
        stageNumber: u.currentStage, stageGoal,
        minReward: u.currentStage * 30,
        maxReward: u.currentStage * 80 + (boss ? 80 : 0)
      };
    }
  }
  res.json({ ok: true, user: u, rank: computeRank(u.balance),
    mysteryBox: boxInfo(u), dailyChallenge: challengeInfo(u), achievements: achievements(u) });
});

app.post("/api/turbo/activate", auth, (req, res) => {
  if (!useAd(req, res, "turbo")) return;
  req.user.turboUntil = Date.now() + 30000;
  res.json({ ok: true, durationSec: 30, user: req.user });
});

app.post("/api/stage-burst/claim", auth, (req, res) => {
  const u = req.user;
  if (!u.pendingStageBurst) return res.status(400).json({ ok: false, error: "no_pending_burst", user: u });
  if (!useAd(req, res, "stage_burst")) return;
  const reward = randomInt(u.pendingStageBurst.minReward, u.pendingStageBurst.maxReward);
  u.pendingStageBurst = null; u.currentStage += 1; u.stageClicks = 0;
  u.dailyBurstStreak += 1; u.lastStageBurstReward = reward; u.lastStageBurstDoubled = false;
  u.balance += reward; u.adPointsEarned += reward;
  res.json({ ok: true, reward, user: u, rank: computeRank(u.balance) });
});

app.post("/api/stage-burst/double-ad", auth, (req, res) => {
  const u = req.user;
  if (u.lastStageBurstDoubled || u.lastStageBurstReward <= 0)
    return res.status(400).json({ ok: false, error: "nothing_to_double", user: u });
  if (!useAd(req, res, "double_burst")) return;
  const bonus = u.lastStageBurstReward;
  u.lastStageBurstDoubled = true; u.balance += bonus; u.adPointsEarned += bonus;
  res.json({ ok: true, bonus, user: u, rank: computeRank(u.balance) });
});

app.post("/api/task", auth, async (req, res) => {
  const u = req.user, { taskId } = req.body || {}, today = todayKey();
  if (taskId === "watch_ad") {
    if (!useAd(req, res, "task_watch_ad")) return;
    u.balance += ECONOMY.adRewardPoints; u.adPointsEarned += ECONOMY.adRewardPoints;
    return res.json({ ok: true, reward: ECONOMY.adRewardPoints, user: u, rank: computeRank(u.balance) });
  }
  if (taskId === "daily_checkin") {
    if (u.lastCheckinDate === today) return res.status(400).json({ ok: false, error: "already_claimed", user: u });
    const reward = 40 + Math.min(u.checkinStreak, 7) * 10;
    u.checkinStreak += 1; u.lastCheckinDate = today; u.balance += reward;
    return res.json({ ok: true, reward, nextCheckinReward: 40 + Math.min(u.checkinStreak, 7) * 10, user: u, rank: computeRank(u.balance) });
  }
  if (taskId === "join_channel") {
    if (u.claimed.join_channel) return res.status(400).json({ ok: false, error: "already_claimed", user: u });
    const channel = process.env.CHANNEL_HANDLE || "@ayoubhub";
    try {
      const r = await fetch(`https://api.telegram.org/bot${process.env.BOT_TOKEN}/getChatMember?chat_id=${encodeURIComponent(channel)}&user_id=${u.user_id}`);
      const d = await r.json();
      const status = d?.result?.status;
      if (!d.ok) return res.json({ ok: false, error: "channel_check_failed", channel, user: u });
      if (!["member", "administrator", "creator"].includes(status))
        return res.json({ ok: false, error: "not_channel_member", channel, user: u });
    } catch { return res.json({ ok: false, error: "channel_check_failed", channel, user: u }); }
    u.claimed.join_channel = true; u.balance += 150;
    return res.json({ ok: true, reward: 150, user: u, rank: computeRank(u.balance) });
  }
  res.status(400).json({ ok: false, error: "unsupported_task" });
});

app.post("/api/daily-luck-card/claim", auth, (req, res) => {
  const u = req.user, today = todayKey();
  if (u.dailyLuckCardClaimedDate === today) return res.status(400).json({ ok: false, error: "already_claimed", user: u });
  u.dailyLuckCardClaimedDate = today; u.balance += 35;
  res.json({ ok: true, reward: 35, message: "🃏 ربحت +35 نقطة!", user: u, rank: computeRank(u.balance) });
});

app.post("/api/daily-challenge/claim", auth, (req, res) => {
  const u = req.user;
  if (u.challengeClaimed || u.challengeTapsToday < 100 || u.challengeSpinsToday < 1)
    return res.status(400).json({ ok: false, error: "not_completed", user: u, dailyChallenge: challengeInfo(u) });
  u.challengeClaimed = true; u.balance += 35;
  res.json({ ok: true, reward: 35, user: u, dailyChallenge: challengeInfo(u), rank: computeRank(u.balance) });
});

app.post("/api/spin", auth, (req, res) => {
  const u = req.user;
  if (u.spinsLeft <= 0) return res.status(400).json({ ok: false, error: "no_spins", user: u, spin: spinInfo(u) });
  u.spinsLeft -= 1; u.challengeSpinsToday += 1;
  let roll = Math.random() * WHEEL.reduce((s, w) => s + w.weight, 0), prize = WHEEL[0];
  for (const w of WHEEL) { if ((roll -= w.weight) <= 0) { prize = w; break; } }
  u.balance += prize.reward;
  if (!u.milestoneReady) {
    u.milestoneProgress += 1;
    if (u.milestoneProgress >= 5) u.milestoneReady = true;
  }
  res.json({ ok: true, prize: { id: prize.id, label: prize.label }, reward: prize.reward,
    user: u, spin: spinInfo(u), dailyChallenge: challengeInfo(u), rank: computeRank(u.balance) });
});

app.post("/api/spin/grant-ad", auth, (req, res) => {
  const u = req.user;
  if (u.adSpinsEarnedToday >= u.adSpinCap)
    return res.status(400).json({ ok: false, error: "ad_spin_limit", user: u, spin: spinInfo(u) });
  if (!useAd(req, res, "ad_spin")) return;
  u.adSpinsEarnedToday += 1; u.spinsLeft += 1;
  res.json({ ok: true, user: u, spin: spinInfo(u) });
});

app.post("/api/spin/claim-milestone", auth, (req, res) => {
  const u = req.user;
  if (!u.milestoneReady) return res.status(400).json({ ok: false, error: "not_ready", user: u, spin: spinInfo(u) });
  if (!useAd(req, res, "wheel_milestone")) return;
  u.milestoneReady = false; u.milestoneProgress = 0; u.balance += 50; u.adPointsEarned += 50;
  res.json({ ok: true, reward: 50, user: u, spin: spinInfo(u), rank: computeRank(u.balance) });
});

app.post("/api/mystery-box/open", auth, (req, res) => {
  const u = req.user;
  if (u.boxOpenedToday || u.boxDailyTaps < 100)
    return res.status(400).json({ ok: false, error: "not_ready", user: u, mysteryBox: boxInfo(u) });
  const reward = randomInt(20, 60);
  u.boxOpenedToday = true; u.boxDoubledToday = false; u.lastBoxCoinsReward = reward; u.balance += reward;
  res.json({ ok: true, reward: { label: `+${reward} نقطة` }, user: u, mysteryBox: boxInfo(u), rank: computeRank(u.balance) });
});

app.post("/api/mystery-box/double-ad", auth, (req, res) => {
  const u = req.user;
  if (!u.boxOpenedToday || u.boxDoubledToday || u.lastBoxCoinsReward <= 0)
    return res.status(400).json({ ok: false, error: "nothing_to_double", user: u, mysteryBox: boxInfo(u) });
  if (!useAd(req, res, "double_box")) return;
  const bonus = u.lastBoxCoinsReward;
  u.boxDoubledToday = true; u.balance += bonus; u.adPointsEarned += bonus;
  res.json({ ok: true, bonus, user: u, mysteryBox: boxInfo(u), rank: computeRank(u.balance) });
});

app.post("/api/games/cards", auth, (req, res) => {
  const u = req.user;
  if (u.cardsLeft <= 0) return res.status(400).json({ ok: false, error: "no_rounds", user: u, games: gamesInfo(u) });
  u.cardsLeft -= 1;
  const symbols = ["🍒", "💎", "⭐", "🪙", "🍀"];
  const values = [5, 10, 15, 25, 40].sort(() => Math.random() - 0.5).slice(0, 3);
  const idx = Math.max(0, Math.min(2, Number(req.body?.cardIndex || 0)));
  const base = values[idx];
  u.cardsStreak = base >= 15 ? u.cardsStreak + 1 : 0;
  const streakBonus = u.cardsStreak >= 3 ? 10 : 0;
  const reward = base + streakBonus;
  u.balance += reward;
  res.json({ ok: true, reward, symbol: symbols[idx % symbols.length],
    revealedCards: values.map((v, i) => ({ symbol: symbols[i % symbols.length], shortLabel: `+${v}` })),
    message: `ربحت +${reward} نقطة${streakBonus ? " (مع مكافأة السلسلة)" : ""}`,
    user: u, games: gamesInfo(u), rank: computeRank(u.balance) });
});

app.post("/api/games/arcade", auth, (req, res) => {
  const u = req.user;
  if (u.arcadeLeft <= 0) return res.status(400).json({ ok: false, error: "no_rounds", user: u, games: gamesInfo(u) });
  u.arcadeLeft -= 1;
  const stars = Math.max(0, Math.min(9, Math.floor(Number(req.body?.stars || 0))));
  const reward = Math.min(25, stars * 3);
  u.balance += reward;
  res.json({ ok: true, reward, message: `جمعت ${stars} نجوم وربحت +${reward} نقطة`,
    user: u, games: gamesInfo(u), rank: computeRank(u.balance) });
});

app.post("/api/games/grant-ad", auth, (req, res) => {
  const u = req.user, game = req.body?.game;
  if (game !== "cards" && game !== "arcade")
    return res.status(400).json({ ok: false, error: "invalid_game", user: u, games: gamesInfo(u) });
  const leftKey = game === "cards" ? "cardsAdLeft" : "arcadeAdLeft";
  const roundKey = game === "cards" ? "cardsLeft" : "arcadeLeft";
  if (u[leftKey] <= 0) return res.status(400).json({ ok: false, error: "ad_round_limit", user: u, games: gamesInfo(u) });
  if (!useAd(req, res, "game_round_" + game)) return;
  u[leftKey] -= 1; u[roundKey] += 1;
  res.json({ ok: true, user: u, games: gamesInfo(u) });
});

app.post("/api/achievement/claim", auth, (req, res) => {
  const u = req.user, id = String(req.body?.achievementId || "");
  const ach = achievements(u).find(a => a.id === id);
  if (!ach || !ach.unlocked || ach.claimed)
    return res.status(400).json({ ok: false, error: "not_claimable", user: u, achievements: achievements(u) });
  u.claimed[ach.daily ? `${id}_${todayKey()}` : id] = true;
  u.balance += ach.reward;
  res.json({ ok: true, reward: ach.reward, user: u, achievements: achievements(u), rank: computeRank(u.balance) });
});

app.post("/api/upgrade", auth, (req, res) => {
  const u = req.user, type = req.body?.type;
  const costs = { ad_spin_cap: 2000, stage_step: 2500 };
  const fail = () => res.status(400).json({ ok: false, error: "cannot_upgrade", user: u,
    upgradeCosts: costs, spin: spinInfo(u), achievements: achievements(u) });
  if (!costs[type] || u.balance < costs[type]) return fail();
  if (type === "ad_spin_cap") { if (u.adSpinCap >= 7) return fail(); u.adSpinCap += 1; }
  if (type === "stage_step") { if (u.stageStep <= 400) return fail(); u.stageStep -= 25; }
  u.balance -= costs[type];
  res.json({ ok: true, user: u, upgradeCosts: costs, spin: spinInfo(u),
    achievements: achievements(u), rank: computeRank(u.balance) });
});

app.post("/api/withdraw", auth, (req, res) => {
  const u = req.user;
  const method = req.body?.method;
  const wallet = String(req.body?.wallet || "").trim();
  const amount = Math.floor(Number(req.body?.amount || 0));
  if (method !== "binance" && method !== "ccp")
    return res.status(400).json({ ok: false, error: "invalid_method", user: u });
  if (wallet.length < 5 || amount < ECONOMY.minWithdrawPoints)
    return res.status(400).json({ ok: false, error: "invalid_amount", user: u });
  if (u.totalAdsWatched < ECONOMY.minAdsForWithdraw)
    return res.status(400).json({ ok: false, error: "ads_requirement_not_met", requiredAds: ECONOMY.minAdsForWithdraw, user: u });
  if (u.refCount < ECONOMY.minRefsForWithdraw)
    return res.status(400).json({ ok: false, error: "refs_requirement_not_met", requiredRefs: ECONOMY.minRefsForWithdraw, user: u });
  if (u.balance < amount)
    return res.status(400).json({ ok: false, error: "insufficient_balance", user: u });
  u.balance -= amount;
  const withdraw = {
    id: `wd_${Date.now()}_${crypto.randomBytes(3).toString("hex")}`,
    user_id: u.user_id, method, wallet, amount,
    usdt_amount: Number((amount / ECONOMY.pointsPerUsdt).toFixed(3)),
    status: "pending", created_at: new Date().toISOString()
  };
  withdrawsDb.unshift(withdraw);
  res.json({ ok: true, withdraw, user: u, rank: computeRank(u.balance) });
});

app.get("/api/withdraws", auth, (req, res) =>
  res.json({ ok: true, withdraws: withdrawsDb.filter(w => w.user_id === req.user.user_id).slice(0, 15) }));

app.get("/api/leaderboard", (req, res) => {
  res.json({ ok: true, leaderboard: [...usersDb.values()]
    .sort((a, b) => b.balance - a.balance).slice(0, 20)
    .map(u => ({ name: u.name, balance: u.balance, rank: computeRank(u.balance).name })) });
});

app.get("/", (req, res) => res.sendFile(path.join(__dirname, "index.html")));

const PORT = Number(process.env.PORT || 3000);
app.listen(PORT, () => console.log(`DiGa Coin server running on :${PORT}`));
