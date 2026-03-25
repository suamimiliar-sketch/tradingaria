# ═══════════════════════════════════════════════════════════
# ARIA — Risk Management Engine v2.0
# P2 Enhanced: Real ATR, Trailing Stop, Van Tharp sizing,
#              Total exposure limit, Volatility kill switch
# ═══════════════════════════════════════════════════════════
import os
import math
import sqlite3
import logging
import pandas as pd
from datetime import datetime, timezone
from dotenv import load_dotenv

load_dotenv()
DB_PATH = os.getenv("DB_PATH", "aria.db")
SCALPING_MODE_ACTIVE = os.getenv("SCALPING_MODE", "false").lower() == "true"

# ═══════════════════════════════════════════════════════════
# RISK PROFILE PRESETS
# Conservative / Normal / Aggressive
# Selected via .env RISK_PROFILE=conservative|normal|aggressive
# These override individual .env settings for the corresponding params.
# ═══════════════════════════════════════════════════════════

RISK_PROFILES = {
    "conservative": {
        "risk_pct":         1.0,    # % equity risked per trade
        "max_position_pct": 6.0,    # Max single position size
        "cash_buffer_pct":  50.0,   # Keep 50% safe in cash
        "daily_loss_limit": 3.0,    # Pause if lose 3% in a day
        "weekly_loss_limit":6.0,
        "max_open_positions":2,
        "min_confidence":   65,     # Stricter signal threshold
        "min_probability":  0.60,
    },
    "normal": {
        "risk_pct":         1.5,
        "max_position_pct": 10.0,
        "cash_buffer_pct":  40.0,
        "daily_loss_limit": 5.0,
        "weekly_loss_limit":10.0,
        "max_open_positions":3,
        "min_confidence":   60,
        "min_probability":  0.55,
    },
    "aggressive": {
        "risk_pct":         2.5,
        "max_position_pct": 15.0,
        "cash_buffer_pct":  25.0,
        "daily_loss_limit": 8.0,
        "weekly_loss_limit":15.0,
        "max_open_positions":5,
        "min_confidence":   55,
        "min_probability":  0.50,
    },
    "micro": {
        "risk_pct":         6.0,
        "max_position_pct": 25.0,
        "cash_buffer_pct":  15.0,
        "daily_loss_limit": 10.0,
        "weekly_loss_limit":20.0,
        "max_open_positions":6,
        "min_confidence":   50,
        "min_probability":  0.45,
    },
}

def _apply_risk_profile() -> dict:
    """
    Load risk params. Priority:
      1. RISK_PROFILE preset name from .env.
      2. Individual .env overrides.
      3. Built-in defaults (normal profile).
    Returns the resolved config dict.
    """
    profile_name = os.getenv("RISK_PROFILE", "normal").lower()
    base = RISK_PROFILES.get(profile_name, RISK_PROFILES["normal"]).copy()

    # Individual .env keys override profile values
    env_overrides = {
        "risk_pct":            os.getenv("RISK_PCT_PER_TRADE"),
        "max_position_pct":    os.getenv("MAX_POSITION_SIZE_PCT"),
        "cash_buffer_pct":     os.getenv("CASH_BUFFER_PCT"),
        "daily_loss_limit":    os.getenv("DAILY_LOSS_LIMIT_PCT"),
        "weekly_loss_limit":   os.getenv("WEEKLY_LOSS_LIMIT_PCT"),
        "max_open_positions":  os.getenv("MAX_OPEN_POSITIONS"),
        "min_confidence":      os.getenv("MIN_CONFIDENCE_SCORE"),
        "min_probability":     os.getenv("MIN_PROBABILITY"),
    }
    for k, v in env_overrides.items():
        if v is not None:
            base[k] = float(v) if k not in ("max_open_positions",) else int(v)

    return {
        "profile":            profile_name,
        "risk_pct":           base["risk_pct"] / 100,
        "max_position_pct":   base["max_position_pct"] / 100,
        "cash_buffer_pct":    base["cash_buffer_pct"] / 100,
        "daily_loss_limit":   base["daily_loss_limit"] / 100,
        "weekly_loss_limit":  base["weekly_loss_limit"] / 100,
        "max_open_positions": base["max_open_positions"],
        "min_confidence":     int(base["min_confidence"]),
        "min_probability":    float(base["min_probability"]),
    }

# Load profile once at module level
_cfg = _apply_risk_profile()
print(f"  [RISK] Profile: {_cfg['profile'].upper()} | "
      f"Risk%: {_cfg['risk_pct']*100:.1f} | "
      f"MaxPos%: {_cfg['max_position_pct']*100:.0f} | "
      f"MaxPos#: {_cfg['max_open_positions']}")

# ── Config from .env (resolved through profile) ──────────────
RISK_PCT_PER_TRADE  = _cfg["risk_pct"]
MAX_POSITION_PCT    = _cfg["max_position_pct"]
STOP_LOSS_PCT       = float(os.getenv("STOP_LOSS_PCT",         "20")) / 100
TAKE_PROFIT_1_PCT   = float(os.getenv("TAKE_PROFIT_1_PCT",     "30")) / 100
TAKE_PROFIT_2_PCT   = float(os.getenv("TAKE_PROFIT_2_PCT",     "50")) / 100
TAKE_PROFIT_3_PCT   = float(os.getenv("TAKE_PROFIT_3_PCT",    "100")) / 100
CASH_BUFFER_PCT     = _cfg["cash_buffer_pct"]
DAILY_LOSS_LIMIT    = _cfg["daily_loss_limit"]
WEEKLY_LOSS_LIMIT   = _cfg["weekly_loss_limit"]
MAX_OPEN_POSITIONS  = _cfg["max_open_positions"]
MAX_TOTAL_EXPOSURE  = float(os.getenv("MAX_TOTAL_EXPOSURE_PCT", "80")) / 100  # v2.5b: 30→80 for small capital
MIN_CONFIDENCE      = _cfg["min_confidence"]
MIN_PROBABILITY     = _cfg["min_probability"]
HARD_DAILY_LOSS_IDR = float(os.getenv("HARD_DAILY_LOSS_IDR", "0"))
REGIME_MAX_PCT_TRENDING = float(
    os.getenv("REGIME_MAX_PCT_TRENDING", "18" if SCALPING_MODE_ACTIVE else "12")
) / 100
REGIME_MAX_PCT_TRANSITION = float(
    os.getenv("REGIME_MAX_PCT_TRANSITION", "12" if SCALPING_MODE_ACTIVE else "8")
) / 100
REGIME_MAX_PCT_RANGING = float(
    os.getenv("REGIME_MAX_PCT_RANGING", "8" if SCALPING_MODE_ACTIVE else "6")
) / 100
REGIME_MAX_PCT_VOLATILE = float(
    os.getenv("REGIME_MAX_PCT_VOLATILE", "12" if SCALPING_MODE_ACTIVE else "0")
) / 100
ATR_SL_MULTIPLIER   = float(os.getenv("ATR_SL_MULTIPLIER",     "2.0"))
ATR_TRAIL_MULT      = float(os.getenv("ATR_TRAILING_MULT",      "1.5"))
MTF_OVERRIDE_MIN_SCORE = int(os.getenv("MTF_OVERRIDE_MIN_SCORE", "45"))
MTF_OVERRIDE_BUFFER = int(os.getenv("MTF_OVERRIDE_BUFFER", "5"))


def reload_runtime_risk_config() -> dict:
    """Refresh runtime thresholds after in-process env changes."""
    global _cfg
    global RISK_PCT_PER_TRADE, MAX_POSITION_PCT, CASH_BUFFER_PCT
    global DAILY_LOSS_LIMIT, WEEKLY_LOSS_LIMIT, MAX_OPEN_POSITIONS
    global MIN_CONFIDENCE, MIN_PROBABILITY
    _cfg = _apply_risk_profile()
    RISK_PCT_PER_TRADE = _cfg["risk_pct"]
    MAX_POSITION_PCT = _cfg["max_position_pct"]
    CASH_BUFFER_PCT = _cfg["cash_buffer_pct"]
    DAILY_LOSS_LIMIT = _cfg["daily_loss_limit"]
    WEEKLY_LOSS_LIMIT = _cfg["weekly_loss_limit"]
    MAX_OPEN_POSITIONS = _cfg["max_open_positions"]
    MIN_CONFIDENCE = _cfg["min_confidence"]
    MIN_PROBABILITY = _cfg["min_probability"]
    return get_risk_profile_summary()


def get_mtf_override_score() -> int:
    """
    Entry without MTF confirmation must still clear a stronger-than-normal score.
    This keeps the gate adaptive instead of hard-coded to 70.
    """
    return max(MTF_OVERRIDE_MIN_SCORE, MIN_CONFIDENCE + MTF_OVERRIDE_BUFFER)

# ── Profit Lock & Smart Exit Config ──────────────────────────
# Profit lock: tighten trail when unrealized profit exceeds threshold
PROFIT_LOCK_IDR       = float(os.getenv("PROFIT_LOCK_IDR",       "15000"))   # Lock when profit > 15K IDR
PROFIT_LOCK_KEEP_PCT  = float(os.getenv("PROFIT_LOCK_KEEP_PCT",  "50")) / 100  # Keep 50% of peak profit
PROFIT_LOCK_PCT       = float(os.getenv("PROFIT_LOCK_PCT",       "7")) / 100   # Also lock at 7% gain
PROFIT_LOCK_PCT_VOLATILE = float(os.getenv("PROFIT_LOCK_PCT_VOLATILE", "10")) / 100
TRAIL_ACTIVATION_PCT = float(os.getenv("TRAIL_ACTIVATION_PCT", "2.2")) / 100
TRAIL_ACTIVATION_PCT_VOLATILE = float(os.getenv("TRAIL_ACTIVATION_PCT_VOLATILE", "4.5")) / 100
TRAIL_VOLATILE_ATR_PCT = float(os.getenv("TRAIL_VOLATILE_ATR_PCT", "4.0"))
TRAIL_BREAKEVEN_ARM_PCT = float(os.getenv("TRAIL_BREAKEVEN_ARM_PCT", "1.4")) / 100
TRAIL_BREAKEVEN_ARM_PCT_VOLATILE = float(os.getenv("TRAIL_BREAKEVEN_ARM_PCT_VOLATILE", "2.2")) / 100
TRAIL_BREAKEVEN_BUFFER_BPS = float(os.getenv("TRAIL_BREAKEVEN_BUFFER_BPS", "55"))
TRAIL_BREAKEVEN_BUFFER_BPS_VOLATILE = float(os.getenv("TRAIL_BREAKEVEN_BUFFER_BPS_VOLATILE", "75"))
TRAIL_HARD_BREAK_PCT = float(os.getenv("TRAIL_HARD_BREAK_PCT", "1.1")) / 100
TRAIL_HARD_BREAK_PCT_VOLATILE = float(os.getenv("TRAIL_HARD_BREAK_PCT_VOLATILE", "1.8")) / 100
# Volatile coin wider trail to avoid scalp whipsaw
ATR_TRAIL_MULT_VOLATILE = float(os.getenv("ATR_TRAILING_MULT_VOLATILE", "2.2"))
VOLATILE_COINS = set(c.strip().upper() for c in os.getenv(
    "VOLATILE_COINS", "SHIB,DOGE,PEPE,BONK,WIF,JELLYJELLY,HUMA,SIGN,STRM,MEME,FLOKI,NEIRO"
).split(",") if c.strip())
# TP1 partial sell
TP1_PARTIAL_SELL_PCT  = float(os.getenv("TP1_PARTIAL_SELL_PCT",  "50")) / 100   # Sell 50% at TP1

# Historical win rate from DB (updated by aria_learning.py)
_HIST_WIN_RATE   = 0.60
_HIST_RISK_REWARD = 1.50

def _load_win_rate_from_db() -> float:
    """Load actual win rate from last 30 days of trades."""
    try:
        conn = sqlite3.connect(DB_PATH)
        cur  = conn.cursor()
        cur.execute("""
            SELECT COUNT(*), SUM(CASE WHEN outcome='WIN' THEN 1 ELSE 0 END)
            FROM decisions WHERE action='TAKEN' AND outcome IS NOT NULL
            AND timestamp >= datetime('now', '-30 days')
        """)
        row = cur.fetchone()
        conn.close()
        total, wins = row
        if total and total >= 10:
            return wins / total
    except Exception as e:
        from aria_monitor import error_log_to_db
        error_log_to_db('aria_risk', '_calc_db_win_rate', e)
    return _HIST_WIN_RATE

# ═══════════════════════════════════════════════════════════
# POSITION SIZING
# ═══════════════════════════════════════════════════════════

def van_tharp_position_size(
    equity:       float,
    entry_price:  float,
    stop_loss:    float,
    risk_pct:     float = None,
) -> dict:
    """
    Van Tharp fixed-% risk position sizing.
    risk_amount = risk_% × equity
    position_size = risk_amount / (entry - stop_loss)

    As equity shrinks, position size automatically shrinks → reduces risk of ruin.
    """
    rp            = risk_pct or RISK_PCT_PER_TRADE
    risk_amount   = equity * rp
    sl_distance   = abs(entry_price - stop_loss)
    if sl_distance <= 0:
        return {"qty": 0, "idr_value": 0, "method": "van_tharp", "error": "SL = entry"}

    qty       = risk_amount / sl_distance
    idr_value = qty * entry_price
    pct_of_eq = idr_value / equity * 100

    return {
        "method":       "van_tharp",
        "risk_pct":     round(rp * 100, 2),
        "risk_amount":  round(risk_amount, 0),
        "sl_distance":  round(sl_distance, 2),
        "qty":          round(qty, 8),
        "idr_value":    round(idr_value, 0),
        "pct_of_equity":round(pct_of_eq, 2),
    }

def kelly_position_size(
    total_capital:  float,
    win_rate:       float = None,
    risk_reward:    float = None,
    confidence:     int   = 60,
) -> dict:
    """Half-Kelly Criterion sizing scaled by signal confidence."""
    p = win_rate   or _load_win_rate_from_db()
    b = risk_reward or _HIST_RISK_REWARD
    q = 1 - p

    kelly_f  = max(0, (p * b - q) / b)
    half_k   = kelly_f / 2

    conf_factor = max(0.4, (confidence - MIN_CONFIDENCE) / max(1, 100 - MIN_CONFIDENCE))
    final_f     = min(half_k * conf_factor, MAX_POSITION_PCT)

    deployable   = total_capital * (1 - CASH_BUFFER_PCT)
    position_idr = deployable * final_f

    return {
        "method":          "kelly",
        "kelly_full":      round(kelly_f * 100, 2),
        "half_kelly":      round(half_k * 100, 2),
        "final_pct":       round(final_f * 100, 2),
        "position_idr":    round(position_idr, 0),
        "deployable_idr":  round(deployable, 0),
        "cash_reserve_idr":round(total_capital * CASH_BUFFER_PCT, 0),
    }

def combined_position_size(
    equity:       float,
    entry_price:  float,
    stop_loss:    float,
    confidence:   int,
) -> dict:
    """
    Use Van Tharp as primary, Kelly as secondary sanity check.
    Prefer the larger of the two, then enforce a hard portfolio cap.
    """
    vt  = van_tharp_position_size(equity, entry_price, stop_loss)
    kel = kelly_position_size(equity, confidence=confidence)

    # Use the larger position, then clip with hard cap below
    vt_idr  = vt.get("idr_value", 0)
    kel_idr = kel.get("position_idr", 0)

    if vt_idr <= 0:
        chosen = kel_idr
        method = "kelly_fallback"
    else:
        chosen = max(vt_idr, kel_idr)
        method = "van_tharp" if vt_idr >= kel_idr else "kelly"

    # Hard cap: never exceed MAX_POSITION_PCT of equity
    hard_cap = equity * MAX_POSITION_PCT
    chosen   = min(chosen, hard_cap)

    return {
        "method":        method,
        "position_idr":  round(chosen, 0),
        "pct_of_equity": round(chosen / equity * 100, 2),
        "vt_size":       vt_idr,
        "kelly_size":    kel_idr,
        "hard_cap":      round(hard_cap, 0),
    }

# ═══════════════════════════════════════════════════════════
# PORTFOLIO CORRELATION CHECK
# ═══════════════════════════════════════════════════════════

def check_portfolio_correlation(
    new_symbol:   str,
    held_symbols: list,
    prices_snap:  dict,
    threshold:    float = 0.80,
) -> dict:
    """
    Prevent correlated positions from piling up (e.g. BTC + ETH + SOL all drop together).

    Uses 7-day daily close price returns from price history embedded in prices_snap.
    prices_snap["prices"][sym]["history"] = list of {date, price} dicts (or list of prices).

    Returns:
        correlated  : bool   — True if correlation > threshold with any held coin
        max_corr    : float  — Highest correlation found
        with_symbol : str    — Which held coin is most correlated
        size_mult   : float  — 0.5 if correlated, 1.0 if safe
        reason      : str    — Human-readable explanation
    """
    SAFE = {"correlated": False, "max_corr": 0.0,
            "with_symbol": None, "size_mult": 1.0, "reason": "No correlation concern"}

    if not held_symbols:
        return SAFE

    # Extract price series helper
    def _get_returns(sym: str) -> list:
        try:
            data = prices_snap.get("prices", {}).get(sym.upper(), {})
            hist = data.get("history", [])
            if not hist:
                return []
            # History can be list of dicts {price:...} or list of [ts, price] or plain floats
            if isinstance(hist[0], dict):
                prices = [h["price"] for h in hist]
            elif isinstance(hist[0], (list, tuple)):
                prices = [h[1] for h in hist]
            else:
                prices = [float(h) for h in hist]
            # Daily returns
            returns = []
            for i in range(1, len(prices)):
                if prices[i-1] > 0:
                    returns.append((prices[i] - prices[i-1]) / prices[i-1])
            return returns
        except Exception:
            return []

    new_returns = _get_returns(new_symbol)
    if len(new_returns) < 4:
        # Not enough history — skip check, allow trade at full size
        return {**SAFE, "reason": "Insufficient price history for correlation check"}

    max_corr    = 0.0
    worst_sym   = None

    for sym in held_symbols:
        if sym.upper() == new_symbol.upper():
            continue
        held_returns = _get_returns(sym)
        n = min(len(new_returns), len(held_returns))
        if n < 4:
            continue
        # Pearson correlation (manual, no scipy needed)
        a = new_returns[-n:]
        b = held_returns[-n:]
        mean_a = sum(a) / n
        mean_b = sum(b) / n
        num    = sum((a[i] - mean_a) * (b[i] - mean_b) for i in range(n))
        den_a  = (sum((x - mean_a) ** 2 for x in a)) ** 0.5
        den_b  = (sum((x - mean_b) ** 2 for x in b)) ** 0.5
        if den_a == 0 or den_b == 0:
            corr = 0.0
        else:
            corr = num / (den_a * den_b)
        if corr > max_corr:
            max_corr  = corr
            worst_sym = sym

    if max_corr >= threshold:
        return {
            "correlated":  True,
            "max_corr":    round(max_corr, 3),
            "with_symbol": worst_sym,
            "size_mult":   0.50,
            "reason":      (f"Korelasi {new_symbol}↔{worst_sym} = {max_corr:.1%} "
                            f"(>{threshold:.0%}) → size ×0.5"),
        }

    return {
        "correlated":  False,
        "max_corr":    round(max_corr, 3),
        "with_symbol": worst_sym,
        "size_mult":   1.0,
        "reason":      f"Korelasi max {max_corr:.1%} dengan {worst_sym} — aman",
    }

# ═══════════════════════════════════════════════════════════
# STOP LOSS & TAKE PROFIT

# ═══════════════════════════════════════════════════════════

def atr_stop_loss(entry_price: float, atr: float, symbol: str = "") -> float:
    """
    ATR-based dynamic stop loss.
    SL = entry - (ATR_MULTIPLIER × ATR)
    Volatile coins use wider multiplier.
    """
    volatile = ["SHIB","DOGE","PEPE","BONK","WIF","FLOKI","SATS"]
    mult     = ATR_SL_MULTIPLIER * 1.5 if symbol.upper() in volatile else ATR_SL_MULTIPLIER
    sl       = entry_price - (atr * mult)
    # Ensure SL never exceeds STOP_LOSS_PCT hard cap
    min_sl   = entry_price * (1 - STOP_LOSS_PCT)
    return round(max(sl, min_sl), 2)

def get_stop_loss(entry_price: float, symbol: str = "",
                  atr: float = 0, df: pd.DataFrame = None) -> float:
    """
    Smart stop loss: ATR-based if OHLCV available, else fixed %.
    """
    if atr and atr > 0:
        return atr_stop_loss(entry_price, atr, symbol)

    # Try to compute ATR from df if provided
    if df is not None and not df.empty and len(df) >= 15:
        try:
            tr1 = df["high"] - df["low"]
            tr2 = (df["high"] - df["close"].shift()).abs()
            tr3 = (df["low"]  - df["close"].shift()).abs()
            tr  = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
            computed_atr = float(tr.rolling(14).mean().iloc[-1])
            return atr_stop_loss(entry_price, computed_atr, symbol)
        except Exception as e:
            from aria_monitor import error_log_to_db
            error_log_to_db('aria_risk', 'get_stop_loss_atr', e)

    # Fallback: fixed %
    volatile = ["SHIB","DOGE","PEPE","BONK","WIF"]
    sl_pct   = min(STOP_LOSS_PCT * 1.5, 0.30) if symbol.upper() in volatile else STOP_LOSS_PCT
    return round(entry_price * (1 - sl_pct), 2)

def get_take_profits(entry_price: float) -> dict:
    """Multi-tier take profit at 30% / 50% / 100%."""
    return {
        "tp1": round(entry_price * (1 + TAKE_PROFIT_1_PCT), 2),
        "tp2": round(entry_price * (1 + TAKE_PROFIT_2_PCT), 2),
        "tp3": round(entry_price * (1 + TAKE_PROFIT_3_PCT), 2),
    }

# ═══════════════════════════════════════════════════════════
# TRAILING STOP
# ═══════════════════════════════════════════════════════════

class TrailingStop:
    """
    ATR-based trailing stop with PROFIT LOCK and VOLATILE coin awareness.

    Features:
    1. Standard ATR trail: trail = peak - (ATR_TRAIL_MULT × ATR)
    2. Profit Lock: when profit > threshold, tighten trail to lock X% of peak profit
    3. Volatile coins: use tighter ATR multiplier (0.8× vs 1.5×)
    4. TP1 detection: flag when TP1 is hit for partial sell
    """
    def __init__(self, symbol: str, entry_price: float, atr: float):
        self.symbol        = symbol.upper()
        self.entry_price   = entry_price
        self.atr           = atr
        self.peak_price    = entry_price
        self.peak_profit_idr = 0.0      # Track peak unrealized profit in IDR
        self.triggered     = False
        self.profit_locked = False       # True once profit lock activates
        self.breakeven_armed = False     # True once move is strong enough to defend entry+costs
        self.tp1_hit       = False       # True once TP1 price reached
        self.tp1_sold      = False       # True once partial TP1 sell done
        self.qty_held      = 0.0         # Track qty for partial sells

        self.atr_pct       = ((atr / entry_price) * 100) if entry_price > 0 else 0.0
        self.is_volatile   = self.symbol in VOLATILE_COINS or self.atr_pct >= TRAIL_VOLATILE_ATR_PCT
        self.trail_mult    = ATR_TRAIL_MULT_VOLATILE if self.is_volatile else ATR_TRAIL_MULT
        self.trail_activation_pct = TRAIL_ACTIVATION_PCT_VOLATILE if self.is_volatile else TRAIL_ACTIVATION_PCT
        self.breakeven_arm_pct = TRAIL_BREAKEVEN_ARM_PCT_VOLATILE if self.is_volatile else TRAIL_BREAKEVEN_ARM_PCT
        self.breakeven_buffer_bps = TRAIL_BREAKEVEN_BUFFER_BPS_VOLATILE if self.is_volatile else TRAIL_BREAKEVEN_BUFFER_BPS
        self.hard_break_pct = TRAIL_HARD_BREAK_PCT_VOLATILE if self.is_volatile else TRAIL_HARD_BREAK_PCT
        self.trail_level   = entry_price - (self.trail_mult * atr)

        # Pre-calculate TP levels
        self.tp1_price     = entry_price * (1 + TAKE_PROFIT_1_PCT)

    def update(self, current_price: float, current_atr: float = None,
               qty: float = 0.0) -> dict:
        """
        Update trailing stop with new price. Call on each scan cycle.
        Returns {trail_level, triggered, should_sell, profit_pct,
                 profit_locked, tp1_hit, partial_sell_qty, sell_reason}
        """
        if current_atr:
            self.atr = current_atr
        if qty > 0:
            self.qty_held = qty

        pnl_pct = (current_price - self.entry_price) / self.entry_price * 100
        unrealized_idr = (current_price - self.entry_price) * self.qty_held if self.qty_held else 0

        sell_reason = ""
        partial_sell_qty = 0.0

        # ── Track peak price and peak profit ─────────────────
        if current_price > self.peak_price:
            self.peak_price = current_price
            if unrealized_idr > self.peak_profit_idr:
                self.peak_profit_idr = unrealized_idr

        # ── Standard ATR trail (moves up with price) ─────────
        new_trail = self.peak_price - (self.trail_mult * self.atr)

        # ── PROFIT LOCK: tighten trail when profit is significant ──
        peak_pnl_pct = (self.peak_price - self.entry_price) / self.entry_price * 100
        trail_active = peak_pnl_pct >= (self.trail_activation_pct * 100)
        if trail_active:
            self.trail_level = max(self.trail_level, new_trail)
        if peak_pnl_pct >= (self.breakeven_arm_pct * 100):
            self.breakeven_armed = True
        if self.breakeven_armed:
            breakeven_floor = self.entry_price * (1 + (self.breakeven_buffer_bps / 10000.0))
            self.trail_level = max(self.trail_level, breakeven_floor)
        lock_pct = PROFIT_LOCK_PCT_VOLATILE if self.is_volatile else PROFIT_LOCK_PCT
        should_lock = (
            self.peak_profit_idr >= PROFIT_LOCK_IDR or
            peak_pnl_pct >= (lock_pct * 100)
        )
        if should_lock and not self.profit_locked:
            self.profit_locked = True
            logging.getLogger("aria").info(
                f"  🔒 PROFIT LOCK activated for {self.symbol} | "
                f"Peak profit: Rp {self.peak_profit_idr:,.0f} ({peak_pnl_pct:+.1f}%)"
            )

        if self.profit_locked:
            # Lock trail at: entry + (peak_profit × KEEP_PCT)
            # This ensures we keep at least 50% of the peak profit
            locked_price = self.entry_price + (
                (self.peak_price - self.entry_price) * PROFIT_LOCK_KEEP_PCT
            )
            self.trail_level = max(self.trail_level, locked_price)

        # ── TP1 detection (for partial sell) ──────────────────
        if current_price >= self.tp1_price and not self.tp1_hit:
            self.tp1_hit = True
            if not self.tp1_sold and self.qty_held > 0:
                partial_sell_qty = self.qty_held * TP1_PARTIAL_SELL_PCT
                logging.getLogger("aria").info(
                    f"  🎯 TP1 HIT {self.symbol} @ Rp {current_price:,.0f} | "
                    f"Partial sell: {partial_sell_qty:.6f} ({TP1_PARTIAL_SELL_PCT*100:.0f}%)"
                )

        # ── Check trail trigger ──────────────────────────────
        if current_price <= self.trail_level:
            hard_break = pnl_pct <= -(self.hard_break_pct * 100)
            if self.breakeven_armed and pnl_pct < 0 and not hard_break:
                sell_reason = "Breakeven defense active — waiting for hard break"
            else:
                self.triggered = True
                if self.profit_locked:
                    sell_reason = f"Profit-locked trail hit (locked {PROFIT_LOCK_KEEP_PCT*100:.0f}% of peak)"
                elif self.breakeven_armed and pnl_pct < 0:
                    sell_reason = f"Breakeven defense failed (hard break {self.hard_break_pct*100:.1f}%)"
                elif self.is_volatile:
                    sell_reason = f"Volatile coin tight trail hit (×{self.trail_mult})"
                else:
                    sell_reason = "Standard ATR trail hit"

        return {
            "trail_level":      round(self.trail_level, 2),
            "peak_price":       round(self.peak_price, 2),
            "triggered":        self.triggered,
            "should_sell":      self.triggered,
            "pnl_pct":          round(pnl_pct, 2),
            "in_profit":        pnl_pct > 0,
            "profit_locked":    self.profit_locked,
            "breakeven_armed":  self.breakeven_armed,
            "peak_profit_idr":  round(self.peak_profit_idr, 0),
            "tp1_hit":          self.tp1_hit,
            "tp1_sold":         self.tp1_sold,
            "partial_sell_qty": partial_sell_qty,
            "sell_reason":      sell_reason,
            "is_volatile":      self.is_volatile,
            "trail_active":     trail_active,
            "trail_mult":       self.trail_mult,
        }

# Active trailing stops (symbol → TrailingStop instance)
_trailing_stops: dict[str, TrailingStop] = {}
_trail_db_path = os.getenv("DB_PATH", "aria.db")

def _init_trailing_db():
    """Create trailing_stops table if not exists & load persisted stops."""
    try:
        conn = sqlite3.connect(_trail_db_path)
        cur  = conn.cursor()
        cur.execute("""CREATE TABLE IF NOT EXISTS trailing_stops (
            symbol TEXT PRIMARY KEY,
            entry_price REAL,
            atr REAL,
            trail_level REAL,
            peak_price REAL,
            created_at TEXT DEFAULT (datetime('now'))
        )""")
        conn.commit()
        # Load persisted stops into memory
        cur.execute("SELECT symbol, entry_price, atr, trail_level, peak_price FROM trailing_stops")
        for row in cur.fetchall():
            sym, entry, atr_val, trail, peak = row
            ts = TrailingStop(sym, entry, atr_val)
            ts.trail_level = trail
            ts.peak_price  = peak
            _trailing_stops[sym.upper()] = ts
        loaded = len(_trailing_stops)
        if loaded:
            logging.getLogger("aria").info(f"  Loaded {loaded} trailing stops from DB")
        conn.close()
    except Exception as e:
        logging.getLogger("aria").warning(f"  Trailing DB init error: {e}")

def _save_trail_to_db(symbol: str, ts: TrailingStop):
    """Persist a trailing stop to DB (upsert)."""
    try:
        conn = sqlite3.connect(_trail_db_path)
        conn.execute(
            "INSERT OR REPLACE INTO trailing_stops (symbol, entry_price, atr, trail_level, peak_price) "
            "VALUES (?, ?, ?, ?, ?)",
            (symbol.upper(), ts.entry_price, ts.atr, ts.trail_level, ts.peak_price)
        )
        conn.commit()
        conn.close()
    except Exception as e:
        logging.getLogger("aria").debug(f"  Trail DB save error: {e}")

def _remove_trail_from_db(symbol: str):
    """Remove a trailing stop from DB."""
    try:
        conn = sqlite3.connect(_trail_db_path)
        conn.execute("DELETE FROM trailing_stops WHERE symbol = ?", (symbol.upper(),))
        conn.commit()
        conn.close()
    except Exception as e:
        logging.getLogger("aria").debug(f"  Trail DB remove error: {e}")

# Initialize on module load — loads persisted stops
_init_trailing_db()

def set_trailing_stop(symbol: str, entry_price: float, atr: float, qty: float = 0.0):
    ts = TrailingStop(symbol, entry_price, atr)
    ts.qty_held = qty
    _trailing_stops[symbol.upper()] = ts
    _save_trail_to_db(symbol, ts)

def check_trailing_stop(symbol: str, current_price: float, current_atr: float = None,
                        qty: float = 0.0) -> dict:
    ts = _trailing_stops.get(symbol.upper())
    if not ts:
        return {"exists": False}
    result = ts.update(current_price, current_atr, qty=qty)
    result["exists"] = True
    # Persist updated trail_level / peak_price
    _save_trail_to_db(symbol, ts)
    return result

def mark_tp1_sold(symbol: str):
    """Mark that TP1 partial sell has been executed."""
    ts = _trailing_stops.get(symbol.upper())
    if ts:
        ts.tp1_sold = True
        ts.qty_held = ts.qty_held * (1 - TP1_PARTIAL_SELL_PCT) if ts.qty_held else 0
        _save_trail_to_db(symbol, ts)

def remove_trailing_stop(symbol: str):
    _trailing_stops.pop(symbol.upper(), None)
    _remove_trail_from_db(symbol)

# ═══════════════════════════════════════════════════════════
# CIRCUIT BREAKER & KILL SWITCHES
# ═══════════════════════════════════════════════════════════

class CircuitBreaker:
    """
    Multi-level circuit breaker:
    L1: Daily loss > DAILY_LOSS_LIMIT → pause until midnight
    L2: Weekly loss > WEEKLY_LOSS_LIMIT → go to conservative mode
    L3: Volatility spike (ATR > 80th pct × 2) → reduce size by 50%
    L4: Total open exposure > MAX_TOTAL_EXPOSURE → no new positions
    """
    def __init__(self):
        self.daily_pnl      = 0.0
        self.weekly_pnl     = 0.0
        self.trade_count    = 0
        self.l1_triggered   = False  # Daily loss
        self.l2_triggered   = False  # Weekly loss
        self.l3_volatile    = False  # Volatility spike
        self.l4_exposure    = False  # Over-exposed
        self.mode           = "NORMAL"   # NORMAL / CONSERVATIVE / PAUSED
        self.trigger_reason = ""
        self.reset_date     = datetime.now().date()
        self.total_exposure = 0.0    # Updated externally by aria_agent

    def update_pnl(self, pnl_idr: float, equity: float):
        today = datetime.now().date()
        if today != self.reset_date:
            self._daily_reset(today)
        self.daily_pnl  += pnl_idr
        self.weekly_pnl += pnl_idr
        self.trade_count += 1
        self._evaluate(equity)

    def update_volatility(self, volatile_count: int):
        """Call from aria_agent with count of volatile coins.
        v2.5b: Raised from 5 to 8 — in bear markets most coins are
        volatile, 5 triggers too easily and blocks all trading."""
        self.l3_volatile = volatile_count >= 8  # was 5, still too aggressive
        self._update_mode()

    def update_exposure(self, exposure_pct: float, equity: float):
        """exposure_pct = total open position value / equity."""
        self.total_exposure = exposure_pct
        self.l4_exposure    = exposure_pct > MAX_TOTAL_EXPOSURE
        self._update_mode()

    def _evaluate(self, equity: float):
        if equity > 0:
            if self.daily_pnl  / equity <= -DAILY_LOSS_LIMIT:
                self.l1_triggered  = True
                self.trigger_reason = f"Daily loss {self.daily_pnl/equity*100:.1f}%"
            if self.weekly_pnl / equity <= -WEEKLY_LOSS_LIMIT:
                self.l2_triggered  = True
                self.trigger_reason = f"Weekly loss {self.weekly_pnl/equity*100:.1f}%"
        self._update_mode()

    def _update_mode(self):
        if self.l1_triggered:
            self.mode = "PAUSED"
        elif self.l2_triggered or self.l3_volatile:
            self.mode = "CONSERVATIVE"   # Trade but halve size
        elif self.l4_exposure:
            self.mode = "NO_NEW_POSITIONS"
        else:
            self.mode = "NORMAL"

    def _daily_reset(self, today):
        self.daily_pnl    = 0.0
        self.l1_triggered = False
        self.reset_date   = today
        self._update_mode()

    def is_safe(self) -> bool:
        return self.mode not in ("PAUSED", "NO_NEW_POSITIONS")

    def size_multiplier(self) -> float:
        """Return position size multiplier based on mode."""
        if self.mode == "PAUSED":           return 0.0
        if self.mode == "CONSERVATIVE":     return 0.5   # Half size
        if self.mode == "NO_NEW_POSITIONS": return 0.0
        return 1.0

    def status(self) -> dict:
        return {
            "mode":          self.mode,
            "safe":          self.is_safe(),
            "trigger":       self.trigger_reason,
            "daily_pnl":     round(self.daily_pnl, 0),
            "weekly_pnl":    round(self.weekly_pnl, 0),
            "trade_count":   self.trade_count,
            "l1_daily":      self.l1_triggered,
            "l2_weekly":     self.l2_triggered,
            "l3_volatile":   self.l3_volatile,
            "l4_exposure":   self.l4_exposure,
            "exposure_pct":  round(self.total_exposure * 100, 1),
            "size_mult":     self.size_multiplier(),
        }

# Global instance
circuit_breaker = CircuitBreaker()

# ═══════════════════════════════════════════════════════════
# AUTO-ADJUST RISK % — Self-governing risk reduction
# ═══════════════════════════════════════════════════════════

# Current effective risk multiplier (1.0 = profile default)
_risk_multiplier = 1.0

def auto_adjust_risk(analytics: dict) -> dict:
    """
    Inspect rolling analytics and automatically adjust RISK_PCT_PER_TRADE.
    Called by aria_agent.py after weekly analytics report.

    Rules:
      - If rolling Sharpe < 0 for 7+ days → step risk DOWN by 25%
      - If rolling Sharpe > 1.0 for 7+ days (sustained edge) → step risk UP by 10% (capped at 100%)
      - If Max Drawdown > 25% → step risk DOWN by 50% immediately
      - If expectancy < 0 (losing edge) → step risk DOWN by 30%

    The risk_multiplier is capped at [0.25, 1.0].
    Returns {action, old_mult, new_mult, reason, effective_risk_pct}.
    """
    global _risk_multiplier, RISK_PCT_PER_TRADE

    old_mult   = _risk_multiplier
    action     = "HOLD"
    reason     = "Performance within acceptable range"

    rolling    = analytics.get("rolling", {})
    mdd_pct    = abs(analytics.get("max_drawdown", {}).get("max_drawdown_pct", 0))
    expectancy = analytics.get("expectancy", {}).get("expectancy", 0)
    sharpe     = analytics.get("sharpe", 0) or 0
    neg_streak = rolling.get("neg_sharpe_streak_days", 0)
    pos_streak = rolling.get("pos_sharpe_streak_days", 0)

    # Priority 1: Emergency drawdown
    if mdd_pct > 25:
        new_mult = max(0.25, old_mult * 0.50)
        action   = "REDUCE_EMERGENCY"
        reason   = f"Max drawdown {mdd_pct:.1f}% > 25% — emergency halve"

    # Priority 2: Sustained negative rolling Sharpe
    elif neg_streak >= 7:
        new_mult = max(0.25, old_mult * 0.75)  # Step down 25%
        action   = "REDUCE"
        reason   = f"Rolling Sharpe < 0 for {neg_streak} days — edge degraded"

    # Priority 3: Negative expectancy
    elif expectancy < -0.001:
        new_mult = max(0.25, old_mult * 0.70)  # Step down 30%
        action   = "REDUCE"
        reason   = f"Expectancy {expectancy:+.4f} negative — no edge"

    # Priority 4: Re-expand if recovering (sustained positive edge)
    elif pos_streak >= 7 and old_mult < 1.0:
        new_mult = min(1.0, old_mult * 1.10)  # Step up 10%
        action   = "INCREASE"
        reason   = f"Rolling Sharpe > 1.0 for {pos_streak} days — recovering"

    else:
        new_mult = old_mult

    _risk_multiplier  = new_mult
    RISK_PCT_PER_TRADE = _cfg["risk_pct"] * new_mult   # Update global

    return {
        "action":            action,
        "old_multiplier":    round(old_mult, 3),
        "new_multiplier":    round(new_mult, 3),
        "reason":            reason,
        "effective_risk_pct": round(RISK_PCT_PER_TRADE * 100, 3),
        "profile_base_pct":  round(_cfg["risk_pct"] * 100, 2),
    }

def get_risk_profile_summary() -> dict:
    """Return current effective risk config for logging/Telegram."""
    return {
        "profile":           _cfg["profile"].upper(),
        "risk_multiplier":   round(_risk_multiplier, 3),
        "effective_risk_pct":round(RISK_PCT_PER_TRADE * 100, 3),
        "max_position_pct":  round(MAX_POSITION_PCT * 100, 1),
        "max_open_pos":      MAX_OPEN_POSITIONS,
        "min_confidence":    MIN_CONFIDENCE,
        "min_probability":   MIN_PROBABILITY,
        "mtf_override_score": get_mtf_override_score(),
        "cash_buffer_pct":   round(CASH_BUFFER_PCT * 100, 1),
    }

# ═══════════════════════════════════════════════════════════
# CORRELATION CHECK
# ═══════════════════════════════════════════════════════════

CORRELATED_GROUPS = [
    {"BTC", "ETH", "BNB"},
    {"DOGE", "SHIB", "BONK", "WIF", "PEPE", "FLOKI"},
    {"SOL", "AVAX", "MATIC", "SUI", "APT"},
]

def check_correlation(symbol: str, open_positions: list) -> dict:
    warnings = []
    for group in CORRELATED_GROUPS:
        if symbol.upper() in group:
            overlap = [p for p in open_positions if p.upper() in group]
            if overlap:
                warnings.append(f"Correlated with open: {', '.join(overlap)}")
    return {"safe": len(warnings) == 0, "warnings": warnings}

# ═══════════════════════════════════════════════════════════
# FULL TRADE VALIDATION GATE
# ═══════════════════════════════════════════════════════════

def validate_trade(
    signal_score:   int,
    symbol:         str,
    open_positions: list,          # List of symbol strings
    total_capital:  float,
    idr_balance:    float,
    entry_price:    float = 0,
    atr:            float = 0,
    regime:         str   = "TRENDING",
    mtf_confirmed:  bool  = True,
    probability:    float = 0.5,
) -> dict:
    """
    Full pre-trade gate check. Returns approval + final position size.
    """
    cb = circuit_breaker.status()

    # 1. Circuit breaker
    if not circuit_breaker.is_safe():
        return {"approved": False, "reason": f"❌ Circuit breaker [{cb['mode']}]: {cb['trigger']}"}
    if HARD_DAILY_LOSS_IDR > 0 and cb.get("daily_pnl", 0) <= -abs(HARD_DAILY_LOSS_IDR):
        return {
            "approved": False,
            "reason": f"❌ Hard daily loss breached (Rp {cb.get('daily_pnl', 0):,.0f} <= -Rp {abs(HARD_DAILY_LOSS_IDR):,.0f})",
        }

    # 2. MTF confirmation — adaptive override threshold, not a hard-coded 70
    mtf_override_score = get_mtf_override_score()
    if not mtf_confirmed and signal_score < mtf_override_score:
        return {"approved": False,
                "reason": f"❌ MTF not confirmed (score {signal_score} < {mtf_override_score})"}

    # 3. Minimum signal score
    if signal_score < MIN_CONFIDENCE:
        return {"approved": False,
                "reason": f"❌ Score {signal_score} < min {MIN_CONFIDENCE}"}

    # 4. Minimum probability
    if probability < MIN_PROBABILITY:
        return {"approved": False,
                "reason": f"❌ Probability {probability:.0%} < minimum {MIN_PROBABILITY:.0%}"}

    # 5. Regime — VOLATILE is fine for scalping, only block in CAUTIOUS mode
    if regime == "VOLATILE" and cb["size_mult"] < 0.5:
        return {"approved": False,
                "reason": "❌ VOLATILE regime + cautious mode — skip"}

    # 6. Max open positions
    if len(open_positions) >= MAX_OPEN_POSITIONS:
        return {"approved": False,
                "reason": f"❌ Max open positions ({MAX_OPEN_POSITIONS}) reached"}

    # 7. Already holding
    if symbol.upper() in [p.upper() for p in open_positions]:
        return {"approved": False, "reason": f"❌ Already holding {symbol}"}

    # 8. Correlation
    corr = check_correlation(symbol, open_positions)
    if not corr["safe"]:
        return {"approved": False, "reason": f"⚠️ {'; '.join(corr['warnings'])}"}

    # 9. Calculate position size
    sl = get_stop_loss(entry_price, symbol, atr) if entry_price else 0
    if entry_price and sl:
        pos = combined_position_size(total_capital, entry_price, sl, signal_score)
    else:
        pos = kelly_position_size(total_capital, confidence=signal_score)
        pos["method"] = "kelly_fallback"
        pos["position_idr"] = pos.get("position_idr", 0)
        sl  = get_stop_loss(entry_price or 1, symbol)

    # Apply circuit breaker size multiplier
    pos["position_idr"] = round(pos.get("position_idr", 0) * cb["size_mult"], 0)
    if cb["size_mult"] < 1.0:
        pos["note"] = f"Size reduced to {int(cb['size_mult']*100)}% — {cb['mode']} mode"

    regime_caps = {
        "TRENDING": REGIME_MAX_PCT_TRENDING,
        "TRANSITION": REGIME_MAX_PCT_TRANSITION,
        "RANGING": REGIME_MAX_PCT_RANGING,
        "VOLATILE": REGIME_MAX_PCT_VOLATILE,
    }
    regime_cap_pct = regime_caps.get((regime or "TRANSITION").upper(), REGIME_MAX_PCT_TRANSITION)
    regime_cap_idr = max(0.0, total_capital * regime_cap_pct)
    if regime_cap_idr <= 0:
        return {"approved": False, "reason": f"❌ Regime {regime} disallows new exposure"}
    if pos["position_idr"] > regime_cap_idr:
        pos["position_idr"] = round(regime_cap_idr, 0)
        pos["note"] = f"Regime cap applied ({regime}: {regime_cap_pct*100:.1f}% equity)"

    # 9b. Zero size check — don't approve trade with 0 position
    if pos["position_idr"] <= 0:
        return {"approved": False,
                "reason":   f"❌ Position size Rp 0 — CB mode: {cb['mode']} (exposure {cb.get('exposure_pct',0):.0f}%)"}

    # 10. Balance check
    if pos["position_idr"] > idr_balance:
        affordable = math.floor(max(0.0, idr_balance * 0.995))
        if affordable < 10_000:
            return {"approved": False,
                    "reason":   f"❌ Need Rp {pos['position_idr']:,.0f} but have Rp {idr_balance:,.0f}"}
        pos["position_idr"] = affordable
        pos["pct_of_equity"] = round((affordable / max(total_capital, 1)) * 100.0, 2)
        pos["note"] = f"Clamped to available cash Rp {affordable:,.0f}"

    tp = get_take_profits(entry_price) if entry_price else {}

    return {
        "approved":      True,
        "reason":        f"✅ Score {signal_score}/100 | P={probability:.0%} | {pos['method']} | "
                         f"Size Rp {pos['position_idr']:,.0f} ({pos.get('pct_of_equity',0):.1f}%)",
        "position_size": pos,
        "stop_loss":     sl,
        "take_profits":  tp,
        "regime":        regime,
        "cb_mode":       cb["mode"],
    }

if __name__ == "__main__":
    import json
    print("=== Van Tharp Sizing ===")
    vt = van_tharp_position_size(equity=500000, entry_price=1_600_000, stop_loss=1_280_000)
    print(json.dumps(vt, indent=2))

    print("\n=== Combined Sizing ===")
    cs = combined_position_size(500000, 1_600_000, 1_280_000, confidence=72)
    print(json.dumps(cs, indent=2))

    print("\n=== Trailing Stop Demo ===")
    set_trailing_stop("BTC", 1_600_000, atr=50_000)
    print(check_trailing_stop("BTC", 1_680_000))  # Price goes up
    print(check_trailing_stop("BTC", 1_550_000))  # Price drops to trail level

    print("\n=== Trade Validation ===")
    val = validate_trade(72, "SOL", ["BTC"], 500000, 300000,
                         entry_price=245000, atr=8000, probability=0.72, mtf_confirmed=True)
    print(json.dumps(val, indent=2, default=str))
