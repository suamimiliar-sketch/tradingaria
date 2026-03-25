# ═══════════════════════════════════════════════════════════
# ARIA — DCA (Dollar Cost Averaging) Module v1.0
# Automated recurring investment strategy:
#   - Scheduled buys at fixed intervals (daily/weekly/custom)
#   - Configurable per-coin allocations
#   - Smart DCA: adjusts size based on F&G index
#   - Tracks average entry price and total invested
# ═══════════════════════════════════════════════════════════
import os
import sqlite3
import json
from datetime import datetime, timezone, timedelta
from dotenv import load_dotenv

load_dotenv()

DB_PATH = os.getenv("DB_PATH", "aria.db")

# ── DCA Configuration ─────────────────────────────────────────
DCA_ENABLED       = os.getenv("DCA_ENABLED", "false").lower() == "true"
DCA_INTERVAL_HRS  = int(os.getenv("DCA_INTERVAL_HOURS", "168"))    # Default: weekly
DCA_BASE_AMOUNT   = float(os.getenv("DCA_BASE_AMOUNT_IDR", "50000"))  # Rp 50k default

# Per-coin allocation percentages (must sum to 1.0)
# NOTE: Each allocation × DCA_BASE_AMOUNT must be >= Rp 10,000 (Indodax minimum)
# For small capital (< 500k), use fewer coins to meet minimums
DCA_ALLOCATIONS = {
    "BTC": 0.50,   # 50% to BTC
    "ETH": 0.50,   # 50% to ETH
    # "SOL": 0.15, # Enable when DCA_BASE_AMOUNT >= 70k
    # "BNB": 0.15, # Enable when DCA_BASE_AMOUNT >= 70k
}

# Smart DCA multipliers based on Fear & Greed
# When market is fearful → buy more; when greedy → buy less
DCA_FG_MULTIPLIERS = {
    "Extreme Fear":  1.50,   # 50% more in extreme fear
    "Fear":          1.25,
    "Neutral":       1.00,
    "Greed":         0.75,
    "Extreme Greed": 0.50,   # 50% less in extreme greed
}


def init_dca_tables():
    """Create DCA tracking tables if they don't exist."""
    conn = sqlite3.connect(DB_PATH)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS dca_schedules (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol      TEXT NOT NULL,
            interval_hrs INTEGER DEFAULT 168,
            base_amount REAL DEFAULT 50000,
            allocation  REAL DEFAULT 0.25,
            last_buy    TEXT,
            total_buys  INTEGER DEFAULT 0,
            total_idr   REAL DEFAULT 0,
            avg_price   REAL DEFAULT 0,
            enabled     INTEGER DEFAULT 1,
            created_at  TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS dca_history (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol      TEXT NOT NULL,
            price       REAL NOT NULL,
            amount_idr  REAL NOT NULL,
            qty         REAL NOT NULL,
            fg_label    TEXT,
            fg_mult     REAL DEFAULT 1.0,
            mode        TEXT DEFAULT 'PAPER',
            timestamp   TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.commit()
    conn.close()


def get_dca_schedules() -> list:
    """Get all active DCA schedules."""
    conn = sqlite3.connect(DB_PATH)
    rows = conn.execute(
        "SELECT * FROM dca_schedules WHERE enabled=1"
    ).fetchall()
    conn.close()
    cols = ["id", "symbol", "interval_hrs", "base_amount", "allocation",
            "last_buy", "total_buys", "total_idr", "avg_price", "enabled", "created_at"]
    return [dict(zip(cols, r)) for r in rows]


def setup_dca_from_config():
    """Initialize DCA schedules from environment config."""
    init_dca_tables()
    if not DCA_ENABLED:
        return
    conn = sqlite3.connect(DB_PATH)
    for sym, alloc in DCA_ALLOCATIONS.items():
        existing = conn.execute(
            "SELECT id FROM dca_schedules WHERE symbol=?", (sym.upper(),)
        ).fetchone()
        if not existing:
            conn.execute("""
                INSERT INTO dca_schedules (symbol, interval_hrs, base_amount, allocation)
                VALUES (?, ?, ?, ?)
            """, (sym.upper(), DCA_INTERVAL_HRS, DCA_BASE_AMOUNT, alloc))
    conn.commit()
    conn.close()


def check_dca_due(schedules: list = None) -> list:
    """Check which DCA buys are due based on interval."""
    if not DCA_ENABLED:
        return []
    if schedules is None:
        schedules = get_dca_schedules()

    due = []
    now = datetime.now(timezone.utc)
    for s in schedules:
        last = s.get("last_buy")
        if last:
            try:
                last_dt = datetime.fromisoformat(last)
                if last_dt.tzinfo is None:
                    last_dt = last_dt.replace(tzinfo=timezone.utc)
                interval = timedelta(hours=s["interval_hrs"])
                if now - last_dt < interval:
                    continue  # Not due yet
            except (ValueError, TypeError):
                pass
        due.append(s)
    return due


def calculate_dca_amount(schedule: dict, fg_label: str = "Neutral") -> dict:
    """Calculate the buy amount with Smart DCA adjustment."""
    base    = schedule["base_amount"] * schedule["allocation"]
    fg_mult = DCA_FG_MULTIPLIERS.get(fg_label, 1.0)
    final   = round(base * fg_mult, 0)

    return {
        "symbol":     schedule["symbol"],
        "base_idr":   base,
        "fg_label":   fg_label,
        "fg_mult":    fg_mult,
        "final_idr":  final,
        "schedule_id": schedule["id"],
    }


def record_dca_buy(symbol: str, price: float, amount_idr: float,
                   qty: float, fg_label: str = "", fg_mult: float = 1.0,
                   mode: str = "PAPER"):
    """Record a DCA purchase to history and update schedule."""
    conn = sqlite3.connect(DB_PATH)
    now = datetime.now(timezone.utc).isoformat()

    # Insert history
    conn.execute("""
        INSERT INTO dca_history (symbol, price, amount_idr, qty, fg_label, fg_mult, mode, timestamp)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, (symbol.upper(), price, amount_idr, qty, fg_label, fg_mult, mode, now))

    # Update schedule: increment count, update totals, recalc avg price
    schedule = conn.execute(
        "SELECT total_buys, total_idr, avg_price FROM dca_schedules WHERE symbol=? AND enabled=1",
        (symbol.upper(),)
    ).fetchone()

    if schedule:
        old_buys, old_idr, old_avg = schedule
        new_buys = old_buys + 1
        new_idr  = old_idr + amount_idr
        # Weighted average price
        old_qty  = old_idr / old_avg if old_avg > 0 else 0
        new_qty  = old_qty + qty
        new_avg  = new_idr / new_qty if new_qty > 0 else price

        conn.execute("""
            UPDATE dca_schedules
            SET last_buy=?, total_buys=?, total_idr=?, avg_price=?
            WHERE symbol=? AND enabled=1
        """, (now, new_buys, new_idr, round(new_avg, 2), symbol.upper()))

    conn.commit()
    conn.close()

    return {
        "symbol":     symbol.upper(),
        "price":      price,
        "amount_idr": amount_idr,
        "qty":        qty,
        "mode":       mode,
        "timestamp":  now,
    }


def get_dca_performance() -> list:
    """Get DCA performance summary for all coins."""
    conn = sqlite3.connect(DB_PATH)
    rows = conn.execute("""
        SELECT symbol, total_buys, total_idr, avg_price, last_buy
        FROM dca_schedules WHERE enabled=1
    """).fetchall()
    conn.close()

    results = []
    for r in rows:
        results.append({
            "symbol":     r[0],
            "total_buys": r[1],
            "total_idr":  r[2],
            "avg_price":  r[3],
            "last_buy":   r[4],
        })
    return results


def execute_dca_cycle(prices_snap: dict, fg_label: str = "Neutral",
                      place_order_fn=None, tg_notifier=None) -> list:
    """
    Run one DCA cycle: check what's due, calculate amounts, execute buys.
    Returns list of executed DCA buys.
    """
    if not DCA_ENABLED:
        return []

    due = check_dca_due()
    if not due:
        return []

    executed = []
    for schedule in due:
        sym = schedule["symbol"]
        price_data = prices_snap.get(sym, {})
        price = price_data.get("idr", 0)
        if price <= 0:
            continue

        dca = calculate_dca_amount(schedule, fg_label)
        amount_idr = dca["final_idr"]
        if amount_idr < 10000:  # Minimum Rp 10k
            continue

        qty = round(amount_idr / price, 8)

        # Execute the buy
        if place_order_fn:
            result = place_order_fn(
                pair=sym + "IDR",
                order_type="buy",
                price=price,
                idr_amount=amount_idr,
                signal_score=50,
                reasoning=f"DCA buy: {fg_label} (x{dca['fg_mult']:.2f})",
            )
        else:
            result = {"status": "DRY_RUN"}

        # Record regardless of execution status
        record_dca_buy(sym, price, amount_idr, qty, fg_label, dca["fg_mult"],
                       mode="PAPER" if not place_order_fn else "LIVE")

        buy_info = {
            "symbol":     sym,
            "price":      price,
            "amount_idr": amount_idr,
            "qty":        qty,
            "fg_label":   fg_label,
            "fg_mult":    dca["fg_mult"],
            "result":     result.get("status", "?"),
        }
        executed.append(buy_info)

        if tg_notifier:
            tg_notifier.send(
                f"💰 <b>DCA BUY</b>: {sym}/IDR\n"
                f"Amount: Rp {amount_idr:,.0f} | Qty: {qty:.8f}\n"
                f"Price: Rp {price:,.0f} | F&G: {fg_label} (x{dca['fg_mult']:.2f})\n"
                f"Avg Price: Rp {schedule.get('avg_price', 0):,.0f}"
            )

    return executed


if __name__ == "__main__":
    print("ARIA DCA Module v1.0")
    print("=" * 40)
    init_dca_tables()
    setup_dca_from_config()

    print("\nDCA Schedules:")
    for s in get_dca_schedules():
        print(f"  {s['symbol']}: alloc={s['allocation']:.0%} | base=Rp {s['base_amount']:,.0f} | "
              f"buys={s['total_buys']} | total=Rp {s['total_idr']:,.0f}")

    print("\nDCA Performance:")
    for p in get_dca_performance():
        print(f"  {p['symbol']}: {p['total_buys']} buys | Rp {p['total_idr']:,.0f} | "
              f"avg=Rp {p['avg_price']:,.0f}")
