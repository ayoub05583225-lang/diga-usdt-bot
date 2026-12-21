const express = require("express");
const crypto = require("crypto");

const app = express();
app.use(express.json());

const ECONOMY = {
  pointsPerUsdt: Number(process.env.POINTS_PER_USDT || 100000),
  dzdPerUsdt: Number(process.env.DZD_PER_USDT || 240),
  dailyAdLimit: Number(process.env.DAILY_AD_LIMIT || 25),
  adRewardPoints: Number(process.env.AD_REWARD_POINTS || 25),
  minWithdrawPoints: Number(process.env.MIN_WITHDRAW_POINTS || 100000),
  minAdsForWithdraw: Number(process.env.MIN_ADS_FOR_WITHDRAW || 5),
  minRefsForWithdraw: Number(process.env.MIN_REFS_FOR_WITHDRAW || 1),
  autoApproveMaxPoints: Number(process.env.AUTO_APPROVE_MAX_POINTS || 100000),
  maxTapsPerMinute: 420,
  adChallengeTtlMs: 5 * 60 * 1000
};

const WHEEL_PRIZES = [
  { id: "coins_25", label: "+25", reward: 25 },
  { id: "coins_50", label: "+50", reward: 50 },
  { id: "coins_100", label: "+100", reward: 100 },
  { id: "coins_200", label: "+200", reward: 200 },
  { id: "coins_350", label: "+350", reward: 350 },
  { id: "coins_75", label: "+75", reward: 75 },
  { id: "coins_40", label: "+40", reward: 40 },
  { id: "coins_15", label: "+15", reward: 15 }
];

const usersDb = new Map();
const withdrawsDb = [];
const adChallenges = new Map();
const tapBuckets = new Map();
const withdrawLocks = new Set();

function getTodayKey() {
  return new Date().toISOString().slice(0, 10);
}

function randomInt(min, max) {
  return Math.floor(Math.random() * (max - min + 1)) + min;
}

function verifyTelegramInitData(initData, botToken) {
  if (!initData || !botToken) return null;
  const params = new URLSearchParams(initData);
  const hash = params.get("hash");
  if (!hash) return null;
  params.delete("hash");

  const checkString = [...params.entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([k, v]) => `${k}=${v}`)
    .join("\n");

  const secretKey = crypto.createHmac("sha256", "WebAppData").update(botToken).digest();
  const computed = crypto.createHmac("sha256", secretKey).update(checkString).digest("hex");
  if (computed !== hash) return null;

  const userRaw = params.get("user");
  if (!userRaw) return null;
  try {
    return JSON.parse(userRaw);
  } catch {
    return null;
  }
}

function getOrCreateUser(tgUser) {
  const id = String(tgUser.id);
  const today = getTodayKey();
  let user = usersDb.get(id);

  if (!user) {
    user = {
      user_id: id,
      name: [tgUser.first_name, tgUser.last_name].filter(Boolean).join(" ") || tgUser.username || "لاعب",
      balance: 0,
      adPointsEarned: 0,
      clicks: 0,
      currentStage: 1,
      stageClicks: 0,
      stageStep: 500,
      dailyBurstStreak: 0,
      lastStageBurstReward: 0,
      lastStageBurstDoubled: false,
      pendingStageBurst: null,
      adsToday: 0,
      totalAdsWatched: 0,
      adSpinCap: 3,
      adSpinsEarnedToday: 0,
      spinsLeft: 1,
      milestoneProgress: 0,
      milestoneReady: false,
      refCount: 0,
      refEarn: 0,
      referredBy: "",
      checkinStreak: 0,
      lastCheckinDate: "",
      dailyLuckCardClaimedDate: "",
      claimed: {},
      boxDailyTaps: 0,
      boxOpenedToday: false,
      boxDoubledToday: false,
      lastBoxCoinsReward: 0,
      cardsLeft: 3,
      cardsAdLeft: 3,
      cardsStreak: 0,
      arcadeLeft: 3,
      arcadeAdLeft: 3,
      challengeTapsToday: 0,
      challengeSpinsToday: 0,
      challengeClaimed: false,
      turboUntil: 0,
      dayKey: today
    };
    usersDb.set(id, user);
  }

  if (user.dayKey !== today) {
    user.dayKey = today;
    user.adsToday = 0;
    user.adSpinsEarnedToday = 0;
    user.spinsLeft = Math.max(user.spinsLeft, 1);
    user.boxDailyTaps = 0;
    user.boxOpenedToday = false;
    user.boxDoubledToday = false;
    user.lastBoxCoinsReward = 0;
    user.cardsLeft = 3;
    user.cardsAdLeft = 3;
    user.arcadeLeft = 3;
    user.arcadeAdLeft = 3;
    user.challengeTapsToday = 0;
    user.challengeSpinsToday = 0;
    user.challengeClaimed = false;
    user.dailyBurstStreak = 0;
  }

  return user;
}

function authMiddleware(req, res, next) {
  const initData = req.header("X-Telegram-Init-Data") || "";
  const botToken = process.env.BOT_TOKEN || "";
  const tgUser = verifyTelegramInitData(initData, botToken);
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

function getBoxPayload(user) {
  const reqTaps = 100;
  return {
    requiredTaps: reqTaps,
    dailyTaps: user.boxDailyTaps,
    ready: !user.boxOpenedToday && user.boxDailyTaps >= reqTaps,
    openedToday: user.boxOpenedToday,
    canDoubleWithAd: user.boxOpenedToday && !user.boxDoubledToday && user.lastBoxCoinsReward > 0,
    doubledToday: user.boxDoubledToday
  };
}

function getChallengePayload(user) {
  return {
    requiredTaps: 100,
    requiredSpins: 1,
    tapsToday: user.challengeTapsToday,
    spinsToday: user.challengeSpinsToday,
    reward: 35,
    completed: user.challengeTapsToday >= 100 && user.challengeSpinsToday >= 1,
    claimed: user.challengeClaimed
  };
}

function getSpinPayload(user) {
  return {
    totalLeft: user.spinsLeft,
    adSpinsEarnedToday: user.adSpinsEarnedToday,
    adSpinsLimit: user.adSpinCap,
    milestoneTarget: 5,
    milestoneProgress: user.milestoneProgress,
    milestoneReady: user.milestoneReady,
    milestoneReward: 50
  };
}

function getGamesPayload(user) {
  return {
    cardsLeft: user.cardsLeft,
    cardsAdLeft: user.cardsAdLeft,
    cardsStreak: user.cardsStreak,
    arcadeLeft: user.arcadeLeft,
    arcadeAdLeft: user.arcadeAdLeft,
    arcadeMaxReward: 25
  };
}

function getAchievementsPayload(user) {
  return [
    {
      id: "taps_100",
      title: "100 نقرة",
      target: 100,
      current: user.clicks,
      reward: 30,
      unlocked: user.clicks >= 100,
      claimed: Boolean(user.claimed.taps_100)
    },
    {
      id: "taps_500",
      title: "500 نقرة",
      target: 500,
      current: user.clicks,
      reward: 80,
      unlocked: user.clicks >= 500,
      claimed: Boolean(user.claimed.taps_500)
    },
    {
      id: "taps_1500",
      title: "1500 نقرة",
      target: 1500,
      current: user.clicks,
      reward: 200,
      unlocked: user.clicks >= 1500,
      claimed: Boolean(user.claimed.taps_1500)
    }
  ];
}

function buildSessionPayload(user) {
  return {
    ok: true,
    channel: process.env.CHANNEL_HANDLE || "@ayoubhub",
    minWithdraw: ECONOMY.minWithdrawPoints,
    minAdsForWithdraw: ECONOMY.minAdsForWithdraw,
    minRefsForWithdraw: ECONOMY.minRefsForWithdraw,
    dailyAdLimit: ECONOMY.dailyAdLimit,
    pointsPerUsdt: ECONOMY.pointsPerUsdt,
    dzdPerUsdt: ECONOMY.dzdPerUsdt,
    nextCheckinReward: 40 + Math.min(user.checkinStreak, 7) * 10,
    dailyLuckCardReward: 35,
    upgradeCosts: { ad_spin_cap: 2000, stage_step: 2500 },
    rank: computeRank(user.balance),
    user,
    spin: getSpinPayload(user),
    mysteryBox: getBoxPayload(user),
    games: getGamesPayload(user),
    dailyChallenge: getChallengePayload(user),
    achievements: getAchievementsPayload(user),
    withdraws: withdrawsDb.filter(w => w.user_id === user.user_id).slice(0, 15)
  };
}

function consumeAdToken(adToken, userId, purpose) {
  if (!adToken || typeof adToken !== "string") return { ok: false, error: "ad_token_missing" };
  const entry = adChallenges.get(adToken);
  if (!entry || entry.used) return { ok: false, error: "ad_token_invalid" };
  if (Date.now() > entry.expiresAt) {
    adChallenges.delete(adToken);
    return { ok: false, error: "ad_token_expired" };
  }
  if (entry.userId !== String(userId) || entry.purpose !== purpose) {
    return { ok: false, error: "ad_token_mismatch" };
  }
  entry.used = true;
  return { ok: true };
}

app.post("/api/session", authMiddleware, (req, res) => {
  res.json(buildSessionPayload(req.user));
});

app.post("/api/ad/challenge", authMiddleware, (req, res) => {
  const user = req.user;
  if (user.adsToday >= ECONOMY.dailyAdLimit) {
    return res.status(429).json({ ok: false, error: "daily_ad_limit_reached" });
  }
  const purpose = String(req.body?.purpose || "general");
  const adToken = crypto.randomBytes(24).toString("hex");
  const expiresAt = Date.now() + ECONOMY.adChallengeTtlMs;
  adChallenges.set(adToken, { userId: user.user_id, purpose, expiresAt, used: false });
  res.json({ ok: true, adToken, expiresAt });
});

app.post("/api/tap", authMiddleware, (req, res) => {
  const user = req.user;
  const taps = Math.max(0, Math.min(40, Math.floor(Number(req.body?.taps || 0))));
  if (taps <= 0) return res.status(400).json({ ok: false, error: "invalid_taps" });

  const now = Date.now();
  const bucket = tapBuckets.get(user.user_id) || { windowStart: now, count: 0 };
  if (now - bucket.windowStart > 60_000) {
    bucket.windowStart = now;
    bucket.count = 0;
  }
  if (bucket.count + taps > ECONOMY.maxTapsPerMinute) {
    return res.status(429).json({ ok: false, error: "too_fast" });
  }
  bucket.count += taps;
  tapBuckets.set(user.user_id, bucket);

  const mult = now < user.turboUntil ? 2 : 1;
  const gain = taps * mult;
  const stageGoal = user.currentStage * user.stageStep;

  user.clicks += gain;
  user.boxDailyTaps += taps;
  user.challengeTapsToday += taps;

  if (!user.pendingStageBurst) {
    user.stageClicks = Math.min(stageGoal, user.stageClicks + gain);
    if (user.stageClicks >= stageGoal) {
      const isBoss = user.currentStage % 3 === 0;
      user.pendingStageBurst = {
        stageNumber: user.currentStage,
        stageGoal,
        minReward: user.currentStage * 30,
        maxReward: user.currentStage * 80 + (isBoss ? 80 : 0)
      };
    }
  }

  res.json({
    ok: true,
    user,
    rank: computeRank(user.balance),
    mysteryBox: getBoxPayload(user),
    dailyChallenge: getChallengePayload(user),
    achievements: getAchievementsPayload(user)
  });
});

app.post("/api/turbo/activate", authMiddleware, (req, res) => {
  const user = req.user;
  if (user.adsToday >= ECONOMY.dailyAdLimit) {
    return res.status(429).json({ ok: false, error: "daily_ad_limit_reached", user });
  }
  const check = consumeAdToken(req.body?.adToken, user.user_id, "turbo");
  if (!check.ok) return res.status(400).json({ ok: false, error: check.error, user });

  user.adsToday += 1;
  user.totalAdsWatched += 1;
  user.turboUntil = Date.now() + 30_000;
  res.json({ ok: true, durationSec: 30, user });
});

app.post("/api/stage-burst/claim", authMiddleware, (req, res) => {
  const user = req.user;
  if (!user.pendingStageBurst) return res.status(400).json({ ok: false, error: "no_pending_burst", user });
  if (user.adsToday >= ECONOMY.dailyAdLimit) {
    return res.status(429).json({ ok: false, error: "daily_ad_limit_reached", user });
  }
  const check = consumeAdToken(req.body?.adToken, user.user_id, "stage_burst");
  if (!check.ok) return res.status(400).json({ ok: false, error: check.error, user });

  const burst = user.pendingStageBurst;
  const reward = randomInt(burst.minReward, burst.maxReward);
  const streakBonus = Math.min(25, user.dailyBurstStreak * 3);
  const bossBonus = burst.stageNumber % 3 === 0 ? 35 : 0;
  const totalReward = reward + streakBonus + bossBonus;

  user.pendingStageBurst = null;
  user.currentStage += 1;
  user.stageClicks = 0;
  user.dailyBurstStreak += 1;
  user.lastStageBurstReward = totalReward;
  user.lastStageBurstDoubled = false;
  user.adsToday += 1;
  user.totalAdsWatched += 1;
  user.balance += totalReward;
  user.adPointsEarned += totalReward;

  res.json({ ok: true, reward: totalReward, streakBonus, bossBonus, user, rank: computeRank(user.balance) });
});

app.post("/api/stage-burst/double-ad", authMiddleware, (req, res) => {
  const user = req.user;
  if (user.lastStageBurstDoubled || user.lastStageBurstReward <= 0) {
    return res.status(400).json({ ok: false, error: "not_eligible", user });
  }
  if (user.adsToday >= ECONOMY.dailyAdLimit) {
    return res.status(429).json({ ok: false, error: "daily_ad_limit_reached", user });
  }
  const check = consumeAdToken(req.body?.adToken, user.user_id, "double_burst");
  if (!check.ok) return res.status(400).json({ ok: false, error: check.error, user });

  const bonus = user.lastStageBurstReward;
  user.lastStageBurstDoubled = true;
  user.adsToday += 1;
  user.totalAdsWatched += 1;
  user.balance += bonus;
  user.adPointsEarned += bonus;
  res.json({ ok: true, bonus, user, rank: computeRank(user.balance) });
});

app.post("/api/task", authMiddleware, (req, res) => {
  const user = req.user;
  const { taskId, adToken } = req.body || {};
  const today = getTodayKey();

  if (taskId === "watch_ad") {
    if (user.adsToday >= ECONOMY.dailyAdLimit) {
      return res.status(429).json({ ok: false, error: "daily_ad_limit_reached", user });
    }
    const check = consumeAdToken(adToken, user.user_id, "task_watch_ad");
    if (!check.ok) return res.status(400).json({ ok: false, error: check.error, user });

    user.adsToday += 1;
    user.totalAdsWatched += 1;
    user.balance += ECONOMY.adRewardPoints;
    user.adPointsEarned += ECONOMY.adRewardPoints;
    return res.json({ ok: true, reward: ECONOMY.adRewardPoints, user, rank: computeRank(user.balance) });
  }

  if (taskId === "daily_checkin") {
    if (user.lastCheckinDate === today) {
      return res.status(400).json({ ok: false, error: "already_claimed", user });
    }
    const reward = 40 + Math.min(user.checkinStreak, 7) * 10;
    user.checkinStreak += 1;
    user.lastCheckinDate = today;
    user.balance += reward;
    return res.json({
      ok: true,
      reward,
      nextCheckinReward: 40 + Math.min(user.checkinStreak, 7) * 10,
      user,
      rank: computeRank(user.balance)
    });
  }

  if (taskId === "join_channel") {
    if (user.claimed.join_channel) {
      return res.status(400).json({ ok: false, error: "already_claimed", user });
    }
    user.claimed.join_channel = true;
    user.balance += 80;
    return res.json({ ok: true, reward: 80, user, rank: computeRank(user.balance) });
  }

  return res.status(400).json({ ok: false, error: "unsupported_task" });
});

app.post("/api/daily-luck-card/claim", authMiddleware, (req, res) => {
  const user = req.user;
  const today = getTodayKey();
  if (user.dailyLuckCardClaimedDate === today) {
    return res.status(400).json({ ok: false, error: "already_claimed", user });
  }
  const reward = 35;
  user.dailyLuckCardClaimedDate = today;
  user.balance += reward;
  res.json({ ok: true, reward, message: `🃏 ربحت +${reward} نقطة!`, user, rank: computeRank(user.balance) });
});

app.post("/api/daily-challenge/claim", authMiddleware, (req, res) => {
  const user = req.user;
  if (user.challengeClaimed || user.challengeTapsToday < 100 || user.challengeSpinsToday < 1) {
    return res.status(400).json({ ok: false, error: "not_eligible", dailyChallenge: getChallengePayload(user), user });
  }
  const reward = 35;
  user.challengeClaimed = true;
  user.balance += reward;
  res.json({ ok: true, reward, dailyChallenge: getChallengePayload(user), user, rank: computeRank(user.balance) });
});

app.post("/api/spin", authMiddleware, (req, res) => {
  const user = req.user;
  if (user.spinsLeft <= 0) return res.status(400).json({ ok: false, error: "no_spins", spin: getSpinPayload(user) });

  const prize = WHEEL_PRIZES[randomInt(0, WHEEL_PRIZES.length - 1)];
  user.spinsLeft -= 1;
  user.challengeSpinsToday += 1;
  user.balance += prize.reward;

  if (!user.milestoneReady) {
    user.milestoneProgress += 1;
    if (user.milestoneProgress >= 5) {
      user.milestoneProgress = 5;
      user.milestoneReady = true;
    }
  }

  res.json({
    ok: true,
    prize,
    user,
    spin: getSpinPayload(user),
    dailyChallenge: getChallengePayload(user),
    rank: computeRank(user.balance)
  });
});

app.post("/api/spin/grant-ad", authMiddleware, (req, res) => {
  const user = req.user;
  if (user.adSpinsEarnedToday >= user.adSpinCap || user.adsToday >= ECONOMY.dailyAdLimit) {
    return res.status(429).json({ ok: false, error: "ad_spin_limit_reached", spin: getSpinPayload(user) });
  }
  const check = consumeAdToken(req.body?.adToken, user.user_id, "ad_spin");
  if (!check.ok) return res.status(400).json({ ok: false, error: check.error });

  user.adsToday += 1;
  user.totalAdsWatched += 1;
  user.adSpinsEarnedToday += 1;
  user.spinsLeft += 1;
  res.json({ ok: true, user, spin: getSpinPayload(user) });
});

app.post("/api/spin/claim-milestone", authMiddleware, (req, res) => {
  const user = req.user;
  if (!user.milestoneReady) return res.status(400).json({ ok: false, error: "not_ready", spin: getSpinPayload(user) });
  if (user.adsToday >= ECONOMY.dailyAdLimit) return res.status(429).json({ ok: false, error: "daily_ad_limit_reached" });
  const check = consumeAdToken(req.body?.adToken, user.user_id, "wheel_milestone");
  if (!check.ok) return res.status(400).json({ ok: false, error: check.error });

  const reward = 50;
  user.milestoneReady = false;
  user.milestoneProgress = 0;
  user.adsToday += 1;
  user.totalAdsWatched += 1;
  user.balance += reward;
  user.adPointsEarned += reward;
  res.json({ ok: true, reward, user, spin: getSpinPayload(user), rank: computeRank(user.balance) });
});

app.post("/api/mystery-box/open", authMiddleware, (req, res) => {
  const user = req.user;
  if (user.boxOpenedToday || user.boxDailyTaps < 100) {
    return res.status(400).json({ ok: false, error: "not_ready", mysteryBox: getBoxPayload(user), user });
  }
  const rewardAmount = randomInt(40, 120);
  user.boxOpenedToday = true;
  user.lastBoxCoinsReward = rewardAmount;
  user.balance += rewardAmount;
  res.json({
    ok: true,
    reward: { label: `+${rewardAmount} نقطة` },
    user,
    mysteryBox: getBoxPayload(user),
    rank: computeRank(user.balance)
  });
});

app.post("/api/mystery-box/double-ad", authMiddleware, (req, res) => {
  const user = req.user;
  if (!user.boxOpenedToday || user.boxDoubledToday || user.lastBoxCoinsReward <= 0) {
    return res.status(400).json({ ok: false, error: "not_eligible", mysteryBox: getBoxPayload(user), user });
  }
  if (user.adsToday >= ECONOMY.dailyAdLimit) return res.status(429).json({ ok: false, error: "daily_ad_limit_reached" });
  const check = consumeAdToken(req.body?.adToken, user.user_id, "double_box");
  if (!check.ok) return res.status(400).json({ ok: false, error: check.error });

  const bonus = user.lastBoxCoinsReward;
  user.boxDoubledToday = true;
  user.adsToday += 1;
  user.totalAdsWatched += 1;
  user.balance += bonus;
  user.adPointsEarned += bonus;
  res.json({ ok: true, bonus, user, mysteryBox: getBoxPayload(user), rank: computeRank(user.balance) });
});

app.post("/api/achievement/claim", authMiddleware, (req, res) => {
  const user = req.user;
  const ach = getAchievementsPayload(user).find(a => a.id === req.body?.achievementId);
  if (!ach || !ach.unlocked || ach.claimed) {
    return res.status(400).json({ ok: false, error: "not_eligible", achievements: getAchievementsPayload(user), user });
  }
  user.claimed[ach.id] = true;
  user.balance += ach.reward;
  res.json({ ok: true, reward: ach.reward, user, achievements: getAchievementsPayload(user), rank: computeRank(user.balance) });
});

app.post("/api/upgrade", authMiddleware, (req, res) => {
  const user = req.user;
  const type = req.body?.type;
  const costs = { ad_spin_cap: 2000, stage_step: 2500 };

  if (type === "ad_spin_cap") {
    if (user.adSpinCap >= 7 || user.balance < costs.ad_spin_cap) {
      return res.status(400).json({ ok: false, error: "not_eligible", upgradeCosts: costs, spin: getSpinPayload(user), user });
    }
    user.balance -= costs.ad_spin_cap;
    user.adSpinCap += 1;
    return res.json({ ok: true, user, upgradeCosts: costs, spin: getSpinPayload(user), achievements: getAchievementsPayload(user), rank: computeRank(user.balance) });
  }

  if (type === "stage_step") {
    if (user.stageStep <= 400 || user.balance < costs.stage_step) {
      return res.status(400).json({ ok: false, error: "not_eligible", upgradeCosts: costs, spin: getSpinPayload(user), user });
    }
    user.balance -= costs.stage_step;
    user.stageStep = Math.max(400, user.stageStep - 50);
    return res.json({ ok: true, user, upgradeCosts: costs, spin: getSpinPayload(user), achievements: getAchievementsPayload(user), rank: computeRank(user.balance) });
  }

  return res.status(400).json({ ok: false, error: "invalid_upgrade" });
});

app.post("/api/games/cards", authMiddleware, (req, res) => {
  const user = req.user;
  if (user.cardsLeft <= 0) return res.status(400).json({ ok: false, error: "no_rounds", games: getGamesPayload(user) });
  const picked = Math.max(0, Math.min(2, Number(req.body?.cardIndex || 0)));
  const pool = [10, 15, 25];
  const revealedCards = [0, 1, 2].map(() => {
    const val = pool[randomInt(0, pool.length - 1)];
    return { symbol: "🃏", shortLabel: `+${val}`, reward: val };
  });
  const chosen = revealedCards[picked];
  user.cardsLeft -= 1;
  user.cardsStreak += 1;
  const streakBonus = user.cardsStreak >= 3 ? 5 : 0;
  const total = chosen.reward + streakBonus;
  user.balance += total;
  res.json({
    ok: true,
    symbol: chosen.symbol,
    revealedCards,
    message: `ربحت +${total} نقطة (سلسلة ${user.cardsStreak}🔥)`,
    user,
    games: getGamesPayload(user),
    rank: computeRank(user.balance)
  });
});

app.post("/api/games/arcade", authMiddleware, (req, res) => {
  const user = req.user;
  if (user.arcadeLeft <= 0) return res.status(400).json({ ok: false, error: "no_rounds", games: getGamesPayload(user) });
  const stars = Math.max(0, Math.min(9, Number(req.body?.stars || 0)));
  const level = Math.max(1, Math.min(3, Number(req.body?.level || 1)));
  const reward = Math.min(25, stars * 2 + level * 2);
  user.arcadeLeft -= 1;
  user.balance += reward;
  res.json({
    ok: true,
    reward,
    message: `⭐ جمعت ${stars} نجوم (+${reward} نقطة)`,
    user,
    games: getGamesPayload(user),
    rank: computeRank(user.balance)
  });
});

app.post("/api/games/grant-ad", authMiddleware, (req, res) => {
  const user = req.user;
  const game = req.body?.game === "arcade" ? "arcade" : "cards";
  if (user.adsToday >= ECONOMY.dailyAdLimit) return res.status(429).json({ ok: false, error: "daily_ad_limit_reached" });
  const check = consumeAdToken(req.body?.adToken, user.user_id, "game_round_" + game);
  if (!check.ok) return res.status(400).json({ ok: false, error: check.error });

  user.adsToday += 1;
  user.totalAdsWatched += 1;
  if (game === "arcade") {
    if (user.arcadeAdLeft <= 0) return res.status(400).json({ ok: false, error: "no_ad_rounds", games: getGamesPayload(user) });
    user.arcadeAdLeft -= 1;
    user.arcadeLeft += 1;
  } else {
    if (user.cardsAdLeft <= 0) return res.status(400).json({ ok: false, error: "no_ad_rounds", games: getGamesPayload(user) });
    user.cardsAdLeft -= 1;
    user.cardsLeft += 1;
  }
  res.json({ ok: true, user, games: getGamesPayload(user) });
});

app.post("/api/referral", authMiddleware, (req, res) => {
  const user = req.user;
  const refId = String(req.body?.referrerId || "").trim();
  if (!refId || refId === user.user_id || user.referredBy) {
    return res.json({ ok: false, user });
  }
  user.referredBy = refId;
  const referrer = usersDb.get(refId);
  if (referrer) {
    referrer.refCount += 1;
    referrer.refEarn += 50;
    referrer.balance += 50;
  }
  res.json({ ok: true, user, rank: computeRank(user.balance) });
});

app.post("/api/withdraw", authMiddleware, (req, res) => {
  const user = req.user;
  if (withdrawLocks.has(user.user_id)) {
    return res.status(429).json({ ok: false, error: "withdraw_in_progress" });
  }
  withdrawLocks.add(user.user_id);

  try {
    const method = req.body?.method === "ccp" ? "ccp" : "binance";
    const wallet = String(req.body?.wallet || "").trim();
    const amount = Math.floor(Number(req.body?.amount || 0));

    if (!wallet || amount < ECONOMY.minWithdrawPoints) {
      return res.status(400).json({ ok: false, error: "invalid_amount", user });
    }
    if (user.totalAdsWatched < ECONOMY.minAdsForWithdraw) {
      return res.status(400).json({ ok: false, error: "ads_requirement_not_met", requiredAds: ECONOMY.minAdsForWithdraw });
    }
    if (user.refCount < ECONOMY.minRefsForWithdraw) {
      return res.status(400).json({ ok: false, error: "refs_requirement_not_met", requiredRefs: ECONOMY.minRefsForWithdraw });
    }
    if (user.balance < amount) {
      return res.status(400).json({ ok: false, error: "insufficient_balance", user });
    }

    user.balance -= amount;
    const status = amount > ECONOMY.autoApproveMaxPoints ? "pending_review" : "pending";
    const withdraw = {
      id: `wd_${Date.now()}_${crypto.randomBytes(3).toString("hex")}`,
      user_id: user.user_id,
      method,
      wallet,
      amount,
      usdt_amount: Number((amount / ECONOMY.pointsPerUsdt).toFixed(3)),
      status,
      created_at: new Date().toISOString()
    };
    withdrawsDb.unshift(withdraw);

    res.json({ ok: true, withdraw, user, rank: computeRank(user.balance) });
  } finally {
    withdrawLocks.delete(user.user_id);
  }
});

app.get("/api/withdraws", authMiddleware, (req, res) => {
  res.json({ ok: true, withdraws: withdrawsDb.filter(w => w.user_id === req.user.user_id).slice(0, 15) });
});

app.get("/api/leaderboard", (req, res) => {
  const leaderboard = [...usersDb.values()]
    .sort((a, b) => b.balance - a.balance)
    .slice(0, 20)
    .map(u => ({ name: u.name, balance: u.balance, rank: computeRank(u.balance).name }));
  res.json({ ok: true, leaderboard });
});

const PORT = Number(process.env.PORT || 3000);
app.listen(PORT, () => console.log(`DiGa Coin server running on :${PORT}`));
