# ═══════════════════════════════════════════════════════════
# ARIA — Performance Analytics Engine (NEW — P3)
# Sharpe, Sortino, Drawdown, Profit Factor, Expectancy,
# Rolling window analysis, Regime-aware performance,
# Walk-forward evaluation, Risk-of-ruin estimation
# ═══════════════════════════════════════════════════════════
import os
import json
import math
import sqlite3
import numpy as np
import pandas as pd
from datetime import datetime, timezone, timedelta, date
from dotenv import load_dotenv

load_dotenv()
DB_PATH  = os.getenv("DB_PATH", "aria.db")
RISK_FREE = float(os.getenv("RISK_FREE_RATE", "0.06")) / 252  # Daily; 6% annual benchmark

# ── DB Helper ─────────────────────────────────────────────────
def _conn():
    return sqlite3.connect(DB_PATH)


def _funded_capital_idr() -> float:
    try:
        from aria_trader import get_account_funded_capital_idr
        data = get_account_funded_capital_idr()
        return float(data.get("net_deposit_idr", 0) or 0)
    except Exception:
        return float(os.getenv("TOTAL_CAPITAL_IDR", "500000"))

# ═══════════════════════════════════════════════════════════
# SECTION 1 — LOAD TRADE HISTORY
# ═══════════════════════════════════════════════════════════

def load_closed_trades(days: int = 90) -> pd.DataFrame:
    """Load all closed trades with P&L from decisions table."""
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    conn  = _conn()
    try:
        df = pd.read_sql_query("""
            SELECT d.id, d.symbol, d.signal, d.score, d.action,
                   d.entry_price, d.exit_price, d.outcome, d.pnl_pct,
                   d.timestamp, d.closed_at
            FROM decisions d
            WHERE d.action='TAKEN' AND d.outcome IS NOT NULL
              AND d.timestamp >= ?
            ORDER BY d.timestamp
        """, conn, params=(since,))
    except Exception as e:
        df = pd.DataFrame()
    conn.close()
    return df

def load_equity_curve(days: int = 90) -> pd.Series:
    """
    Reconstruct daily equity curve from trade P&L.
    Priority:
      1. live_fills table (real fills synced from Indodax) — most accurate
      2. decisions JOIN trades (actual size estimation)
      3. pnl_pct × starting_equity approximation (fallback)
    """
    start_eq = _funded_capital_idr()
    since    = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    conn     = _conn()

    # ── Priority 1: live_fills (real exchange data) ────────────
    try:
        df_fills = pd.read_sql_query("""
            SELECT date(datetime(trade_time, 'unixepoch')) AS date,
                   type, total_idr, fee_idr
            FROM live_fills
            WHERE datetime(trade_time, 'unixepoch') >= ?
            ORDER BY trade_time
        """, conn, params=(since[:10],))
        if not df_fills.empty:
            # P&L per day: sum(sells) - sum(buys) - sum(fees)
            df_fills["signed"] = df_fills.apply(
                lambda r: r["total_idr"] if r["type"] == "sell"
                          else -r["total_idr"], axis=1
            ) - df_fills["fee_idr"].fillna(0)
            daily_pnl = df_fills.groupby("date")["signed"].sum()
            daily_pnl.index = pd.to_datetime(daily_pnl.index).date
            conn.close()
            equity = daily_pnl.cumsum() + start_eq
            return equity
    except Exception:
        pass  # Table doesn't exist yet (paper mode or first run)

    try:
        # ── Priority 2: decisions JOIN trades ─────────────────
        df = pd.read_sql_query("""
            SELECT d.closed_at, d.pnl_pct,
                   COALESCE(t.total_idr, 0) AS trade_idr
            FROM decisions d
            LEFT JOIN trades t ON t.pair LIKE (d.symbol || '%')
                               AND ABS(strftime('%s', t.timestamp) -
                                       strftime('%s', d.timestamp)) < 300
            WHERE d.action='TAKEN' AND d.outcome IS NOT NULL
              AND d.timestamp >= ?
            ORDER BY d.closed_at
        """, conn, params=(since,))
    except Exception:
        df = pd.DataFrame()
    conn.close()

    if df.empty:
        return pd.Series([start_eq], index=[datetime.now().date()])

    df["date"] = pd.to_datetime(df["closed_at"]).dt.date

    # Use actual position size when available; else fall back to pct × 5% capital
    df["position_idr"] = df["trade_idr"].where(df["trade_idr"] > 0, start_eq * 0.05)
    df["pnl_idr"]      = df["pnl_pct"] / 100.0 * df["position_idr"]

    daily_pnl = df.groupby("date")["pnl_idr"].sum()
    equity    = daily_pnl.cumsum() + start_eq
    return equity


# ═══════════════════════════════════════════════════════════
# SECTION 2 — CORE METRICS
# ═══════════════════════════════════════════════════════════

def calc_returns(equity: pd.Series) -> pd.Series:
    return equity.pct_change().dropna()

def calc_sharpe(returns: pd.Series, risk_free: float = None) -> float:
    """
    Sharpe Ratio = (mean_return - risk_free) / std_return × sqrt(252)
    Annualized. >1 = acceptable, >2 = excellent.
    """
    if returns.empty or returns.std() == 0:
        return 0.0
    rf   = risk_free or RISK_FREE
    mean = returns.mean() - rf
    std  = returns.std()
    return round(float(mean / std * math.sqrt(252)), 3)

def calc_sortino(returns: pd.Series, risk_free: float = None) -> float:
    """
    Sortino Ratio — like Sharpe but only penalises downside volatility.
    Better metric for skewed return distributions (crypto).
    """
    if returns.empty:
        return 0.0
    rf          = risk_free or RISK_FREE
    excess      = returns - rf
    downside    = returns[returns < 0]
    downside_std = downside.std() if not downside.empty else 1e-9
    return round(float(excess.mean() / downside_std * math.sqrt(252)), 3)

def calc_max_drawdown(equity: pd.Series) -> dict:
    """
    Maximum Drawdown = (peak - trough) / peak
    Also returns time underwater (days spent below previous peak).
    """
    if equity.empty:
        return {"mdd_pct": 0, "mdd_idr": 0, "peak": 0, "trough": 0,
                "days_underwater": 0, "recovery_factor": 0}

    cummax = equity.cummax()
    dd     = (equity - cummax) / cummax
    mdd    = float(dd.min())

    # Peak and trough values
    peak_idx  = equity[:dd.idxmin()].idxmax()
    peak_val  = float(equity[peak_idx])
    trough_val = float(equity[dd.idxmin()])

    # Time underwater
    underwater     = (dd < 0).sum()
    last_peak_pct  = float(dd.iloc[-1])

    # Recovery factor = total return / max drawdown
    total_ret = (float(equity.iloc[-1]) - float(equity.iloc[0])) / float(equity.iloc[0])
    rec_factor = total_ret / abs(mdd) if mdd != 0 else 0

    return {
        "mdd_pct":         round(mdd * 100, 2),       # negative = drawdown
        "mdd_idr":         round(peak_val - trough_val, 0),
        "peak":            round(peak_val, 0),
        "trough":          round(trough_val, 0),
        "days_underwater": int(underwater),
        "current_dd_pct":  round(last_peak_pct * 100, 2),
        "recovery_factor": round(rec_factor, 3),
    }

def calc_profit_factor(df: pd.DataFrame) -> float:
    """
    Profit Factor = Gross Profit / Gross Loss
    >1.5 = good, >2.0 = excellent.
    """
    if df.empty or "pnl_pct" not in df.columns:
        return 0.0
    wins   = df[df["pnl_pct"] > 0]["pnl_pct"].sum()
    losses = df[df["pnl_pct"] < 0]["pnl_pct"].abs().sum()
    return round(float(wins / losses) if losses > 0 else float("inf"), 3)

def calc_expectancy(df: pd.DataFrame) -> dict:
    """
    Expectancy = (win_rate × avg_win) - (loss_rate × avg_loss)
    Positive expectancy = edge exists.
    """
    if df.empty or "pnl_pct" not in df.columns:
        return {"expectancy": 0, "avg_win": 0, "avg_loss": 0, "win_rate": 0}

    total   = len(df)
    wins    = df[df["pnl_pct"] > 0]
    losses  = df[df["pnl_pct"] < 0]

    win_rate   = len(wins) / total if total > 0 else 0
    avg_win    = float(wins["pnl_pct"].mean())  if not wins.empty   else 0
    avg_loss   = float(losses["pnl_pct"].abs().mean()) if not losses.empty else 0
    expectancy = (win_rate * avg_win) - ((1 - win_rate) * avg_loss)

    return {
        "expectancy":  round(expectancy, 4),   # positive = edge
        "avg_win_pct": round(avg_win, 2),
        "avg_loss_pct":round(avg_loss, 2),
        "win_rate":    round(win_rate * 100, 1),
        "loss_rate":   round((1 - win_rate) * 100, 1),
        "rr_ratio":    round(avg_win / avg_loss, 2) if avg_loss > 0 else 0,
    }

def calc_win_stats(df: pd.DataFrame) -> dict:
    """Detailed win/loss breakdown."""
    if df.empty:
        return {"total":0,"wins":0,"losses":0,"win_rate":0,"avg_hold_hrs":0}
    wins   = len(df[df["outcome"]=="WIN"])
    losses = len(df[df["outcome"]=="LOSS"])
    total  = len(df)
    try:
        df["hold_hrs"] = (pd.to_datetime(df["closed_at"]) -
                         pd.to_datetime(df["timestamp"])).dt.total_seconds() / 3600
        avg_hold = float(df["hold_hrs"].mean())
    except Exception as e:
        from aria_monitor import error_log_to_db
        error_log_to_db('aria_analytics', 'calc_hold_time', e)
        avg_hold = 0
    return {
        "total":        total,
        "wins":         wins,
        "losses":       losses,
        "win_rate":     round(wins/total*100, 1) if total else 0,
        "avg_hold_hrs": round(avg_hold, 1),
    }

# ═══════════════════════════════════════════════════════════
# SECTION 3 — RISK OF RUIN
# ═══════════════════════════════════════════════════════════

def estimate_risk_of_ruin(
    win_rate:   float,
    avg_win:    float,
    avg_loss:   float,
    risk_pct:   float = 1.5,     # % risked per trade
    ruin_pct:   float = 50.0,    # Ruin = losing 50% of equity
    n_sim:      int   = 1000,
) -> dict:
    """
    Monte Carlo simulation to estimate probability of 50% drawdown.
    Uses historical win_rate, avg_win, avg_loss from recent trades.
    """
    if win_rate <= 0 or avg_win <= 0 or avg_loss <= 0:
        return {"ruin_probability": 0.0, "simulations": n_sim, "note": "Insufficient data"}

    ruin_count = 0
    ruin_threshold = 1.0 - ruin_pct / 100  # 0.50 = ruin

    for _ in range(n_sim):
        equity_factor = 1.0
        for _ in range(200):  # Simulate 200 trades
            if np.random.random() < win_rate:
                equity_factor *= (1 + avg_win / 100)
            else:
                equity_factor *= (1 - avg_loss / 100)
            if equity_factor <= ruin_threshold:
                ruin_count += 1
                break

    probability = ruin_count / n_sim
    return {
        "ruin_probability": round(probability * 100, 2),
        "win_rate":         round(win_rate * 100, 1),
        "avg_win_pct":      round(avg_win, 2),
        "avg_loss_pct":     round(avg_loss, 2),
        "simulations":      n_sim,
        "risk_level":       "LOW" if probability < 0.05 else
                            "MEDIUM" if probability < 0.15 else "HIGH",
    }

# ═══════════════════════════════════════════════════════════
# SECTION 4 — ROLLING WINDOW & REGIME DETECTION
# ═══════════════════════════════════════════════════════════

def rolling_performance(equity: pd.Series, window: int = 14) -> dict:
    """
    Rolling Sharpe and drawdown to detect edge degradation.
    If rolling Sharpe < 0 for 7 consecutive days → switch to conservative mode.
    """
    if len(equity) < window + 1:
        return {"status": "INSUFFICIENT_DATA", "days": len(equity)}

    returns         = calc_returns(equity)
    roll_sharpe     = returns.rolling(window).apply(
        lambda r: (r.mean() / r.std() * math.sqrt(252)) if r.std() > 0 else 0
    )
    roll_dd_series  = equity.rolling(window).apply(
        lambda e: float(((e[-1] - e.max()) / e.max()) * 100)
    )

    current_sharpe  = float(roll_sharpe.iloc[-1]) if not roll_sharpe.empty else 0
    current_dd      = float(roll_dd_series.iloc[-1]) if not roll_dd_series.empty else 0

    # Consecutive negative Sharpe count
    neg_sharpe_streak = 0
    for val in roll_sharpe.iloc[::-1]:
        if val < 0:
            neg_sharpe_streak += 1
        else:
            break

    risk_level = "NORMAL"
    if neg_sharpe_streak >= 7:
        risk_level = "EDGE_DEGRADED"   # → reduce risk per trade
    elif current_sharpe < 0.5:
        risk_level = "CAUTIOUS"

    return {
        "status":             risk_level,
        "rolling_sharpe":     round(current_sharpe, 3),
        "rolling_dd_pct":     round(current_dd, 2),
        "neg_sharpe_streak":  neg_sharpe_streak,
        "recommendation":     _risk_recommendation(risk_level, neg_sharpe_streak),
    }

def _risk_recommendation(risk_level: str, streak: int) -> str:
    if risk_level == "EDGE_DEGRADED":
        return f"⚠️ Edge degraded ({streak} hari Sharpe negatif) — turunkan risk% per trade ke 0.5%"
    elif risk_level == "CAUTIOUS":
        return "Performa lemah — pertahankan ukuran posisi konservatif"
    return "Performa normal — lanjutkan strategi"

# ═══════════════════════════════════════════════════════════
# SECTION 5 — WALK-FORWARD EVALUATION (Simplified)
# ═══════════════════════════════════════════════════════════

def walk_forward_eval(df: pd.DataFrame, train_days: int = 14, test_days: int = 7) -> list:
    """
    Split historical trades into train/test windows.
    Compare in-sample vs out-of-sample performance.
    If OOS performance << IS performance → overfitting risk.
    """
    results = []
    if df.empty or len(df) < train_days:
        return results

    df["date"] = pd.to_datetime(df["timestamp"]).dt.date
    df_sorted  = df.sort_values("date")
    all_dates  = sorted(df_sorted["date"].unique())

    i = 0
    while i + train_days + test_days <= len(all_dates):
        train_end   = all_dates[i + train_days - 1]
        test_start  = all_dates[i + train_days]
        test_end    = all_dates[min(i + train_days + test_days - 1, len(all_dates) - 1)]

        train_df = df_sorted[df_sorted["date"] <= train_end]
        test_df  = df_sorted[(df_sorted["date"] >= test_start) & (df_sorted["date"] <= test_end)]

        train_exp = calc_expectancy(train_df)
        test_exp  = calc_expectancy(test_df)

        overfitting_flag = (
            train_exp["expectancy"] > 0.05 and
            test_exp["expectancy"]  < -0.01
        )

        results.append({
            "train_end":          str(train_end),
            "test_end":           str(test_end),
            "train_expectancy":   train_exp["expectancy"],
            "test_expectancy":    test_exp["expectancy"],
            "train_winrate":      train_exp["win_rate"],
            "test_winrate":       test_exp["win_rate"],
            "overfitting_signal": overfitting_flag,
        })
        i += test_days

    return results

# ═══════════════════════════════════════════════════════════
# SECTION 6 — FULL REPORT
# ═══════════════════════════════════════════════════════════

def generate_analytics_report(days: int = 30) -> dict:
    """Generate complete performance analytics report."""
    df     = load_closed_trades(days)
    equity = load_equity_curve(days)
    ret    = calc_returns(equity)

    win_stats = calc_win_stats(df)
    exp       = calc_expectancy(df)
    pf        = calc_profit_factor(df)
    sharpe    = calc_sharpe(ret)
    sortino   = calc_sortino(ret)
    mdd       = calc_max_drawdown(equity)
    rolling   = rolling_performance(equity)
    wf_eval   = walk_forward_eval(df)
    ror       = estimate_risk_of_ruin(
        win_rate = exp["win_rate"] / 100,
        avg_win  = exp["avg_win_pct"],
        avg_loss = exp["avg_loss_pct"],
    )

    # Performance grade
    grade = _grade_performance(sharpe, exp["expectancy"], mdd["mdd_pct"], pf)

    report = {
        "period_days":    days,
        "generated_at":   datetime.now(timezone.utc).isoformat(),
        "grade":          grade,
        "summary":        win_stats,
        "expectancy":     exp,
        "profit_factor":  pf,
        "sharpe":         sharpe,
        "sortino":        sortino,
        "max_drawdown":   mdd,
        "rolling":        rolling,
        "risk_of_ruin":   ror,
        "walk_forward":   wf_eval[-3:] if wf_eval else [],  # Last 3 windows
    }

    _save_analytics_to_db(report)
    return report

def _grade_performance(sharpe, expectancy, mdd_pct, pf) -> str:
    score = 0
    if sharpe    >= 2.0:  score += 3
    elif sharpe  >= 1.0:  score += 2
    elif sharpe  >= 0.5:  score += 1
    if expectancy > 0.05: score += 3
    elif expectancy > 0:  score += 1
    if abs(mdd_pct) < 10: score += 2
    elif abs(mdd_pct) < 20: score += 1
    if pf >= 2.0:         score += 2
    elif pf >= 1.5:       score += 1

    if score >= 9:  return "A+ (Excellent)"
    if score >= 7:  return "A (Very Good)"
    if score >= 5:  return "B (Good)"
    if score >= 3:  return "C (Average)"
    return "D (Below Average — review strategy)"

def _save_analytics_to_db(report: dict):
    conn = _conn()
    cur  = conn.cursor()
    try:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS analytics_reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                period_days INTEGER, grade TEXT,
                sharpe REAL, sortino REAL, win_rate REAL,
                profit_factor REAL, expectancy REAL, mdd_pct REAL,
                risk_of_ruin REAL, rolling_status TEXT,
                full_json TEXT, generated_at TEXT
            )
        """)
        cur.execute("""
            INSERT INTO analytics_reports
            (period_days, grade, sharpe, sortino, win_rate, profit_factor,
             expectancy, mdd_pct, risk_of_ruin, rolling_status, full_json, generated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            report["period_days"],
            report["grade"],
            report["sharpe"],
            report["sortino"],
            report["summary"]["win_rate"],
            report["profit_factor"],
            report["expectancy"]["expectancy"],
            report["max_drawdown"]["mdd_pct"],
            report["risk_of_ruin"]["ruin_probability"],
            report["rolling"]["status"],
            json.dumps(report, default=str, ensure_ascii=True),
            report["generated_at"],
        ))
        conn.commit()
    except Exception as e:
        print(f"  [ANALYTICS] ⚠️  DB save error: {e}")
    conn.close()

def get_latest_analytics() -> dict:
    """Retrieve most recent analytics report from DB."""
    conn = _conn()
    try:
        cur = conn.cursor()
        # Ensure table exists before querying (first run may not have it yet)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS analytics_reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                period_days INTEGER, grade TEXT,
                sharpe REAL, sortino REAL, win_rate REAL,
                profit_factor REAL, expectancy REAL, mdd_pct REAL,
                risk_of_ruin REAL, rolling_status TEXT,
                full_json TEXT, generated_at TEXT
            )
        """)
        cur.execute("SELECT full_json FROM analytics_reports ORDER BY id DESC LIMIT 1")
        row = cur.fetchone()
        if row:
            return json.loads(row[0])
    except Exception as e:
        from aria_monitor import error_log_to_db
        error_log_to_db('aria_analytics', 'get_latest_analytics', e)
    finally:
        conn.close()
    return {}

def format_report_text(r: dict) -> str:
    """Format analytics report for Telegram / learning output."""
    s = r.get("summary", {})
    e = r.get("expectancy", {})
    d = r.get("max_drawdown", {})
    ror = r.get("risk_of_ruin", {})
    roll = r.get("rolling", {})
    return f"""
📊 ARIA PERFORMANCE ANALYTICS ({r.get('period_days',30)} hari)
Grade: {r.get('grade','—')}

📈 Trade Stats
  Total : {s.get('total',0)} | Win: {s.get('wins',0)} | Loss: {s.get('losses',0)}
  Win Rate: {s.get('win_rate',0)}% | Hold avg: {s.get('avg_hold_hrs',0):.1f}h

💰 Edge
  Expectancy   : {e.get('expectancy',0):+.4f} ({'✅' if e.get('expectancy',0) > 0 else '❌'})
  Avg Win      : +{e.get('avg_win_pct',0):.2f}%
  Avg Loss     : -{e.get('avg_loss_pct',0):.2f}%
  R:R Ratio    : {e.get('rr_ratio',0):.2f}
  Profit Factor: {r.get('profit_factor',0):.2f}

📉 Risk
  Sharpe       : {r.get('sharpe',0):.3f} {'✅' if r.get('sharpe',0) >= 1 else '⚠️'}
  Sortino      : {r.get('sortino',0):.3f}
  Max Drawdown : {d.get('mdd_pct',0):.2f}%
  Days Underwater: {d.get('days_underwater',0)}
  Risk of Ruin : {ror.get('ruin_probability',0):.1f}% [{ror.get('risk_level','?')}]

🔄 Rolling ({roll.get('rolling_sharpe',0):.2f} Sharpe)
  {roll.get('recommendation','—')}
""".strip()

if __name__ == "__main__":
    r = generate_analytics_report(30)
    print(format_report_text(r))
