# ═══════════════════════════════════════════════════════════
# ARIA — Signal Analysis Engine v2.0
# P1 Enhanced: Multi-timeframe, ADX, S/R, Stochastic,
#              Regime detection, Probability output
# ═══════════════════════════════════════════════════════════
import os
import pandas as pd
import numpy as np
from datetime import datetime, timezone
from aria_market import get_indodax_ohlcv, get_dex_pair

try:
    from aria_intelligence import MarketIntelligence, apply_intelligence_to_signal
    _MI_AVAILABLE = True
except ImportError:
    _MI_AVAILABLE = False

# ═══════════════════════════════════════════════════════════
# SECTION 1 — INDICATOR CALCULATIONS
# ═══════════════════════════════════════════════════════════

def calc_rsi(series: pd.Series, period: int = 14) -> float:
    delta = series.diff()
    gain  = delta.where(delta > 0, 0).rolling(period).mean()
    loss  = (-delta.where(delta < 0, 0)).rolling(period).mean()
    rs    = gain / loss
    rsi   = 100 - (100 / (1 + rs))
    return round(float(rsi.iloc[-1]), 2)

def calc_stochastic(high: pd.Series, low: pd.Series, close: pd.Series,
                    k_period: int = 14, d_period: int = 3) -> dict:
    """Stochastic Oscillator %K and %D."""
    lowest_low   = low.rolling(k_period).min()
    highest_high = high.rolling(k_period).max()
    k = 100 * (close - lowest_low) / (highest_high - lowest_low + 1e-9)
    d = k.rolling(d_period).mean()
    return {
        "k": round(float(k.iloc[-1]), 2),
        "d": round(float(d.iloc[-1]), 2),
        "oversold":   float(k.iloc[-1]) < 20,
        "overbought": float(k.iloc[-1]) > 80,
        "k_cross_d_up": float(k.iloc[-1]) > float(d.iloc[-1]) and
                        float(k.iloc[-2]) <= float(d.iloc[-2]),
    }

def calc_adx(high: pd.Series, low: pd.Series, close: pd.Series,
             period: int = 14) -> dict:
    """
    Average Directional Index — measures trend STRENGTH (not direction).
    ADX >25 = trending, <20 = ranging/sideways
    """
    tr1  = high - low
    tr2  = (high - close.shift()).abs()
    tr3  = (low  - close.shift()).abs()
    tr   = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    atr  = tr.rolling(period).mean()

    plus_dm  = high.diff()
    minus_dm = -low.diff()
    plus_dm  = plus_dm.where((plus_dm > minus_dm) & (plus_dm > 0), 0)
    minus_dm = minus_dm.where((minus_dm > plus_dm) & (minus_dm > 0), 0)

    plus_di  = 100 * (plus_dm.rolling(period).mean()  / atr)
    minus_di = 100 * (minus_dm.rolling(period).mean() / atr)

    dx  = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di + 1e-9)
    adx = dx.rolling(period).mean()

    adx_val    = round(float(adx.iloc[-1]), 2)
    plus_val   = round(float(plus_di.iloc[-1]), 2)
    minus_val  = round(float(minus_di.iloc[-1]), 2)

    if adx_val >= 25:
        regime_strength = "STRONG"
    elif adx_val >= 20:
        regime_strength = "MODERATE"
    else:
        regime_strength = "WEAK"  # Ranging / sideways

    return {
        "adx":      adx_val,
        "plus_di":  plus_val,
        "minus_di": minus_val,
        "trending": adx_val >= 25,
        "strength": regime_strength,
        "bullish_di": plus_val > minus_val,   # +DI > -DI = bullish direction
    }

def calc_atr(high: pd.Series, low: pd.Series, close: pd.Series,
             period: int = 14) -> float:
    """True Range Average — measures raw volatility."""
    tr1 = high - low
    tr2 = (high - close.shift()).abs()
    tr3 = (low  - close.shift()).abs()
    tr  = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    return round(float(tr.rolling(period).mean().iloc[-1]), 2)

def calc_bollinger(series: pd.Series, period: int = 20, std: float = 2.0) -> dict:
    ma    = series.rolling(period).mean()
    sigma = series.rolling(period).std()
    upper = ma + std * sigma
    lower = ma - std * sigma
    price = series.iloc[-1]
    width = (upper.iloc[-1] - lower.iloc[-1]) / ma.iloc[-1]
    pct_b = (price - lower.iloc[-1]) / (upper.iloc[-1] - lower.iloc[-1] + 1e-9)
    return {
        "upper":  round(float(upper.iloc[-1]), 2),
        "middle": round(float(ma.iloc[-1]), 2),
        "lower":  round(float(lower.iloc[-1]), 2),
        "pct_b":  round(float(pct_b), 3),
        "width":  round(float(width), 4),
        "squeeze": float(width) < 0.05,   # BB squeeze = volatility about to explode
    }

def calc_ema(series: pd.Series, period: int) -> float:
    return round(float(series.ewm(span=period, adjust=False).mean().iloc[-1]), 2)

def calc_macd(series: pd.Series) -> dict:
    ema12  = series.ewm(span=12, adjust=False).mean()
    ema26  = series.ewm(span=26, adjust=False).mean()
    macd   = ema12 - ema26
    signal = macd.ewm(span=9, adjust=False).mean()
    hist   = macd - signal
    return {
        "macd":      round(float(macd.iloc[-1]), 4),
        "signal":    round(float(signal.iloc[-1]), 4),
        "histogram": round(float(hist.iloc[-1]), 4),
        "crossover": float(macd.iloc[-1]) > float(signal.iloc[-1]) and
                     float(macd.iloc[-2]) <= float(signal.iloc[-2]),
        "bearish_cross": float(macd.iloc[-1]) < float(signal.iloc[-1]) and
                         float(macd.iloc[-2]) >= float(signal.iloc[-2]),
    }

def calc_volume_ma(vol_series: pd.Series, period: int = 7) -> dict:
    ma7   = vol_series.rolling(period).mean()
    ratio = vol_series.iloc[-1] / (ma7.iloc[-1] + 1e-9)
    # Volume trend: is volume increasing or decreasing over last 5 bars?
    vol_5_mean_early = vol_series.iloc[-7:-3].mean() if len(vol_series) >= 7 else float(ma7.iloc[-1])
    vol_5_mean_late  = vol_series.iloc[-3:].mean()   if len(vol_series) >= 3 else float(vol_series.iloc[-1])
    vol_declining    = bool(vol_5_mean_late < vol_5_mean_early * 0.80)  # Volume dropped 20%+
    return {
        "ma7":           float(ma7.iloc[-1]),
        "ratio":         round(float(ratio), 2),
        "declining":     vol_declining,                    # True if vol dropping
        "vol_5_ratio":   round(float(vol_5_mean_late / (vol_5_mean_early + 1e-9)), 2),
    }

def detect_volume_divergence(close: pd.Series, vol_series: pd.Series, lookback: int = 5) -> dict:
    """
    Detect bearish and bullish volume divergence.
    Bearish divergence : price making NEW HIGH but volume is FALLING → weak move, likely reversal.
    Bullish divergence : price at NEW LOW but volume is FALLING → no panic selling, potential bottom.
    """
    if len(close) < lookback + 2 or len(vol_series) < lookback + 2:
        return {"bearish": False, "bullish": False, "note": "insufficient data"}

    recent_close = close.iloc[-lookback:]
    recent_vol   = vol_series.iloc[-lookback:]
    prior_close  = close.iloc[-lookback*2:-lookback]
    prior_vol    = vol_series.iloc[-lookback*2:-lookback]

    price_new_high = float(recent_close.max()) > float(prior_close.max())  # Price made new high
    price_new_low  = float(recent_close.min()) < float(prior_close.min())  # Price made new low
    vol_avg_recent = float(recent_vol.mean())
    vol_avg_prior  = float(prior_vol.mean())
    vol_falling    = vol_avg_recent < vol_avg_prior * 0.85  # Vol fell 15%+

    bearish_div = bool(price_new_high and vol_falling)    # Price up, volume down = WEAK
    bullish_div = bool(price_new_low  and vol_falling)    # Price down, volume down = NOT PANIC

    return {
        "bearish":       bearish_div,
        "bullish":       bullish_div,
        "price_new_high": price_new_high,
        "price_new_low":  price_new_low,
        "vol_falling":   vol_falling,
        "vol_ratio":     round(vol_avg_recent / (vol_avg_prior + 1e-9), 2),
        "note":          (
            "⚠️ Bearish divergence: price up, volume down" if bearish_div else
            "💡 Bullish divergence: price down, no panic volume" if bullish_div else
            "Normal"
        ),
    }

# ═══════════════════════════════════════════════════════════
# SECTION 2 — SUPPORT & RESISTANCE
# ═══════════════════════════════════════════════════════════

def find_support_resistance(df: pd.DataFrame, window: int = 10) -> dict:
    """
    Identify key S/R zones from local highs and lows.
    A resistance is a recent swing high; support is a recent swing low.
    Returns nearest support below and resistance above current price.
    """
    if df.empty or len(df) < window * 2:
        return {"support": None, "resistance": None, "near_support": False, "near_resistance": False}

    price  = float(df["close"].iloc[-1])
    highs  = df["high"].rolling(window, center=True).max()
    lows   = df["low"].rolling(window, center=True).min()

    # Find local swing highs and lows
    swing_highs = df["high"][df["high"] == highs].dropna().values
    swing_lows  = df["low"][df["low"]  == lows].dropna().values

    # Nearest resistance above price
    resistances = sorted([h for h in swing_highs if h > price])
    supports    = sorted([l for l in swing_lows  if l < price], reverse=True)

    resistance  = resistances[0] if resistances else None
    support     = supports[0]    if supports    else None

    # "Near" = within 2% of the level
    near_sup  = bool(support    and abs(price - support)    / price < 0.02)
    near_res  = bool(resistance and abs(resistance - price) / price < 0.02)

    return {
        "support":          round(float(support),    2) if support    else None,
        "resistance":       round(float(resistance), 2) if resistance else None,
        "near_support":     near_sup,
        "near_resistance":  near_res,
        "pct_to_resistance":round((resistance - price) / price * 100, 2) if resistance else None,
        "pct_from_support": round((price - support) / price * 100, 2)    if support    else None,
    }

# ═══════════════════════════════════════════════════════════
# SECTION 2.5 — CANDLESTICK PATTERN RECOGNITION (Tier 2)
# Detects common reversal & continuation patterns from OHLCV data.
# Each pattern returns a bullish/bearish signal with strength.
# ═══════════════════════════════════════════════════════════

def detect_candlestick_patterns(df: pd.DataFrame) -> dict:
    """
    Detect common candlestick patterns from the last 3-5 candles.
    Returns dict of found patterns with their bullish/bearish bias.
    Patterns: hammer, engulfing, doji, morning/evening star, three soldiers/crows
    """
    if df is None or len(df) < 5:
        return {"patterns": [], "bullish_count": 0, "bearish_count": 0, "net_bias": 0}

    o = df["open"].values
    h = df["high"].values
    l = df["low"].values
    c = df["close"].values

    patterns = []
    body = lambda i: abs(c[i] - o[i])
    upper_shadow = lambda i: h[i] - max(o[i], c[i])
    lower_shadow = lambda i: min(o[i], c[i]) - l[i]
    is_bullish = lambda i: c[i] > o[i]
    is_bearish = lambda i: c[i] < o[i]
    candle_range = lambda i: h[i] - l[i] if h[i] != l[i] else 0.001

    i = len(df) - 1  # Latest candle

    # ── Hammer / Inverted Hammer (bullish reversal) ─────────
    if lower_shadow(i) >= 2 * body(i) and upper_shadow(i) <= body(i) * 0.3:
        # Hammer: long lower shadow, small body at top
        if i >= 2 and is_bearish(i-1) and is_bearish(i-2):
            patterns.append({"name": "Hammer", "bias": "bullish", "strength": 7})

    if upper_shadow(i) >= 2 * body(i) and lower_shadow(i) <= body(i) * 0.3:
        # Shooting Star: long upper shadow (bearish at top)
        if i >= 2 and is_bullish(i-1) and is_bullish(i-2):
            patterns.append({"name": "Shooting Star", "bias": "bearish", "strength": 7})

    # ── Doji (indecision) ────────────────────────────────────
    if body(i) <= candle_range(i) * 0.1 and candle_range(i) > 0:
        bias = "neutral"
        if i >= 1 and is_bearish(i-1):
            bias = "bullish"   # Doji after downtrend = potential reversal
        elif i >= 1 and is_bullish(i-1):
            bias = "bearish"   # Doji after uptrend = potential reversal
        patterns.append({"name": "Doji", "bias": bias, "strength": 4})

    # ── Bullish Engulfing ────────────────────────────────────
    if i >= 1 and is_bearish(i-1) and is_bullish(i):
        if o[i] <= c[i-1] and c[i] >= o[i-1]:
            patterns.append({"name": "Bullish Engulfing", "bias": "bullish", "strength": 8})

    # ── Bearish Engulfing ────────────────────────────────────
    if i >= 1 and is_bullish(i-1) and is_bearish(i):
        if o[i] >= c[i-1] and c[i] <= o[i-1]:
            patterns.append({"name": "Bearish Engulfing", "bias": "bearish", "strength": 8})

    # ── Morning Star (3-candle bullish reversal) ─────────────
    if i >= 2:
        if (is_bearish(i-2) and body(i-2) > candle_range(i-2) * 0.5 and
            body(i-1) < candle_range(i-1) * 0.3 and  # Small body (star)
            is_bullish(i) and body(i) > candle_range(i) * 0.5 and
            c[i] > (o[i-2] + c[i-2]) / 2):
            patterns.append({"name": "Morning Star", "bias": "bullish", "strength": 9})

    # ── Evening Star (3-candle bearish reversal) ─────────────
    if i >= 2:
        if (is_bullish(i-2) and body(i-2) > candle_range(i-2) * 0.5 and
            body(i-1) < candle_range(i-1) * 0.3 and  # Small body (star)
            is_bearish(i) and body(i) > candle_range(i) * 0.5 and
            c[i] < (o[i-2] + c[i-2]) / 2):
            patterns.append({"name": "Evening Star", "bias": "bearish", "strength": 9})

    # ── Three White Soldiers (strong bullish continuation) ───
    if i >= 2:
        if (is_bullish(i) and is_bullish(i-1) and is_bullish(i-2) and
            c[i] > c[i-1] > c[i-2] and
            body(i) > candle_range(i) * 0.5 and
            body(i-1) > candle_range(i-1) * 0.5):
            patterns.append({"name": "Three White Soldiers", "bias": "bullish", "strength": 9})

    # ── Three Black Crows (strong bearish continuation) ──────
    if i >= 2:
        if (is_bearish(i) and is_bearish(i-1) and is_bearish(i-2) and
            c[i] < c[i-1] < c[i-2] and
            body(i) > candle_range(i) * 0.5 and
            body(i-1) > candle_range(i-1) * 0.5):
            patterns.append({"name": "Three Black Crows", "bias": "bearish", "strength": 9})

    bullish = sum(1 for p in patterns if p["bias"] == "bullish")
    bearish = sum(1 for p in patterns if p["bias"] == "bearish")
    net = sum(p["strength"] for p in patterns if p["bias"] == "bullish") - \
          sum(p["strength"] for p in patterns if p["bias"] == "bearish")

    return {
        "patterns":       patterns,
        "bullish_count":  bullish,
        "bearish_count":  bearish,
        "net_bias":       net,    # Positive = bullish, negative = bearish
        "pattern_names":  [p["name"] for p in patterns],
    }


# ═══════════════════════════════════════════════════════════
# SECTION 3 — MARKET REGIME DETECTION
# ═══════════════════════════════════════════════════════════

def detect_regime(df: pd.DataFrame, adx_val: float, atr_val: float) -> dict:
    """
    Classify current market regime.
    TRENDING  → trend-following strategy (momentum, breakout)
    RANGING   → mean-reversion strategy (buy support, sell resistance)
    VOLATILE  → abnormal ATR spike, reduce/avoid new positions
    """
    if df.empty or len(df) < 30:
        return {"regime": "UNKNOWN", "strategy": "HOLD", "confidence": 0}

    # ATR percentile — compare current ATR to rolling 30-bar ATR
    atr_series    = (df["high"] - df["low"]).rolling(14).mean()
    atr_pct_30    = atr_series.rolling(30).quantile(0.80).iloc[-1]
    atr_volatile  = atr_val > float(atr_pct_30) * 1.5  # ATR 50% above 80th pct = volatile

    close    = df["close"]
    ema20    = close.ewm(span=20, adjust=False).mean().iloc[-1]
    ema50    = close.ewm(span=50, adjust=False).mean().iloc[-1]
    ema_gap  = abs(ema20 - ema50) / float(ema50) * 100  # % gap between EMAs

    if atr_volatile:
        regime   = "VOLATILE"
        strategy = "REDUCE_SIZE"  # Still trade but halve position size
        conf     = 85
    elif adx_val >= 25 and ema_gap > 0.5:
        regime   = "TRENDING"
        strategy = "TREND_FOLLOW"  # Momentum / breakout strategy
        conf     = min(95, int(adx_val * 2.5))
    elif adx_val < 20 and ema_gap < 0.3:
        regime   = "RANGING"
        strategy = "MEAN_REVERT"  # Buy support, sell resistance
        conf     = int((20 - adx_val) * 4)
    else:
        regime   = "TRANSITION"  # Market changing character
        strategy = "WAIT"
        conf     = 40

    return {
        "regime":   regime,
        "strategy": strategy,
        "confidence": conf,
        "adx":      adx_val,
        "atr_volatile": atr_volatile,
        "ema_gap_pct": round(float(ema_gap), 2),
    }

# ═══════════════════════════════════════════════════════════
# SECTION 4 — MULTI-TIMEFRAME ANALYSIS
# ═══════════════════════════════════════════════════════════

def analyse_timeframe(df: pd.DataFrame, label: str) -> dict:
    """Run full TA on a specific timeframe DataFrame."""
    if df.empty or len(df) < 30:
        return {"label": label, "valid": False}

    close  = df["close"]
    high   = df["high"]
    low    = df["low"]
    volume = df["volume"]

    rsi    = calc_rsi(close)
    bb     = calc_bollinger(close)
    macd   = calc_macd(close)
    stoch  = calc_stochastic(high, low, close)
    adx    = calc_adx(high, low, close)
    atr    = calc_atr(high, low, close)
    ema20  = calc_ema(close, 20)
    ema50  = calc_ema(close, 50)
    ema200 = calc_ema(close, 200) if len(close) >= 200 else None
    vol_m  = calc_volume_ma(volume)
    vol_div    = detect_volume_divergence(close, volume)
    sr         = find_support_resistance(df)
    regime     = detect_regime(df, adx["adx"], atr)
    candles    = detect_candlestick_patterns(df)

    price    = float(close.iloc[-1])
    trend    = "BULLISH" if ema20 > ema50 else "BEARISH"
    above200 = bool(price > ema200) if ema200 else None

    return {
        "label":          label,
        "valid":          True,
        "price":          price,
        "rsi":            rsi,
        "stoch":          stoch,
        "bb":             bb,
        "macd":           macd,
        "adx":            adx,
        "atr":            atr,
        "ema20":          ema20,
        "ema50":          ema50,
        "ema200":         ema200,
        "ema_trend":      trend,
        "above_ema200":   above200,
        "candlestick":    candles,
        "volume_ratio":   vol_m["ratio"],
        "volume_declining": vol_m["declining"],
        "volume_divergence": vol_div,      # NEW: explicit divergence
        "support_resistance": sr,
        "regime":         regime,
        "volume_ok":      vol_m["ratio"] > 1.0 and not vol_div["bearish"],
    }

def analyse_coin_mtf(symbol: str, prices_snap: dict) -> dict | None:
    """
    Multi-Timeframe Analysis:
    - 15m = context filter
    - 5m  = scalp setup quality / execution lane
    - 1m  = optional trigger confirmation
    - 1H  = market context / bias
    - 4H  = advisory backdrop only for ultra-fast scalping

    For ultra-fast scalping, the signal should be driven primarily by the
    fast execution lane (5m here, with optional 1m trigger and WS/tick
    reactivity on top), while 15m/1H act as context filters. 4H remains
    informational, not a hard veto.
    """
    pair = symbol.lower() + "idr"
    pdata = prices_snap.get(symbol.upper(), {})

    if pdata.get("source") == "mock_market":
        mock_profiles = {
            "BTC": {"signal": "WATCH", "score": 61, "probability": 0.61, "rsi": 48.0, "volume_ratio": 1.7, "regime": "TRENDING"},
            "SOL": {"signal": "BUY", "score": 68, "probability": 0.68, "rsi": 44.0, "volume_ratio": 2.1, "regime": "TRENDING"},
            "DOGE": {"signal": "WATCH", "score": 61, "probability": 0.59, "rsi": 49.0, "volume_ratio": 1.45, "regime": "TRANSITION"},
            "ETH": {"signal": "HOLD", "score": 52, "probability": 0.52, "rsi": 53.0, "volume_ratio": 1.2, "regime": "TRANSITION"},
        }
        profile = mock_profiles.get(symbol.upper(), {"signal": "HOLD", "score": 46, "probability": 0.46, "rsi": 55.0, "volume_ratio": 1.05, "regime": "TRANSITION"})
        price = pdata.get("idr", 0)
        atr = max(price * 0.012, 1)
        tf_5m = {
            "valid": True,
            "label": "5M",
            "atr": atr * 0.7,
            "rsi": profile["rsi"],
            "volume_ratio": profile["volume_ratio"],
            "volume_divergence": {"bearish": False, "bullish": profile["signal"] in ("BUY", "WATCH")},
            "support_resistance": {"near_support": True, "near_resistance": False, "resistance": round(price * 1.012, 2)},
            "regime": {"regime": profile["regime"]},
            "ema_trend": "BULLISH",
            "adx": {"trending": True, "bullish_di": True},
            "stoch": {"oversold": profile["signal"] == "BUY", "k_cross_d_up": profile["signal"] in ("BUY", "WATCH")},
            "macd": {"crossover": profile["signal"] in ("BUY", "WATCH"), "histogram": 1},
            "bb": {"pct_b": 0.16 if profile["signal"] in ("BUY", "WATCH") else 0.44},
        }
        tf_15m = {
            "valid": True,
            "label": "15M",
            "atr": atr,
            "rsi": min(65, profile["rsi"] + 2),
            "volume_ratio": max(1.0, profile["volume_ratio"] - 0.1),
            "volume_divergence": {"bearish": False, "bullish": profile["signal"] in ("BUY", "WATCH")},
            "support_resistance": {"near_support": True, "near_resistance": False, "resistance": round(price * 1.02, 2)},
            "regime": {"regime": profile["regime"]},
            "ema_trend": "BULLISH",
            "adx": {"trending": True, "bullish_di": True},
            "stoch": {"oversold": profile["signal"] == "BUY", "k_cross_d_up": profile["signal"] in ("BUY", "WATCH")},
            "macd": {"crossover": profile["signal"] in ("BUY", "WATCH"), "histogram": 1},
            "bb": {"pct_b": 0.2 if profile["signal"] in ("BUY", "WATCH") else 0.42},
        }
        tf_1h = {
            "valid": True,
            "label": "1H",
            "atr": atr,
            "rsi": profile["rsi"],
            "volume_ratio": profile["volume_ratio"],
            "volume_divergence": {"bearish": False, "bullish": profile["signal"] in ("BUY", "WATCH")},
            "support_resistance": {"near_support": True, "near_resistance": False, "resistance": round(price * 1.025, 2)},
            "regime": {"regime": profile["regime"]},
            "ema_trend": "BULLISH",
            "adx": {"trending": True, "bullish_di": True},
            "stoch": {"oversold": profile["signal"] == "BUY", "k_cross_d_up": profile["signal"] in ("BUY", "WATCH")},
            "bb": {"pct_b": 0.18 if profile["signal"] in ("BUY", "WATCH") else 0.42},
        }
        tf_4h = {
            "valid": True,
            "label": "4H",
            "atr": atr * 1.8,
            "rsi": max(profile["rsi"] - 4, 40),
            "volume_ratio": max(1.0, profile["volume_ratio"] - 0.2),
            "volume_divergence": {"bearish": False, "bullish": True},
            "support_resistance": {"near_support": True, "near_resistance": False},
            "regime": {"regime": "TRENDING"},
            "ema_trend": "BULLISH",
            "adx": {"trending": True, "bullish_di": True},
            "stoch": {"oversold": False, "k_cross_d_up": True},
            "bb": {"pct_b": 0.34},
        }
        return {
            "symbol": symbol.upper(),
            "pair": pair.upper(),
            "price": price,
            "change24": pdata.get("idr_24h_change", 0),
            "volume_ratio": profile["volume_ratio"],
            "tf_1m": tf_5m,
            "tf_5m": tf_5m,
            "tf_15m": tf_15m,
            "tf_4h": tf_4h,
            "tf_1h": tf_1h,
            "regime": {"regime": profile["regime"]},
            "score": profile["score"],
            "sell_score": 18,
            "score_1m": profile["score"],
            "score_5m": profile["score"],
            "score_15m": profile["score"],
            "score_4h": max(profile["score"] - 4, 0),
            "score_1h": profile["score"],
            "probability": profile["probability"],
            "confidence": "HIGH" if profile["score"] >= 65 else ("MEDIUM" if profile["score"] >= 55 else "LOW"),
            "signal": profile["signal"],
            "mtf_confirmed": profile["signal"] in ("BUY", "WATCH"),
            "trend_1m": "BULLISH",
            "trend_5m": "BULLISH",
            "trend_15m": "BULLISH",
            "trend_1h": "BULLISH",
            "trend_4h": "BULLISH",
            "reasoning": f"Mock market setup for {symbol} ({profile['signal']})",
            "data_quality": "mock",
            "rsi": profile["rsi"],
        }

    # Fetch trigger + fast + context + advisory timeframes
    df_1m = get_indodax_ohlcv(pair, tf="1", limit=180)
    df_5m = get_indodax_ohlcv(pair, tf="5", limit=180)
    df_15m = get_indodax_ohlcv(pair, tf="15",  limit=160)
    df_4h  = get_indodax_ohlcv(pair, tf="240", limit=120)
    df_1h  = get_indodax_ohlcv(pair, tf="60",  limit=120)

    # If no data, return basic info from prices_snap
    if df_1m.empty and df_5m.empty and df_15m.empty and df_4h.empty and df_1h.empty:
        price = pdata.get("idr", 0)
        return {
            "symbol":       symbol.upper(),
            "pair":         pair.upper(),
            "price":        price,
            "change24":     pdata.get("idr_24h_change", 0),
            "tf_1m":        {"valid": False, "label": "1M"},
            "tf_5m":        {"valid": False, "label": "5M"},
            "tf_15m":       {"valid": False, "label": "15M"},
            "tf_4h":        {"valid": False, "label": "4H"},
            "tf_1h":        {"valid": False, "label": "1H"},
            "signal":       "WATCH",
            "score":        0,
            "score_1m":     0,
            "score_5m":     0,
            "score_15m":    0,
            "score_4h":     0,
            "score_1h":     0,
            "probability":  0.5,
            "confidence":   "LOW",
            "data_quality": "none",
            "mtf_confirmed": False,
            "regime":       {"regime": "UNKNOWN"},
            "trend_1m":     "UNKNOWN",
            "trend_5m":     "UNKNOWN",
            "trend_15m":    "UNKNOWN",
            "trend_1h":     "UNKNOWN",
            "trend_4h":     "UNKNOWN",
            "reasoning":    f"No OHLCV data available for {symbol}",
            "volume_ratio": 0,
            "rsi":          50,
            "mi_bonus":     0,
            "mi_notes":     [],
        }

    tf_1m = analyse_timeframe(df_1m, "1M")
    tf_5m = analyse_timeframe(df_5m, "5M")
    tf_15m = analyse_timeframe(df_15m, "15M")
    tf_4h = analyse_timeframe(df_4h, "4H")
    tf_1h = analyse_timeframe(df_1h, "1H")

    # Fast-lane context for scalping: 5m setup quality, 1m trigger,
    # 15m/1H market context.
    trend_1m_bullish = (
        tf_1m.get("ema_trend") == "BULLISH" or
        tf_1m.get("adx", {}).get("bullish_di", False)
    )
    trend_1m_bearish = (tf_1m.get("ema_trend") == "BEARISH")
    trend_5m_bullish = (
        tf_5m.get("ema_trend") == "BULLISH" or
        tf_5m.get("adx", {}).get("bullish_di", False)
    )
    trend_5m_bearish = (tf_5m.get("ema_trend") == "BEARISH")
    trend_15m_bullish = (
        tf_15m.get("ema_trend") == "BULLISH" or
        tf_15m.get("adx", {}).get("bullish_di", False)
    )
    trend_15m_bearish = (tf_15m.get("ema_trend") == "BEARISH")
    trend_1h_bullish = (
        tf_1h.get("ema_trend") == "BULLISH" or
        tf_1h.get("adx", {}).get("bullish_di", False)
    )
    trend_1h_bearish = (tf_1h.get("ema_trend") == "BEARISH")
    trend_4h_bullish = (tf_4h.get("ema_trend") == "BULLISH" or
                        tf_4h.get("adx", {}).get("bullish_di", False))
    trend_4h_bearish = (tf_4h.get("ema_trend") == "BEARISH")

    regime = tf_5m.get("regime") or tf_15m.get("regime") or tf_1h.get("regime", tf_4h.get("regime", {"regime": "UNKNOWN"}))

    # Generate scores per timeframe. 5m drives execution, 1m helps timing,
    # 15m/1H provide context, and 4H only adds a light backdrop bias.
    score_1m = _score_tf(tf_1m, for_buy=True)
    score_5m = _score_tf(tf_5m, for_buy=True)
    score_15m = _score_tf(tf_15m, for_buy=True)
    score_4h = _score_tf(tf_4h, for_buy=True)
    score_1h = _score_tf(tf_1h, for_buy=True)

    composite = int(score_5m * 0.45 + score_1m * 0.25 + score_15m * 0.15 + score_1h * 0.10 + score_4h * 0.05)

    # Ultra-fast scalp: 1m/5m drive execution. 15m = soft context. 1H = bias only.
    # Hard caps only when execution TFs (1m+5m) are bearish.
    # Allow first reversal candle before requiring full higher-TF alignment.
    if trend_5m_bearish and trend_1m_bearish and trend_15m_bearish:
        composite = min(48, composite)          # All fast TFs bearish = real danger
    elif trend_5m_bearish and trend_1m_bearish:
        composite = min(55, composite)          # Both execution TFs bearish
    elif trend_5m_bearish:
        composite = min(60, composite)          # 5m bearish but 1m may be reversing
    # 15m bearish alone = soft penalty, NOT a cap
    # 1H bearish alone = bias adjustment, NOT a cap
    if trend_5m_bullish and trend_1m_bullish:
        composite = min(100, composite + 8)     # Execution TFs aligned = strong
    if trend_5m_bullish and trend_15m_bullish:
        composite = min(100, composite + 4)     # Context confirms = bonus
    if trend_1h_bullish:
        composite = min(100, composite + 2)     # 1H tailwind = small bonus
    # Soft penalties from higher TFs (deductions, not hard caps)
    if trend_15m_bearish and not trend_5m_bullish:
        composite = max(0, composite - 5)       # 15m headwind when 5m not bullish
    if trend_1h_bearish:
        composite = max(0, composite - 3)       # 1H headwind = small drag

    # Keep 4H as advisory backdrop only.
    if trend_4h_bearish:
        composite = max(0, composite - 4)
    elif trend_4h_bullish:
        composite = min(100, composite + 2)

    # Penalty: if ranging regime and no S/R support near price → no signal
    if regime.get("regime") == "RANGING":
        if not (
            tf_5m.get("support_resistance", {}).get("near_support", False) or
            tf_15m.get("support_resistance", {}).get("near_support", False) or
            tf_1h.get("support_resistance", {}).get("near_support", False)
        ):
            composite = min(40, composite)

    # Volatile market → soft penalty, not a hard cap. Scalping thrives in volatility.
    if regime.get("regime") == "VOLATILE":
        composite = max(0, composite - 6)   # Soft drag, not a hard cap

    # ── SELL pressure score (NEW: actually detect bearish signals) ──
    sell_score = _score_sell_pressure(tf_4h, tf_1h, regime, tf_15m=tf_5m)

    # Signal classification (now includes sell_score!)
    signal = classify_signal(composite, tf_5m.get("rsi", tf_15m.get("rsi", tf_1h.get("rsi", 50))), sell_score=sell_score)

    # Probability output (not hard YES/NO)
    probability = composite / 100.0

    # Confidence label
    if composite >= 75:
        confidence = "HIGH"
    elif composite >= 55:
        confidence = "MEDIUM"
    else:
        confidence = "LOW"

    # Confirmation for fast scalping means 5m is supportive, with optional
    # 1m trigger alignment and 15m/1H context.
    fast_macd_ok = tf_5m.get("macd", {}).get("crossover") or tf_5m.get("macd", {}).get("histogram", 0) >= 0
    fast_stoch_ok = tf_5m.get("stoch", {}).get("oversold") or tf_5m.get("stoch", {}).get("k_cross_d_up")
    fast_near_support = tf_5m.get("support_resistance", {}).get("near_support", False)
    trigger_1m_ok = (
        not tf_1m.get("valid") or
        tf_1m.get("macd", {}).get("crossover") or
        tf_1m.get("stoch", {}).get("k_cross_d_up") or
        tf_1m.get("support_resistance", {}).get("near_support", False)
    )
    # Ultra-fast scalp MTF: 5m is king. 15m/1H are soft context, not gates.
    # Allow first reversal candle: 5m bullish + 1m trigger is enough.
    mtf_confirmed = (
        # Path A: 5m bullish = confirmed. Period. Score just needs to be non-trash.
        (trend_5m_bullish and composite >= 35) or
        # Path B: 1m bullish + 5m not fighting = first reversal candle
        (trend_1m_bullish and not trend_5m_bearish and composite >= 38) or
        # Path C: Neither 1m nor 5m bearish + decent score = neutral-to-bullish
        (not trend_5m_bearish and not trend_1m_bearish and composite >= 45) or
        # Path D: Any execution signal firing on 5m
        (not trend_5m_bearish and (fast_macd_ok or fast_stoch_ok or fast_near_support) and composite >= 40)
    )

    if not df_1m.empty:
        price = float(df_1m["close"].iloc[-1])
    elif not df_5m.empty:
        price = float(df_5m["close"].iloc[-1])
    elif not df_15m.empty:
        price = float(df_15m["close"].iloc[-1])
    elif not df_1h.empty:
        price = float(df_1h["close"].iloc[-1])
    else:
        price = pdata.get("idr", 0)

    return {
        "symbol":        symbol.upper(),
        "pair":          pair.upper(),
        "price":         price,
        "change24":      pdata.get("idr_24h_change", 0),
        "volume_ratio":  tf_5m.get("volume_ratio", tf_15m.get("volume_ratio", tf_1h.get("volume_ratio", 1.0))),
        "tf_1m":         tf_1m,
        "tf_5m":         tf_5m,
        "tf_15m":        tf_15m,
        "tf_4h":         tf_4h,
        "tf_1h":         tf_1h,
        "regime":        regime,
        "score":         composite,
        "sell_score":    sell_score,     # NEW: bearish pressure score
        "score_1m":      score_1m,
        "score_5m":      score_5m,
        "score_15m":     score_15m,
        "score_4h":      score_4h,
        "score_1h":      score_1h,
        "probability":   round(probability, 3),
        "confidence":    confidence,
        "signal":        signal,
        "mtf_confirmed": mtf_confirmed,
        "trend_1m":      "BULLISH" if trend_1m_bullish else "BEARISH",
        "trend_5m":      "BULLISH" if trend_5m_bullish else "BEARISH",
        "trend_15m":     "BULLISH" if trend_15m_bullish else "BEARISH",
        "trend_1h":      "BULLISH" if trend_1h_bullish else "BEARISH",
        "trend_4h":      "BULLISH" if trend_4h_bullish else "BEARISH",
        "reasoning":     _build_reasoning(tf_4h, tf_1h, regime, composite, tf_15m=tf_5m),
        "data_quality":  "high" if not df_5m.empty and not df_15m.empty and not df_1h.empty else "medium",
        "rsi":           tf_5m.get("rsi", tf_15m.get("rsi", tf_1h.get("rsi", 50))),
    }

def _score_tf(tf: dict, for_buy: bool = True) -> int:
    """Score a single timeframe analysis 0-100. Scalp-tuned baseline."""
    if not tf.get("valid"):
        return 50

    # Start at 25 baseline — "neutral market" is not zero
    score = 25
    rsi   = tf.get("rsi", 50)
    pct_b = tf.get("bb", {}).get("pct_b", 0.5)
    vol_r = tf.get("volume_ratio", 1.0)
    adx   = tf.get("adx", {})
    stoch = tf.get("stoch", {})
    vdiv  = tf.get("volume_divergence", {})
    macd  = tf.get("macd", {})

    if for_buy:
        # RSI — reward the full buyable range, not just extremes
        if rsi < 30:   score += 20    # Deep oversold
        elif rsi < 40: score += 14    # Oversold
        elif rsi < 50: score += 8     # Below midline = room to run
        elif rsi < 60: score += 3     # Healthy momentum, not overheated
        elif rsi > 75: score -= 15    # Overbought
        elif rsi > 65: score -= 5     # Getting warm

        # Stochastic
        if stoch.get("oversold"):         score += 12
        elif stoch.get("k_cross_d_up"):   score += 8
        elif stoch.get("overbought"):     score -= 10

        # Volume — lower bar for scalp relevance
        if vol_r >= 3.0:   score += 15
        elif vol_r >= 2.0: score += 12
        elif vol_r >= 1.5: score += 8
        elif vol_r >= 1.2: score += 5
        elif vol_r >= 1.0: score += 2   # Normal volume is not a penalty
        else:              score -= 4   # Below-average volume

        # Volume divergence
        if vdiv.get("bearish"):   score -= 10
        elif vdiv.get("bullish"): score += 8

        # Bollinger
        if pct_b < 0.1:    score += 12
        elif pct_b < 0.3:  score += 7
        elif pct_b < 0.5:  score += 2   # Lower half = still has room
        elif pct_b > 0.90: score -= 8

        # EMA trend — this is the big one for scalping
        if tf.get("ema_trend") == "BULLISH":  score += 12
        elif tf.get("ema_trend") == "BEARISH": score -= 8

        # MACD — reward positive histogram too, not just crossover
        if macd.get("crossover"):          score += 10
        elif macd.get("histogram", 0) > 0: score += 4
        elif macd.get("histogram", 0) < 0: score -= 3

        # ADX confirming trend
        if adx.get("trending") and adx.get("bullish_di"): score += 5
        elif adx.get("trending") and not adx.get("bullish_di"): score -= 3

        # Near support
        if tf.get("support_resistance", {}).get("near_support"): score += 5
        elif tf.get("support_resistance", {}).get("near_resistance"): score -= 5

        # Candlestick patterns
        candle = tf.get("candlestick", {})
        net_bias = candle.get("net_bias", 0)
        if net_bias >= 8:    score += 8
        elif net_bias >= 4:  score += 5
        elif net_bias <= -8: score -= 8
        elif net_bias <= -4: score -= 4

    return max(0, min(100, score))

def classify_signal(score: int, rsi: float, sell_score: int = 0) -> str:
    """
    Classify signal with proper SELL detection.
    - BUY:  composite score >= BUY_THRESHOLD (default 60, env override)
    - SELL: sell_score >= 50 OR RSI > 75 (bearish pressure detected)
    - WATCH: score 50-BUY_THRESHOLD (potential setup forming)
    - HOLD: everything else
    """
    import os
    buy_threshold = int(os.getenv("BUY_SCORE_THRESHOLD", "55"))
    sell_threshold = int(os.getenv("SELL_SCORE_THRESHOLD", "55"))
    sell_rsi_threshold = float(os.getenv("SELL_RSI_THRESHOLD", "80"))
    # Strong SELL signals take priority
    if sell_score >= sell_threshold:
        return "SELL"
    if rsi > sell_rsi_threshold:
        return "SELL"
    watch_threshold = int(os.getenv("WATCH_SCORE_THRESHOLD", "42"))
    if score >= buy_threshold:
        return "BUY"
    elif score >= watch_threshold:
        return "WATCH"
    else:
        return "HOLD"


def _score_sell_pressure(tf_4h: dict, tf_1h: dict, regime: dict, tf_15m: dict | None = None) -> int:
    """
    Score bearish/sell pressure 0-100 based on indicators.
    This is the MISSING piece — ARIA could detect bearish signals
    but never scored them for SELL decisions.

    Indicators that signal EXIT:
    - RSI overbought + turning down
    - MACD bearish crossover
    - EMA trend BEARISH on 4H
    - Bearish candlestick patterns (Evening Star, Engulfing)
    - Volume divergence (price up, volume down)
    - Stochastic overbought
    - Near resistance (potential rejection)
    - 24h price dropping fast
    """
    score = 0
    tf_fast = tf_15m or tf_1h

    # ── 1H RSI overbought or falling (0-20 pts) ─────────
    rsi_1h = tf_fast.get("rsi", 50)
    if rsi_1h > 80:   score += 20
    elif rsi_1h > 75:  score += 15
    elif rsi_1h > 70:  score += 10

    # ── Stochastic overbought (0-12 pts) ─────────────────
    stoch_1h = tf_fast.get("stoch", {})
    if stoch_1h.get("overbought"):  score += 12

    # ── MACD bearish crossover (0-15 pts) ────────────────
    macd_1h = tf_fast.get("macd", {})
    if macd_1h.get("bearish_cross"):  score += 15
    elif macd_1h.get("histogram", 0) < 0:  score += 5

    # ── 4H trend BEARISH (0-15 pts) ──────────────────────
    if tf_fast.get("ema_trend") == "BEARISH":  score += 12
    if tf_1h.get("ema_trend") == "BEARISH":    score += 8
    if tf_4h.get("ema_trend") == "BEARISH":    score += 4

    # ── 4H MACD bearish (0-8 pts) ────────────────────────
    macd_4h = tf_1h.get("macd", {})
    if macd_4h.get("bearish_cross"):  score += 8

    # ── Volume divergence bearish (price up, vol down) (0-12 pts) ──
    vdiv_1h = tf_fast.get("volume_divergence", {})
    if vdiv_1h.get("bearish"):  score += 12

    # ── Bearish candlestick patterns (0-12 pts) ─────────
    candle_1h = tf_fast.get("candlestick", {})
    net_bias = candle_1h.get("net_bias", 0)
    if net_bias <= -8:   score += 12   # Strong bearish (Evening Star, 3 Black Crows)
    elif net_bias <= -4: score += 6    # Moderate bearish (Bearish Engulfing)

    # ── Near resistance (potential rejection) (0-8 pts) ──
    sr = tf_fast.get("support_resistance", {})
    if sr.get("near_resistance"):  score += 8

    # ── Volatile regime (0-5 pts) ────────────────────────
    if regime.get("regime") == "VOLATILE":  score += 5

    return min(100, score)

def _build_reasoning(tf_4h: dict, tf_1h: dict, regime: dict, score: int, tf_15m: dict | None = None) -> str:
    """Build human-readable reasoning string from indicators."""
    points = []
    tf_fast = tf_15m or tf_1h

    # Regime
    reg = regime.get("regime", "UNKNOWN")
    if reg == "TRENDING":
        points.append(f"Market TRENDING (ADX {tf_fast.get('adx',{}).get('adx','?')})")
    elif reg == "RANGING":
        points.append("Market RANGING — mean reversion setup")
    elif reg == "VOLATILE":
        points.append("⚠️ Volatilitas tinggi — ukuran posisi dikurangi")

    # 4H trend
    trend = tf_4h.get("ema_trend", "?")
    points.append(f"Scalp bias 15m/1H: {tf_fast.get('ema_trend','?')}/{tf_1h.get('ema_trend','?')}")
    points.append(f"Backdrop 4H: {trend}")

    # 1H signals
    rsi_1h = tf_fast.get("rsi", 50)
    if rsi_1h < 35:
        points.append(f"RSI 15m oversold ({rsi_1h})")
    elif rsi_1h > 70:
        points.append(f"RSI 15m overbought ({rsi_1h})")

    if tf_fast.get("stoch", {}).get("oversold"):
        points.append("Stoch 15m oversold")
    if tf_fast.get("macd", {}).get("crossover"):
        points.append("MACD 15m bullish crossover")

    vol = tf_fast.get("volume_ratio", 1)
    if vol >= 2:
        points.append(f"Volume {vol}x MA7")

    # Volume divergence warning
    vdiv = tf_fast.get("volume_divergence", {})
    if vdiv.get("bearish"):
        points.append("⚠️ Vol divergence: harga naik tapi volume turun")
    elif vdiv.get("bullish"):
        points.append("💡 Vol divergence: harga turun tapi tidak panik")

    sr = tf_fast.get("support_resistance", {})
    if sr.get("near_support"):
        points.append(f"Dekat support Rp {sr.get('support'):,.0f}")
    if sr.get("near_resistance"):
        points.append(f"⚠️ Dekat resistance Rp {sr.get('resistance'):,.0f}")

    # Candlestick patterns (v2.3)
    candle_1h = tf_fast.get("candlestick", {})
    candle_4h = tf_4h.get("candlestick", {})
    candle_names = candle_1h.get("pattern_names", []) + candle_4h.get("pattern_names", [])
    if candle_names:
        points.append(f"Candle: {', '.join(candle_names[:3])}")

    points.append(f"Score: {score}/100 (conf {score/100:.0%})")
    return " | ".join(points)

# ═══════════════════════════════════════════════════════════
# SECTION 5 — VIRAL COIN DETECTION (unchanged logic, enhanced)
# ═══════════════════════════════════════════════════════════

VIRAL_CRITERIA = {
    "min_vol_ratio":      2.0,
    "max_age_days":       7,
    "min_liquidity_usd":  5000,
}

def detect_viral_coins(trending_dex: list, trending_cg: list, prices_snap: dict) -> list:
    viral = []

    for coin in trending_cg[:7]:
        sym   = coin["symbol"]
        pdata = prices_snap.get(sym, {})
        if not pdata:
            continue
        chg = pdata.get("idr_24h_change", 0)
        vol = pdata.get("volume_24h_usd", 0)
        if chg > 15 or vol > 50_000_000:
            viral.append({
                "symbol":       sym,
                "source":       "Binance Top Gainers",
                "price_change": chg,
                "volume_usd":   vol,
                "social_score": 0,  # Social sentiment removed (LunarCrush was paid)
                "risk_level":   "MEDIUM",
                "rug_risk":     False,
                "viral_score":  _calc_viral_score(chg, 1.5, False, 0),
                "is_established": True,
            })

    for token in trending_dex[:10]:
        sym  = token.get("symbol","?")
        pairs = get_dex_pair(sym)
        if not pairs:
            continue
        best  = max(pairs, key=lambda x: x.get("liquidity",0))
        liq   = best.get("liquidity", 0)
        chg   = best.get("change_24h", 0)
        vol   = best.get("volume_24h", 0)
        fdv   = best.get("fdv", 0)
        if liq < VIRAL_CRITERIA["min_liquidity_usd"]:
            continue
        created  = best.get("created_at", 0)
        age_days = (datetime.now(timezone.utc).timestamp() - created/1000) / 86400 if created else 999
        rug_risk = _estimate_rug_risk(liq, fdv, age_days)
        if chg > 20 or vol > 10000:
            viral.append({
                "symbol":       sym,
                "source":       f"DEX ({token.get('chain','?')})",
                "price_change": chg,
                "volume_usd":   vol,
                "liquidity":    liq,
                "fdv":          fdv,
                "age_days":     round(age_days, 1),
                "risk_level":   "HIGH" if rug_risk else "MEDIUM",
                "rug_risk":     rug_risk,
                "viral_score":  _calc_viral_score(chg, vol/10000, rug_risk, 0),
                "is_established": False,
            })

    viral.sort(key=lambda x: x["viral_score"], reverse=True)
    return viral[:10]

def _calc_viral_score(chg, vol_ratio, rug_risk, social_score) -> int:
    score = min(40, max(0, int(chg / 2)))
    score += min(25, int(vol_ratio * 8))
    score += min(20, int(social_score / 5))
    if rug_risk:
        score -= 20
    return max(0, min(100, score))

def _estimate_rug_risk(liquidity, fdv, age_days) -> bool:
    if liquidity <= 0 or fdv <= 0:
        return True
    liq_ratio = liquidity / fdv
    if liq_ratio < 0.01 and age_days < 2:
        return True
    if liq_ratio < 0.005:
        return True
    return False

# ═══════════════════════════════════════════════════════════
# SECTION 5.5 — MARKET INTELLIGENCE SCORING
# Delegates to aria_intelligence.py when available, falls back
# to legacy inline logic if import failed.
# ═══════════════════════════════════════════════════════════

def _apply_market_intelligence_bonus(signal: dict, snap: dict) -> dict:
    """
    Apply scoring bonuses/penalties from market intelligence.
    Delegates to aria_intelligence.apply_intelligence_to_signal() when available,
    falls back to legacy inline logic if not.

    Return shape is always: signal dict with mi_bonus, mi_notes added.
    """
    # ── New MI engine (preferred) ──────────────────────
    if _MI_AVAILABLE:
        try:
            result = apply_intelligence_to_signal(signal, snap)
            # Re-classify signal after MI adjustment
            if result.get("mi_bonus", 0) != 0:
                result["signal"] = classify_signal(result["score"], result.get("rsi", 50))
                result["probability"] = result["score"] / 100.0
            return result
        except Exception:
            pass  # Fall through to legacy logic

    # ── Legacy fallback ────────────────────────────────
    sym       = signal["symbol"]
    bonus     = 0
    notes     = []
    is_buy    = signal["signal"] == "BUY"

    # Funding rate
    funding = snap.get("funding_rates", {}).get(sym, {})
    if funding:
        sentiment = funding.get("sentiment", "NEUTRAL")
        if sentiment == "BEARISH" and is_buy:
            bonus -= 5
            notes.append(f"Funding +{funding['rate_pct']:.3f}% (longs crowded)")
        elif sentiment == "BULLISH" and is_buy:
            bonus += 5
            notes.append(f"Funding {funding['rate_pct']:.3f}% (short squeeze)")

    # ── Order book depth ─────────────────────────────
    ob = snap.get("order_book", {}).get(sym, {})
    if ob and ob.get("imbalance_ratio", 1.0) != 1.0:
        ratio = ob["imbalance_ratio"]
        if ratio > 2.0 and is_buy:
            bonus += 5
            notes.append(f"OB bid 2x+ ask ({ratio:.1f}x)")
        elif ratio > 1.3 and is_buy:
            bonus += 3
        elif ratio < 0.5 and is_buy:
            bonus -= 5
            notes.append(f"OB ask dominant ({ratio:.1f}x)")
        elif ratio < 0.75 and is_buy:
            bonus -= 3

        # Wall bonus
        if ob.get("buy_wall") and is_buy:
            bonus += 3
            notes.append("Buy wall detected")
        if ob.get("sell_wall") and is_buy:
            bonus -= 3
            notes.append("Sell wall \u26a0\ufe0f")

    # ── Whale flow ───────────────────────────────────
    whale = snap.get("whale_flow", {}).get(sym, {})
    if whale and whale.get("available"):
        flow = whale.get("net_flow", "NEUTRAL")
        if flow == "INFLOW" and is_buy:
            bonus -= 3
            notes.append(f"Whale inflow (sell pressure)")
        elif flow == "OUTFLOW" and is_buy:
            bonus += 3
            notes.append(f"Whale outflow (accumulation)")

    # Apply bonus
    if bonus != 0:
        signal["score"] = max(0, min(100, signal["score"] + bonus))
        signal["mi_bonus"]  = bonus
        signal["mi_notes"]  = notes
        # Update signal classification based on new score
        signal["signal"]    = classify_signal(signal["score"], signal.get("rsi", 50))
        signal["probability"] = signal["score"] / 100.0
        # Append to reasoning (safe access)
        if notes:
            signal["reasoning"] = signal.get("reasoning", "") + " | MI: " + ", ".join(notes)
    else:
        signal["mi_bonus"] = 0
        signal["mi_notes"] = []

    return signal

# ═══════════════════════════════════════════════════════════
# SECTION 6 — FULL SCAN
# ═══════════════════════════════════════════════════════════

_CORE_COINS = [c.strip().upper() for c in os.getenv("SCAN_CORE_COINS", "BTC,ETH,SOL,BNB,XRP,DOGE,SHIB,AVAX").split(",") if c.strip()]

def run_signal_scan(prices_snap: dict, trending_dex: list, trending_cg: list,
                    market_snap: dict = None, coins_to_scan: list = None) -> dict:
    """Run full MTF signal scan for all coins with market intelligence.

    Args:
        coins_to_scan: Optional list of coin symbols. If None, uses discover_top_coins()
                       from market_snap summaries, falling back to core coins.
    """
    # Dynamic coin discovery
    if coins_to_scan is None:
        if market_snap and market_snap.get("indodax_summaries"):
            from aria_market import discover_top_coins
            coins_to_scan = discover_top_coins(market_snap["indodax_summaries"])
        else:
            coins_to_scan = list(_CORE_COINS)

    n_core = len([c for c in coins_to_scan if c in set(_CORE_COINS)])
    n_dynamic = len(coins_to_scan) - n_core
    print(f"  [SIGNALS] Scanning {len(coins_to_scan)} coins ({n_core} core + {n_dynamic} dynamic)...")
    signals = []
    for sym in coins_to_scan:
        try:
            a = analyse_coin_mtf(sym, prices_snap)
            if a:
                # Apply market intelligence scoring if snap available
                if market_snap:
                    a = _apply_market_intelligence_bonus(a, market_snap)
                signals.append(a)
                mtf = "\u2705" if a.get("mtf_confirmed") else "\u2014"
                mi  = f" MI:{a.get('mi_bonus',0):+d}" if a.get('mi_bonus', 0) != 0 else ""
                ss  = f" SELL:{a.get('sell_score',0)}" if a.get('sell_score', 0) >= 30 else ""
                bias_1m = a.get("trend_1m", a.get("tf_1m", {}).get("ema_trend", "?"))
                bias_5m = a.get("trend_5m", a.get("tf_5m", {}).get("ema_trend", "?"))
                bias_15m = a.get("trend_15m", a.get("tf_15m", {}).get("ema_trend", "?"))
                bias_1h = a.get("trend_1h", a.get("tf_1h", {}).get("ema_trend", "?"))
                print(f"    {sym:6} | {a.get('regime',{}).get('regime','?'):10} | {a.get('signal','?'):5} "
                      f"| Score:{a.get('score',0):3}{mi}{ss} | P={a.get('probability',0):.0%} "
                      f"| Bias:{str(bias_1m):7}/{str(bias_5m):7}/{str(bias_15m):7}/{str(bias_1h):7} | 4H:{a.get('trend_4h','?'):7} | MTF:{mtf} | RSI:{a.get('rsi',50)}")
        except Exception as e:
            import traceback
            print(f"    {sym:6} | ❌ ERROR: {e}")
            print(f"           {traceback.format_exc()}")

    print("  [SIGNALS] Scanning viral coins...")
    viral = detect_viral_coins(trending_dex, trending_cg, prices_snap)

    buy_signals  = [s for s in signals if s.get("signal") == "BUY" and s.get("mtf_confirmed")]
    sell_signals = [s for s in signals if s.get("signal") == "SELL"]
    ranging      = [s for s in signals if s.get("regime", {}).get("regime") == "RANGING"]
    volatile     = [s for s in signals if s.get("regime", {}).get("regime") == "VOLATILE"]

    core_set = set(_CORE_COINS)
    summary = {
        "total_scanned":  len(signals),
        "coins_core":     n_core,
        "coins_dynamic":  n_dynamic,
        "coins_list":     coins_to_scan,
        "buy_confirmed":  len(buy_signals),
        "buy_signals":    len([s for s in signals if s["signal"] == "BUY"]),
        "sell_signals":   len(sell_signals),
        "viral_found":    len(viral),
        "ranging_coins":  len(ranging),
        "volatile_coins": len(volatile),
        "top_buy":        buy_signals[0]["symbol"] if buy_signals else None,
        "timestamp":      datetime.now(timezone.utc).isoformat(),
    }

    return {"signals": signals, "viral": viral, "summary": summary}

if __name__ == "__main__":
    import json
    from aria_market import get_prices, get_trending, get_dex_trending, get_full_market_snapshot
    print("Fetching market data (Binance + Indodax)...")
    snap         = get_full_market_snapshot()
    prices       = snap["prices"]
    trending_cg  = snap["trending_cg"]
    trending_dex = snap["trending_dex"]
    result       = run_signal_scan(prices, trending_dex, trending_cg, market_snap=snap)
    print("\n── Summary ──")
    print(json.dumps(result["summary"], indent=2, default=str))
