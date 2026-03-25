# ═══════════════════════════════════════════════════════════
# ARIA — Grid Trading Module v1.0
# Automated grid trading strategy:
#   - Places buy/sell orders at fixed intervals around price
#   - Auto-rebalances when price crosses grid levels
#   - Configurable grid spacing, levels, and per-order amount
#   - Tracks realized PnL per grid and total
#   - Designed for range-bound (RANGING) market regimes
# ═══════════════════════════════════════════════════════════
import os
import sqlite3
import json
import math
from datetime import datetime, timezone
from dotenv import load_dotenv

load_dotenv()

DB_PATH = os.getenv("DB_PATH", "aria.db")

# ── Grid Configuration ──────────────────────────────────────
GRID_ENABLED      = os.getenv("GRID_ENABLED", "false").lower() == "true"
GRID_PAIRS_RAW    = os.getenv("GRID_PAIRS", "BTCIDR,ETHIDR")
GRID_PAIRS        = [p.strip().upper() for p in GRID_PAIRS_RAW.split(",") if p.strip()]
GRID_LEVELS       = int(os.getenv("GRID_LEVELS", "10"))
GRID_SPACING_PCT  = float(os.getenv("GRID_SPACING_PCT", "1.5"))
GRID_AMOUNT_IDR   = float(os.getenv("GRID_AMOUNT_IDR", "25000"))


# ═══════════════════════════════════════════════════════════
# DATABASE
# ═══════════════════════════════════════════════════════════

def init_grid_tables():
    """Create grid trading tables if they don't exist."""
    conn = sqlite3.connect(DB_PATH)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS grid_configs (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            pair         TEXT NOT NULL,
            center_price REAL NOT NULL,
            spacing_pct  REAL NOT NULL DEFAULT 1.5,
            levels       INTEGER NOT NULL DEFAULT 10,
            amount_idr   REAL NOT NULL DEFAULT 25000,
            status       TEXT DEFAULT 'ACTIVE',
            total_pnl    REAL DEFAULT 0,
            total_trades INTEGER DEFAULT 0,
            created_at   TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at   TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(pair, status)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS grid_orders (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            config_id    INTEGER NOT NULL,
            pair         TEXT NOT NULL,
            level        INTEGER NOT NULL,
            side         TEXT NOT NULL,
            price        REAL NOT NULL,
            amount_idr   REAL NOT NULL,
            qty          REAL DEFAULT 0,
            status       TEXT DEFAULT 'PENDING',
            filled_at    TEXT,
            pnl          REAL DEFAULT 0,
            mode         TEXT DEFAULT 'PAPER',
            created_at   TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (config_id) REFERENCES grid_configs(id)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS grid_history (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            config_id    INTEGER NOT NULL,
            pair         TEXT NOT NULL,
            side         TEXT NOT NULL,
            price        REAL NOT NULL,
            amount_idr   REAL NOT NULL,
            qty          REAL NOT NULL,
            pnl          REAL DEFAULT 0,
            mode         TEXT DEFAULT 'PAPER',
            timestamp    TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.commit()
    conn.close()


# ═══════════════════════════════════════════════════════════
# GRID CALCULATIONS
# ═══════════════════════════════════════════════════════════

def calculate_grid_levels(center_price: float, spacing_pct: float = 1.5,
                          num_levels: int = 10) -> list:
    """
    Calculate grid price levels symmetrically around center_price.
    Returns list of dicts: [{level, price, side}]

    Levels below center = BUY orders
    Levels above center = SELL orders
    """
    half = num_levels // 2
    spacing = spacing_pct / 100.0
    levels = []

    # BUY levels below center
    for i in range(half, 0, -1):
        price = center_price * (1 - spacing * i)
        levels.append({
            "level":  -i,
            "price":  round(price, 0),
            "side":   "BUY",
        })

    # Center (no order at exact center)
    levels.append({
        "level": 0,
        "price": round(center_price, 0),
        "side":  "CENTER",
    })

    # SELL levels above center
    for i in range(1, half + 1):
        price = center_price * (1 + spacing * i)
        levels.append({
            "level":  i,
            "price":  round(price, 0),
            "side":   "SELL",
        })

    return levels


def create_grid(pair: str, center_price: float,
                spacing_pct: float = None, num_levels: int = None,
                amount_idr: float = None) -> dict:
    """
    Create a new grid configuration and its pending orders.
    Returns the grid config dict.
    """
    spacing = spacing_pct or GRID_SPACING_PCT
    levels  = num_levels  or GRID_LEVELS
    amount  = amount_idr  or GRID_AMOUNT_IDR

    conn = sqlite3.connect(DB_PATH)

    # Check for existing active grid on this pair
    existing = conn.execute(
        "SELECT id FROM grid_configs WHERE pair=? AND status='ACTIVE'",
        (pair.upper(),)
    ).fetchone()
    if existing:
        conn.close()
        return {"error": f"Active grid already exists for {pair} (id={existing[0]})"}

    now = datetime.now(timezone.utc).isoformat()
    cursor = conn.execute("""
        INSERT INTO grid_configs (pair, center_price, spacing_pct, levels, amount_idr, status, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, 'ACTIVE', ?, ?)
    """, (pair.upper(), center_price, spacing, levels, amount, now, now))
    config_id = cursor.lastrowid

    # Generate grid levels and create pending orders
    grid_levels = calculate_grid_levels(center_price, spacing, levels)
    order_count = 0
    for gl in grid_levels:
        if gl["side"] == "CENTER":
            continue
        qty = round(amount / gl["price"], 8) if gl["price"] > 0 else 0
        conn.execute("""
            INSERT INTO grid_orders (config_id, pair, level, side, price, amount_idr, qty, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'PENDING')
        """, (config_id, pair.upper(), gl["level"], gl["side"], gl["price"], amount, qty))
        order_count += 1

    conn.commit()
    conn.close()

    return {
        "config_id":    config_id,
        "pair":         pair.upper(),
        "center_price": center_price,
        "spacing_pct":  spacing,
        "levels":       levels,
        "amount_idr":   amount,
        "orders":       order_count,
        "grid_levels":  grid_levels,
    }


def get_active_grids() -> list:
    """Get all active grid configurations."""
    conn = sqlite3.connect(DB_PATH)
    rows = conn.execute("""
        SELECT id, pair, center_price, spacing_pct, levels, amount_idr,
               status, total_pnl, total_trades, created_at, updated_at
        FROM grid_configs WHERE status='ACTIVE'
    """).fetchall()
    conn.close()

    cols = ["id", "pair", "center_price", "spacing_pct", "levels", "amount_idr",
            "status", "total_pnl", "total_trades", "created_at", "updated_at"]
    return [dict(zip(cols, r)) for r in rows]


def get_grid_orders(config_id: int, status: str = None) -> list:
    """Get orders for a specific grid config."""
    conn = sqlite3.connect(DB_PATH)
    if status:
        rows = conn.execute(
            "SELECT * FROM grid_orders WHERE config_id=? AND status=?",
            (config_id, status)
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM grid_orders WHERE config_id=?",
            (config_id,)
        ).fetchall()
    conn.close()

    cols = ["id", "config_id", "pair", "level", "side", "price",
            "amount_idr", "qty", "status", "filled_at", "pnl", "mode", "created_at"]
    return [dict(zip(cols, r)) for r in rows]


# ═══════════════════════════════════════════════════════════
# GRID EXECUTION ENGINE
# ═══════════════════════════════════════════════════════════

def check_grid_fills(config_id: int, current_price: float) -> list:
    """
    Check which pending grid orders should be filled based on current price.

    Logic:
    - BUY orders fill when current_price <= order.price
    - SELL orders fill when current_price >= order.price

    Returns list of orders that should be filled.
    """
    pending = get_grid_orders(config_id, status="PENDING")
    to_fill = []

    for order in pending:
        if order["side"] == "BUY" and current_price <= order["price"]:
            to_fill.append(order)
        elif order["side"] == "SELL" and current_price >= order["price"]:
            to_fill.append(order)

    return to_fill


def fill_grid_order(order: dict, fill_price: float, mode: str = "PAPER",
                    place_order_fn=None) -> dict:
    """
    Execute a grid order fill.
    After a BUY fill → place a SELL at the next level above
    After a SELL fill → place a BUY at the next level below
    """
    conn = sqlite3.connect(DB_PATH)
    now = datetime.now(timezone.utc).isoformat()

    # Calculate actual qty at fill price
    qty = round(order["amount_idr"] / fill_price, 8) if fill_price > 0 else 0

    # Calculate PnL for SELL orders
    pnl = 0
    if order["side"] == "SELL":
        # Find the corresponding BUY price (one level below)
        buy_level = order["level"] - 1
        buy_order = conn.execute("""
            SELECT price FROM grid_orders
            WHERE config_id=? AND level=? AND side='BUY' AND status='FILLED'
            ORDER BY filled_at DESC LIMIT 1
        """, (order["config_id"], buy_level)).fetchone()
        if buy_order:
            buy_price = buy_order[0]
            pnl = round((fill_price - buy_price) * qty, 2)

    elif order["side"] == "BUY":
        # For BUY, PnL is calculated when the corresponding SELL fills
        pnl = 0

    # Execute the actual order if place_order_fn provided
    exec_result = {"status": "PAPER"}
    if place_order_fn and mode == "LIVE":
        try:
            exec_result = place_order_fn(
                pair=order["pair"],
                order_type=order["side"].lower(),
                price=fill_price,
                idr_amount=order["amount_idr"] if order["side"] == "BUY" else None,
                coin_qty=qty if order["side"] == "SELL" else None,
                signal_score=50,
                reasoning=f"Grid {order['side']} @ level {order['level']}",
            )
        except Exception as e:
            exec_result = {"status": f"ERROR: {e}"}

    # Mark order as filled
    conn.execute("""
        UPDATE grid_orders SET status='FILLED', filled_at=?, pnl=?, qty=?, mode=?
        WHERE id=?
    """, (now, pnl, qty, mode, order["id"]))

    # Record to history
    conn.execute("""
        INSERT INTO grid_history (config_id, pair, side, price, amount_idr, qty, pnl, mode, timestamp)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (order["config_id"], order["pair"], order["side"],
          fill_price, order["amount_idr"], qty, pnl, mode, now))

    # Update grid config totals
    conn.execute("""
        UPDATE grid_configs
        SET total_pnl = total_pnl + ?, total_trades = total_trades + 1, updated_at = ?
        WHERE id=?
    """, (pnl, now, order["config_id"]))

    # Create the opposite order at next grid level
    _create_opposite_order(conn, order, fill_price)

    conn.commit()
    conn.close()

    return {
        "order_id":  order["id"],
        "pair":      order["pair"],
        "side":      order["side"],
        "level":     order["level"],
        "price":     fill_price,
        "qty":       qty,
        "pnl":       pnl,
        "mode":      mode,
        "exec":      exec_result.get("status", "?"),
    }


def _create_opposite_order(conn, filled_order: dict, fill_price: float):
    """
    After a grid fill, create the opposite order.
    BUY fill → SELL one level above
    SELL fill → BUY one level below
    """
    config = conn.execute(
        "SELECT spacing_pct, amount_idr FROM grid_configs WHERE id=?",
        (filled_order["config_id"],)
    ).fetchone()

    if not config:
        return

    spacing_pct, amount_idr = config
    spacing = spacing_pct / 100.0

    if filled_order["side"] == "BUY":
        # Place SELL one level above
        new_level = filled_order["level"] + 1
        new_price = round(fill_price * (1 + spacing), 0)
        new_side  = "SELL"
    else:
        # Place BUY one level below
        new_level = filled_order["level"] - 1
        new_price = round(fill_price * (1 - spacing), 0)
        new_side  = "BUY"

    # Check if this level already has a pending order
    existing = conn.execute("""
        SELECT id FROM grid_orders
        WHERE config_id=? AND level=? AND side=? AND status='PENDING'
    """, (filled_order["config_id"], new_level, new_side)).fetchone()

    if existing:
        return  # Already have a pending order at this level

    qty = round(amount_idr / new_price, 8) if new_price > 0 else 0
    conn.execute("""
        INSERT INTO grid_orders (config_id, pair, level, side, price, amount_idr, qty, status)
        VALUES (?, ?, ?, ?, ?, ?, ?, 'PENDING')
    """, (filled_order["config_id"], filled_order["pair"],
          new_level, new_side, new_price, amount_idr, qty))


# ═══════════════════════════════════════════════════════════
# GRID CYCLE (called from scan loop)
# ═══════════════════════════════════════════════════════════

def execute_grid_cycle(prices_snap: dict, regime_map: dict = None,
                       place_order_fn=None, tg_notifier=None) -> list:
    """
    Run one grid cycle: check fills, execute, create opposite orders.

    Args:
        prices_snap:   {symbol: {idr: price, ...}} from market snapshot
        regime_map:    {symbol: regime_str} — only run grids in RANGING regime
        place_order_fn: real order execution function (None = paper mode)
        tg_notifier:   Telegram notifier for alerts

    Returns list of filled grid orders.
    """
    if not GRID_ENABLED:
        return []

    grids = get_active_grids()
    if not grids:
        return []

    all_fills = []

    for grid in grids:
        pair = grid["pair"]
        # Extract symbol from pair (e.g., BTCIDR → BTC)
        symbol = pair.replace("IDR", "").upper()
        price_data = prices_snap.get(symbol, {})
        current_price = price_data.get("idr", 0)

        if current_price <= 0:
            continue

        # Optional: skip grid in non-RANGING regimes
        if regime_map:
            regime = regime_map.get(symbol, "UNKNOWN")
            if regime == "VOLATILE":
                # Pause grid during volatile regime
                continue

        # Check which orders should fill
        to_fill = check_grid_fills(grid["id"], current_price)

        for order in to_fill:
            mode = "PAPER" if place_order_fn is None else "LIVE"
            result = fill_grid_order(order, current_price, mode, place_order_fn)
            all_fills.append(result)

            if tg_notifier:
                pnl_str = f" | PnL: Rp {result['pnl']:+,.0f}" if result['pnl'] != 0 else ""
                tg_notifier.send(
                    f"📊 <b>GRID {result['side']}</b>: {pair}\n"
                    f"Level {result['level']:+d} | Price: Rp {result['price']:,.0f}\n"
                    f"Qty: {result['qty']:.8f}{pnl_str}\n"
                    f"Grid PnL: Rp {grid['total_pnl'] + result['pnl']:,.0f} "
                    f"({grid['total_trades'] + 1} trades)"
                )

    return all_fills


def setup_grids_from_config(prices_snap: dict):
    """
    Auto-create grids for configured pairs that don't have active grids yet.
    Uses current price as center.
    """
    if not GRID_ENABLED:
        return []

    created = []
    for pair in GRID_PAIRS:
        symbol = pair.replace("IDR", "").upper()
        price = prices_snap.get(symbol, {}).get("idr", 0)
        if price <= 0:
            continue

        result = create_grid(
            pair=pair,
            center_price=price,
            spacing_pct=GRID_SPACING_PCT,
            num_levels=GRID_LEVELS,
            amount_idr=GRID_AMOUNT_IDR,
        )
        if "error" not in result:
            created.append(result)

    return created


def cancel_grid(config_id: int) -> dict:
    """Cancel an active grid and all its pending orders."""
    conn = sqlite3.connect(DB_PATH)
    now = datetime.now(timezone.utc).isoformat()

    config = conn.execute(
        "SELECT pair, total_pnl, total_trades FROM grid_configs WHERE id=? AND status='ACTIVE'",
        (config_id,)
    ).fetchone()

    if not config:
        conn.close()
        return {"error": f"No active grid with id={config_id}"}

    # Cancel all pending orders
    cancelled = conn.execute(
        "UPDATE grid_orders SET status='CANCELLED' WHERE config_id=? AND status='PENDING'",
        (config_id,)
    ).rowcount

    # Mark grid as cancelled
    conn.execute(
        "UPDATE grid_configs SET status='CANCELLED', updated_at=? WHERE id=?",
        (now, config_id)
    )

    conn.commit()
    conn.close()

    return {
        "config_id":        config_id,
        "pair":             config[0],
        "total_pnl":        config[1],
        "total_trades":     config[2],
        "cancelled_orders": cancelled,
    }


def get_grid_performance() -> list:
    """Get performance summary for all grids (active and cancelled)."""
    conn = sqlite3.connect(DB_PATH)
    rows = conn.execute("""
        SELECT id, pair, center_price, spacing_pct, levels, amount_idr,
               status, total_pnl, total_trades, created_at
        FROM grid_configs
        ORDER BY created_at DESC
    """).fetchall()
    conn.close()

    cols = ["id", "pair", "center_price", "spacing_pct", "levels", "amount_idr",
            "status", "total_pnl", "total_trades", "created_at"]
    return [dict(zip(cols, r)) for r in rows]


def rebalance_grid(config_id: int, new_center: float) -> dict:
    """
    Rebalance a grid around a new center price.
    Cancels existing pending orders and creates new ones.
    """
    conn = sqlite3.connect(DB_PATH)
    now = datetime.now(timezone.utc).isoformat()

    config = conn.execute(
        "SELECT pair, spacing_pct, levels, amount_idr FROM grid_configs WHERE id=? AND status='ACTIVE'",
        (config_id,)
    ).fetchone()

    if not config:
        conn.close()
        return {"error": f"No active grid with id={config_id}"}

    pair, spacing_pct, levels, amount_idr = config

    # Cancel all pending orders
    cancelled = conn.execute(
        "UPDATE grid_orders SET status='CANCELLED' WHERE config_id=? AND status='PENDING'",
        (config_id,)
    ).rowcount

    # Update center price
    conn.execute(
        "UPDATE grid_configs SET center_price=?, updated_at=? WHERE id=?",
        (new_center, now, config_id)
    )

    # Create new grid levels
    grid_levels = calculate_grid_levels(new_center, spacing_pct, levels)
    new_orders = 0
    for gl in grid_levels:
        if gl["side"] == "CENTER":
            continue
        qty = round(amount_idr / gl["price"], 8) if gl["price"] > 0 else 0
        conn.execute("""
            INSERT INTO grid_orders (config_id, pair, level, side, price, amount_idr, qty, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'PENDING')
        """, (config_id, pair, gl["level"], gl["side"], gl["price"], amount_idr, qty))
        new_orders += 1

    conn.commit()
    conn.close()

    return {
        "config_id":        config_id,
        "pair":             pair,
        "new_center":       new_center,
        "cancelled_orders": cancelled,
        "new_orders":       new_orders,
    }


# ═══════════════════════════════════════════════════════════
# SMART GRID: Auto-adjusts based on market conditions
# ═══════════════════════════════════════════════════════════

def should_rebalance(config_id: int, current_price: float,
                     threshold_pct: float = 5.0) -> bool:
    """
    Check if grid needs rebalancing.
    Returns True if current price has moved > threshold_pct from center.
    """
    conn = sqlite3.connect(DB_PATH)
    config = conn.execute(
        "SELECT center_price FROM grid_configs WHERE id=? AND status='ACTIVE'",
        (config_id,)
    ).fetchone()
    conn.close()

    if not config:
        return False

    center = config[0]
    if center <= 0:
        return False

    deviation = abs(current_price - center) / center * 100
    return deviation >= threshold_pct


def auto_manage_grids(prices_snap: dict, regime_map: dict = None,
                      place_order_fn=None, tg_notifier=None) -> dict:
    """
    High-level grid management:
    1. Setup grids for configured pairs that don't have grids yet
    2. Check if any grids need rebalancing
    3. Execute grid fills

    Returns summary of actions taken.
    """
    if not GRID_ENABLED:
        return {"enabled": False}

    result = {
        "enabled": True,
        "new_grids": [],
        "rebalanced": [],
        "fills": [],
    }

    # 1. Setup new grids
    new_grids = setup_grids_from_config(prices_snap)
    result["new_grids"] = new_grids

    # 2. Check rebalancing
    grids = get_active_grids()
    for grid in grids:
        symbol = grid["pair"].replace("IDR", "").upper()
        price = prices_snap.get(symbol, {}).get("idr", 0)
        if price <= 0:
            continue

        if should_rebalance(grid["id"], price, threshold_pct=5.0):
            rebal = rebalance_grid(grid["id"], price)
            result["rebalanced"].append(rebal)
            if tg_notifier:
                tg_notifier.send(
                    f"🔄 <b>GRID REBALANCED</b>: {grid['pair']}\n"
                    f"New center: Rp {price:,.0f}\n"
                    f"Cancelled: {rebal.get('cancelled_orders', 0)} | "
                    f"New: {rebal.get('new_orders', 0)}"
                )

    # 3. Execute fills
    fills = execute_grid_cycle(prices_snap, regime_map, place_order_fn, tg_notifier)
    result["fills"] = fills

    return result


# ═══════════════════════════════════════════════════════════
# CLI
# ═══════════════════════════════════════════════════════════

if __name__ == "__main__":
    print("ARIA Grid Trading Module v1.0")
    print("=" * 40)
    init_grid_tables()

    # Example: create a grid for BTC/IDR at Rp 1,500,000,000
    example_price = 1_500_000_000
    print(f"\nExample grid levels around Rp {example_price:,.0f}:")
    levels = calculate_grid_levels(example_price, GRID_SPACING_PCT, GRID_LEVELS)
    for l in levels:
        marker = "◆" if l["side"] == "CENTER" else ("▼" if l["side"] == "BUY" else "▲")
        print(f"  {marker} Level {l['level']:+3d}: Rp {l['price']:>15,.0f} [{l['side']}]")

    print(f"\nGrid config: {GRID_LEVELS} levels, {GRID_SPACING_PCT}% spacing, "
          f"Rp {GRID_AMOUNT_IDR:,.0f}/order")

    total_capital = GRID_AMOUNT_IDR * GRID_LEVELS
    print(f"Total capital needed: Rp {total_capital:,.0f}")

    print("\nActive grids:")
    for g in get_active_grids():
        print(f"  {g['pair']}: center=Rp {g['center_price']:,.0f} | "
              f"trades={g['total_trades']} | PnL=Rp {g['total_pnl']:,.0f}")

    print("\nGrid performance:")
    for p in get_grid_performance():
        print(f"  [{p['status']}] {p['pair']}: {p['total_trades']} trades | "
              f"PnL=Rp {p['total_pnl']:,.0f}")
