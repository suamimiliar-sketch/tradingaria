# ARIA Workflow Knowledge (Live Trading)

## Tujuan Sistem
- Menjalankan trading otomatis dengan eksekusi disiplin, modal terpakai efisien, dan risiko terkendali.
- Menjaga stabilitas runtime: workflow tidak overlap, stack ringan, dan proses terkoordinasi.
- Mencapai target profit harian dengan loop evaluasi-learning setiap akhir sesi.

## Workflow Utama
1. Market Snapshot
- Ambil data market terpadu (`aria_market.get_full_market_snapshot`), termasuk fear-greed, harga, orderbook, dan news risk.

2. Signal Scan
- Jalankan MTF scan (`aria_signals.run_signal_scan`) untuk coin core + dynamic.
- Klasifikasi BUY/SELL/WATCH berbasis score + sell pressure.

3. Risk Gate & Position Sizing
- Validasi dengan circuit breaker, exposure, probability, correlation, max open positions (`aria_risk.validate_trade`).
- Position sizing gabungan Van Tharp + Kelly dengan hard cap modal.

4. Order Execution
- BUY via `smart_buy`/`place_order`.
- SELL via trail/profit harvest/signal sell/smart exit.
- Semua trade dicatat ke DB `trades`.

5. Realtime Layer
- WebSocket + Reactive engine menangani trailing stop, grid fills, dan pergerakan signifikan.

## Koordinasi Stack (Agar Tidak Bertumpuk)
- Trigger scan session-aware 1 menit hanya sebagai checker.
- Scan dieksekusi jika interval tercapai dan **scan sebelumnya sudah selesai**.
- End-session jam 22:00 dijalankan dalam **single bundle** terurut:
  1. profit check
  2. nightly liquidation
  3. session learning loop

## Guard Eksekusi Market (Indodax Integrity)
- Sebelum order live dieksekusi, sistem cek:
  - deviasi harga order vs last ticker
  - spread bid/ask
  - estimasi slippage sisi buy/sell
- Jika anomali melewati batas env, order diblokir (`Market guard blocked`).

## Anti-Hallucination
- Keputusan BUY/SELL tidak boleh bergantung pada narasi AI.
- Reasoning operasional dibuat deterministik dari data yang memang ada:
  - score
  - probability
  - regime / trend 4H
  - MTF
  - RSI / volume / MACD / support
  - MI bonus + confidence
- Claude hanya opsional sebagai `ai_note`, dan default live runtime sekarang tidak memanggil AI per-entry.
- Market Intelligence hanya boleh mengubah score kecil jika confidence data cukup. Data tipis tidak boleh mendorong keputusan agresif.

## Waktu Sistem
- Timestamp mentah PM2 / server VPS mengikuti timezone server (`UTC`).
- Ringkasan operasional dan jadwal strategi dibaca dalam `WIB`.
- Contoh: log server `2026-03-10 12:51:27 UTC` = `2026-03-10 19:51:27 WIB`.

## Parameter Inti (Current Baseline)
- `RISK_PCT_PER_TRADE=85`
- `MAX_POSITION_SIZE_PCT=90`
- `CASH_BUFFER_PCT=5`
- `MAX_OPEN_POSITIONS=4`
- `MAX_TOTAL_EXPOSURE_PCT=90`
- `BUY_SCORE_THRESHOLD` & `SELL_SCORE_THRESHOLD` dipakai untuk keseimbangan entry/exit.

## Basis Modal Real
- Untuk mode live, modal evaluasi tidak lagi mengacu ke `TOTAL_CAPITAL_IDR` statis.
- Basis modal real memakai `net deposit akun` = total deposit IDR sukses dikurangi total withdrawal IDR sukses dari histori akun Indodax.
- `trading capital` dan `funded capital` dipisahkan:
  - `funded capital`: basis evaluasi dan analytics.
  - `trading capital`: saldo/kapital yang sedang dipakai bot saat ini.
- Runtime startup dan learning report sekarang menampilkan keduanya sekaligus agar tidak misleading.
- Valuasi live memakai satu helper bersama:
  - balance live
  - balance hold
  - ticker publik Indodax per coin
- Dengan begitu angka berikut harus konsisten:
  - `Held value`
  - `Capital basis`
  - `Trading equity`
  - `Learning report`
- Jika ada gap besar antara `funded capital` dan `trading capital`, itu dibaca sebagai `capital gap` dan harus dicek ke:
  - withdrawal manual
  - aset yang belum terbaca
  - saldo yang memang sudah keluar dari akun trading aktif

## Drawdown Riil
- `live equity` = IDR available + mark-to-market seluruh aset live.
- `equity delta` = live equity - funded capital.
- `drawdown riil` = max(0, funded capital - live equity).
- Angka ini dipakai di learning report agar performa akun tidak tertukar dengan sekadar free cash.

## Drawdown-Aware Exit
- Exit engine sekarang membaca `drawdown riil`.
- Saat drawdown membesar:
  - `profit harvest` bisa aktif dengan profit minimum lebih rendah
  - `signal sell` threshold diturunkan ringan
  - `smart exit` dan `tighten trail` aktif lebih cepat
- Tujuannya bukan panic sell, tapi mempercepat proteksi equity saat akun sedang tertekan.

## Regime-Aware Exit
- Exit juga membaca `regime` coin:
  - `TRENDING`: threshold sell sedikit lebih ketat agar winner bisa berlari.
  - `TRANSITION` / `RANGING`: exit sedikit dipercepat.
  - `VOLATILE`: tighten trail dan smart exit aktif lebih cepat.
- Tujuannya menjaga keseimbangan antara profit capture dan capital protection.

## Gate Entry Adaptif
- `MTF confirmation` tidak lagi memakai angka mati `70`.
- Override score sekarang adaptif terhadap runtime threshold:
  - basis minimum `55`
  - ikut naik jika `MIN_CONFIDENCE_SCORE` dinaikkan oleh auto-tuning/manual config
- Efeknya:
  - sinyal `52-58` yang layak tidak otomatis mati jika risk profile sedang lebih agresif
  - tetapi saat performa melemah, gate ikut mengetat kembali

## Learning Loop (End of Session)
1. Rekonsiliasi outcome keputusan BUY terhadap SELL yang sudah terealisasi (`reconcile_decision_outcomes`).
2. Hitung akurasi sinyal 30 hari.
3. Hitung `deployment ratio modal` dari cost basis posisi aktif vs kas tersedia.
4. Hitung `API anomaly score` dari `errors`, `scan_metrics`, failed order, dan `Market guard blocked`.
5. Hitung auto-tuning aggressiveness berbasis `win-rate` 3 hari rolling.
6. Generate daily report + session learning points.
7. Simpan ke `learning_reports` dan kirim ringkasan ke Telegram.

## Checklist Operasional Harian
1. Cek bot online + workflow jalan (scan, report, end-session).
2. Cek distribusi BUY/SELL per pair di DB.
3. Cek trade size rata-rata terhadap modal (pastikan tidak under-deployed).
4. Cek event `Market guard blocked` (indikasi anomali harga/spread).
5. Cek `deployment ratio` dan `API anomaly score` di laporan harian.
6. Review hasil auto-tuning 3 hari rolling sebelum ubah parameter manual.

## Prinsip Tuning Menuju Target
- Prioritaskan stabilitas edge: hindari overfit harian.
- Naikkan agresivitas hanya jika:
  - win rate cukup,
  - slippage normal,
  - fail order rendah.
- Jika churn sell tinggi, perketat threshold sell atau tambah hold cooldown.
- Auto-tuning hanya menggeser threshold secara kecil agar adaptif tapi tetap stabil.
