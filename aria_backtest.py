# ═══════════════════════════════════════════════════════════
# ARIA — Backtesting Engine v2.3
# Test signal logic against historical OHLCV data from Indodax.
# Uses same calc_ functions as live signals for consistency.
# v2.3: Walk-forward out-of-sample testing, overfitting detection
# ═══════════════════════════════════════════════════════════
"""
Usage:
    python aria_backtest.py                    # Run full backtest on all coins
    python aria_backtest.py --symbol BTC       # Single coin
    python aria_backtest.py --days 90          # Last 90 days
    python aria_backtest.py --export results   # Save to results.csv
    python aria_backtest.py --profile conservative  # Test with specific risk profile
    python aria_backtest.py --walk-forward           # Walk-forward OOS test (all coins)
    python aria_backtest.py --walk-forward --wf-symbol BTC  # WF single coin
    python aria_backtest.py --walk-forward --save    # WF + save to DB

Walk-Forward Testing:
  - Splits data 70/30 into train (in-sample) and test (out-of-sample)
  - Compares IS vs OOS performance to detect overfitting
  - Generates overfitting risk assessment (LOW/MEDIUM/HIGH)
  - Recommendation engine for strategy viability

Limitations:
  - Uses 1H OHLCV from Indodax (free, no auth required).
  - Simulation assumes fill at close price of signal candle (optimistic).
  - No slippage model; add SLIPPAGE_PCT to be more conservative.
  - Results are indicative, not exact production performance.
"""

import os
import sys
import json
import argparse
import sqlite3
import pandas as pd
import numpy as np
from datetime import datetime, timezone, timedelta
from dotenv import load_dotenv

load_dotenv()

# ── Config ─────────────────────────────────────────────────
DB_PATH        = os.getenv("DB_PATH", "aria.db")
CAPITAL_START  = float(os.getenv("TOTAL_CAPITAL_IDR", "500000"))
SLIPPAGE_PCT   = float(os.getenv("BACKTEST_SLIPPAGE_PCT", "0.1")) / 100  # 0.1% slippage
COMMISSION_PCT = float(os.getenv("BACKTEST_COMMISSION_PCT", "0.3")) / 100  # Indodax 0.3%
DEFAULT_DAYS   = 60
DEFAULT_COINS  = ["BTC","ETH","SOL","BNB","XRP","DOGE","SHIB","AVAX"]

# Signal and risk parameters (override via argparse or .env)
MIN_SCORE        = 60
MIN_PROBABILITY  = 0.55
SL_PCT           = 0.20   # 20% stop loss (fallback)
TP1_PCT          = 0.30
TP2_PCT          = 0.50
TP3_PCT          = 1.00
RISK_PCT         = 0.015  # 1.5% of equity risked per trade
MAX_OPEN_POS     = 3
CASH_BUFFER      = 0.40
SCALP_PROBE_SIZE_MULTIPLIER = float(os.getenv("BACKTEST_SCALP_PROBE_SIZE_MULTIPLIER", "0.35"))

# ── Imports ────────────────────────────────────────────────
try:
    from aria_market  import get_indodax_ohlcv
    from aria_signals import (calc_rsi, calc_bollinger, calc_macd,
                               calc_stochastic, calc_adx, calc_atr,
                               calc_ema, calc_volume_ma, detect_volume_divergence,
                               find_support_resistance, detect_regime)
    from aria_risk    import (RISK_PROFILES, _apply_risk_profile,
                               van_tharp_position_size, combined_position_size)
except ImportError as e:
    print(f"❌ Import error: {e}")
    sys.exit(1)

# ═══════════════════════════════════════════════════════════
# SECTION 1 — DATA LOADING
# ═══════════════════════════════════════════════════════════

def load_historical_data(symbol: str, days: int = DEFAULT_DAYS, tf: str = "60") -> pd.DataFrame:
    """
    Load OHLCV from Indodax for backtesting.
    Max bars = days × 24 for 1H candles.
    """
    pair  = symbol.lower() + "idr"
    limit = days * 24 if tf == "60" else days * 6
    print(f"  [BT] Loading {symbol} {tf}m × {limit} bars...")
    df = get_indodax_ohlcv(pair, tf=tf, limit=min(limit, 500))
    if df.empty:
        print(f"  [BT] ⚠️  No data for {symbol}")
    else:
        print(f"  [BT] ✅  {symbol}: {len(df)} bars ({df['time'].iloc[0].date()} → {df['time'].iloc[-1].date()})")
    return df

# ═══════════════════════════════════════════════════════════
# SECTION 2 — SIGNAL GENERATION (rolling window)
# ═══════════════════════════════════════════════════════════

def generate_signals_on_df(df: pd.DataFrame, symbol: str = "", include_scalp_probe: bool = False) -> pd.DataFrame:
    """
    Generate buy signals on historical OHLCV using the same
    indicator logic as the live aria_signals.py engine.
    Returns df with columns: signal, score, probability, rsi, atr, sl, tp1, regime.
    """
    if df.empty or len(df) < 50:
        return pd.DataFrame()

    results = []
    warmup  = 50   # Need at least 50 bars for indicators

    for i in range(warmup, len(df)):
        window  = df.iloc[:i+1]
        close   = window["close"]
        high    = window["high"]
        low     = window["low"]
        volume  = window["volume"]
        price   = float(close.iloc[-1])

        try:
            rsi   = calc_rsi(close)
            bb    = calc_bollinger(close)
            macd  = calc_macd(close)
            stoch = calc_stochastic(high, low, close)
            adx   = calc_adx(high, low, close)
            atr   = calc_atr(high, low, close)
            ema20 = calc_ema(close, 20)
            ema50 = calc_ema(close, 50)
            vol_m = calc_volume_ma(volume)
            vdiv  = detect_volume_divergence(close, volume)
            sr    = find_support_resistance(window)
            reg   = detect_regime(window, adx["adx"], atr)
        except Exception:
            continue

        # Score (simplified — mirrors _score_tf logic)
        score = 0
        if rsi < 30:   score += 25
        elif rsi < 40: score += 18
        elif rsi < 50: score += 10
        elif rsi > 75: score -= 12

        if stoch.get("oversold"):       score += 15
        elif stoch.get("k_cross_d_up"): score += 10

        vol_r = vol_m["ratio"]
        if vol_r >= 3.0:   score += 20
        elif vol_r >= 2.3: score += 15
        elif vol_r >= 1.5: score += 10

        if vdiv.get("bearish"):  score -= 12
        elif vdiv.get("bullish"):score += 8

        pct_b = bb["pct_b"]
        if pct_b < 0.10:   score += 15
        elif pct_b < 0.25: score += 10
        elif pct_b > 0.90: score -= 8

        if ema20 > ema50:                        score += 10
        if macd.get("crossover"):                score += 10
        if adx.get("trending") and adx.get("bullish_di"): score += 5
        if sr.get("near_support"):               score += 5

        score = max(0, min(100, score))
        prob  = score / 100

        # Signal
        signal = "BUY" if score >= MIN_SCORE and prob >= MIN_PROBABILITY else "HOLD"
        if rsi > 78:
            signal = "SELL"

        # SCALP_PROBE: WATCH setup that meets probe thresholds
        trade_mode = "FULL" if signal == "BUY" else "NONE"
        if include_scalp_probe and signal == "HOLD" and score >= 48 and prob >= 0.48:
            # Check scalp probe criteria (simplified from aria_agent._is_scalp_probe_candidate)
            if (rsi <= 62 and vol_r >= 1.15
                and not vdiv.get("bearish")
                and not sr.get("near_resistance")):
                signal = "SCALP_PROBE"
                trade_mode = "SCALP_PROBE"

        # ATR-based stop loss
        sl  = round(price - 2.0 * atr, 2)
        tp1 = round(price * (1 + TP1_PCT), 2)
        tp2 = round(price * (1 + TP2_PCT), 2)

        results.append({
            "time":    df["time"].iloc[i],
            "price":   price,
            "signal":  signal,
            "score":   score,
            "probability": round(prob, 3),
            "rsi":     rsi,
            "atr":     atr,
            "vol_r":   vol_r,
            "regime":  reg["regime"],
            "sl":      sl,
            "tp1":     tp1,
            "tp2":     tp2,
            "trade_mode": trade_mode,
        })

    return pd.DataFrame(results)

# ═══════════════════════════════════════════════════════════
# SECTION 3 — SIMULATION ENGINE
# ═══════════════════════════════════════════════════════════

class BacktestPositionManager:
    """Track open positions and equity during backtest simulation."""

    def __init__(self, capital: float, risk_pct: float = RISK_PCT):
        self.capital  = capital
        self.equity   = capital
        self.risk_pct = risk_pct
        self.positions = {}   # symbol → {entry, qty, sl, tp1, tp2}
        self.trades    = []
        self.equity_curve = [{"date": None, "equity": capital}]

    def open_position(
        self,
        sym: str,
        price: float,
        sl: float,
        tp1: float,
        tp2: float,
        ts,
        size_multiplier: float = 1.0,
        trade_mode: str = "FULL",
        signal_type: str = "BUY",
    ):
        if sym in self.positions or len(self.positions) >= MAX_OPEN_POS:
            return False
        deployable = self.equity * (1 - CASH_BUFFER)
        risk_amt   = self.equity * self.risk_pct
        sl_dist    = abs(price - sl)
        if sl_dist <= 0:
            return False
        qty_by_risk = risk_amt / sl_dist
        size_idr    = min(qty_by_risk * price, deployable * 0.10)  # Also cap at 10%
        size_idr   *= max(0.05, min(size_multiplier, 1.0))
        if size_idr > self.equity * (1 - CASH_BUFFER):
            return False
        if size_idr <= 0:
            return False
        qty  = size_idr / price
        cost = qty * price * (1 + SLIPPAGE_PCT + COMMISSION_PCT)
        if cost > self.equity:
            return False
        self.equity -= cost
        self.positions[sym] = {
            "entry": price, "qty": qty, "sl": sl,
            "tp1": tp1, "tp2": tp2, "size_idr": size_idr,
            "open_ts": ts, "tp1_partial": False,
            "trade_mode": trade_mode, "signal_type": signal_type,
        }
        return True

    def close_position(self, sym: str, price: float, reason: str, ts, qty_override: float = None):
        """
        Close a position (or partial close via qty_override).
        Equity is credited with net_proceeds = qty × exit_price × (1 - costs).
        Entry cost was already deducted on open, so this is the single correct update.
        """
        pos = self.positions.get(sym)
        if not pos:
            return

        qty = qty_override if qty_override is not None else pos["qty"]
        entry_cost   = qty * pos["entry"] * (1 + SLIPPAGE_PCT + COMMISSION_PCT)
        net_proceeds = qty * price   * (1 - SLIPPAGE_PCT - COMMISSION_PCT)
        pnl          = net_proceeds - entry_cost
        pnl_pct      = pnl / entry_cost * 100 if entry_cost > 0 else 0

        # Credit proceeds back to equity (cost was deducted at open)
        self.equity += net_proceeds

        self.trades.append({
            "symbol":    sym,
            "entry":     pos["entry"],
            "exit":      price,
            "qty":       qty,
            "pnl":       round(pnl, 0),
            "pnl_pct":   round(pnl_pct, 2),
            "reason":    reason,
            "open_ts":   pos["open_ts"],
            "close_ts":  ts,
            "outcome":   "WIN" if pnl > 0 else "LOSS",
            "trade_mode": pos.get("trade_mode", "FULL"),
            "signal_type": pos.get("signal_type", "BUY"),
        })
        self.equity_curve.append({"date": ts, "equity": round(self.equity, 0)})

        # Full close — remove position
        if qty_override is None:
            del self.positions[sym]

    def update_positions(self, prices: dict, ts):
        """Check SL/TP hit for all open positions at current bar prices."""
        to_close = []
        for sym, pos in self.positions.items():
            curr = prices.get(sym, pos["entry"])
            # SL hit
            if curr <= pos["sl"]:
                to_close.append((sym, curr, "STOP_LOSS", None))
            # TP1 partial — sell 50% of remaining qty, slide SL to breakeven+0.5%
            elif curr >= pos["tp1"] and not pos["tp1_partial"]:
                partial_qty = pos["qty"] * 0.50
                to_close.append((sym, curr, "TP1_PARTIAL", partial_qty))
            # TP2 — close remaining position
            elif curr >= pos["tp2"] and pos["tp1_partial"]:
                to_close.append((sym, curr, "TP2_FULL", None))

        for sym, price, reason, qty_override in to_close:
            if reason == "TP1_PARTIAL":
                # Execute partial close first, then update position state
                self.close_position(sym, price, reason, ts, qty_override=qty_override)
                if sym in self.positions:
                    self.positions[sym]["qty"]        -= qty_override
                    self.positions[sym]["tp1_partial"] = True
                    self.positions[sym]["sl"]          = self.positions[sym]["entry"] * 1.005
            else:
                self.close_position(sym, price, reason, ts)


def _build_signal_stats(signals_df: pd.DataFrame) -> dict:
    if signals_df.empty:
        return {
            "buy_signals": 0,
            "sell_signals": 0,
            "hold_signals": 0,
            "scalp_probe_signals": 0,
            "probe_to_buy_conversions": 0,
            "probe_to_buy_conversion_rate": 0.0,
        }

    counts = signals_df["signal"].value_counts().to_dict()
    probe_idx = list(signals_df.index[signals_df["signal"] == "SCALP_PROBE"])
    probe_conversions = 0
    for idx in probe_idx:
        future = signals_df.loc[idx + 1: idx + 3, "signal"]
        if (future == "BUY").any():
            probe_conversions += 1

    probe_count = int(counts.get("SCALP_PROBE", 0))
    return {
        "buy_signals": int(counts.get("BUY", 0)),
        "sell_signals": int(counts.get("SELL", 0)),
        "hold_signals": int(counts.get("HOLD", 0)),
        "scalp_probe_signals": probe_count,
        "probe_to_buy_conversions": probe_conversions,
        "probe_to_buy_conversion_rate": round((probe_conversions / probe_count * 100), 1) if probe_count else 0.0,
    }


def _aggregate_trade_runs(trades: list) -> list:
    runs = {}
    for trade in trades:
        key = (
            trade.get("symbol"),
            trade.get("open_ts"),
            trade.get("trade_mode", "FULL"),
            trade.get("signal_type", "BUY"),
        )
        if key not in runs:
            runs[key] = {
                "symbol": trade.get("symbol"),
                "trade_mode": trade.get("trade_mode", "FULL"),
                "signal_type": trade.get("signal_type", "BUY"),
                "open_ts": trade.get("open_ts"),
                "pnl": 0.0,
                "entry_cost": 0.0,
            }
        entry_cost = trade.get("entry", 0) * trade.get("qty", 0) * (1 + SLIPPAGE_PCT + COMMISSION_PCT)
        runs[key]["pnl"] += float(trade.get("pnl", 0) or 0)
        runs[key]["entry_cost"] += entry_cost

    aggregated = []
    for run in runs.values():
        entry_cost = run["entry_cost"]
        pnl_pct = (run["pnl"] / entry_cost * 100) if entry_cost > 0 else 0.0
        aggregated.append({
            **run,
            "pnl_pct": round(pnl_pct, 2),
            "outcome": "WIN" if run["pnl"] > 0 else "LOSS",
        })
    return aggregated


def _simulate_backtest_from_signals(
    symbol: str,
    signals_df: pd.DataFrame,
    n_bars: int,
    risk_pct: float,
    capital: float,
    scalp_probe: bool = False,
    label: str = "BACKTEST",
) -> dict:
    if signals_df.empty:
        return {"symbol": symbol, "error": "No signals generated"}

    pm = BacktestPositionManager(capital, risk_pct)
    signal_stats = _build_signal_stats(signals_df)

    for _, row in signals_df.iterrows():
        ts = row["time"]
        price = row["price"]
        pm.update_positions({symbol: price}, ts)

        if row["signal"] == "BUY":
            pm.open_position(
                symbol, price, row["sl"], row["tp1"], row["tp2"], ts,
                trade_mode=row.get("trade_mode", "FULL"),
                signal_type=row["signal"],
            )
        elif scalp_probe and row["signal"] == "SCALP_PROBE":
            pm.open_position(
                symbol, price, row["sl"], row["tp1"], row["tp2"], ts,
                size_multiplier=SCALP_PROBE_SIZE_MULTIPLIER,
                trade_mode="SCALP_PROBE",
                signal_type=row["signal"],
            )

    last_price = float(signals_df["price"].iloc[-1])
    for sym in list(pm.positions.keys()):
        pm.close_position(sym, last_price, "PERIOD_END", signals_df["time"].iloc[-1])

    result = _compute_metrics(pm, symbol, n_bars, capital, label, signal_stats=signal_stats)
    result["equity_start"] = capital
    result["scalp_probe_enabled"] = bool(scalp_probe)
    result["trades"] = pm.trades[-10:]
    return result


def run_backtest_single(
    symbol: str,
    days:   int  = DEFAULT_DAYS,
    risk_pct: float = RISK_PCT,
    capital: float  = CAPITAL_START,
    scalp_probe: bool = False,
) -> dict:
    """Run backtest for a single symbol."""
    df_raw = load_historical_data(symbol, days)
    if df_raw.empty:
        return {"symbol": symbol, "error": "No data"}

    signals_df = generate_signals_on_df(df_raw, symbol, include_scalp_probe=scalp_probe)
    result = _simulate_backtest_from_signals(
        symbol, signals_df, days, risk_pct, capital, scalp_probe=scalp_probe, label="BACKTEST"
    )
    result["period_days"] = days
    return result

# ═══════════════════════════════════════════════════════════
# SECTION 4 — FULL PORTFOLIO BACKTEST
# ═══════════════════════════════════════════════════════════

def run_full_backtest(
    symbols:  list  = None,
    days:     int   = DEFAULT_DAYS,
    risk_pct: float = RISK_PCT,
    profile:  str   = "normal",
    scalp_probe: bool = False,
) -> dict:
    """Run backtest across all symbols and aggregate results."""
    syms    = symbols or DEFAULT_COINS
    cfg     = RISK_PROFILES.get(profile, RISK_PROFILES["normal"])
    rp      = cfg.get("risk_pct", 1.5) / 100

    print(f"\n{'='*55}")
    print(f"  ARIA BACKTEST | Profile: {profile.upper()} | Period: {days}d")
    print(f"  Symbols: {', '.join(syms)}")
    print(f"  Risk%: {rp*100:.2f} | Capital: Rp {CAPITAL_START:,.0f}")
    print(f"  Scalp probe: {'ON' if scalp_probe else 'OFF'}")
    print(f"{'='*55}\n")

    results = []
    for sym in syms:
        r = run_backtest_single(sym, days, rp, CAPITAL_START, scalp_probe=scalp_probe)
        results.append(r)

    valid    = [r for r in results if "error" not in r and r.get("n_trades",0) > 0]
    all_rois = [r["roi_pct"] for r in valid]
    all_sr   = [r["sharpe"] for r in valid]
    all_wrs  = [r["win_rate"] for r in valid]
    all_mdd  = [r["max_drawdown"] for r in valid]

    summary = {
        "profile":         profile,
        "symbols_tested":  len(syms),
        "symbols_with_trades": len(valid),
        "period_days":     days,
        "avg_roi_pct":     round(np.mean(all_rois), 2) if all_rois else 0,
        "avg_sharpe":      round(np.mean(all_sr), 3)   if all_sr   else 0,
        "avg_win_rate":    round(np.mean(all_wrs), 1)  if all_wrs  else 0,
        "avg_max_drawdown":round(np.mean(all_mdd), 2)  if all_mdd  else 0,
        "best_symbol":     max(valid, key=lambda x: x["roi_pct"])["symbol"] if valid else "—",
        "worst_symbol":    min(valid, key=lambda x: x["roi_pct"])["symbol"] if valid else "—",
        "total_trades":    sum(r.get("n_trades",0) for r in valid),
        "scalp_probe_enabled": bool(scalp_probe),
        "total_probe_signals": sum(r.get("scalp_probe_signals", 0) for r in results if "error" not in r),
        "total_probe_trades": sum(r.get("scalp_probe_trades", 0) for r in valid),
        "avg_probe_win_rate": round(np.mean([r["scalp_probe_win_rate"] for r in valid if r.get("scalp_probe_trades", 0) > 0]), 1) if valid else 0,
        "avg_probe_return_pct": round(np.mean([r["scalp_probe_avg_return_pct"] for r in valid if r.get("scalp_probe_trades", 0) > 0]), 2) if valid else 0,
        "avg_probe_conversion_rate": round(np.mean([r.get("probe_to_buy_conversion_rate", 0) for r in results if "error" not in r]), 1) if results else 0,
        "results":         results,
    }

    # Grade
    sr = summary["avg_sharpe"]
    wr = summary["avg_win_rate"]
    if sr > 2.0 and wr > 60:   summary["grade"] = "A+"
    elif sr > 1.5 and wr > 55: summary["grade"] = "A"
    elif sr > 1.0 and wr > 50: summary["grade"] = "B"
    elif sr > 0.5:             summary["grade"] = "C"
    else:                      summary["grade"] = "D"

    return summary

def print_backtest_report(summary: dict):
    print(f"\n{'═'*55}")
    print(f"  BACKTEST RESULTS — {summary['profile'].upper()} profile")
    print(f"{'═'*55}")
    print(f"  Period       : {summary['period_days']} days")
    print(f"  Symbols      : {summary['symbols_with_trades']}/{summary['symbols_tested']} with trades")
    print(f"  Total trades : {summary['total_trades']}")
    print(f"  Probe mode   : {'ON' if summary.get('scalp_probe_enabled') else 'OFF'}")
    print(f"  Probe signals: {summary.get('total_probe_signals', 0)} | Probe trades: {summary.get('total_probe_trades', 0)}")
    print(f"  Probe WR     : {summary.get('avg_probe_win_rate', 0):.1f}% | Probe Avg Ret: {summary.get('avg_probe_return_pct', 0):+.2f}%")
    print(f"  Probe->BUY   : {summary.get('avg_probe_conversion_rate', 0):.1f}%")
    print(f"  Avg ROI      : {summary['avg_roi_pct']:+.2f}%")
    print(f"  Avg Sharpe   : {summary['avg_sharpe']:.3f}")
    print(f"  Avg Win Rate : {summary['avg_win_rate']:.1f}%")
    print(f"  Avg Max DD   : {summary['avg_max_drawdown']:.2f}%")
    print(f"  Grade        : {summary['grade']}")
    print(f"  Best         : {summary['best_symbol']}")
    print(f"  Worst        : {summary['worst_symbol']}")
    print(f"{'─'*55}")
    for r in summary["results"]:
        if "error" in r:
            print(f"  {r['symbol']:6} | ERROR: {r['error']}")
        else:
            print(f"  {r['symbol']:6} | ROI: {r['roi_pct']:+6.2f}% | "
                  f"Sharpe: {r['sharpe']:5.2f} | WR: {r['win_rate']:4.1f}% | "
                  f"Trades: {r['n_trades']} | Probe: {r.get('scalp_probe_trades', 0)}/{r.get('scalp_probe_signals', 0)} | "
                  f"MDD: {r['max_drawdown']:.1f}%")
    print(f"{'═'*55}\n")

def save_to_db(summary: dict):
    try:
        conn = sqlite3.connect(DB_PATH)
        cur  = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS backtest_results (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile TEXT, period_days INTEGER, symbols TEXT,
                avg_roi_pct REAL, avg_sharpe REAL, avg_win_rate REAL,
                avg_max_dd REAL, grade TEXT, total_trades INTEGER,
                full_json TEXT, run_at TEXT
            )
        """)
        cur.execute("""
            INSERT INTO backtest_results
            (profile, period_days, symbols, avg_roi_pct, avg_sharpe,
             avg_win_rate, avg_max_dd, grade, total_trades, full_json, run_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)
        """, (
            summary["profile"], summary["period_days"],
            ",".join(r["symbol"] for r in summary["results"] if "symbol" in r),
            summary["avg_roi_pct"], summary["avg_sharpe"],
            summary["avg_win_rate"], summary["avg_max_drawdown"],
            summary["grade"], summary["total_trades"],
            json.dumps(summary, default=str),
            datetime.now(timezone.utc).isoformat(),
        ))
        conn.commit()
        conn.close()
        print(f"  Results saved to {DB_PATH}")
    except Exception as e:
        print(f"  DB save error: {e}")

# ═══════════════════════════════════════════════════════════
# SECTION 5 — WALK-FORWARD OUT-OF-SAMPLE TESTING (v2.3)
# ═══════════════════════════════════════════════════════════

def run_walk_forward(
    symbol:    str,
    days:      int   = DEFAULT_DAYS,
    train_pct: float = 0.70,
    risk_pct:  float = RISK_PCT,
    capital:   float = CAPITAL_START,
    scalp_probe: bool = False,
) -> dict:
    """
    Walk-forward out-of-sample backtest.

    1. Load full dataset
    2. Split into train (70%) and test (30%)
    3. Run backtest on train → in-sample metrics
    4. Run backtest on test  → out-of-sample metrics
    5. Compare for overfitting detection

    Returns:
        {
            "in_sample":      {...backtest results on train set...},
            "out_of_sample":  {...backtest results on test set...},
            "comparison":     {win_rate_diff, sharpe_diff, overfitting_risk, ...},
        }
    """
    df_raw = load_historical_data(symbol, days)
    if df_raw.empty or len(df_raw) < 100:
        return {"symbol": symbol, "error": "Not enough data for walk-forward (need 100+ bars)"}

    split_idx = int(len(df_raw) * train_pct)
    train_df = df_raw.iloc[:split_idx].reset_index(drop=True)
    test_df  = df_raw.iloc[split_idx:].reset_index(drop=True)

    print(f"  [WF] {symbol}: train={len(train_df)} bars | test={len(test_df)} bars")

    # ── In-sample (train) ────────────────────────────────
    train_signals = generate_signals_on_df(train_df, symbol, include_scalp_probe=scalp_probe)
    is_result = {"symbol": symbol, "n_trades": 0, "equity_final": capital}

    if not train_signals.empty:
        is_result = _simulate_backtest_from_signals(
            symbol, train_signals, len(train_df), risk_pct, capital, scalp_probe=scalp_probe, label="IN_SAMPLE"
        )

    # ── Out-of-sample (test) ──────────────────────────────
    test_signals = generate_signals_on_df(test_df, symbol, include_scalp_probe=scalp_probe)
    oos_result = {"symbol": symbol, "n_trades": 0, "equity_final": capital}

    if not test_signals.empty:
        oos_result = _simulate_backtest_from_signals(
            symbol, test_signals, len(test_df), risk_pct, capital, scalp_probe=scalp_probe, label="OUT_OF_SAMPLE"
        )

    # ── Comparison ─────────────────────────────────────────
    is_wr  = is_result.get("win_rate", 0)
    oos_wr = oos_result.get("win_rate", 0)
    is_sr  = is_result.get("sharpe", 0)
    oos_sr = oos_result.get("sharpe", 0)
    is_roi = is_result.get("roi_pct", 0)
    oos_roi = oos_result.get("roi_pct", 0)

    # Overfitting detection
    if is_sr > 0:
        sharpe_ratio = oos_sr / is_sr if is_sr != 0 else 0
    else:
        sharpe_ratio = 1  # Both bad = no overfitting signal

    if sharpe_ratio < 0.3:
        overfit_risk = "HIGH"
    elif sharpe_ratio < 0.6:
        overfit_risk = "MEDIUM"
    else:
        overfit_risk = "LOW"

    comparison = {
        "win_rate_diff":     round(oos_wr - is_wr, 1),
        "sharpe_diff":       round(oos_sr - is_sr, 3),
        "roi_diff":          round(oos_roi - is_roi, 2),
        "sharpe_ratio":      round(sharpe_ratio, 2),
        "overfitting_risk":  overfit_risk,
        "train_bars":        len(train_df),
        "test_bars":         len(test_df),
        "recommendation":    _wf_recommendation(overfit_risk, oos_sr, oos_wr),
    }

    return {
        "symbol":        symbol,
        "in_sample":     is_result,
        "out_of_sample": oos_result,
        "comparison":    comparison,
        "scalp_probe_enabled": bool(scalp_probe),
    }


def _compute_metrics(pm, symbol, n_bars, capital, label, signal_stats: dict = None) -> dict:
    """Extract metrics from a BacktestPositionManager."""
    t = pm.trades
    grouped_trades = _aggregate_trade_runs(t)
    n_trades = len(t)
    signal_stats = signal_stats or {}
    probe_trades = [x for x in grouped_trades if x.get("trade_mode") == "SCALP_PROBE"]
    non_probe_trades = [x for x in grouped_trades if x.get("trade_mode") != "SCALP_PROBE"]
    if n_trades == 0:
        return {"symbol": symbol, "label": label, "n_trades": 0,
                "equity_final": round(pm.equity, 0), "roi_pct": 0,
                **signal_stats,
                "scalp_probe_trades": 0,
                "scalp_probe_win_rate": 0.0,
                "scalp_probe_avg_return_pct": 0.0,
                "non_probe_trades": 0,
                "non_probe_win_rate": 0.0,
                "non_probe_avg_return_pct": 0.0}

    wins     = [x for x in t if x["outcome"] == "WIN"]
    losses   = [x for x in t if x["outcome"] == "LOSS"]
    win_rate = len(wins) / n_trades * 100

    avg_win  = float(np.mean([x["pnl_pct"] for x in wins]))  if wins   else 0
    avg_loss = float(np.mean([x["pnl_pct"] for x in losses])) if losses else 0
    expect   = (win_rate/100 * avg_win) - ((1-win_rate/100) * abs(avg_loss))
    pnl_total = sum(x["pnl"] for x in t)
    roi       = (pm.equity - capital) / capital * 100

    daily_pnl = pd.Series([x["pnl"] / capital for x in t])
    sharpe    = float(daily_pnl.mean() / (daily_pnl.std() + 1e-9) * np.sqrt(252)) if len(t) > 1 else 0

    eq = pd.Series([e["equity"] for e in pm.equity_curve])
    roll_max = eq.cummax()
    dd       = (eq - roll_max) / roll_max
    mdd      = float(dd.min() * 100)

    # Profit factor
    gross_win  = sum(x["pnl"] for x in wins) if wins else 0
    gross_loss = abs(sum(x["pnl"] for x in losses)) if losses else 0
    pf = round(gross_win / gross_loss, 2) if gross_loss > 0 else float('inf')
    probe_wins = [x for x in probe_trades if x["outcome"] == "WIN"]
    non_probe_wins = [x for x in non_probe_trades if x["outcome"] == "WIN"]

    return {
        "symbol":        symbol,
        "label":         label,
        "n_bars":        n_bars,
        "n_trades":      n_trades,
        "n_wins":        len(wins),
        "n_losses":      len(losses),
        "win_rate":      round(win_rate, 1),
        "avg_win_pct":   round(avg_win, 2),
        "avg_loss_pct":  round(avg_loss, 2),
        "expectancy":    round(expect, 4),
        "profit_factor": pf,
        "pnl_idr":       round(pnl_total, 0),
        "roi_pct":       round(roi, 2),
        "sharpe":        round(sharpe, 3),
        "max_drawdown":  round(mdd, 2),
        "equity_final":  round(pm.equity, 0),
        **signal_stats,
        "scalp_probe_trades": len(probe_trades),
        "scalp_probe_win_rate": round((len(probe_wins) / len(probe_trades) * 100), 1) if probe_trades else 0.0,
        "scalp_probe_avg_return_pct": round(float(np.mean([x["pnl_pct"] for x in probe_trades])), 2) if probe_trades else 0.0,
        "non_probe_trades": len(non_probe_trades),
        "non_probe_win_rate": round((len(non_probe_wins) / len(non_probe_trades) * 100), 1) if non_probe_trades else 0.0,
        "non_probe_avg_return_pct": round(float(np.mean([x["pnl_pct"] for x in non_probe_trades])), 2) if non_probe_trades else 0.0,
    }


def _wf_recommendation(overfit: str, oos_sharpe: float, oos_wr: float) -> str:
    """Generate human-readable recommendation from walk-forward results."""
    if overfit == "HIGH":
        return "⚠️ HIGH overfitting risk — strategy may not generalize. Reduce complexity or retune."
    if overfit == "MEDIUM":
        if oos_sharpe > 0.5 and oos_wr > 45:
            return "⚡ Moderate overfitting but OOS still profitable. Monitor carefully."
        return "⚠️ Moderate overfitting and weak OOS. Consider parameter simplification."
    # LOW overfitting
    if oos_sharpe > 1.5 and oos_wr > 55:
        return "✅ Excellent OOS performance with low overfitting. Strategy is robust."
    if oos_sharpe > 0.5 and oos_wr > 45:
        return "✅ Good OOS performance. Strategy appears viable."
    return "⚡ Low overfitting but weak OOS metrics. May need different market conditions."


def run_multi_walk_forward(
    symbols: list = None,
    days:    int  = DEFAULT_DAYS,
    profile: str  = "normal",
    scalp_probe: bool = False,
) -> dict:
    """Run walk-forward test across multiple symbols."""
    syms = symbols or DEFAULT_COINS
    cfg  = RISK_PROFILES.get(profile, RISK_PROFILES["normal"])
    rp   = cfg.get("risk_pct", 1.5) / 100

    print(f"\n{'='*58}")
    print(f"  WALK-FORWARD OOS TEST | Profile: {profile.upper()} | {days}d")
    print(f"  Symbols: {', '.join(syms)}")
    print(f"  Scalp probe: {'ON' if scalp_probe else 'OFF'}")
    print(f"{'='*58}\n")

    results = []
    for sym in syms:
        wf = run_walk_forward(sym, days, risk_pct=rp, scalp_probe=scalp_probe)
        results.append(wf)

    valid = [r for r in results if "error" not in r]
    overfit_counts = {"HIGH": 0, "MEDIUM": 0, "LOW": 0}
    for r in valid:
        risk = r.get("comparison", {}).get("overfitting_risk", "UNKNOWN")
        overfit_counts[risk] = overfit_counts.get(risk, 0) + 1

    # OOS aggregate metrics
    oos_sharpes = [r["out_of_sample"]["sharpe"] for r in valid if r["out_of_sample"].get("n_trades", 0) > 0]
    oos_wrs     = [r["out_of_sample"]["win_rate"] for r in valid if r["out_of_sample"].get("n_trades", 0) > 0]
    oos_rois    = [r["out_of_sample"]["roi_pct"] for r in valid if r["out_of_sample"].get("n_trades", 0) > 0]

    return {
        "profile":           profile,
        "period_days":       days,
        "symbols_tested":    len(syms),
        "valid_results":     len(valid),
        "overfit_counts":    overfit_counts,
        "oos_avg_sharpe":    round(np.mean(oos_sharpes), 3) if oos_sharpes else 0,
        "oos_avg_win_rate":  round(np.mean(oos_wrs), 1) if oos_wrs else 0,
        "oos_avg_roi":       round(np.mean(oos_rois), 2) if oos_rois else 0,
        "scalp_probe_enabled": bool(scalp_probe),
        "results":           results,
    }


def print_walk_forward_report(summary: dict):
    """Pretty-print walk-forward results."""
    print(f"\n{'═'*58}")
    print(f"  WALK-FORWARD OUT-OF-SAMPLE REPORT")
    print(f"{'═'*58}")
    print(f"  Profile      : {summary['profile'].upper()}")
    print(f"  Period       : {summary['period_days']} days (70/30 split)")
    print(f"  Symbols      : {summary['valid_results']}/{summary['symbols_tested']} valid")
    print(f"  Probe mode   : {'ON' if summary.get('scalp_probe_enabled') else 'OFF'}")
    print(f"  OOS Avg Sharpe: {summary['oos_avg_sharpe']:.3f}")
    print(f"  OOS Avg WR   : {summary['oos_avg_win_rate']:.1f}%")
    print(f"  OOS Avg ROI  : {summary['oos_avg_roi']:+.2f}%")

    oc = summary["overfit_counts"]
    print(f"  Overfitting  : 🟢 LOW={oc.get('LOW',0)} | "
          f"🟡 MED={oc.get('MEDIUM',0)} | 🔴 HIGH={oc.get('HIGH',0)}")

    print(f"{'─'*58}")
    for r in summary["results"]:
        if "error" in r:
            print(f"  {r['symbol']:6} | ERROR: {r['error']}")
            continue

        oos = r.get("out_of_sample", {})
        comp = r.get("comparison", {})
        risk_emoji = {"LOW": "🟢", "MEDIUM": "🟡", "HIGH": "🔴"}.get(
            comp.get("overfitting_risk", "?"), "⚪")

        print(f"  {r['symbol']:6} | OOS ROI: {oos.get('roi_pct',0):+6.2f}% | "
              f"Sharpe: {oos.get('sharpe',0):5.2f} | WR: {oos.get('win_rate',0):4.1f}% | "
              f"{risk_emoji} {comp.get('overfitting_risk','?')}")
        if comp.get("recommendation"):
            print(f"         {comp['recommendation']}")

    print(f"{'═'*58}\n")


def save_wf_to_db(summary: dict):
    """Save walk-forward results to database."""
    try:
        conn = sqlite3.connect(DB_PATH)
        cur  = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS walkforward_results (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile TEXT, period_days INTEGER, symbols TEXT,
                oos_avg_sharpe REAL, oos_avg_win_rate REAL, oos_avg_roi REAL,
                overfit_low INTEGER, overfit_med INTEGER, overfit_high INTEGER,
                full_json TEXT, run_at TEXT
            )
        """)

        oc = summary.get("overfit_counts", {})
        cur.execute("""
            INSERT INTO walkforward_results
            (profile, period_days, symbols, oos_avg_sharpe, oos_avg_win_rate,
             oos_avg_roi, overfit_low, overfit_med, overfit_high, full_json, run_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)
        """, (
            summary["profile"], summary["period_days"],
            ",".join(r.get("symbol","?") for r in summary["results"]),
            summary["oos_avg_sharpe"], summary["oos_avg_win_rate"],
            summary["oos_avg_roi"],
            oc.get("LOW", 0), oc.get("MEDIUM", 0), oc.get("HIGH", 0),
            json.dumps(summary, default=str),
            datetime.now(timezone.utc).isoformat(),
        ))
        conn.commit()
        conn.close()
        print(f"  Walk-forward results saved to {DB_PATH}")
    except Exception as e:
        print(f"  DB save error: {e}")


# ═══════════════════════════════════════════════════════════
# SECTION 6 — CLI
# ═══════════════════════════════════════════════════════════

if __name__ == "__main__":
    p = argparse.ArgumentParser(description="ARIA Backtesting Engine v2.3")
    p.add_argument("--symbol",  type=str, default=None,          help="Single symbol, e.g. BTC")
    p.add_argument("--days",    type=int, default=DEFAULT_DAYS,   help=f"Days of history ({DEFAULT_DAYS})")
    p.add_argument("--profile", type=str, default="normal",       help="Risk profile: conservative/normal/aggressive")
    p.add_argument("--export",  type=str, default=None,           help="Export CSV filename prefix")
    p.add_argument("--save",    action="store_true",               help="Save results to aria.db")
    p.add_argument("--walk-forward", action="store_true", dest="walk_forward",
                   help="Run walk-forward out-of-sample test (70/30 split)")
    p.add_argument("--wf-symbol", type=str, default=None, dest="wf_symbol",
                   help="Walk-forward single symbol, e.g. BTC")
    p.add_argument("--scalp-probe", action="store_true", dest="scalp_probe",
                   help="Include SCALP_PROBE signals (WATCH setups promoted to smaller entries)")
    args = p.parse_args()

    # ── Walk-forward mode ─────────────────────────────────
    if args.walk_forward:
        if args.wf_symbol:
            # Single symbol walk-forward
            result = run_walk_forward(args.wf_symbol.upper(), args.days, scalp_probe=args.scalp_probe)
            if "error" in result:
                print(f"  ❌ {result['error']}")
            else:
                is_m = result["in_sample"]
                oos_m = result["out_of_sample"]
                comp = result["comparison"]
                print(f"\n  Walk-Forward: {args.wf_symbol.upper()} ({args.days}d, 70/30 split)")
                print(f"  Probe mode: {'ON' if args.scalp_probe else 'OFF'}")
                print(f"  {'─'*50}")
                print(f"  IN-SAMPLE:     ROI: {is_m.get('roi_pct',0):+.2f}% | "
                      f"Sharpe: {is_m.get('sharpe',0):.3f} | WR: {is_m.get('win_rate',0):.1f}%")
                print(f"  OUT-OF-SAMPLE: ROI: {oos_m.get('roi_pct',0):+.2f}% | "
                      f"Sharpe: {oos_m.get('sharpe',0):.3f} | WR: {oos_m.get('win_rate',0):.1f}%")
                print(f"  Overfitting:   {comp.get('overfitting_risk','?')}")
                print(f"  Recommendation: {comp.get('recommendation','')}")
        else:
            # Multi-symbol walk-forward
            summary = run_multi_walk_forward(days=args.days, profile=args.profile, scalp_probe=args.scalp_probe)
            print_walk_forward_report(summary)
            if args.save:
                save_wf_to_db(summary)

    # ── Standard backtest ─────────────────────────────────
    elif args.symbol:
        r = run_backtest_single(args.symbol.upper(), args.days, scalp_probe=args.scalp_probe)
        print(json.dumps({k:v for k,v in r.items() if k != "trades"}, indent=2))
        if "trades" in r and r["trades"]:
            print("\nRecent trades:")
            for t in r["trades"]:
                print(f"  {t['outcome']:4} | {t['pnl_pct']:+5.1f}% | {t.get('trade_mode', 'FULL')} | {t['reason']}")
    else:
        summary = run_full_backtest(days=args.days, profile=args.profile, scalp_probe=args.scalp_probe)
        print_backtest_report(summary)
        if args.save:
            save_to_db(summary)
        if args.export:
            rows = []
            for r in summary["results"]:
                if "error" not in r:
                    rows.append({k:v for k,v in r.items() if k != "trades"})
            if rows:
                pd.DataFrame(rows).to_csv(f"{args.export}.csv", index=False)
                print(f"  Exported to {args.export}.csv")
