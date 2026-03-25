// ═══ ARIA Trading Dashboard — Data & Logic ═══
// Real market data via Express backend (server.js)
// Real Indodax account balances via API
// aria.db for trade history (if agent has run)

// Auto-detect API base: use same host the browser loaded from
const API_BASE = `${window.location.protocol}//${window.location.host}/api`;
let isServerOnline = false;
let latestPrices = {};  // cached prices for portfolio calc
let indodaxPrices = {}; // ALL Indodax coin prices from summaries
let realAccount = null; // cached Indodax account data
let INITIAL_CAPITAL = 650000; // dynamic — updated from /api/capital
let capitalSource = 'default'; // 'db' or 'env' or 'default'

// ── Coin ID mapping (CoinGecko-style ID → display symbol) ────────
const COIN_MAP = {
  bitcoin: 'BTC', ethereum: 'ETH', binancecoin: 'BNB', solana: 'SOL',
  ripple: 'XRP', dogecoin: 'DOGE', 'shiba-inu': 'SHIB', 'matic-network': 'MATIC',
  'avalanche-2': 'AVAX', pepe: 'PEPE', tron: 'TRX', chainlink: 'LINK',
  polkadot: 'DOT', cardano: 'ADA', uniswap: 'UNI', litecoin: 'LTC',
  stellar: 'XLM', toncoin: 'TON', sui: 'SUI', render: 'RENDER',
  arbitrum: 'ARB', worldcoin: 'WLD', dogwifhat: 'WIF', hype: 'HYPE',
  hedera: 'HBAR', chiliz: 'CHZ', pengu: 'PENGU', metal: 'MTL',
  'tether-gold': 'XAUT', islamic: 'ISLM', jellyjelly: 'JELLYJELLY',
  huma: 'HUMA', sign: 'SIGN', strm: 'STRM', whitewhale: 'WHITEWHALE',
  aave: 'AAVE', celo: 'CELO', pippin: 'PIPPIN',
};

// Reverse map: lowercase ticker → CoinGecko ID (for Indodax balance mapping)
const TICKER_TO_CGID = {
  btc: 'bitcoin', eth: 'ethereum', bnb: 'binancecoin', sol: 'solana',
  xrp: 'ripple', doge: 'dogecoin', shib: 'shiba-inu', matic: 'matic-network',
  avax: 'avalanche-2', pepe: 'pepe', trx: 'tron', link: 'chainlink',
  dot: 'polkadot', ada: 'cardano', uni: 'uniswap', ltc: 'litecoin',
  xlm: 'stellar', ton: 'toncoin', sui: 'sui', render: 'render',
  arb: 'arbitrum', wld: 'worldcoin', wif: 'dogwifhat', hype: 'hype',
  hbar: 'hedera', chz: 'chiliz', pengu: 'pengu', mtl: 'metal',
  xaut: 'tether-gold', islm: 'islamic', jellyjelly: 'jellyjelly',
  huma: 'huma', sign: 'sign', strm: 'strm', whitewhale: 'whitewhale',
  aave: 'aave', celo: 'celo', pippin: 'pippin',
};

// Colors for holdings chart
const HOLDING_COLORS = ['#10b981', '#f97316', '#3b82f6', '#8b5cf6', '#ec4899', '#14b8a6', '#eab308', '#f43f5e', '#6366f1', '#06b6d4'];

// ── Live fetch helpers ──────────────────────────────────────
async function fetchJSON(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(r.statusText);
  return r.json();
}

// ── Formatters ────────────────────────────────────────────
function formatIDR(n) {
  if (!n) return '0';
  n = Number(n);
  if (n >= 1e9) return (n / 1e9).toFixed(2) + ' M';
  if (n >= 1e6) return (n / 1e6).toFixed(2) + ' Jt';
  if (n >= 1e3) return Math.round(n).toLocaleString('id-ID');
  if (n < 1 && n > 0) return n.toFixed(6);
  return Math.round(n).toLocaleString('id-ID');
}
function formatBigNum(n) {
  if (n >= 1e12) return (n / 1e12).toFixed(2) + ' T';
  if (n >= 1e9) return (n / 1e9).toFixed(2) + ' B';
  if (n >= 1e6) return (n / 1e6).toFixed(2) + ' M';
  return n.toLocaleString();
}

// ── Toast notification ──────────────────────────────────────
function showToast(message, isError = false) {
  const toast = document.getElementById('toast');
  if (!toast) return;
  toast.textContent = message;
  toast.className = isError ? 'toast error show' : 'toast show';
  setTimeout(() => { toast.classList.remove('show'); }, 3000);
}

// ─────────────────────────────────────────────────────────────
// MAIN: Load all dashboard data (market + account + trades)
// ─────────────────────────────────────────────────────────────
async function loadDashboardData() {
  try {
    // Fetch dashboard data + account + db trades + capital + indodax prices in parallel
    const [dashData, accountData, tradesData, signalsData, capitalData, idxPrices, profitData, sessionStatus] = await Promise.all([
      fetchJSON(`${API_BASE}/dashboard`).catch(() => null),
      fetchJSON(`${API_BASE}/account`).catch(() => null),
      fetchJSON(`${API_BASE}/db/trades`).catch(() => null),
      fetchJSON(`${API_BASE}/db/signals`).catch(() => null),
      fetchJSON(`${API_BASE}/capital`).catch(() => null),
      fetchJSON(`${API_BASE}/indodax-prices`).catch(() => null),
      fetchJSON(`${API_BASE}/profit-report?limit=30`).catch(() => null),
      fetchJSON(`${API_BASE}/session-status`).catch(() => null),
    ]);

    // Update dynamic capital
    if (capitalData && capitalData.capital_idr > 0) {
      INITIAL_CAPITAL = capitalData.capital_idr;
      capitalSource = capitalData.source;
    }

    // Cache Indodax prices for all coins
    if (idxPrices) indodaxPrices = idxPrices;

    isServerOnline = !!dashData;
    updateServerStatus(isServerOnline);

    if (dashData) {
      // Cache prices
      if (dashData.prices) latestPrices = dashData.prices;
      // Market Overview
      if (dashData.market) updateMarketOverview(dashData.market);
      // Prices → signal table
      if (dashData.prices) updatePricesDisplay(dashData.prices);
      // Fear & Greed
      if (dashData.feargreed) updateFearGreed(dashData.feargreed);
      // Trending → Viral Scanner
      if (dashData.trending) updateViralFromTrending(dashData.trending);
      // Timestamp
      document.querySelectorAll('.last-update').forEach(el => {
        const d = new Date(dashData.timestamp);
        el.textContent = d.toLocaleTimeString('id-ID', { hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Jakarta' }) + ' WIB';
      });
    }

    // Real Indodax account
    if (accountData && accountData.status === 'ok' && accountData.balances) {
      realAccount = accountData;
      updateRealPortfolio(accountData.balances, latestPrices);
      updateRealPositions(accountData.balances, latestPrices);
      updateKPICards(accountData.balances, latestPrices);
      updateNavPnl(accountData.balances, latestPrices);
    } else if (accountData && accountData.status === 'no_key') {
      showNoAccountWarning(accountData.message);
    }

    // Real trade history from aria.db
    if (tradesData && tradesData.trades && tradesData.trades.length > 0) {
      updateRealTrades(tradesData.trades);
    } else {
      updateEmptyTrades();
    }

    // Real signals from aria.db
    if (signalsData && signalsData.signals && signalsData.signals.length > 0) {
      updateRealSignalsLog(signalsData.signals);
    }

    // Profit report
    if (profitData) {
      updateProfitReport(profitData);
    }

    updateSessionStatus(sessionStatus);

  } catch (e) {
    isServerOnline = false;
    updateServerStatus(false);
    updateSessionStatus(null);
    console.warn('Dashboard load error:', e.message);
  }
}

// ─────────────────────────────────────────────────────────────
// REAL PORTFOLIO: Calculate from Indodax balances + live prices
// ─────────────────────────────────────────────────────────────
function updateRealPortfolio(balances, prices) {
  const holdings = [];
  let totalValueIDR = 0;

  // IDR cash
  const idr = parseFloat(balances.idr || 0);
  // USDT as cash equivalent
  const usdt = parseFloat(balances.usdt || 0);
  const usdtIdr = prices.bitcoin ? (prices.bitcoin.idr / prices.bitcoin.usd) : 16000;
  const cashIDR = idr + (usdt * usdtIdr);
  if (cashIDR > 0) {
    holdings.push({ name: 'IDR/USDT', idr: cashIDR, qty: '', ticker: 'idr' });
    totalValueIDR += cashIDR;
  }

  // Crypto holdings — use Indodax prices for ALL coins
  const processedTickers = new Set(['idr', 'usdt']);
  for (const [ticker, rawQty] of Object.entries(balances)) {
    if (ticker === 'idr' || ticker === 'usdt') continue;
    const qty = parseFloat(rawQty || 0);
    if (qty <= 0) continue;
    processedTickers.add(ticker);

    // Try CoinGecko-mapped price first, then Indodax direct price
    const cgId = TICKER_TO_CGID[ticker];
    const cgPrice = cgId ? prices[cgId] : null;
    const idxPrice = indodaxPrices[ticker];

    let priceIDR = 0;
    let change24h = 0;
    if (cgPrice && cgPrice.idr) {
      priceIDR = cgPrice.idr;
      change24h = cgPrice.idr_24h_change || 0;
    } else if (idxPrice && idxPrice.last) {
      priceIDR = idxPrice.last;
      change24h = idxPrice.change_pct || 0;
    }

    const valueIDR = qty * priceIDR;
    if (valueIDR < 1 && priceIDR > 0) continue; // skip dust

    const displayName = (cgId && COIN_MAP[cgId]) ? COIN_MAP[cgId] : ticker.toUpperCase();
    holdings.push({
      name: displayName,
      idr: valueIDR,
      qty: qty,
      ticker: ticker,
      priceIDR: priceIDR,
      change24h: change24h,
      noPrice: priceIDR === 0,
    });
    if (priceIDR > 0) totalValueIDR += valueIDR;
  }

  // Sort by value descending
  holdings.sort((a, b) => b.idr - a.idr);

  // Calculate percentages
  holdings.forEach((h, i) => {
    h.pct = totalValueIDR > 0 ? ((h.idr / totalValueIDR) * 100) : 0;
    h.color = HOLDING_COLORS[i % HOLDING_COLORS.length];
  });

  // Store for rendering
  HOLDINGS.splice(0, HOLDINGS.length, ...holdings.map(h => ({
    name: h.name,
    pct: parseFloat(h.pct.toFixed(1)),
    val: h.noPrice ? `${h.qty} ${h.name} (harga belum tersedia)` : 'Rp ' + formatIDR(h.idr),
    color: h.color,
    qty: h.qty,
  })));

  // Update portfolio snapshot
  const pnlIDR = totalValueIDR - INITIAL_CAPITAL;
  const pnlPct = INITIAL_CAPITAL > 0 ? ((pnlIDR / INITIAL_CAPITAL) * 100) : 0;
  const snapEl = document.querySelector('#tab-portfolio .card .card-title');
  if (snapEl) {
    const now = new Date().toLocaleTimeString('id-ID', { hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Jakarta' });
    snapEl.textContent = 'Snapshot -- ' + now + ' WIB';
  }
  const snapValEl = document.querySelector('#tab-portfolio .card div[style*="1.3rem"]');
  if (snapValEl) {
    const pnlClass = pnlIDR >= 0 ? 'green' : 'red';
    const pnlSign = pnlIDR >= 0 ? '+' : '';
    snapValEl.innerHTML = `Rp ${formatIDR(totalValueIDR)} <span style="font-size:.85rem;color:var(--${pnlClass === 'green' ? 'success' : 'danger'})">${pnlSign}Rp ${formatIDR(Math.abs(pnlIDR))} (${pnlSign}${pnlPct.toFixed(1)}%)</span>`;
  }
  const modalEl = document.querySelector('#tab-portfolio .card div[style*=".68rem"]');
  if (modalEl) {
    const capLabel = capitalSource === 'db' ? 'Modal (dinamis)' : 'Modal awal';
    modalEl.textContent = capLabel + ': Rp ' + formatIDR(INITIAL_CAPITAL);
  }

  renderHoldings();
}

// ─────────────────────────────────────────────────────────────
// REAL POSITIONS: Show actual crypto held from Indodax
// ─────────────────────────────────────────────────────────────
function updateRealPositions(balances, prices) {
  const positions = [];

  for (const [ticker, rawQty] of Object.entries(balances)) {
    if (ticker === 'idr' || ticker === 'usdt') continue;
    const qty = parseFloat(rawQty || 0);
    if (qty <= 0) continue;

    // Get price from CoinGecko map or Indodax direct
    const cgId = TICKER_TO_CGID[ticker];
    const cgPrice = cgId ? prices[cgId] : null;
    const idxPrice = indodaxPrices[ticker];

    let currentIDR = 0;
    let chg = 0;
    if (cgPrice && cgPrice.idr) {
      currentIDR = cgPrice.idr;
      chg = parseFloat(cgPrice.idr_24h_change || 0);
    } else if (idxPrice && idxPrice.last) {
      currentIDR = idxPrice.last;
      chg = idxPrice.change_pct || 0;
    }

    if (currentIDR === 0) continue;
    const valueIDR = qty * currentIDR;
    if (valueIDR < 10) continue; // skip dust

    const symbol = (cgId && COIN_MAP[cgId]) ? COIN_MAP[cgId] : ticker.toUpperCase();

    positions.push({
      coin: symbol + '/IDR',
      type: 'HOLD',
      entry: '--',
      current: 'Rp ' + formatIDR(currentIDR),
      pnl: (chg >= 0 ? '+' : '') + chg.toFixed(2) + '% (24h)',
      pct: (chg >= 0 ? '+' : '') + chg.toFixed(2) + '%',
      pos: chg >= 0,
      qty: qty + ' ' + symbol,
      value: 'Rp ' + formatIDR(valueIDR),
    });
  }

  // Sort by value descending
  positions.sort((a, b) => {
    const va = parseFloat((a.value || '').replace(/[^0-9.-]/g, '')) || 0;
    const vb = parseFloat((b.value || '').replace(/[^0-9.-]/g, '')) || 0;
    return vb - va;
  });

  POSITIONS.splice(0, POSITIONS.length, ...positions);
  renderPositions();
}

// ─────────────────────────────────────────────────────────────
// KPI CARDS: Real data from Indodax account
// ─────────────────────────────────────────────────────────────
function updateKPICards(balances, prices) {
  let totalValueIDR = 0;
  const idr = parseFloat(balances.idr || 0);
  const usdt = parseFloat(balances.usdt || 0);
  const usdtIdr = prices.bitcoin ? (prices.bitcoin.idr / prices.bitcoin.usd) : 16000;
  totalValueIDR += idr + (usdt * usdtIdr);

  let posCount = 0;
  for (const [ticker, rawQty] of Object.entries(balances)) {
    if (ticker === 'idr' || ticker === 'usdt') continue;
    const qty = parseFloat(rawQty || 0);
    if (qty <= 0) continue;
    const cgId = TICKER_TO_CGID[ticker];
    const cgPrice = cgId ? prices[cgId] : null;
    const idxPrice = indodaxPrices[ticker];
    let priceIDR = 0;
    if (cgPrice && cgPrice.idr) priceIDR = cgPrice.idr;
    else if (idxPrice && idxPrice.last) priceIDR = idxPrice.last;
    if (priceIDR === 0) continue;
    const valueIDR = qty * priceIDR;
    if (valueIDR < 10) continue;
    totalValueIDR += valueIDR;
    posCount++;
  }

  const pnlIDR = totalValueIDR - INITIAL_CAPITAL;
  const pnlPct = INITIAL_CAPITAL > 0 ? ((pnlIDR / INITIAL_CAPITAL) * 100) : 0;

  // KPI cards
  const kpiCards = document.querySelectorAll('#tab-dashboard .grid-4 .kpi-card');
  if (kpiCards[0]) {
    kpiCards[0].querySelector('.kpi-value').textContent = 'Rp ' + formatIDR(totalValueIDR);
    kpiCards[0].querySelector('.kpi-sub').textContent = 'Saldo real-time Indodax';
    kpiCards[0].querySelector('.kpi-sub').className = 'kpi-sub gray';
  }
  if (kpiCards[1]) {
    const sign = pnlIDR >= 0 ? '+' : '';
    kpiCards[1].querySelector('.kpi-value').textContent = sign + 'Rp ' + formatIDR(Math.abs(pnlIDR));
    kpiCards[1].querySelector('.kpi-value').className = 'kpi-value ' + (pnlIDR >= 0 ? 'green' : 'red');
    kpiCards[1].querySelector('.kpi-sub').innerHTML = `${pnlIDR >= 0 ? '&#9650;' : '&#9660;'} ${sign}${pnlPct.toFixed(2)}% dari modal Rp ${formatIDR(INITIAL_CAPITAL)}`;
    kpiCards[1].querySelector('.kpi-sub').className = 'kpi-sub ' + (pnlIDR >= 0 ? 'green' : 'red');
  }
  if (kpiCards[2]) {
    kpiCards[2].querySelector('.kpi-value').textContent = '--';
    kpiCards[2].querySelector('.kpi-value').style.color = 'var(--text2)';
    kpiCards[2].querySelector('.kpi-sub').textContent = 'Belum ada trade via ARIA';
    kpiCards[2].querySelector('.kpi-sub').className = 'kpi-sub gray';
  }
  if (kpiCards[3]) {
    kpiCards[3].querySelector('.kpi-value').textContent = posCount + ' aset';
    kpiCards[3].querySelector('.kpi-value').style.color = 'var(--info)';
    kpiCards[3].querySelector('.kpi-sub').textContent = 'Holding di Indodax';
    kpiCards[3].querySelector('.kpi-sub').className = 'kpi-sub gray';
  }
}

// ─────────────────────────────────────────────────────────────
// NAV P&L BANNER: Real P&L in navbar
// ─────────────────────────────────────────────────────────────
function updateNavPnl(balances, prices) {
  let totalValueIDR = 0;
  const idr = parseFloat(balances.idr || 0);
  const usdt = parseFloat(balances.usdt || 0);
  const usdtIdr = prices.bitcoin ? (prices.bitcoin.idr / prices.bitcoin.usd) : 16000;
  totalValueIDR += idr + (usdt * usdtIdr);

  for (const [ticker, rawQty] of Object.entries(balances)) {
    if (ticker === 'idr' || ticker === 'usdt') continue;
    const qty = parseFloat(rawQty || 0);
    if (qty <= 0) continue;
    const cgId = TICKER_TO_CGID[ticker];
    const cgPrice = cgId ? prices[cgId] : null;
    const idxPrice = indodaxPrices[ticker];
    let priceIDR = 0;
    if (cgPrice && cgPrice.idr) priceIDR = cgPrice.idr;
    else if (idxPrice && idxPrice.last) priceIDR = idxPrice.last;
    if (priceIDR > 0) totalValueIDR += qty * priceIDR;
  }

  const pnlIDR = totalValueIDR - INITIAL_CAPITAL;
  const pnlPct = INITIAL_CAPITAL > 0 ? ((pnlIDR / INITIAL_CAPITAL) * 100) : 0;
  const sign = pnlIDR >= 0 ? '+' : '';

  const navPnl = document.getElementById('navPnl');
  if (navPnl) {
    navPnl.textContent = `P&L: ${sign}Rp ${formatIDR(Math.abs(pnlIDR))} (${sign}${pnlPct.toFixed(2)}%)`;
    navPnl.style.background = pnlIDR >= 0 ? 'rgba(16,185,129,.08)' : 'rgba(239,68,68,.08)';
    navPnl.style.borderColor = pnlIDR >= 0 ? 'rgba(16,185,129,.25)' : 'rgba(239,68,68,.25)';
    navPnl.style.color = pnlIDR >= 0 ? '#34d399' : '#f87171';
  }
}

// ─────────────────────────────────────────────────────────────
// REAL TRADES: From aria.db
// ─────────────────────────────────────────────────────────────
function updateRealTrades(trades) {
  TRADES.splice(0, TRADES.length, ...trades.map(t => {
    const ts = t.timestamp ? new Date(t.timestamp) : new Date();
    return {
      date: ts.toLocaleDateString('id-ID', { day: '2-digit', month: '2-digit' }),
      time: ts.toLocaleTimeString('id-ID', { hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Jakarta' }),
      pair: (t.pair || '').replace('/IDR', '').replace('IDR', ''),
      type: (t.type || 'BUY').toUpperCase(),
      qty: t.qty || '--',
      price: t.price ? 'Rp ' + formatIDR(t.price) : '--',
      total: t.total_idr ? 'Rp ' + formatIDR(t.total_idr) : '--',
      fee: '--',
      pnl: '--',
      profit: false,
      stop: (t.status || '').toLowerCase().includes('stop'),
      reason: t.reasoning || 'No reasoning recorded',
      signals: [],
      entry: t.price ? 'Rp ' + formatIDR(t.price) : '--',
      exit: '--',
      hold: '--',
      conf: t.score || 0,
      mode: t.mode || 'paper',
    };
  }));

  const totalTrades = TRADES.length;
  const summaryCards = document.querySelectorAll('#tab-trades .sum-item');
  if (summaryCards[0]) summaryCards[0].querySelector('.sum-val').textContent = totalTrades;
  if (summaryCards[1]) { summaryCards[1].querySelector('.sum-val').textContent = '--'; summaryCards[1].querySelector('.sum-val').className = 'sum-val gray'; }
  if (summaryCards[2]) { summaryCards[2].querySelector('.sum-val').textContent = '--'; summaryCards[2].querySelector('.sum-val').className = 'sum-val gray'; }
  if (summaryCards[3]) { summaryCards[3].querySelector('.sum-val').textContent = '--'; summaryCards[3].querySelector('.sum-val').className = 'sum-val gray'; }
  if (summaryCards[4]) { summaryCards[4].querySelector('.sum-val').textContent = '--'; summaryCards[4].querySelector('.sum-val').style.color = 'var(--text2)'; }

  renderTrades();
}

function updateEmptyTrades() {
  TRADES.splice(0, TRADES.length);
  const summaryCards = document.querySelectorAll('#tab-trades .sum-item');
  if (summaryCards[0]) summaryCards[0].querySelector('.sum-val').textContent = '0';
  if (summaryCards[1]) { summaryCards[1].querySelector('.sum-val').textContent = '--'; summaryCards[1].querySelector('.sum-val').className = 'sum-val gray'; }
  if (summaryCards[2]) { summaryCards[2].querySelector('.sum-val').textContent = '--'; summaryCards[2].querySelector('.sum-val').className = 'sum-val gray'; }
  if (summaryCards[3]) { summaryCards[3].querySelector('.sum-val').textContent = '--'; summaryCards[3].querySelector('.sum-val').className = 'sum-val gray'; }
  if (summaryCards[4]) { summaryCards[4].querySelector('.sum-val').textContent = '--'; summaryCards[4].querySelector('.sum-val').style.color = 'var(--text2)'; }

  document.getElementById('tradesTableBody').innerHTML = `
    <tr><td colspan="9" style="text-align:center;padding:40px;color:var(--text2)">
      <div style="font-size:1.5rem;margin-bottom:6px">&#x1F4CB;</div>
      <div style="font-weight:600;margin-bottom:4px">No trade history yet</div>
      <div style="font-size:.7rem;color:var(--text3)">ARIA agent has not been started. Trades will appear after the agent is active.</div>
    </td></tr>`;
}

// ─────────────────────────────────────────────────────────────
// REAL SIGNALS LOG: From aria.db
// ─────────────────────────────────────────────────────────────
function updateRealSignalsLog(signals) {
  SIGNALS_LOG.splice(0, SIGNALS_LOG.length, ...signals.map(s => {
    const ts = s.timestamp ? new Date(s.timestamp) : new Date();
    return {
      time: ts.toLocaleTimeString('id-ID', { hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Jakarta' }),
      coin: (s.symbol || '').replace('/IDR', '').replace('IDR', '').toUpperCase(),
      type: (s.signal || 'WATCH').toUpperCase(),
      conf: s.score || 0,
      action: s.action || 'DETECTED',
      outcome: '--',
      outClass: 'gray',
    };
  }));
  renderSignalsLog();
}

function showNoAccountWarning(message) {
  const kpiCards = document.querySelectorAll('#tab-dashboard .grid-4 .kpi-card');
  if (kpiCards[0]) {
    kpiCards[0].querySelector('.kpi-sub').textContent = '!! ' + message;
    kpiCards[0].querySelector('.kpi-sub').style.color = 'var(--warn)';
  }
}

// ─────────────────────────────────────────────────────────────
// PROFIT REPORT: Daily profit tracking
// ─────────────────────────────────────────────────────────────
function updateProfitReport(data) {
  const container = document.getElementById('profitReportBody');
  if (!container) return;

  // Update summary cards
  const sumCap = document.getElementById('profitCapital');
  const sumProfit = document.getElementById('profitTotal');
  const sumWithdrawn = document.getElementById('profitWithdrawn');
  const sumTrades = document.getElementById('profitTrades');

  if (sumCap) sumCap.textContent = 'Rp ' + formatIDR(data.current_capital);
  if (sumProfit) {
    sumProfit.textContent = (data.total_profit >= 0 ? '+' : '') + 'Rp ' + formatIDR(Math.abs(data.total_profit));
    sumProfit.className = data.total_profit >= 0 ? 'sum-val green' : 'sum-val red';
  }
  if (sumWithdrawn) sumWithdrawn.textContent = 'Rp ' + formatIDR(data.total_withdrawn);
  if (sumTrades) sumTrades.textContent = data.total_trades;

  // Render daily rows
  if (!data.days || data.days.length === 0) {
    container.innerHTML = '<tr><td colspan="6" style="text-align:center;padding:20px;color:var(--text3)">Belum ada data profit harian. Data akan muncul setelah ARIA menjalankan withdrawal check.</td></tr>';
    return;
  }

  container.innerHTML = data.days.map(d => {
    const profitClass = (d.profit_idr || 0) >= 0 ? 'green' : 'red';
    const profitSign = (d.profit_idr || 0) >= 0 ? '+' : '';
    return `<tr>
      <td>${d.date || '--'}</td>
      <td>Rp ${formatIDR(d.total_asset_idr || 0)}</td>
      <td>Rp ${formatIDR(d.capital_idr || 0)}</td>
      <td class="${profitClass}">${profitSign}Rp ${formatIDR(Math.abs(d.profit_idr || 0))}</td>
      <td>${d.withdrawn_idr ? 'Rp ' + formatIDR(d.withdrawn_idr) : '-'}</td>
      <td>${d.trades_count || 0}</td>
    </tr>`;
  }).join('');
}

// ─────────────────────────────────────────────────────────────
// DOM Update Functions (market data)
// ─────────────────────────────────────────────────────────────
function updateMarketOverview(m) {
  const cap = m.total_market_cap?.usd;
  const dom = parseFloat(m.market_cap_percentage?.btc || 0).toFixed(1);
  const chg = parseFloat(m.market_cap_change_percentage_24h_usd || 0).toFixed(2);
  const el = document.getElementById('mktCapVal');
  if (el && cap) el.textContent = '$' + formatBigNum(cap);
  const domEl = document.getElementById('btcDomVal');
  if (domEl) domEl.textContent = dom + '%';
  const chgEl = document.getElementById('mktCapChg');
  if (chgEl) { chgEl.textContent = (chg >= 0 ? '+ ' : '') + chg + '%'; chgEl.className = 'mkt-change ' + (chg >= 0 ? 'green' : 'red'); }
}

function updateFearGreed(fg) {
  const val = parseInt(fg.value);
  const label = fg.value_classification || fg.label || '';
  const el = document.getElementById('fearGreedVal');
  if (el) el.textContent = val + ' -- ' + label;
  const bar = document.getElementById('fearGreedBar');
  if (bar) bar.style.width = val + '%';
}

function updatePricesDisplay(prices) {
  const btc = prices.bitcoin;
  if (btc) {
    const el = document.getElementById('btcIdrPrice');
    const chg = parseFloat(btc.idr_24h_change || 0).toFixed(1);
    if (el) el.textContent = 'Rp ' + formatIDR(btc.idr);
    const chgEl = document.getElementById('btcChg');
    if (chgEl) {
      chgEl.textContent = (chg >= 0 ? '+' : '') + chg + '% (24h)';
      chgEl.className = 'mkt-change ' + (chg >= 0 ? 'green' : 'red');
    }
  }
  // Update signal table entry zones with live prices
  SIGNALS.forEach((s, i) => {
    const cgId = Object.keys(COIN_MAP).find(k => COIN_MAP[k] === s.coin);
    if (cgId && prices[cgId]) {
      const p = prices[cgId];
      const price = p.idr;
      SIGNALS[i].entry = 'Rp ' + formatIDR(Math.floor(price * 0.99)) + ' - ' + formatIDR(Math.floor(price * 1.005));
    }
  });
  renderSignals();
}

function updateViralFromTrending(trending) {
  if (!trending || !trending.length) return;
  const levels = ['EXTREME', 'HIGH', 'MEDIUM'];
  const cls = ['v-extreme', 'v-high', 'v-medium'];
  VIRAL.splice(0, VIRAL.length, ...trending.slice(0, 3).map((c, i) => ({
    level: levels[i] || 'MEDIUM',
    cls: cls[i] || 'v-medium',
    name: c.item?.symbol?.toUpperCase() || c.symbol || c.name,
    social: 'Change: ' + (c.change ? c.change.toFixed(1) + '%' : '?'),
    vol: 'Binance Top Gainer #' + (i + 1),
    score: Math.max(60, 90 - i * 12),
    warn: i === 0,
  })));
  renderViral();
}

function updateServerStatus(online) {
  const dot = document.getElementById('statusDot');
  const label = document.getElementById('statusLabel');
  const foot = document.getElementById('footServer');
  if (dot) dot.style.background = online ? 'var(--success)' : 'var(--warn)';
  if (label) { label.textContent = online ? 'LIVE' : 'OFFLINE'; label.style.color = online ? 'var(--success)' : 'var(--warn)'; }
  if (foot) {
    foot.innerHTML = online
      ? '<div class="foot-dot ok"></div> SERVER: ONLINE'
      : '<div class="foot-dot warn"></div> SERVER: OFFLINE';
    foot.style.color = online ? 'var(--success)' : 'var(--warn)';
  }
}

// ─────────────────────────────────────────────────────────────
// REAL: Health check — test all API connections
// ─────────────────────────────────────────────────────────────
async function loadHealthCheck() {
  const container = document.getElementById('apiStatusContainer');
  container.innerHTML = '<div style="padding:10px;color:var(--text2);font-size:.72rem">Testing connections...</div>';
  try {
    const data = await fetchJSON(`${API_BASE}/health`);
    const apiMap = [
      { key: 'indodax_public', name: 'Indodax Public' },
      { key: 'indodax_private', name: 'Indodax API Key' },
      { key: 'binance', name: 'Binance' },
      { key: 'dexscreener', name: 'DEX Screener' },
      { key: 'feargreed', name: 'Fear & Greed' },
      { key: 'telegram', name: 'Telegram Bot' },
      { key: 'claude', name: 'Claude AI' },
      { key: 'database', name: 'Database' },
    ];
    container.innerHTML = apiMap.map(a => {
      const s = data[a.key] || {};
      return `<div class="api-status">
        <span style="font-size:.78rem">${a.name}</span>
        <span class="${s.ok ? 'api-ok' : 'api-err'}">${s.ok ? 'OK' : (s.error || s.note || 'N/A')}</span>
      </div>`;
    }).join('');
  } catch (e) {
    container.innerHTML = `<div style="padding:10px;color:var(--danger);font-size:.72rem">Server offline</div>`;
  }
}

function updateSessionStatus(data) {
  const badge = document.getElementById('sessionStatusBadge');
  const note = document.getElementById('sessionStatusNote');
  const cutoffVal = document.getElementById('sessionCutoffVal');
  const beforeCutoffVal = document.getElementById('sessionScanBeforeCutoffVal');
  const dayVal = document.getElementById('sessionScanDayVal');
  if (!badge || !note || !cutoffVal || !beforeCutoffVal || !dayVal) return;

  if (!data) {
    badge.className = 'session-badge unknown';
    badge.textContent = 'Status tidak tersedia';
    note.textContent = 'Server aktif tetapi status sesi belum bisa dibaca.';
    cutoffVal.textContent = '--:-- WIB';
    beforeCutoffVal.textContent = '0';
    dayVal.textContent = '0';
    return;
  }

  const statusMap = {
    ACTIVE: { label: 'ACTIVE SESSION', cls: 'active' },
    NO_ACTIVE_SESSION: { label: 'NO ACTIVE SESSION', cls: 'inactive' },
    AWAITING_CUTOFF: { label: 'AWAITING CUTOFF', cls: 'awaiting' },
  };
  const view = statusMap[data.status] || { label: data.status || 'UNKNOWN', cls: 'unknown' };
  badge.className = `session-badge ${view.cls}`;
  badge.textContent = view.label;

  const beforeCutoff = Number(data.scan_count_before_cutoff || 0);
  const dayCount = Number(data.scan_count_day || 0);
  cutoffVal.textContent = `${data.cutoff_wib || '--:--'} WIB`;
  beforeCutoffVal.textContent = beforeCutoff.toLocaleString('id-ID');
  dayVal.textContent = dayCount.toLocaleString('id-ID');

  note.textContent = data.status === 'NO_ACTIVE_SESSION'
    ? `${data.note} Ini berarti sesi belum aktif, bukan sinyal market bearish.`
    : (data.note || 'Status sesi aktif.');
}

// ── Placeholder data (overwritten by real data on load) ─────
const SIGNALS = [
  { coin: 'SOL', signal: 'BUY', confidence: 78, action: 'TRADE', entry: '--', color: 'sig-buy' },
  { coin: 'DOGE', signal: 'BUY', confidence: 65, action: 'TRADE', entry: '--', color: 'sig-buy' },
  { coin: 'XRP', signal: 'WATCH', confidence: 52, action: 'WAIT', entry: '--', color: 'sig-watch' },
  { coin: 'BNB', signal: 'BUY', confidence: 71, action: 'TRADE', entry: '--', color: 'sig-buy' },
  { coin: 'SHIB', signal: 'VIRAL', confidence: 68, action: 'WATCH', entry: '--', color: 'sig-viral' },
];

const POSITIONS = [];
const TRADES = [];
const SIGNALS_LOG = [];

const VIRAL = [
  { level: 'EXTREME', cls: 'v-extreme', name: '...', social: '...', vol: '...', score: 0, warn: false },
];

const ACTIVITY = [
  { time: '--', icon: '&#x1F50D;', text: 'Waiting for ARIA agent data...' },
];

const HOLDINGS = [];

const NOTIFS = [
  { label: 'Signal Alerts (min conf: 60)', checked: true },
  { label: 'Trade Executions', checked: true },
  { label: 'Stop Loss Triggered', checked: true },
  { label: 'Daily Reports (07:00 WIB)', checked: true },
  { label: 'Circuit Breaker', checked: true },
  { label: 'Every Market Scan', checked: false },
];

const LEARNING_REPORTS = [
  { date: 'No reports yet', winRate: '--', pnl: '--', report: 'ARIA agent has not been started. Learning reports will appear after the agent is active and performs scans/trades.' },
];

// ── Render Functions ──────────────────────────────────────
function renderSignals() {
  const tbody = document.getElementById('signalTableBody');
  tbody.innerHTML = SIGNALS.map(s => `
    <tr>
      <td><strong style="font-family:var(--font-mono)">${s.coin}</strong></td>
      <td><span class="sig ${s.color}">${s.signal}</span></td>
      <td>
        <div style="font-family:var(--font-mono);font-size:.72rem">${s.confidence}/100</div>
        <div class="conf-bar"><div class="conf-fill" style="width:${s.confidence}%;background:${s.confidence > 70 ? 'var(--success)' : s.confidence > 55 ? 'var(--warn)' : 'var(--danger)'}"></div></div>
      </td>
      <td><button class="btn ${s.action === 'TRADE' ? 'btn-accent' : 'btn-ghost'} btn-sm">${s.action}</button></td>
      <td style="color:var(--text2);font-family:var(--font-mono);font-size:.68rem">${s.entry}</td>
    </tr>`).join('');
}

function renderPositions() {
  const container = document.getElementById('positionsContainer');
  if (POSITIONS.length === 0) {
    container.innerHTML = `<div style="text-align:center;padding:24px;color:var(--text3)">
      <div style="font-size:1.2rem;margin-bottom:4px">&#x1F4CA;</div>
      <div style="font-size:.78rem">No open positions</div>
      <div style="font-size:.65rem;margin-top:3px">Connecting to Indodax...</div>
    </div>`;
    return;
  }
  container.innerHTML = POSITIONS.map(p => `
    <div class="position-card">
      <div class="pos-header">
        <span class="pos-coin">${p.coin}</span>
        <span class="${p.pos ? 'pos-pnl-pos' : 'pos-pnl-neg'}">${p.pnl}</span>
      </div>
      <div class="pos-detail">
        Qty: ${p.qty}<br>
        Current: ${p.current}<br>
        Value: ${p.value}
      </div>
    </div>`).join('');
}

function renderViral() {
  document.getElementById('viralContainer').innerHTML = VIRAL.map(v => `
    <div class="viral-item">
      <span class="viral-level ${v.cls}">${v.level}</span>
      <div style="flex:1">
        <div class="viral-name">${v.name}</div>
        <div class="viral-stats">Social: ${v.social} | Vol: ${v.vol}</div>
        <div class="viral-score">Score: ${v.score}/100 ${v.warn ? '| Check rug pull!' : ''}</div>
      </div>
      <button class="btn btn-ghost btn-sm">Detail</button>
    </div>`).join('');
}

function renderActivity() {
  document.getElementById('activityLog').innerHTML = ACTIVITY.map(a => `
    <div class="activity-item">
      <span class="act-time">${a.time}</span>
      <span class="act-icon">${a.icon}</span>
      <span>${a.text}</span>
    </div>`).join('');
}

function renderTrades() {
  if (TRADES.length === 0) { updateEmptyTrades(); return; }
  document.getElementById('tradesTableBody').innerHTML = TRADES.map((t, i) => `
    <tr class="${t.profit ? 'row-profit' : t.stop ? 'row-loss' : ''}" onclick="openTradeModal(${i})" style="cursor:pointer">
      <td style="font-family:var(--font-mono)">${t.date}</td>
      <td style="font-family:var(--font-mono)">${t.time}</td>
      <td><strong style="font-family:var(--font-mono)">${t.pair}</strong></td>
      <td><span class="sig ${t.type.includes('SELL') ? 'sig-sell' : 'sig-buy'}">${t.type}</span></td>
      <td style="color:var(--text2);font-family:var(--font-mono)">${t.qty}</td>
      <td style="font-family:var(--font-mono)">${t.price}</td>
      <td style="font-family:var(--font-mono)">${t.total}</td>
      <td style="color:var(--text2)">${t.fee}</td>
      <td class="${t.profit ? 'green' : t.pnl === '--' ? 'gray' : 'red'}" style="font-family:var(--font-mono)">${t.pnl}${t.mode === 'paper' ? ' (paper)' : ''}</td>
    </tr>`).join('');
}

function renderSignalsLog() {
  if (SIGNALS_LOG.length === 0) {
    document.getElementById('signalsLogBody').innerHTML = `
      <tr><td colspan="6" style="text-align:center;padding:40px;color:var(--text2)">
        <div style="font-size:1.5rem;margin-bottom:6px">&#x1F3AF;</div>
        <div style="font-weight:600;margin-bottom:4px">No signal history yet</div>
        <div style="font-size:.7rem;color:var(--text3)">Signals will appear after ARIA agent is active.</div>
      </td></tr>`;
    return;
  }
  document.getElementById('signalsLogBody').innerHTML = SIGNALS_LOG.map(s => `
    <tr>
      <td style="color:var(--text2);font-family:var(--font-mono)">${s.time}</td>
      <td><strong style="font-family:var(--font-mono)">${s.coin}</strong></td>
      <td><span class="sig ${s.type.includes('BUY') ? 'sig-buy' : s.type.includes('SELL') ? 'sig-sell' : s.type.includes('VIRAL') ? 'sig-viral' : 'sig-watch'}">${s.type}</span></td>
      <td><div style="font-family:var(--font-mono);font-size:.72rem">${s.conf}/100</div><div class="conf-bar"><div class="conf-fill" style="width:${s.conf}%;background:${s.conf > 70 ? 'var(--success)' : 'var(--warn)'}"></div></div></td>
      <td><span class="sig ${s.action === 'TAKEN' ? 'sig-buy' : 'sig-watch'}">${s.action}</span></td>
      <td class="${s.outClass}">${s.outcome}</td>
    </tr>`).join('');
}

function renderHoldings() {
  const container = document.getElementById('holdingsContainer');
  if (HOLDINGS.length === 0) {
    container.innerHTML = `<div style="text-align:center;padding:16px;color:var(--text3);font-size:.75rem">Loading portfolio data...</div>`;
    return;
  }
  container.innerHTML = HOLDINGS.map(h => `
    <div class="holding-item">
      <div class="holding-left">
        <div class="holding-dot" style="background:${h.color}"></div>
        <div>
          <div style="font-weight:600;font-size:.8rem;font-family:var(--font-mono)">${h.name}</div>
          <div style="font-size:.65rem;color:var(--text3)">${h.pct}%${h.qty ? ' | ' + h.qty : ''}</div>
        </div>
      </div>
      <div style="font-family:var(--font-mono);font-weight:700;font-size:.78rem">${h.val}</div>
    </div>`).join('');
}

function renderLearning() {
  document.getElementById('learningContainer').innerHTML = LEARNING_REPORTS.map((r, i) => `
    <div class="report-row" onclick="toggleReport(${i})">
      <div>
        <div style="font-weight:600;font-size:.82rem">${r.date}</div>
        <div style="font-size:.65rem;color:var(--text3);margin-top:2px">Win Rate: ${r.winRate}</div>
      </div>
      <div style="display:flex;align-items:center;gap:12px">
        <span class="${r.pnl.startsWith && r.pnl.startsWith('+') ? 'green' : r.pnl.startsWith && r.pnl.startsWith('-') ? 'red' : 'gray'}" style="font-family:var(--font-mono);font-weight:700">${r.pnl}</span>
        <button class="btn btn-ghost btn-sm">View</button>
      </div>
    </div>
    <div class="report-detail" id="report-${i}">${r.report}</div>`).join('');
}

function toggleReport(i) {
  const el = document.getElementById('report-' + i);
  el.style.display = el.style.display === 'block' ? 'none' : 'block';
}

function renderNotifs() {
  document.getElementById('notifContainer').innerHTML = NOTIFS.map(n => `
    <div class="setting-row" style="padding:8px 0">
      <span class="setting-label" style="font-size:.78rem">${n.label}</span>
      <label class="toggle"><input type="checkbox" ${n.checked ? 'checked' : ''}><span class="slider"></span></label>
    </div>`).join('');
}

// ── Charts ─────────────────────────────────────────────────
function initPriceChart() {
  const labels = Array.from({ length: 24 }, (_, i) => i + ':00');
  const prices = [1560, 1558, 1555, 1562, 1570, 1568, 1575, 1590, 1595, 1600, 1610, 1605, 1615, 1625, 1630, 1620, 1628, 1635, 1640, 1638, 1642, 1645, 1640, 1642];
  new Chart(document.getElementById('priceChart'), {
    type: 'line', data: {
      labels, datasets: [{
        data: prices, borderColor: '#f97316', borderWidth: 2, fill: true,
        backgroundColor: (ctx) => { const g = ctx.chart.ctx.createLinearGradient(0, 0, 0, 200); g.addColorStop(0, 'rgba(249,115,22,.2)'); g.addColorStop(1, 'rgba(249,115,22,0)'); return g },
        tension: .4, pointRadius: 0
      }]
    },
    options: { responsive: true, maintainAspectRatio: false, plugins: { legend: { display: false } }, scales: { x: { ticks: { color: '#4f5d73', font: { size: 9, family: 'JetBrains Mono' } }, grid: { color: 'rgba(255,255,255,.03)' } }, y: { ticks: { color: '#4f5d73', font: { size: 9, family: 'JetBrains Mono' }, callback: v => v >= 1000 ? v / 1000 + 'K' : v }, grid: { color: 'rgba(255,255,255,.03)' } } } }
  });
}

let pieChartInstance = null;
function initPieChart() {
  if (pieChartInstance) pieChartInstance.destroy();
  const canvas = document.getElementById('pieChart');
  if (!canvas) return;
  if (HOLDINGS.length === 0) return;
  pieChartInstance = new Chart(canvas, {
    type: 'doughnut',
    data: { labels: HOLDINGS.map(h => h.name), datasets: [{ data: HOLDINGS.map(h => h.pct), backgroundColor: HOLDINGS.map(h => h.color), borderWidth: 0, hoverOffset: 4 }] },
    options: { responsive: true, maintainAspectRatio: false, cutout: '70%', plugins: { legend: { position: 'bottom', labels: { color: '#8896ab', font: { size: 10, family: 'Outfit' }, padding: 10 } } } }
  });
}

function initPnlChart() {
  const days = Array.from({ length: 7 }, (_, i) => { const d = new Date(); d.setDate(d.getDate() - 6 + i); return d.getDate() + '/' + String(d.getMonth() + 1).padStart(2, '0') });
  const vals = Array(7).fill(0);
  new Chart(document.getElementById('pnlChart'), {
    type: 'line',
    data: {
      labels: days, datasets: [
        { label: 'P&L %', data: vals, borderColor: '#10b981', borderWidth: 2, fill: true, backgroundColor: (ctx) => { const g = ctx.chart.ctx.createLinearGradient(0, 0, 0, 200); g.addColorStop(0, 'rgba(16,185,129,.2)'); g.addColorStop(1, 'rgba(16,185,129,0)'); return g }, tension: .4, pointRadius: 0 },
        { label: 'Target 10%', data: Array(7).fill(10), borderColor: '#f59e0b', borderWidth: 1, borderDash: [5, 5], fill: false, pointRadius: 0 }
      ]
    },
    options: { responsive: true, maintainAspectRatio: false, plugins: { legend: { labels: { color: '#8896ab', font: { size: 10, family: 'Outfit' } } } }, scales: { x: { ticks: { color: '#4f5d73', font: { size: 9, family: 'JetBrains Mono' }, maxTicksLimit: 8 }, grid: { color: 'rgba(255,255,255,.03)' } }, y: { ticks: { color: '#4f5d73', font: { size: 9, family: 'JetBrains Mono' }, callback: v => v + '%' }, grid: { color: 'rgba(255,255,255,.03)' } } } }
  });
}

// ── Tab Switching ─────────────────────────────────────────
let chartsInit = {};
function switchTab(name, btn) {
  document.querySelectorAll('.tab-content').forEach(t => t.classList.remove('active'));
  document.querySelectorAll('.nav-tab').forEach(b => b.classList.remove('active'));
  document.getElementById('tab-' + name).classList.add('active');
  btn.classList.add('active');
  if (name === 'portfolio' && !chartsInit.portfolio) {
    chartsInit.portfolio = true;
    setTimeout(() => { initPieChart(); initPnlChart(); }, 100);
  }
  if (name === 'settings') {
    loadHealthCheck();
    loadSettings();
  }
}

// ── Modal ─────────────────────────────────────────────────
function openTradeModal(i) {
  const t = TRADES[i];
  if (!t) return;
  document.getElementById('modalTitle').textContent = `Trade Detail -- ${t.pair}/IDR`;
  const sigBars = (t.signals || []).map(s => `
    <div class="signal-bar">
      <span style="min-width:120px;color:var(--text2);font-family:var(--font-mono)">${s.name}</span>
      <div style="flex:1;height:5px;background:var(--border);border-radius:3px">
        <div class="signal-bar-fill" style="width:${(s.score / s.max) * 100}%"></div>
      </div>
      <span style="min-width:40px;text-align:right;font-weight:600;font-family:var(--font-mono)">${s.score}/${s.max}</span>
    </div>`).join('');
  document.getElementById('modalContent').innerHTML = `
    <div class="modal-row"><span class="modal-key">Status</span><span>${t.stop ? 'Stop Loss' : 'Completed'}</span></div>
    <div class="modal-row"><span class="modal-key">Date</span><span>${t.date}/2026 ${t.time} WIB</span></div>
    <div class="modal-row"><span class="modal-key">Type</span><span>${t.type}</span></div>
    <div class="modal-row"><span class="modal-key">Quantity</span><span style="font-family:var(--font-mono)">${t.qty}</span></div>
    <div class="modal-row"><span class="modal-key">Price</span><span style="font-family:var(--font-mono)">${t.price}</span></div>
    <div class="modal-row"><span class="modal-key">Total</span><span style="font-family:var(--font-mono)">${t.total}</span></div>
    <div class="modal-row"><span class="modal-key">Mode</span><span>${t.mode === 'paper' ? 'Paper Trading' : 'Live Trading'}</span></div>
    <div class="modal-row"><span class="modal-key">Confidence</span><span style="color:var(--accent);font-weight:700;font-family:var(--font-mono)">${t.conf}/100</span></div>
    <div style="margin-top:10px;font-family:var(--font-mono);font-size:.6rem;font-weight:600;color:var(--text3);text-transform:uppercase;letter-spacing:1px">ARIA Reasoning</div>
    <div class="modal-reasoning">${t.reason}</div>
    ${sigBars}`;
  document.getElementById('tradeModal').classList.add('open');
}

function closeModal(e) {
  if (e.target === document.getElementById('tradeModal'))
    document.getElementById('tradeModal').classList.remove('open');
}

// ── Export CSV ────────────────────────────────────────────
function exportCSV() {
  if (TRADES.length === 0) { alert('No trades to export.'); return; }
  const rows = [['Date', 'Time', 'Pair', 'Type', 'Qty', 'Price', 'Total', 'Fee', 'P&L', 'Mode'],
  ...TRADES.map(t => [t.date, t.time, t.pair, t.type, t.qty, t.price, t.total, t.fee, t.pnl, t.mode])];
  const csv = rows.map(r => r.join(',')).join('\n');
  const a = document.createElement('a');
  a.href = 'data:text/csv,' + encodeURIComponent(csv);
  a.download = 'ARIA_trades_' + new Date().toISOString().slice(0, 10) + '.csv';
  a.click();
}

// ═══════════════════════════════════════════════════════════
// SETTINGS: Load / Save / Toggle handlers
// ═══════════════════════════════════════════════════════════
let settingsLoaded = false;

async function loadSettings() {
  try {
    const settings = await fetchJSON(`${API_BASE}/settings`);
    if (!settings) return;

    // Boolean toggles
    const autoTrade = document.getElementById('autoTrade');
    if (autoTrade) autoTrade.checked = (settings.AUTO_TRADE_ENABLED || '').toLowerCase() === 'true';

    const paperTrade = document.getElementById('paperTrade');
    if (paperTrade) paperTrade.checked = (settings.PAPER_TRADING || '').toLowerCase() === 'true';

    const scaleIn = document.getElementById('scaleIn');
    if (scaleIn) scaleIn.checked = (settings.SCALE_IN_ENABLED || '').toLowerCase() === 'true';

    // Numeric inputs
    const numFields = {
      'RISK_PCT_PER_TRADE': 'setting-RISK_PCT_PER_TRADE',
      'DAILY_LOSS_LIMIT_PCT': 'setting-DAILY_LOSS_LIMIT_PCT',
      'ATR_MULTIPLIER': 'setting-ATR_MULTIPLIER',
      'SCAN_INTERVAL_MINUTES': 'setting-SCAN_INTERVAL_MINUTES',
      'TOTAL_CAPITAL_IDR': 'setting-TOTAL_CAPITAL_IDR',
    };
    for (const [key, elId] of Object.entries(numFields)) {
      const el = document.getElementById(elId);
      if (el && settings[key] !== undefined) {
        el.value = settings[key];
      }
    }

    settingsLoaded = true;
  } catch (e) {
    console.warn('Failed to load settings:', e.message);
  }
}

async function saveSetting(key, value) {
  try {
    const resp = await fetch(`${API_BASE}/settings`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ [key]: value }),
    });
    const data = await resp.json();
    if (data.ok) {
      showToast(`${key} = ${value}`);
    } else {
      showToast('Failed to save: ' + (data.error || 'Unknown error'), true);
    }
    return data;
  } catch (e) {
    showToast('Server error: ' + e.message, true);
    return null;
  }
}

async function saveAllSettings() {
  const btn = document.getElementById('saveSettingsBtn');
  if (btn) { btn.textContent = 'Saving...'; btn.disabled = true; }

  const updates = {};

  // Toggles
  const autoTrade = document.getElementById('autoTrade');
  if (autoTrade) updates.AUTO_TRADE_ENABLED = autoTrade.checked ? 'true' : 'false';
  const paperTrade = document.getElementById('paperTrade');
  if (paperTrade) updates.PAPER_TRADING = paperTrade.checked ? 'true' : 'false';
  const scaleIn = document.getElementById('scaleIn');
  if (scaleIn) updates.SCALE_IN_ENABLED = scaleIn.checked ? 'true' : 'false';

  // Numeric inputs
  document.querySelectorAll('.num-input[data-setting]').forEach(el => {
    const key = el.dataset.setting;
    if (key && el.value) updates[key] = el.value;
  });

  try {
    const resp = await fetch(`${API_BASE}/settings`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(updates),
    });
    const data = await resp.json();
    if (data.ok) {
      showToast('Settings saved successfully');
    } else {
      showToast('Failed to save settings', true);
    }
  } catch (e) {
    showToast('Server error: ' + e.message, true);
  }

  if (btn) { btn.textContent = 'Save Changes'; btn.disabled = false; }
}

// ── Toggle event handlers (instant save on toggle) ──────────
function setupToggleHandlers() {
  // Auto Trade toggle
  const autoTrade = document.getElementById('autoTrade');
  if (autoTrade) {
    autoTrade.addEventListener('change', (e) => {
      saveSetting('AUTO_TRADE_ENABLED', e.target.checked ? 'true' : 'false');
    });
  }

  // Paper Trading toggle
  const paperTrade = document.getElementById('paperTrade');
  if (paperTrade) {
    paperTrade.addEventListener('change', (e) => {
      saveSetting('PAPER_TRADING', e.target.checked ? 'true' : 'false');
    });
  }

  // Scale-In toggle
  const scaleIn = document.getElementById('scaleIn');
  if (scaleIn) {
    scaleIn.addEventListener('change', (e) => {
      saveSetting('SCALE_IN_ENABLED', e.target.checked ? 'true' : 'false');
    });
  }
}

// ═══════════════════════════════════════════════════════════
// NOTIFICATIONS: Bell dropdown panel
// ═══════════════════════════════════════════════════════════
let notificationsCache = [];

function toggleNotifPanel(event) {
  event.stopPropagation();
  const dd = document.getElementById('notifDropdown');
  if (!dd) return;
  const isOpen = dd.classList.contains('open');
  if (isOpen) {
    dd.classList.remove('open');
  } else {
    dd.classList.add('open');
    loadNotifications();
  }
}

async function loadNotifications() {
  const list = document.getElementById('notifList');
  const badge = document.getElementById('notifBadge');
  const count = document.getElementById('notifCount');

  try {
    const data = await fetchJSON(`${API_BASE}/notifications`);
    if (!data || !data.notifications) {
      list.innerHTML = '<div class="notif-empty">No notifications yet</div>';
      if (badge) badge.textContent = '0';
      if (count) count.textContent = '0 items';
      return;
    }

    notificationsCache = data.notifications;
    const total = data.notifications.length;

    if (badge) badge.textContent = total > 99 ? '99+' : total;
    if (count) count.textContent = total + ' item' + (total !== 1 ? 's' : '');

    if (total === 0) {
      list.innerHTML = '<div class="notif-empty">No notifications yet</div>';
      return;
    }

    list.innerHTML = data.notifications.slice(0, 15).map(n => {
      const timeStr = n.time ? new Date(n.time).toLocaleTimeString('id-ID', { hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Jakarta' }) : '--:--';
      return `<div class="notif-item">
        <span class="notif-icon">${n.icon || '&#x1F514;'}</span>
        <div class="notif-body">
          <div class="notif-title">${n.title || 'Notification'}</div>
          <div class="notif-detail">${n.detail || ''}</div>
          <div class="notif-time">${timeStr} WIB</div>
        </div>
      </div>`;
    }).join('');

  } catch (e) {
    list.innerHTML = '<div class="notif-empty">Unable to load notifications</div>';
    if (badge) badge.textContent = '0';
  }
}

// Load notification count on startup (non-blocking)
async function loadNotificationCount() {
  try {
    const data = await fetchJSON(`${API_BASE}/notifications`);
    const badge = document.getElementById('notifBadge');
    if (data && data.notifications && badge) {
      const total = data.notifications.length;
      badge.textContent = total > 99 ? '99+' : total;
    }
  } catch (_) {}
}

// ── Init ──────────────────────────────────────────────────
document.addEventListener('DOMContentLoaded', () => {
  // Render placeholders
  renderSignals();
  renderPositions();
  renderViral();
  renderActivity();
  renderTrades();
  renderSignalsLog();
  renderHoldings();
  renderLearning();
  renderNotifs();
  initPriceChart();

  // Setup settings toggle handlers
  setupToggleHandlers();

  // Fetch REAL data from server
  loadDashboardData();

  // Load notification count
  loadNotificationCount();

  // Auto-refresh every 10 seconds for near-realtime
  setInterval(loadDashboardData, 10000);
  // Refresh notification count every 30 seconds
  setInterval(loadNotificationCount, 30000);

  // ── SSE: Server-Sent Events for instant updates ─────────
  try {
    const evtSource = new EventSource('/api/events');
    evtSource.onmessage = (e) => {
      try {
        const data = JSON.parse(e.data);
        if (data.type === 'trade' || data.type === 'signal' || data.type === 'scan') {
          loadDashboardData(); // Instant refresh on new activity
        }
      } catch (_) {}
    };
    evtSource.onerror = () => {
      // SSE disconnected — polling still works as fallback
      console.log('SSE reconnecting...');
    };
  } catch (_) {
    // SSE not supported — polling handles it
  }
});
