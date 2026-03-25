# ═══════════════════════════════════════════════════════════
# ARIA — Trade Executor v2.1
# Indodax Private API: HMAC-SHA512 authentication
#
# Fixes vs v2.0 (based on official API docs v2.0):
#   - SELL param now uses coin-specific field (btc/sol/eth/etc), not "coin"
#   - cancelOrder now sends mandatory "type" field
#   - getOrder() — check limit order fill status
#   - tradeHistory(), orderHistory(), transHistory() — full history sync
#   - Nonce: monotonic counter to prevent collision
#   - Rate limiter: 180 req/min cap
#   - limit_order_monitor() — poll getOrder until filled/timeout/cancel
#   - Response parsing fixed (remain_rp, receive_coin fields)
#
# Modes: PAPER (simulate) | MANUAL_APPROVAL | AUTO
# ═══════════════════════════════════════════════════════════
import os
import time
import hmac
import hashlib
import threading
import requests
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from dotenv import load_dotenv
from aria_market import get_indodax_ticker

def _bootstrap_env() -> dict:
    env_file = os.getenv("ARIA_ENV_FILE", "").strip()
    source = "default"
    if "--paper" in os.sys.argv:
        env_file = ".env.paper"
        source = "cli --paper"
    elif "--live" in os.sys.argv:
        env_file = ".env"
        source = "cli --live"
    elif env_file:
        source = "ARIA_ENV_FILE"
    else:
        env_file = ".env"
    load_dotenv(env_file)
    return {
        "env_file": env_file,
        "source": source,
        "exists": Path(env_file).exists(),
    }


ENV_BOOTSTRAP = _bootstrap_env()

INDODAX_TAPI    = "https://indodax.com/tapi"
API_KEY         = os.getenv("INDODAX_API_KEY",    "")
SECRET_KEY      = os.getenv("INDODAX_SECRET_KEY", "")
PAPER_MODE      = os.getenv("PAPER_TRADING", "true").lower() == "true"
AUTO_TRADE      = os.getenv("AUTO_TRADE_ENABLED", "false").lower() == "true"
TG_APPROVE_AMT  = float(os.getenv("TG_MANUAL_APPROVE_ABOVE", "100000"))
DB_PATH         = os.getenv("DB_PATH", "aria.db")
MARKET_GUARD_ENABLED = os.getenv("MARKET_GUARD_ENABLED", "true").lower() == "true"
MARKET_GUARD_MAX_DEVIATION_PCT = float(os.getenv("MARKET_GUARD_MAX_DEVIATION_PCT", "2.5"))
MARKET_GUARD_MAX_SPREAD_PCT = float(os.getenv("MARKET_GUARD_MAX_SPREAD_PCT", "3.0"))
MARKET_GUARD_MAX_SLIPPAGE_PCT = float(os.getenv("MARKET_GUARD_MAX_SLIPPAGE_PCT", "1.5"))
_capital_reconcile_cache = {"ts": 0, "data": None}

# ── Limit order config ──────────────────────────────────────
LIMIT_ORDER_BUFFER  = float(os.getenv("LIMIT_ORDER_BUFFER_PCT",  "1.5")) / 100
LIMIT_ORDER_TIMEOUT = int(os.getenv("LIMIT_ORDER_TIMEOUT_MIN",   "60"))

# ── Scale-in config ─────────────────────────────────────────
SCALE_IN_ENABLED   = os.getenv("SCALE_IN_ENABLED", "true").lower() == "true"
SCALE_IN_TRANCHES  = [
    {"pct": 0.50, "dip_trigger_pct": 0.00},   # T1: immediate
    {"pct": 0.30, "dip_trigger_pct": 0.02},   # T2: -2% dip
    {"pct": 0.20, "dip_trigger_pct": 0.04},   # T3: -4% dip
]

# ── Rate limiter: max 180 req/min per Indodax docs ──────────
_rate_lock     = threading.Lock()
_req_times: list = []   # timestamps of recent requests
MAX_REQS_PER_MIN = 175  # stay 5 below limit for safety margin

# ── Per-pair rate limiter (20 trade/s, 30 cancel/s per pair) ─
_pair_rate_lock  = threading.Lock()
_pair_trade_times: dict = {}   # {pair: [timestamps]}
_pair_cancel_times: dict = {}  # {pair: [timestamps]}
TRADE_RATE_PER_SEC  = 18   # 20/s limit, stay 2 below
CANCEL_RATE_PER_SEC = 28   # 30/s limit, stay 2 below

def _rate_limit():
    """Block until we're below the 180 req/min global limit."""
    with _rate_lock:
        now = time.time()
        # Remove timestamps older than 60 seconds
        _req_times[:] = [t for t in _req_times if now - t < 60]
        if len(_req_times) >= MAX_REQS_PER_MIN:
            sleep_for = 60 - (now - _req_times[0]) + 0.1
            if sleep_for > 0:
                time.sleep(sleep_for)
        _req_times.append(time.time())

def _pair_rate_limit(pair: str, action: str = "trade"):
    """Per-pair rate limit: 20 trade/s or 30 cancel/s per pair.
    Exceeding triggers 5s block from Indodax."""
    with _pair_rate_lock:
        now = time.time()
        pair_key = pair.lower()
        if action == "cancel":
            times = _pair_cancel_times.setdefault(pair_key, [])
            limit = CANCEL_RATE_PER_SEC
        else:
            times = _pair_trade_times.setdefault(pair_key, [])
            limit = TRADE_RATE_PER_SEC
        # Remove timestamps older than 1 second
        times[:] = [t for t in times if now - t < 1.0]
        if len(times) >= limit:
            sleep_for = 1.0 - (now - times[0]) + 0.05
            if sleep_for > 0:
                time.sleep(sleep_for)
        times.append(time.time())

# ── Auth: timestamp + recvWindow (preferred) or nonce (fallback) ─
_nonce_lock    = threading.Lock()
_last_nonce    = 0
USE_TIMESTAMP_AUTH = True   # Use timestamp+recvWindow per Indodax v2 docs

def _get_nonce() -> str:
    """Returns a monotonically increasing nonce using ms timestamp."""
    global _last_nonce
    with _nonce_lock:
        n = int(time.time() * 1000)
        if n <= _last_nonce:
            n = _last_nonce + 1
        _last_nonce = n
        return str(n)

# ═══════════════════════════════════════════════════════════
# HMAC AUTH & CORE API CALL (v2.3 — timestamp+recvWindow)
# ═══════════════════════════════════════════════════════════

def _sign_request(params: dict) -> tuple[str, str]:
    """Returns (body_str, signature) for Indodax private API.
    Uses timestamp+recvWindow for better time sync (v2 docs recommend).
    Falls back to nonce if disabled."""
    if USE_TIMESTAMP_AUTH:
        params["timestamp"]  = str(int(time.time() * 1000))
        params["recvWindow"] = "5000"
    else:
        params["nonce"] = _get_nonce()
    body = urlencode(params)
    sig  = hmac.new(SECRET_KEY.encode(), body.encode(), hashlib.sha512).hexdigest()
    return body, sig

_last_trade_ts = 0  # Timestamp of last trade/cancel call
TRADE_MIN_DELAY = 1.5  # Min seconds between consecutive trade/cancel calls

def _tapi_call(method: str, extra: dict = None) -> dict:
    """
    Generic Indodax private API call.
    Auth: POST to /tapi with Key + Sign headers (HMAC-SHA512).
    Rate limited to 175 req/min global + per-pair for trade/cancel.
    Added: 1.5s minimum delay between consecutive trade/cancel calls to prevent 429.
    Returns parsed JSON or {error: msg}.
    """
    global _last_trade_ts
    if not API_KEY or not SECRET_KEY:
        return {"error": "API key not configured. Run: python aria_setup.py"}
    _rate_limit()
    # Apply per-pair rate limit for trade/cancel methods
    if method == "trade" and extra and extra.get("pair"):
        _pair_rate_limit(extra["pair"], "trade")
    elif method in ("cancelOrder", "cancelByClientOrderId") and extra and extra.get("pair"):
        _pair_rate_limit(extra["pair"], "cancel")

    # Extra delay between trade/cancel calls to prevent 429 Too Many Requests
    if method in ("trade", "cancelOrder", "cancelByClientOrderId"):
        elapsed = time.time() - _last_trade_ts
        if elapsed < TRADE_MIN_DELAY:
            time.sleep(TRADE_MIN_DELAY - elapsed)
        _last_trade_ts = time.time()
    params = {"method": method}
    if extra:
        params.update(extra)
    body, sig = _sign_request(params)
    try:
        r = requests.post(
            INDODAX_TAPI, data=body,
            headers={
                "Key":          API_KEY,
                "Sign":         sig,
                "Content-Type": "application/x-www-form-urlencoded",
            },
            timeout=10,
        )
        r.raise_for_status()
        return r.json()
    except Exception as e:
        return {"error": str(e)}

# ═══════════════════════════════════════════════════════════
# PUBLIC HELPER — coin field name for Indodax API
# ═══════════════════════════════════════════════════════════

def _coin_field(pair: str) -> str:
    """
    Returns the coin field name for the Indodax trade API.
    e.g. 'btc_idr' → 'btc', 'sol_idr' → 'sol', 'shib_idr' → 'shib'
    Required for SELL orders (API uses coin-specific field, not generic 'coin').
    """
    return pair.lower().split("_")[0]


def _round_coin_qty(pair: str, qty: float) -> str:
    """
    Round coin quantity to the precision required by Indodax.
    Some coins (e.g. PENGU, SHIB) require INTEGER quantities.
    Others (BTC, ETH) accept 8 decimal places.

    Uses trade_min_traded_currency from pairs API to determine:
    - If min_traded >= 1.0 → integer only (no decimals)
    - If min_traded has decimals → use same precision, max 8
    - Fallback: if price < 5 IDR → integer (cheap coins), else 8 decimals
    """
    import math
    try:
        from aria_market import get_indodax_pairs
        pairs = get_indodax_pairs()
        pair_lower = pair.lower().replace("/", "_").replace("idr", "_idr").replace("__", "_")
        if not pair_lower.endswith("_idr"):
            pair_lower += "_idr"
        pair_info = pairs.get(pair_lower, {})
        min_traded = pair_info.get("trade_min_traded", 0)

        if min_traded >= 1.0:
            # Coin requires integer quantity (PENGU, SHIB, DOGE, etc.)
            rounded = math.floor(qty)  # Floor to avoid exceeding balance
            return str(int(rounded))
        elif min_traded > 0:
            # Determine decimal places from min_traded
            min_str = f"{min_traded:.10f}".rstrip("0")
            if "." in min_str:
                decimals = len(min_str.split(".")[1])
                decimals = min(decimals, 8)
            else:
                decimals = 0
            if decimals == 0:
                return str(int(math.floor(qty)))
            # Floor at the right precision to avoid exceeding balance
            factor = 10 ** decimals
            rounded = math.floor(qty * factor) / factor
            return f"{rounded:.{decimals}f}"
    except Exception:
        pass

    # Fallback: fixed-point (never scientific notation).
    # Some exchange endpoints reject formats like "5.505e-05".
    q = max(float(qty or 0.0), 0.0)
    if q <= 0:
        return "0"
    if abs(q - round(q)) < 1e-12:
        return str(int(round(q)))
    out = f"{q:.8f}".rstrip("0").rstrip(".")
    return out if out else "0"


def _qty_str_to_float(qty_str: str) -> float:
    """Parse qty string defensively for pre-flight checks."""
    try:
        return float(str(qty_str).strip())
    except Exception:
        return 0.0

# ═══════════════════════════════════════════════════════════
# ACCOUNT INFO
# ═══════════════════════════════════════════════════════════

def get_balance() -> dict:
    """
    Returns account balance.
    Paper mode: reads paper_balance from SQLite.
    Live mode:  calls getInfo API.
    Response: {source, idr, btc, eth, sol, ...all coins at exchange}
    """
    if PAPER_MODE:
        return _get_paper_balance()
    resp = _tapi_call("getInfo")
    if resp.get("success") != 1:
        return {"error": resp.get("error", "Unknown error"), "source": "live"}
        trade_info["reasoning"] = f"{reasoning} | ERROR: {str(result['error'])[:160]}"
    balances = resp["return"].get("balance", {}) or {}
    balances_hold = resp["return"].get("balance_hold", {}) or {}
    result = {"source": "live", "server_time": resp["return"].get("server_time", 0)}

    all_coins = set(balances) | set(balances_hold)
    for coin in all_coins:
        try:
            available = float(balances.get(coin, 0) or 0)
        except (TypeError, ValueError):
            available = 0.0
        try:
            held = float(balances_hold.get(coin, 0) or 0)
        except (TypeError, ValueError):
            held = 0.0

        # IDR available balance must remain spendable cash only.
        if coin == "idr":
            result[coin] = available
            result[f"{coin}_hold"] = held
        else:
            # For asset/equity visibility, merge available + hold.
            result[coin] = available + held
            result[f"{coin}_hold"] = held
    return result

def _get_paper_balance() -> dict:
    try:
        conn = sqlite3.connect(DB_PATH)
        cur  = conn.cursor()
        cur.execute("SELECT key, value FROM paper_balance ORDER BY key")
        rows = cur.fetchall()
        conn.close()
        if rows:
            return {"source": "paper", **{r[0]: float(r[1]) for r in rows}}
    except Exception as e:
        from aria_monitor import error_log_to_db
        error_log_to_db('aria_trader', 'get_balance_paper', e)
    return {"source": "paper", "idr": 500000.0, "btc": 0.0, "eth": 0.0, "sol": 0.0}

# ═══════════════════════════════════════════════════════════
# OPEN ORDERS
# ═══════════════════════════════════════════════════════════

def get_open_orders(pair: str = None) -> list:
    """
    Get list of current open orders.
    pair=None returns all pairs.
    Returns list of {order_id, pair, type, price, order_idr/order_coin, remain_idr/remain_coin, submit_time}.
    """
    if PAPER_MODE:
        return _get_paper_open_orders()
    params = {}
    if pair:
        params["pair"] = pair.lower().replace("/", "_")
    resp = _tapi_call("openOrders", params if params else None)
    if resp.get("success") != 1:
        return []

    orders_raw = resp["return"].get("orders", {})
    result     = []

    # Response differs: with pair → list, without pair → dict by pair
    if isinstance(orders_raw, list):
        # Single pair requested
        pair_name = pair.lower() if pair else "unknown"
        for o in orders_raw:
            result.append(_parse_open_order(o, pair_name))
    elif isinstance(orders_raw, dict):
        for pair_name, order_list in orders_raw.items():
            for o in (order_list if isinstance(order_list, list) else [order_list]):
                result.append(_parse_open_order(o, pair_name))
    return result

def _parse_open_order(o: dict, pair: str) -> dict:
    coin = _coin_field(pair)
    # IDR amount remaining (buy orders)
    remain_idr  = float(o.get("remain_idr",  o.get(f"remain_{coin}", 0)))
    order_idr   = float(o.get("order_idr",   o.get(f"order_{coin}",  0)))
    return {
        "order_id":   str(o.get("order_id", "?")),
        "pair":       pair,
        "type":       o.get("type", "?"),
        "price":      float(o.get("price", 0)),
        "order_idr":  order_idr,
        "remain_idr": remain_idr,
        "submit_time":o.get("submit_time", "?"),
    }

def _get_paper_open_orders() -> list:
    try:
        conn = sqlite3.connect(DB_PATH)
        cur  = conn.cursor()
        cur.execute("SELECT * FROM paper_orders WHERE status='OPEN'")
        rows = cur.fetchall()
        conn.close()
        return [{"order_id": r[0], "pair": r[1], "type": r[2], "price": r[3], "qty": r[4]} for r in rows]
    except Exception as e:
        from aria_monitor import error_log_to_db
        error_log_to_db('aria_trader', 'get_open_orders', e)
        return []

# ═══════════════════════════════════════════════════════════
# GET ORDER STATUS (for limit order monitoring)
# ═══════════════════════════════════════════════════════════

def get_order(order_id: str, pair: str) -> dict:
    """
    Get details of a specific order by ID.
    Returns {order_id, type, price, status, order_coin/order_rp, remain_coin/remain_rp, submit_time, finish_time}.
    Status: 'open' | 'filled' | 'cancelled'
    """
    if PAPER_MODE:
        return _get_paper_order(order_id)
    resp = _tapi_call("getOrder", {
        "pair":     pair.lower().replace("/", "_"),
        "order_id": str(order_id),
    })
    if resp.get("success") != 1:
        return {"error": resp.get("error", "getOrder failed"), "order_id": order_id}
    o    = resp["return"]["order"]
    coin = _coin_field(pair)
    return {
        "order_id":    str(o.get("order_id", order_id)),
        "pair":        pair,
        "type":        o.get("type", "?"),
        "price":       float(o.get("price", 0)),
        "status":      o.get("status", "unknown"),    # open / filled / cancelled
        "submit_time": o.get("submit_time", ""),
        "finish_time": o.get("finish_time", ""),
        # Coin-side fields (sell orders)
        "order_coin":  float(o.get(f"order_{coin}",  o.get("order_rp",  0))),
        "remain_coin": float(o.get(f"remain_{coin}", o.get("remain_rp", 0))),
    }

def _get_paper_order(order_id: str) -> dict:
    try:
        conn = sqlite3.connect(DB_PATH)
        cur  = conn.cursor()
        cur.execute("SELECT * FROM paper_orders WHERE order_id=?", (order_id,))
        r = cur.fetchone()
        conn.close()
        if r:
            return {"order_id": r[0], "pair": r[1], "type": r[2],
                    "price": r[3], "status": r[5]}
    except Exception as e:
        from aria_monitor import error_log_to_db
        error_log_to_db('aria_trader', 'get_order', e)
    return {"order_id": order_id, "status": "unknown"}

# ═══════════════════════════════════════════════════════════
# ORDER HISTORY
# ═══════════════════════════════════════════════════════════

def get_order_history(pair: str, count: int = 100, from_id: int = 0) -> list:
    """
    Get completed/cancelled order history for a pair.
    pair: e.g. 'btc_idr'
    Returns list of {order_id, type, price, status, submit_time, finish_time, order_coin/order_rp, remain_coin/remain_rp}.
    """
    if PAPER_MODE:
        return []
    resp = _tapi_call("orderHistory", {
        "pair":  pair.lower().replace("/", "_"),
        "count": count,
        "from":  from_id,
    })
    if resp.get("success") != 1:
        return []
    orders = resp["return"].get("orders", [])
    coin   = _coin_field(pair)
    result = []
    for o in orders:
        result.append({
            "order_id":    str(o.get("order_id", "")),
            "type":        o.get("type", "?"),
            "price":       float(o.get("price", 0)),
            "status":      o.get("status", "unknown"),
            "submit_time": o.get("submit_time", ""),
            "finish_time": o.get("finish_time", ""),
            "order_coin":  float(o.get(f"order_{coin}",  o.get("order_rp",  0))),
            "remain_coin": float(o.get(f"remain_{coin}", o.get("remain_rp", 0))),
        })
    return result

# ═══════════════════════════════════════════════════════════
# TRADE HISTORY
# ═══════════════════════════════════════════════════════════

def get_trade_history(
    pair:     str,
    count:    int  = 100,
    from_id:  int  = 0,
    end_id:   int  = 0,
    order:    str  = "desc",
    since:    int  = 0,
    end:      int  = 0,
) -> list:
    """
    Fetch executed trades for a pair from Indodax.
    Returns list of {trade_id, order_id, type, coin_qty, price, fee, trade_time}.
    Useful for analytics sync and P&L reconciliation.
    """
    if PAPER_MODE:
        return []
    params = {
        "pair":  pair.lower().replace("/", "_"),
        "count": count,
        "order": order,
    }
    if from_id:  params["from_id"] = from_id
    if end_id:   params["end_id"]  = end_id
    if since:    params["since"]   = since
    if end:      params["end"]     = end

    resp = _tapi_call("tradeHistory", params)
    if resp.get("success") != 1:
        return []

    coin   = _coin_field(pair)
    trades = resp["return"].get("trades", [])
    result = []
    for t in trades:
        result.append({
            "trade_id":   str(t.get("trade_id", "")),
            "order_id":   str(t.get("order_id", "")),
            "type":       t.get("type", "?"),
            "coin_qty":   float(t.get(coin, 0)),
            "price":      float(t.get("price", 0)),
            "fee":        float(t.get("fee", 0)),
            "trade_time": int(t.get("trade_time", 0)),
        })
    return result

# ═══════════════════════════════════════════════════════════
# TRANSACTION HISTORY (deposits & withdrawals)
# ═══════════════════════════════════════════════════════════

def get_trans_history() -> dict:
    """
    Fetch deposit and withdrawal history for all coins.
    Returns {withdraw: {coin: [...]}, deposit: {coin: [...]}}.
    Useful for capital reconciliation.
    """
    if PAPER_MODE:
        return {"withdraw": {}, "deposit": {}}
    resp = _tapi_call("transHistory")
    if resp.get("success") != 1:
        return {"error": resp.get("error", "transHistory failed")}
    return resp["return"]


def _sum_success_transfers(rows: list) -> float:
    total = 0.0
    for row in rows or []:
        if str(row.get("status", "")).lower() != "success":
            continue
        amount = row.get("amount")
        rp = row.get("rp")
        try:
            total += float(amount if amount not in (None, "", "0") else rp or 0)
        except Exception:
            continue
    return round(total, 0)


def get_account_funded_capital_idr(force_refresh: bool = False) -> dict:
    """
    Reconcile real account capital from successful IDR deposits minus withdrawals.
    This is the funded capital basis of the account, not the current free balance.
    """
    if PAPER_MODE:
        fallback = float(os.getenv("TOTAL_CAPITAL_IDR", "500000"))
        return {
            "net_deposit_idr": fallback,
            "gross_deposit_idr": fallback,
            "gross_withdraw_idr": 0.0,
            "source": "paper_env",
        }

    now_ts = time.time()
    if not force_refresh and _capital_reconcile_cache["data"] and now_ts - _capital_reconcile_cache["ts"] < 300:
        return _capital_reconcile_cache["data"]

    history = get_trans_history()
    if history.get("error"):
        fallback = float(os.getenv("TOTAL_CAPITAL_IDR", "500000"))
        data = {
            "net_deposit_idr": fallback,
            "gross_deposit_idr": fallback,
            "gross_withdraw_idr": 0.0,
            "source": "env_fallback",
            "error": history.get("error"),
        }
        _capital_reconcile_cache.update({"ts": now_ts, "data": data})
        return data

    deposits = history.get("deposit", {}).get("idr", [])
    withdrawals = history.get("withdraw", {}).get("idr", [])
    gross_deposit = _sum_success_transfers(deposits)
    gross_withdraw = _sum_success_transfers(withdrawals)
    net_deposit = max(0.0, gross_deposit - gross_withdraw)
    if net_deposit <= 0:
        net_deposit = float(os.getenv("TOTAL_CAPITAL_IDR", "500000"))
        source = "env_fallback"
    else:
        source = "indodax_trans_history"

    data = {
        "net_deposit_idr": round(net_deposit, 0),
        "gross_deposit_idr": round(gross_deposit, 0),
        "gross_withdraw_idr": round(gross_withdraw, 0),
        "source": source,
    }
    _capital_reconcile_cache.update({"ts": now_ts, "data": data})
    return data


def get_live_equity_snapshot(force_refresh_capital: bool = False) -> dict:
    """
    Unified live equity snapshot:
    - funded capital basis from deposit/withdraw history
    - live available IDR
    - live asset mark-to-market using public Indodax ticker fallback
    This is the single source of truth for runtime and reporting.
    """
    funded = get_account_funded_capital_idr(force_refresh=force_refresh_capital)
    funded_capital = float(funded.get("net_deposit_idr", 0) or 0)
    balance = get_balance()
    idr_available = float(balance.get("idr", 0) or 0)

    assets = []
    asset_value = 0.0
    cost_basis_total = 0.0
    positions = reconcile_exchange_inventory(balance)
    for pos in positions:
        entry_cost = float(pos.get("estimated_cost_basis_idr", 0) or 0)
        value = float(pos.get("value_idr", 0) or 0)
        unrealized = value - entry_cost
        unrealized_pct = (unrealized / entry_cost * 100.0) if entry_cost > 0 else 0.0
        assets.append({
            "symbol": pos["symbol"],
            "qty": pos["qty"],
            "price_idr": round(float(pos.get("price_idr", 0) or 0), 8),
            "value_idr": round(value, 2),
            "entry_cost_idr": round(entry_cost, 2),
            "unrealized_pnl_idr": round(unrealized, 2),
            "unrealized_pnl_pct": round(unrealized_pct, 2),
            "source": pos.get("source", ""),
            "bot_owned": bool(pos.get("bot_owned", 0)),
            "external_legacy": bool(pos.get("external_legacy", 0)),
        })
        asset_value += value
        cost_basis_total += entry_cost

    assets.sort(key=lambda x: x["value_idr"], reverse=True)
    trading_equity = max(idr_available + asset_value, 0.0)
    equity_delta = trading_equity - funded_capital
    drawdown = max(0.0, funded_capital - trading_equity)
    drawdown_pct = (drawdown / funded_capital * 100.0) if funded_capital > 0 else 0.0

    return {
        "funded_capital_idr": round(funded_capital, 0),
        "available_idr": round(idr_available, 0),
        "asset_value_idr": round(asset_value, 0),
        "cost_basis_idr": round(cost_basis_total, 0),
        "live_equity_idr": round(trading_equity, 0),
        "equity_delta_idr": round(equity_delta, 0),
        "drawdown_real_idr": round(drawdown, 0),
        "drawdown_real_pct": round(drawdown_pct, 2),
        "capital_gap_idr": round(drawdown, 0),
        "assets": assets,
        "asset_symbols": [a["symbol"] for a in assets],
        "asset_count": len(assets),
        "source": funded.get("source", "env_fallback"),
    }

# ═══════════════════════════════════════════════════════════
# LIMIT ORDER LOGIC
# ═══════════════════════════════════════════════════════════

def should_use_limit_order(entry_price: float, resistance: float = None,
                            near_resistance: bool = False) -> dict:
    """
    Decide whether to use a limit order instead of a market order.

    FORCE MARKET ORDERS: Limit orders cause "saldo beku" (frozen balance)
    when they don't fill immediately. For active trading with daily profit
    targets, market orders are better — instant execution, no frozen IDR.
    """
    # Always use MARKET orders to prevent frozen balance
    return {"use_limit": False, "limit_price": entry_price,
            "reason": "Market order (instant execution, no frozen balance)"}

def monitor_limit_order(order_id: str, pair: str, tg_notifier=None) -> dict:
    """
    Poll getOrder every 60s until the order is filled or cancelled.
    Auto-cancels after LIMIT_ORDER_TIMEOUT minutes.
    Returns final status dict.

    Runs synchronously — intended to be called in a background thread from aria_agent.
    """
    deadline = time.time() + LIMIT_ORDER_TIMEOUT * 60
    print(f"  [TRADER] ⏳ Monitoring limit order #{order_id} for {LIMIT_ORDER_TIMEOUT}m ...")
    while time.time() < deadline:
        status = get_order(order_id, pair)
        s = status.get("status", "unknown")
        if s == "filled":
            print(f"  [TRADER] ✅ Limit order #{order_id} FILLED")
            if tg_notifier:
                tg_notifier.send(f"✅ <b>LIMIT ORDER FILLED</b>\nPair: {pair.upper()}\nOrder ID: {order_id}")
            return status
        if s == "cancelled":
            print(f"  [TRADER] ❌ Limit order #{order_id} CANCELLED externally")
            return status
        time.sleep(60)  # poll every 60s (conservative rate usage)

    # Timeout — cancel the order
    print(f"  [TRADER] ⏱️  Limit order #{order_id} timed out — cancelling")
    cancel_result = cancel_order(order_id, pair, order_type="buy")
    if tg_notifier:
        tg_notifier.send(
            f"⏱️ <b>LIMIT ORDER TIMEOUT</b>\n"
            f"Pair: {pair.upper()} | Order: #{order_id}\n"
            f"Cancelled after {LIMIT_ORDER_TIMEOUT}m"
        )
    return {"status": "cancelled_timeout", "order_id": order_id, "cancel": cancel_result}

# ═══════════════════════════════════════════════════════════
# SCALE-IN MANAGEMENT
# ═══════════════════════════════════════════════════════════

def create_scale_in_plan(symbol: str, total_idr: float, entry_price: float) -> list:
    """
    Split total BUY position into tranches.
    T1: 50% immediate | T2: 30% at -2% | T3: 20% at -4%
    Returns list of tranche dicts.
    """
    if not SCALE_IN_ENABLED or total_idr <= 0:
        return [{"symbol": symbol, "tranche": 1, "idr_amount": total_idr,
                 "pct_of_total": 100, "trigger_price": entry_price,
                 "dip_pct": 0.0, "status": "IMMEDIATE"}]
    plan = []
    for i, t in enumerate(SCALE_IN_TRANCHES):
        idr     = round(total_idr * t["pct"], 0)
        trigger = round(entry_price * (1 - t["dip_trigger_pct"]), 2)
        plan.append({
            "symbol":        symbol,
            "tranche":       i + 1,
            "idr_amount":    idr,
            "pct_of_total":  round(t["pct"] * 100, 0),
            "trigger_price": trigger,
            "dip_pct":       round(t["dip_trigger_pct"] * 100, 1),
            "status":        "IMMEDIATE" if i == 0 else "PENDING",
        })
    return plan

def check_pending_tranches(plan: list, current_price: float) -> list:
    """Return tranches triggered by current price dip."""
    return [t for t in plan if t["status"] == "PENDING" and current_price <= t["trigger_price"]]

def _save_scale_plan_to_db(plan: list, signal_score: int, reasoning: str):
    """Persist pending scale-in tranches so agent can check them each cycle."""
    try:
        conn = sqlite3.connect(DB_PATH)
        cur  = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS scale_plans (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT, tranche INTEGER, idr_amount REAL,
                trigger_price REAL, dip_pct REAL,
                status TEXT, score INTEGER, reasoning TEXT, created_at TEXT
            )
        """)
        ts = datetime.now(timezone.utc).isoformat()
        for t in plan:
            cur.execute("""
                INSERT INTO scale_plans
                (symbol, tranche, idr_amount, trigger_price, dip_pct, status, score, reasoning, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (t["symbol"], t["tranche"], t["idr_amount"],
                  t["trigger_price"], t["dip_pct"],
                  t["status"], signal_score, reasoning, ts))
        conn.commit()
        conn.close()
    except Exception as e:
        print(f"  [TRADER] Scale plan save: {e}")

def get_pending_scale_plans() -> list:
    """Load all PENDING scale-in tranches from DB."""
    try:
        conn = sqlite3.connect(DB_PATH)
        cur  = conn.cursor()
        cur.execute("""
            SELECT id, symbol, tranche, idr_amount, trigger_price, dip_pct, score, reasoning
            FROM scale_plans WHERE status='PENDING'
            ORDER BY symbol, tranche
        """)
        rows = cur.fetchall()
        conn.close()
        return [{
            "id": r[0], "symbol": r[1], "tranche": r[2],
            "idr_amount": r[3], "trigger_price": r[4],
            "dip_pct": r[5], "score": r[6], "reasoning": r[7],
            "status": "PENDING",
        } for r in rows]
    except Exception as e:
        from aria_monitor import error_log_to_db
        error_log_to_db('aria_trader', 'get_pending_scale_plans', e)
        return []

def mark_scale_plan_executed(plan_id: int):
    try:
        conn = sqlite3.connect(DB_PATH)
        cur  = conn.cursor()
        cur.execute("UPDATE scale_plans SET status='EXECUTED' WHERE id=?", (plan_id,))
        conn.commit()
        conn.close()
    except Exception as e:
        from aria_monitor import error_log_to_db
        error_log_to_db('aria_trader', 'mark_scale_plan_executed', e)

def mark_scale_plan_cancelled(symbol: str):
    """Cancel all pending tranches for a symbol (e.g., trailing stop fired first)."""
    try:
        conn = sqlite3.connect(DB_PATH)
        cur  = conn.cursor()
        cur.execute("UPDATE scale_plans SET status='CANCELLED' WHERE symbol=? AND status='PENDING'",
                    (symbol.upper(),))
        conn.commit()
        conn.close()
    except Exception as e:
        from aria_monitor import error_log_to_db
        error_log_to_db('aria_trader', 'mark_scale_plan_cancelled', e)

# ═══════════════════════════════════════════════════════════
# LIVE FILL RECONCILIATION
# ═══════════════════════════════════════════════════════════

def sync_live_fills_to_db(pairs: list = None, count: int = 500) -> list:
    """
    Sync actual executed trade fills from Indodax → local `live_fills` table.

    Skips silently in PAPER_MODE (paper trades don't exist on exchange).
    Upserts by trade_id so calling multiple times is safe (idempotent).

    Args:
        pairs:  e.g. ['btc_idr', 'eth_idr', 'sol_idr']
                Defaults to all monitored IDR pairs.
        count:  Number of recent trades to fetch per pair (max 1000).

    Returns:
        List of newly inserted trade_id strings.
    """
    if PAPER_MODE:
        return []

    if pairs is None:
        # Default: all configured pairs
        pairs = ["btc_idr", "eth_idr", "sol_idr", "bnb_idr",
                 "xrp_idr", "doge_idr", "shib_idr"]

    new_fills = []
    try:
        conn = sqlite3.connect(DB_PATH)
        cur  = conn.cursor()
        # Create table once
        cur.execute("""
            CREATE TABLE IF NOT EXISTS live_fills (
                trade_id   TEXT PRIMARY KEY,
                order_id   TEXT,
                pair       TEXT,
                type       TEXT,       -- buy / sell
                coin_qty   REAL,
                price_idr  REAL,
                total_idr  REAL,       -- coin_qty × price_idr
                fee_idr    REAL,
                trade_time INTEGER,    -- Unix timestamp
                synced_at  TEXT
            )
        """)
        conn.commit()

        for pair in pairs:
            trades = get_trade_history(pair=pair, count=count)
            coin   = _coin_field(pair)
            ts_now = datetime.now(timezone.utc).isoformat()
            for t in trades:
                total = t["coin_qty"] * t["price"]
                try:
                    cur.execute("""
                        INSERT OR IGNORE INTO live_fills
                        (trade_id, order_id, pair, type, coin_qty,
                         price_idr, total_idr, fee_idr, trade_time, synced_at)
                        VALUES (?,?,?,?,?,?,?,?,?,?)
                    """, (
                        t["trade_id"], t["order_id"], pair, t["type"],
                        t["coin_qty"], t["price"], round(total, 2),
                        t.get("fee", 0), t["trade_time"], ts_now,
                    ))
                    if cur.rowcount:
                        new_fills.append(t["trade_id"])
                except Exception:
                    continue
        conn.commit()
        conn.close()
        if new_fills:
            print(f"  [TRADER] 🔄 Live fill sync: {len(new_fills)} new fills inserted")
    except Exception as e:
        print(f"  [TRADER] Live fill sync error: {e}")

    return new_fills

# ═══════════════════════════════════════════════════════════
# PLACE ORDER — Core (Market or Limit)
# ═══════════════════════════════════════════════════════════



def _market_integrity_check(pair: str, order_type: str, intended_price: float) -> dict:
    """
    Validate market data sanity before live execution.
    Blocks order if spread/deviation/slippage is abnormal.
    """
    if not MARKET_GUARD_ENABLED or PAPER_MODE:
        return {"ok": True, "reason": "guard_disabled"}
    try:
        from aria_market import get_indodax_ticker
        pair_slug = pair.lower().replace("_", "")
        t = get_indodax_ticker(pair_slug)
        if not t:
            return {"ok": False, "reason": "ticker_unavailable"}

        last_px = float(t.get("last", 0) or 0)
        bid_px = float(t.get("buy", 0) or 0)
        ask_px = float(t.get("sell", 0) or 0)
        if last_px <= 0:
            return {"ok": False, "reason": "invalid_last_price"}

        dev_pct = abs((float(intended_price) - last_px) / last_px) * 100.0
        if dev_pct > MARKET_GUARD_MAX_DEVIATION_PCT:
            return {"ok": False, "reason": f"price_deviation_{dev_pct:.2f}%"}

        if bid_px > 0 and ask_px > 0:
            mid = (bid_px + ask_px) / 2.0
            spread_pct = ((ask_px - bid_px) / mid) * 100.0 if mid > 0 else 0
            if spread_pct > MARKET_GUARD_MAX_SPREAD_PCT:
                return {"ok": False, "reason": f"wide_spread_{spread_pct:.2f}%"}

            if order_type.lower() == "buy":
                slip = ((float(intended_price) - ask_px) / ask_px) * 100.0
            else:
                slip = ((bid_px - float(intended_price)) / bid_px) * 100.0
            if slip > MARKET_GUARD_MAX_SLIPPAGE_PCT:
                return {"ok": False, "reason": f"slippage_{slip:.2f}%"}

        return {
            "ok": True,
            "reason": "ok",
            "last": round(last_px, 2),
            "bid": round(bid_px, 2),
            "ask": round(ask_px, 2),
        }
    except Exception as e:
        return {"ok": False, "reason": f"guard_error:{str(e)[:120]}"}

def place_order(
    pair:          str,
    order_type:    str,        # 'buy' or 'sell'
    price:         float,
    idr_amount:    float = 0,  # For BUY: IDR to spend
    coin_qty:      float = 0,  # For SELL: coin amount
    signal_score:  int   = 0,
    reasoning:     str   = "",
    tg_notifier          = None,
    use_limit:     bool  = False,
    limit_price:   float = 0,
) -> dict:
    """
    Core trade execution. Supports market and limit orders.

    BUY params:  pair, type=buy, price, idr=<amount_in_idr>
    SELL params: pair, type=sell, price, <coin>=<qty>  (coin field is pair-specific!)

    Paper mode: instant fill simulation.
    Live mode:  sends to Indodax TAPI, returns order_id.
    """
    pair_lower  = pair.lower().replace("/", "_").replace("idr", "_idr").replace("__", "_")
    if not pair_lower.endswith("_idr"):
        pair_lower = pair_lower + "_idr"
    coin_name   = _coin_field(pair_lower)

    exec_price  = limit_price if (use_limit and limit_price > 0) else price
    qty         = round(idr_amount / exec_price, 8) if order_type.lower() == "buy" else round(coin_qty, 8)
    total_idr   = round(qty * exec_price, 0)
    timestamp   = datetime.now(timezone.utc).isoformat()

    # ── Pre-flight validation ─────────────────────────────
    MIN_ORDER_IDR = 10_000  # Indodax minimum order
    if total_idr < MIN_ORDER_IDR and not PAPER_MODE:
        import logging as _log
        _log.getLogger("aria").warning(
            f"  ⚠️ Order too small: {order_type.upper()} {pair} | "
            f"Rp {total_idr:,.0f} < min Rp {MIN_ORDER_IDR:,.0f}")
        return {"status": "FAILED", "error": f"Below minimum Rp {MIN_ORDER_IDR:,}"}
    if qty <= 0:
        return {"status": "FAILED", "error": "Zero quantity"}
    order_kind  = "LIMIT" if use_limit else "MARKET"

    trade_info  = {
        "pair":       pair_lower.upper(),
        "type":       order_type.upper(),
        "price":      exec_price,
        "qty":        qty,
        "total_idr":  total_idr,
        "score":      signal_score,
        "reasoning":  reasoning,
        "timestamp":  timestamp,
        "mode":       "PAPER" if PAPER_MODE else "LIVE",
        "order_kind": order_kind,
    }

    if PAPER_MODE:
        result = _execute_paper_trade(trade_info, coin_name)
        _save_trade_to_db(trade_info, result)
        return result

    # ── Live: manual approval check ─────────────────────────
    if not AUTO_TRADE:
        print(f"  [TRADER] ⏸️  AUTO_TRADE_ENABLED=false. Set true in .env to execute live.")
        return {"status": "PENDING_APPROVAL", "trade": trade_info}

    # Live safety: block execution on abnormal market conditions
    guard = _market_integrity_check(pair_lower, order_type, exec_price)
    if not guard.get("ok", False):
        result = {"status": "FAILED", "error": f"Market guard blocked: {guard.get('reason', 'unknown')}"}
        trade_info["reasoning"] = f"{reasoning} | ERROR: {str(result['error'])[:160]}"
        print(f"  [TRADER] 🛡️ {result['error']} [{pair_lower}]")
        _save_trade_to_db(trade_info, result)
        return result

    # ── Build Indodax API params ────────────────────────────
    # CRITICAL: SELL uses coin-specific field name (btc/sol/eth/doge/etc)
    #           BUY uses 'idr' field
    # v2.3: Added order_type (limit/market) and client_order_id support
    import uuid
    client_oid = f"aria-{uuid.uuid4().hex[:16]}"   # Max 36 chars per API docs

    if order_type.lower() == "buy":
        if use_limit:
            # LIMIT BUY: Indodax requires coin quantity, not IDR
            # Use _round_coin_qty for correct precision (fixes PENGU integer bug)
            buy_qty_str = _round_coin_qty(pair_lower, idr_amount / exec_price)
            params = {
                "pair":            pair_lower,
                "type":            "buy",
                "price":           str(int(exec_price)),
                coin_name:         buy_qty_str,
                "order_type":      "limit",
                "client_order_id": client_oid,
            }
        else:
            # MARKET BUY: Indodax uses IDR amount
            params = {
                "pair":            pair_lower,
                "type":            "buy",
                "price":           str(int(exec_price)),
                "idr":             str(int(idr_amount)),
                "order_type":      "market",
                "client_order_id": client_oid,
            }
    else:
        # SELL: Use _round_coin_qty for correct precision
        sell_qty_str = _round_coin_qty(pair_lower, coin_qty)
        rounded_sell_qty = _qty_str_to_float(sell_qty_str)
        if rounded_sell_qty <= 0:
            result = {"status": "FAILED", "error": "Sell quantity rounded to zero"}
            trade_info["reasoning"] = f"{reasoning} | ERROR: {result['error']}"
            _save_trade_to_db(trade_info, result)
            return result
        params = {
            "pair":            pair_lower,
            "type":            "sell",
            "price":           str(int(price)),
            coin_name:         sell_qty_str,
            "order_type":      "limit" if use_limit else "market",
            "client_order_id": client_oid,
        }

    trade_info["client_order_id"] = client_oid
    resp = _tapi_call("trade", params)

    if resp.get("success") == 1:
        ret = resp["return"]
        result = {
            "status":     "EXECUTED",
            "order_id":   str(ret.get("order_id", "?")),
            "order_kind": order_kind,
            # remain_rp = IDR not yet used (partial fills); receive_<coin> = coins received
            "remain_idr": float(ret.get("remain_rp",  ret.get("remain_idr", 0))),
            "received":   float(ret.get(f"receive_{coin_name}", 0)),
        }
    else:
        result = {"status": "FAILED", "error": resp.get("error", "Unknown error")}
        trade_info["reasoning"] = f"{reasoning} | ERROR: {str(result['error'])[:160]}"
        print(f"  [TRADER] ❌ Trade FAILED [{pair_lower}]: {result['error']}")
        import logging as _log
        _log.getLogger("aria").error(f"  ❌ Trade FAILED [{pair_lower}]: {result['error']} | "
                                     f"params: {params}")

    _save_trade_to_db(trade_info, result)
    return result

# ═══════════════════════════════════════════════════════════
# CANCEL ORDER
# ═══════════════════════════════════════════════════════════

def cancel_order(order_id: str, pair: str, order_type: str = "buy") -> dict:
    """
    Cancel an open order.
    IMPORTANT: Indodax requires 'type' (buy/sell) in addition to order_id.
    """
    pair_lower = pair.lower().replace("/", "_")
    if not pair_lower.endswith("_idr"):
        pair_lower += "_idr"

    if PAPER_MODE:
        try:
            conn = sqlite3.connect(DB_PATH)
            cur  = conn.cursor()
            cur.execute("UPDATE paper_orders SET status='CANCELLED' WHERE order_id=?", (order_id,))
            conn.commit()
            conn.close()
            return {"status": "CANCELLED", "order_id": order_id}
        except Exception as e:
            return {"error": str(e)}

    # Live: must send pair + order_id + type (all required per API docs)
    resp = _tapi_call("cancelOrder", {
        "pair":     pair_lower,
        "order_id": str(order_id),
        "type":     order_type.lower(),   # "buy" or "sell" — REQUIRED by Indodax
    })

    if resp.get("success") == 1:
        ret = resp["return"]
        return {
            "status":   "CANCELLED",
            "order_id": str(ret.get("order_id", order_id)),
        }
    return {"status": "ERROR", "error": resp.get("error", "cancelOrder failed")}

def cancel_by_client_order_id(client_order_id: str, pair: str, order_type: str = "buy") -> dict:
    """Cancel order using client_order_id (v2 API method)."""
    pair_lower = pair.lower().replace("/", "_")
    if not pair_lower.endswith("_idr"):
        pair_lower += "_idr"
    if PAPER_MODE:
        return {"status": "CANCELLED", "client_order_id": client_order_id}
    resp = _tapi_call("cancelByClientOrderId", {
        "pair":            pair_lower,
        "client_order_id": str(client_order_id),
        "type":            order_type.lower(),
    })
    if resp.get("success") == 1:
        return {"status": "CANCELLED", "client_order_id": client_order_id}
    return {"status": "ERROR", "error": resp.get("error", "cancelByClientOrderId failed")}

def get_order_by_client_id(client_order_id: str, pair: str) -> dict:
    """Get order status using client_order_id (v2 API method)."""
    pair_lower = pair.lower().replace("/", "_")
    if not pair_lower.endswith("_idr"):
        pair_lower += "_idr"
    if PAPER_MODE:
        return {"status": "PAPER_MODE"}
    resp = _tapi_call("getOrderByClientOrderId", {
        "pair":            pair_lower,
        "client_order_id": str(client_order_id),
    })
    if resp.get("success") == 1:
        return resp.get("return", {})
    return {"error": resp.get("error", "getOrderByClientOrderId failed")}

# ═══════════════════════════════════════════════════════════
# SMART BUY — Wraps place_order with limit + scale-in logic
# ═══════════════════════════════════════════════════════════

def smart_buy(
    pair:            str,
    entry_price:     float,
    idr_amount:      float,
    signal_score:    int   = 0,
    reasoning:       str   = "",
    resistance:      float = None,
    near_resistance: bool  = False,
    tg_notifier            = None,
) -> dict:
    """
    Enhanced BUY entry:
      1. Limit order decision (if near resistance)
      2. Scale-in plan (T1 50% now, T2 30% at -2%, T3 20% at -4%)
      3. T1 executed immediately
      4. If limit order: starts monitoring thread for fill/timeout
      5. T2/T3 saved to DB for agent to check each scan
    """
    sym = pair.upper().replace("IDR", "").replace("_", "")

    # Step 0: Check for existing open orders (prevent duplicates)
    if not PAPER_MODE:
        try:
            existing = get_open_orders(pair)
            if isinstance(existing, list) and len(existing) > 0:
                open_buy = [o for o in existing if o.get("type") == "buy"]
                if open_buy:
                    import logging as _log
                    total_open = sum(float(o.get("remain_idr", 0)) for o in open_buy)
                    _log.getLogger("aria").info(
                        f"  ⏳ {sym} already has {len(open_buy)} open BUY order(s) "
                        f"(Rp {total_open:,.0f}) — skip duplicate")
                    return {
                        "status": "SKIPPED",
                        "reason": f"Open order exists: {len(open_buy)} buy(s), Rp {total_open:,.0f}",
                        "order_kind": "EXISTING",
                        "pending_tranches": 0,
                    }
        except Exception:
            pass  # If check fails, proceed with order

    # Step 1: Decide market vs limit
    limit_info = should_use_limit_order(entry_price, resistance, near_resistance)
    use_limit  = limit_info["use_limit"]
    exec_price = limit_info["limit_price"] if use_limit else entry_price

    # Step 2: Create scale-in plan
    plan = create_scale_in_plan(sym, idr_amount, exec_price)

    # Step 3: Execute T1
    t1      = plan[0]
    t1_note = f"[T1/{len(plan)}] {t1['pct_of_total']:.0f}%"
    result  = place_order(
        pair         = pair,
        order_type   = "buy",
        price        = entry_price,
        idr_amount   = t1["idr_amount"],
        signal_score = signal_score,
        reasoning    = f"{t1_note} | {reasoning}"[:200],
        tg_notifier  = tg_notifier,
        use_limit    = use_limit,
        limit_price  = exec_price if use_limit else 0,
    )
    result["scale_plan"] = plan
    result["tranche"]    = 1
    result["order_kind"] = "LIMIT" if use_limit else "MARKET"
    result["limit_info"] = limit_info

    # Step 4: If limit order was placed, start background monitor
    if use_limit and result.get("order_id") and result.get("status") == "EXECUTED":
        t = threading.Thread(
            target=monitor_limit_order,
            args=(result["order_id"], pair, tg_notifier),
            daemon=True,
        )
        t.start()
        result["monitoring"] = True

    # Step 5: Save pending tranches (T2, T3)
    pending = plan[1:]
    if pending and result.get("status") in ("SIMULATED", "EXECUTED"):
        _save_scale_plan_to_db(pending, signal_score, reasoning)
        result["pending_tranches"] = len(pending)
        result["tranche_triggers"] = [
            f"T{t['tranche']}: Rp {t['trigger_price']:,.0f} (-{t['dip_pct']:.0f}%)"
            for t in pending
        ]

    return result

# ═══════════════════════════════════════════════════════════
# SCALE-IN SCAN — Called from aria_agent.py each cycle
# ═══════════════════════════════════════════════════════════

def check_and_execute_scale_tranches(prices_snap: dict, tg_notifier=None) -> list:
    """
    Check all PENDING scale tranches. Execute any where current price ≤ trigger.
    Called every scan cycle from aria_agent.py.
    Returns list of executed tranche results.
    """
    pending  = get_pending_scale_plans()
    executed = []
    for t in pending:
        sym   = t["symbol"]
        price = prices_snap.get(sym, {}).get("idr", 0)
        if price <= 0:
            continue
        if price <= t["trigger_price"]:
            print(f"  [TRADER] 🔁 Scale-in T{t['tranche']} {sym}: "
                  f"price Rp {price:,.0f} ≤ trigger Rp {t['trigger_price']:,.0f}")
            result = place_order(
                pair         = sym + "_IDR",
                order_type   = "buy",
                price        = price,
                idr_amount   = t["idr_amount"],
                signal_score = t["score"],
                reasoning    = f"[T{t['tranche']} Scale-in] {t['reasoning']}"[:200],
                tg_notifier  = tg_notifier,
            )
            mark_scale_plan_executed(t["id"])
            result["symbol"]  = sym
            result["tranche"] = t["tranche"]
            executed.append(result)
            if tg_notifier:
                tg_notifier.send(
                    f"🔁 <b>SCALE-IN T{t['tranche']}</b>: {sym}\n"
                    f"Trigger: Rp {t['trigger_price']:,.0f} | "
                    f"Actual: Rp {price:,.0f}\n"
                    f"Amount: Rp {t['idr_amount']:,.0f}\n"
                    f"Status: {result.get('status','?')}"
                )
    return executed

# ═══════════════════════════════════════════════════════════
# PAPER TRADE EXECUTION
# ═══════════════════════════════════════════════════════════

def _execute_paper_trade(t: dict, coin_name: str = None) -> dict:
    """Simulate trade execution: update paper_balance in SQLite."""
    if coin_name is None:
        coin_name = t["pair"].lower().split("_")[0]
    try:
        conn = sqlite3.connect(DB_PATH, timeout=15)
        cur  = conn.cursor()
        cur.execute("PRAGMA busy_timeout = 15000")
        _init_paper_tables(cur)
        order_id = t.get("client_order_id") or f"paper-{int(time.time() * 1000)}"
        if t["type"] == "BUY":
            cur.execute("UPDATE paper_balance SET value = value - ? WHERE key = 'idr'", (t["total_idr"],))
            cur.execute("""
                INSERT INTO paper_balance (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = value + excluded.value
            """, (coin_name, t["qty"]))
        else:
            cur.execute("UPDATE paper_balance SET value = value + ? WHERE key = 'idr'", (t["total_idr"],))
            cur.execute("UPDATE paper_balance SET value = value - ? WHERE key = ?", (t["qty"], coin_name))
        cur.execute("""
            INSERT OR REPLACE INTO paper_orders
            (order_id, pair, type, price, qty, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            order_id,
            t["pair"],
            t["type"],
            t["price"],
            t["qty"],
            "FILLED",
            t["timestamp"],
        ))
        conn.commit()
        conn.close()
        return {"status": "SIMULATED", "order_kind": t.get("order_kind", "MARKET"),
                "order_id": order_id,
                "note": "📝 Paper trade — no real money used"}
    except Exception as e:
        return {"status": "ERROR", "error": str(e)}

# ═══════════════════════════════════════════════════════════
# DB HELPERS
# ═══════════════════════════════════════════════════════════

def _init_paper_tables(cur):
    cur.execute("""
        CREATE TABLE IF NOT EXISTS paper_balance (
            key TEXT PRIMARY KEY, value REAL DEFAULT 0
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS paper_orders (
            order_id TEXT PRIMARY KEY, pair TEXT, type TEXT,
            price REAL, qty REAL, status TEXT DEFAULT 'OPEN', created_at TEXT
        )
    """)
    cur.execute("INSERT OR IGNORE INTO paper_balance VALUES ('idr', 500000.0)")

def _ensure_trade_schema(cur):
    cur.execute("""
        CREATE TABLE IF NOT EXISTS trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pair TEXT, type TEXT, price REAL, qty REAL, total_idr REAL,
            status TEXT, order_id TEXT, score INTEGER, reasoning TEXT,
            mode TEXT, order_kind TEXT, timestamp TEXT
        )
    """)
    existing_cols = {row[1] for row in cur.execute("PRAGMA table_info(trades)").fetchall()}
    if "order_id" not in existing_cols:
        cur.execute("ALTER TABLE trades ADD COLUMN order_id TEXT")
    if "order_kind" not in existing_cols:
        cur.execute("ALTER TABLE trades ADD COLUMN order_kind TEXT")


def _ensure_position_schema(cur):
    cur.execute("""
        CREATE TABLE IF NOT EXISTS exchange_positions (
            symbol TEXT PRIMARY KEY,
            pair TEXT,
            source TEXT,
            qty REAL,
            price_idr REAL,
            value_idr REAL,
            estimated_cost_basis_idr REAL,
            avg_cost_idr REAL,
            bot_owned INTEGER DEFAULT 0,
            external_legacy INTEGER DEFAULT 0,
            last_trade_ts TEXT,
            first_seen_at TEXT,
            last_synced_at TEXT,
            notes TEXT
        )
    """)


def _save_trade_to_db(trade: dict, result: dict):
    try:
        conn = sqlite3.connect(DB_PATH, timeout=15)
        cur  = conn.cursor()
        cur.execute("PRAGMA busy_timeout = 15000")
        _ensure_trade_schema(cur)
        cur.execute("""
            INSERT INTO trades
            (pair, type, price, qty, total_idr, status, order_id, score, reasoning, mode, order_kind, timestamp)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            trade["pair"], trade["type"], trade["price"], trade["qty"],
            trade["total_idr"], result.get("status", "?"),
            result.get("order_id", ""), trade["score"],
            trade["reasoning"], trade["mode"],
            trade.get("order_kind", "MARKET"), trade["timestamp"],
        ))
        conn.commit()
        conn.close()
    except Exception as e:
        import logging as _log
        _log.getLogger("aria").error(f"  [TRADER] DB save error: {e}")

def init_db():
    """Create all required tables."""
    conn = sqlite3.connect(DB_PATH)
    cur  = conn.cursor()
    _init_paper_tables(cur)
    _ensure_trade_schema(cur)
    _ensure_position_schema(cur)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS signals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT, signal TEXT, score INTEGER, rsi REAL,
            volume_ratio REAL, reasoning TEXT, action TEXT, timestamp TEXT
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS portfolio_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            total_idr REAL, idr_balance REAL, coin_values TEXT, timestamp TEXT
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS learning_reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT, total_trades INTEGER, wins INTEGER, losses INTEGER,
            win_rate REAL, net_pnl_idr REAL, report_text TEXT, generated_at TEXT
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS scale_plans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT, tranche INTEGER, idr_amount REAL,
            trigger_price REAL, dip_pct REAL, status TEXT,
            score INTEGER, reasoning TEXT, created_at TEXT
        )
    """)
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

    # ── Migrations: add columns that may be missing in older DBs ──
    _migrate_add_column(cur, "scale_plans", "score", "INTEGER DEFAULT 0")
    _migrate_add_column(cur, "scale_plans", "reasoning", "TEXT DEFAULT ''")
    _migrate_add_column(cur, "trades", "order_id", "TEXT")
    _migrate_add_column(cur, "trades", "score", "INTEGER DEFAULT 0")
    _migrate_add_column(cur, "trades", "reasoning", "TEXT DEFAULT ''")
    _migrate_add_column(cur, "trades", "order_kind", "TEXT DEFAULT 'MARKET'")
    _migrate_add_column(cur, "exchange_positions", "source", "TEXT")
    _migrate_add_column(cur, "exchange_positions", "estimated_cost_basis_idr", "REAL DEFAULT 0")
    _migrate_add_column(cur, "exchange_positions", "avg_cost_idr", "REAL DEFAULT 0")
    _migrate_add_column(cur, "exchange_positions", "bot_owned", "INTEGER DEFAULT 0")
    _migrate_add_column(cur, "exchange_positions", "external_legacy", "INTEGER DEFAULT 0")
    _migrate_add_column(cur, "exchange_positions", "last_trade_ts", "TEXT")
    _migrate_add_column(cur, "exchange_positions", "first_seen_at", "TEXT")
    _migrate_add_column(cur, "exchange_positions", "last_synced_at", "TEXT")
    _migrate_add_column(cur, "exchange_positions", "notes", "TEXT DEFAULT ''")

    conn.commit()
    conn.close()


def _migrate_add_column(cur, table: str, column: str, col_type: str):
    """Safely add a column to an existing table (no-op if already exists)."""
    try:
        cur.execute(f"ALTER TABLE {table} ADD COLUMN {column} {col_type}")
    except Exception:
        pass  # Column already exists — expected


def _reconstruct_open_lot_from_live_history(cur, symbol: str) -> dict:
    pair_live = f"{symbol.lower()}_idr"
    pair_norm = f"{symbol.upper()}IDR"
    qty = 0.0
    cost = 0.0
    last_trade_ts = None
    source = ""
    rows = []
    try:
        rows = cur.execute("""
            SELECT type, coin_qty, price_idr, total_idr, fee_idr, trade_time
            FROM live_fills
            WHERE pair = ?
            ORDER BY trade_time ASC
        """, (pair_live,)).fetchall()
    except Exception:
        rows = []
    if rows:
        source = "live_fills"
        for side, coin_qty, _price, total_idr, fee_idr, trade_time in rows:
            side = str(side or "").lower()
            trade_qty = float(coin_qty or 0)
            gross = float(total_idr or 0)
            fee = float(fee_idr or 0)
            last_trade_ts = str(trade_time)
            if trade_qty <= 0:
                continue
            if side == "buy":
                qty += trade_qty
                cost += gross + fee
            elif side == "sell" and qty > 0:
                avg_cost = cost / max(qty, 1e-12)
                reduced_qty = min(qty, trade_qty)
                qty -= reduced_qty
                cost = max(0.0, cost - (avg_cost * reduced_qty))
        return {
            "qty": qty,
            "cost_basis": max(0.0, cost),
            "avg_cost": (cost / qty) if qty > 0 else 0.0,
            "source": source,
            "last_trade_ts": last_trade_ts,
        }

    try:
        rows = cur.execute("""
            SELECT type, qty, price, total_idr, timestamp
            FROM trades
            WHERE REPLACE(UPPER(pair), '_', '') = ? AND status != 'FAILED'
            ORDER BY timestamp ASC, id ASC
        """, (pair_norm,)).fetchall()
    except Exception:
        rows = []
    if rows:
        source = "local_trades"
        for side, qty_raw, _price, total_idr, trade_ts in rows:
            side = str(side or "").lower()
            trade_qty = float(qty_raw or 0)
            gross = float(total_idr or 0)
            last_trade_ts = str(trade_ts)
            if trade_qty <= 0:
                continue
            if side == "buy":
                qty += trade_qty
                cost += gross
            elif side == "sell" and qty > 0:
                avg_cost = cost / max(qty, 1e-12)
                reduced_qty = min(qty, trade_qty)
                qty -= reduced_qty
                cost = max(0.0, cost - (avg_cost * reduced_qty))
        return {
            "qty": qty,
            "cost_basis": max(0.0, cost),
            "avg_cost": (cost / qty) if qty > 0 else 0.0,
            "source": source,
            "last_trade_ts": last_trade_ts,
        }

    return {
        "qty": 0.0,
        "cost_basis": 0.0,
        "avg_cost": 0.0,
        "source": "",
        "last_trade_ts": None,
    }


def reconcile_exchange_inventory(balance: dict | None = None) -> list:
    """
    Build a local position ledger from the real exchange wallet.
    If we can match local fills/trades, mark the position bot-owned and carry
    forward a reconstructed cost basis. Otherwise tag it as external/legacy.
    """
    if balance is None:
        balance = get_balance()
    now_iso = datetime.now(timezone.utc).isoformat()
    stable_symbols = {"USDT", "USDC", "DAI", "BUSD", "TUSD", "BIDR", "IDRT"}
    skip_keys = {"SOURCE", "SERVER_TIME", "ERROR", "IDR"}
    positions = []
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    _ensure_position_schema(cur)
    seen = set()
    for key, raw_qty in (balance or {}).items():
        symbol = str(key).upper()
        if symbol in skip_keys or symbol.endswith("_HOLD") or symbol in stable_symbols:
            continue
        try:
            qty = float(raw_qty or 0)
        except Exception:
            continue
        if qty <= 0:
            continue
        seen.add(symbol)
        try:
            ticker = get_indodax_ticker(f"{symbol.lower()}idr")
            price = float(ticker.get("last", 0) or 0)
        except Exception:
            price = 0.0
        value = qty * price
        hist = _reconstruct_open_lot_from_live_history(cur, symbol)
        bot_owned = 1 if hist.get("source") else 0
        external_legacy = 0 if bot_owned else 1
        hist_qty = float(hist.get("qty", 0.0) or 0.0)
        est_cost = float(hist.get("cost_basis", 0.0) or 0.0)
        avg_cost = float(hist.get("avg_cost", 0.0) or 0.0)
        source = hist.get("source") or "exchange_legacy_estimated"
        notes = ""
        if not bot_owned:
            est_cost = value
            avg_cost = price
            notes = "No local fill history; estimated from current exchange balance"
        elif qty > 0 and avg_cost > 0:
            # The exchange wallet is the source of truth for remaining quantity.
            # If local buy/sell history is incomplete, keep the reconstructed
            # average cost but scale it to the actual wallet quantity.
            est_cost = avg_cost * qty
            qty_gap = abs(hist_qty - qty)
            if qty_gap > max(1e-9, qty * 0.01):
                notes = (
                    f"History qty mismatch: wallet={qty:.8f}, "
                    f"local={hist_qty:.8f}; cost basis scaled from avg cost"
                )
        cur.execute("""
            INSERT INTO exchange_positions (
                symbol, pair, source, qty, price_idr, value_idr,
                estimated_cost_basis_idr, avg_cost_idr, bot_owned,
                external_legacy, last_trade_ts, first_seen_at, last_synced_at, notes
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(symbol) DO UPDATE SET
                pair=excluded.pair,
                source=excluded.source,
                qty=excluded.qty,
                price_idr=excluded.price_idr,
                value_idr=excluded.value_idr,
                estimated_cost_basis_idr=excluded.estimated_cost_basis_idr,
                avg_cost_idr=excluded.avg_cost_idr,
                bot_owned=excluded.bot_owned,
                external_legacy=excluded.external_legacy,
                last_trade_ts=excluded.last_trade_ts,
                last_synced_at=excluded.last_synced_at,
                notes=excluded.notes
        """, (
            symbol, f"{symbol}IDR", source, qty, round(price, 8), round(value, 2),
            round(est_cost, 2), round(avg_cost, 8), bot_owned, external_legacy,
            hist.get("last_trade_ts"), now_iso, now_iso, notes,
        ))
        positions.append({
            "symbol": symbol,
            "pair": f"{symbol}IDR",
            "source": source,
            "qty": qty,
            "price_idr": round(price, 8),
            "value_idr": round(value, 2),
            "estimated_cost_basis_idr": round(est_cost, 2),
            "avg_cost_idr": round(avg_cost, 8),
            "bot_owned": bool(bot_owned),
            "external_legacy": bool(external_legacy),
            "last_trade_ts": hist.get("last_trade_ts"),
            "notes": notes,
        })
    if seen:
        placeholders = ",".join("?" for _ in seen)
        cur.execute(f"DELETE FROM exchange_positions WHERE symbol NOT IN ({placeholders})", tuple(seen))
    else:
        cur.execute("DELETE FROM exchange_positions")
    conn.commit()
    conn.close()
    positions.sort(key=lambda x: x["value_idr"], reverse=True)
    return positions


def get_reconciled_positions() -> list:
    try:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        _ensure_position_schema(cur)
        rows = cur.execute("""
            SELECT symbol, pair, source, qty, price_idr, value_idr,
                   estimated_cost_basis_idr, avg_cost_idr, bot_owned,
                   external_legacy, last_trade_ts, first_seen_at, last_synced_at, notes
            FROM exchange_positions
            ORDER BY value_idr DESC, symbol ASC
        """).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    except Exception:
        return []

# ═══════════════════════════════════════════════════════════
# SELF-TEST
# ═══════════════════════════════════════════════════════════

if __name__ == "__main__":
    init_db()
    print(f"\n{'='*55}")
    print(f"  ARIA Trade Executor v2.1 — Self Test")
    print(f"{'='*55}")
    print(f"  Mode        : {'📝 PAPER TRADING' if PAPER_MODE else '🔴 LIVE TRADING'}")
    print(f"  Auto Trade  : {'ON' if AUTO_TRADE else 'OFF (manual approval)'}")
    print(f"  Scale-In    : {'ON' if SCALE_IN_ENABLED else 'OFF'}")
    print(f"  Rate Limit  : {MAX_REQS_PER_MIN} req/min (API max: 180)")
    print(f"  Limit Buf.  : {LIMIT_ORDER_BUFFER*100:.1f}% below resistance")
    print(f"  Limit Tmout : {LIMIT_ORDER_TIMEOUT} minutes")

    bal = get_balance()
    print(f"\n  💰 Balance  : IDR Rp {bal.get('idr', 0):,.0f}")

    # Coin field test
    for p in ["btc_idr", "sol_idr", "shib_idr", "doge_idr", "eth_idr"]:
        print(f"  Sell field  : {p} → '{_coin_field(p)}'")

    # Scale-in plan
    plan = create_scale_in_plan("BTC", 100000, entry_price=1_600_000_000)
    print(f"\n  Scale-in plan (BTC, Rp 100.000):")
    for t in plan:
        print(f"    T{t['tranche']}: Rp {t['idr_amount']:,.0f} @ trigger Rp {t['trigger_price']:,.0f} ({-t['dip_pct']:.0f}%)")

    # Limit order decision
    li = should_use_limit_order(1_580_000_000, resistance=1_600_000_000, near_resistance=True)
    print(f"\n  Limit order decision: {li['reason']}")

    if API_KEY and not PAPER_MODE:
        print(f"\n  Testing getInfo...")
        info = get_balance()
        print(f"  IDR balance: Rp {info.get('idr', 0):,.0f}")

