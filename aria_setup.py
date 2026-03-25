# ═══════════════════════════════════════════════════════════
# ARIA — Setup Wizard
# Interactive CLI to configure all API keys and write .env
# ═══════════════════════════════════════════════════════════
import os
import sys
import hmac
import hashlib
import requests
import time
from urllib.parse import urlencode
from pathlib import Path

ENV_PATH = Path(".env")

# ── Color helpers (no external deps) ─────────────────────────
def green(s):  return f"\033[92m{s}\033[0m"
def red(s):    return f"\033[91m{s}\033[0m"
def yellow(s): return f"\033[93m{s}\033[0m"
def cyan(s):   return f"\033[96m{s}\033[0m"
def bold(s):   return f"\033[1m{s}\033[0m"

def header():
    print("\n" + "═"*52)
    print(bold("  🤖 ARIA AI Trading Agent — Setup Wizard"))
    print("  Antigravity Platform | v2.3 (100% Free APIs)")
    print("═"*52 + "\n")

def ask(prompt: str, default: str = "", secret: bool = False) -> str:
    """Prompt user for input with optional default."""
    disp   = f"[{default}]" if default else ""
    prefix = f"  → {prompt} {disp}: "
    if secret:
        import getpass
        val = getpass.getpass(prefix)
    else:
        val = input(prefix).strip()
    return val if val else default

def ok(msg):    print(f"  {green('✅')} {msg}")
def fail(msg):  print(f"  {red('❌')} {msg}")
def warn(msg):  print(f"  {yellow('⚠️')} {msg}")
def info(msg):  print(f"  {cyan('ℹ️')} {msg}")

# ── API Tests ─────────────────────────────────────────────────
def test_binance_public() -> bool:
    """Test Binance public API (no auth needed)."""
    try:
        r = requests.get("https://api.binance.com/api/v3/ping", timeout=6)
        return r.status_code == 200
    except:
        return False

def test_indodax_public() -> bool:
    try:
        r = requests.get("https://indodax.com/api/server_time", timeout=6)
        return r.status_code == 200
    except:
        return False

def test_indodax_private(api_key: str, secret_key: str) -> tuple[bool, str]:
    """Test private Indodax API with HMAC-SHA512."""
    try:
        nonce  = str(int(time.time() * 1000))
        params = {"method": "getInfo", "nonce": nonce}
        body   = urlencode(params)
        sig    = hmac.new(secret_key.encode(), body.encode(), hashlib.sha512).hexdigest()
        r = requests.post(
            "https://indodax.com/tapi", data=body,
            headers={"Key": api_key, "Sign": sig,
                     "Content-Type": "application/x-www-form-urlencoded"},
            timeout=8
        )
        resp = r.json()
        if resp.get("success") == 1:
            idr = resp["return"]["balance"].get("idr", 0)
            return True, f"IDR Balance: Rp {float(idr):,.0f}"
        return False, resp.get("error", "Unknown error")
    except Exception as e:
        return False, str(e)

def test_telegram(token: str) -> tuple[bool, str]:
    try:
        r = requests.get(f"https://api.telegram.org/bot{token}/getMe", timeout=6)
        resp = r.json()
        if resp.get("ok"):
            return True, f"Bot: @{resp['result']['username']}"
        return False, resp.get("description","Invalid token")
    except Exception as e:
        return False, str(e)

def test_anthropic(api_key: str) -> bool:
    try:
        r = requests.get(
            "https://api.anthropic.com/v1/models",
            headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"},
            timeout=6
        )
        return r.status_code == 200
    except:
        return False

def test_fear_greed() -> bool:
    try:
        r = requests.get("https://api.alternative.me/fng/?limit=1", timeout=6)
        return r.status_code == 200
    except:
        return False

def test_dexscreener() -> bool:
    try:
        r = requests.get("https://api.dexscreener.com/latest/dex/search?q=btc", timeout=6)
        return r.status_code == 200
    except:
        return False

# ── Read existing .env ────────────────────────────────────────
def read_env() -> dict:
    env = {}
    if ENV_PATH.exists():
        for line in ENV_PATH.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                env[k.strip()] = v.strip()
    return env

def write_env(env: dict):
    lines = [
        "# ARIA AI Trading Agent — Environment Configuration",
        f"# Generated: {time.strftime('%Y-%m-%d %H:%M')} WIB",
        "",
        "# ── App Settings ─────────────────────────────────",
        f"APP_PORT={env.get('APP_PORT','3000')}",
        f"DB_PATH={env.get('DB_PATH','aria.db')}",
        f"SCAN_INTERVAL_MINUTES={env.get('SCAN_INTERVAL_MINUTES','15')}",
        f"LOG_FILE={env.get('LOG_FILE','aria.log')}",
        f"ANALYTICS_PERIOD_DAYS={env.get('ANALYTICS_PERIOD_DAYS','30')}",
        "",
        "# ── Risk Profile ───────────────────────────────",
        f"RISK_PROFILE={env.get('RISK_PROFILE','normal')}  # conservative | normal | aggressive",
        "",
        "# ── Trading Parameters ────────────────────────",
        f"PAPER_TRADING={env.get('PAPER_TRADING','true')}",
        f"AUTO_TRADE_ENABLED={env.get('AUTO_TRADE_ENABLED','false')}",
        f"TOTAL_CAPITAL_IDR={env.get('TOTAL_CAPITAL_IDR','500000')}",
        f"STOP_LOSS_PCT={env.get('STOP_LOSS_PCT','20')}",
        f"TAKE_PROFIT_1_PCT={env.get('TAKE_PROFIT_1_PCT','30')}",
        f"TAKE_PROFIT_2_PCT={env.get('TAKE_PROFIT_2_PCT','50')}",
        f"TAKE_PROFIT_3_PCT={env.get('TAKE_PROFIT_3_PCT','100')}",
        f"DAILY_LOSS_LIMIT_PCT={env.get('DAILY_LOSS_LIMIT_PCT','5')}",
        f"WEEKLY_LOSS_LIMIT_PCT={env.get('WEEKLY_LOSS_LIMIT_PCT','10')}",
        f"TG_MANUAL_APPROVE_ABOVE={env.get('TG_MANUAL_APPROVE_ABOVE','100000')}",
        "",
        "# ── Risk Params (leave blank to use profile defaults) ─",
        f"# MIN_CONFIDENCE_SCORE={env.get('MIN_CONFIDENCE_SCORE','')}",
        f"# MAX_OPEN_POSITIONS={env.get('MAX_OPEN_POSITIONS','')}",
        f"# MAX_POSITION_SIZE_PCT={env.get('MAX_POSITION_SIZE_PCT','')}",
        f"# CASH_BUFFER_PCT={env.get('CASH_BUFFER_PCT','')}",
        f"# RISK_PCT_PER_TRADE={env.get('RISK_PCT_PER_TRADE','')}",
        "",
        "# ── ATR & Trailing Stop ────────────────────────",
        f"ATR_SL_MULTIPLIER={env.get('ATR_SL_MULTIPLIER','2.0')}",
        f"ATR_TRAILING_MULT={env.get('ATR_TRAILING_MULT','1.5')}",
        "",
        "# ── Limit Order & Scale-In ─────────────────────",
        f"LIMIT_ORDER_BUFFER_PCT={env.get('LIMIT_ORDER_BUFFER_PCT','1.5')}",
        f"LIMIT_ORDER_TIMEOUT_MIN={env.get('LIMIT_ORDER_TIMEOUT_MIN','60')}",
        f"SCALE_IN_ENABLED={env.get('SCALE_IN_ENABLED','true')}",
        "",
        "# ── Indodax API ───────────────────────────────",
        f"INDODAX_API_KEY={env.get('INDODAX_API_KEY','')}",
        f"INDODAX_SECRET_KEY={env.get('INDODAX_SECRET_KEY','')}",
        "",
        "# ── CryptoCompare (News Calendar, opsional) ────────",
        f"CRYPTOCOMPARE_API_KEY={env.get('CRYPTOCOMPARE_API_KEY','')}  # opsional, naikkan rate limit",
        "",
        "# ── Telegram Bot ──────────────────────────────",
        f"TELEGRAM_BOT_TOKEN={env.get('TELEGRAM_BOT_TOKEN','')}",
        f"TELEGRAM_CHAT_ID={env.get('TELEGRAM_CHAT_ID','')}",
        "",
        "# ── Claude AI (Anthropic) ───────────────────────",
        f"ANTHROPIC_API_KEY={env.get('ANTHROPIC_API_KEY','')}",
        "",
        "# ── Notification Settings ───────────────────────",
        f"NOTIFY_SIGNALS={env.get('NOTIFY_SIGNALS','true')}",
        f"NOTIFY_TRADES={env.get('NOTIFY_TRADES','true')}",
        f"NOTIFY_DAILY_REPORT={env.get('NOTIFY_DAILY_REPORT','true')}",
        f"DAILY_REPORT_HOUR_WIB={env.get('DAILY_REPORT_HOUR_WIB','7')}",
        "",
        "# ── Backtesting ────────────────────────────────",
        f"BACKTEST_SLIPPAGE_PCT={env.get('BACKTEST_SLIPPAGE_PCT','0.1')}",
        f"BACKTEST_COMMISSION_PCT={env.get('BACKTEST_COMMISSION_PCT','0.3')}",
    ]
    ENV_PATH.write_text("\n".join(lines), encoding="utf-8")

# ── Main Setup Flow ───────────────────────────────────────────
def run_setup():
    header()
    env = read_env()

    print(bold("📋 LANGKAH 1: Trading Parameters"))
    print("  (Tekan Enter untuk pakai nilai default)\n")
    env["TOTAL_CAPITAL_IDR"]      = ask("Modal awal (IDR)", env.get("TOTAL_CAPITAL_IDR","500000"))
    env["PAPER_TRADING"]          = ask("Paper trading dulu? [true/false]", env.get("PAPER_TRADING","true"))
    env["MIN_CONFIDENCE_SCORE"]   = ask("Min confidence score (0-100)", env.get("MIN_CONFIDENCE_SCORE","60"))
    env["SCAN_INTERVAL_MINUTES"]  = ask("Scan interval (menit)", env.get("SCAN_INTERVAL_MINUTES","15"))
    env["DAILY_REPORT_HOUR_WIB"]  = ask("Jam laporan harian WIB (0-23)", env.get("DAILY_REPORT_HOUR_WIB","7"))

    print(f"\n{bold('📋 LANGKAH 2: Indodax API')}")
    is_paper = env.get("PAPER_TRADING","true").lower() == "true"
    if is_paper:
        print(f"  {cyan('Mode PAPER TRADING — API key Indodax opsional.')}")
        print(f"  (Isi jika sudah punya, atau tekan Enter untuk skip)\n")
    else:
        print(f"  Buat API key di: {cyan('https://indodax.com/api_information')}")
        print(f"  {yellow('PENTING: Jangan centang izin WITHDRAW!')}")
        print(f"  {yellow('Callback URL: isi dengan https://example.com')}")
        print(f"  {cyan('(ARIA tidak pakai callback, URL apapun yang valid bisa dipakai)')}\n")

    env["INDODAX_API_KEY"]    = ask("Indodax API Key (Enter untuk skip)", env.get("INDODAX_API_KEY",""), secret=False)
    if env["INDODAX_API_KEY"]:
        env["INDODAX_SECRET_KEY"] = ask("Indodax Secret Key", env.get("INDODAX_SECRET_KEY",""), secret=True)
        if env["INDODAX_API_KEY"] and env["INDODAX_SECRET_KEY"]:
            print("  Menguji koneksi Indodax...", end=" ", flush=True)
            ok_priv, msg = test_indodax_private(env["INDODAX_API_KEY"], env["INDODAX_SECRET_KEY"])
            if ok_priv:
                ok(f"Indodax Private API terhubung | {msg}")
            else:
                fail(f"Indodax Private API gagal: {msg}")
                warn("API key disimpan, cek kembali key-nya nanti.")
    else:
        env["INDODAX_SECRET_KEY"] = env.get("INDODAX_SECRET_KEY","")
        warn("Indodax API key dikosongkan — hanya bisa paper trading.")

    print(f"\n{bold('📋 LANGKAH 2b: Risk Profile')}")
    print(f"  conservative = risiko rendah | normal = seimbang | aggressive = risiko tinggi")
    print(f"  {cyan('Rekomendasi untuk pemula: conservative')}\n")
    env["RISK_PROFILE"] = ask("Risk profile [conservative/normal/aggressive]",
                               env.get("RISK_PROFILE","normal"))

    print(f"\n{bold('📋 LANGKAH 3: Cek Koneksi Binance (Gratis, tanpa API key)')}")
    print("  Menguji Binance Public API...", end=" ", flush=True)
    if test_binance_public():
        ok("Binance Public API terhubung (harga, volume, trending)")
    else:
        fail("Binance API gagal — cek koneksi internet")
        warn("ARIA tetap bisa jalan dengan data Indodax saja.")

    print(f"\n{bold('📋 LANGKAH 4: Telegram Bot')}")
    print(f"  Buat bot: chat dengan {cyan('@BotFather')} di Telegram → /newbot")
    print(f"  Dapatkan Chat ID: chat {cyan('@userinfobot')} dan kirim /start\n")
    env["TELEGRAM_BOT_TOKEN"] = ask("Telegram Bot Token", env.get("TELEGRAM_BOT_TOKEN",""), secret=True)
    env["TELEGRAM_CHAT_ID"]   = ask("Telegram Chat ID", env.get("TELEGRAM_CHAT_ID",""))

    if env.get("TELEGRAM_BOT_TOKEN"):
        print("  Menguji Telegram Bot...", end=" ", flush=True)
        ok_tg, tg_msg = test_telegram(env["TELEGRAM_BOT_TOKEN"])
        if ok_tg:
            ok(f"Telegram terhubung | {tg_msg}")
        else:
            fail(f"Telegram gagal: {tg_msg}")

    print(f"\n{bold('📋 LANGKAH 5: Claude AI (Opsional — untuk analisa AI)')}")
    print(f"  Daftar di: {cyan('https://console.anthropic.com')}\n")
    env["ANTHROPIC_API_KEY"] = ask("Anthropic API Key (sk-ant-...)", env.get("ANTHROPIC_API_KEY",""), secret=True)

    if env.get("ANTHROPIC_API_KEY"):
        print("  Menguji Anthropic API...", end=" ", flush=True)
        if test_anthropic(env["ANTHROPIC_API_KEY"]):
            ok("Claude AI terhubung")
        else:
            fail("Anthropic API gagal — cek API key")

    print(f"\n{bold('📋 LANGKAH 6: Auto Trade Setting')}")
    print(f"  {yellow('DISARANKAN: Jalankan paper trading min. 3 hari sebelum live')}\n")
    at = ask("Aktifkan auto trade? [true/false]", "false")
    env["AUTO_TRADE_ENABLED"] = at
    if at.lower() == "true":
        warn("Auto trade AKTIF! Pastikan sudah test paper trading!")
        env["TG_MANUAL_APPROVE_ABOVE"] = ask("Wajib approve manual Telegram di atas (IDR)", "100000")

    # Write .env
    print(f"\n{bold('💾 Menyimpan ke .env...')}")
    write_env(env)
    ok(".env berhasil disimpan!")

    # Final connection summary
    print(f"\n{bold('═'*52)}")
    print(bold("  📊 HASIL CONNECTION TEST"))
    print("═"*52)
    tests = [
        ("Binance (Prices)",    test_binance_public()),
        ("DEX Screener",        test_dexscreener()),
        ("Fear & Greed Index",  test_fear_greed()),
        ("Indodax (Public)",    test_indodax_public()),
    ]
    for name, result in tests:
        print(f"  {'✅' if result else '❌'} {name}")

    if env.get("TELEGRAM_BOT_TOKEN"):
        ok_tg, _ = test_telegram(env["TELEGRAM_BOT_TOKEN"])
        print(f"  {'✅' if ok_tg else '❌'} Telegram Bot")

    print("\n" + "═"*52)
    print(bold("  ✅ Setup Selesai! Langkah selanjutnya:"))
    print("═"*52)
    print(f"\n  1. Jalankan dashboard      : {cyan('npm start')}")
    print(f"  2. Test dulu (dry run)     : {cyan('python aria_agent.py --dry-run')}")
    print(f"  3. Paper trading           : {cyan('python aria_agent.py --paper')}")
    print(f"  4. Buka dashboard          : {cyan('http://localhost:3000')}")
    print(f"  5. Backtest historis       : {cyan('python aria_backtest.py')}")
    print(f"\n  Panduan lengkap: {cyan('PANDUAN.md')}\n")

if __name__ == "__main__":
    try:
        run_setup()
    except KeyboardInterrupt:
        print(f"\n\n  {yellow('Setup dibatalkan.')}\n")
