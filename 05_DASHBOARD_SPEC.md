# DASHBOARD SPECIFICATION — ARIA TRADING AGENT
## UI/UX Blueprint untuk Antigravity Build
## Version 1.0

---

## ═══ OVERVIEW ═══

Dashboard adalah pusat kendali ARIA. Diakses via web browser, mobile-responsive, auto-refresh setiap 30 detik. Dibangun sebagai Single Page Application (React/Next.js direkomendasikan).

**URL Structure:**
```
/ → Redirect ke /dashboard
/dashboard → Main trading dashboard
/trades → Transaction history
/signals → Signal log dan accuracy
/portfolio → Portfolio breakdown
/learning → Daily learning reports
/settings → Configuration panel
/logs → System logs
```

---

## ═══ LAYOUT GLOBAL ═══

```
┌─────────────────────────────────────────────────────────────────┐
│  NAVBAR: [🤖 ARIA] [Status: ●LIVE] [P&L: +Rp 12,500 (+2.5%)]  │
│          [Tabs: Dashboard | Trades | Signals | Portfolio | Learning | Settings] │
└─────────────────────────────────────────────────────────────────┘
│  CONTENT AREA (per tab, lihat spesifikasi di bawah)             │
└─────────────────────────────────────────────────────────────────┘
│  STATUS BAR: [Last Scan: 2 mnt lalu] [API: ✅] [DB: ✅] [Bot: ✅] │
└─────────────────────────────────────────────────────────────────┘
```

**Navbar:**
- Status indicator: ● LIVE (hijau) / ● SCANNING (kuning) / ● ERROR (merah) / ● PAUSED (abu)
- Real-time P&L hari ini (update setiap 30 detik)
- Bell icon untuk unread notifications

---

## ═══ TAB 1: MAIN DASHBOARD ═══

### Baris 1 — KPI Cards (4 kartu sejajar)

```
┌───────────────┐ ┌───────────────┐ ┌───────────────┐ ┌───────────────┐
│  TOTAL MODAL  │ │  P&L HARI INI │ │  WIN RATE     │ │  POSISI AKTIF │
│  Rp 500,000   │ │  +Rp 12,500   │ │  62%          │ │  2/3          │
│  +0% baseline │ │  +2.5% 📈     │ │  (8/13 trades)│ │  Max: 3       │
└───────────────┘ └───────────────┘ └───────────────┘ └───────────────┘
```

**Warna:**
- P&L positif: Hijau (#16a34a), negatif: Merah (#dc2626)
- Win Rate >60%: Hijau, 45-60%: Kuning, <45%: Merah

### Baris 2 — Market Overview (Full Width)

```
┌─────────────────────────────────────────────────────────────────────┐
│  MARKET OVERVIEW                           Last update: 14:32 WIB  │
├──────────────┬──────────────┬──────────────┬───────────────────────┤
│  BTC/IDR     │  MARKET CAP  │  BTC DOMINANCE│  FEAR & GREED         │
│  Rp 1.64M    │  $2.8T       │  52.3%       │  68 — GREED 😊        │
│  +3.2% 24h  │  +1.8% 24h  │  -0.5%      │  ████████░░           │
├──────────────┴──────────────┴──────────────┴───────────────────────┤
│  MARKET REGIME: 🟢 BULL MARKET                                      │
│  Signal: Trend following, hold lebih lama, size up pada dips       │
└─────────────────────────────────────────────────────────────────────┘
```

### Baris 3 — Live Signals + Active Positions (2 kolom)

**Kolom Kiri — Active Signals (60% width):**
```
┌─────────────────────────────────────────────────────────┐
│  🎯 ACTIVE SIGNALS                           [Filter ▼] │
├──────┬────────┬────────────┬────────┬────────────────────┤
│ KOIN │ SIGNAL │ CONFIDENCE │ ACTION │ ENTRY ZONE         │
├──────┼────────┼────────────┼────────┼────────────────────┤
│ SOL  │ BUY 🟢 │ 78/100     │[TRADE] │ Rp 245,000-248,000│
│ DOGE │ BUY 🟢 │ 65/100     │[TRADE] │ Rp 2,800-2,850   │
│ XRP  │ WATCH🟡│ 52/100     │ [WAIT] │ Rp 18,200-18,500  │
└──────┴────────┴────────────┴────────┴────────────────────┘
[Lihat semua 8 sinyal →]
```

**Kolom Kanan — Open Positions (40% width):**
```
┌────────────────────────────────────────┐
│  📊 OPEN POSITIONS                      │
├────────────────────────────────────────┤
│  BTC/IDR                               │
│  Buy @ Rp 1,590,000                   │
│  Current: Rp 1,640,000                │
│  P&L: +Rp 5,000 (+3.14%) ↑           │
│  SL: Rp 1,272,000 | TP1: Rp 2,067,000│
│  [Close Position]                     │
├────────────────────────────────────────┤
│  ETH/IDR                               │
│  Buy @ Rp 42,000                      │
│  Current: Rp 41,200                   │
│  P&L: -Rp 800 (-1.9%) ↓ ⚠️           │
│  SL: Rp 33,600 | TP1: Rp 54,600     │
│  [Close Position]                     │
└────────────────────────────────────────┘
```

### Baris 4 — Price Chart + Viral Scanner (2 kolom)

**Kolom Kiri — Mini Price Chart:**
```
┌──────────────────────────────────────┐
│  BTC/IDR — 24H Chart      [1H|4H|1D]│
│                                      │
│  ╭─────────────────────╮             │
│  │  TradingView Widget  │             │
│  │  (embedded iframe)   │             │
│  ╰─────────────────────╯             │
│                                      │
│  RSI: 58 🟡  Vol: 2.3x MA           │
└──────────────────────────────────────┘
```

**Kolom Kanan — Viral Scanner Live:**
```
┌──────────────────────────────────────┐
│  🔥 VIRAL SCANNER (Update: 2 mnt lalu)│
├──────────────────────────────────────┤
│  🔴 EXTREME | PEPE/SOL               │
│  Social: +850% | Vol: +720%          │
│  Score: 88/100 | ⚠️ Cek dulu!        │
├──────────────────────────────────────┤
│  🟡 HIGH   | WIF/SOL                 │
│  Social: +320% | Vol: +410%          │
│  Score: 71/100 | [Detail]           │
├──────────────────────────────────────┤
│  🟢 MEDIUM | BONK/SOL               │
│  Social: +180% | Vol: +250%          │
│  Score: 61/100 | [Detail]           │
└──────────────────────────────────────┘
```

### Baris 5 — Recent Activity Log (Full Width)

```
┌─────────────────────────────────────────────────────────────────────┐
│  📋 RECENT ACTIVITY                                    [Lihat semua]│
├──────────────────────────────────────────────────────────────────────
│  14:28 WIB  ✅ SELL  BTC/IDR 0.00005 BTC @ Rp 1,640,000  +Rp 2,500│
│  14:15 WIB  🎯 SIGNAL  SOL — BUY Signal (78/100)                   │
│  14:05 WIB  ✅ BUY   SOL/IDR 0.1 SOL @ Rp 245,500                  │
│  13:50 WIB  🔍 SCAN  Market scan selesai. 2 sinyal baru ditemukan.  │
│  13:30 WIB  ⚠️ ALERT  PEPE social volume spike +850%               │
└─────────────────────────────────────────────────────────────────────┘
```

---

## ═══ TAB 2: TRANSACTION HISTORY ═══

### Filters Bar
```
┌─────────────────────────────────────────────────────────────────────┐
│  [Tanggal: 19/02/2026 - 19/02/2026 ▼] [Pair: Semua ▼] [Type: BUY/SELL ▼] │
│  [Status: Semua ▼] [Export CSV] [Export Excel]                     │
└─────────────────────────────────────────────────────────────────────┘
```

### Summary Row
```
┌──────────────┬──────────────┬──────────────┬──────────────┬──────────────┐
│ Total Trades │ Total Profit │ Total Loss   │  Net P&L     │  Win Rate    │
│     42       │  +Rp 87,500  │ -Rp 32,000  │ +Rp 55,500   │  62% (26/42) │
└──────────────┴──────────────┴──────────────┴──────────────┴──────────────┘
```

### Transaction Table (Full Width)
```
┌────────┬────────┬──────┬──────────────┬──────────┬────────┬─────────┬────────────┬────────────┐
│ DATE   │ TIME   │ PAIR │ TYPE         │ QTY      │ PRICE  │ TOTAL   │ FEE        │ P&L        │
├────────┼────────┼──────┼──────────────┼──────────┼────────┼─────────┼────────────┼────────────┤
│19/02   │ 14:28  │ BTC  │ 🔴 SELL      │ 0.00005  │ Rp1.64M│ Rp82,000│ Rp 437    │ +Rp 2,500 │
│19/02   │ 14:05  │ SOL  │ 🟢 BUY       │ 0.1 SOL  │ Rp245K │ Rp24,550│ Rp 79     │ —          │
│19/02   │ 11:32  │ ETH  │ 🔴 SELL (SL) │ 0.001 ETH│ Rp41.2K│ Rp41,200│ Rp 219    │ -Rp 800   │
└────────┴────────┴──────┴──────────────┴──────────┴────────┴─────────┴────────────┴────────────┘
```

**Row coloring:**
- P&L positif: Background hijau muda (#f0fdf4)
- P&L negatif: Background merah muda (#fef2f2)
- Stop loss triggered: Badge kuning + "(SL)"

### Trade Detail Modal (klik row)
```
┌─────────────────────────────────────────┐
│  TRADE DETAIL — BTC/IDR                │
├─────────────────────────────────────────┤
│  Status: ✅ Completed                  │
│  Timestamp: 19/02/2026 14:28:33 WIB    │
│                                         │
│  Entry: Rp 1,590,000 @ 14:05          │
│  Exit:  Rp 1,640,000 @ 14:28          │
│  Quantity: 0.00005 BTC                 │
│  Hold Duration: 23 menit               │
│                                         │
│  Gross P&L: +Rp 2,500 (+3.14%)        │
│  Fee Beli: Rp 82 (0.3222%)            │
│  Fee Jual: Rp 437 (0.5322%)           │
│  Net P&L: +Rp 1,981 (+2.49%)          │
│                                         │
│  ARIA REASONING:                       │
│  "BTC RSI di 58, volume 2.3x normal,  │
│  social sentiment bullish +32% dalam  │
│  1 jam. Target Tier 1 tercapai (+30%) │
│  setelah 23 menit. Stop loss tidak    │
│  tersentuh."                           │
│                                         │
│  SIGNALS TRIGGERED:                    │
│  • Volume spike (score: 25/25)         │
│  • RSI bullish zone (score: 18/20)    │
│  • Social sentiment positive (20/25)  │
│  • Technical: EMA20 above EMA50 (20/25│
│  Total Confidence: 83/100              │
└─────────────────────────────────────────┘
```

---

## ═══ TAB 3: SIGNALS LOG ═══

### Signal Performance Summary
```
┌─────────────────────────────────────────────────────────────────────┐
│  SIGNAL ACCURACY — 30 hari terakhir                                 │
├──────────────────┬──────────────────┬──────────────────────────────┤
│  Total Signals   │  Acted Upon      │  Accuracy (acted)            │
│  148             │  42 (28%)        │  62% (26/42 profitable)      │
├──────────────────┴──────────────────┴──────────────────────────────┤
│  BEST SIGNAL TYPE:  Volume Spike (72% accuracy)                     │
│  WORST SIGNAL TYPE: Pure Social (48% accuracy)                      │
│  MOST PROFITABLE:   BTC/IDR (avg +3.2% per win)                    │
│  MOST LOSSES:       DOGE/IDR (avg -2.1% per loss)                  │
└─────────────────────────────────────────────────────────────────────┘
```

### Signal Table
```
┌──────────┬──────┬────────────┬──────────────┬───────────┬──────────┐
│ TIMESTAMP│ COIN │ TYPE       │ CONFIDENCE   │ ACTION    │ OUTCOME  │
├──────────┼──────┼────────────┼──────────────┼───────────┼──────────┤
│ 14:32    │ SOL  │ BUY        │ 78/100       │ TAKEN     │ PENDING  │
│ 12:15    │ PEPE │ VIRAL_ALERT│ 88/100       │ SKIPPED   │ +145% ⚠️ │
│ 10:30    │ BTC  │ BUY        │ 83/100       │ TAKEN     │ +3.1% ✅ │
│ 09:45    │ DOGE │ SELL       │ 71/100       │ TAKEN     │ -2.1% ❌ │
└──────────┴──────┴────────────┴──────────────┴───────────┴──────────┘
```

**Note:** PEPE skipped tapi ternyata +145% → Learning opportunity untuk sistem!

---

## ═══ TAB 4: PORTFOLIO ═══

### Portfolio Snapshot
```
┌─────────────────────────────────────────────────────────────────────┐
│  PORTFOLIO SNAPSHOT — Update: 14:35 WIB                            │
├──────────────────────────────────────────────────────────────────────
│                                                                     │
│  TOTAL VALUE: Rp 555,500 (Modal Awal: Rp 500,000) +Rp 55,500 +11.1%│
│                                                                     │
│  [PIE CHART ALLOCATION]                                             │
│  ████ IDR/Cash: Rp 280,000 (50.4%)                                  │
│  ████ BTC:      Rp 164,000 (29.5%)                                  │
│  ████ SOL:      Rp 61,500 (11.1%)                                   │
│  ████ ETH:      Rp 50,000 (9.0%)                                    │
│                                                                     │
│  Cash Buffer: 50.4% (Min target: 40% ✅)                           │
└─────────────────────────────────────────────────────────────────────┘
```

### P&L Chart (30 hari)
```
┌─────────────────────────────────────────────────────────────────────┐
│  CUMULATIVE P&L — 30 HARI                                          │
│                                                                     │
│  +15%  ·········· Target 10%/bulan                                  │
│  +11%         ╭──────────────── Current                            │
│   +5%    ╭────╯                                                     │
│    0%  ──╯                                                          │
│   -5%                                                               │
│        [1 Feb]         [10 Feb]         [19 Feb]                   │
└─────────────────────────────────────────────────────────────────────┘
```

---

## ═══ TAB 5: LEARNING REPORTS ═══

### Report List
```
┌─────────────────────────────────────────────────────────────────────┐
│  DAILY LEARNING REPORTS                                             │
├──────────────┬──────────────┬──────────────┬────────────────────────┤
│  TANGGAL     │  WIN RATE    │  NET P&L     │                        │
├──────────────┼──────────────┼──────────────┼────────────────────────┤
│  19 Feb 2026 │  62% (8/13)  │  +Rp 12,500 │  [Baca Report →]       │
│  18 Feb 2026 │  70% (7/10)  │  +Rp 8,200  │  [Baca Report →]       │
│  17 Feb 2026 │  40% (4/10)  │  -Rp 3,100  │  [Baca Report →]       │
└──────────────┴──────────────┴──────────────┴────────────────────────┘
```

### Report Detail (klik row)
```
Menampilkan full Daily Learning Report ARIA dalam format markdown/HTML
(sama persis seperti format di System Prompt ARIA)
```

---

## ═══ TAB 6: SETTINGS ═══

### Trading Parameters
```
┌─────────────────────────────────────────────────────────────────────┐
│  ⚙️  TRADING PARAMETERS                           [Save Changes]   │
├─────────────────────────────────────────────────────────────────────┤
│  Auto Trade                [OFF  ●──────]  (ON akan eksekusi otomatis)│
│  Paper Trading Mode        [ON  ●──────]  (Simulasi, tidak ada uang riil)│
│                                                                     │
│  Max Position Size         [10] % dari modal                        │
│  Stop Loss Default         [20] %                                   │
│  Cash Buffer Min           [40] %                                   │
│  Max Concurrent Positions  [3] posisi                               │
│  Min Signal Confidence     [60] /100                                │
│                                                                     │
│  Human Approval Threshold  Rp [500,000]                             │
│  (Trade di atas ini perlu konfirmasi manual via Telegram)           │
└─────────────────────────────────────────────────────────────────────┘
```

### API Connection Status
```
┌─────────────────────────────────────────────────────────────────────┐
│  🔌 API CONNECTIONS                               [Test All]        │
├────────────────────────────────────────────────┬────────────────────┤
│  Indodax                                       │  ✅ Connected      │
│  CoinGecko                                     │  ✅ Connected      │
│  LunarCrush                                    │  ✅ Connected (Free)│
│  DEX Screener                                  │  ✅ Connected      │
│  Token Sniffer                                 │  ✅ Connected      │
│  Claude AI (Anthropic)                         │  ✅ Connected      │
│  Telegram Bot                                  │  ✅ Connected      │
│  Database (SQLite)                             │  ✅ Connected      │
└────────────────────────────────────────────────┴────────────────────┘
```

### Notification Settings
```
[ ] Signal Alerts (min confidence: [60] /100)
[x] Trade Executions (setiap trade dieksekusi)
[x] Stop Loss Triggered (penting!)
[x] Daily Reports (jam [07]:00 WIB)
[x] Circuit Breaker Triggered (emergency)
[ ] Every Market Scan (terlalu banyak, tidak disarankan)
```

---

## ═══ TECHNICAL STACK RECOMMENDATION ═══

**Frontend:**
```
Next.js 14 (App Router)
TailwindCSS untuk styling
shadcn/ui untuk components
Recharts untuk charts
TradingView Lightweight Charts untuk price charts
Socket.io client untuk real-time updates
React Query untuk data fetching
```

**Backend:**
```
Node.js / Express atau Next.js API Routes
Socket.io untuk real-time push ke frontend
Bull/BullMQ untuk job queue (scan scheduler)
Prisma ORM untuk database
bcrypt untuk password hashing
jsonwebtoken untuk auth
node-cron untuk scheduling
```

**Database:**
```
Development: SQLite (via Prisma)
Production: PostgreSQL (via Prisma)
Cache: Redis (optional)
```

**Deployment:**
```
VPS: Contabo VPS S (RAM 8GB) = ~Rp 96,000/bulan
Process manager: PM2
Reverse proxy: Nginx
SSL: Let's Encrypt (gratis)
```

---

## ═══ COLOR SYSTEM ═══

```css
/* Primary */
--color-primary: #1a3a6b;     /* Deep navy blue */
--color-accent: #f97316;      /* Orange accent */

/* Status */
--color-success: #16a34a;     /* Green */
--color-danger: #dc2626;      /* Red */
--color-warning: #d97706;     /* Amber */
--color-neutral: #6b7280;     /* Gray */

/* Background */
--color-bg-dark: #0f172a;     /* Dark mode bg */
--color-bg-card: #1e293b;     /* Card bg dark */
--color-bg-light: #f8fafc;    /* Light mode bg */

/* Text */
--color-text-primary: #e2e8f0;
--color-text-secondary: #94a3b8;
```

---

*Dashboard Spec v1.0 — Ready to build on Antigravity*
