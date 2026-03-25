# ARIA v2.3 — Deploy ke VPS untuk 24/7 Trading

## Kenapa Perlu VPS?

ARIA saat ini jalan di laptop kamu (localhost). Artinya:
- **Laptop mati/sleep** = bot mati, trailing stop tidak terproteksi
- **WiFi putus** = WebSocket disconnect, miss peluang
- **Laptop harus nyala 24/7** = tidak praktis

Solusi: **VPS (Virtual Private Server)** — server yang nyala 24/7 di data center.

---

## Pilihan VPS (Murah & Cukup untuk ARIA)

| Provider | Plan | Harga/bulan | RAM | Lokasi |
|----------|------|-------------|-----|--------|
| **Hostinger** | KVM 1 | Rp 63,000 | 4 GB | Singapore |
| **DigitalOcean** | Basic Droplet | Rp 96,000 | 1 GB | Singapore |
| **Contabo** | VPS S | Rp 96,000 | 8 GB | Singapore |

**Rekomendasi**: Hostinger KVM 1 (paling murah, cukup untuk ARIA).

---

## Quick Deploy (15 menit)

### Step 1: Beli VPS
1. Buka https://hostinger.co.id/vps-hosting (atau provider pilihan)
2. Pilih plan KVM 1
3. Pilih OS: **Ubuntu 22.04**
4. Pilih lokasi: **Singapore** (dekat ke Indodax & Binance)
5. Set password root

### Step 2: SSH ke VPS
```bash
ssh root@YOUR_VPS_IP
```

### Step 3: Install dependencies
```bash
# Update & install Python + Node
apt update && apt upgrade -y
apt install -y python3 python3-pip nodejs npm git

# Install PM2 (process manager — keeps bot alive 24/7)
npm install -g pm2
```

### Step 4: Upload project
Dari laptop kamu (buka terminal/CMD baru):
```bash
scp -r "D:\antigravity file project\trading\*" root@YOUR_VPS_IP:/var/www/aria-trading/
```

Atau pakai FileZilla (SFTP):
- Host: YOUR_VPS_IP
- User: root
- Password: (password VPS)
- Upload semua file ke `/var/www/aria-trading/`

### Step 5: Install Python packages
```bash
cd /var/www/aria-trading
pip3 install -r requirements.txt
npm install
```

### Step 6: Configure .env
```bash
nano .env
# Pastikan semua API key sudah benar
# PAPER_TRADING=false  (untuk live trading)
# WS_ENABLED=true      (untuk reactive engine)
```

### Step 7: Start dengan PM2
```bash
# Start kedua proses (Python agent + Node dashboard)
pm2 start ecosystem.config.js --env production

# Auto-restart setelah VPS reboot
pm2 save
pm2 startup
# Jalankan command yang ditampilkan PM2 (copy-paste)

# Cek status
pm2 status
```

Output seharusnya:
```
┌─────┬──────────────────┬─────────────┬──────┬────────┐
│ id  │ name             │ status      │ cpu  │ mem    │
├─────┼──────────────────┼─────────────┼──────┼────────┤
│ 0   │ aria-agent       │ online      │ 2%   │ 80MB   │
│ 1   │ aria-dashboard   │ online      │ 0.5% │ 40MB   │
└─────┴──────────────────┴─────────────┴──────┴────────┘
```

### Step 8: Verify
```bash
# Cek bot log
pm2 logs aria-agent --lines 20

# Cek dashboard
curl http://localhost:3000/api/ping

# Cek dari HP/laptop: buka browser
# http://YOUR_VPS_IP:3000
```

---

## Monitoring dari HP

Setelah deploy, kamu monitor lewat:

1. **Telegram** — ARIA kirim notifikasi otomatis:
   - Scan results setiap 30 menit
   - Trading signals (BUY/SELL)
   - Trailing stop triggers (instant via WebSocket)
   - Daily reports jam 07:00 WIB
   - Error alerts

2. **Dashboard** — Buka `http://YOUR_VPS_IP:3000` dari browser

3. **SSH** — Cek langsung:
   ```bash
   pm2 status          # Semua proses
   pm2 logs aria-agent # Log real-time
   pm2 monit           # CPU/RAM usage
   ```

---

## Arsitektur di VPS

```
VPS (Ubuntu, 24/7)
├── PM2 Process Manager
│   ├── aria-agent (Python)
│   │   ├── WebSocket → wss://ws3.indodax.com
│   │   ├── ReactiveEngine (trailing stops, grid fills)
│   │   ├── Periodic scan every 30 min
│   │   ├── DCA weekly
│   │   └── Telegram alerts → your phone
│   │
│   └── aria-dashboard (Node.js)
│       ├── Express API (:3000)
│       └── Web UI (charts, trades, signals)
│
├── aria.db (SQLite — semua data lokal)
└── logs/ (PM2 auto-rotate)
```

---

## Troubleshooting

### Bot crash / restart terus
```bash
pm2 logs aria-agent --err --lines 50
# Baca error, biasanya: missing package, API key salah, dll
```

### WebSocket disconnect
```bash
pm2 logs aria-agent | grep "WS"
# Auto-reconnect sudah built-in (exponential backoff)
```

### Dashboard tidak bisa diakses
```bash
# Cek apakah port 3000 terbuka
ufw allow 3000
pm2 restart aria-dashboard
```

### Update code
```bash
# Dari laptop, upload file yang berubah:
scp aria_agent.py root@YOUR_VPS_IP:/var/www/aria-trading/

# Di VPS, restart:
pm2 restart aria-agent
```

---

## Biaya Bulanan Total

| Item | Biaya |
|------|-------|
| VPS Hostinger KVM 1 | Rp 63,000 |
| Domain (opsional) | Rp 15,000 |
| Anthropic API (Claude) | Rp 80,000 |
| **Total** | **~Rp 158,000/bulan** |

Trading capital tetap di Indodax (Rp 650,000).
ROI target 5%/bulan = Rp 32,500 → VPS bayar sendiri setelah ~5 bulan.
