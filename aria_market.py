# ═══════════════════════════════════════════════════════════
# ARIA — Market Data Fetcher v2.3
# Fetch real-time data: Binance, Indodax, DEX Screener, Fear & Greed
# 100% FREE — No paid APIs required (CoinGecko & LunarCrush removed)
# ═══════════════════════════════════════════════════════════
import os
import time
import math
import logging
import requests
import pandas as pd
from urllib.parse import urlparse, urlunparse
from datetime import datetime, timezone, timedelta
from dotenv import load_dotenv

if "--paper" in os.sys.argv or os.getenv("TRADING_PROFILE", "").upper() == "PAPER":
    load_dotenv(".env.paper")
load_dotenv()
log = logging.getLogger("ARIA.market")

IDX_BASE  = "https://indodax.com/api"
DEX_BASE  = "https://api.dexscreener.com"
FNG_URL   = "https://api.alternative.me/fng/"
CC_BASE   = "https://min-api.cryptocompare.com/data"   # CryptoCompare (free, no key needed for news)
# Binance API URLs — try multiple endpoints for regions where binance.com is blocked
_BINANCE_API_BASES = [
    "https://api.binance.com",
    "https://api1.binance.com",    # Mirror 1
    "https://api2.binance.com",    # Mirror 2
    "https://api3.binance.com",    # Mirror 3
    "https://api4.binance.com",    # Mirror 4
]
BINANCE_TICKER_URL = "https://api.binance.com/api/v3/ticker/24hr"
_binance_working_base = {"url": None, "ts": 0}  # Cache working base URL

CC_KEY    = os.getenv("CRYPTOCOMPARE_API_KEY", "")     # Optional — higher rate limit

# Binance spot symbol mapping (ARIA symbol → Binance USDT pair)
BINANCE_SPOT_SYMBOLS = {
    "BTC": "BTCUSDT", "ETH": "ETHUSDT", "SOL": "SOLUSDT",
    "BNB": "BNBUSDT", "XRP": "XRPUSDT", "DOGE": "DOGEUSDT",
    "SHIB": "SHIBUSDT", "AVAX": "AVAXUSDT", "MATIC": "MATICUSDT",
    "PEPE": "PEPEUSDT",
}
# Reverse map for Binance → ARIA symbol
_BINANCE_TO_ARIA = {v: k for k, v in BINANCE_SPOT_SYMBOLS.items()}

# Known major coins for trending filter (avoid scam tokens)
# v2.5: Expanded to cover all significant Indodax-listed coins
_KNOWN_COINS = set(BINANCE_SPOT_SYMBOLS.keys()) | {
    "ADA", "DOT", "LINK", "UNI", "ATOM", "LTC", "FIL", "APT",
    "ARB", "OP", "NEAR", "ICP", "TRX", "ALGO", "FTM", "SAND",
    "MANA", "AXS", "GALA", "IMX", "AAVE", "MKR", "CRV", "LDO",
    "INJ", "SEI", "SUI", "TIA", "JUP", "WIF", "BONK", "FLOKI",
    # v2.5 additions — Indodax-listed coins that were missing
    "IOTX", "EOS", "XLM", "VET", "THETA", "HBAR", "ZIL", "ONE",
    "CHZ", "ENJ", "BAT", "COMP", "SNX", "YFI", "SUSHI", "1INCH",
    "CELO", "KAVA", "OCEAN", "STORJ", "REN", "ANKR", "SKL",
    "AUDIO", "MASK", "BLUR", "PENDLE", "STX", "ORDI", "PIXEL",
    "NOT", "TON", "JASMY", "RENDER", "FET", "AGIX", "WLD",
    # v2.5b — high-value Indodax coins (user-requested + research-validated)
    "PIPPIN", "HYPE", "XAUT", "PENGU", "JELLYJELLY",
    "MTL", "ISLM",  # moderate volume, conditional inclusion
}

INDODAX_PAIRS = ["btcidr","ethidr","solidr","bnbidr","xrpidr","dogeidr","shibidr"]
_MOCK_PRICE_BASE = {
    "BTC": 1450000000.0,
    "ETH": 78000000.0,
    "SOL": 2950000.0,
    "BNB": 9800000.0,
    "XRP": 11250.0,
    "DOGE": 2850.0,
    "SHIB": 0.0345,
    "AVAX": 645000.0,
}


def _mock_market_enabled() -> bool:
    default = "true" if (
        os.getenv("PAPER_TRADING", "false").lower() == "true" or
        os.getenv("TRADING_PROFILE", "").upper() == "PAPER"
    ) else "false"
    return os.getenv("MOCK_MARKET_ENABLED", default).lower() == "true"


def _mock_market_force() -> bool:
    return os.getenv("MOCK_MARKET_MODE", "auto").lower() == "force"


def _build_mock_prices(symbols: list = None) -> dict:
    symbols = [s.upper() for s in (symbols or list(_MOCK_PRICE_BASE.keys())) if s.upper() in _MOCK_PRICE_BASE]
    if not symbols:
        symbols = list(_MOCK_PRICE_BASE.keys())
    result = {}
    for idx, sym in enumerate(symbols):
        base = _MOCK_PRICE_BASE[sym]
        drift = 0.9 + (idx % 4) * 1.4
        result[sym] = {
            "idr": round(base * (1 + drift / 100), 6 if base < 1 else 2),
            "usd": round((base / 16000.0) * (1 + drift / 100), 6),
            "idr_24h_change": round(drift, 2),
            "usd_24h_change": round(drift, 2),
            "volume_24h_usd": round(2_500_000 + idx * 850_000, 2),
            "source": "mock_market",
        }
    return result


def _build_mock_trending() -> list:
    mock_prices = _build_mock_prices()
    ranked = sorted(mock_prices.items(), key=lambda item: item[1].get("idr_24h_change", 0), reverse=True)
    return [
        {
            "symbol": sym,
            "name": sym,
            "rank": idx + 1,
            "price_btc": 0,
            "change_24h": data.get("idr_24h_change", 0),
            "volume_usd": data.get("volume_24h_usd", 0),
        }
        for idx, (sym, data) in enumerate(ranked[:10])
    ]


def _build_mock_ohlcv(pair: str, tf: str, limit: int) -> pd.DataFrame:
    sym = pair.upper().replace("IDR", "").replace("_", "")
    base = _MOCK_PRICE_BASE.get(sym)
    if not base:
        return pd.DataFrame()

    tf_seconds = {"1": 60, "5": 300, "15": 900, "30": 1800, "60": 3600, "240": 14400, "1D": 86400}
    secs = tf_seconds.get(tf, 3600)
    now_ts = int(time.time())

    trend_map = {
        "BTC": 0.0012, "ETH": 0.0010, "SOL": 0.0018, "BNB": 0.0013,
        "XRP": 0.0008, "DOGE": 0.0015, "SHIB": 0.0019, "AVAX": 0.0014,
    }
    wave_map = {"BTC": 0.012, "ETH": 0.014, "SOL": 0.022, "BNB": 0.015, "XRP": 0.018, "DOGE": 0.028, "SHIB": 0.03, "AVAX": 0.02}
    vol_base = {"BTC": 1200, "ETH": 950, "SOL": 1800, "BNB": 900, "XRP": 1400, "DOGE": 2200, "SHIB": 3200, "AVAX": 1100}

    times, opens, highs, lows, closes, volumes = [], [], [], [], [], []
    prev_close = base * 0.92
    is_1h = tf == "60"
    is_4h = tf == "240"
    for i in range(limit):
        progress = i / max(limit - 1, 1)
        trend_speed = trend_map.get(sym, 0.001) * (0.55 if is_1h else (1.2 if is_4h else 0.9))
        trend = 1 + trend_speed * i
        wave = 1 + wave_map.get(sym, 0.015) * math.sin(i / 5.0 + len(sym))
        pullback = 1.0
        if is_1h:
            if limit - 12 <= i <= limit - 5:
                pullback = 0.91 + (i - (limit - 12)) * 0.01
            elif i == limit - 4:
                pullback = 0.965
            elif i == limit - 3:
                pullback = 0.972
            elif i == limit - 2:
                pullback = 0.982
            elif i == limit - 1:
                pullback = 0.989
        elif is_4h:
            if limit - 6 <= i <= limit - 3:
                pullback = 0.985
            elif i >= limit - 2:
                pullback = 0.995
        else:
            if limit - 9 <= i <= limit - 6:
                pullback = 0.975
            elif limit - 5 <= i <= limit - 3:
                pullback = 0.988 + (i - (limit - 5)) * 0.006
            elif i >= limit - 2:
                pullback = 1.012 + (i - (limit - 2)) * 0.004

        close_price = base * trend * wave * (0.985 + progress * 0.04) * pullback
        open_price = prev_close
        high_price = max(open_price, close_price) * 1.007
        low_price = min(open_price, close_price) * 0.993
        volume = vol_base.get(sym, 1000) * (1 + 0.35 * math.sin(i / 4.0))
        if is_1h and i >= limit - 3:
            volume *= 3.4
        elif is_1h and i >= limit - 6:
            volume *= 1.9
        elif i >= limit - 3:
            volume *= 2.2
        elif i >= limit - 6:
            volume *= 1.45

        times.append(pd.to_datetime(now_ts - secs * (limit - 1 - i), unit="s"))
        opens.append(round(open_price, 6 if base < 1 else 2))
        highs.append(round(high_price, 6 if base < 1 else 2))
        lows.append(round(low_price, 6 if base < 1 else 2))
        closes.append(round(close_price, 6 if base < 1 else 2))
        volumes.append(round(volume, 2))
        prev_close = close_price

    return pd.DataFrame({
        "time": times,
        "open": opens,
        "high": highs,
        "low": lows,
        "close": closes,
        "volume": volumes,
    })

# ── Indodax Pair & Price Increment Cache (v2.3) ──────────────
_pairs_cache = {"data": {}, "ts": 0}          # /api/pairs data
_price_increments_cache = {"data": {}, "ts": 0}  # /api/price_increments

def get_indodax_pairs() -> dict:
    """Fetch all available Indodax trading pairs. Cached 1 hour."""
    if time.time() - _pairs_cache["ts"] < 3600 and _pairs_cache["data"]:
        return _pairs_cache["data"]
    data = _get(f"{IDX_BASE}/pairs")
    if data and isinstance(data, list):
        pairs = {}
        for p in data:
            pid = p.get("id", "")
            pairs[pid] = {
                "symbol":          p.get("symbol", ""),
                "base_currency":   p.get("base_currency", ""),
                "traded_currency": p.get("traded_currency", ""),
                "trade_min_base":  float(p.get("trade_min_base_currency", 0)),
                "trade_min_traded":float(p.get("trade_min_traded_currency", 0)),
                "trade_fee_pct":   float(p.get("trade_fee_percent", 0)),
                "url_slug":        p.get("url_slug", ""),
                "is_maintenance":  p.get("is_maintenance", 0),
            }
        _pairs_cache.update({"data": pairs, "ts": time.time()})
        print(f"  [MARKET] Loaded {len(pairs)} Indodax pairs")
        return pairs
    return _pairs_cache["data"]

def get_price_increments() -> dict:
    """Fetch minimum price increments per pair. Cached 1 hour."""
    if time.time() - _price_increments_cache["ts"] < 3600 and _price_increments_cache["data"]:
        return _price_increments_cache["data"]
    data = _get(f"{IDX_BASE}/price_increments")
    if data and isinstance(data, dict) and "increments" in data:
        _price_increments_cache.update({"data": data["increments"], "ts": time.time()})
        print(f"  [MARKET] Loaded {len(data['increments'])} price increments")
        return data["increments"]
    return _price_increments_cache["data"]

def validate_pair(pair: str) -> bool:
    """Check if a pair is valid and not in maintenance."""
    pairs = get_indodax_pairs()
    pair_lower = pair.lower().replace("/", "_").replace("idr", "_idr").replace("__", "_")
    if not pair_lower.endswith("_idr"):
        pair_lower += "_idr"
    p = pairs.get(pair_lower, {})
    if not p:
        return False
    return not p.get("is_maintenance", 0)

def get_min_order(pair: str) -> dict:
    """Get minimum order amounts for a pair."""
    pairs = get_indodax_pairs()
    pair_lower = pair.lower().replace("/", "_").replace("idr", "_idr").replace("__", "_")
    if not pair_lower.endswith("_idr"):
        pair_lower += "_idr"
    p = pairs.get(pair_lower, {})
    return {
        "min_base_idr":    p.get("trade_min_base", 10000),
        "min_traded_coin": p.get("trade_min_traded", 0),
        "fee_pct":         p.get("trade_fee_pct", 0.3),
    }

def round_price(pair: str, price: float) -> float:
    """Round price to the correct increment for the pair."""
    increments = get_price_increments()
    pair_lower = pair.lower().replace("/", "_").replace("idr", "_idr").replace("__", "_")
    if not pair_lower.endswith("_idr"):
        pair_lower += "_idr"
    inc = float(increments.get(pair_lower, 1))
    if inc > 0:
        return round(price / inc) * inc
    return price

# ── USDT/IDR Rate Cache ──────────────────────────────────────
_usdt_idr_cache = {"rate": 16000, "ts": 0}

# ── Binance 24hr Ticker Cache ────────────────────────────────
_binance_ticker_cache = {"data": {}, "ts": 0}

# Keywords that signal a potentially market-moving event.
# When these appear in recent news, ARIA applies extra caution.
HIGH_IMPACT_KEYWORDS = [
    # Regulation
    "sec", "ban", "regulation", "lawsuit", "subpoena", "crackdown",
    "regulatory", "fine", "enforcement",
    # Macro
    "fed", "federal reserve", "interest rate", "cpi", "inflation",
    "fomc", "rate hike", "rate cut", "recession",
    # Exchange / Market
    "hack", "exploit", "rug", "exit scam", "insolvency", "bankrupt",
    "exchange down", "withdrawal halt", "freeze",
    # BTC-specific
    "etf approved", "etf rejected", "spot etf", "halving",
    # Extreme sentiment
    "crash", "dump", "panic", "bubble burst", "collapse",
]

# ── Helpers ──────────────────────────────────────────────────
_DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "application/json",
}

def _sanitize_str(s) -> str:
    """Remove Unicode surrogate characters (U+D800–U+DFFF) that crash UTF-8 encoding on Windows.
    API responses (DEX Screener, CryptoCompare, etc.) occasionally contain lone surrogates
    that cause 'surrogates not allowed' errors in logging/sqlite3."""
    if not isinstance(s, str):
        return s
    # Encode to UTF-8 with surrogateescape then decode back — this strips lone surrogates
    return s.encode("utf-8", errors="replace").decode("utf-8", errors="replace")

def _sanitize_dict(d):
    """Recursively sanitize all string values in a dict/list to remove surrogates."""
    if isinstance(d, str):
        return _sanitize_str(d)
    if isinstance(d, dict):
        return {k: _sanitize_dict(v) for k, v in d.items()}
    if isinstance(d, list):
        return [_sanitize_dict(item) for item in d]
    return d

_last_idx_api_call = 0
_AGENT_API_DELAY = float(os.getenv("AGENT_API_DELAY", "0.5"))
_API_RETRY_COUNT = max(1, int(os.getenv("API_RETRY_COUNT", "2")))
_API_RETRY_BACKOFF_SEC = float(os.getenv("API_RETRY_BACKOFF_SEC", "0.8"))
_API_CB_FAIL_THRESHOLD = max(1, int(os.getenv("API_CIRCUIT_FAIL_THRESHOLD", "6")))
_API_CB_COOLDOWN_SEC = max(5, int(os.getenv("API_CIRCUIT_COOLDOWN_SEC", "90")))
_API_CB_STATE = {}


def _api_key_from_url(url: str) -> str:
    try:
        return urlparse(url).netloc or "unknown-host"
    except Exception:
        return "unknown-host"


def _api_circuit_open(host_key: str) -> bool:
    st = _API_CB_STATE.get(host_key) or {}
    return time.time() < float(st.get("open_until", 0))


def _api_circuit_mark_failure(host_key: str):
    st = _API_CB_STATE.get(host_key) or {"fails": 0, "open_until": 0}
    st["fails"] = int(st.get("fails", 0)) + 1
    if st["fails"] >= _API_CB_FAIL_THRESHOLD:
        st["open_until"] = time.time() + _API_CB_COOLDOWN_SEC
    _API_CB_STATE[host_key] = st


def _api_circuit_mark_success(host_key: str):
    _API_CB_STATE[host_key] = {"fails": 0, "open_until": 0}


def _build_binance_mirror_urls(url: str) -> list:
    if "binance.com" not in url:
        return [url]
    parsed = urlparse(url)
    mirrors = []
    for base in _BINANCE_API_BASES:
        b = urlparse(base)
        mirrors.append(urlunparse((parsed.scheme, b.netloc, parsed.path, parsed.params, parsed.query, parsed.fragment)))
    seen = set()
    ordered = []
    for u in [url] + mirrors:
        if u not in seen:
            ordered.append(u)
            seen.add(u)
    return ordered

def _get(url, params=None, headers=None, timeout=10, warn=True):
    global _last_idx_api_call
    host_key = _api_key_from_url(url)
    if _api_circuit_open(host_key):
        if warn:
            print(f"  [MARKET] WARNING GET {url} -> skipped (circuit open {_API_CB_COOLDOWN_SEC}s)")
        return None

    last_err = None
    candidate_urls = _build_binance_mirror_urls(url)
    # Merge default headers with any caller-supplied headers
    h = {**_DEFAULT_HEADERS, **(headers or {})}
    for candidate_url in candidate_urls:
        for attempt in range(1, _API_RETRY_COUNT + 1):
            try:
                # Rate limit Indodax API calls to avoid 429
                if 'indodax.com' in candidate_url:
                    elapsed = time.time() - _last_idx_api_call
                    if elapsed < _AGENT_API_DELAY:
                        time.sleep(_AGENT_API_DELAY - elapsed)
                    _last_idx_api_call = time.time()
                r = requests.get(candidate_url, params=params, headers=h, timeout=timeout)
                r.raise_for_status()
                try:
                    data = r.json()
                except ValueError as e:
                    last_err = e
                    if warn:
                        try:
                            print(f"  [MARKET] WARNING GET {candidate_url} -> {e}")
                        except UnicodeEncodeError:
                            print(f"  [MARKET] WARNING GET {candidate_url} -> invalid response")
                    continue
                _api_circuit_mark_success(host_key)
                # Sanitize to remove any surrogate characters from API text data
                return _sanitize_dict(data)
            except requests.exceptions.RequestException as e:
                last_err = e
                _api_circuit_mark_failure(host_key)
                if attempt < _API_RETRY_COUNT:
                    time.sleep(_API_RETRY_BACKOFF_SEC * attempt)
        # move to next mirror URL
    if warn:
        try:
            print(f"  [MARKET] WARNING GET {url} -> {last_err}")
        except UnicodeEncodeError:
            print(f"  [MARKET] WARNING GET {url} -> connection error")
    return None

def _cc_headers():
    return {"Authorization": f"Apikey {CC_KEY}"} if CC_KEY else {}

def get_usdt_idr_rate() -> float:
    """Get USDT/IDR rate from Indodax. Cached 5 min."""
    if time.time() - _usdt_idr_cache["ts"] < 300:
        return _usdt_idr_cache["rate"]
    data = _get(f"{IDX_BASE}/ticker/usdtidr")
    if data and "ticker" in data:
        rate = float(data["ticker"].get("last", 16000))
        _usdt_idr_cache.update({"rate": rate, "ts": time.time()})
        return rate
    return _usdt_idr_cache["rate"]  # Return cached/default

def _get_binance_base() -> str:
    """Find a working Binance API base URL. Tries mirrors for blocked regions."""
    # Use cached working base for 10 minutes
    if _binance_working_base["url"] and time.time() - _binance_working_base["ts"] < 600:
        return _binance_working_base["url"]
    for base in _BINANCE_API_BASES:
        try:
            r = requests.get(f"{base}/api/v3/ping", timeout=5)
            if r.status_code == 200:
                _binance_working_base.update({"url": base, "ts": time.time()})
                return base
        except Exception:
            continue
    return _BINANCE_API_BASES[0]  # Fallback to default

def _fetch_binance_tickers() -> dict:
    """
    Fetch ALL Binance 24hr tickers in ONE call. Cached 60 seconds.
    Returns dict keyed by symbol (e.g. "BTCUSDT" -> ticker data).
    Tries multiple Binance API mirrors if primary is blocked.
    """
    if time.time() - _binance_ticker_cache["ts"] < 60:
        return _binance_ticker_cache["data"]
    base = _get_binance_base()
    data = _get(f"{base}/api/v3/ticker/24hr", timeout=10)
    if data and isinstance(data, list):
        result = {t["symbol"]: t for t in data}
        _binance_ticker_cache.update({"data": result, "ts": time.time()})
        return result
    return _binance_ticker_cache["data"]  # Return cached/empty

# ── Fear & Greed ─────────────────────────────────────────────
def get_fear_greed() -> dict:
    """Returns: {value: int, label: str}"""
    data = _get(FNG_URL, params={"limit": 1})
    if data and data.get("data"):
        d = data["data"][0]
        return {"value": int(d["value"]), "label": d["value_classification"]}
    return {"value": 50, "label": "Neutral"}

# ── Global Market (Binance-derived) ───────────────────────────
def get_global_market() -> dict:
    """
    Minimal global market data derived from Binance tickers.
    BTC dominance & total market cap are cosmetic-only (not trading-critical).
    Returns compatible format for downstream consumers.
    """
    tickers = _fetch_binance_tickers()
    btc_data = tickers.get("BTCUSDT", {})
    btc_vol = float(btc_data.get("quoteVolume", 0))
    btc_change = float(btc_data.get("priceChangePercent", 0))

    # Estimate BTC dominance from volume share (rough approximation)
    total_vol = 0
    for sym in BINANCE_SPOT_SYMBOLS.values():
        t = tickers.get(sym, {})
        total_vol += float(t.get("quoteVolume", 0))
    btc_dom = round(btc_vol / max(total_vol, 1) * 100, 1)

    return {
        "total_market_cap_usd": 0,  # Not available from Binance free API
        "btc_dominance":        btc_dom,
        "market_cap_change_24h": btc_change,  # Use BTC 24h change as proxy
        "active_cryptos":       0,
    }

# ── Prices (Binance primary + Indodax fallback) ──────────────
def _get_prices_indodax_fallback() -> dict:
    """
    Fallback: Get prices from Indodax when Binance is unreachable.
    Only covers coins listed on Indodax (BTC, ETH, SOL, BNB, XRP, DOGE, SHIB).
    Uses individual ticker calls (slower but works without VPN in Indonesia).
    """
    usdt_idr = get_usdt_idr_rate()
    result = {}
    for pair in INDODAX_PAIRS:
        try:
            t = get_indodax_ticker(pair)
            if not t:
                continue
            sym = pair.upper().replace("IDR", "")
            idr_price = t.get("last", 0)
            usd_price = idr_price / usdt_idr if usdt_idr > 0 else 0
            # Estimate 24h change from high/low (Indodax doesn't provide % change directly)
            high = t.get("high", idr_price)
            low = t.get("low", idr_price)
            mid_prev = (high + low) / 2
            change_pct = round((idr_price - mid_prev) / max(mid_prev, 1) * 100, 2) if mid_prev > 0 else 0
            result[sym] = {
                "idr":            idr_price,
                "usd":            round(usd_price, 6),
                "idr_24h_change": change_pct,
                "usd_24h_change": change_pct,
                "volume_24h_usd": round(t.get("vol_idr", 0) / usdt_idr, 2) if usdt_idr > 0 else 0,
            }
            time.sleep(0.2)  # Rate limit politeness
        except Exception:
            continue
    return result

def get_prices(symbols: list = None) -> dict:
    """
    Returns dict keyed by symbol: {idr, usd, idr_24h_change, usd_24h_change, volume_24h_usd}.

    Strategy:
    1. Try Binance /api/v3/ticker/24hr (free, no auth, ONE call for all pairs)
    2. If Binance blocked/unreachable -> fallback to Indodax tickers
    IDR conversion via Indodax USDT/IDR rate.
    """
    if _mock_market_enabled() and _mock_market_force():
        return _build_mock_prices(symbols)

    tickers = _fetch_binance_tickers()

    # Fallback to Indodax if Binance is blocked (common in Indonesia)
    if not tickers:
        fallback = _get_prices_indodax_fallback()
        if fallback:
            return fallback
        if _mock_market_enabled():
            return _build_mock_prices(symbols)
        return fallback

    usdt_idr = get_usdt_idr_rate()
    target_symbols = BINANCE_SPOT_SYMBOLS if not symbols else \
        {s.upper(): BINANCE_SPOT_SYMBOLS[s.upper()] for s in symbols
         if s.upper() in BINANCE_SPOT_SYMBOLS}

    result = {}
    for sym, bnc_pair in target_symbols.items():
        t = tickers.get(bnc_pair)
        if not t:
            continue
        usd_price = float(t.get("lastPrice", 0))
        usd_change_pct = float(t.get("priceChangePercent", 0))
        volume_usd = float(t.get("quoteVolume", 0))

        result[sym] = {
            "idr":            round(usd_price * usdt_idr, 2),
            "usd":            usd_price,
            "idr_24h_change": round(usd_change_pct, 2),  # % change same for IDR/USD
            "usd_24h_change": round(usd_change_pct, 2),
            "volume_24h_usd": round(volume_usd, 2),
        }
    return result

# ── Trending / Top Gainers (Binance primary + Indodax fallback) ─
def get_trending() -> list:
    """
    Returns top 10 gainers from Binance USDT pairs (known coins only).
    Falls back to Indodax pairs when Binance is blocked.
    Downstream only uses coin["symbol"].
    """
    if _mock_market_enabled() and _mock_market_force():
        return _build_mock_trending()

    tickers = _fetch_binance_tickers()

    if tickers:
        # ── Binance path: filter to USDT pairs of known major coins
        candidates = []
        for bnc_sym, t in tickers.items():
            if not bnc_sym.endswith("USDT"):
                continue
            aria_sym = bnc_sym.replace("USDT", "")
            if aria_sym not in _KNOWN_COINS:
                continue
            try:
                change = float(t.get("priceChangePercent", 0))
                volume = float(t.get("quoteVolume", 0))
                if volume < 1_000_000:  # Skip ultra-low volume
                    continue
                candidates.append({
                    "symbol":    aria_sym,
                    "name":      aria_sym,
                    "rank":      None,
                    "price_btc": 0,
                    "change_24h": change,
                    "volume_usd": volume,
                })
            except (ValueError, TypeError):
                continue
        candidates.sort(key=lambda x: x["change_24h"], reverse=True)
        return candidates[:10]

    # ── Indodax fallback: use INDODAX_PAIRS data
    candidates = []
    for pair in INDODAX_PAIRS:
        try:
            t = get_indodax_ticker(pair)
            if not t:
                continue
            sym = pair.upper().replace("IDR", "")
            price = t.get("last", 0)
            high = t.get("high", price)
            low = t.get("low", price)
            mid = (high + low) / 2
            change = round((price - mid) / max(mid, 1) * 100, 2) if mid > 0 else 0
            candidates.append({
                "symbol":    sym,
                "name":      sym,
                "rank":      None,
                "price_btc": 0,
                "change_24h": change,
                "volume_usd": t.get("vol_idr", 0),
            })
            time.sleep(0.2)
        except Exception:
            continue
    candidates.sort(key=lambda x: x["change_24h"], reverse=True)
    return candidates[:10]

# ── Dynamic Coin Discovery (v2.4) ─────────────────────────────
# Discover top tradeable coins from Indodax summaries (no extra API calls)

_SCAN_COIN_COUNT = int(os.getenv("SCAN_COIN_COUNT", "25"))
_CORE_COINS = [c.strip().upper() for c in os.getenv("SCAN_CORE_COINS", "BTC,ETH,SOL,BNB,XRP,DOGE,SHIB,AVAX").split(",") if c.strip()]
_SCAN_MIN_VOL  = float(os.getenv("SCAN_MIN_VOL_IDR", "500000000"))
_SCAN_MIN_PRICE = float(os.getenv("SCAN_MIN_PRICE_IDR", "100"))
_SCAN_EXCLUDE = set(c.strip().upper() for c in os.getenv("SCAN_EXCLUDE", "USDT,USDC,DAI,BUSD,TUSD,BIDR,IDRT").split(",") if c.strip())
_SCAN_DISCOVER_ALL = os.getenv("SCAN_DISCOVER_ALL", "false").lower() == "true"
_SCAN_DISCOVERY_CACHE_SEC = int(os.getenv("SCAN_DISCOVERY_CACHE_SEC", "480"))
_SCAN_MAX_SPREAD_PCT = float(os.getenv("SCAN_MAX_SPREAD_PCT", "2.5"))
_SCAN_MIN_RANGE_PCT = float(os.getenv("SCAN_MIN_RANGE_PCT", "3.0"))
_SCAN_DYNAMIC_POOL_SIZE = int(os.getenv("SCAN_DYNAMIC_POOL_SIZE", str(max(0, _SCAN_COIN_COUNT - len(_CORE_COINS)))))

_discovery_cache = {"coins": [], "ranking": [], "ts": 0}


def _summary_rank_metrics(sym: str, ticker: dict) -> dict | None:
    try:
        vol_idr = float(ticker.get("vol_idr", 0))
        last = float(ticker.get("last", 0))
        high = float(ticker.get("high", last))
        low = float(ticker.get("low", last))
        buy = float(ticker.get("buy", last))
        sell = float(ticker.get("sell", last))
    except (ValueError, TypeError, AttributeError):
        return None

    if vol_idr < _SCAN_MIN_VOL or last < _SCAN_MIN_PRICE or last <= 0:
        return None

    spread_pct = ((sell - buy) / last * 100) if last > 0 else 100.0
    range_pct = ((high - low) / last * 100) if last > 0 else 0.0
    if spread_pct > _SCAN_MAX_SPREAD_PCT or range_pct < _SCAN_MIN_RANGE_PCT:
        return None

    close_location = ((last - low) / max(high - low, 1e-9)) if high > low else 0.5
    close_location = max(0.0, min(1.0, close_location))
    return {
        "symbol": sym,
        "vol_idr": vol_idr,
        "last": last,
        "range_pct": range_pct,
        "spread_pct": spread_pct,
        "close_location": close_location,
    }


def get_discovery_ranking() -> list:
    return list(_discovery_cache.get("ranking", []))

def discover_top_coins(indodax_summaries: dict) -> list:
    """
    Discover top N tradeable coins from Indodax summaries.
    Uses already-loaded data — no extra API calls.

    Ranking: liquidity + range expansion + close-location momentum + spread.

    Returns: ["BTC","ETH","SOL",...] up to SCAN_COIN_COUNT coins.
    Cached briefly so scalping can rotate faster.
    """
    if time.time() - _discovery_cache["ts"] < _SCAN_DISCOVERY_CACHE_SEC and _discovery_cache["coins"]:
        return _discovery_cache["coins"]

    if not indodax_summaries:
        log.warning("discover_top_coins: no summaries, falling back to core coins")
        return list(_CORE_COINS)

    # Parse summaries — keys like "btcidr" with ticker data
    candidates = []
    for pair_key, ticker in indodax_summaries.items():
        try:
            pair_lower = str(pair_key).lower().replace("_", "")
            # Only IDR pairs
            if not pair_lower.endswith("idr"):
                continue
            sym = pair_lower.replace("idr", "").upper()

            # Filter: not stablecoin; optionally bypass known-coins filter
            if sym in _SCAN_EXCLUDE:
                continue
            if not _SCAN_DISCOVER_ALL and sym not in _KNOWN_COINS:
                continue

            if not isinstance(ticker, dict):
                continue
            metrics = _summary_rank_metrics(sym, ticker)
            if not metrics:
                continue
            candidates.append(metrics)
        except (ValueError, TypeError, KeyError):
            continue

    if not candidates:
        log.warning("discover_top_coins: no candidates passed filters, using core coins")
        return list(_CORE_COINS)

    max_vol = max(c["vol_idr"] for c in candidates) or 1
    max_range = max(c["range_pct"] for c in candidates) or 1

    for c in candidates:
        vol_norm = (c["vol_idr"] / max_vol) * 100
        range_norm = min(100.0, (c["range_pct"] / max_range) * 100)
        impulse_norm = c["close_location"] * 100
        spread_norm = max(0.0, 100 - c["spread_pct"] * 35)
        c["composite"] = (
            vol_norm * 0.38 +
            range_norm * 0.27 +
            impulse_norm * 0.20 +
            spread_norm * 0.15
        )

    # Sort by composite score descending
    candidates.sort(key=lambda c: c["composite"], reverse=True)

    # Build final list: core coins always first, then fill with dynamic
    core_set = set(_CORE_COINS)
    result = list(_CORE_COINS)  # Core always included
    dynamic_added = []

    for c in candidates:
        if len(result) >= _SCAN_COIN_COUNT or len(dynamic_added) >= _SCAN_DYNAMIC_POOL_SIZE:
            break
        if c["symbol"] not in core_set:
            result.append(c["symbol"])
            dynamic_added.append(c["symbol"])
            core_set.add(c["symbol"])  # Prevent duplicates

    _discovery_cache["coins"] = result
    _discovery_cache["ranking"] = candidates
    _discovery_cache["ts"] = time.time()

    log.info(f"Discovered {len(result)} coins: {len(_CORE_COINS)} core + {len(dynamic_added)} dynamic")
    log.info(f"  Core: {', '.join(_CORE_COINS)}")
    if dynamic_added:
        log.info(f"  Dynamic: {', '.join(dynamic_added)}")
        leaders = ", ".join(
            f"{c['symbol']}({c['range_pct']:.1f}%/{c['spread_pct']:.2f}%/Rp {c['vol_idr']/1_000_000_000:.1f}B)"
            for c in candidates[: min(5, len(candidates))]
        )
        if leaders:
            log.info(f"  Market leaders: {leaders}")

    return result

# ── Indodax — Public Ticker ──────────────────────────────────


# ===============================================================
# APP_TREND Discovery Lane v1.0
# Discovers trending coins similar to what the Indodax app surfaces.
# Separate from the core scalp discovery - purely additive.
# ===============================================================

_APP_TREND_ENABLED        = os.getenv("APP_TREND_ENABLED", "true").lower() == "true"
_APP_TREND_MAX_COINS      = int(os.getenv("APP_TREND_MAX_COINS", "5"))
_APP_TREND_MIN_VOL_IDR    = float(os.getenv("APP_TREND_MIN_VOL_IDR", "100000000"))
_APP_TREND_MAX_SPREAD_PCT = float(os.getenv("APP_TREND_MAX_SPREAD_PCT", "3.0"))
_APP_TREND_MIN_PRICE_IDR  = float(os.getenv("APP_TREND_MIN_PRICE_IDR", "1"))
_APP_TREND_CACHE_SEC      = int(os.getenv("APP_TREND_CACHE_SEC", "300"))
_APP_TREND_MAX_CLOSE_LOC = float(os.getenv("APP_TREND_MAX_CLOSE_LOC", "0.88"))
_APP_TREND_PULLBACK_CLOSE_LOC = float(os.getenv("APP_TREND_PULLBACK_CLOSE_LOC", "0.78"))
_APP_TREND_HOT_CHANGE_PCT = float(os.getenv("APP_TREND_HOT_CHANGE_PCT", "20.0"))
_APP_TREND_EXTENDED_CHANGE_PCT = float(os.getenv("APP_TREND_EXTENDED_CHANGE_PCT", "12.0"))
_APP_TREND_EXTENDED_SPREAD_PCT = float(os.getenv("APP_TREND_EXTENDED_SPREAD_PCT", "1.8"))

_app_trend_cache = {"coins": [], "details": [], "ts": 0}


def discover_app_trend_coins(indodax_summaries: dict, prices_24h: dict = None) -> dict:
    """
    Discover trending coins like the Indodax app surfaces.
    Uses /api/summaries tickers + prices_24h for true 24h change.

    Returns: {
        "coins": ["NXA", "FUEL", ...],
        "details": [{...}, ...],
        "promoted": ["NXA"],
        "blocked": [{"symbol": "BR", "reason": "spread 6.2% > 3.0%"}, ...]
    }
    """
    if not _APP_TREND_ENABLED:
        return {"coins": [], "details": [], "promoted": [], "blocked": []}

    if time.time() - _app_trend_cache["ts"] < _APP_TREND_CACHE_SEC and _app_trend_cache["coins"]:
        return {"coins": _app_trend_cache["coins"], "details": _app_trend_cache["details"],
                "promoted": _app_trend_cache["coins"], "blocked": []}

    if not indodax_summaries or not isinstance(indodax_summaries, dict):
        return {"coins": [], "details": [], "promoted": [], "blocked": []}

    tickers = indodax_summaries
    p24h = prices_24h or {}

    candidates = []
    for pair_key, ticker in tickers.items():
        try:
            pk = str(pair_key).lower().replace("_", "")
            if not pk.endswith("idr"):
                continue
            sym_raw = pk[:-3]  # strip 'idr'
            sym = sym_raw.upper()

            if sym in _SCAN_EXCLUDE:
                continue
            if not isinstance(ticker, dict):
                continue

            last = float(ticker.get("last", 0))
            vol_idr = float(ticker.get("vol_idr", 0))
            high = float(ticker.get("high", last))
            low = float(ticker.get("low", last))
            buy = float(ticker.get("buy", last))
            sell = float(ticker.get("sell", last))

            if last <= 0 or last < _APP_TREND_MIN_PRICE_IDR:
                continue

            spread_pct = ((sell - buy) / last * 100) if last > 0 else 100.0
            range_pct = ((high - low) / last * 100) if last > 0 else 0.0
            close_loc = ((last - low) / max(high - low, 1e-9)) if high > low else 0.5
            close_loc = max(0.0, min(1.0, close_loc))

            # True 24h change from prices_24h
            p24_key = pk  # e.g. 'nxaidr'
            p24_val = float(p24h.get(p24_key, 0)) if p24h else 0
            if p24_val > 0 and last > 0:
                change_24h = (last - p24_val) / p24_val * 100
            else:
                # Estimate from range + location
                change_24h = range_pct * (close_loc - 0.3)

            candidates.append({
                "symbol": sym,
                "last": last,
                "vol_idr": vol_idr,
                "high": high,
                "low": low,
                "buy": buy,
                "sell": sell,
                "spread_pct": spread_pct,
                "range_pct": range_pct,
                "close_loc": close_loc,
                "change_24h": change_24h,
                "name": ticker.get("name", sym),
            })
        except (ValueError, TypeError, KeyError):
            continue

    if not candidates:
        return {"coins": [], "details": [], "promoted": [], "blocked": []}

    # Score each candidate for app-trend momentum
    max_vol = max(c["vol_idr"] for c in candidates) or 1
    max_range = max(c["range_pct"] for c in candidates) or 1

    for c in candidates:
        vol_score = min(100, (math.log10(max(c["vol_idr"], 1)) / math.log10(max(max_vol, 10))) * 100)
        range_score = min(100, (c["range_pct"] / max(max_range, 1)) * 100)
        close_score = c["close_loc"] * 100
        change_score = min(100, max(0, c["change_24h"] * 3))  # 33% change = 100 score
        spread_penalty = min(40, c["spread_pct"] * 15)

        c["trend_score"] = (
            change_score * 0.30 +
            range_score * 0.20 +
            close_score * 0.15 +
            vol_score * 0.25 +
            (100 - spread_penalty) * 0.10
        )

    candidates.sort(key=lambda c: c["trend_score"], reverse=True)

    # Apply safety filters and promote
    promoted = []
    blocked = []
    already_in_core = set(_CORE_COINS) | _KNOWN_COINS

    for c in candidates:
        if len(promoted) >= _APP_TREND_MAX_COINS:
            break

        sym = c["symbol"]

        if c["vol_idr"] < _APP_TREND_MIN_VOL_IDR:
            blocked.append({"symbol": sym, "reason": f"vol Rp{c['vol_idr']/1e6:.0f}M < {_APP_TREND_MIN_VOL_IDR/1e6:.0f}M", "score": c["trend_score"]})
            continue
        if c["spread_pct"] > _APP_TREND_MAX_SPREAD_PCT:
            blocked.append({"symbol": sym, "reason": f"spread {c['spread_pct']:.1f}% > {_APP_TREND_MAX_SPREAD_PCT}%", "score": c["trend_score"]})
            continue
        if c["range_pct"] < 2.0:
            blocked.append({"symbol": sym, "reason": f"range {c['range_pct']:.1f}% < 2.0%", "score": c["trend_score"]})
            continue
        if c["close_loc"] < 0.20:
            blocked.append({"symbol": sym, "reason": f"dumping loc={c['close_loc']:.2f}", "score": c["trend_score"]})
            continue
        if c["close_loc"] > _APP_TREND_MAX_CLOSE_LOC:
            blocked.append({"symbol": sym, "reason": f"chasing loc={c['close_loc']:.2f} > {_APP_TREND_MAX_CLOSE_LOC:.2f}", "score": c["trend_score"]})
            continue
        if c["change_24h"] >= _APP_TREND_HOT_CHANGE_PCT and c["close_loc"] > _APP_TREND_PULLBACK_CLOSE_LOC:
            blocked.append({"symbol": sym, "reason": f"hot {c['change_24h']:.1f}% @ loc {c['close_loc']:.2f}", "score": c["trend_score"]})
            continue
        if (
            c["change_24h"] >= _APP_TREND_EXTENDED_CHANGE_PCT and
            c["spread_pct"] >= _APP_TREND_EXTENDED_SPREAD_PCT and
            c["close_loc"] > _APP_TREND_PULLBACK_CLOSE_LOC
        ):
            blocked.append({"symbol": sym, "reason": f"extended {c['change_24h']:.1f}% + spread {c['spread_pct']:.1f}%", "score": c["trend_score"]})
            continue
        if c["change_24h"] < 1.0:
            blocked.append({"symbol": sym, "reason": f"change {c['change_24h']:.1f}% < 1.0%", "score": c["trend_score"]})
            continue

        # Skip coins already in core/known - they are already covered
        if sym in already_in_core:
            continue

        promoted.append(sym)

    log.info(f"  APP_TREND scan: {len(candidates)} total, {len(promoted)} promoted, {len(blocked)} safety-blocked")
    if promoted:
        details_str = ", ".join(
            f"{c['symbol']}(chg={c['change_24h']:+.1f}%/spr={c['spread_pct']:.1f}%/vol=Rp{c['vol_idr']/1e9:.2f}B)"
            for c in candidates if c["symbol"] in set(promoted)
        )
        log.info(f"  App Trend Leaders: {details_str}")
    if blocked[:5]:
        block_str = ", ".join(f"{b['symbol']}:{b['reason']}" for b in blocked[:5])
        log.info(f"  App Trend Blocked: {block_str}")

    _app_trend_cache["coins"] = promoted
    _app_trend_cache["details"] = [c for c in candidates[:30]]
    _app_trend_cache["ts"] = time.time()

    return {
        "coins": promoted,
        "details": [c for c in candidates[:30]],
        "promoted": promoted,
        "blocked": blocked[:10],
    }

def get_indodax_ticker(pair: str = "btcidr") -> dict:
    """Returns: {last, buy, sell, high, low, vol_idr, vol_coin}"""
    data = _get(f"{IDX_BASE}/ticker/{pair.lower()}")
    if data and "ticker" in data:
        t = data["ticker"]
        coin = pair.lower().replace("idr", "").upper()
        return {
            "pair":     pair.upper(),
            "last":     float(t.get("last", 0)),
            "buy":      float(t.get("buy", 0)),
            "sell":     float(t.get("sell", 0)),
            "high":     float(t.get("high", 0)),
            "low":      float(t.get("low", 0)),
            "vol_idr":  float(t.get("vol_idr", 0)),
            "vol_coin": float(t.get(f"vol_{coin.lower()}", 0)),
        }
    return {}

def get_all_indodax_tickers() -> dict:
    """Returns dict keyed by symbol."""
    result = {}
    for pair in INDODAX_PAIRS:
        t = get_indodax_ticker(pair)
        if t:
            sym = pair.upper().replace("IDR","")
            result[sym] = t
            time.sleep(float(os.getenv("AGENT_OHLCV_DELAY", "0.8")))
    return result

# ── Indodax — OHLCV History ──────────────────────────────────
def get_indodax_ohlcv(pair: str = "btcidr", tf: str = "60", limit: int = 100) -> pd.DataFrame:
    """
    Fetch OHLCV candlestick data. Tries Indodax tradingview first,
    then falls back to Binance klines (USDT) converted to IDR.
    tf: '1','5','15','30','60','240','1D'
    Returns DataFrame: [time, open, high, low, close, volume]
    """
    if _mock_market_enabled() and _mock_market_force():
        return _build_mock_ohlcv(pair, tf, limit)

    now_ts = int(time.time())
    tf_seconds = {
        "1": 60, "5": 300, "15": 900, "30": 1800,
        "60": 3600, "240": 14400, "1D": 86400
    }
    secs = tf_seconds.get(tf, 3600)
    from_ts = now_ts - (secs * limit)

    # ── Try Indodax tradingview/history_v2 first ────────────────
    # v2.3: Use history_v2 endpoint (per official API docs)
    # Falls back to history if v2 fails
    url = "https://indodax.com/tradingview/history_v2"
    data = _get(url, params={
        "symbol": pair.upper(),
        "tf": tf,
        "from": from_ts,
        "to": now_ts,
    }, warn=False)
    # history_v2 returns array of objects with capitalized keys:
    # [{"Time":epoch, "Open":price, "High":price, "Low":price, "Close":price, "Volume":"qty"}, ...]
    if data and isinstance(data, list) and len(data) > 0:
        try:
            first = data[0]
            if isinstance(first, dict):
                # Object format — map capitalized keys to lowercase
                df = pd.DataFrame(data)
                col_map = {
                    "Time": "time", "Open": "open", "High": "high",
                    "Low": "low", "Close": "close", "Volume": "volume",
                    # Also handle lowercase (in case API changes)
                    "time": "time", "open": "open", "high": "high",
                    "low": "low", "close": "close", "volume": "volume",
                }
                df = df.rename(columns=col_map)
            elif isinstance(first, list):
                # Array format — [timestamp, open, high, low, close, volume]
                df = pd.DataFrame(data, columns=["time", "open", "high", "low", "close", "volume"])
            else:
                raise ValueError(f"Unknown OHLCV row format: {type(first)}")

            df["time"]   = pd.to_datetime(df["time"].astype(int), unit="s")
            df["open"]   = df["open"].astype(float)
            df["high"]   = df["high"].astype(float)
            df["low"]    = df["low"].astype(float)
            df["close"]  = df["close"].astype(float)
            df["volume"] = df["volume"].astype(float)
            return df.sort_values("time").reset_index(drop=True)
        except Exception:
            pass

    # ── Fallback: Try legacy history endpoint ─────────────────
    url_legacy = "https://indodax.com/tradingview/history"
    data = _get(url_legacy, params={
        "symbol": pair.upper(),
        "resolution": tf,
        "from": from_ts,
        "to": now_ts,
    }, warn=False)
    if data and isinstance(data, dict) and data.get("s") == "ok":
        try:
            df = pd.DataFrame({
                "time":   pd.to_datetime(data["t"], unit="s"),
                "open":   [float(x) for x in data["o"]],
                "high":   [float(x) for x in data["h"]],
                "low":    [float(x) for x in data["l"]],
                "close":  [float(x) for x in data["c"]],
                "volume": [float(x) for x in data["v"]],
            })
            return df.sort_values("time").reset_index(drop=True)
        except Exception:
            pass

    # ── Fallback: Binance klines (USDT) + IDR conversion ─────
    df = _get_binance_ohlcv_idr(pair, tf, limit)
    if not df.empty:
        return df
    if _mock_market_enabled():
        return _build_mock_ohlcv(pair, tf, limit)
    return df


def _get_binance_ohlcv_idr(pair: str, tf: str, limit: int) -> pd.DataFrame:
    """Fetch OHLCV from Binance (USDT pair) and convert to IDR."""
    # Extract coin symbol from pair (e.g. "btcidr" -> "BTC")
    sym = pair.upper().replace("IDR", "").replace("_", "")
    if not sym:
        return pd.DataFrame()

    # Map tf to Binance interval format
    interval_map = {
        "1": "1m", "5": "5m", "15": "15m", "30": "30m",
        "60": "1h", "240": "4h", "1D": "1d"
    }
    interval = interval_map.get(tf, "1h")

    # Binance spot uses plain symbol (e.g. SHIBUSDT, PEPEUSDT)
    # NOTE: 1000SHIB / 1000PEPE is futures-only, spot uses plain name
    binance_sym = sym + "USDT"

    base = _get_binance_base()
    data = _get(f"{base}/api/v3/klines", params={
        "symbol": binance_sym,
        "interval": interval,
        "limit": min(limit, 1000),
    })
    if not data or not isinstance(data, list) or len(data) == 0:
        return pd.DataFrame()

    # Get USDT/IDR conversion rate
    usdt_rate = get_usdt_idr_rate()

    try:
        df = pd.DataFrame({
            "time":   pd.to_datetime([int(k[0]) for k in data], unit="ms"),
            "open":   [float(k[1]) * usdt_rate for k in data],
            "high":   [float(k[2]) * usdt_rate for k in data],
            "low":    [float(k[3]) * usdt_rate for k in data],
            "close":  [float(k[4]) * usdt_rate for k in data],
            "volume": [float(k[5]) for k in data],
        })
        return df.sort_values("time").reset_index(drop=True)
    except Exception as e:
        print(f"  [MARKET] Binance OHLCV fallback error for {sym}: {e}")
        return pd.DataFrame()

# ── DEX Screener — Trending / New ────────────────────────────
def get_dex_trending() -> list:
    data = _get(f"{DEX_BASE}/token-profiles/latest/v1")
    if not data:
        if _mock_market_enabled():
            return _build_mock_trending()
        return []
    items = data if isinstance(data, list) else data.get("profiles", data.get("data", []))
    result = []
    for t in items[:20]:
        result.append({
            "symbol":  t.get("symbol", t.get("tokenAddress","?")[:8]),
            "name":    t.get("name", t.get("description","—")),
            "chain":   t.get("chainId","?"),
            "address": t.get("tokenAddress", t.get("address","")),
            "url":     t.get("url",""),
        })
    return result

def get_dex_pair(query: str) -> list:
    data = _get(f"{DEX_BASE}/latest/dex/search", params={"q": query})
    if not data:
        return []
    pairs = data.get("pairs", [])[:5]
    return [{
        "symbol":      p.get("baseToken",{}).get("symbol","?"),
        "price_usd":   float(p.get("priceUsd",0) or 0),
        "change_1h":   p.get("priceChange",{}).get("h1",0),
        "change_24h":  p.get("priceChange",{}).get("h24",0),
        "volume_24h":  p.get("volume",{}).get("h24",0),
        "liquidity":   p.get("liquidity",{}).get("usd",0),
        "fdv":         p.get("fdv",0),
        "dex":         p.get("dexId","?"),
        "chain":       p.get("chainId","?"),
        "created_at":  p.get("pairCreatedAt",0),
    } for p in pairs]

# ═══════════════════════════════════════════════════════════
# NEWS / EVENT CALENDAR — NEW
# Avoid entering positions during high-impact news events.
# Source: CryptoCompare News API (free, no auth needed).
# ═══════════════════════════════════════════════════════════

def get_news_events(categories: str = "BTC,ETH,Regulation,Exchange", limit: int = 30) -> list:
    """
    Fetch recent crypto news headlines from CryptoCompare.
    Returns list of {title, url, source, published_on, categories, impact}.
    Free tier: 50 calls/min, no key required.
    """
    data = _get(f"{CC_BASE}/v2/news/", headers=_cc_headers(), params={
        "categories": categories,
        "feeds": "cointelegraph,coindesk,cryptopanic",
        "sortOrder": "latest",
        "lTs": 0,
    }, timeout=5, warn=False)
    if not data or "Data" not in data:
        return []

    now     = datetime.now(timezone.utc)
    results = []
    for item in data["Data"][:limit]:
        title      = item.get("title", "")
        published  = datetime.fromtimestamp(item.get("published_on", 0), tz=timezone.utc)
        age_hours  = (now - published).total_seconds() / 3600

        # Calculate impact score: how many HIGH_IMPACT_KEYWORDS appear in title/body
        text   = (title + " " + item.get("body", "")).lower()
        hits   = [kw for kw in HIGH_IMPACT_KEYWORDS if kw in text]
        impact = "HIGH" if len(hits) >= 3 else "MEDIUM" if len(hits) >= 1 else "LOW"

        results.append({
            "title":        title,
            "url":          item.get("url", ""),
            "source":       item.get("source", "?"),
            "published_on": published.isoformat(),
            "age_hours":    round(age_hours, 1),
            "categories":   item.get("categories", ""),
            "impact":       impact,
            "keywords_hit": hits[:5],
        })

    results.sort(key=lambda x: x["age_hours"])
    return results

def is_high_impact_news_window(window_hours: float = 2.0) -> dict:
    """
    Check if any HIGH-impact news was published within the last `window_hours` hours.
    Returns {active: bool, reason: str, articles: list}.

    Trading logic:
      - If active=True → ARIA reduces position size by 50% or skips new positions.
      - Window: 2h (news within 2h = still fresh, market still reacting).
    """
    try:
        news = get_news_events(limit=20)
    except Exception as e:
        return {"active": False, "reason": f"News fetch failed: {e}", "articles": []}

    recent_high = [n for n in news
                   if n["impact"] == "HIGH" and n["age_hours"] <= window_hours]

    if recent_high:
        titles = [n["title"][:60] for n in recent_high[:3]]
        return {
            "active":   True,
            "reason":   f"{len(recent_high)} high-impact news dalam {window_hours}h terakhir",
            "articles": recent_high[:5],
            "titles":   titles,
            "recommendation": "REDUCE_SIZE",  # Don't skip, just reduce position by 50%
        }

    # Check for MEDIUM impact flood (5+ medium articles in 2h = elevated uncertainty)
    recent_medium = [n for n in news
                     if n["impact"] == "MEDIUM" and n["age_hours"] <= window_hours]
    if len(recent_medium) >= 5:
        return {
            "active":   True,
            "reason":   f"{len(recent_medium)} berita medium dalam {window_hours}h (elevated uncertainty)",
            "articles": recent_medium[:5],
            "titles":   [n["title"][:60] for n in recent_medium[:3]],
            "recommendation": "CAUTION",      # 25% size reduction
        }

    return {
        "active":   False,
        "reason":   "Tidak ada high-impact news",
        "articles": [],
    }

# ═══════════════════════════════════════════════════════════
# ORDER BOOK DEPTH ANALYSIS (Indodax Public API)
# ═══════════════════════════════════════════════════════════

def get_order_book_depth(pair: str = "btc_idr") -> dict:
    """
    Analyse order book depth from Indodax public depth endpoint.
    Returns bid/ask imbalance, wall detection, and spread.

    Uses: https://indodax.com/api/depth/{pair_no_underscore} (no auth needed)
    """
    result = {
        "pair":             pair,
        "bid_volume_idr":   0,
        "ask_volume_idr":   0,
        "imbalance_ratio":  1.0,  # >1 = more bids (bullish), <1 = more asks (bearish)
        "spread_pct":       0,
        "buy_wall":         False,
        "sell_wall":        False,
        "wall_detail":      None,
        "sentiment":        "NEUTRAL",
    }
    try:
        # Indodax API format: /api/depth/{pair_without_underscore}
        # e.g. btc_idr -> /api/depth/btcidr
        pair_slug = pair.replace("_", "")
        data = _get(f"https://indodax.com/api/depth/{pair_slug}", timeout=5)
        if not data:
            return result

        bids = data.get("buy", [])   # [[price, qty], ...]
        asks = data.get("sell", [])

        if not bids or not asks:
            return result

        # Total volume in IDR per side (price × qty)
        bid_vol = sum(float(b[0]) * float(b[1]) for b in bids[:50])
        ask_vol = sum(float(a[0]) * float(a[1]) for a in asks[:50])

        result["bid_volume_idr"] = round(bid_vol)
        result["ask_volume_idr"] = round(ask_vol)
        result["imbalance_ratio"] = round(bid_vol / max(ask_vol, 1), 3)

        # Spread
        best_bid = float(bids[0][0])
        best_ask = float(asks[0][0])
        mid = (best_bid + best_ask) / 2
        result["spread_pct"] = round((best_ask - best_bid) / mid * 100, 4) if mid > 0 else 0

        # Wall detection — single order > 5% of total side volume
        for b in bids[:20]:
            order_val = float(b[0]) * float(b[1])
            if order_val > bid_vol * 0.05 and order_val > 10_000_000:  # min 10M IDR
                result["buy_wall"] = True
                result["wall_detail"] = f"Buy wall Rp {order_val:,.0f} @ Rp {float(b[0]):,.0f}"
                break

        for a in asks[:20]:
            order_val = float(a[0]) * float(a[1])
            if order_val > ask_vol * 0.05 and order_val > 10_000_000:
                result["sell_wall"] = True
                if not result["wall_detail"]:
                    result["wall_detail"] = f"Sell wall Rp {order_val:,.0f} @ Rp {float(a[0]):,.0f}"
                break

        # Sentiment from imbalance
        ratio = result["imbalance_ratio"]
        if ratio > 2.0:
            result["sentiment"] = "STRONG_BUY"
        elif ratio > 1.3:
            result["sentiment"] = "BUY"
        elif ratio < 0.5:
            result["sentiment"] = "STRONG_SELL"
        elif ratio < 0.75:
            result["sentiment"] = "SELL"

    except Exception:
        pass
    return result


def get_all_order_book_depth(pairs: list = None) -> dict:
    """Fetch order book depth for multiple pairs. Returns {symbol: depth_dict}."""
    if pairs is None:
        pairs = ["btc_idr", "eth_idr", "sol_idr", "bnb_idr",
                 "xrp_idr", "doge_idr"]
    result = {}
    for pair in pairs:
        sym = pair.replace("_idr", "").upper()
        result[sym] = get_order_book_depth(pair)
    return result


# ═══════════════════════════════════════════════════════════
# WHALE TRANSACTION TRACKING (Blockchain.com / Blockchair)
# ═══════════════════════════════════════════════════════════

_WHALE_THRESHOLD_USD = 100_000  # Whale = $100k+ per tx

def get_whale_transactions(symbol: str = "BTC") -> dict:
    """
    Detect large (whale) transactions for BTC/ETH via public APIs.
    Returns large tx count, net flow direction, and total volume.

    Note: Only BTC and ETH supported — alts don't have free public APIs.
    """
    result = {
        "symbol":           symbol.upper(),
        "large_tx_count":   0,
        "net_flow":         "NEUTRAL",   # INFLOW (to exchange) or OUTFLOW
        "total_volume_usd": 0,
        "available":        False,
    }

    sym = symbol.upper()
    if sym not in ("BTC", "ETH"):
        return result  # No free API for alts

    try:
        if sym == "BTC":
            # Blockchain.com — recent unconfirmed txs
            data = _get("https://blockchain.info/unconfirmed-transactions?format=json", timeout=8)
            if data and "txs" in data:
                txs = data["txs"][:200]  # Analyze latest 200
                large = [tx for tx in txs
                         if sum(o.get("value", 0) for o in tx.get("out", [])) > _WHALE_THRESHOLD_USD * 100_000_000 / 50_000]
                # Rough BTC price estimate for threshold (conservative)
                result["large_tx_count"] = len(large)
                result["total_volume_usd"] = len(large) * _WHALE_THRESHOLD_USD  # approx
                result["available"] = True

        elif sym == "ETH":
            # Blockchair — ETH stats (free, no key for basic stats)
            data = _get("https://api.blockchair.com/ethereum/stats", timeout=8)
            if data and "data" in data:
                stats = data["data"]
                # Large transactions in last 24h from mempool
                result["large_tx_count"] = stats.get("mempool_transactions", 0) // 100  # rough
                result["available"] = True

        # Net flow heuristic: many large txs often means exchange inflow (selling)
        if result["large_tx_count"] > 10:
            result["net_flow"] = "INFLOW"     # Possible selling pressure
        elif result["large_tx_count"] < 3 and result["available"]:
            result["net_flow"] = "OUTFLOW"    # Accumulation / cold storage

    except Exception:
        pass
    return result

# ── Combined snapshot ─────────────────────────────────────────


# ── Binance Futures Funding Rates ─────────────────────────────
# Maps ARIA local symbols to Binance USDT-margined perp symbols.
# Funding rate is a powerful sentiment indicator:
#   +0.05% → longs are very crowded → price likely to dump (BEARISH)
#   -0.05% → shorts are very crowded → price likely to squeeze up (BULLISH)
_BINANCE_PERP_MAP = {
    "BTC":  "BTCUSDT", "ETH":  "ETHUSDT", "SOL":  "SOLUSDT",
    "BNB":  "BNBUSDT", "XRP":  "XRPUSDT", "DOGE": "DOGEUSDT",
    "SHIB": "1000SHIBUSDT","AVAX": "AVAXUSDT","MATIC":"MATICUSDT",
    "PEPE": "1000PEPEUSDT","ADA":  "ADAUSDT", "DOT":  "DOTUSDT",
}
BINANCE_PERP_URL = "https://fapi.binance.com/fapi/v1/premiumIndex"

def get_funding_rates(symbols: list = None) -> dict:
    """
    Fetch perpetual futures funding rates from Binance (no API key needed).
    Returns {symbol: {rate, rate_pct, sentiment, next_funding_time}}.

    sentiment:
        BEARISH  = rate > +0.05% (longs overbought)
        BULLISH  = rate < -0.05% (shorts overcrowded)
        NEUTRAL  = between
    """
    if symbols is None:
        symbols = list(_BINANCE_PERP_MAP.keys())

    result = {}
    for sym in symbols:
        perp = _BINANCE_PERP_MAP.get(sym.upper())
        if not perp:
            continue
        try:
            data = _get(BINANCE_PERP_URL, params={"symbol": perp}, timeout=5)
            if not data or "lastFundingRate" not in data:
                continue
            rate = float(data["lastFundingRate"])
            rate_pct = rate * 100
            if rate > 0.0005:        # +0.05%
                sentiment = "BEARISH"
            elif rate < -0.0005:     # -0.05%
                sentiment = "BULLISH"
            else:
                sentiment = "NEUTRAL"
            result[sym.upper()] = {
                "rate":              rate,
                "rate_pct":          round(rate_pct, 4),
                "sentiment":         sentiment,
                "next_funding_time": data.get("nextFundingTime", 0),
            }
        except Exception:
            continue
    return result

# ═══════════════════════════════════════════════════════════
# BINANCE PUBLIC APIs — Order Book, OI, Funding History
# No API key needed. Spot: 1200 weight/min, Futures: 2400/min.
# ═══════════════════════════════════════════════════════════

# Spot URL uses dynamic base (handles blocked regions via mirrors)
# Futures URL has no mirrors — fapi.binance.com is the only endpoint
BINANCE_FUTURES_URL = "https://fapi.binance.com/fapi/v1"

# Use consolidated BINANCE_SPOT_SYMBOLS from top of file
_BINANCE_SPOT_MAP = BINANCE_SPOT_SYMBOLS  # Alias for backward compat

def get_binance_spot_orderbook(symbol: str, limit: int = 50) -> dict:
    """
    Fetch spot order book from Binance.
    Returns bid/ask imbalance, spread, and depth info.
    Weight: 5 per call (limit<=100).
    """
    result = {
        "symbol": symbol.upper(),
        "bid_volume_usd": 0,
        "ask_volume_usd": 0,
        "imbalance_ratio": 1.0,
        "spread_pct": 0,
        "depth_2pct_bids": 0,
        "depth_2pct_asks": 0,
        "available": False,
    }
    pair = _BINANCE_SPOT_MAP.get(symbol.upper())
    if not pair:
        return result
    try:
        base = _get_binance_base()
        data = _get(f"{base}/api/v3/depth",
                     params={"symbol": pair, "limit": limit}, timeout=5)
        if not data or "bids" not in data:
            return result

        bids = data["bids"]  # [[price, qty], ...]
        asks = data["asks"]

        if not bids or not asks:
            return result

        best_bid = float(bids[0][0])
        best_ask = float(asks[0][0])
        mid = (best_bid + best_ask) / 2

        bid_vol = sum(float(b[0]) * float(b[1]) for b in bids)
        ask_vol = sum(float(a[0]) * float(a[1]) for a in asks)

        # 2% depth: sum of volume within 2% of mid price
        depth_2pct_bids = sum(float(b[0]) * float(b[1]) for b in bids
                              if float(b[0]) >= mid * 0.98)
        depth_2pct_asks = sum(float(a[0]) * float(a[1]) for a in asks
                              if float(a[0]) <= mid * 1.02)

        result["bid_volume_usd"]   = round(bid_vol, 2)
        result["ask_volume_usd"]   = round(ask_vol, 2)
        result["imbalance_ratio"]  = round(bid_vol / max(ask_vol, 1), 3)
        result["spread_pct"]       = round((best_ask - best_bid) / mid * 100, 4) if mid > 0 else 0
        result["depth_2pct_bids"]  = round(depth_2pct_bids, 2)
        result["depth_2pct_asks"]  = round(depth_2pct_asks, 2)
        result["available"]        = True
    except Exception:
        pass
    return result


def get_binance_open_interest(symbol: str) -> dict:
    """
    Fetch open interest for a USDT-margined perpetual from Binance Futures.
    Returns OI in contracts and notional USD value.
    Weight: 1 per call.
    """
    result = {
        "symbol": symbol.upper(),
        "oi_contracts": 0,
        "oi_notional_usd": 0,
        "available": False,
    }
    perp = _BINANCE_PERP_MAP.get(symbol.upper())
    if not perp:
        return result
    try:
        data = _get(f"{BINANCE_FUTURES_URL}/openInterest",
                     params={"symbol": perp}, timeout=5)
        if not data or "openInterest" not in data:
            return result
        oi = float(data["openInterest"])
        # Get mark price for notional calculation
        mark_data = _get(f"{BINANCE_FUTURES_URL}/premiumIndex",
                          params={"symbol": perp}, timeout=5)
        mark_price = float(mark_data.get("markPrice", 0)) if mark_data else 0

        result["oi_contracts"]    = oi
        result["oi_notional_usd"] = round(oi * mark_price, 2) if mark_price else 0
        result["available"]       = True
    except Exception:
        pass
    return result


def get_funding_rate_history(symbol: str, limit: int = 8) -> dict:
    """
    Fetch last N funding rate settlements from Binance (8h intervals).
    Returns rate history, trend direction, and average rate.
    Weight: 1 per call.
    """
    result = {
        "symbol": symbol.upper(),
        "rates": [],
        "avg_rate_pct": 0,
        "trend": "NEUTRAL",   # RISING, FALLING, NEUTRAL
        "available": False,
    }
    perp = _BINANCE_PERP_MAP.get(symbol.upper())
    if not perp:
        return result
    try:
        data = _get(f"{BINANCE_FUTURES_URL}/fundingRate",
                     params={"symbol": perp, "limit": limit}, timeout=5)
        if not data or not isinstance(data, list) or len(data) < 2:
            return result

        rates = [float(d.get("fundingRate", 0)) for d in data]
        rates_pct = [r * 100 for r in rates]
        avg_rate = sum(rates_pct) / len(rates_pct)

        # Trend: compare first half avg vs second half avg
        half = len(rates_pct) // 2
        first_half = sum(rates_pct[:half]) / max(half, 1)
        second_half = sum(rates_pct[half:]) / max(len(rates_pct) - half, 1)

        if second_half > first_half + 0.005:
            trend = "RISING"    # Funding increasing → more longs → bearish pressure building
        elif second_half < first_half - 0.005:
            trend = "FALLING"   # Funding decreasing → shorts entering → potential squeeze
        else:
            trend = "NEUTRAL"

        result["rates"]        = rates_pct[-4:]  # Last 4 for brevity
        result["avg_rate_pct"] = round(avg_rate, 4)
        result["trend"]        = trend
        result["available"]    = True
    except Exception:
        pass
    return result


def get_combined_orderbook_depth(symbol: str) -> dict:
    """
    Weighted combination of Indodax (0.3) + Binance (0.7) order book imbalance.
    Provides a more robust view of the true order flow.
    """
    result = {
        "symbol": symbol.upper(),
        "combined_imbalance": 1.0,
        "indodax_imbalance": 1.0,
        "binance_imbalance": 1.0,
        "sentiment": "NEUTRAL",
        "available": False,
    }
    try:
        # Indodax order book
        idx_pair = symbol.lower() + "_idr"
        idx_ob = get_order_book_depth(idx_pair)
        idx_ratio = idx_ob.get("imbalance_ratio", 1.0)

        # Binance order book
        bnb_ob = get_binance_spot_orderbook(symbol)
        bnb_ratio = bnb_ob.get("imbalance_ratio", 1.0)

        has_idx = idx_ob.get("bid_volume_idr", 0) > 0
        has_bnb = bnb_ob.get("available", False)

        if has_bnb and has_idx:
            combined = idx_ratio * 0.3 + bnb_ratio * 0.7
        elif has_bnb:
            combined = bnb_ratio
        elif has_idx:
            combined = idx_ratio
        else:
            return result

        result["combined_imbalance"]  = round(combined, 3)
        result["indodax_imbalance"]   = round(idx_ratio, 3)
        result["binance_imbalance"]   = round(bnb_ratio, 3)
        result["available"]           = True

        if combined > 2.0:
            result["sentiment"] = "STRONG_BUY"
        elif combined > 1.3:
            result["sentiment"] = "BUY"
        elif combined < 0.5:
            result["sentiment"] = "STRONG_SELL"
        elif combined < 0.75:
            result["sentiment"] = "SELL"
    except Exception:
        pass
    return result


def get_full_market_snapshot() -> dict:
    if _mock_market_enabled() and _mock_market_force():
        prices = _build_mock_prices()
        return {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "fear_greed": {"value": 58, "label": "Neutral-Greed", "source": "mock_market"},
            "global": {"btc_dominance": 52.4, "source": "mock_market"},
            "prices": prices,
            "trending_cg": _build_mock_trending(),
            "trending_dex": [],
            "indodax": {f"{sym.lower()}idr": {"last": data["idr"]} for sym, data in prices.items()},
            "indodax_summaries": {f"{sym.lower()}idr": {"last": data["idr"], "vol_idr": data["volume_24h_usd"] * 16000} for sym, data in prices.items()},
            "news_risk": {"active": False, "reason": "mock market snapshot", "recommendation": "CAUTION"},
            "funding_rates": {},
            "order_book": {},
            "whale_flow": {},
            "binance_orderbook": {},
            "open_interest": {},
            "funding_history": {},
            "source": "mock_market",
        }
    """One call to get everything needed for one agent scan cycle."""
    print("  [MARKET] 📡 Fetching market data...")
    news_risk = is_high_impact_news_window()
    if news_risk["active"]:
        print(f"  [MARKET] 📰 NEWS RISK: {news_risk['reason']}")

    # Fetch funding rates (skip if Binance futures blocked)
    _mi_funding = os.getenv("MI_FUNDING_TREND", "true").lower() == "true"
    _mi_oi = os.getenv("MI_OPEN_INTEREST", "true").lower() == "true"
    funding_rates = {}
    if _mi_funding:
        try:
            funding_rates = get_funding_rates()
            if funding_rates:
                bearish = [s for s, d in funding_rates.items() if d["sentiment"] == "BEARISH"]
                if bearish:
                    print(f"  [MARKET] 💸 High funding (bearish pressure): {', '.join(bearish)}")
        except Exception:
            pass

    # Fetch order book depth (Indodax public API)
    order_book = {}
    try:
        order_book = get_all_order_book_depth()
        imbalanced = [s for s, d in order_book.items() if d["sentiment"] in ("STRONG_BUY", "BUY")]
        if imbalanced:
            print(f"  [MARKET] 📊 Strong bid pressure: {', '.join(imbalanced)}")
    except Exception:
        pass

    # Fetch whale transactions (BTC/ETH only)
    whale_flow = {}
    try:
        for sym in ("BTC", "ETH"):
            wt = get_whale_transactions(sym)
            if wt["available"]:
                whale_flow[sym] = wt
        if whale_flow:
            inflows = [s for s, d in whale_flow.items() if d["net_flow"] == "INFLOW"]
            if inflows:
                print(f"  [MARKET] 🐋 Whale inflow (selling pressure): {', '.join(inflows)}")
    except Exception:
        pass

    # Fetch Binance order book depth (spot, for MI engine)
    binance_orderbook = {}
    try:
        for sym in ("BTC", "ETH", "SOL", "BNB", "XRP", "DOGE"):
            ob = get_binance_spot_orderbook(sym, limit=50)
            if ob["available"]:
                binance_orderbook[sym] = ob
    except Exception:
        pass

    # Fetch open interest (Binance futures — skip if blocked)
    open_interest = {}
    if _mi_oi:
        try:
            for sym in ("BTC", "ETH", "SOL", "BNB", "XRP", "DOGE"):
                oi = get_binance_open_interest(sym)
                if oi["available"]:
                    open_interest[sym] = oi
        except Exception:
            pass

    # Fetch funding rate history (for trend analysis — skip if blocked)
    funding_history = {}
    if _mi_funding:
        try:
            for sym in ("BTC", "ETH", "SOL", "BNB", "XRP", "DOGE"):
                fh = get_funding_rate_history(sym, limit=8)
                if fh["available"]:
                    funding_history[sym] = fh
        except Exception:
            pass

    # ── Indodax summaries (24h + 7d price data) ─────────────
    indodax_summaries = {}
    indodax_prices_24h = {}
    try:
        summ_data = _get(f"{IDX_BASE}/summaries")
        if summ_data and isinstance(summ_data, dict):
            if "tickers" in summ_data:
                indodax_summaries = summ_data["tickers"]
                print(f"  [MARKET] Loaded {len(indodax_summaries)} Indodax summaries")
            if "prices_24h" in summ_data:
                indodax_prices_24h = summ_data["prices_24h"]
                print(f"  [MARKET] Loaded {len(indodax_prices_24h)} prices_24h entries")
    except Exception:
        pass

    # ── Load pairs & price increments (startup/hourly) ──────
    try:
        get_indodax_pairs()          # Cached 1 hour
        get_price_increments()       # Cached 1 hour
    except Exception:
        pass

    return {
        "timestamp":           datetime.now(timezone.utc).isoformat(),
        "fear_greed":          get_fear_greed(),
        "global":              get_global_market(),
        "prices":              get_prices(),
        "trending_cg":         get_trending(),      # Now Binance top gainers (key kept for compat)
        "trending_dex":        get_dex_trending(),
        "indodax":             get_all_indodax_tickers(),
        "indodax_summaries":   indodax_summaries,
        "indodax_prices_24h":  indodax_prices_24h,
        "news_risk":           news_risk,
        "funding_rates":       funding_rates,
        "order_book":          order_book,
        "whale_flow":          whale_flow,
        "binance_orderbook":   binance_orderbook,
        "open_interest":       open_interest,
        "funding_history":     funding_history,
    }


if __name__ == "__main__":
    import json
    print("=" * 52)
    print("ARIA Market Data Fetcher v2.3 -- Self-Test")
    print("100% Free APIs: Binance + Indodax + CryptoCompare")
    print("=" * 52)

    errors = []

    print("\n1. USDT/IDR rate from Indodax...")
    try:
        rate = get_usdt_idr_rate()
        print(f"   USDT/IDR = Rp {rate:,.0f}")
    except Exception as e:
        errors.append(f"Indodax USDT/IDR: {e}")
        print(f"   FAILED: {e}")

    print("\n2. Prices from Binance (top coins)...")
    try:
        prices = get_prices()
        if prices:
            for sym, p in list(prices.items())[:5]:
                print(f"   {sym:6} | Rp {p['idr']:>15,.0f} | {p['idr_24h_change']:>+6.1f}% | Vol ${p['volume_24h_usd']:,.0f}")
        else:
            print("   WARNING: Binance unreachable (blocked in ID? Use VPN)")
            errors.append("Binance prices: empty (likely blocked)")
    except Exception as e:
        errors.append(f"Binance prices: {e}")
        print(f"   FAILED: {e}")

    print("\n3. Trending (Binance top gainers)...")
    try:
        trending = get_trending()
        if trending:
            for t in trending[:5]:
                print(f"   {t['symbol']:6} | {t.get('change_24h', 0):>+6.1f}%")
        else:
            print("   WARNING: No trending data (Binance unreachable?)")
    except Exception as e:
        errors.append(f"Trending: {e}")
        print(f"   FAILED: {e}")

    print("\n4. Global market overview...")
    try:
        glo = get_global_market()
        print(f"   BTC Vol Dominance: {glo.get('btc_dominance', '?')}%")
    except Exception as e:
        errors.append(f"Global market: {e}")

    print("\n5. News calendar...")
    try:
        news = get_news_events(limit=5)
        for n in news[:3]:
            print(f"   [{n['impact']}] {n['title'][:70]}... ({n['age_hours']}h ago)")
        risk = is_high_impact_news_window()
        print(f"   News risk active: {risk['active']} -- {risk['reason']}")
    except Exception as e:
        errors.append(f"News: {e}")
        print(f"   FAILED: {e}")

    print("\n6. Fear & Greed Index...")
    try:
        fg = get_fear_greed()
        print(f"   Value: {fg['value']} ({fg['label']})")
    except Exception as e:
        errors.append(f"Fear & Greed: {e}")
        print(f"   FAILED: {e}")

    print("\n" + "=" * 52)
    if errors:
        print(f"DONE with {len(errors)} warning(s):")
        for e in errors:
            print(f"  - {e}")
        print("\nNOTE: If Binance is blocked, use VPN or run from non-ID server.")
    else:
        print("ALL TESTS PASSED -- no paid APIs used!")
    print("=" * 52)
