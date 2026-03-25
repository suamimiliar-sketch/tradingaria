# PANDUAN DEPLOYMENT LENGKAP — ARIA AI TRADING AGENT
## Step-by-Step dari 0 sampai Live
## Version 1.0 | Februari 2026

---

> **Estimasi waktu total:** 3–5 jam (pertama kali) | **Level:** Intermediate
> **Yang dibutuhkan:** Laptop/PC, koneksi internet, akun exchange, ~Rp 100,000 (VPS opsional)

---

## ═══ FASE 0: PERSIAPAN (30 menit) ═══

### Step 0.1 — Buat Semua Akun yang Dibutuhkan

Buka dan daftar semua ini sebelum mulai coding:

**WAJIB:**
```
1. Indodax.com
   → Daftar akun + verifikasi KYC
   → Aktifkan 2FA (Google Authenticator)
   → Deposit minimal modal trading kamu (Rp 500.000 atau lebih)
   URL: https://indodax.com

2. CoinGecko
   → Buat akun → Dashboard → API Keys
   → Pilih "Demo API Key" (GRATIS)
   → Copy API key
   URL: https://www.coingecko.com/en/developers/dashboard

3. Telegram
   → Install Telegram di HP
   → Buat bot baru:
     a. Chat @BotFather
     b. Ketik: /newbot
     c. Beri nama: "ARIA Trading Bot"
     d. Beri username: aria_trading_your_name_bot
     e. Copy TOKEN yang diberikan
   → Dapatkan CHAT_ID kamu:
     a. Chat bot kamu sekali (kirim /start)
     b. Buka: https://api.telegram.org/bot{TOKEN}/getUpdates
     c. Cari "chat":{"id": XXXXXXXX} — itu CHAT_ID kamu

4. Anthropic (Claude API) — Untuk AI analyzer
   → Daftar di: https://console.anthropic.com
   → Isi billing (kredit minimal $5 = ~Rp 80.000)
   → Buat API key
   → Copy key
```

**OPSIONAL (Bulan 2+):**
```
5. LunarCrush
   → https://lunarcrush.com/developers/api/authentication
   → Free plan cukup untuk mulai

6. Token Sniffer
   → https://tokensniffer.com/
   → Daftar untuk API key
```

### Step 0.2 — Siapkan Indodax API Key

```
PENTING — Ikuti ini dengan benar:

1. Login Indodax
2. Klik foto profil → "API Management"
3. Klik "Add New Key"
4. Nama: "ARIA Trading Bot"
5. Centang HANYA:
   ✅ View information (balance, order history)
   ✅ Trade (beli dan jual)
   ❌ JANGAN centang Withdraw (keamanan!)
6. Masukkan 2FA code
7. COPY dan SIMPAN:
   - API Key: xxxxxxxxxxxxxxxxxx
   - Secret Key: xxxxxxxxxxxxxxxxxx
   → SIMPAN DI TEMPAT AMAN. Hanya muncul sekali!
```

---

## ═══ FASE 1: ANTIGRAVITY SETUP (45 menit) ═══

### Step 1.1 — Login ke Antigravity

```
1. Buka Antigravity platform
2. Login ke akun kamu
3. Buat project baru: "ARIA Crypto Trading"
4. Pilih template: "Blank Project" atau "AI Agent"
```

### Step 1.2 — Upload File-File Ini ke Antigravity

Upload semua file berikut ke project Antigravity:

```
📁 Project Root
├── 01_SYSTEM_PROMPT.md    → Paste ke System Instructions ARIA
├── 02_KNOWLEDGE_BASE.md   → Upload sebagai Knowledge Base document
├── 03_MCP_CONFIG.json     → Upload sebagai MCP Configuration
├── 04_ENV_EXAMPLE.env     → Jadikan .env di environment settings
├── 05_DASHBOARD_SPEC.md   → Gunakan sebagai reference untuk build UI
└── 06_DEPLOYMENT_GUIDE.md → Dokumen ini (reference)
```

**Di Antigravity Interface:**
```
1. System Instructions:
   → Copy seluruh isi 01_SYSTEM_PROMPT.md
   → Paste ke kolom "System Prompt" atau "Instructions"

2. Knowledge Base:
   → Upload 02_KNOWLEDGE_BASE.md sebagai document
   → Enable "Retrieval Augmented Generation" jika tersedia

3. MCP Config:
   → Upload atau paste 03_MCP_CONFIG.json ke MCP settings
   → Isi setiap ${VARIABLE} dengan nilai dari .env kamu
```

### Step 1.3 — Konfigurasi Environment Variables

Di Antigravity, cari menu "Environment" atau "Secrets" atau "Variables":

```
Masukkan satu per satu (MINIMUM yang wajib untuk mulai):

INDODAX_API_KEY          = [dari Step 0.2]
INDODAX_SECRET_KEY       = [dari Step 0.2]
COINGECKO_API_KEY        = [dari Step 0.1 #2]
ANTHROPIC_API_KEY        = [dari Step 0.1 #4]
TELEGRAM_BOT_TOKEN       = [dari Step 0.1 #3]
TELEGRAM_CHAT_ID         = [dari Step 0.1 #3]
AUTO_TRADE_ENABLED       = false
TOTAL_CAPITAL_IDR        = 500000
PAPER_TRADING_INITIAL_BALANCE_IDR = 500000
DASHBOARD_PASSWORD       = [buat password kuat]
```

---

## ═══ FASE 2: BUILD DASHBOARD (2 jam) ═══

### Step 2.1 — Minta ARIA Build Dashboard

Di Antigravity chat/build interface, gunakan prompt ini:

```
Prompt untuk Antigravity Builder:

"Berdasarkan 05_DASHBOARD_SPEC.md, build trading dashboard dengan spesifikasi berikut:

TECH STACK:
- Next.js 14 dengan App Router
- TailwindCSS + shadcn/ui components
- Recharts untuk line charts dan pie charts
- TradingView Lightweight Charts untuk price chart
- Real-time updates via polling setiap 30 detik

HALAMAN YANG DIBUTUHKAN:
1. /dashboard - Main dashboard (sesuai spec Tab 1)
2. /trades - Transaction history (sesuai spec Tab 2)
3. /signals - Signal log (sesuai spec Tab 3)
4. /portfolio - Portfolio view (sesuai spec Tab 4)
5. /learning - Daily reports (sesuai spec Tab 5)
6. /settings - Settings panel (sesuai spec Tab 6)

DATA INTEGRATION:
- Sambungkan ke Indodax API untuk balance dan trades
- Sambungkan ke CoinGecko API untuk market data
- Sambungkan ke database untuk trade history
- Gunakan environment variables dari .env

FITUR KEAMANAN:
- Login page dengan username/password
- Session management
- API keys tidak pernah expose ke frontend

COLOR SCHEME:
- Dark mode default
- Primary: #1a3a6b (navy blue)
- Accent: #f97316 (orange)
- Success: #16a34a | Danger: #dc2626

Mulai dengan halaman /dashboard dulu, pastikan layout responsif."
```

### Step 2.2 — Build Transaction History

```
Prompt lanjutan:

"Sekarang build halaman /trades dengan:
- Filter by date range, pair, type (buy/sell), status
- Summary row (total trades, profit, loss, win rate)
- Table dengan semua kolom dari spec
- Trade detail modal saat klik row
- Export ke CSV dan Excel
- Pagination (20 records per page)
- Color coding: profit = hijau muda, loss = merah muda"
```

### Step 2.3 — Build Signal & Portfolio Pages

```
Prompt lanjutan:

"Build halaman /signals dan /portfolio:

SIGNALS:
- Signal accuracy summary (30 hari)
- Table semua sinyal dengan outcome tracking
- Chart: accuracy trend per signal type

PORTFOLIO:
- Total portfolio value dengan change dari baseline
- Allocation pie chart (cash vs coins)
- Cumulative P&L line chart (30 hari)
- Holdings breakdown table"
```

---

## ═══ FASE 3: CONNECT MCP & APIs (45 menit) ═══

### Step 3.1 — Test Semua API Connections

Di Antigravity, test satu per satu:

```
Test 1: Indodax Balance
→ Trigger tool: exchange_indodax.get_account_info
→ Expected result: JSON dengan balance IDR dan koin
→ Jika error: Cek API key format dan IP whitelist di Indodax

Test 2: CoinGecko Price
→ Trigger tool: market_data.get_coin_price (ids: bitcoin)
→ Expected result: BTC price dalam IDR
→ Jika error: Cek API key atau hit rate limit

Test 3: Telegram Notification
→ Trigger tool: notifications.send_signal_alert
→ Message: "Test: ARIA berhasil terhubung!"
→ Expected result: Pesan masuk ke HP kamu via Telegram

Test 4: Claude AI
→ Trigger tool: ai_analyzer.analyze_market_condition
→ Input: Data pasar sederhana
→ Expected result: Analisis formatted dari ARIA

Test 5: DEX Screener
→ Trigger tool: dex_data.search_token (query: BONK)
→ Expected result: Token data dari Solana
```

### Step 3.2 — Setup Market Scanner Workflow

```
Di MCP workflow config, aktifkan:

workflow: market_scan
- schedule: "*/5 * * * *" (setiap 5 menit)
- enabled: true

workflow: daily_report
- schedule: "0 7 * * *" (jam 7 pagi WIB)
- enabled: true

workflow: trade_execution
- enabled: true
- requires_human_approval_above_idr: 500000
```

### Step 3.3 — Verify Database Setup

```
Pastikan database tables terbuat:

trades (id, timestamp, pair, type, price, quantity, total_idr, fee, profit_loss, reason, confidence_score, signal_sources, status)
signals (id, timestamp, coin, signal_type, confidence, entry_price, target_price, stop_loss, social_score, volume_score, technical_score, onchain_score, was_profitable, actual_outcome)
learning_logs (id, date, total_trades, win_rate, net_pnl, best_signal, worst_signal, improvements, parameter_changes)
portfolio_snapshots (id, timestamp, total_value_idr, cash_idr, invested_idr, open_positions, daily_pnl, total_pnl)

Jalankan: npm run db:migrate (atau sesuai framework yang digunakan)
```

---

## ═══ FASE 4: TESTING — PAPER TRADING (Minggu 1-2) ═══

### Step 4.1 — Aktifkan Paper Trading Mode

```
Di Settings:
- AUTO_TRADE_ENABLED = false
- FEATURE_PAPER_TRADING = true
- PAPER_TRADING_INITIAL_BALANCE_IDR = 500000

Sistem akan:
- Menganalisis market secara nyata
- TIDAK mengeksekusi order riil
- Mensimulasikan trade dan P&L
- Mencatat learning logs
```

### Step 4.2 — Monitor Selama 2 Minggu

```
Yang perlu dicek setiap hari:

PAGI (07:00 WIB):
→ Baca Daily Report di Telegram
→ Cek apakah ada open positions overnight
→ Review performance kemarin di /trades

SIANG (14:00 WIB):
→ Cek signal quality: apakah sinyal yang dikirim akurat?
→ Review apakah missed any big opportunities

MALAM (21:00 WIB):
→ Review end-of-day positions
→ Catat manual notes tentang market hari ini
```

### Step 4.3 — Evaluasi Paper Trading

Setelah 2 minggu paper trading, evaluasi:

```
LANJUT KE LIVE jika:
✅ Win rate >50% di paper trading
✅ Net P&L positif (tidak harus besar)
✅ Tidak ada bug atau error sistematis
✅ Signal quality terasa reliable
✅ Kamu paham cara kerja sistem

TUNDA LIVE jika:
❌ Win rate <45%
❌ Net P&L negatif
❌ Sering error atau signal salah
❌ Kamu belum paham cara kerja sistem
→ Lanjutkan paper trading, analisis apa yang salah
```

---

## ═══ FASE 5: GO LIVE (Setelah Paper Trading OK) ═══

### Step 5.1 — Switch ke Live Mode

```
Di Settings:
- AUTO_TRADE_ENABLED = false  ← TETAP false untuk bulan pertama live!
- FEATURE_PAPER_TRADING = false
- HUMAN_APPROVAL_THRESHOLD_IDR = 100000  ← Semua trade perlu approve

Artinya:
- ARIA menganalisis dan mengirim sinyal via Telegram
- KAMU yang memutuskan mau eksekusi atau tidak
- Kontrol tetap 100% di tangan kamu
```

### Step 5.2 — Eksekusi Trade Pertama (Manual)

```
Skenario: ARIA kirim sinyal ke Telegram

ARIA Alert @14:32 WIB:
═══════════════════════
🎯 BUY SIGNAL: SOL/IDR
Entry Zone: Rp 245,000 – 248,000
Target 1: Rp 318,500 (+30%)
Target 2: Rp 441,000 (+80%)
Stop Loss: Rp 196,000 (-20%)
Position Size: Rp 50,000 (10% modal)
Confidence: 78/100
═══════════════════════
Signals: Volume spike (+420%), Social +180%, RSI 58
Rug Check: N/A (CEX coin)

Keputusanmu:
→ Jika mau eksekusi: Buka Indodax, beli SOL senilai Rp 50,000
→ Jika tidak mau: Abaikan signal
→ Track hasilnya untuk evaluasi accuracy
```

### Step 5.3 — Progressif Increase Trust Level

```
Minggu 1 live: Manual semua trade, track accuracy
Minggu 2 live: Jika accuracy >60%, bisa increase position slightly
Minggu 3-4: Jika consistent, pertimbangkan:
  AUTO_TRADE_ENABLED = true
  HUMAN_APPROVAL_THRESHOLD_IDR = 500000
  (Artinya trade <Rp500rb otomatis, >Rp500rb perlu approve)
```

---

## ═══ FASE 6: VPS DEPLOYMENT (Opsional — untuk 24/7) ═══

### Step 6.1 — Pilih dan Setup VPS

```
Rekomendasi: Contabo VPS S
- RAM: 8 GB
- Storage: 200 GB SSD
- Harga: ~Rp 96,000/bulan
- Lokasi: Singapore (latency rendah ke Indonesia)
- URL: https://contabo.com

Alternatif:
- DigitalOcean Droplet $6/bln = ~Rp 96,000
- Hostinger VPS $3.99/bln = ~Rp 63,000 (RAM lebih kecil)
```

### Step 6.2 — Server Setup

```bash
# 1. SSH ke server
ssh root@your_server_ip

# 2. Update sistem
apt update && apt upgrade -y

# 3. Install Node.js 20
curl -fsSL https://deb.nodesource.com/setup_20.x | bash -
apt-get install -y nodejs

# 4. Install PM2 (process manager)
npm install -g pm2

# 5. Install Nginx (web server / reverse proxy)
apt install nginx -y

# 6. Install Certbot (SSL gratis)
apt install certbot python3-certbot-nginx -y

# 7. Clone atau upload project kamu
cd /var/www
mkdir aria-trading
cd aria-trading
# Upload files via SFTP atau Git clone

# 8. Install dependencies
npm install

# 9. Copy dan isi .env
cp 04_ENV_EXAMPLE.env .env
nano .env
# Isi semua variable yang dibutuhkan

# 10. Setup database
npm run db:migrate

# 11. Build Next.js (jika menggunakan Next.js)
npm run build
```

### Step 6.3 — PM2 Configuration

```javascript
// ecosystem.config.js — buat file ini di root project

module.exports = {
  apps: [
    {
      name: 'aria-dashboard',
      script: 'npm',
      args: 'start',
      cwd: '/var/www/aria-trading',
      env: {
        NODE_ENV: 'production',
        PORT: 3000
      },
      watch: false,
      max_memory_restart: '500M',
      log_date_format: 'YYYY-MM-DD HH:mm:ss',
      error_file: '/var/log/pm2/aria-error.log',
      out_file: '/var/log/pm2/aria-out.log'
    },
    {
      name: 'aria-scanner',
      script: 'node',
      args: 'src/scanner/index.js',
      cwd: '/var/www/aria-trading',
      watch: false,
      restart_delay: 5000,
      max_memory_restart: '300M'
    }
  ]
};
```

```bash
# Start dengan PM2
pm2 start ecosystem.config.js

# Save untuk auto-restart setelah reboot
pm2 save
pm2 startup
# Jalankan command yang ditampilkan (biasanya mulai dengan "sudo env PATH=...")

# Cek status
pm2 status
pm2 logs aria-dashboard
```

### Step 6.4 — Nginx Config (Domain + SSL)

```nginx
# /etc/nginx/sites-available/aria-trading

server {
    listen 80;
    server_name yourdomain.com www.yourdomain.com;
    
    # Redirect HTTP ke HTTPS
    return 301 https://$server_name$request_uri;
}

server {
    listen 443 ssl;
    server_name yourdomain.com www.yourdomain.com;
    
    # SSL certificates (dari Let's Encrypt)
    ssl_certificate /etc/letsencrypt/live/yourdomain.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/yourdomain.com/privkey.pem;
    
    # Security headers
    add_header X-Frame-Options SAMEORIGIN;
    add_header X-Content-Type-Options nosniff;
    add_header X-XSS-Protection "1; mode=block";
    
    location / {
        proxy_pass http://localhost:3000;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection 'upgrade';
        proxy_set_header Host $host;
        proxy_cache_bypass $http_upgrade;
        proxy_set_header X-Real-IP $remote_addr;
    }
}
```

```bash
# Enable site
ln -s /etc/nginx/sites-available/aria-trading /etc/nginx/sites-enabled/
nginx -t  # Test config
systemctl reload nginx

# Get SSL certificate
certbot --nginx -d yourdomain.com -d www.yourdomain.com

# Auto-renew SSL
crontab -e
# Tambahkan: 0 12 * * * /usr/bin/certbot renew --quiet
```

---

## ═══ TROUBLESHOOTING GUIDE ═══

### Error: "Indodax API Authentication Failed"
```
Penyebab:
- Signature HMAC tidak match
- Nonce tidak valid (harus timestamp_ms yang unik)
- API key salah

Solusi:
1. Pastikan nonce = Date.now() (Unix timestamp dalam milidetik)
2. Pastikan signature menggunakan HMAC-SHA512
3. Format: signature = HMAC-SHA512(body_params, secret_key)
4. Double check API key dan secret key (tidak ada spasi)
```

### Error: "CoinGecko Rate Limit Exceeded"
```
Penyebab:
- Terlalu banyak request per menit (free tier: 30/menit)

Solusi:
1. Tambah delay antara requests: setTimeout(500ms)
2. Implement caching (simpan result 5 menit ke Redis/memory)
3. Atau upgrade ke CoinGecko Pro
```

### Error: "LunarCrush API 401"
```
Penyebab:
- API key expired atau invalid
- Plan tidak support endpoint yang diakses

Solusi:
1. Cek di LunarCrush dashboard apakah key aktif
2. Untuk free plan, beberapa endpoint terbatas
3. Gunakan public endpoints tanpa auth untuk free plan
```

### Telegram Bot Tidak Menerima Pesan
```
Langkah debug:
1. Pastikan bot token benar
2. Pastikan chat_id benar (cek via getUpdates)
3. Test manual: GET https://api.telegram.org/bot{TOKEN}/getMe
4. Pastikan kamu sudah pernah chat bot (start conversation dulu)
5. Untuk group chat: tambahkan bot ke group, gunakan group chat_id
```

### Database Migration Error
```
Solusi umum:
1. Hapus database file jika masih development: rm aria_trading.db
2. Jalankan ulang: npm run db:migrate
3. Cek schema file untuk syntax error
4. Pastikan Prisma atau ORM yang digunakan terinstall: npm install
```

---

## ═══ SECURITY CHECKLIST ═══

Sebelum go live, pastikan semua ini sudah dilakukan:

```
KEAMANAN API KEYS:
□ File .env tidak di-commit ke Git (ada di .gitignore)
□ Indodax API TIDAK memiliki permission Withdraw
□ API keys disimpan di environment variables, bukan hardcode
□ API keys berbeda untuk development dan production

KEAMANAN DASHBOARD:
□ Dashboard protected dengan username/password
□ Password kuat (min 12 karakter, mix huruf/angka/simbol)
□ HTTPS aktif jika deploy ke VPS
□ Dashboard tidak accessible dari IP asing (whitelist IP opsional)

KEAMANAN TRADING:
□ AUTO_TRADE_ENABLED = false untuk bulan pertama
□ HUMAN_APPROVAL_THRESHOLD ditetapkan
□ Stop loss aktif dan tidak bisa di-bypass
□ Daily circuit breaker aktif

BACKUP:
□ Database di-backup harian ke lokasi terpisah
□ .env file disimpan aman (password manager)
□ API keys dicatat di tempat yang aman
```

---

## ═══ MONITORING & MAINTENANCE ═══

### Daily Checklist (5 menit)
```
□ Baca Daily Report dari Telegram (jam 07:00 WIB)
□ Cek dashboard untuk open positions
□ Pastikan semua API connections ✅
□ Review signal accuracy kemarin
```

### Weekly Checklist (30 menit)
```
□ Review 7-day performance
□ Cek apakah ada parameter yang perlu adjustment
□ Review learning logs, apakah ARIA improving?
□ Backup database
□ Update dependencies jika ada security patches
```

### Monthly Checklist (2 jam)
```
□ Full performance analysis (Sharpe, profit factor, max drawdown)
□ Evaluate apakah strategi masih relevan dengan market condition
□ Review dan update knowledge base jika ada update regulasi/pasar
□ Pertimbangkan scale up modal jika consistent profitable
□ Renewal VPS / tool subscriptions jika diperlukan
```

---

## ═══ SKENARIO ESCALATION ═══

### Jika ARIA Rugi Terus (3 Hari Berturut)
```
1. JANGAN nambah modal
2. Switch ke paper trading mode
3. Analisis learning logs: pola kesalahan apa?
4. Cek apakah market regime berubah (bull→bear?)
5. Review system prompt untuk adjustment
6. Resume live trading hanya setelah 1 minggu paper trading profitable
```

### Jika Ada Bug Sistem
```
1. Immediately: pm2 stop all (stop semua proses)
2. Set AUTO_TRADE_ENABLED = false
3. Cek open positions di Indodax — close manual jika perlu
4. Review error logs: pm2 logs aria-scanner
5. Fix bug, test di paper trading dulu
6. Restart setelah yakin fix: pm2 restart all
```

### Jika Exchange Maintenance / API Down
```
1. ARIA otomatis switch ke monitoring-only mode
2. Open positions tetap ada di exchange (tidak cancel)
3. Monitor harga secara manual selama downtime
4. Restart ARIA setelah API normal kembali
```

---

## ═══ NEXT STEPS — ROADMAP ═══

```
BULAN 1 (Sekarang):
✅ Setup selesai
✅ Paper trading 2 minggu
✅ Go live manual
□ Kumpulkan data trading pertama

BULAN 2-3:
□ Upgrade LunarCrush ke Pro ($24/bln)
□ Setup VPS untuk 24/7
□ Aktifkan auto-trading untuk trade kecil
□ Tambah modal jika profitable

BULAN 4-6:
□ Full automation dengan oversight
□ Tambah strategi: grid trading untuk BTC sideways
□ Explore Solana DEX jika market kondisi bagus
□ Optimize parameter berdasarkan 3 bulan data riil
```

---

*Deployment Guide v1.0 — ARIA AI Trading Agent*
*Untuk pertanyaan dan troubleshooting: gunakan learning reports ARIA untuk analisis*
*Selalu ingat: Crypto trading mengandung risiko tinggi. Modal yang digunakan adalah uang yang siap hilang.*
