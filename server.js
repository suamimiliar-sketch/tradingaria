// ═══════════════════════════════════════════════════════════
// ARIA — AI Crypto Trading Agent | Backend Server
// Antigravity Build | Version 1.0
// ═══════════════════════════════════════════════════════════
require('dotenv').config({ path: '.env' });
const express = require('express');
const axios = require('axios');
const cors = require('cors');
const crypto = require('crypto');
const path = require('path');
const fs = require('fs');
const { execFileSync } = require('child_process');

// ── SQLite bridge via Python subprocess ─────────────────────
// Python + sqlite3 is guaranteed installed for the ARIA agent,
// so we avoid any npm native-module compilation issues.
const DB_PATH = process.env.DB_PATH || 'aria.db';
const PY_CMD = process.platform === 'win32' ? 'python' : 'python3';

function queryDb(sql, params = []) {
    // Validate DB_PATH is a plain .db file (no path traversal)
    const resolvedDb = path.resolve(DB_PATH);
    if (!resolvedDb.endsWith('.db') && !resolvedDb.endsWith('.sqlite')) {
        return null;
    }
    if (!fs.existsSync(resolvedDb)) return null;
    const script = `
import sys, json, sqlite3
db = sqlite3.connect(${JSON.stringify(resolvedDb)})
db.row_factory = sqlite3.Row
try:
    cur = db.execute(${JSON.stringify(sql)}, ${JSON.stringify(params)})
    rows = [dict(r) for r in cur.fetchall()]
    print(json.dumps(rows))
except sqlite3.OperationalError:
    print("[]")
db.close()
`;
    try {
        const raw = execFileSync(PY_CMD, ['-c', script], {
            timeout: 5000,
            stdio: ['pipe', 'pipe', 'pipe'],  // suppress stderr
        }).toString().trim();
        return JSON.parse(raw);
    } catch (_) {
        return null;
    }
}

// ── Ensure core DB tables exist (so server works before agent first run) ──
function initDbTables() {
    const resolvedDb = path.resolve(DB_PATH);
    const script = `
import sqlite3, os
db_path = ${JSON.stringify(resolvedDb)}
db = sqlite3.connect(db_path)
cur = db.cursor()
cur.execute("""CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pair TEXT, type TEXT, price REAL, qty REAL,
    total_idr REAL, status TEXT, order_id TEXT,
    score REAL, reasoning TEXT, mode TEXT,
    order_kind TEXT, timestamp TEXT
)""")
cols = {row[1] for row in cur.execute("PRAGMA table_info(trades)").fetchall()}
if "order_id" not in cols:
    cur.execute("ALTER TABLE trades ADD COLUMN order_id TEXT")
if "order_kind" not in cols:
    cur.execute("ALTER TABLE trades ADD COLUMN order_kind TEXT")
cur.execute("""CREATE TABLE IF NOT EXISTS signals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT, signal TEXT, score REAL,
    rsi REAL, volume_ratio REAL, reasoning TEXT,
    action TEXT, timestamp TEXT
)""")
cur.execute("""CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT, signal TEXT, score INTEGER, action TEXT,
    reasoning TEXT, signals_fired TEXT, entry_price REAL,
    exit_price REAL, outcome TEXT, pnl_pct REAL,
    timestamp TEXT, closed_at TEXT
)""")
cur.execute("""CREATE TABLE IF NOT EXISTS learning_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT, total_trades INTEGER, wins INTEGER, losses INTEGER,
    win_rate REAL, net_pnl_idr REAL, deployment_ratio REAL,
    api_anomaly_score REAL, tuning_action TEXT,
    report_text TEXT, generated_at TEXT
)""")
cur.execute("""CREATE TABLE IF NOT EXISTS scan_metrics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL, duration_sec REAL,
    coins_scanned INTEGER DEFAULT 0, signals_found INTEGER DEFAULT 0,
    buy_signals INTEGER DEFAULT 0, api_errors INTEGER DEFAULT 0,
    notes TEXT
)""")
cur.execute("""CREATE TABLE IF NOT EXISTS analytics_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    period_days INTEGER, grade TEXT,
    sharpe REAL, sortino REAL, win_rate REAL,
    profit_factor REAL, expectancy REAL, mdd_pct REAL,
    risk_of_ruin REAL, rolling_status TEXT,
    full_json TEXT, generated_at TEXT
)""")
cur.execute("""CREATE TABLE IF NOT EXISTS scale_plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT, tranche INTEGER, idr_amount REAL,
    trigger_price REAL, dip_pct REAL, status TEXT,
    created_at TEXT, score REAL, reasoning TEXT
)""")
cur.execute("""CREATE TABLE IF NOT EXISTS aria_capital (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    capital_idr REAL NOT NULL,
    reason TEXT,
    timestamp TEXT DEFAULT CURRENT_TIMESTAMP
)""")
cur.execute("""CREATE TABLE IF NOT EXISTS profit_daily (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT UNIQUE,
    total_asset_idr REAL,
    capital_idr REAL,
    profit_idr REAL,
    withdrawn_idr REAL DEFAULT 0,
    trades_count INTEGER DEFAULT 0,
    note TEXT,
    timestamp TEXT DEFAULT CURRENT_TIMESTAMP
)""")
db.commit()
db.close()
print("OK")
`;
    try {
        execFileSync(PY_CMD, ['-c', script], {
            timeout: 5000,
            stdio: ['pipe', 'pipe', 'pipe'],
        });
    } catch (_) {
        // Non-fatal: tables will be created when agent runs
    }
}

const app = express();
const PORT = process.env.APP_PORT || 3000;

// ── CORS: allow localhost + configured domain (for VPS deployment) ─
const CUSTOM_DOMAIN = process.env.DASHBOARD_DOMAIN || '';
const ALLOWED_ORIGINS = [
    `http://localhost:${PORT}`,
    `http://127.0.0.1:${PORT}`,
    'http://localhost:3000',
    'http://127.0.0.1:3000',
];
if (CUSTOM_DOMAIN) {
    ALLOWED_ORIGINS.push(`https://${CUSTOM_DOMAIN}`);
    ALLOWED_ORIGINS.push(`http://${CUSTOM_DOMAIN}`);
}
app.use(cors({
    origin: (origin, cb) => {
        // Allow all origins for private dashboard (VPS access from any IP)
        // v2.5: relaxed from whitelist to open — dashboard is not public-facing
        return cb(null, true);
    },
    methods: ['GET', 'POST'],
    optionsSuccessStatus: 200,
}));
app.use(express.json());

// Block direct access to sensitive files in the project directory
const BLOCKED_EXTENSIONS = ['.db', '.sqlite', '.env', '.log', '.key'];
app.use((req, res, next) => {
    const ext = path.extname(req.path).toLowerCase();
    if (BLOCKED_EXTENSIONS.includes(ext) || req.path.startsWith('/.env')) {
        return res.status(403).json({ error: 'Forbidden' });
    }
    next();
});

app.use(express.static(__dirname)); // serve index.html + aria-data.js

// ── Helper: simple in-memory cache ──────────────────────────
const cache = {};
function cached(key, ttlMs, fn) {
    const now = Date.now();
    if (cache[key] && now - cache[key].ts < ttlMs) return Promise.resolve(cache[key].data);
    return fn().then(d => { cache[key] = { data: d, ts: now }; return d; });
}

// ─────────────────────────────────────────────────────────────
// 1. FEAR & GREED INDEX (alternative.me — no key needed)
// ─────────────────────────────────────────────────────────────
app.get('/api/feargreed', async (req, res) => {
    try {
        const data = await cached('feargreed', 10 * 60000, () =>
            axios.get('https://api.alternative.me/fng/?limit=1').then(r => r.data.data[0])
        );
        res.json({ value: parseInt(data.value), label: data.value_classification });
    } catch (e) {
        res.status(500).json({ error: e.message, value: 50, label: 'Neutral' });
    }
});

// ─────────────────────────────────────────────────────────────
// 2. MARKET OVERVIEW (Binance-derived — free, no key)
// ─────────────────────────────────────────────────────────────
app.get('/api/market', async (req, res) => {
    try {
        const tickers = await cached('binance_tickers', 60000, () =>
            axios.get('https://api.binance.com/api/v3/ticker/24hr', { timeout: 10000 }).then(r => {
                const map = {};
                r.data.forEach(t => { map[t.symbol] = t; });
                return map;
            })
        ).catch(() => null);

        if (!tickers) {
            // Fallback: return minimal data from Indodax
            return res.json({
                total_market_cap_usd: 0,
                btc_dominance: '0',
                market_cap_change_24h: '0',
                active_cryptocurrencies: 0,
                source: 'unavailable',
            });
        }
        const btc = tickers['BTCUSDT'] || {};
        const btcChange = parseFloat(btc.priceChangePercent || 0).toFixed(2);
        res.json({
            total_market_cap_usd: 0,
            btc_dominance: '0',
            market_cap_change_24h: btcChange,
            active_cryptocurrencies: 0,
            source: 'binance',
        });
    } catch (e) {
        res.status(500).json({ error: e.message });
    }
});

// ─────────────────────────────────────────────────────────────
// 3. COIN PRICES (Binance + Indodax USDT/IDR — free, no key)
// ─────────────────────────────────────────────────────────────
const BINANCE_TO_CG = {
    BTCUSDT: 'bitcoin', ETHUSDT: 'ethereum', BNBUSDT: 'binancecoin',
    SOLUSDT: 'solana', XRPUSDT: 'ripple', DOGEUSDT: 'dogecoin',
    SHIBUSDT: 'shiba-inu', MATICUSDT: 'matic-network', AVAXUSDT: 'avalanche-2',
    PEPEUSDT: 'pepe',
};

async function getUsdtIdrRate() {
    return cached('usdt_idr', 5 * 60000, () =>
        axios.get('https://indodax.com/api/ticker/usdtidr', { timeout: 5000 })
            .then(r => parseFloat(r.data.ticker?.last || 16000))
    ).catch(() => 16000);
}

app.get('/api/prices', async (req, res) => {
    try {
        const usdtIdr = await getUsdtIdrRate();
        const tickers = await cached('binance_tickers', 60000, () =>
            axios.get('https://api.binance.com/api/v3/ticker/24hr', { timeout: 10000 }).then(r => {
                const map = {};
                r.data.forEach(t => { map[t.symbol] = t; });
                return map;
            })
        ).catch(() => null);

        // If Binance is blocked, fallback to Indodax
        if (!tickers) {
            const indodaxPairs = ['btcidr','ethidr','bnbidr','solidr','xrpidr','dogeidr','shibidr'];
            const cgMap = { btcidr: 'bitcoin', ethidr: 'ethereum', bnbidr: 'binancecoin', solidr: 'solana', xrpidr: 'ripple', dogeidr: 'dogecoin', shibidr: 'shiba-inu' };
            const result = {};
            for (const pair of indodaxPairs) {
                try {
                    const r = await axios.get(`https://indodax.com/api/ticker/${pair}`, { timeout: 5000 });
                    const t = r.data.ticker;
                    if (!t) continue;
                    const idr = parseFloat(t.last || 0);
                    const usd = usdtIdr > 0 ? idr / usdtIdr : 0;
                    const high = parseFloat(t.high || idr);
                    const low = parseFloat(t.low || idr);
                    const mid = (high + low) / 2;
                    const change = mid > 0 ? ((idr - mid) / mid * 100) : 0;
                    const cgId = cgMap[pair];
                    if (cgId) {
                        result[cgId] = { idr, usd, idr_24h_change: change, usd_24h_change: change, idr_24h_vol: parseFloat(t.vol_idr || 0) };
                    }
                } catch (_) {}
            }
            return res.json(result);
        }

        // Binance path: convert to CoinGecko-compatible format for dashboard
        const result = {};
        for (const [bnc, cgId] of Object.entries(BINANCE_TO_CG)) {
            const t = tickers[bnc];
            if (!t) continue;
            const usd = parseFloat(t.lastPrice || 0);
            const idr = usd * usdtIdr;
            const changePct = parseFloat(t.priceChangePercent || 0);
            const volUsd = parseFloat(t.quoteVolume || 0);
            result[cgId] = {
                idr, usd,
                idr_24h_change: changePct,
                usd_24h_change: changePct,
                usd_24h_vol: volUsd,
                idr_24h_vol: volUsd * usdtIdr,
                usd_market_cap: 0,
            };
        }
        res.json(result);
    } catch (e) {
        res.status(500).json({ error: e.message });
    }
});

// ─────────────────────────────────────────────────────────────
// 4. TRENDING COINS (Binance top gainers — free, no key)
// ─────────────────────────────────────────────────────────────
const KNOWN_COINS = new Set(['BTC','ETH','SOL','BNB','XRP','DOGE','SHIB','AVAX','MATIC','PEPE',
    'ADA','DOT','LINK','UNI','ATOM','LTC','FIL','APT','ARB','OP','NEAR','TRX','AAVE','INJ','SEI','SUI']);

app.get('/api/trending', async (req, res) => {
    try {
        const tickers = await cached('binance_tickers', 60000, () =>
            axios.get('https://api.binance.com/api/v3/ticker/24hr', { timeout: 10000 }).then(r => {
                const map = {};
                r.data.forEach(t => { map[t.symbol] = t; });
                return map;
            })
        ).catch(() => null);

        if (!tickers) {
            return res.json([]);  // Binance blocked — return empty
        }
        const candidates = [];
        for (const [sym, t] of Object.entries(tickers)) {
            if (!sym.endsWith('USDT')) continue;
            const coin = sym.replace('USDT', '');
            if (!KNOWN_COINS.has(coin)) continue;
            const vol = parseFloat(t.quoteVolume || 0);
            if (vol < 1000000) continue;
            candidates.push({
                item: { id: coin.toLowerCase(), name: coin, symbol: coin, market_cap_rank: null, price_btc: 0 },
                symbol: coin,
                change_24h: parseFloat(t.priceChangePercent || 0),
                volume_usd: vol,
            });
        }
        candidates.sort((a, b) => b.change_24h - a.change_24h);
        res.json(candidates.slice(0, 10));
    } catch (e) {
        res.status(500).json({ error: e.message });
    }
});

// ─────────────────────────────────────────────────────────────
// 5. INDODAX — Public Ticker (no auth)
// ─────────────────────────────────────────────────────────────
app.get('/api/ticker/:pair', async (req, res) => {
    try {
        const pair = req.params.pair.toLowerCase();
        const data = await cached('ticker_' + pair, 30000, () =>
            axios.get(`https://indodax.com/api/ticker/${pair}`).then(r => r.data.ticker)
        );
        res.json(data);
    } catch (e) {
        res.status(500).json({ error: e.message });
    }
});

// ─────────────────────────────────────────────────────────────
// 6. DEX SCREENER — Trending / New tokens
// ─────────────────────────────────────────────────────────────
app.get('/api/dex/trending', async (req, res) => {
    try {
        const data = await cached('dex_trending', 2 * 60000, () =>
            axios.get('https://api.dexscreener.com/token-profiles/latest/v1').then(r => r.data)
        );
        const profiles = Array.isArray(data) ? data : (data.profiles || data.data || []);
        res.json(profiles.slice(0, 15).map(t => ({
            symbol: t.symbol || t.tokenAddress?.slice(0, 8) || '?',
            name: t.name || t.description || '—',
            chainId: t.chainId,
            address: t.tokenAddress || t.address,
            url: t.url
        })));
    } catch (e) {
        res.status(500).json({ error: e.message });
    }
});

app.get('/api/dex/search', async (req, res) => {
    try {
        const q = req.query.q || 'bonk';
        const data = await cached('dex_search_' + q, 60000, () =>
            axios.get('https://api.dexscreener.com/latest/dex/search', { params: { q } }).then(r => r.data)
        );
        const pairs = (data.pairs || []).slice(0, 8).map(p => ({
            baseToken: p.baseToken?.symbol,
            quoteToken: p.quoteToken?.symbol,
            priceUsd: p.priceUsd,
            priceChange: p.priceChange,
            volume24h: p.volume?.h24,
            liquidity: p.liquidity?.usd,
            fdv: p.fdv,
            dexId: p.dexId,
            chainId: p.chainId,
        }));
        res.json(pairs);
    } catch (e) {
        res.status(500).json({ error: e.message });
    }
});

// ─────────────────────────────────────────────────────────────
// 7. INDODAX — Private API (Account Balance) — needs API key
// ─────────────────────────────────────────────────────────────
app.get('/api/account', async (req, res) => {
    const key = process.env.INDODAX_API_KEY;
    const secret = process.env.INDODAX_SECRET_KEY;
    if (!key || !secret || key.includes('your_')) {
        return res.json({ status: 'no_key', message: 'Isi INDODAX_API_KEY dan INDODAX_SECRET_KEY di file .env', balances: {} });
    }
    try {
        const nonce = Date.now().toString();
        const body = new URLSearchParams({ method: 'getInfo', nonce });
        const sign = crypto.createHmac('sha512', secret).update(body.toString()).digest('hex');
        const result = await axios.post('https://indodax.com/tapi', body.toString(), {
            headers: { Key: key, Sign: sign, 'Content-Type': 'application/x-www-form-urlencoded' }
        });
        const info = result.data;
        if (info.success !== 1) return res.status(400).json({ error: info.error || 'API Error' });
        // Merge balance + balance_hold for total portfolio value
        const bal = info.return.balance || {};
        const hold = info.return.balance_hold || {};
        const merged = {};
        const allKeys = new Set([...Object.keys(bal), ...Object.keys(hold)]);
        for (const k of allKeys) {
            const total = parseFloat(bal[k] || 0) + parseFloat(hold[k] || 0);
            if (total > 0) merged[k] = String(total);
        }
        res.json({ status: 'ok', balances: merged, open_orders: info.return.open_orders });
    } catch (e) {
        res.status(500).json({ error: e.message });
    }
});

// ─────────────────────────────────────────────────────────────
// 8a. DYNAMIC CAPITAL — Track capital after withdrawals
// ─────────────────────────────────────────────────────────────
app.get('/api/capital', (req, res) => {
    try {
        const rows = queryDb('SELECT capital_idr, reason, timestamp FROM aria_capital ORDER BY id DESC LIMIT 1');
        if (rows && rows.length > 0) {
            return res.json({
                capital_idr: rows[0].capital_idr,
                reason: rows[0].reason,
                updated_at: rows[0].timestamp,
                source: 'db',
            });
        }
        // Fallback to env var
        const envCapital = parseFloat(process.env.TOTAL_CAPITAL_IDR || '650000');
        res.json({ capital_idr: envCapital, reason: 'initial', updated_at: null, source: 'env' });
    } catch (e) {
        res.status(500).json({ error: e.message });
    }
});

app.post('/api/capital', (req, res) => {
    try {
        const { capital_idr, reason } = req.body;
        if (!capital_idr || capital_idr <= 0) return res.status(400).json({ error: 'Invalid capital' });
        queryDb('INSERT INTO aria_capital (capital_idr, reason) VALUES (?, ?)', [capital_idr, reason || 'manual']);
        res.json({ ok: true, capital_idr, reason });
    } catch (e) {
        res.status(500).json({ error: e.message });
    }
});

// ─────────────────────────────────────────────────────────────
// 8b. PROFIT REPORT — Daily profit history
// ─────────────────────────────────────────────────────────────
app.get('/api/profit-report', (req, res) => {
    try {
        const limit = parseInt(req.query.limit || '30');
        const rows = queryDb(
            'SELECT date, total_asset_idr, capital_idr, profit_idr, withdrawn_idr, trades_count, note FROM profit_daily ORDER BY date DESC LIMIT ?',
            [limit]
        );
        // Also get current capital
        const currentCapital = rows && rows.length > 0 && rows[0].capital_idr
            ? rows[0].capital_idr
            : (
                (queryDb('SELECT capital_idr FROM aria_capital ORDER BY id DESC LIMIT 1') || [])[0]?.capital_idr
                || parseFloat(process.env.TOTAL_CAPITAL_IDR || '650000')
            );

        // Calculate totals
        let totalProfit = 0;
        let totalWithdrawn = 0;
        let totalTrades = 0;
        (rows || []).forEach(r => {
            totalProfit += r.profit_idr || 0;
            totalWithdrawn += r.withdrawn_idr || 0;
            totalTrades += r.trades_count || 0;
        });

        res.json({
            current_capital: currentCapital,
            total_profit: totalProfit,
            total_withdrawn: totalWithdrawn,
            total_trades: totalTrades,
            days: rows || [],
        });
    } catch (e) {
        res.status(500).json({ error: e.message });
    }
});

// ─────────────────────────────────────────────────────────────
// 8c. INDODAX PRICES — Fetch prices for all held coins
// ─────────────────────────────────────────────────────────────
app.get('/api/indodax-prices', async (req, res) => {
    try {
        // Fetch ALL Indodax tickers at once (summaries endpoint)
        const data = await cached('indodax_summaries', 30000, () =>
            axios.get('https://indodax.com/api/summaries', { timeout: 10000 })
                .then(r => r.data.tickers || {})
        ).catch(() => null);

        if (!data) return res.json({});

        // Convert to {ticker: {last, high, low, vol_idr, buy, sell}} format
        const prices = {};
        for (const [pair, info] of Object.entries(data)) {
            // pair format: "btc_idr", "eth_idr", etc.
            const ticker = pair.replace('_idr', '');
            if (ticker === pair) continue; // skip non-IDR pairs
            prices[ticker] = {
                last: parseFloat(info.last || 0),
                high: parseFloat(info.high || 0),
                low: parseFloat(info.low || 0),
                vol_idr: parseFloat(info.vol_idr || 0),
                buy: parseFloat(info.buy || 0),
                sell: parseFloat(info.sell || 0),
                change_pct: info.price_24h ? ((parseFloat(info.last) - parseFloat(info.price_24h)) / parseFloat(info.price_24h) * 100) : 0,
            };
        }
        res.json(prices);
    } catch (e) {
        res.status(500).json({ error: e.message });
    }
});

// ─────────────────────────────────────────────────────────────
// 8. API HEALTH CHECK — Test all connections
// ─────────────────────────────────────────────────────────────
app.get('/api/health', async (req, res) => {
    const results = {};

    // Binance (prices, volume, trending)
    try {
        await axios.get('https://api.binance.com/api/v3/ping', { timeout: 5000 });
        results.binance = { ok: true };
    } catch { results.binance = { ok: false, error: 'Blocked — use VPN or Indodax fallback active' }; }

    // DEX Screener
    try {
        await axios.get('https://api.dexscreener.com/latest/dex/search?q=btc', { timeout: 5000 });
        results.dexscreener = { ok: true };
    } catch { results.dexscreener = { ok: false }; }

    // Fear & Greed
    try {
        await axios.get('https://api.alternative.me/fng/?limit=1', { timeout: 5000 });
        results.feargreed = { ok: true };
    } catch { results.feargreed = { ok: false }; }

    // Indodax public
    try {
        await axios.get('https://indodax.com/api/server_time', { timeout: 5000 });
        results.indodax_public = { ok: true };
    } catch { results.indodax_public = { ok: false }; }

    // Indodax private
    const hasIndodaxKey = !!(process.env.INDODAX_API_KEY && !process.env.INDODAX_API_KEY.includes('your_'));
    results.indodax_private = { ok: hasIndodaxKey, note: hasIndodaxKey ? 'API key configured' : 'API key not set in .env' };

    // Telegram
    const tgToken = process.env.TELEGRAM_BOT_TOKEN;
    if (tgToken && !tgToken.includes('your_')) {
        try {
            const r = await axios.get(`https://api.telegram.org/bot${tgToken}/getMe`, { timeout: 5000 });
            results.telegram = { ok: true, botName: r.data.result.username };
        } catch { results.telegram = { ok: false, error: 'Invalid token' }; }
    } else {
        results.telegram = { ok: false, note: 'Token not set in .env' };
    }

    // Claude AI key presence
    const hasClaudeKey = !!(process.env.ANTHROPIC_API_KEY && !process.env.ANTHROPIC_API_KEY.includes('your_'));
    results.claude = { ok: hasClaudeKey, note: hasClaudeKey ? 'API key configured' : 'Key not set in .env' };

    // Database (SQLite — always local)
    results.database = { ok: true, note: 'SQLite local (file-based, always available)' };

    res.json(results);
});

app.get('/api/session-status', (req, res) => {
    const date = String(req.query.date || new Date().toLocaleDateString('en-CA', { timeZone: 'Asia/Jakarta' }));
    const cutoff = String(req.query.cutoff || '15:30:00');
    const cutoffHour = parseInt(cutoff.slice(0, 2), 10) || 15;
    const cutoffMinute = parseInt(cutoff.slice(3, 5), 10) || 30;
    const nowWib = new Date(new Date().toLocaleString('en-US', { timeZone: 'Asia/Jakarta' }));
    const cutoffPassed =
        date < nowWib.toLocaleDateString('en-CA') ||
        (date === nowWib.toLocaleDateString('en-CA') &&
            (nowWib.getHours() > cutoffHour || (nowWib.getHours() === cutoffHour && nowWib.getMinutes() >= cutoffMinute)));

    const dayRows = queryDb(
        "SELECT COUNT(*) AS scan_count_day, MIN(timestamp) AS first_scan, MAX(timestamp) AS last_scan FROM scan_metrics WHERE date(datetime(timestamp, '+7 hours')) = ?",
        [date]
    ) || [];
    const cutoffRows = queryDb(
        "SELECT COUNT(*) AS scan_count_before_cutoff, MIN(timestamp) AS first_before_cutoff, MAX(timestamp) AS last_before_cutoff FROM scan_metrics WHERE date(datetime(timestamp, '+7 hours')) = ? AND time(datetime(timestamp, '+7 hours')) <= ?",
        [date, cutoff]
    ) || [];

    const total = dayRows[0] || {};
    const beforeCutoff = cutoffRows[0] || {};
    const scanCountDay = Number(total.scan_count_day || 0);
    const scanCountBeforeCutoff = Number(beforeCutoff.scan_count_before_cutoff || 0);

    let status = 'ACTIVE';
    let note = 'Session has scan activity before cutoff.';
    if (scanCountBeforeCutoff <= 0) {
        if (cutoffPassed) {
            status = 'NO_ACTIVE_SESSION';
            note = scanCountDay > 0
                ? `No scan before ${cutoff.slice(0, 5)} WIB; first scan started later.`
                : `No scan_metrics recorded before ${cutoff.slice(0, 5)} WIB.`;
        } else {
            status = 'AWAITING_CUTOFF';
            note = `Cutoff ${cutoff.slice(0, 5)} WIB not reached yet.`;
        }
    }

    res.json({
        date,
        cutoff_wib: cutoff.slice(0, 5),
        cutoff_passed: cutoffPassed,
        status,
        note,
        scan_count_day: scanCountDay,
        scan_count_before_cutoff: scanCountBeforeCutoff,
        first_scan: total.first_scan || null,
        last_scan: total.last_scan || null,
        first_scan_before_cutoff: beforeCutoff.first_before_cutoff || null,
        last_scan_before_cutoff: beforeCutoff.last_before_cutoff || null,
    });
});

// ─────────────────────────────────────────────────────────────
// 9. COMBINED DASHBOARD DATA — Binance + Indodax (no paid APIs)
// ─────────────────────────────────────────────────────────────
app.get('/api/dashboard', async (req, res) => {
    const usdtIdr = await getUsdtIdrRate();

    // Try Binance first, fallback to Indodax
    let tickers = await cached('binance_tickers', 60000, () =>
        axios.get('https://api.binance.com/api/v3/ticker/24hr', { timeout: 10000 }).then(r => {
            const map = {};
            r.data.forEach(t => { map[t.symbol] = t; });
            return map;
        })
    ).catch(() => null);

    // Build prices (Binance or Indodax fallback)
    let pricesData = null;
    if (tickers) {
        pricesData = {};
        for (const [bnc, cgId] of Object.entries(BINANCE_TO_CG)) {
            const t = tickers[bnc];
            if (!t) continue;
            const usd = parseFloat(t.lastPrice || 0);
            const changePct = parseFloat(t.priceChangePercent || 0);
            pricesData[cgId] = {
                idr: usd * usdtIdr, usd,
                idr_24h_change: changePct, usd_24h_change: changePct,
                usd_24h_vol: parseFloat(t.quoteVolume || 0),
            };
        }
    } else {
        // Indodax fallback
        pricesData = {};
        const cgMap = { btcidr: 'bitcoin', ethidr: 'ethereum', bnbidr: 'binancecoin', solidr: 'solana', xrpidr: 'ripple', dogeidr: 'dogecoin', shibidr: 'shiba-inu' };
        for (const pair of ['btcidr','ethidr','bnbidr','solidr','xrpidr','dogeidr','shibidr']) {
            try {
                const r = await axios.get(`https://indodax.com/api/ticker/${pair}`, { timeout: 5000 });
                const t = r.data.ticker;
                if (!t) continue;
                const idr = parseFloat(t.last || 0);
                const high = parseFloat(t.high || idr);
                const low = parseFloat(t.low || idr);
                const mid = (high + low) / 2;
                const change = mid > 0 ? ((idr - mid) / mid * 100) : 0;
                if (cgMap[pair]) {
                    pricesData[cgMap[pair]] = { idr, usd: usdtIdr > 0 ? idr / usdtIdr : 0, idr_24h_change: change, usd_24h_change: change };
                }
            } catch (_) {}
        }
    }

    // Market overview
    const btcTicker = tickers ? tickers['BTCUSDT'] : null;
    const marketData = btcTicker ? {
        total_market_cap: { usd: 0 },
        market_cap_percentage: { btc: 0 },
        market_cap_change_percentage_24h_usd: parseFloat(btcTicker.priceChangePercent || 0),
    } : null;

    // Fear & Greed
    const feargreed = await cached('feargreed', 10 * 60000, () =>
        axios.get('https://api.alternative.me/fng/?limit=1').then(r => r.data.data[0])
    ).catch(() => null);

    // Trending (top gainers from Binance or empty)
    let trendingData = null;
    if (tickers) {
        const cands = [];
        for (const [sym, t] of Object.entries(tickers)) {
            if (!sym.endsWith('USDT')) continue;
            const coin = sym.replace('USDT', '');
            if (!KNOWN_COINS.has(coin)) continue;
            const vol = parseFloat(t.quoteVolume || 0);
            if (vol < 1000000) continue;
            cands.push({ item: { symbol: coin, market_cap_rank: null }, change: parseFloat(t.priceChangePercent || 0) });
        }
        cands.sort((a, b) => b.change - a.change);
        trendingData = cands.slice(0, 5);
    }

    res.json({
        market: marketData,
        prices: pricesData,
        feargreed,
        trending: trendingData,
        timestamp: new Date().toISOString(),
        source: tickers ? 'binance' : 'indodax_fallback',
    });
});

// ─────────────────────────────────────────────────────────────
// 10. INDODAX — Order Book
// ─────────────────────────────────────────────────────────────
app.get('/api/orderbook/:pair', async (req, res) => {
    try {
        const pair = req.params.pair.toLowerCase();
        const data = await axios.get(`https://indodax.com/api/depth/${pair}`).then(r => r.data);
        res.json({ buy: data.buy?.slice(0, 10), sell: data.sell?.slice(0, 10) });
    } catch (e) {
        res.status(500).json({ error: e.message });
    }
});

// ─────────────────────────────────────────────────────────────
// ─────────────────────────────────────────────────────────────
// 11. REAL TRADE HISTORY — from Indodax TAPI (matches app)
// ─────────────────────────────────────────────────────────────
// Helper: call Indodax TAPI from server.js
let _tapiNonce = Date.now();
async function callTAPI(method, params = {}) {
    const key = process.env.INDODAX_API_KEY;
    const secret = process.env.INDODAX_SECRET_KEY;
    if (!key || !secret || key.includes('your_')) return null;
    _tapiNonce = Math.max(_tapiNonce + 1, Date.now());
    const body = new URLSearchParams({ method, nonce: String(_tapiNonce), ...params });
    const sign = crypto.createHmac('sha512', secret).update(body.toString()).digest('hex');
    const result = await axios.post('https://indodax.com/tapi', body.toString(), {
        headers: { Key: key, Sign: sign, 'Content-Type': 'application/x-www-form-urlencoded' },
        timeout: 10000,
    });
    if (result.data && result.data.success === 1) return result.data.return;
    return null;
}

// Small delay helper for rate-limited APIs
const sleep = (ms) => new Promise(r => setTimeout(r, ms));

// Background: fetch all trade history + open orders, cache for 60s
let _tradeCache = { data: null, ts: 0 };
const TRADE_CACHE_TTL = 60000; // 60s cache

function getRecentDbTrades(limit = 50) {
    return queryDb(
        'SELECT id, pair, type, price, qty, total_idr, status, order_id, score, reasoning, mode, order_kind, timestamp FROM trades ORDER BY id DESC LIMIT ?',
        [limit]
    ) || [];
}

function mergeTradeViews(exchangeTrades = [], dbTrades = []) {
    const seen = new Set();
    const merged = [];
    const push = (trade, source) => {
        const key = [
            trade.order_id || '',
            trade.id || '',
            trade.pair || '',
            trade.type || '',
            trade.timestamp || '',
            trade.total_idr || '',
        ].join('|');
        if (seen.has(key)) return;
        seen.add(key);
        merged.push({ ...trade, source: trade.source || source });
    };
    exchangeTrades.forEach(t => push(t, 'exchange'));
    dbTrades.forEach(t => push(t, 'db'));
    return merged.sort((a, b) => (b.timestamp || '').localeCompare(a.timestamp || ''));
}

async function fetchAllTradesFromIndodax() {
    // Core pairs always checked
    const corePairs = ['btc_idr','eth_idr','sol_idr','doge_idr','trx_idr',
                       'moodeng_idr','shib_idr','bnb_idr','xrp_idr','avax_idr',
                       'pippin_idr','iotx_idr','pepe_idr','hype_idr','pengu_idr'];

    // Dynamically add pairs from DB trades table (catches SNX, new coins, etc.)
    const extraPairs = new Set();
    try {
        const dbPath = path.join(__dirname, 'aria.db');
        if (fs.existsSync(dbPath)) {
            const { execSync } = require('child_process');
            const dbPathPy = dbPath.replace(/\\/g, '/');
            const out = execSync(
                `${PY_CMD} -c "import sqlite3,json; c=sqlite3.connect('${dbPathPy}'); r=c.execute(\\"SELECT DISTINCT pair FROM trades WHERE pair IS NOT NULL AND pair != ''\\").fetchall(); print(json.dumps([x[0] for x in r])); c.close()"`,
                { timeout: 5000, encoding: 'utf-8' }
            ).trim();
            const dbPairs = JSON.parse(out);
            dbPairs.forEach(p => {
                // DB stores as "SNX_IDR" or "SNXIDR" → normalize to "snx_idr"
                let norm = (p || '').toLowerCase().replace(/\s/g, '');
                if (!norm.includes('_')) norm = norm.replace('idr', '_idr');
                if (norm && norm.endsWith('_idr')) extraPairs.add(norm);
            });
        }
    } catch (e) { console.log('  ⚠️ DB pair discovery:', e.message); }

    // Merge: core + DB-discovered (deduplicated)
    const pairSet = new Set(corePairs);
    extraPairs.forEach(p => pairSet.add(p));
    const pairs = [...pairSet];
    if (pairs.length > corePairs.length) {
        console.log(`  📊 Trading pairs: ${corePairs.length} core + ${pairs.length - corePairs.length} from DB = ${pairs.length} total`);
    }

    const allTrades = [];
    let pairOk = 0, pairFail = 0;

    // Serial calls with 300ms delay to avoid 429 rate limit
    for (const pair of pairs) {
        try {
            const data = await callTAPI('tradeHistory', { pair, count: '10', order: 'desc' });
            if (data && data.trades) {
                pairOk++;
                const rawTrades = data.trades;
                const trades = Array.isArray(rawTrades) ? rawTrades : Object.values(rawTrades);
                trades.forEach(t => {
                    const currency = (t.currency || '').toLowerCase();
                    const coin = currency.toUpperCase();
                    const qty = parseFloat(t[currency] || 0);
                    const price = parseFloat(t.price || 0);
                    if (qty <= 0 && price <= 0) return;
                    allTrades.push({
                        id: t.trade_id || t.order_id,
                        pair: coin + 'IDR',
                        type: (t.type || 'buy').toUpperCase(),
                        price, qty,
                        total_idr: Math.round(qty * price),
                        fee: parseFloat(t.fee || 0),
                        status: 'FILLED',
                        mode: 'LIVE',
                        order_kind: t.client_order_id ? 'ARIA' : 'MANUAL',
                        timestamp: t.trade_time ? new Date(parseInt(t.trade_time) * 1000).toISOString() : '',
                    });
                });
            } else { pairOk++; }
        } catch (_) { pairFail++; }
        await sleep(300); // Rate limit: ~3 calls/sec
    }

    // Fetch open orders
    const openOrders = [];
    try {
        const openData = await callTAPI('openOrders');
        if (openData && openData.orders && typeof openData.orders === 'object') {
            for (const [pairKey, pairOrders] of Object.entries(openData.orders)) {
                const coin = pairKey.replace('_idr', '').toUpperCase();
                const arr = Array.isArray(pairOrders) ? pairOrders : Object.values(pairOrders);
                arr.forEach(o => {
                    openOrders.push({
                        id: 'open_' + o.order_id,
                        order_id: o.order_id,
                        pair: coin + 'IDR',
                        type: (o.type || '').toUpperCase(),
                        price: parseFloat(o.price || 0),
                        qty: 0,
                        total_idr: parseFloat(o.order_idr || o.remain_idr || 0),
                        remain_idr: parseFloat(o.remain_idr || 0),
                        status: 'OPEN',
                        mode: 'LIVE',
                        order_kind: 'LIMIT',
                        timestamp: o.submit_time ? new Date(parseInt(o.submit_time) * 1000).toISOString() : '',
                    });
                });
            }
        }
    } catch (_) {}

    const all = [...allTrades, ...openOrders]
        .sort((a, b) => (b.timestamp || '').localeCompare(a.timestamp || ''));

    return { trades: all, open_orders: openOrders.length, count: all.length };
}

// Mutex: only one fetch at a time
let _fetchInProgress = null;

app.get('/api/db/trades', async (req, res) => {
    try {
        const now = Date.now();
        if (_tradeCache.data && now - _tradeCache.ts < TRADE_CACHE_TTL) {
            return res.json(_tradeCache.data);
        }
        // If another request is already fetching, wait for it
        if (_fetchInProgress) {
            const result = await _fetchInProgress;
            return res.json(result);
        }
        // Start fetch and store the promise
        _fetchInProgress = fetchAllTradesFromIndodax();
        const result = await _fetchInProgress;
        _fetchInProgress = null;
        const dbTrades = getRecentDbTrades(50);
        const mergedTrades = mergeTradeViews(result.trades || [], dbTrades);
        const mergedResult = {
            ...result,
            trades: mergedTrades,
            count: mergedTrades.length,
            db_count: dbTrades.length,
        };
        if (mergedResult.count > 0) {
            _tradeCache = { data: mergedResult, ts: now };
        }
        res.json(mergedResult);
    } catch (e) {
        _fetchInProgress = null;
        const dbTrades = getRecentDbTrades(50);
        res.json({ trades: dbTrades, count: dbTrades.length, note: 'Fallback to DB: ' + e.message });
    }
});

// ─────────────────────────────────────────────────────────────
// 11b. Open Orders (live from Indodax)
// ─────────────────────────────────────────────────────────────
app.get('/api/db/open_orders', async (req, res) => {
    try {
        const data = await callTAPI('openOrders');
        if (!data || !data.orders) return res.json({ orders: [] });
        // Flatten nested { "trx_idr": [...], "eth_idr": [...] } into flat array
        const flat = [];
        for (const [pairKey, pairOrders] of Object.entries(data.orders)) {
            const arr = Array.isArray(pairOrders) ? pairOrders : Object.values(pairOrders);
            arr.forEach(o => flat.push({ ...o, pair: pairKey }));
        }
        res.json({ orders: flat, count: flat.length });
    } catch (e) {
        res.json({ orders: [], error: e.message });
    }
});

// ─────────────────────────────────────────────────────────────
// 11c. ARIA DB — DCA History
// ─────────────────────────────────────────────────────────────
app.get('/api/db/dca_history', (req, res) => {
    const limit = parseInt(req.query.limit) || 30;
    const rows = queryDb(
        'SELECT id, symbol, amount_idr, price, qty, fg_label, fg_mult, mode, timestamp FROM dca_history ORDER BY id DESC LIMIT ?',
        [limit]
    );
    if (rows === null) return res.json({ dca: [], note: 'aria.db not found' });
    res.json({ dca: rows, count: rows.length });
});

// ─────────────────────────────────────────────────────────────
// 11c. ARIA DB — Decisions History
// ─────────────────────────────────────────────────────────────
app.get('/api/db/decisions', (req, res) => {
    const limit = parseInt(req.query.limit) || 30;
    const rows = queryDb(
        'SELECT * FROM decisions ORDER BY rowid DESC LIMIT ?',
        [limit]
    );
    if (rows === null) return res.json({ decisions: [], note: 'aria.db not found' });
    res.json({ decisions: rows, count: rows.length });
});

// ─────────────────────────────────────────────────────────────
// 12. ARIA DB — Open Positions / Paper Balance
// ─────────────────────────────────────────────────────────────
app.get('/api/db/positions', (req, res) => {
    const rows = queryDb('SELECT key, value FROM paper_balance WHERE value > 0');
    if (rows === null) return res.json({ balances: {}, note: 'aria.db not found' });
    const balances = {};
    rows.forEach(r => { balances[r.key] = r.value; });
    res.json({ balances, source: 'paper_balance' });
});

// ─────────────────────────────────────────────────────────────
// 13. ARIA DB — Signal History
// ─────────────────────────────────────────────────────────────
app.get('/api/db/signals', (req, res) => {
    const limit = parseInt(req.query.limit) || 30;
    const rows = queryDb(
        'SELECT id, symbol, signal, score, rsi, volume_ratio, reasoning, action, timestamp FROM signals ORDER BY id DESC LIMIT ?',
        [limit]
    );
    if (rows === null) return res.json({ signals: [], note: 'aria.db not found' });
    res.json({ signals: rows, count: rows.length });
});

// ─────────────────────────────────────────────────────────────
// 14. ARIA DB — Latest Analytics Report
// ─────────────────────────────────────────────────────────────
app.get('/api/db/analytics', (req, res) => {
    const rows = queryDb(
        'SELECT period_days, grade, sharpe, sortino, win_rate, profit_factor, expectancy, mdd_pct, risk_of_ruin, rolling_status, generated_at FROM analytics_reports ORDER BY id DESC LIMIT 1'
    );
    if (rows === null) return res.json({ analytics: null, note: 'aria.db not found' });
    res.json({ analytics: rows[0] || null });
});

// ─────────────────────────────────────────────────────────────
// 15. ARIA DB — Pending Scale-In Tranches
// ─────────────────────────────────────────────────────────────
app.get('/api/db/scaleplans', (req, res) => {
    const rows = queryDb(
        "SELECT id, symbol, tranche, idr_amount, trigger_price, dip_pct, status, created_at FROM scale_plans WHERE status = 'PENDING' ORDER BY symbol, tranche"
    );
    if (rows === null) return res.json({ plans: [], note: 'aria.db not found' });
    res.json({ plans: rows, count: rows.length });
});

// ─────────────────────────────────────────────────────────────
// 16. SETTINGS — Read/Write .env toggles from dashboard
// ─────────────────────────────────────────────────────────────
const ENV_PATH = path.join(__dirname, '.env');

// Allowed settings keys that the dashboard can modify
const ALLOWED_SETTINGS = new Set([
    'PAPER_TRADING', 'AUTO_TRADE_ENABLED', 'TOTAL_CAPITAL_IDR',
    'RISK_PCT_PER_TRADE', 'RISK_PROFILE', 'ATR_MULTIPLIER',
    'DAILY_LOSS_LIMIT_PCT', 'SCALE_IN_ENABLED', 'SCAN_INTERVAL_MINUTES',
    'LIMIT_ORDER_BUFFER_PCT', 'LIMIT_ORDER_TIMEOUT_MIN',
]);

function readEnvFile() {
    try {
        return fs.readFileSync(ENV_PATH, 'utf-8');
    } catch (_) {
        return '';
    }
}

function parseEnvSettings(content) {
    const settings = {};
    content.split('\n').forEach(line => {
        const trimmed = line.trim();
        if (!trimmed || trimmed.startsWith('#')) return;
        const eqIdx = trimmed.indexOf('=');
        if (eqIdx === -1) return;
        const key = trimmed.substring(0, eqIdx).trim();
        let val = trimmed.substring(eqIdx + 1).trim();
        // Strip inline comments
        const commentIdx = val.indexOf('#');
        if (commentIdx > 0 && val[commentIdx - 1] === ' ') {
            val = val.substring(0, commentIdx).trim();
        }
        settings[key] = val;
    });
    return settings;
}

function updateEnvValue(key, value) {
    if (!ALLOWED_SETTINGS.has(key)) return false;
    let content = readEnvFile();
    const lines = content.split('\n');
    let found = false;
    for (let i = 0; i < lines.length; i++) {
        const trimmed = lines[i].trim();
        if (trimmed.startsWith('#')) continue;
        const eqIdx = trimmed.indexOf('=');
        if (eqIdx === -1) continue;
        const lineKey = trimmed.substring(0, eqIdx).trim();
        if (lineKey === key) {
            // Preserve inline comment
            const afterEq = lines[i].substring(lines[i].indexOf('=') + 1);
            const commentIdx = afterEq.indexOf('#');
            const comment = commentIdx > 0 ? afterEq.substring(commentIdx) : '';
            const padding = comment ? '   ' : '';
            lines[i] = `${key}=${value}${padding}${comment}`;
            found = true;
            break;
        }
    }
    if (!found) {
        lines.push(`${key}=${value}`);
    }
    fs.writeFileSync(ENV_PATH, lines.join('\n'), 'utf-8');
    // Also update process.env for immediate effect
    process.env[key] = String(value);
    return true;
}

app.get('/api/settings', (req, res) => {
    const content = readEnvFile();
    const all = parseEnvSettings(content);
    // Only return allowed settings
    const result = {};
    for (const key of ALLOWED_SETTINGS) {
        if (all[key] !== undefined) result[key] = all[key];
    }
    res.json(result);
});

app.post('/api/settings', (req, res) => {
    const updates = req.body;
    if (!updates || typeof updates !== 'object') {
        return res.status(400).json({ error: 'Invalid request body' });
    }
    const applied = {};
    const rejected = {};
    for (const [key, value] of Object.entries(updates)) {
        if (ALLOWED_SETTINGS.has(key)) {
            updateEnvValue(key, String(value));
            applied[key] = String(value);
        } else {
            rejected[key] = 'Not an allowed setting';
        }
    }
    res.json({ ok: true, applied, rejected, note: 'Settings saved to .env. Restart agent for full effect.' });
});

// ─────────────────────────────────────────────────────────────
// 17. NOTIFICATIONS — Recent signals/trades as notification feed
// ─────────────────────────────────────────────────────────────
app.get('/api/notifications', (req, res) => {
    const limit = parseInt(req.query.limit) || 20;
    // Combine recent signals + trades + DCA as notifications
    const third = Math.floor(limit / 3);
    const signals = queryDb(
        'SELECT id, symbol, signal, score, reasoning, timestamp FROM signals ORDER BY id DESC LIMIT ?',
        [third]
    ) || [];
    const trades = queryDb(
        'SELECT id, pair, type, total_idr, status, score, reasoning, mode, timestamp FROM trades ORDER BY id DESC LIMIT ?',
        [third]
    ) || [];
    const dca = queryDb(
        "SELECT id, symbol, amount_idr, price, fg_label, mode, timestamp FROM dca_history ORDER BY id DESC LIMIT ?",
        [third]
    ) || [];

    const notifications = [];
    signals.forEach(s => {
        notifications.push({
            id: 's_' + s.id,
            type: 'signal',
            icon: s.signal === 'BUY' ? '🟢' : s.signal === 'SELL' ? '🔴' : '🟡',
            title: `${s.signal} Signal: ${s.symbol}`,
            detail: `Score: ${s.score}/100`,
            time: s.timestamp,
        });
    });
    trades.forEach(t => {
        notifications.push({
            id: 't_' + t.id,
            type: 'trade',
            icon: t.type === 'BUY' ? '💰' : '💸',
            title: `${t.type} ${t.pair}`,
            detail: `Rp ${Math.round(t.total_idr || 0).toLocaleString()} (${t.mode})`,
            time: t.timestamp,
        });
    });
    dca.forEach(d => {
        notifications.push({
            id: 'dca_' + d.id,
            type: 'dca',
            icon: '💰',
            title: `DCA BUY ${d.symbol}`,
            detail: `Rp ${Math.round(d.amount_idr || 0).toLocaleString()} @ Rp ${Math.round(d.price || 0).toLocaleString()} (${d.mode})`,
            time: d.timestamp,
        });
    });

    // Sort by time descending
    notifications.sort((a, b) => (b.time || '').localeCompare(a.time || ''));
    res.json({ notifications: notifications.slice(0, limit), count: notifications.length });
});

// ── Lightweight ping endpoint for PM2/monitoring ────────────
app.get('/api/ping', (req, res) => {
    const dbExists = fs.existsSync(path.resolve(DB_PATH));
    const uptime = process.uptime();
    res.json({
        status: 'ok',
        uptime_sec: Math.round(uptime),
        uptime_human: `${Math.floor(uptime/3600)}h ${Math.floor((uptime%3600)/60)}m`,
        db_ok: dbExists,
        timestamp: new Date().toISOString(),
    });
});

// Serve index.html at root
app.get('/', (req, res) => res.sendFile(path.join(__dirname, 'index.html')));

// ── Initialize DB tables before starting server ─────────────
initDbTables();

// ═══════════════════════════════════════════════════════════
// SSE (Server-Sent Events) — push realtime updates to dashboard
// ═══════════════════════════════════════════════════════════
const sseClients = new Set();

app.get('/api/events', (req, res) => {
    res.writeHead(200, {
        'Content-Type': 'text/event-stream',
        'Cache-Control': 'no-cache',
        'Connection': 'keep-alive',
        'Access-Control-Allow-Origin': '*',
    });
    res.write('data: {"type":"connected"}\n\n');
    sseClients.add(res);
    req.on('close', () => sseClients.delete(res));
});

function sseBroadcast(data) {
    const msg = `data: ${JSON.stringify(data)}\n\n`;
    for (const client of sseClients) {
        try { client.write(msg); } catch (_) { sseClients.delete(client); }
    }
}

// Watch aria.db for changes → push to SSE clients
let _lastDbMtime = 0;
setInterval(() => {
    try {
        const resolvedDb = path.resolve(DB_PATH);
        const stat = fs.statSync(resolvedDb);
        const mtime = stat.mtimeMs;
        if (_lastDbMtime > 0 && mtime > _lastDbMtime) {
            sseBroadcast({ type: 'scan', ts: Date.now() });
        }
        _lastDbMtime = mtime;
    } catch (_) {}
}, 5000); // Check every 5 seconds

// ─────────────────────────────────────────────────────────────
app.listen(PORT, () => {
    const tz = new Date().toLocaleString('id-ID', { timeZone: 'Asia/Jakarta', hour: '2-digit', minute: '2-digit' });
    console.log(`\n╔══════════════════════════════════════════╗`);
    console.log(`║  🤖 ARIA Trading Agent — Server Running  ║`);
    console.log(`║  http://localhost:${PORT}                   ║`);
    console.log(`║  WIB: ${tz}                            ║`);
    console.log(`╚══════════════════════════════════════════╝\n`);
    console.log(`  Endpoints:`);
    console.log(`  GET /api/dashboard   — Combined market data`);
    console.log(`  GET /api/feargreed   — Fear & Greed index`);
    console.log(`  GET /api/market      — Global market stats`);
    console.log(`  GET /api/prices      — Coin prices in IDR`);
    console.log(`  GET /api/trending    — Trending coins`);
    console.log(`  GET /api/ticker/:pair— Indodax pair ticker`);
    console.log(`  GET /api/dex/trending— DEX new tokens`);
    console.log(`  GET /api/account     — Indodax balance (needs key)`);
    console.log(`  GET /api/health      — Test all API connections`);
    console.log(`  ─────────────────────────────────────────────`);
    console.log(`  GET /api/db/trades   — Recent trades (from aria.db)`);
    console.log(`  GET /api/db/positions— Paper balance & holdings`);
    console.log(`  GET /api/db/signals  — Signal history`);
    console.log(`  GET /api/db/analytics— Latest analytics report`);
    console.log(`  GET /api/db/scaleplans— Pending scale-in tranches`);
    console.log(`  GET /api/events     — SSE realtime push`);
    console.log(`\n  Auto-refresh: 10s polling + SSE realtime push\n`);

    // Pre-warm trade cache 3s after startup (before dashboard polls)
    setTimeout(async () => {
        try {
            const result = await fetchAllTradesFromIndodax();
            if (result.count > 0) {
                _tradeCache = { data: result, ts: Date.now() };
                console.log(`  ✅ Trade cache warmed: ${result.count} trades loaded`);
            }
        } catch (_) {}
    }, 3000);
});
