# 🤖 ARIA AI Trading Agent — Panduan Lengkap

> **Antigravity Platform** | Versi 2.3 | Bahasa: Indonesia

---

## Daftar Isi

1. [Apa itu ARIA?](#1-apa-itu-aria)
2. [Arsitektur Sistem](#2-arsitektur-sistem)
3. [Syarat & Instalasi](#3-syarat--instalasi)
4. [Setup API Keys](#4-setup-api-keys)
5. [Konfigurasi Parameter & Risk Profile](#5-konfigurasi-parameter--risk-profile)
6. [Menjalankan ARIA](#6-menjalankan-aria)
7. [Mode Trading](#7-mode-trading)
8. [Cara ARIA Menganalisa Market (v2.2)](#8-cara-aria-menganalisa-market-v22)
9. [Manajemen Risiko (v2.2)](#9-manajemen-risiko-v22)
10. [Eksekusi Trade — Limit Order & Scale-In](#10-eksekusi-trade--limit-order--scale-in)
11. [Kalender Berita & News Gate](#11-kalender-berita--news-gate)
12. [Analytics & Performance Monitoring](#12-analytics--performance-monitoring)
13. [Backtesting Engine](#13-backtesting-engine)
14. [Notifikasi Telegram](#14-notifikasi-telegram)
15. [Dashboard](#15-dashboard)
16. [Laporan Harian & Learning](#16-laporan-harian--learning)
17. [Troubleshooting](#17-troubleshooting)
18. [Market Intelligence Engine (v2.2)](#18-market-intelligence-engine-v22)
19. [Workflow Engine (v2.2)](#19-workflow-engine-v22)
20. [Structured Logging & Observability (v2.2)](#20-structured-logging--observability-v22)
21. [Keamanan](#21-keamanan)
22. [Skill & Capability Scorecard](#skill--capability-scorecard-v22)

---

## What's New in v2.3

| Fitur Baru | Modul | Deskripsi |
|------------|-------|-----------|
| **100% Free APIs** | `aria_market.py` | CoinGecko & LunarCrush dihapus — semua data dari Binance Public API (gratis, tanpa API key) |
| **Binance Price Engine** | `aria_market.py` | Harga, volume, 24h change, trending — 1 API call untuk semua koin |
| **USDT/IDR Converter** | `aria_market.py` | Auto-convert harga USDT ke IDR via Indodax `usdtidr` ticker (cache 5 menit) |
| **Zero Paid Dependencies** | Semua modul | Hanya butuh: Indodax key (trading), Telegram (notif), Claude (opsional AI) |

### v2.2 Features (included)

| Fitur | Modul | Deskripsi |
|-------|-------|-----------|
| **Market Intelligence Engine** | `aria_intelligence.py` | Composite score 0-100 dari 9 komponen berbobot (funding, OI, orderbook, whale, social, correlation, liquidity, funding trend, F&G) |
| **Binance Data Integration** | `aria_market.py` | Order book spot, futures open interest, funding rate history — tanpa API key |
| **Workflow Engine** | `aria_workflow.py` | State machine (PENDING→RUNNING→SUCCESS/FAILED), retry otomatis, event tracking, consecutive failure alerts |
| **Structured Logging** | `aria_logging.py` | Correlation IDs per scan cycle, per-module log levels, DB persistence, error aggregation, pattern detection |
| **MI Signal Integration** | `aria_signals.py` | MI composite score mengubah sinyal ±8 pts (menggantikan ad-hoc ±5 pts lama) |
| **Enhanced Health Monitor** | `aria_monitor.py` | Workflow status, MI dashboard, error aggregation, slow operation tracking |

---

## 1. Apa itu ARIA?

**ARIA** (Adaptive Risk-Intelligent Agent) adalah sistem trading cryptocurrency otomatis berbasis AI yang:

- 📡 **Multi-sumber data** — Binance, Indodax, DEX Screener, Fear & Greed, CryptoCompare News (100% gratis)
- 🔍 **Analisa Multi-Timeframe (MTF)** — 4H strategis + 1H taktis, deteksi konfirmasi trend
- 📊 **Indikator lengkap** — RSI, Bollinger Bands, MACD, EMA, ADX, Stochastic, ATR, Support/Resistance
- 📉 **Volume Divergence** — deteksi breakout lemah (harga naik tapi volume turun)
- 🌍 **Deteksi Regime** — TRENDING / RANGING / VOLATILE / TRANSITION
- 🦠 **Deteksi koin viral** — Social spike, new DEX tokens, whale accumulation
- 🛡️ **Risk Management canggih** — Van Tharp sizing, Kelly Criterion, ATR stop loss, trailing stop
- 🔒 **Risk Profiles** — Conservative / Normal / Aggressive (pilih via `.env`)
- 🔄 **Auto-Adjust Risk%** — otomatis kurangi exposure saat edge melemah
- 📋 **Limit Orders** — masuk harga lebih baik saat dekat resistance
- 🔁 **Scale-In** — bagi posisi 3 tranche, masuk bertahap saat harga dip
- 📰 **News Gate** — skip trading atau kurangi posisi saat ada berita besar
- 🤖 **Eksekusi otomatis** — Buy/sell di Indodax (paper atau live)
- 📊 **Analytics** — Sharpe, Sortino, Max Drawdown, Profit Factor, Risk of Ruin
- 🧪 **Backtesting** — test strategi di data historis sebelum live
- 🧠 **Belajar setiap hari** — hitung akurasi sinyal, adjust parameter
- 📲 **Notifikasi Telegram** — sinyal, trade, laporan, auto-adjust alert
- 🧩 **Market Intelligence Engine** — composite score 0-100 dari 9 komponen berbobot (v2.2)
- 🔄 **Workflow Engine** — state machine, retry otomatis, event tracking, consecutive failure alerts (v2.2)
- 📝 **Structured Logging** — correlation ID, per-module log level, error aggregation, performance timing (v2.2)
- 📈 **Binance Data Integration** — order book, open interest, funding rate history (v2.2)
- ⏰ **Berjalan 24/7** — tanpa harus buka browser atau monitor

---

## 2. Arsitektur Sistem

```
┌──────────────────────────────────────────────────────────────┐
│                    ARIA v2.3 Architecture                     │
│                                                              │
│  aria_agent.py  ←── Orchestrator 24/7                       │
│       │                                                      │
│  ┌────┴────────────────────────────────────────────────┐     │
│  │ CORE TRADING                                        │     │
│  │  aria_market.py       → Binance + Indodax + News     │     │
│  │  aria_signals.py      → MTF Analysis + MI scoring   │     │
│  │  aria_risk.py         → Profiles + Auto-Adjust      │     │
│  │  aria_trader.py       → Limit Orders + Scale-In     │     │
│  │  aria_intelligence.py → MI Engine (9 components) NEW │     │
│  ├──────────────────────────────────────────────────────┤     │
│  │ ANALYTICS & LEARNING                                │     │
│  │  aria_analytics.py    → Sharpe/MDD/RoR/Grade        │     │
│  │  aria_learning.py     → Signal accuracy tracking     │     │
│  │  aria_backtest.py     → Historical simulation        │     │
│  ├──────────────────────────────────────────────────────┤     │
│  │ INFRASTRUCTURE (v2.2)                               │     │
│  │  aria_workflow.py     → Workflow engine + retries NEW │     │
│  │  aria_logging.py      → Structured logs + corr IDs NEW│    │
│  │  aria_monitor.py      → Health monitoring + dashboard │     │
│  └────────────────────┬─────────────────────────────────┘     │
│                       ↓                                      │
│                  aria.db (SQLite)                            │
│                       ↓                                      │
│  server.js → Dashboard (browser http://localhost:3000)       │
└──────────────────────────────────────────────────────────────┘
```

**File-file utama (13 modul):**

| File | Fungsi |
|------|--------|
| `aria_agent.py` | Orchestrator utama — scan, decide, execute, schedule (v2.2) |
| `aria_market.py` | Fetch data: Binance (harga/volume/trending), Indodax (OHLCV/IDR), News, Binance derivatives |
| `aria_signals.py` | Analisa teknikal MTF, scoring, regime, divergence, MI integration |
| `aria_risk.py` | Risk profiles, position sizing, circuit breaker, auto-adjust |
| `aria_trader.py` | Eksekusi order: market, limit, scale-in management |
| `aria_intelligence.py` | **BARU v2.2** — Market Intelligence Engine, composite score 9 komponen |
| `aria_analytics.py` | Sharpe, Sortino, Max Drawdown, Profit Factor, Risk of Ruin |
| `aria_backtest.py` | Backtesting engine menggunakan data historis Indodax |
| `aria_learning.py` | Akurasi sinyal, laporan harian, Claude AI reasoning |
| `aria_workflow.py` | **BARU v2.2** — Workflow engine, state machine, retry, events |
| `aria_logging.py` | **BARU v2.2** — Structured logging, correlation IDs, error aggregation |
| `aria_monitor.py` | Health monitoring, workflow dashboard, MI dashboard (v2.0) |
| `aria_setup.py` | Setup wizard untuk API keys dan .env |

---

## 3. Syarat & Instalasi

### Software yang Dibutuhkan

| Software | Versi | Download |
|----------|-------|----------|
| Python | 3.10+ | https://python.org/downloads |
| Node.js | 18+ | https://nodejs.org |

### Cek Instalasi

```powershell
python --version       # Python 3.10 atau lebih baru
node --version         # v18 atau lebih baru
```

### Install Dependencies

```powershell
cd "d:\antigravity file project\trading"

# Install Python libraries
pip install -r requirements.txt

# Install Node.js libraries (untuk dashboard)
npm install
```

---

## 4. Setup API Keys

### Langkah 1: Jalankan Setup Wizard

```powershell
python aria_setup.py
```

### API Keys yang Dibutuhkan

#### 🔴 Wajib (untuk trading live)

**Indodax API Key**
1. Login ke https://indodax.com → Profil → API → Buat API Key Baru
2. ⚠️ **JANGAN centang izin WITHDRAW** — hanya centang Trading
3. Copy API Key dan Secret Key

#### 🟡 Sangat Disarankan

| API | Kegunaan | Link |
|-----|----------|------|
| Telegram Bot | Notifikasi semua event penting | @BotFather |
| Claude AI | AI reasoning untuk penjelasan sinyal | https://console.anthropic.com |

#### 🟢 Opsional

| API | Kegunaan |
|-----|----------|
| CryptoCompare API Key | Rate limit news API lebih tinggi |

> **Note v2.3:** CoinGecko dan LunarCrush sudah dihapus. Semua data harga/volume/trending sekarang dari **Binance Public API** (gratis, tanpa API key). Social sentiment digantikan oleh Fear & Greed Index (gratis).

---

## 5. Konfigurasi Parameter & Risk Profile

### Risk Profile (v2.1)

Pilih profil risiko via `.env`:

```env
RISK_PROFILE=normal        # conservative | normal | aggressive
```

| Parameter | Conservative | Normal | Aggressive |
|-----------|-------------|--------|------------|
| Risk per trade | 1.0% | 1.5% | 2.5% |
| Max posisi | 6% modal | 10% modal | 15% modal |
| Cash buffer | 50% | 40% | 25% |
| Daily loss limit | 3% | 5% | 8% |
| Max posisi terbuka | 2 | 3 | 5 |
| Min confidence score | 65 | 60 | 55 |
| Min probability | 60% | 55% | 50% |

> **Saran:** Mulai dengan `conservative`, upgrade ke `normal` setelah 7 hari paper trading profitable.

### Fine-Tuning Individual (Override Profile)

Nilai di bawah ini **override** profile setting jika diisi:

```env
# Trading Core
TOTAL_CAPITAL_IDR=500000       # Modal total (IDR)
SCAN_INTERVAL_MINUTES=15       # Frekuensi scan market
PAPER_TRADING=true             # true = simulasi, false = live
AUTO_TRADE_ENABLED=false       # true = otomatis, false = perlu approve Telegram

# Risk (override profile jika diisi)
RISK_PCT_PER_TRADE=1.5         # % modal yang dirisikokan per trade
MAX_POSITION_SIZE_PCT=10       # Max posisi per trade (% modal)
STOP_LOSS_PCT=20               # Stop loss fallback (%)
TAKE_PROFIT_1_PCT=30           # Target profit tier 1
TAKE_PROFIT_2_PCT=50           # Target profit tier 2
DAILY_LOSS_LIMIT_PCT=5         # Circuit breaker aktif di loss % ini
WEEKLY_LOSS_LIMIT_PCT=10       # Circuit breaker mingguan
MAX_OPEN_POSITIONS=3           # Maks posisi terbuka bersamaan
MIN_CONFIDENCE_SCORE=60        # Min score sinyal (0-100)
CASH_BUFFER_PCT=40             # Selalu pegang IDR cash minimal (%)

# ATR & Trailing Stop
ATR_SL_MULTIPLIER=2.0          # 2× ATR untuk stop loss
ATR_TRAILING_MULT=1.5          # 1.5× ATR untuk trailing stop

# Limit Order
LIMIT_ORDER_BUFFER_PCT=1.5     # % di bawah resistance untuk limit order
LIMIT_ORDER_TIMEOUT_MIN=60     # Cancel limit order setelah N menit jika tidak terisi

# Scale-In
SCALE_IN_ENABLED=true          # true = split order jadi 3 tranche

# News Gate
# (API key opsional untuk rate limit lebih tinggi)
CRYPTOCOMPARE_API_KEY=

# Analytics
ANALYTICS_PERIOD_DAYS=30       # Periode analisis performa

# Notifications
DAILY_REPORT_HOUR_WIB=7        # Jam laporan harian (WIB)
TG_MANUAL_APPROVE_ABOVE=100000 # Minta approve Telegram untuk trade > Rp ini
```

### Konfigurasi Baru v2.2

```env
# ── Structured Logging ────────────────────────────────────────
LOG_LEVEL=INFO                        # Global default log level
LOG_LEVEL_MARKET=DEBUG                # Per-module override (opsional)
LOG_LEVEL_SIGNALS=INFO                # Per-module override (opsional)
LOG_LEVEL_TRADER=WARNING              # Per-module override (opsional)
LOG_RETENTION_DAYS=30                 # Auto-cleanup log entries lama
LOG_TO_DB=true                        # Simpan structured logs ke SQLite

# ── Workflow Engine ───────────────────────────────────────────
WORKFLOW_SCAN_TIMEOUT_SEC=120         # Max detik untuk scan cycle
WORKFLOW_REPORT_TIMEOUT_SEC=60        # Max detik untuk daily report
WORKFLOW_MAX_RETRIES=2                # Retry workflow gagal N kali
WORKFLOW_ALERT_CONSECUTIVE_FAILURES=3 # Alert Telegram setelah N gagal berturut

# ── Market Intelligence Engine ────────────────────────────────
MI_ENABLED=true                       # Master switch MI engine
MI_BINANCE_ORDERBOOK=true             # Binance spot order book depth
MI_OPEN_INTEREST=true                 # Binance futures open interest
MI_FUNDING_TREND=true                 # Funding rate trend analysis
MI_CROSS_CORRELATION=true             # BTC-alts correlation detection
MI_LIQUIDITY_DEPTH=true               # 2% depth liquidity analysis
```

---

## 6. Menjalankan ARIA

### Terminal 1 — Dashboard (opsional)

```powershell
npm start
# Buka: http://localhost:3000
```

### Terminal 2 — Python Agent

```powershell
# Dry run — scan & analisa saja, TIDAK ada order sama sekali
python aria_agent.py --dry-run

# Paper trading — simulasi trade, tidak ada uang asli
python aria_agent.py --paper

# Live trading (pastikan paper profitable dulu!)
python aria_agent.py

# Debug mode (output detail)
python aria_agent.py --debug
```

### Menghentikan ARIA

```
Ctrl + C
```

ARIA akan shutdown gracefully dan kirim notifikasi Telegram.

### Menjalankan 24/7 di Background (Windows)

```powershell
# Opsi 1: PowerShell background job
Start-Job -ScriptBlock { python aria_agent.py } -WorkingDirectory "d:\antigravity file project\trading"

# Opsi 2: Buat aria.bat
# @echo off
# cd /d "d:\antigravity file project\trading"
# python aria_agent.py

# Opsi 3: Windows Task Scheduler
# Action > Create Basic Task > Daily > Start Program: python
# Arguments: aria_agent.py
# Start in: d:\antigravity file project\trading
```

---

## 7. Mode Trading

### 📝 Paper Trading (Default — WAJIB untuk pemula)

- Trade disimulasikan, tidak ada uang asli
- Balance virtual sesuai `TOTAL_CAPITAL_IDR`
- Akurasi diukur sama persis seperti live
- Scale-in, limit order, semua fitur aktif seperti live

**Kapan upgrade ke live?**
- Paper trading ≥ 7 hari
- Win rate ≥ 55%
- Backtest ROI positif (`python aria_backtest.py`)
- Circuit breaker tidak pernah triggered

### 🔴 Live Trading

1. Set `PAPER_TRADING=false` di `.env`
2. Set `AUTO_TRADE_ENABLED=false` dulu (require Telegram approval)
3. Pastikan Indodax API key dikonfigurasi
4. Test dengan modal kecil (Rp 100.000–500.000)

### 👤 Manual Approval Mode

- `AUTO_TRADE_ENABLED=false`
- Setiap sinyal dikirim ke Telegram, ARIA menunggu eksekusi manual
- Direkomendasikan untuk fase awal live trading

---

## 8. Cara ARIA Menganalisa Market (v2.2)

### Scan Cycle (setiap 15 menit)

```
 1. [WORKFLOW] Generate correlation ID + create workflow run record
 2. Fetch market data (Binance + Indodax + DEX + Fear & Greed + News) — 100% gratis
    → Binance: harga, volume, trending, order book, OI, funding rate (tanpa API key)
    → Indodax: USDT/IDR rate, OHLCV candles, order book IDR
 3. CEK berita — news gate aktif? (kurangi size jika ada berita besar)
 4. Analisa teknikal MTF (4H + 1H per coin)
 5. Deteksi regime market (TRENDING / RANGING / VOLATILE / TRANSITION)
 6. Hitung technical score (0-100) + probabilitas sinyal
 7. [MI ENGINE] Hitung Market Intelligence composite score (9 komponen)
    → Apply signal adjustment (+8 to -8 pts) berdasarkan MI score (NEW v2.2)
 8. CEK volume divergence (bearish/bullish)
 9. Cek trailing stop semua posisi open
10. Eksekusi pending scale-in tranches (T2, T3)
11. Validasi circuit breaker + position sizing
12. Eksekusi via smart_buy() (limit/market + scale-in)
13. [LOG] Catat ke DB + structured logs dengan correlation ID
14. [ERROR] Check error patterns, alert jika recurring (NEW v2.2)
15. Notifikasi Telegram
16. [WORKFLOW] Update workflow state → SUCCESS/FAILED
```

### Multi-Timeframe Analysis (MTF)

ARIA menggunakan dua timeframe secara bersamaan:

| Timeframe | Peran | Bobot |
|-----------|-------|-------|
| **4H** | Strategic trend (arah besar) | 40% |
| **1H** | Tactical entry (timing masuk) | 60% |

**Aturan konfirmasi:** BUY hanya valid jika 4H juga **BULLISH**. Signal 1H yang kuat tapi 4H bearish = WATCH saja, tidak BUY.

### Indikator yang Digunakan

| Indikator | Kondisi BUY | Maks Poin |
|-----------|-------------|-----------|
| RSI(14) | < 30 = 25pts, < 40 = 18pts, > 75 = −12pts | ±25 |
| Stochastic %K/%D | Oversold = 15pts, K cross D up = 10pts, Overbought = −8pts | ±15 |
| Volume Spike vs MA7 | ≥ 3× = 20pts, ≥ 2.3× = 15pts, ≥ 1.5× = 10pts | +20 |
| **Volume Divergence** | Bearish (harga ↑ vol ↓) = −12pts, Bullish (harga ↓ vol ↓) = +8pts | ±12 |
| Bollinger Band %B | < 10% = 15pts, < 25% = 10pts, > 90% = −8pts | ±15 |
| EMA20 vs EMA50 | EMA20 > EMA50 (uptrend) = 10pts | +10 |
| MACD Crossover | Bullish crossover = 10pts | +10 |
| ADX (Trend Strength) | ADX > 25 + DI+ > DI− = 5pts | +5 |
| Dekat Support (S/R) | Price near S/R support zone = 5pts | +5 |

**Score:** ≥ 60 → BUY (dapat dikonfigurasi via `MIN_CONFIDENCE_SCORE`)

### Volume Divergence (v2.1)

Deteksi ketidaksesuaian antara harga dan volume:

```
Bearish Divergence: Harga buat NEW HIGH tapi volume TURUN
→ Breakout lemah, kemungkinan reversal → PENALTY -12 pts

Bullish Divergence: Harga buat NEW LOW tapi volume TURUN
→ Tidak ada panic selling, potensi bottom → BONUS +8 pts
```

Juga tampil di notifikasi Telegram: `⚠️VOLDIV` atau `💡VOLDIV`.

### Market Regime Detection

| Regime | Kondisi | Dampak ke Trading |
|--------|---------|-------------------|
| **TRENDING** | ADX > 25 | Normal trading |
| **RANGING** | ADX rendah, harga di antara S/R | Mean reversion setup |
| **VOLATILE** | ATR sangat tinggi | BUY diblokir sementara |
| **TRANSITION** | EMA sedang crossover | Wait & watch |

### Support & Resistance Otomatis

ARIA mendeteksi zona S/R dari swing highs/lows 30 bar terakhir:
- `near_support` → bonus skor (beli dekat bawah = R/R bagus)
- `near_resistance` → trigger limit order (masuk lebih murah)

---

## 9. Manajemen Risiko (v2.2)

### Van Tharp Position Sizing (Primary)

```
Risk Amount  = Equity × RISK_PCT_PER_TRADE
SL Distance  = Entry Price − Stop Loss Price
Position Qty = Risk Amount / SL Distance
```

Ketika equity menyusut, ukuran posisi otomatis menyusut → melindungi dari risk of ruin.

### Kelly Criterion (Secondary Sanity Check)

```
f* = (p × b − q) / b    (Half-Kelly)
p = win rate historis dari DB
b = risk:reward ratio historis
```

ARIA mengambil yang **lebih kecil** antara Van Tharp dan Half-Kelly.

### ATR-Based Stop Loss (Dinamis)

```
Stop Loss = Entry − (ATR_SL_MULTIPLIER × ATR)
```

- Coin besar (BTC/ETH): multiplier 2.0×
- Meme coins (DOGE/SHIB/PEPE): multiplier 3.0× (lebih lebar)
- Hard cap: max −20% dari entry

### ATR Trailing Stop

Setelah posisi dibuka, trailing stop menyertai harga ke atas:

```
Trail Level = Peak Price − (ATR_TRAILING_MULT × ATR)
```

- Tidak pernah bergerak ke bawah
- Jika harga turun ke trail level → SELL otomatis
- Pending scale-in tranches langsung di-cancel

### Circuit Breaker (4 Level)

| Level | Trigger | Dampak |
|-------|---------|--------|
| L1 — Daily Loss | Loss > `DAILY_LOSS_LIMIT_PCT` dalam sehari | PAUSED (stop semua trade hari ini) |
| L2 — Weekly Loss | Loss > `WEEKLY_LOSS_LIMIT_PCT` dalam 7 hari | CONSERVATIVE (ukuran ×0.5) |
| L3 — Volatile Regime | 3+ coin dalam VOLATILE regime | CONSERVATIVE (ukuran ×0.5) |
| L4 — Over-Exposed | Total exposure > 30% equity | NO_NEW_POSITIONS |

### Auto-Adjust Risk% (v2.1)

Setiap Minggu, ARIA menganalisa performa dan otomatis menyesuaikan `RISK_PCT_PER_TRADE`:

| Kondisi | Tindakan |
|---------|----------|
| Max Drawdown > 25% | Kurangi risk 50% (darurat) |
| Rolling Sharpe < 0 selama 7+ hari | Kurangi risk 25% |
| Expectancy < 0 (edge hilang) | Kurangi risk 30% |
| Rolling Sharpe > 1.0 selama 7+ hari | Naikkan risk 10% |

Multiplier berkisar **0.25× – 1.0×** dari profil base. Kirim notifikasi Telegram saat berubah.

---

## 10. Eksekusi Trade — Limit Order & Scale-In

### Limit Order (v2.1)

Saat sinyal BUY aktif dan harga dekat resistance:

```
Normal      → Market order (masuk harga sekarang)
Dekat Res   → Limit order di bawah resistance 1.5%
```

Keuntungan: harga masuk lebih baik jika harga sempat dip sebelum breakout.

```env
LIMIT_ORDER_BUFFER_PCT=1.5     # % di bawah resistance
LIMIT_ORDER_TIMEOUT_MIN=60     # Cancel jika tidak terisi dalam 60 menit
```

### Scale-In / Scale-Out (v2.1)

ARIA membagi setiap BUY menjadi 3 tranche:

| Tranche | Porsi | Trigger |
|---------|-------|---------|
| T1 | 50% | Langsung saat sinyal muncul |
| T2 | 30% | Harga turun −2% dari entry |
| T3 | 20% | Harga turun −4% dari entry |

- T1 dieksekusi langsung via `smart_buy()`
- T2 & T3 disimpan di database, dicek setiap scan
- Jika trailing stop terpicu sebelum T2/T3 → tranche otomatis dibatalkan

> **Manfaat:** Rata-rata harga beli lebih baik jika harga dip setelah entry pertama.

```env
SCALE_IN_ENABLED=true   # false untuk matikan fitur ini
```

---

## 11. Kalender Berita & News Gate

ARIA mengambil berita terbaru dari CryptoCompare News API dan memeriksa apakah ada berita berdampak besar.

### Kategori Berita High-Impact

```
Regulasi  : SEC, ban, lawsuit, crackdown, enforcement
Makro     : Fed, interest rate, CPI, FOMC, recession
Exchange  : hack, exploit, rug, insolvency, bankrupt
BTC-event : ETF approved/rejected, halving
Sentiment : crash, dump, panic, collapse
```

### Mekanisme News Gate

| Kondisi | Aksi |
|---------|------|
| 3+ high-impact articles dalam 2 jam | Ukuran posisi ×0.5 (dikurangi 50%) |
| 5+ medium articles dalam 2 jam | Ukuran posisi ×0.75 (dikurangi 25%) |
| Tidak ada | Ukuran normal ×1.0 |

ARIA **tidak pernah melewatkan sinyal sepenuhnya** karena berita — hanya mengurangi ukuran posisi. Keputusan tetap berbasis sinyal teknikal.

---

## 12. Analytics & Performance Monitoring

Setiap Minggu (Minggu jam 08:00 WIB), ARIA generate laporan analytics:

```
═══════════════════════════════════════════
ARIA PERFORMANCE ANALYTICS — 19 FEB 2026
═══════════════════════════════════════════
Grade    : B  (A+ → A → B → C → D)
Sharpe   : 1.24 (annualized)
Sortino  : 1.87 (downside-only)
Max DD   : -12.3% (8 hari underwater)
Profit F : 2.1x
Expectancy: +0.023 per trade
Win Rate : 58% (23/40 trades)
Risk of Ruin: 0.2%
═══════════════════════════════════════════
```

### Metrik yang Dihitung

| Metrik | Penjelasan |
|--------|------------|
| **Sharpe Ratio** | Return per unit risiko (>1 = bagus, >2 = excellent) |
| **Sortino Ratio** | Seperti Sharpe tapi hanya hitung downside risk |
| **Max Drawdown** | Penurunan terbesar dari puncak ke lembah |
| **Profit Factor** | Total profit / total loss (>1.5 = bagus) |
| **Expectancy** | Rata-rata profit per trade dalam desimal |
| **Risk of Ruin** | Probabilitas kehilangan semua modal (Monte Carlo) |
| **Rolling Sharpe** | Sharpe 14 hari bergulir — deteksi edge degradasi |
| **Walk-Forward** | Bandingkan performa in-sample vs out-of-sample |

---

## 13. Backtesting Engine

Test strategi ARIA di data historis sebelum live trading.

### Cara Pakai

```powershell
# Backtest semua coin (60 hari, profil normal)
python aria_backtest.py

# Backtest satu coin
python aria_backtest.py --symbol BTC --days 90

# Test profil conservative
python aria_backtest.py --profile conservative

# Test aggressive, simpan ke DB, export CSV
python aria_backtest.py --profile aggressive --days 90 --save --export hasil_bt
```

### Contoh Output

```
═══════════════════════════════════════════════════════
  BACKTEST RESULTS — NORMAL profile
═══════════════════════════════════════════════════════
  Period       : 60 days
  Symbols      : 7/8 with trades
  Total trades : 34
  Avg ROI      : +8.42%
  Avg Sharpe   : 1.18
  Avg Win Rate : 56.4%
  Avg Max DD   : -14.2%
  Grade        : B
  Best         : SOL
  Worst        : SHIB
───────────────────────────────────────────────────────
  BTC    | ROI: +12.3%  | Sharpe: 1.45 | WR: 60.0% | MDD: -8.1%
  ETH    | ROI:  +6.7%  | Sharpe: 0.98 | WR: 55.0% | MDD: -13.2%
  SOL    | ROI: +18.1%  | Sharpe: 1.82 | WR: 66.7% | MDD: -9.5%
  SHIB   | ROI:  -3.1%  | Sharpe: 0.23 | WR: 40.0% | MDD: -22.0%
═══════════════════════════════════════════════════════
```

### Cara Backtesting Engine Bekerja

- **Data:** OHLCV 1H dari Indodax (sama seperti live)
- **Sinyal:** Indikator yang sama persis dengan live trading
- **Entry:** Close candle saat sinyal muncul + 0.1% slippage
- **TP1:** +30% → jual 50% posisi, geser SL ke breakeven
- **TP2:** +50% → tutup sisa posisi
- **SL:** ATR × 2 (dinamis per bar)
- **Komisi:** 0.3% (tarif Indodax)

---

## 14. Notifikasi Telegram

ARIA mengirim notifikasi untuk semua event penting:

| Event | Deskripsi |
|-------|-----------|
| 🟢 `BUY` Signal | Sinyal dengan score, probabilitas, regime, MTF status, vol divergence, MI composite |
| ✅ Trade Executed | Detail order: pair, harga, qty, SL, TP1, score, mode (LIMIT/MARKET), tranche |
| 🔁 Scale-In | Tranche T2/T3 terpicu karena harga dip ke trigger |
| 🔔 Trailing Stop | Stop level terpicu, P&L dari entry |
| 🚨 Circuit Breaker | Level yang terpicu, daily P&L, size multiplier |
| 📰 News Risk | Judul berita, rekomendasi (REDUCE_SIZE/CAUTION) |
| 📉 Auto-Adjust Risk | Perubahan risk multiplier + alasan |
| 🦠 Viral Alert | Koin trending DEX/Binance dengan score tinggi |
| ⚡ Volatile Regime | Coin masuk volatile mode, BUY diblokir |
| 📋 Daily Report | Laporan lengkap jam 07:00 WIB + log rotation |
| 📊 Weekly Analytics | Sharpe, grade, auto-adjust tiap Minggu jam 08:00 |
| 🛑 Shutdown | ARIA dihentikan via Ctrl+C |
| 🚨 Workflow Alert | **BARU v2.2** — Workflow gagal N kali berturut-turut |
| ⚠️ Recurring Error | **BARU v2.2** — Error pattern terdeteksi (≥3x dalam 1 jam) |

### Format Sinyal Telegram

```
🟢 ARIA SIGNAL [📝 PAPER]
Coin     : SOL/IDR
Signal   : BUY (75) ⚠️VOLDIV
Score    : 75/100 | P=75%
Regime   : TRENDING
4H Trend : BULLISH
MTF ✅   : Yes
MI Score : 67/100 (adj: +5) 📈ACCUMULATION    ← BARU v2.2
Price    : Rp 245.500
RSI 1H  : 34
Reason  : MACD 1H bullish crossover | Stoch oversold | Volume 2.3x MA7
          | MI: orderbook: 75 (bullish), whale: 70 (bullish)
```

---

## 15. Dashboard

Buka **http://localhost:3000** setelah `npm start`

| Tab | Isi |
|-----|-----|
| 🏠 **Dashboard** | KPI cards, market overview live, sinyal aktif, posisi terbuka, viral scanner |
| 📋 **Trades** | Riwayat semua trade, detail per trade dengan reasoning ARIA |
| 🎯 **Signals** | Log semua sinyal 30 hari, akurasi per sinyal |
| 📊 **Portfolio** | Nilai total, pie chart alokasi, P&L 30 hari vs target |
| 🧠 **Learning** | Laporan harian ARIA (expandable) |
| ⚙️ **Settings** | Parameter, test API connections |

**Status footer:**
- 🟢 Server Online = Python agent sedang berjalan
- 🟡 Offline = Python agent tidak berjalan

### Health API (v2.2)

Endpoint `GET /api/agent/health` sekarang menyertakan data baru:

```json
{
  "status": "online",
  "version": "2.2",
  "workflows": {
    "scan_cycle": {"last_state": "SUCCESS", "success_rate": "95.2%", "avg_duration": "12.3s"},
    "daily_report": {"last_state": "SUCCESS", "success_rate": "100%"},
    "weekly_analytics": {"last_state": "SUCCESS"}
  },
  "market_intelligence": {
    "BTC": {"composite": 67.3, "trend": "BULLISH_MOMENTUM", "confidence": "89%"},
    "ETH": {"composite": 52.1, "trend": "NEUTRAL", "confidence": "78%"}
  },
  "error_aggregation": [
    {"module": "aria_market", "error_type": "ConnectionError", "count": 2}
  ],
  "slow_operations": [
    {"function": "get_full_market_snapshot", "duration_ms": 8200}
  ]
}
```

---

## 16. Laporan Harian & Learning

Setiap jam **07:00 WIB**, ARIA generate laporan via Telegram dan simpan ke DB. Sekarang juga otomatis menjalankan **log rotation** (v2.2) untuk membersihkan log entries lama.

```
════════════════════════════════════════
ARIA DAILY LEARNING REPORT — 19 FEB 2026
════════════════════════════════════════
📈 PERFORMANCE
Total Trades: 13 | Win Rate: 62% | P&L: +Rp 38.500
🔍 SIGNAL ACCURACY
- Volume Spike: 78% akurasi
- RSI Oversold: 71% akurasi
- Vol Divergence Bearish: 85% akurasi (8 sampel)
🧠 WHAT I LEARNED TODAY
1. Volume divergence bearish → reversal terbukti di 6/7 kasus
2. SOL lebih responsive terhadap sinyal MTF dibanding SHIB
════════════════════════════════════════
```

---

## 17. Troubleshooting

### Import Error

```
❌ Import error: No module named 'ta'
```
**Solusi:** `pip install -r requirements.txt`

### Indodax API Error

```
❌ error: Invalid credentials
```
**Solusi:** Cek API key di `.env`. Jalankan `python aria_setup.py` ulang.

### Signal tidak muncul

- Cek apakah `PAPER_TRADING=true` dan data market bisa diakses
- Jalankan: `python aria_backtest.py --symbol BTC --days 7` untuk cek data
- Kurangi `MIN_CONFIDENCE_SCORE` (misal ke 50) untuk testing

### Circuit breaker terus aktif

- Tunggu besok (L1 reset otomatis jam 00:00)
- Naikkan `DAILY_LOSS_LIMIT_PCT` (e.g. 8%)
- Review sinyal di dashboard

### Telegram tidak menerima notifikasi

1. Cek token dan chat ID di `.env`
2. Pastikan sudah kirim `/start` ke bot kamu
3. Test: `python aria_setup.py`

### Scale-in tranche tidak terpicu

- Cek: `python -c "from aria_trader import get_pending_scale_plans; print(get_pending_scale_plans())"`
- Trigger hanya aktif jika harga turun ke level yang sudah ditetapkan

### Backtest error "No data"

- Indodax mungkin tidak ada OHLCV untuk pair tersebut
- Coba `--symbol BTC` atau `--symbol ETH` dulu
- Cek koneksi internet

### MI Engine tidak aktif (v2.2)

```
MI scoring failed for BTC: ...
```

**Solusi:**
- Cek `MI_ENABLED=true` di `.env`
- Pastikan Binance API (public, no key needed) bisa diakses
- Cek koneksi internet untuk endpoint `fapi.binance.com`
- Test: `python aria_intelligence.py` → harus menampilkan composite scores

### Workflow gagal berturut-turut (v2.2)

```
🚨 WORKFLOW ALERT — scan_cycle Failed 3 consecutive times!
```

**Solusi:**
- Cek log terakhir: `python -c "from aria_logging import get_recent_errors; print(get_recent_errors(5))"`
- Review error aggregation: `python -c "from aria_logging import get_error_aggregation_summary; print(get_error_aggregation_summary())"`
- Cek koneksi internet (API down?)
- Naikkan `WORKFLOW_SCAN_TIMEOUT_SEC` jika timeout

### Log DB terlalu besar (v2.2)

- Kurangi `LOG_RETENTION_DAYS` (misal 7)
- Set `LOG_TO_DB=false` jika tidak perlu query dari SQLite
- Manual cleanup: `python -c "from aria_logging import rotate_logs; rotate_logs(7)"`

### Structured Logging import error (v2.2)

```
ImportError: cannot import name 'StructuredLogger' from 'aria_logging'
```

**Solusi:** File `aria_logging.py` harus ada di folder yang sama. ARIA tetap berjalan tanpa modul v2.2 (graceful degradation).

---

## 18. Market Intelligence Engine (v2.2)

**BARU di v2.2** — Menggantikan sistem MI lama yang hanya memberikan bonus ±5 poin secara ad-hoc. Sekarang menggunakan composite scoring dari 9 komponen berbobot.

### Composite Score (0-100)

| Komponen | Bobot | Sumber Data | Keterangan |
|----------|-------|-------------|------------|
| **Funding Rate** | 15% | Binance Premium Index | Positif = bearish (longs crowded), negatif = bullish |
| **Open Interest** | 15% | Binance Futures | OI naik + harga naik = continuation, OI naik + harga turun = liquidation risk |
| **Order Book** | 15% | Indodax (30%) + Binance (70%) | Weighted imbalance ratio + wall detection |
| **Funding Trend** | 10% | Binance Funding History (8 period) | Rate naik = bearish, rate turun = bullish |
| **Whale Flow** | 10% | Blockchain.com/Blockchair | Inflow ke exchange = distribusi, outflow = akumulasi |
| **Social Sentiment** | 10% | Fear & Greed Index | Contrarian: fear = bullish, greed = bearish |
| **Cross-Correlation** | 10% | BTC vs Alts price change | Alt lagging BTC = catch-up potential |
| **Liquidity Depth** | 10% | Combined order book | 2% depth dalam USD — semakin tebal semakin aman |
| **Fear & Greed** | 5% | Alternative.me | Direct contrarian mapping |

### Signal Adjustment dari MI Score

| MI Composite | Adjustment | Arti |
|--------------|-----------|------|
| ≥ 75 | +8 pts | Sangat bullish, boost sinyal BUY |
| ≥ 65 | +5 pts | Bullish |
| ≥ 60 | +4 pts | Sedikit bullish |
| ≥ 55 | +2 pts | Minimal bullish |
| 45–54 | 0 pts | Netral |
| ≤ 40 | -2 pts | Sedikit bearish |
| ≤ 35 | -4 pts | Bearish |
| ≤ 25 | -5 pts | Sangat bearish, reduce sinyal BUY |

### MI Trend Detection

MI engine membandingkan trend MI score vs trend harga dalam 24 jam:

| Kondisi | Label | Arti |
|---------|-------|------|
| MI naik + harga turun | **ACCUMULATION** | Smart money beli saat harga turun |
| MI turun + harga naik | **DISTRIBUTION** | Smart money jual saat harga naik |
| MI naik + harga naik | BULLISH_MOMENTUM | Konfirmasi bullish |
| MI turun + harga turun | BEARISH_MOMENTUM | Konfirmasi bearish |

### Feature Flags

Setiap komponen bisa di-disable via `.env`:

```env
MI_ENABLED=true              # Master switch
MI_BINANCE_ORDERBOOK=true    # Order book Binance
MI_OPEN_INTEREST=true        # Open interest
MI_FUNDING_TREND=true        # Funding rate trend
MI_CROSS_CORRELATION=true    # BTC-alts correlation
MI_LIQUIDITY_DEPTH=true      # Liquidity depth
```

Jika komponen di-disable, bobotnya didistribusikan ulang ke komponen yang aktif secara otomatis.

### Contoh Output MI

```
BTC: composite=67.3/100 adj=+5 confidence=89% trend=BULLISH_MOMENTUM
  funding:      45 [OK]  — rate 0.03% (slightly bearish)
  orderbook:    75 [OK]  — weighted imbalance 2.1 (buy pressure)
  whale:        70 [OK]  — OUTFLOW (accumulation)
  oi:           70 [OK]  — OI rising + price rising (continuation)
  fear_greed:   65 [OK]  — Fear index 35 (contrarian bullish)
```

---

## 19. Workflow Engine (v2.2)

**BARU di v2.2** — Semua operasi utama ARIA (scan cycle, daily report, weekly analytics) sekarang dikelola oleh Workflow Engine dengan full lifecycle tracking.

### State Machine

```
PENDING → RUNNING → SUCCESS
                  → FAILED → (retry) → RUNNING → ...
                  → TIMEOUT
```

### Registered Workflows

| Workflow | Schedule | Timeout | Max Retries |
|----------|----------|---------|-------------|
| `scan_cycle` | Setiap 15 menit | 120 detik | 2 |
| `daily_report` | 07:00 WIB | 60 detik | 2 |
| `weekly_analytics` | Minggu 08:00 WIB | 60 detik | 2 |

### Fitur Utama

1. **Correlation ID** — Setiap scan cycle mendapat UUID unik yang mengikuti semua log entries, memudahkan debugging satu siklus dari awal sampai akhir.

2. **Event Tracking** — Setiap tahap penting dicatat sebagai event:
   ```
   workflow_started → data_fetched → signals_scored →
   mi_applied → trades_executed → workflow_completed
   ```

3. **Retry Logic** — Jika workflow gagal, otomatis retry sampai `WORKFLOW_MAX_RETRIES`. Pause 2 detik antar retry.

4. **Consecutive Failure Alert** — Jika workflow gagal `WORKFLOW_ALERT_CONSECUTIVE_FAILURES` kali berturut-turut, kirim alert Telegram:
   ```
   🚨 WORKFLOW ALERT
   Workflow: scan_cycle
   Failed 3 consecutive times!
   Check logs for details.
   ```

5. **Dashboard API** — Status semua workflow tersedia via `/api/agent/health`:
   - Success rate per workflow
   - Average duration
   - Active runs
   - Recent events

### Konfigurasi

```env
WORKFLOW_SCAN_TIMEOUT_SEC=120           # Max waktu scan
WORKFLOW_REPORT_TIMEOUT_SEC=60          # Max waktu report
WORKFLOW_MAX_RETRIES=2                  # Retry gagal
WORKFLOW_ALERT_CONSECUTIVE_FAILURES=3   # Alert setelah N gagal berturut
```

---

## 20. Structured Logging & Observability (v2.2)

**BARU di v2.2** — Menggantikan `logging.basicConfig()` sederhana dengan sistem logging terstruktur yang queryable via SQLite.

### Fitur

| Fitur | Deskripsi |
|-------|-----------|
| **Correlation ID** | Setiap scan cycle mendapat UUID, semua log entry di-tag → trace satu siklus penuh |
| **Per-Module Log Level** | Set `LOG_LEVEL_MARKET=DEBUG` tanpa mengubah level modul lain |
| **DB Persistence** | Semua log tersimpan di tabel `structured_logs` → queryable |
| **Performance Timing** | `@perf_log` decorator mengukur durasi fungsi kunci secara otomatis |
| **Error Aggregation** | Error yang sama dikelompokkan, count naik otomatis → deteksi recurring issues |
| **Error Pattern Detection** | Jika error ≥3x dalam 1 jam → alert Telegram otomatis |
| **Log Rotation** | Entries lama dihapus otomatis sesuai `LOG_RETENTION_DAYS` |
| **Slow Operation Tracking** | Operasi > 5 detik di-flag dan bisa di-query via dashboard |

### Per-Module Log Level

```env
LOG_LEVEL=INFO                # Global default
LOG_LEVEL_MARKET=DEBUG        # aria_market.py → tampilkan semua debug
LOG_LEVEL_SIGNALS=INFO        # aria_signals.py → info ke atas
LOG_LEVEL_TRADER=WARNING      # aria_trader.py → warning ke atas saja
LOG_LEVEL_RISK=INFO           # aria_risk.py
LOG_LEVEL_AGENT=INFO          # aria_agent.py
```

### Cara Trace Satu Scan Cycle

Setiap scan cycle mendapat correlation ID (misal `a3f2b1c4d5e6`). Untuk melihat semua log dari satu siklus:

```sql
SELECT timestamp, level, module, message
FROM structured_logs
WHERE correlation_id = 'a3f2b1c4d5e6'
ORDER BY id ASC;
```

### Error Aggregation

Error yang sama secara otomatis di-aggregate:

```sql
SELECT module, error_type, occurrence_count, last_seen, sample_message
FROM error_aggregation
ORDER BY occurrence_count DESC;
```

Jika error muncul ≥3x dalam 1 jam dan belum pernah di-alert, ARIA kirim notifikasi:

```
⚠️ RECURRING ERROR
Module: aria_market
Type: ConnectionError
Count: 5x in 1h
Message: Failed to fetch Binance prices
```

### Konfigurasi

```env
LOG_LEVEL=INFO                 # Default log level
LOG_RETENTION_DAYS=30          # Hapus log lebih tua dari 30 hari
LOG_TO_DB=true                 # Simpan ke SQLite (false = file saja)
```

---

## 21. Keamanan

> ⚠️ **SANGAT PENTING** — Baca sebelum live trading

1. **Jangan pernah** centang izin WITHDRAW di Indodax API
2. **Jangan share** file `.env` ke siapapun
3. **Tambahkan `.env` ke `.gitignore`** jika pakai Git
4. **Backup `.env`** di password manager
5. Start dengan modal kecil (Rp 100.000–500.000) saat pertama live
6. Selalu gunakan `conservative` profile saat pertama live
7. Auto trade hanya aktifkan setelah paper trading ≥ 7 hari profitable
8. Monitor daily report pertama kali live — jangan tinggalkan agent tanpa pantauan

---

## Urutan Rekomendasi (Baru Mulai)

```
Hari 1-2  : python aria_setup.py → konfigurasi semua API
            python aria_agent.py --dry-run → pastikan data terbaca

Hari 3-9  : python aria_agent.py --paper → paper trading (RISK_PROFILE=conservative)
            Monitor Telegram setiap hari, baca daily report

Hari 10   : python aria_backtest.py --profile conservative → cek ROI historis
            Jika ROI > 0% dan win rate > 55% → lanjut ke live

Hari 11+  : Ubah PAPER_TRADING=false, AUTO_TRADE_ENABLED=false
            Live trading dengan manual Telegram approval
            Pantau terus selama 3-5 hari pertama

Minggu 3+ : Jika performa stabil → pertimbangkan AUTO_TRADE_ENABLED=true
            Upgrade ke RISK_PROFILE=normal
```

---

---

## Skill & Capability Scorecard (v2.3)

Penilaian kemampuan sistem ARIA per-modul. Updated setelah upgrade v2.1 → v2.2.

```
═══════════════════════════════════════════════════════════════════
ARIA CAPABILITY SCORECARD — v2.2
═══════════════════════════════════════════════════════════════════

Signal Analysis      ██████████░  9.5/10  (+MI 9-component composite, market_snap fix)
Risk Management      ██████████░  9.5/10  (ATR-SL, Van Tharp, Kelly, trailing, auto-adjust)
Trade Execution      █████████░░  8.0/10  (limit order, scale-in, Indodax API)
Analytics/Learning   ██████████░  9.5/10  (+structured logging, correlation IDs, perf timing)
Market Intelligence  ██████████░  9.5/10  (+9 weighted components, Binance OI/orderbook/funding)
System Operations    █████████░░  9.0/10  (NEW: workflow engine, state machine, retry, alerts)
Observability        █████████░░  9.0/10  (NEW: DB-backed logs, error aggregation, pattern detect)

═══════════════════════════════════════════════════════════════════
Overall: 9.1/10 → 9.3/10
═══════════════════════════════════════════════════════════════════

Perubahan dari v2.1 → v2.2:
┌──────────────────────┬──────────┬──────────┬──────────────────────────────────┐
│ Skill                │ v2.1     │ v2.2     │ Alasan                           │
├──────────────────────┼──────────┼──────────┼──────────────────────────────────┤
│ Signal Analysis      │ 9.0      │ 9.5      │ MI composite score replaces      │
│                      │          │          │ ad-hoc +5/-5, market_snap bug    │
│                      │          │          │ fix enables MI from agent        │
├──────────────────────┼──────────┼──────────┼──────────────────────────────────┤
│ Risk Management      │ 9.5      │ 9.5      │ Already comprehensive            │
├──────────────────────┼──────────┼──────────┼──────────────────────────────────┤
│ Trade Execution      │ 8.0      │ 8.0      │ No changes this version          │
├──────────────────────┼──────────┼──────────┼──────────────────────────────────┤
│ Analytics/Learning   │ 9.0      │ 9.5      │ Structured logging with          │
│                      │          │          │ correlation IDs, perf_log,       │
│                      │          │          │ error aggregation, rotation      │
├──────────────────────┼──────────┼──────────┼──────────────────────────────────┤
│ Market Intelligence  │ 8.0      │ 9.5      │ 9 weighted components (was 3),   │
│                      │          │          │ Binance OI/orderbook/funding,    │
│                      │          │          │ MI trend detection, DB persist   │
├──────────────────────┼──────────┼──────────┼──────────────────────────────────┤
│ System Operations    │ -        │ 9.0      │ NEW: Workflow engine with state   │
│                      │          │          │ machine, retries, events,        │
│                      │          │          │ consecutive failure alerts        │
├──────────────────────┼──────────┼──────────┼──────────────────────────────────┤
│ Observability        │ -        │ 9.0      │ NEW: DB-backed structured logs,  │
│                      │          │          │ per-module levels, error pattern  │
│                      │          │          │ detection, slow op tracking      │
└──────────────────────┴──────────┴──────────┴──────────────────────────────────┘

Modul Python (13 total):
  aria_agent.py        — Main orchestrator (v2.2)
  aria_market.py       — Market data + Binance APIs
  aria_signals.py      — Signal scoring + MI integration
  aria_trader.py       — Order execution (Indodax)
  aria_risk.py         — Risk management engine
  aria_analytics.py    — Performance analytics
  aria_learning.py     — Daily learning reports
  aria_backtest.py     — Backtesting engine
  aria_setup.py        — Environment setup wizard
  aria_monitor.py      — Health monitoring (v2.0)
  aria_logging.py      — Structured logging (NEW v2.2)
  aria_workflow.py     — Workflow engine (NEW v2.2)
  aria_intelligence.py — MI scoring engine (NEW v2.2)

Roadmap ke 10/10:
  - Trade Execution: multi-exchange (Binance spot), DEX integration (Raydium/Jupiter)
  - System Operations: distributed execution, queue-based async workflows
  - Signal Analysis: ML model integration, pattern recognition
  - Overall: web dashboard live, mobile Telegram mini-app
```

---

*ARIA dibuat untuk edukasi dan trading pribadi. Cryptocurrency memiliki risiko tinggi — selalu lakukan due diligence. Jangan pernah trading dengan uang yang tidak sanggup Anda rugikan.*
