# â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•
# ARIA â€” Daily Learning System
# Track decisions, measure accuracy, generate daily reports
# Reference: 01_SYSTEM_PROMPT.md â€” Learning & Adaptation System
# â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•
import os
import json
import sqlite3
from datetime import datetime, timezone, date, timedelta
from dotenv import load_dotenv

load_dotenv()
DB_PATH = os.getenv("DB_PATH", "aria.db")
WIB_TZ = timezone(timedelta(hours=7))


def now_wib() -> datetime:
    return datetime.now(WIB_TZ)


def _to_float(value, default=0.0) -> float:
    try:
        return float(value)
    except Exception:
        return float(default)


def _to_int(value, default=0) -> int:
    try:
        return int(value)
    except Exception:
        return int(default)

# â”€â”€ DB Access â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
def _conn():
    return sqlite3.connect(DB_PATH)


def _ensure_learning_tables(cur):
    cur.execute("""
        CREATE TABLE IF NOT EXISTS decisions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT, signal TEXT, score INTEGER, action TEXT,
            reasoning TEXT, signals_fired TEXT, entry_price REAL,
            exit_price REAL, outcome TEXT, pnl_pct REAL,
            timestamp TEXT, closed_at TEXT
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS learning_reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT, total_trades INTEGER,
            wins INTEGER, losses INTEGER,
            win_rate REAL, net_pnl_idr REAL,
            deployment_ratio REAL,
            api_anomaly_score REAL,
            tuning_action TEXT,
            report_text TEXT, generated_at TEXT
        )
    """)
    for stmt in (
        "ALTER TABLE learning_reports ADD COLUMN deployment_ratio REAL",
        "ALTER TABLE learning_reports ADD COLUMN api_anomaly_score REAL",
        "ALTER TABLE learning_reports ADD COLUMN tuning_action TEXT",
    ):
        try:
            cur.execute(stmt)
        except Exception:
            pass
    cur.execute("""
        CREATE TABLE IF NOT EXISTS execution_reviews (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT,
            side TEXT,
            lane TEXT,
            decision TEXT,
            score INTEGER,
            probability REAL,
            edge_gross_bps REAL,
            edge_net_bps REAL,
            fee_drag_bps REAL,
            spread_pct REAL,
            slippage_pct REAL,
            execution_score REAL,
            orderbook_imbalance REAL,
            quality_flags TEXT,
            reasoning TEXT,
            timestamp TEXT
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS trade_attributions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pair TEXT,
            symbol TEXT,
            buy_trade_id INTEGER,
            sell_trade_id INTEGER,
            buy_ts TEXT,
            sell_ts TEXT,
            hold_minutes REAL,
            buy_price REAL,
            sell_price REAL,
            buy_total_idr REAL,
            sell_total_idr REAL,
            gross_pnl_idr REAL,
            estimated_fee_idr REAL,
            net_pnl_idr REAL,
            pnl_pct REAL,
            classification TEXT,
            notes TEXT,
            created_at TEXT,
            UNIQUE(buy_trade_id, sell_trade_id)
        )
    """)


def ensure_learning_db() -> bool:
    """Create learning/report tables eagerly so runtime loops fail soft."""
    conn = _conn()
    try:
        cur = conn.cursor()
        _ensure_learning_tables(cur)
        conn.commit()
        return True
    finally:
        conn.close()


def _fmt_wib_ts(ts: str | None) -> str | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts).astimezone(WIB_TZ).strftime("%Y-%m-%d %H:%M:%S WIB")
    except Exception:
        return ts


def get_session_scan_status(
    session_date: str | None = None,
    cutoff_hour: int = 15,
    cutoff_minute: int = 30,
) -> dict:
    """
    Report whether a session has scan activity before cutoff.
    This prevents classifying a missing session as bearish market behavior.
    """
    session_day = session_date or now_wib().date().isoformat()
    now_local = now_wib()
    cutoff_passed = (
        session_day < now_local.date().isoformat()
        or (session_day == now_local.date().isoformat() and (now_local.hour, now_local.minute) >= (cutoff_hour, cutoff_minute))
    )
    cutoff_time = f"{cutoff_hour:02d}:{cutoff_minute:02d}:00"

    conn = _conn()
    cur = conn.cursor()
    try:
        total_row = cur.execute("""
            SELECT COUNT(*), MIN(timestamp), MAX(timestamp)
            FROM scan_metrics
            WHERE date(datetime(timestamp, '+7 hours')) = ?
        """, (session_day,)).fetchone() or (0, None, None)
        cutoff_row = cur.execute("""
            SELECT COUNT(*), MIN(timestamp), MAX(timestamp)
            FROM scan_metrics
            WHERE date(datetime(timestamp, '+7 hours')) = ?
              AND time(datetime(timestamp, '+7 hours')) <= ?
        """, (session_day, cutoff_time)).fetchone() or (0, None, None)
    except Exception as e:
        from aria_monitor import error_log_to_db
        error_log_to_db('aria_learning', 'get_session_scan_status', e)
        return {
            "date": session_day,
            "cutoff_wib": f"{cutoff_hour:02d}:{cutoff_minute:02d}",
            "cutoff_passed": cutoff_passed,
            "status": "UNKNOWN",
            "note": "Session status unavailable; scan_metrics query failed.",
            "scan_count_day": 0,
            "scan_count_before_cutoff": 0,
            "first_scan_wib": None,
            "last_scan_wib": None,
            "first_scan_before_cutoff_wib": None,
            "last_scan_before_cutoff_wib": None,
        }
    finally:
        conn.close()

    scan_count_day = _to_int(total_row[0], 0)
    scan_count_before_cutoff = _to_int(cutoff_row[0], 0)
    first_scan = total_row[1]
    last_scan = total_row[2]
    first_before_cutoff = cutoff_row[1]
    last_before_cutoff = cutoff_row[2]

    status = "ACTIVE"
    note = "Session has scan activity before cutoff."
    if scan_count_before_cutoff <= 0:
        if cutoff_passed:
            status = "NO_ACTIVE_SESSION"
            if scan_count_day > 0 and first_scan:
                note = (
                    f"No scan before {cutoff_hour:02d}:{cutoff_minute:02d} WIB; "
                    f"first scan started later at {_fmt_wib_ts(first_scan)}."
                )
            else:
                note = f"No scan_metrics recorded before {cutoff_hour:02d}:{cutoff_minute:02d} WIB."
        else:
            status = "AWAITING_CUTOFF"
            note = f"Cutoff {cutoff_hour:02d}:{cutoff_minute:02d} WIB not reached yet."

    return {
        "date": session_day,
        "cutoff_wib": f"{cutoff_hour:02d}:{cutoff_minute:02d}",
        "cutoff_passed": cutoff_passed,
        "status": status,
        "note": note,
        "scan_count_day": scan_count_day,
        "scan_count_before_cutoff": scan_count_before_cutoff,
        "first_scan_wib": _fmt_wib_ts(first_scan),
        "last_scan_wib": _fmt_wib_ts(last_scan),
        "first_scan_before_cutoff_wib": _fmt_wib_ts(first_before_cutoff),
        "last_scan_before_cutoff_wib": _fmt_wib_ts(last_before_cutoff),
    }

# â”€â”€ Record a Decision â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
def record_decision(
    symbol:       str,
    signal:       str,       # BUY / SELL / WATCH / SKIP
    score:        int,
    action:       str,       # TAKEN / SKIPPED
    reasoning:    str,
    signals_fired: dict,     # {signal_name: score}
    entry_price:  float = 0,
):
    """Save every ARIA decision to DB for later accuracy measurement."""
    conn = _conn()
    cur  = conn.cursor()
    _ensure_learning_tables(cur)
    cur.execute("""
        INSERT INTO decisions (symbol, signal, score, action, reasoning, signals_fired, entry_price, timestamp)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        symbol.upper(), signal, score, action, reasoning,
        json.dumps(signals_fired, ensure_ascii=True), entry_price,
        datetime.now(timezone.utc).isoformat()
    ))
    conn.commit()
    conn.close()

def update_decision_outcome(decision_id: int, exit_price: float, pnl_pct: float):
    """Update a decision with the final outcome when trade closes."""
    outcome = "WIN" if pnl_pct > 0 else "LOSS"
    conn = _conn()
    cur  = conn.cursor()
    cur.execute("""
        UPDATE decisions SET exit_price=?, outcome=?, pnl_pct=?, closed_at=?
        WHERE id=?
    """, (exit_price, outcome, pnl_pct, datetime.now(timezone.utc).isoformat(), decision_id))
    conn.commit()
    conn.close()


def record_execution_review(
    symbol: str,
    side: str,
    lane: str,
    decision: str,
    score: int = 0,
    probability: float = 0.0,
    edge_gross_bps: float = 0.0,
    edge_net_bps: float = 0.0,
    fee_drag_bps: float = 0.0,
    spread_pct: float = 0.0,
    slippage_pct: float = 0.0,
    execution_score: float = 0.0,
    orderbook_imbalance: float = 1.0,
    quality_flags: list | tuple | None = None,
    reasoning: str = "",
):
    """Persist a fee/execution-aware review of each trade decision."""
    conn = _conn()
    cur = conn.cursor()
    _ensure_learning_tables(cur)
    cur.execute("""
        INSERT INTO execution_reviews (
            symbol, side, lane, decision, score, probability,
            edge_gross_bps, edge_net_bps, fee_drag_bps,
            spread_pct, slippage_pct, execution_score, orderbook_imbalance,
            quality_flags, reasoning, timestamp
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        str(symbol or "").upper(),
        str(side or "").upper(),
        str(lane or "FULL").upper(),
        str(decision or "UNKNOWN").upper(),
        _to_int(score, 0),
        _to_float(probability, 0.0),
        _to_float(edge_gross_bps, 0.0),
        _to_float(edge_net_bps, 0.0),
        _to_float(fee_drag_bps, 0.0),
        _to_float(spread_pct, 0.0),
        _to_float(slippage_pct, 0.0),
        _to_float(execution_score, 0.0),
        _to_float(orderbook_imbalance, 1.0),
        json.dumps(list(quality_flags or []), ensure_ascii=True),
        str(reasoning or "")[:300],
        datetime.now(timezone.utc).isoformat(),
    ))
    conn.commit()
    conn.close()


def reconcile_trade_attributions(
    lookback_days: int = 7,
    estimated_fee_pct_per_side: float = 0.003,
) -> dict:
    """
    Match realized BUY→SELL trade pairs and classify whether fees/churn or
    entry quality are the dominant issue.
    """
    since = (datetime.now(timezone.utc) - timedelta(days=lookback_days)).isoformat()
    conn = _conn()
    cur = conn.cursor()
    _ensure_learning_tables(cur)
    created = 0
    try:
        cur.execute("""
            SELECT id, pair, price, total_idr, timestamp
            FROM trades
            WHERE type='BUY' AND status != 'FAILED' AND timestamp >= ?
            ORDER BY timestamp ASC, id ASC
        """, (since,))
        buys = cur.fetchall()
        for buy_id, pair, buy_price, buy_total_idr, buy_ts in buys:
            pair = str(pair or "").upper()
            symbol = pair.replace("IDR", "")
            cur.execute("""
                SELECT 1 FROM trade_attributions WHERE buy_trade_id = ?
            """, (buy_id,))
            if cur.fetchone():
                continue
            cur.execute("""
                SELECT id, price, total_idr, timestamp
                FROM trades
                WHERE pair = ? AND type='SELL' AND status != 'FAILED' AND timestamp >= ?
                  AND id NOT IN (SELECT sell_trade_id FROM trade_attributions WHERE sell_trade_id IS NOT NULL)
                ORDER BY timestamp ASC, id ASC
                LIMIT 1
            """, (pair, buy_ts))
            sell = cur.fetchone()
            if not sell:
                continue
            sell_id, sell_price, sell_total_idr, sell_ts = sell
            buy_price = _to_float(buy_price, 0.0)
            sell_price = _to_float(sell_price, 0.0)
            buy_total_idr = _to_float(buy_total_idr, 0.0)
            sell_total_idr = _to_float(sell_total_idr, 0.0)
            if buy_price <= 0 or sell_price <= 0 or buy_total_idr <= 0 or sell_total_idr <= 0:
                continue
            fee_idr = (buy_total_idr + sell_total_idr) * max(0.0, estimated_fee_pct_per_side)
            gross_pnl = sell_total_idr - buy_total_idr
            net_pnl = gross_pnl - fee_idr
            pnl_pct = ((sell_price - buy_price) / buy_price) * 100.0 if buy_price > 0 else 0.0
            try:
                hold_minutes = (datetime.fromisoformat(sell_ts) - datetime.fromisoformat(buy_ts)).total_seconds() / 60.0
            except Exception:
                hold_minutes = 0.0

            notes = []
            if gross_pnl <= 0:
                classification = "BAD_ENTRY_OR_EXIT"
                notes.append("gross_negative")
            elif net_pnl <= 0:
                classification = "FEE_CHURN"
                notes.append("fees_ate_edge")
            elif hold_minutes < 12 and pnl_pct >= 2.0:
                classification = "EARLY_EXIT"
                notes.append("fast_exit_after_momentum")
            elif net_pnl > fee_idr * 1.5:
                classification = "GOOD_EDGE"
                notes.append("net_edge_survived_fees")
            else:
                classification = "NEUTRAL"
                notes.append("small_edge")

            cur.execute("""
                INSERT OR IGNORE INTO trade_attributions (
                    pair, symbol, buy_trade_id, sell_trade_id,
                    buy_ts, sell_ts, hold_minutes,
                    buy_price, sell_price, buy_total_idr, sell_total_idr,
                    gross_pnl_idr, estimated_fee_idr, net_pnl_idr, pnl_pct,
                    classification, notes, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                pair, symbol, buy_id, sell_id,
                buy_ts, sell_ts, round(hold_minutes, 2),
                buy_price, sell_price, buy_total_idr, sell_total_idr,
                round(gross_pnl, 2), round(fee_idr, 2), round(net_pnl, 2), round(pnl_pct, 4),
                classification, ";".join(notes),
                datetime.now(timezone.utc).isoformat(),
            ))
            created += cur.rowcount or 0
        conn.commit()
    finally:
        conn.close()
    return {"created": created, "lookback_days": lookback_days}


def get_symbol_learning_bias(symbol: str, lookback_days: int = 5) -> dict:
    """
    Return a soft penalty/bonus from recent realized trade quality so the bot
    can avoid repeating fee-churn or repeated losing symbols.
    """
    sym = str(symbol or "").upper()
    since = (datetime.now(timezone.utc) - timedelta(days=lookback_days)).isoformat()
    conn = _conn()
    cur = conn.cursor()
    _ensure_learning_tables(cur)
    try:
        cur.execute("""
            SELECT COUNT(*),
                   COALESCE(SUM(CASE WHEN classification='FEE_CHURN' THEN 1 ELSE 0 END), 0),
                   COALESCE(SUM(CASE WHEN classification='BAD_ENTRY_OR_EXIT' THEN 1 ELSE 0 END), 0),
                   COALESCE(SUM(CASE WHEN classification='GOOD_EDGE' THEN 1 ELSE 0 END), 0),
                   COALESCE(AVG(net_pnl_idr), 0)
            FROM trade_attributions
            WHERE symbol = ? AND buy_ts >= ?
        """, (sym, since))
        row = cur.fetchone() or (0, 0, 0, 0, 0.0)
    finally:
        conn.close()

    total, fee_churn, bad, good, avg_net = row
    total = _to_int(total, 0)
    fee_churn = _to_int(fee_churn, 0)
    bad = _to_int(bad, 0)
    good = _to_int(good, 0)
    avg_net = _to_float(avg_net, 0.0)

    penalty_bps = 0
    notes = []
    if total >= 2 and fee_churn >= 2:
        penalty_bps += 12
        notes.append("recent_fee_churn")
    if total >= 2 and bad >= 2:
        penalty_bps += 18
        notes.append("recent_bad_roundtrips")
    if avg_net < 0:
        penalty_bps += 8
        notes.append("negative_avg_net")
    if good >= 2 and good > bad + fee_churn:
        penalty_bps = max(0, penalty_bps - 8)
        notes.append("good_edge_recovery")

    return {
        "symbol": sym,
        "lookback_days": lookback_days,
        "samples": total,
        "fee_churn": fee_churn,
        "bad_roundtrips": bad,
        "good_edge": good,
        "avg_net_pnl_idr": round(avg_net, 2),
        "penalty_bps": penalty_bps,
        "notes": notes,
    }

# â”€â”€ Signal Accuracy Analysis â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
def calc_signal_accuracy(days: int = 30) -> dict:
    """
    Calculate accuracy per signal type for the last N days.
    Returns dict: {signal_name: {total, wins, accuracy_pct}}
    """
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    conn  = _conn()
    cur   = conn.cursor()
    _ensure_learning_tables(cur)
    try:
        cur.execute("""
            SELECT signals_fired, outcome FROM decisions
            WHERE action='TAKEN' AND outcome IS NOT NULL AND timestamp >= ?
        """, (since,))
        rows = cur.fetchall()
    except Exception as e:
        from aria_monitor import error_log_to_db
        error_log_to_db('aria_learning', 'calc_signal_accuracy_query', e)
        rows = []
    conn.close()

    accuracy_map = {}
    for row in rows:
        try:
            fired   = json.loads(row[0] or "{}")
            outcome = row[1]
        except Exception:
            continue
        for sig_name in fired:
            if sig_name not in accuracy_map:
                accuracy_map[sig_name] = {"total": 0, "wins": 0}
            accuracy_map[sig_name]["total"] += 1
            if outcome == "WIN":
                accuracy_map[sig_name]["wins"] += 1

    for k, v in accuracy_map.items():
        v["accuracy_pct"] = round(v["wins"] / v["total"] * 100, 1) if v["total"] > 0 else 0

    return dict(sorted(accuracy_map.items(), key=lambda x: x[1]["accuracy_pct"], reverse=True))

# â”€â”€ Today's Trade Summary â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
def get_today_summary() -> dict:
    today_str = now_wib().date().isoformat()
    conn      = _conn()
    cur       = conn.cursor()
    _ensure_learning_tables(cur)

    # â”€â”€ Derive wins/losses from decisions table (has outcome column) â”€â”€
    try:
        cur.execute("""
            SELECT outcome FROM decisions
            WHERE action='TAKEN' AND outcome IS NOT NULL
              AND DATE(timestamp) = ?
        """, (today_str,))
        outcomes = [r[0] for r in cur.fetchall()]
    except Exception as e:
        from aria_monitor import error_log_to_db
        error_log_to_db('aria_learning', 'get_today_outcomes', e)
        outcomes = []

    wins   = outcomes.count("WIN")
    losses = outcomes.count("LOSS")
    total  = len(outcomes)

    # â”€â”€ Total trades today (including open / not yet closed) â”€â”€
    try:
        cur.execute("""
            SELECT COUNT(*) FROM trades WHERE DATE(timestamp) = ?
        """, (today_str,))
        row = cur.fetchone()
        total_trades = int(row[0]) if row else total
    except Exception as e:
        from aria_monitor import error_log_to_db
        error_log_to_db('aria_learning', 'get_today_trade_count', e)
        total_trades = total

    # â”€â”€ Current balance: live (Indodax) in LIVE mode, paper_balance in PAPER mode â”€â”€
    try:
        paper_mode = os.getenv("PAPER_TRADING", "true").lower() == "true"
        if paper_mode:
            cur.execute("SELECT value FROM paper_balance WHERE key='idr'")
            row = cur.fetchone()
            cur_idr = float(row[0]) if row else 500000
        else:
            from aria_trader import get_balance
            bal = get_balance()
            cur_idr = float(bal.get("idr", 0) or 0)
    except Exception as e:
        from aria_monitor import error_log_to_db
        error_log_to_db('aria_learning', 'get_today_balance', e)
        cur_idr = 0
    conn.close()
    session_status = get_session_scan_status(today_str)

    return {
        "date":        today_str,
        "total_trades":total_trades,
        "wins":        wins,
        "losses":      losses,
        "win_rate":    round(wins / total * 100, 1) if total > 0 else 0,
        "idr_balance": cur_idr,
        "session_status": session_status,
    }


def get_deployment_metrics() -> dict:
    """Return a consistent capital deployment view for reporting."""
    deployed_value = 0.0
    deployed_cost = 0.0
    active_positions = 0

    available_idr = 0.0
    live_equity = 0.0
    funded_capital = 0.0
    drawdown_real = 0.0
    drawdown_real_pct = 0.0
    try:
        paper_mode = os.getenv("PAPER_TRADING", "true").lower() == "true"
        if paper_mode:
            conn = _conn()
            cur = conn.cursor()
            try:
                cur.execute("""
                    SELECT pair,
                           COALESCE(SUM(CASE WHEN type='BUY'  AND status != 'FAILED' THEN total_idr ELSE 0 END), 0) -
                           COALESCE(SUM(CASE WHEN type='SELL' AND status != 'FAILED' THEN total_idr ELSE 0 END), 0) AS net_cost
                    FROM trades
                    GROUP BY pair
                """)
                for _, net_cost in cur.fetchall():
                    net_cost = _to_float(net_cost, 0)
                    if net_cost > 0:
                        active_positions += 1
                        deployed_value += net_cost
                        deployed_cost += net_cost
            finally:
                conn.close()
            available_idr = get_today_summary().get("idr_balance", 0)
            live_equity = max(available_idr + deployed_value, 0.0)
            funded_capital = live_equity
            top_assets = []
        else:
            from aria_trader import get_live_equity_snapshot
            snap = get_live_equity_snapshot()
            available_idr = _to_float(snap.get("available_idr", 0), 0.0)
            deployed_value = _to_float(snap.get("asset_value_idr", 0), 0.0)
            deployed_cost = _to_float(snap.get("cost_basis_idr", 0), 0.0)
            live_equity = _to_float(snap.get("live_equity_idr", 0), 0.0)
            funded_capital = _to_float(snap.get("funded_capital_idr", 0), 0.0)
            drawdown_real = _to_float(snap.get("drawdown_real_idr", 0), 0.0)
            drawdown_real_pct = _to_float(snap.get("drawdown_real_pct", 0), 0.0)
            active_positions = _to_int(snap.get("asset_count", 0), 0)
            top_assets = list((snap.get("assets", []) or [])[:5])
    except Exception as e:
        from aria_monitor import error_log_to_db
        error_log_to_db('aria_learning', 'get_deployment_balance', e)
        top_assets = []

    total_equity_basis = max(live_equity, 0.0)
    deployment_ratio = (deployed_value / total_equity_basis * 100.0) if total_equity_basis > 0 else 0.0
    return {
        "funded_capital_idr": round(funded_capital, 0),
        "deployed_value_idr": round(deployed_value, 0),
        "deployed_cost_idr": round(deployed_cost, 0),
        "cost_basis_idr": round(deployed_cost, 0),
        "available_idr": round(available_idr, 0),
        "trading_equity_idr": round(total_equity_basis, 0),
        "total_equity_basis_idr": round(total_equity_basis, 0),
        "capital_gap_idr": round(max(0.0, funded_capital - total_equity_basis), 0),
        "drawdown_real_idr": round(drawdown_real, 0),
        "drawdown_real_pct": round(drawdown_real_pct, 2),
        "equity_delta_idr": round(total_equity_basis - funded_capital, 0),
        "deployment_ratio_pct": round(deployment_ratio, 1),
        "idle_ratio_pct": round(max(0.0, 100.0 - deployment_ratio), 1),
        "active_positions": active_positions,
        "top_assets": top_assets,
    }

def get_api_anomaly_score(days: int = 1) -> dict:
    """Estimate API/exchange anomaly level from DB telemetry."""
    since_dt = datetime.now(timezone.utc) - timedelta(days=days)
    since_iso = since_dt.isoformat()
    scan_count = 0
    trader_errors = 0
    market_errors = 0
    scan_api_errors = 0
    failed_orders = 0
    guard_blocks = 0

    conn = _conn()
    cur = conn.cursor()
    try:
        cur.execute("""
            SELECT module, COUNT(*)
            FROM errors
            WHERE timestamp >= ?
            GROUP BY module
        """, (since_iso,))
        for module, count in cur.fetchall():
            if module == "aria_trader":
                trader_errors += _to_int(count, 0)
            elif module in ("aria_market", "aria_ws"):
                market_errors += _to_int(count, 0)

        cur.execute("""
            SELECT COALESCE(SUM(api_errors), 0), COUNT(*)
            FROM scan_metrics
            WHERE timestamp >= ?
        """, (since_iso,))
        row = cur.fetchone() or (0, 0)
        scan_api_errors = _to_int(row[0], 0)
        scan_count = _to_int(row[1], 0)

        cur.execute("""
            SELECT
                COALESCE(SUM(CASE WHEN status='FAILED' THEN 1 ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN reasoning LIKE '%Market guard blocked%' THEN 1 ELSE 0 END), 0)
            FROM trades
            WHERE timestamp >= ?
        """, (since_iso.replace("T", " ")[:19],))
        row = cur.fetchone() or (0, 0)
        failed_orders = _to_int(row[0], 0)
        guard_blocks = _to_int(row[1], 0)
    except Exception as e:
        from aria_monitor import error_log_to_db
        error_log_to_db('aria_learning', 'get_api_anomaly_score', e)
    finally:
        conn.close()

    weighted_events = (
        trader_errors * 4
        + market_errors * 2
        + scan_api_errors * 3
        + failed_orders * 3
        + guard_blocks * 2
    )
    raw_score = min(100.0, (weighted_events / max(1, scan_count)) * 20.0)
    status = "CLEAN"
    if raw_score >= 60:
        status = "HIGH"
    elif raw_score >= 30:
        status = "ELEVATED"
    return {
        "days": days,
        "score": round(raw_score, 1),
        "status": status,
        "scan_count": scan_count,
        "trader_errors": trader_errors,
        "market_errors": market_errors,
        "scan_api_errors": scan_api_errors,
        "failed_orders": failed_orders,
        "guard_blocks": guard_blocks,
    }


def compute_auto_tuning_state(lookback_days: int = 3) -> dict:
    """Compute small aggressiveness nudges from 3-day rolling win rate."""
    since = (datetime.now(timezone.utc) - timedelta(days=lookback_days)).isoformat()
    ensure_learning_db()
    conn = _conn()
    cur = conn.cursor()
    _ensure_learning_tables(cur)
    wins = 0
    total = 0
    try:
        cur.execute("""
            SELECT COUNT(*),
                   COALESCE(SUM(CASE WHEN outcome='WIN' THEN 1 ELSE 0 END), 0)
            FROM decisions
            WHERE action='TAKEN' AND outcome IS NOT NULL AND timestamp >= ?
        """, (since,))
        row = cur.fetchone() or (0, 0)
        total = _to_int(row[0], 0)
        wins = _to_int(row[1], 0)
    except Exception as e:
        from aria_monitor import error_log_to_db
        error_log_to_db('aria_learning', 'compute_auto_tuning_state', e)
    finally:
        conn.close()

    win_rate = (wins / total * 100.0) if total > 0 else 0.0
    deployment = get_deployment_metrics()
    anomaly = get_api_anomaly_score(min(lookback_days, 3))
    session_status = get_session_scan_status()

    base_buy = _to_int(os.getenv("BUY_SCORE_THRESHOLD", "60"), 60)
    base_conf = _to_int(os.getenv("MIN_CONFIDENCE_SCORE", "60"), 60)
    base_prob = _to_float(os.getenv("MIN_PROBABILITY", "0.55"), 0.55)

    action = "HOLD"
    reason = "Data rolling belum cukup untuk tuning."
    delta_buy = 0
    delta_conf = 0
    delta_prob = 0.0

    if session_status.get("status") == "NO_ACTIVE_SESSION":
        reason = (
            f"Tidak ada sesi aktif sebelum cutoff {session_status.get('cutoff_wib', '15:30')} WIB; "
            "threshold dipertahankan."
        )
    elif total >= 6:
        if anomaly["score"] >= 60 or win_rate < 45:
            action = "TIGHTEN"
            reason = "Win rate 3 hari melemah atau anomaly tinggi; entry diperketat."
            delta_buy = 4
            delta_conf = 4
            delta_prob = 0.05
        elif win_rate >= 60 and anomaly["score"] < 30 and deployment["deployment_ratio_pct"] < 70:
            action = "BOOST"
            reason = "Win rate 3 hari sehat dan modal masih under-deployed; aggressiveness dinaikkan ringan."
            delta_buy = -3
            delta_conf = -3
            delta_prob = -0.03
        else:
            reason = "Kondisi rolling netral; threshold dipertahankan."

    return {
        "lookback_days": lookback_days,
        "sample_trades": total,
        "wins": wins,
        "win_rate_3d": round(win_rate, 1),
        "action": action,
        "reason": reason,
        "base_buy_score_threshold": base_buy,
        "base_min_confidence_score": base_conf,
        "base_min_probability": round(base_prob, 3),
        "buy_score_threshold": max(45, min(75, base_buy + delta_buy)),
        "min_confidence_score": max(45, min(75, base_conf + delta_conf)),
        "min_probability": round(max(0.35, min(0.75, base_prob + delta_prob)), 3),
        "deployment_ratio_pct": deployment["deployment_ratio_pct"],
        "api_anomaly_score": anomaly["score"],
        "api_anomaly_status": anomaly["status"],
        "session_status": session_status,
    }

def reconcile_decision_outcomes(lookback_days: int = 7) -> dict:
    """
    Close open BUY decisions using realized SELL trades.
    Matching rule: first SELL after BUY timestamp for same symbol.
    """
    since = (datetime.now(timezone.utc) - timedelta(days=lookback_days)).isoformat()
    conn = _conn()
    cur = conn.cursor()
    _ensure_learning_tables(cur)
    updated = 0
    checked = 0
    try:
        cur.execute("""
            SELECT id, symbol, entry_price, timestamp
            FROM decisions
            WHERE signal='BUY' AND action='TAKEN'
              AND outcome IS NULL
              AND entry_price > 0
              AND timestamp >= ?
            ORDER BY id ASC
        """, (since,))
        rows = cur.fetchall()
        checked = len(rows)
        for decision_id, symbol, entry_price, buy_ts in rows:
            pair = f"{str(symbol).upper()}IDR"
            cur.execute("""
                SELECT price, timestamp
                FROM trades
                WHERE pair = ? AND type = 'SELL' AND status != 'FAILED'
                  AND timestamp >= ?
                ORDER BY timestamp ASC
                LIMIT 1
            """, (pair, buy_ts))
            sell = cur.fetchone()
            if not sell:
                continue
            exit_price = float(sell[0] or 0)
            if exit_price <= 0:
                continue
            pnl_pct = ((exit_price - float(entry_price)) / float(entry_price)) * 100.0
            outcome = "WIN" if pnl_pct > 0 else "LOSS"
            cur.execute("""
                UPDATE decisions
                SET exit_price=?, outcome=?, pnl_pct=?, closed_at=?
                WHERE id=?
            """, (
                exit_price, outcome, round(pnl_pct, 4),
                datetime.now(timezone.utc).isoformat(), decision_id
            ))
            updated += 1
        conn.commit()
    finally:
        conn.close()
    return {"checked": checked, "updated": updated}

def generate_session_learning_points(today_summary: dict, signal_accuracy: dict) -> str:
    """Short end-session learning points for operational loop."""
    points = []
    wr = float(today_summary.get("win_rate", 0) or 0)
    total = int(today_summary.get("total_trades", 0) or 0)
    deployment = today_summary.get("deployment", {}) or {}
    anomaly = today_summary.get("api_anomaly", {}) or {}
    tuning = today_summary.get("auto_tuning", {}) or {}
    session_status = today_summary.get("session_status", {}) or {}
    if session_status.get("status") == "NO_ACTIVE_SESSION":
        points.append(
            f"1. Tidak ada sesi aktif sebelum cutoff {session_status.get('cutoff_wib', '15:30')} WIB; "
            "jangan baca ini sebagai market bearish."
        )
    elif total < 5:
        points.append("1. Sampel trade masih kecil, fokus tambah data valid sebelum ubah parameter besar.")
    elif wr < 45:
        points.append("1. Win rate rendah, naikkan selektivitas entry (score/probability) dan kurangi churn sell.")
    elif wr >= 60:
        points.append("1. Edge harian sehat, pertahankan parameter inti dan hindari over-tuning.")
    else:
        points.append("1. Performa netral, prioritaskan stabilitas eksekusi dan kualitas sinyal.")

    if signal_accuracy:
        best = max(signal_accuracy.items(), key=lambda x: x[1].get("accuracy_pct", 0))
        worst = min(signal_accuracy.items(), key=lambda x: x[1].get("accuracy_pct", 0))
        points.append(
            f"2. Sinyal terkuat: {best[0]} ({best[1].get('accuracy_pct',0)}%), "
            f"terlemah: {worst[0]} ({worst[1].get('accuracy_pct',0)}%)."
        )
    else:
        points.append("2. Akurasi sinyal belum cukup data, lanjutkan pengumpulan outcome.")

    if deployment:
        points.append(
            f"3. Deployment ratio modal {deployment.get('deployment_ratio_pct', 0):.1f}% "
            f"| funded Rp {deployment.get('funded_capital_idr', 0):,.0f} "
            f"| trading Rp {deployment.get('trading_equity_idr', 0):,.0f} "
            f"| drawdown riil Rp {deployment.get('drawdown_real_idr', 0):,.0f} "
            f"({deployment.get('drawdown_real_pct', 0):.2f}%)."
        )
    else:
        points.append("3. Cek kembali rasio BUY:SELL sesi ini agar modal tetap produktif tapi risiko terjaga.")
    if anomaly:
        points.append(
            f"4. API anomaly score {anomaly.get('score', 0):.1f}/100 "
            f"({anomaly.get('status', 'CLEAN')})."
        )
    if tuning:
        points.append(
            f"5. Auto-tuning {tuning.get('action', 'HOLD')} | "
            f"BUY>={tuning.get('buy_score_threshold', '-')}, "
            f"CONF>={tuning.get('min_confidence_score', '-')}, "
            f"P>={tuning.get('min_probability', '-')}"
        )
    return "\n".join(points)

# â”€â”€ Generate Daily Learning Report â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
def generate_daily_report(
    signal_accuracy: dict,
    today_summary:   dict,
    claude_client    = None,   # Optional Anthropic client for AI analysis
    deployment_metrics: dict = None,
    api_metrics: dict = None,
    auto_tuning: dict = None,
) -> str:
    """
    Generate ARIA daily learning report.
    Format matches 01_SYSTEM_PROMPT.md Daily Report template.
    """
    today   = today_summary["date"]
    total   = today_summary["total_trades"]
    wins    = today_summary["wins"]
    losses  = today_summary["losses"]
    wr      = today_summary["win_rate"]
    deployment_metrics = deployment_metrics or {}
    api_metrics = api_metrics or {}
    auto_tuning = auto_tuning or {}
    session_status = today_summary.get("session_status", {}) or {}

    # Signal accuracy lines
    acc_lines = ""
    for sig, data in list(signal_accuracy.items())[:5]:
        acc_lines += f"- {sig}: {data['accuracy_pct']}% ({data['wins']}/{data['total']})\n"
    if not acc_lines:
        acc_lines = "- Belum cukup data (perlu min. 5 trades)\n"

    # AI-generated insights (if Claude key configured)
    ai_insights = _get_ai_insights(today_summary, signal_accuracy, claude_client)
    top_assets = deployment_metrics.get("top_assets", []) or []
    session_block = (
        f"- Status          : {session_status.get('status', 'UNKNOWN')}\n"
        f"- Cutoff          : {session_status.get('cutoff_wib', '15:30')} WIB\n"
        f"- Scans <= cutoff : {session_status.get('scan_count_before_cutoff', 0)}\n"
        f"- Total scans day : {session_status.get('scan_count_day', 0)}\n"
        f"- Note            : {session_status.get('note', '-')}\n"
    )
    asset_lines = ""
    for asset in top_assets[:4]:
        asset_lines += (
            f"- {asset.get('symbol', '?')}: "
            f"qty {asset.get('qty', 0):,.6f} | "
            f"value Rp {asset.get('value_idr', 0):,.0f} | "
            f"uPnL Rp {asset.get('unrealized_pnl_idr', 0):,.0f} "
            f"({asset.get('unrealized_pnl_pct', 0):.2f}%)\n"
        )
    if not asset_lines:
        asset_lines = "- Tidak ada posisi aktif signifikan\n"

    report = f"""â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•
ARIA DAILY LEARNING REPORT â€” {today.upper()}
â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•
ðŸ“ˆ PERFORMANCE SUMMARY
Total Trades  : {total}
Win Rate      : {wr}% ({wins} menang / {total} total)
Losses        : {losses}
IDR Balance   : Rp {today_summary['idr_balance']:,.0f}

ðŸ” SIGNAL ACCURACY (last 30 days)
{acc_lines}
ðŸ§  WHAT I LEARNED TODAY
{ai_insights}

âš™ï¸  PARAMETER STATUS
- Auto Trade   : {os.getenv('AUTO_TRADE_ENABLED','false').upper()}
- Paper Mode   : {os.getenv('PAPER_TRADING','true').upper()}
- Min Conf     : {os.getenv('MIN_CONFIDENCE_SCORE','60')}
- Buy Threshold: {os.getenv('BUY_SCORE_THRESHOLD','60')}
- Min Prob     : {os.getenv('MIN_PROBABILITY','0.55')}
- Max Positions: {os.getenv('MAX_OPEN_POSITIONS','3')}
- Stop Loss    : {os.getenv('STOP_LOSS_PCT','20')}%
- Scan Interval: {os.getenv('SCAN_INTERVAL_MINUTES','15')} menit

SESSION STATUS
{session_block}

ðŸ’¼ CAPITAL DEPLOYMENT
- Funded Capital   : Rp {deployment_metrics.get('funded_capital_idr', 0):,.0f}
- Trading Equity   : Rp {deployment_metrics.get('trading_equity_idr', 0):,.0f}
- Capital Gap      : Rp {deployment_metrics.get('capital_gap_idr', 0):,.0f}
- Equity Delta     : Rp {deployment_metrics.get('equity_delta_idr', 0):,.0f}
- Real Drawdown    : Rp {deployment_metrics.get('drawdown_real_idr', 0):,.0f} ({deployment_metrics.get('drawdown_real_pct', 0):.2f}%)
- Deployment Ratio : {deployment_metrics.get('deployment_ratio_pct', 0)}%
- Deployed Value   : Rp {deployment_metrics.get('deployed_value_idr', deployment_metrics.get('deployed_cost_idr', 0)):,.0f}
- Cost Basis Live  : Rp {deployment_metrics.get('cost_basis_idr', 0):,.0f}
- Idle IDR         : Rp {deployment_metrics.get('available_idr', 0):,.0f}
- Active Positions : {deployment_metrics.get('active_positions', 0)}

ðŸ“¦ TOP ASSETS
{asset_lines}

ðŸ›¡ï¸ API / EXCHANGE INTEGRITY
- API Anomaly Score: {api_metrics.get('score', 0)}/100 ({api_metrics.get('status', 'CLEAN')})
- Trader Errors    : {api_metrics.get('trader_errors', 0)}
- Market Errors    : {api_metrics.get('market_errors', 0)}
- Failed Orders    : {api_metrics.get('failed_orders', 0)}
- Guard Blocks     : {api_metrics.get('guard_blocks', 0)}

ðŸŽ›ï¸ AUTO-TUNING (3D ROLLING)
- Action           : {auto_tuning.get('action', 'HOLD')}
- Win Rate 3D      : {auto_tuning.get('win_rate_3d', 0)}% ({auto_tuning.get('wins', 0)}/{auto_tuning.get('sample_trades', 0)})
- BUY Threshold    : {auto_tuning.get('buy_score_threshold', os.getenv('BUY_SCORE_THRESHOLD','60'))}
- Min Confidence   : {auto_tuning.get('min_confidence_score', os.getenv('MIN_CONFIDENCE_SCORE','60'))}
- Min Probability  : {auto_tuning.get('min_probability', os.getenv('MIN_PROBABILITY','0.55'))}
- Reason           : {auto_tuning.get('reason', '-')}

â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•
Generated: {now_wib().strftime('%Y-%m-%d %H:%M')} WIB | ARIA v2.2
â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•"""
    return report

def _get_ai_insights(summary: dict, accuracy: dict, claude_client) -> str:
    """Use Claude AI to generate learning insights, or use rule-based fallback."""
    if claude_client:
        try:
            prompt = f"""
You are ARIA, an AI crypto trading agent. Based on today's trading data, write 3-4 specific learning insights in Indonesian.

Today: {summary}
Signal accuracy: {accuracy}

Format: Numbered list. Each insight should be actionable and specific.
Keep it under 150 words total."""
            msg = claude_client.messages.create(
                model="claude-3-haiku-20240307",
                max_tokens=200,
                messages=[{"role": "user", "content": prompt}]
            )
            return msg.content[0].text.strip()
        except Exception:
            pass

    insights = []
    if summary.get("win_rate", 0) > 65:
        insights.append("1. Win rate di atas target - strategi saat ini efektif")
    elif summary.get("win_rate", 0) < 50:
        insights.append("1. Win rate di bawah 50% - pertimbangkan naikkan min confidence score")

    nonzero_accuracy = [item for item in accuracy.items() if item[1].get("total", 0) > 0]
    if nonzero_accuracy:
        worst = min(nonzero_accuracy, key=lambda x: x[1]["accuracy_pct"])
        insights.append(f"2. Sinyal '{worst[0]}' paling lemah ({worst[1]['accuracy_pct']}%) - turunkan bobot atau naikkan threshold")

        best = max(nonzero_accuracy, key=lambda x: x[1]["accuracy_pct"])
        if best[0] != worst[0] or best[1]["accuracy_pct"] != worst[1]["accuracy_pct"]:
            insights.append(f"3. Sinyal '{best[0]}' paling akurat ({best[1]['accuracy_pct']}%) - pertimbangkan naikkan bobot")
    elif accuracy:
        insights.append("2. Akurasi sinyal belum punya pembeda yang valid - kumpulkan lebih banyak outcome sebelum ubah bobot sinyal.")

    if not insights:
        insights.append("1. Belum cukup data hari ini. Kumpulkan min. 10 trades untuk analisa akurat.")

    return "\n".join(insights)

def save_report_to_db(
    report_text: str,
    summary: dict,
    deployment_metrics: dict = None,
    api_metrics: dict = None,
    auto_tuning: dict = None,
):
    conn = _conn()
    cur  = conn.cursor()
    deployment_metrics = deployment_metrics or {}
    api_metrics = api_metrics or {}
    auto_tuning = auto_tuning or {}
    try:
        _ensure_learning_tables(cur)
        cur.execute("""
            INSERT INTO learning_reports
            (date, total_trades, wins, losses, win_rate, net_pnl_idr,
             deployment_ratio, api_anomaly_score, tuning_action, report_text, generated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            summary["date"], summary["total_trades"],
            summary["wins"], summary["losses"],
            summary["win_rate"], 0,
            deployment_metrics.get("deployment_ratio_pct", 0),
            api_metrics.get("score", 0),
            auto_tuning.get("action", "HOLD"),
            report_text, datetime.now(timezone.utc).isoformat()
        ))
        conn.commit()
    except Exception as e:
        print(f"  [LEARN] âš ï¸  Save report error: {e}")
    conn.close()

def get_recent_reports(limit: int = 7) -> list:
    conn = _conn()
    cur  = conn.cursor()
    try:
        cur.execute("""
            SELECT date, total_trades, win_rate, net_pnl_idr, report_text, generated_at
            FROM learning_reports ORDER BY id DESC LIMIT ?
        """, (limit,))
        rows = cur.fetchall()
    except:
        rows = []
    conn.close()
    return [{"date": r[0], "total": r[1], "win_rate": r[2], "net_pnl_idr": r[3],
             "report": r[4], "generated": r[5]} for r in rows]

if __name__ == "__main__":
    acc = calc_signal_accuracy(30)
    summ = get_today_summary()
    report = generate_daily_report(acc, summ)
    print(report)

