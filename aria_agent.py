# ═══════════════════════════════════════════════════════════
# ARIA — Main Agent Orchestrator v2.2
# v2.2: Workflow engine, structured logging, MI engine,
#        correlation IDs, error pattern detection
# v2.1: News gate, scale-in tranches, auto-adjust risk%,
#        smart_buy() with limit + scale-in
# ═══════════════════════════════════════════════════════════
import os
import sys
import signal
import time
import sqlite3
import logging
import threading
from pathlib import Path
import schedule
from datetime import datetime, timezone, timedelta
from dotenv import load_dotenv

# Fix Windows console encoding — allow emoji/unicode output without crashes
if sys.platform == "win32":
    for stream in ("stdout", "stderr"):
        s = getattr(sys, stream, None)
        if s and hasattr(s, "reconfigure"):
            try:
                s.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass

def _bootstrap_env() -> dict:
    env_file = os.getenv("ARIA_ENV_FILE", "").strip()
    source = "default"
    if "--paper" in sys.argv:
        env_file = ".env.paper"
        source = "cli --paper"
    elif "--live" in sys.argv:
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

# ── Config ──────────────────────────────────────────────────
SCAN_INTERVAL  = int(os.getenv("SCAN_INTERVAL_MINUTES", "15"))
PAPER_MODE     = os.getenv("PAPER_TRADING",       "true").lower()  == "true"
AUTO_TRADE     = os.getenv("AUTO_TRADE_ENABLED",  "false").lower() == "true"
SCALPING_MODE  = os.getenv("SCALPING_MODE",       "false").lower() == "true"
DB_PATH        = os.getenv("DB_PATH",             "aria.db")
LOG_FILE       = os.getenv("LOG_FILE",            "aria.log")
TG_TOKEN       = os.getenv("TELEGRAM_BOT_TOKEN",  "")
TG_CHAT_ID     = os.getenv("TELEGRAM_CHAT_ID",    "")
ANTHROPIC_KEY  = os.getenv("ANTHROPIC_API_KEY",   "")
CAPITAL        = float(os.getenv("TOTAL_CAPITAL_IDR", "500000"))
REPORT_HOUR    = int(os.getenv("DAILY_REPORT_HOUR_WIB", "7"))
ANALYTICS_DAYS = int(os.getenv("ANALYTICS_PERIOD_DAYS", "30"))
PROFIT_TARGET  = float(os.getenv("PROFIT_TARGET_DAILY_IDR", "50000"))
WITHDRAWAL_PCT = float(os.getenv("WITHDRAWAL_PCT", "50"))
WITHDRAWAL_HOUR= int(os.getenv("WITHDRAWAL_ALERT_HOUR_WIB", "22"))
RESUME_HOUR    = int(os.getenv("RESUME_TRADING_HOUR_WIB", "23"))
WIB_TZ         = timezone(timedelta(hours=7))
AI_DECISION_REASONING_ENABLED = os.getenv("AI_DECISION_REASONING_ENABLED", "false").lower() == "true"
PEAK_SCAN_INTERVAL = int(os.getenv("PEAK_SCAN_INTERVAL_MINUTES", str(SCAN_INTERVAL)))
OFFPEAK_SCAN_INTERVAL = int(os.getenv(
    "OFFPEAK_SCAN_INTERVAL_MINUTES",
    str(SCAN_INTERVAL if SCALPING_MODE else SCAN_INTERVAL * 2)
))
SCALP_PROBE_ENABLED = os.getenv("SCALP_PROBE_ENABLED", "false").lower() == "true"
SCALP_PROBE_MIN_SCORE = int(os.getenv("SCALP_PROBE_MIN_SCORE", "58"))
SCALP_PROBE_MIN_PROB = float(os.getenv("SCALP_PROBE_MIN_PROBABILITY", "0.52"))
SCALP_PROBE_SIZE_MULT = float(os.getenv("SCALP_PROBE_SIZE_MULT", "0.35"))
SCALP_PROBE_MIN_IDR = float(os.getenv("SCALP_PROBE_MIN_IDR", "25000"))
SCALP_PROBE_MAX_RSI = float(os.getenv("SCALP_PROBE_MAX_RSI", "62"))
SCALP_PROBE_MAX_SPREAD_PCT = float(os.getenv("SCALP_PROBE_MAX_SPREAD_PCT", "1.40"))
SCALP_SCOUT_ENABLED = os.getenv("SCALP_SCOUT_ENABLED", "true").lower() == "true"
SCALP_SCOUT_SCORE_FLOOR = int(os.getenv("SCALP_SCOUT_SCORE_FLOOR", "52"))
SCALP_SCOUT_MAX_RSI = float(os.getenv("SCALP_SCOUT_MAX_RSI", "58"))
SCALP_SCOUT_MIN_VOLUME = float(os.getenv("SCALP_SCOUT_MIN_VOLUME", "1.35"))
SCALP_SCOUT_SIZE_MULT = float(os.getenv("SCALP_SCOUT_SIZE_MULT", "0.22"))
SCALP_SCOUT_MAX_SPREAD_PCT = float(os.getenv("SCALP_SCOUT_MAX_SPREAD_PCT", "1.20"))
SCALP_ROTATION_ENABLED = os.getenv("SCALP_ROTATION_ENABLED", "true").lower() == "true"
SCALP_ROTATION_SCORE_FLOOR = int(os.getenv("SCALP_ROTATION_SCORE_FLOOR", "44"))
SCALP_ROTATION_MIN_PROB = float(os.getenv("SCALP_ROTATION_MIN_PROBABILITY", "0.44"))
SCALP_ROTATION_MAX_RSI = float(os.getenv("SCALP_ROTATION_MAX_RSI", "42"))
SCALP_ROTATION_MIN_VOLUME = float(os.getenv("SCALP_ROTATION_MIN_VOLUME", "1.10"))
SCALP_ROTATION_SIZE_MULT = float(os.getenv("SCALP_ROTATION_SIZE_MULT", "0.18"))

# ── APP_TREND sizing (smaller starter for trending unknowns) ──
_APP_TREND_SIZE_MULT = float(os.getenv("APP_TREND_SIZE_MULT", "0.5"))
_APP_TREND_MAX_IDR   = float(os.getenv("APP_TREND_MAX_IDR", "30000"))
_APP_TREND_MIN_IDR   = float(os.getenv("APP_TREND_MIN_IDR", "10000"))
_APP_TREND_MAX_RSI   = float(os.getenv("APP_TREND_MAX_RSI", "62"))
_APP_TREND_MAX_SELL_SCORE = float(os.getenv("APP_TREND_MAX_SELL_SCORE", "34"))
_APP_TREND_MOMENTUM_NET_EDGE_BPS = int(os.getenv("APP_TREND_MOMENTUM_NET_EDGE_BPS", "100"))
_APP_TREND_MOMENTUM_EXEC_SCORE = float(os.getenv("APP_TREND_MOMENTUM_EXEC_SCORE", "55"))
_APP_TREND_MOMENTUM_PROBABILITY = float(os.getenv("APP_TREND_MOMENTUM_PROBABILITY", "0.66"))
_APP_TREND_MOMENTUM_IDLE_CASH_PCT = float(os.getenv("APP_TREND_MOMENTUM_IDLE_CASH_PCT", "55")) / 100
_APP_TREND_MOMENTUM_MAX_IDR = float(os.getenv("APP_TREND_MOMENTUM_MAX_IDR", "120000"))
_APP_TREND_MOMENTUM_SIZE_MULT = float(os.getenv("APP_TREND_MOMENTUM_SIZE_MULT", "1.10"))
_APP_TREND_CONTINUATION_ENABLED = os.getenv("APP_TREND_CONTINUATION_ENABLED", "true").lower() == "true"
_APP_TREND_CONTINUATION_MIN_CHANGE_PCT = float(os.getenv("APP_TREND_CONTINUATION_MIN_CHANGE_PCT", "5.0"))
_APP_TREND_CONTINUATION_MIN_VOLUME = float(os.getenv("APP_TREND_CONTINUATION_MIN_VOLUME", "1.20"))
_APP_TREND_CONTINUATION_MAX_RSI = float(os.getenv("APP_TREND_CONTINUATION_MAX_RSI", "66"))
_APP_TREND_CONTINUATION_MAX_SELL_SCORE = float(os.getenv("APP_TREND_CONTINUATION_MAX_SELL_SCORE", "28"))
SCALP_ROTATION_MAX_SPREAD_PCT = float(os.getenv("SCALP_ROTATION_MAX_SPREAD_PCT", "0.80"))
EDGE_GUARD_ENABLED = os.getenv("EDGE_GUARD_ENABLED", "true").lower() == "true"
EDGE_MIN_BPS_FULL = int(os.getenv("EDGE_MIN_BPS_FULL", "65"))
EDGE_MIN_BPS_PROBE = int(os.getenv("EDGE_MIN_BPS_PROBE", "85"))
EDGE_MIN_BPS_SCOUT = int(os.getenv("EDGE_MIN_BPS_SCOUT", "95"))
EDGE_MIN_BPS_ROTATION = int(os.getenv("EDGE_MIN_BPS_ROTATION", "80"))
NET_EDGE_GUARD_ENABLED = os.getenv("NET_EDGE_GUARD_ENABLED", "true").lower() == "true"
NET_EDGE_MIN_BPS_FULL = int(os.getenv("NET_EDGE_MIN_BPS_FULL", "55"))
NET_EDGE_MIN_BPS_PROBE = int(os.getenv("NET_EDGE_MIN_BPS_PROBE", "65"))
NET_EDGE_MIN_BPS_SCOUT = int(os.getenv("NET_EDGE_MIN_BPS_SCOUT", "75"))
NET_EDGE_MIN_BPS_ROTATION = int(os.getenv("NET_EDGE_MIN_BPS_ROTATION", "60"))
NET_EDGE_RESISTANCE_PREMIUM_BPS = int(os.getenv("NET_EDGE_RESISTANCE_PREMIUM_BPS", "15"))
NET_EDGE_RECLAIM_PREMIUM_BPS = int(os.getenv("NET_EDGE_RECLAIM_PREMIUM_BPS", "10"))
NET_EDGE_WEAK_BOOK_PREMIUM_BPS = int(os.getenv("NET_EDGE_WEAK_BOOK_PREMIUM_BPS", "12"))
NET_EDGE_VOLATILE_PREMIUM_BPS = int(os.getenv("NET_EDGE_VOLATILE_PREMIUM_BPS", "8"))
MIN_EXPECTED_NET_PROFIT_IDR = float(os.getenv("MIN_EXPECTED_NET_PROFIT_IDR", "1200"))
ANTI_CHURN_SYMBOL_LOOKBACK_HOURS = int(os.getenv("ANTI_CHURN_SYMBOL_LOOKBACK_HOURS", "18"))
ANTI_CHURN_SYMBOL_MAX_BAD_ROUNDTRIPS = int(os.getenv("ANTI_CHURN_SYMBOL_MAX_BAD_ROUNDTRIPS", "2"))
ANTI_CHURN_STRICT_NET_EDGE_BPS = int(os.getenv("ANTI_CHURN_STRICT_NET_EDGE_BPS", "90"))
TRADE_FEE_BPS_PER_SIDE = float(os.getenv("TRADE_FEE_BPS_PER_SIDE", "30"))
EXECUTION_INTELLIGENCE_ENABLED = os.getenv("EXECUTION_INTELLIGENCE_ENABLED", "true").lower() == "true"
EXECUTION_MIN_SCORE = float(os.getenv("EXECUTION_MIN_SCORE", "38"))
HIGH_QUALITY_SCORE = int(os.getenv("HIGH_QUALITY_SCORE", "68"))
HIGH_QUALITY_PROBABILITY = float(os.getenv("HIGH_QUALITY_PROBABILITY", "0.64"))
HIGH_QUALITY_EDGE_BPS = int(os.getenv("HIGH_QUALITY_EDGE_BPS", "110"))
HIGH_QUALITY_NET_EDGE_BPS = int(os.getenv("HIGH_QUALITY_NET_EDGE_BPS", "120"))
HIGH_QUALITY_EXEC_SCORE = float(os.getenv("HIGH_QUALITY_EXEC_SCORE", "78"))
HIGH_QUALITY_SIZE_BOOST = float(os.getenv("HIGH_QUALITY_SIZE_BOOST", "1.35"))
HIGH_QUALITY_MIN_IDR = float(os.getenv("HIGH_QUALITY_MIN_IDR", "45000"))
HIGH_QUALITY_MAX_PCT_FULL = float(os.getenv("HIGH_QUALITY_MAX_PCT_FULL", "18")) / 100
HIGH_QUALITY_MAX_PCT_ALT = float(os.getenv("HIGH_QUALITY_MAX_PCT_ALT", "12")) / 100
IDLE_CASH_SIZE_BOOST_PCT = float(os.getenv("IDLE_CASH_SIZE_BOOST_PCT", "70")) / 100
DRAWDOWN_GUARD_EDGE_BPS = int(os.getenv("DRAWDOWN_GUARD_EDGE_BPS", "120"))
DRAWDOWN_GUARD_SIZE_MULT = float(os.getenv("DRAWDOWN_GUARD_SIZE_MULT", "0.65"))
SCALP_SYMBOL_MAX_TRADES_24H = int(os.getenv("SCALP_SYMBOL_MAX_TRADES_24H", "4"))
SCALP_SYMBOL_MAX_BUYS_24H = int(os.getenv("SCALP_SYMBOL_MAX_BUYS_24H", "2"))
CAPITAL_ROUTER_ENABLED = os.getenv("CAPITAL_ROUTER_ENABLED", "true").lower() == "true"
BOT_SYMBOL_CAP_PCT = float(os.getenv("BOT_SYMBOL_CAP_PCT", "14")) / 100
LEGACY_SYMBOL_CAP_PCT = float(os.getenv("LEGACY_SYMBOL_CAP_PCT", "8")) / 100
WINNER_EXPANSION_NET_EDGE_BPS = int(os.getenv("WINNER_EXPANSION_NET_EDGE_BPS", "85"))
WINNER_EXPANSION_SIZE_MULT = float(os.getenv("WINNER_EXPANSION_SIZE_MULT", "1.35"))
WINNER_SCALE_IN_ENABLED = os.getenv("WINNER_SCALE_IN_ENABLED", "true").lower() == "true"
WINNER_SCALE_MIN_PNL_PCT = float(os.getenv("WINNER_SCALE_MIN_PNL_PCT", "4.0"))
WINNER_SCALE_MIN_SCORE = int(os.getenv("WINNER_SCALE_MIN_SCORE", "62"))
WINNER_SCALE_MIN_PROBABILITY = float(os.getenv("WINNER_SCALE_MIN_PROBABILITY", "0.62"))
WINNER_SCALE_MAX_SELL_SCORE = int(os.getenv("WINNER_SCALE_MAX_SELL_SCORE", "42"))
WINNER_SCALE_SIZE_MULT = float(os.getenv("WINNER_SCALE_SIZE_MULT", "0.95"))
LEGACY_POSITION_RISK_EXEMPT = os.getenv("LEGACY_POSITION_RISK_EXEMPT", "true").lower() == "true"
STALE_LEGACY_SOFT_SELL_SCORE = int(os.getenv("STALE_LEGACY_SOFT_SELL_SCORE", "30"))
STALE_BAG_VALUE_THRESHOLD_IDR = float(os.getenv("STALE_BAG_VALUE_THRESHOLD_IDR", "25000"))
WEAK_BAG_VALUE_THRESHOLD_IDR = float(os.getenv("WEAK_BAG_VALUE_THRESHOLD_IDR", "20000"))
WEAK_BOT_SOFT_SELL_SCORE = int(os.getenv("WEAK_BOT_SOFT_SELL_SCORE", "34"))
WEAK_BOT_RED_PNL_PCT = float(os.getenv("WEAK_BOT_RED_PNL_PCT", "-3.0"))
WEAK_BOT_LOW_BUY_SCORE = int(os.getenv("WEAK_BOT_LOW_BUY_SCORE", "45"))
WEAK_BAG_MIN_HOLD_MINUTES = int(os.getenv("WEAK_BAG_MIN_HOLD_MINUTES", "60"))
SLOT_ROUTER_ENABLED = os.getenv("SLOT_ROUTER_ENABLED", "true").lower() == "true"
SLOT_MIN_VALUE_IDR = float(os.getenv("SLOT_MIN_VALUE_IDR", "25000"))
SLOT_STRONG_EDGE_BPS = int(os.getenv("SLOT_STRONG_EDGE_BPS", "70"))
SLOT_STRONG_SCORE = int(os.getenv("SLOT_STRONG_SCORE", "60"))
SLOT_REPLACE_MIN_PNL_PCT = float(os.getenv("SLOT_REPLACE_MIN_PNL_PCT", "-3.0"))
TRADING_PROFILE    = os.getenv("TRADING_PROFILE", "LIVE")
SCALP_MIN_MOMENTUM_FULL = int(os.getenv("SCALP_MIN_MOMENTUM_FULL", "60"))
SCALP_MIN_MOMENTUM_PROBE = int(os.getenv("SCALP_MIN_MOMENTUM_PROBE", "54"))
STANDARD_PRE_TRADE_COOLDOWN_SEC = int(os.getenv("STANDARD_PRE_TRADE_COOLDOWN_SEC", "12"))
SCALP_PRE_TRADE_COOLDOWN_SEC = int(os.getenv("SCALP_PRE_TRADE_COOLDOWN_SEC", "6"))
NETWORK_ERROR_BACKOFF_SEC = int(os.getenv("NETWORK_ERROR_BACKOFF_SEC", "18"))
ADAPTIVE_MOMENTUM_ENABLED = os.getenv("ADAPTIVE_MOMENTUM_ENABLED", "true").lower() == "true"
ADAPTIVE_MOMENTUM_STEP = int(os.getenv("ADAPTIVE_MOMENTUM_STEP", "2"))
ADAPTIVE_MOMENTUM_MAX_RELAX = int(os.getenv("ADAPTIVE_MOMENTUM_MAX_RELAX", "10"))
RISK_COOLDOWN_EMPTY_SCANS = int(os.getenv("RISK_COOLDOWN_EMPTY_SCANS", "16"))
RISK_COOLDOWN_MINUTES = int(os.getenv("RISK_COOLDOWN_MINUTES", "30"))
MAX_REAL_DRAWDOWN_PCT = float(os.getenv("MAX_REAL_DRAWDOWN_PCT", "22"))

# ── Trading Pause State (22:00-23:00 WIB withdrawal window) ──
_trading_paused = False  # Global flag: True = no trading allowed

# ── Scan Health Tracking ─────────────────────────────────────
_consecutive_empty_scans = 0     # Consecutive scans with zero trade candidates
_consecutive_fallback_scans = 0  # Consecutive scans in FALLBACK snapshot mode
_EMPTY_SCAN_ALERT_THRESHOLD = 6  # Alert after 6 empty scans (~1h @ 10min interval)
_FALLBACK_ALERT_THRESHOLD = 3    # Alert after 3 fallback scans
_risk_cooldown_until_ts = 0.0    # runtime cooldown for prolonged low-quality conditions


def now_wib() -> datetime:
    return datetime.now(WIB_TZ)


def _safe_float(value, default=0.0) -> float:
    try:
        return float(value or 0)
    except (ValueError, TypeError):
        return float(default)


def _resolve_live_capital_context(prices: dict | None = None, balance: dict | None = None) -> dict:
    """
    Separate funded capital basis from current trading equity.
    Funded capital drives performance/target context.
    Trading equity drives execution/risk sizing.
    """
    snap = get_live_equity_snapshot()
    return {
        "funded_capital_idr": snap.get("funded_capital_idr", CAPITAL),
        "trading_equity_idr": snap.get("live_equity_idr", CAPITAL),
        "idr_balance_idr": snap.get("available_idr", 0),
        "asset_value_idr": snap.get("asset_value_idr", 0),
        "capital_gap_idr": snap.get("capital_gap_idr", 0),
        "drawdown_real_idr": snap.get("drawdown_real_idr", 0),
        "drawdown_real_pct": snap.get("drawdown_real_pct", 0),
        "asset_symbols": snap.get("asset_symbols", []),
        "asset_count": snap.get("asset_count", 0),
        "source": snap.get("source", "env_fallback"),
    }


def _lookup_idr_price(symbol: str, prices: dict | None = None) -> float:
    prices = prices or {}
    direct = _safe_float((prices.get(str(symbol).upper(), {}) or {}).get("idr", 0.0), 0.0)
    if direct > 0:
        return direct
    try:
        from aria_market import get_indodax_ticker
        ticker = get_indodax_ticker(f"{str(symbol).lower()}idr")
        return _safe_float(ticker.get("last", 0.0), 0.0)
    except Exception:
        return 0.0


def _sell_threshold_profile(regime: str = "UNKNOWN") -> dict:
    """
    Drawdown-aware sell profile.
    Larger real drawdown -> protect equity earlier.
    """
    ctx = _resolve_live_capital_context()
    dd_pct = _safe_float(ctx.get("drawdown_real_pct", 0), 0.0)
    profile = {
        "drawdown_real_pct": round(dd_pct, 2),
        "signal_min": AUTO_SELL_SIGNAL_MIN,
        "smart_exit_min": AUTO_SELL_SMART_EXIT_MIN,
        "tighten_min": AUTO_TIGHTEN_SELL_MIN,
        "harvest_min_profit_idr": HARVEST_MIN_PROFIT_IDR,
    }
    if dd_pct >= 20:
        profile["signal_min"] = max(45, AUTO_SELL_SIGNAL_MIN - 8)
        profile["smart_exit_min"] = max(55, AUTO_SELL_SMART_EXIT_MIN - 10)
        profile["tighten_min"] = max(25, AUTO_TIGHTEN_SELL_MIN - 8)
        profile["harvest_min_profit_idr"] = max(8_000, HARVEST_MIN_PROFIT_IDR * 0.65)
    elif dd_pct >= 12:
        profile["signal_min"] = max(50, AUTO_SELL_SIGNAL_MIN - 5)
        profile["smart_exit_min"] = max(60, AUTO_SELL_SMART_EXIT_MIN - 6)
        profile["tighten_min"] = max(28, AUTO_TIGHTEN_SELL_MIN - 5)
        profile["harvest_min_profit_idr"] = max(10_000, HARVEST_MIN_PROFIT_IDR * 0.8)

    regime = str(regime or "UNKNOWN").upper()
    if regime == "TRENDING":
        profile["signal_min"] = min(75, profile["signal_min"] + 3)
        profile["smart_exit_min"] = min(85, profile["smart_exit_min"] + 4)
        profile["tighten_min"] = min(50, profile["tighten_min"] + 2)
    elif regime in ("TRANSITION", "RANGING"):
        profile["signal_min"] = max(45, profile["signal_min"] - 2)
        profile["smart_exit_min"] = max(55, profile["smart_exit_min"] - 3)
        profile["tighten_min"] = max(24, profile["tighten_min"] - 2)
    elif regime == "VOLATILE":
        profile["signal_min"] = max(42, profile["signal_min"] - 4)
        profile["smart_exit_min"] = max(50, profile["smart_exit_min"] - 6)
        profile["tighten_min"] = max(22, profile["tighten_min"] - 4)

    profile["regime"] = regime
    return profile


def _get_snapshot_fallback() -> dict:
    """Keep scan cycle alive even when full market snapshot is partially unavailable."""
    try:
        prices = get_prices() or {}
    except Exception:
        prices = {}
    return {
        "prices": prices,
        "fear_greed": {"value": "?", "label": "Unknown"},
        "global": {"btc_dominance": "?"},
        "news_risk": {"active": False, "reason": "fallback snapshot", "recommendation": "CAUTION"},
        "trending_dex": [],
        "trending_cg": [],
        "indodax_summaries": {},
        "snapshot_mode": "FALLBACK",
    }


def _get_market_summary_metrics(snap: dict | None, symbol: str) -> dict:
    summaries = (snap or {}).get("indodax_summaries", {}) or {}
    if not summaries:
        return {}
    ticker = None
    for key in (f"{str(symbol).lower()}idr", f"{str(symbol).lower()}_idr"):
        ticker = summaries.get(key)
        if ticker:
            break
    if not isinstance(ticker, dict):
        return {}
    last = _safe_float(ticker.get("last", 0), 0.0)
    if last <= 0:
        return {}
    high = _safe_float(ticker.get("high", last), last)
    low = _safe_float(ticker.get("low", last), last)
    buy = _safe_float(ticker.get("buy", last), last)
    sell = _safe_float(ticker.get("sell", last), last)
    return {
        "vol_idr": _safe_float(ticker.get("vol_idr", 0), 0.0),
        "range_pct": ((high - low) / last * 100) if last > 0 else 0.0,
        "spread_pct": ((sell - buy) / last * 100) if last > 0 else 100.0,
    }


def _is_liquid_momentum_summary(metrics: dict) -> bool:
    if not metrics:
        return False
    return (
        metrics.get("vol_idr", 0) >= 1_000_000_000 and
        metrics.get("range_pct", 0) >= 8.0 and
        metrics.get("spread_pct", 100) <= 0.75
    )


def _recent_symbol_cashflow(symbol: str, lookback_hours: int = 18) -> dict:
    try:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        rows = cur.execute(
            """
            SELECT type, total_idr, status, timestamp
            FROM trades
            WHERE mode='LIVE'
              AND pair = ?
              AND status='EXECUTED'
              AND timestamp >= datetime('now', ?)
            ORDER BY timestamp DESC
            """,
            (f"{str(symbol).upper()}_IDR", f"-{int(lookback_hours)} hours"),
        ).fetchall()
        conn.close()
    except Exception:
        return {"buy_count": 0, "sell_count": 0, "net_cashflow": 0.0}

    buy_count = 0
    sell_count = 0
    net_cashflow = 0.0
    for row in rows:
        total = _safe_float(row["total_idr"], 0.0)
        if str(row["type"]).upper() == "BUY":
            buy_count += 1
            net_cashflow -= total
        elif str(row["type"]).upper() == "SELL":
            sell_count += 1
            net_cashflow += total
    return {
        "buy_count": buy_count,
        "sell_count": sell_count,
        "net_cashflow": net_cashflow,
    }


def _recent_symbol_activity(symbol: str, lookback_hours: int = 24) -> dict:
    try:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        rows = cur.execute(
            """
            SELECT type, status
            FROM trades
            WHERE mode='LIVE'
              AND pair = ?
              AND status='EXECUTED'
              AND timestamp >= datetime('now', ?)
            """,
            (f"{str(symbol).upper()}_IDR", f"-{int(lookback_hours)} hours"),
        ).fetchall()
        conn.close()
    except Exception:
        return {"trade_count": 0, "buy_count": 0, "sell_count": 0}

    buy_count = sum(1 for row in rows if str(row["type"]).upper() == "BUY")
    sell_count = sum(1 for row in rows if str(row["type"]).upper() == "SELL")
    return {
        "trade_count": len(rows),
        "buy_count": buy_count,
        "sell_count": sell_count,
    }


def _is_symbol_fatigued(symbol: str) -> tuple[bool, str]:
    stats = _recent_symbol_cashflow(symbol)
    round_trips = min(stats["buy_count"], stats["sell_count"])
    if round_trips >= 2 and stats["net_cashflow"] <= 0:
        return True, f"fatigue: {round_trips} round-trips | net Rp {stats['net_cashflow']:,.0f}"
    if stats["buy_count"] >= 3 and stats["sell_count"] == 0:
        return True, f"fatigue: {stats['buy_count']} recent buys without exit"
    return False, ""


def _is_symbol_concentrated(symbol: str) -> tuple[bool, str]:
    activity = _recent_symbol_activity(symbol)
    if activity["trade_count"] >= SCALP_SYMBOL_MAX_TRADES_24H:
        return True, f"concentration: {activity['trade_count']} trades in 24h"
    if activity["buy_count"] >= SCALP_SYMBOL_MAX_BUYS_24H and activity["sell_count"] >= 1:
        return True, f"concentration: {activity['buy_count']} buys in 24h"
    return False, ""


def _scalp_entry_context(sig: dict) -> tuple[bool, str]:
    """Ultra-fast scalp context: 1m/5m decide, 15m=soft, 1H=bias only."""
    tf_trigger = sig.get("tf_1m") or {}
    tf_fast = sig.get("tf_5m") or sig.get("tf_15m") or sig.get("tf_1h", {}) or {}
    tf_filter = sig.get("tf_15m") or {}
    tf_ctx = sig.get("tf_1h", {}) or {}
    trigger_trend = str(tf_trigger.get("ema_trend", sig.get("trend_1m", "UNKNOWN"))).upper()
    fast_trend = str(tf_fast.get("ema_trend", sig.get("trend_5m", sig.get("trend_15m", "UNKNOWN")))).upper()
    filter_trend = str(tf_filter.get("ema_trend", sig.get("trend_15m", "UNKNOWN"))).upper()
    ctx_trend = str(tf_ctx.get("ema_trend", sig.get("trend_1h", "UNKNOWN"))).upper()
    fast_macd = tf_fast.get("macd", {}) or {}
    fast_stoch = tf_fast.get("stoch", {}) or {}
    fast_sr = tf_fast.get("support_resistance", {}) or {}
    trigger_macd = tf_trigger.get("macd", {}) or {}
    trigger_stoch = tf_trigger.get("stoch", {}) or {}
    trigger_sr = tf_trigger.get("support_resistance", {}) or {}

    # Only hard-block when EXECUTION timeframes (1m+5m) are both bearish
    # with zero reversal signal. This is the only true danger.
    if fast_trend == "BEARISH" and trigger_trend == "BEARISH" and not (
        fast_macd.get("crossover") or fast_stoch.get("oversold") or fast_sr.get("near_support") or
        trigger_macd.get("crossover") or trigger_stoch.get("k_cross_d_up") or trigger_sr.get("near_support")
    ):
        return False, "Execution TFs (1m+5m) bearish, no reversal"

    # 5m bearish alone: allow if 1m shows reversal (first reversal candle)
    if fast_trend == "BEARISH" and not (
        fast_macd.get("crossover") or fast_stoch.get("oversold") or fast_sr.get("near_support") or
        trigger_trend == "BULLISH"
    ):
        return False, "5m bearish, no 1m reversal"

    # 15m bearish = SOFT CONTEXT, not a veto. Only note it.
    # 1H bearish = BIAS ONLY, never blocks.
    # 1m bearish with no reversal signal — still allow if 5m is bullish
    if tf_trigger.get("valid") and trigger_trend == "BEARISH" and fast_trend != "BULLISH" and not (
        trigger_macd.get("crossover") or trigger_stoch.get("k_cross_d_up") or trigger_sr.get("near_support")
    ):
        return False, "1m bearish, 5m not bullish"

    note = "1m/5m execution"
    if filter_trend == "BEARISH":
        note += " (15m headwind)"
    if ctx_trend == "BEARISH":
        note += " (1H headwind)"
    return True, note


def _is_scalp_probe_candidate(sig: dict, snap: dict | None = None) -> tuple[bool, str]:
    if not SCALP_PROBE_ENABLED:
        return False, "Scalp probe disabled"
    if sig.get("signal") not in ("WATCH", "BUY"):
        return False, "Not a watch/buy setup"
    if sig.get("signal") == "BUY":
        return False, "Already a full BUY setup"
    # MTF confirmed is a bonus, not a gate — ultra-fast scalp model
    if sig.get("score", 0) < SCALP_PROBE_MIN_SCORE:
        return False, f"Score {sig.get('score', 0)} < {SCALP_PROBE_MIN_SCORE}"
    if sig.get("probability", 0.0) < SCALP_PROBE_MIN_PROB:
        return False, f"Probability {sig.get('probability', 0.0):.0%} < {SCALP_PROBE_MIN_PROB:.0%}"
    regime_name = str(sig.get("regime", {}).get("regime", "UNKNOWN")).upper()
    # VOLATILE is fine for scalping — just needs execution TF alignment
    tf_fast = sig.get("tf_15m") or sig.get("tf_1h", {}) or {}
    if tf_fast.get("volume_divergence", {}).get("bearish"):
        return False, "Bearish volume divergence"
    if tf_fast.get("support_resistance", {}).get("near_resistance"):
        return False, "Near resistance"
    rsi = _safe_float(sig.get("rsi", 50), 50.0)
    if rsi > SCALP_PROBE_MAX_RSI:
        return False, f"RSI {rsi:.1f} > {SCALP_PROBE_MAX_RSI}"
    vol_ratio = _safe_float(sig.get("volume_ratio", 1.0), 1.0)
    if vol_ratio < 1.15:
        return False, f"Volume {vol_ratio:.2f}x < 1.15x"
    context_ok, context_reason = _scalp_entry_context(sig)
    if not context_ok:
        return False, context_reason
    market_metrics = _get_market_summary_metrics(snap, sig.get("symbol", ""))
    if market_metrics and market_metrics.get("spread_pct", 0) > SCALP_PROBE_MAX_SPREAD_PCT:
        return False, f"Spread {market_metrics.get('spread_pct', 0):.2f}% > {SCALP_PROBE_MAX_SPREAD_PCT:.2f}%"
    return True, "WATCH setup promoted to scalp probe"


def _is_scalp_scout_candidate(sig: dict, snap: dict | None = None, empty_scan_streak: int = 0) -> tuple[bool, str]:
    """
    Selectively promote near-miss WATCH setups when the market is quiet.
    This is narrower than a probe: it only activates after repeated empty scans
    and requires supportive MI / structure to avoid broad threshold drift.
    """
    if not SCALP_SCOUT_ENABLED:
        return False, "Scalp scout disabled"
    market_metrics = _get_market_summary_metrics(snap, sig.get("symbol", ""))
    required_empty_streak = 2 if _is_liquid_momentum_summary(market_metrics) else 4
    if empty_scan_streak < required_empty_streak:
        return False, f"Empty streak {empty_scan_streak} < {required_empty_streak}"
    if sig.get("signal") != "WATCH":
        return False, "Scout only promotes WATCH setups"
    # MTF confirmed is advisory for scout, not a hard gate

    score = _safe_float(sig.get("score", 0), 0.0)
    probability = _safe_float(sig.get("probability", 0.0), 0.0)
    rsi = _safe_float(sig.get("rsi", 50), 50.0)
    vol_ratio = _safe_float(sig.get("volume_ratio", 1.0), 1.0)
    mi_bonus = _safe_float(sig.get("mi_bonus", 0.0), 0.0)
    mi_conf = _safe_float(sig.get("mi_confidence", 0.0), 0.0)
    mi_trend = str(sig.get("mi_trend", "NEUTRAL")).upper()
    regime_name = str(sig.get("regime", {}).get("regime", "UNKNOWN")).upper()
    tf_fast = sig.get("tf_15m") or sig.get("tf_1h", {}) or {}
    support_res = tf_fast.get("support_resistance", {}) or {}
    vol_div = tf_fast.get("volume_divergence", {}) or {}
    macd = tf_fast.get("macd", {}) or {}
    stoch = tf_fast.get("stoch", {}) or {}

    if regime_name not in ("TRENDING", "TRANSITION", "RANGING"):
        return False, f"Regime {regime_name}"
    context_ok, context_reason = _scalp_entry_context(sig)
    if not context_ok:
        return False, context_reason
    score_floor = SCALP_SCOUT_SCORE_FLOOR - 2 if _is_liquid_momentum_summary(market_metrics) else SCALP_SCOUT_SCORE_FLOOR
    if score < score_floor:
        return False, f"Score {score:.0f} < {score_floor}"
    if probability < max(0.50, SCALP_PROBE_MIN_PROB - 0.02):
        return False, f"Probability {probability:.0%} too low"
    if rsi > SCALP_SCOUT_MAX_RSI:
        return False, f"RSI {rsi:.1f} > {SCALP_SCOUT_MAX_RSI}"
    min_volume = max(1.10, SCALP_SCOUT_MIN_VOLUME - 0.15) if _is_liquid_momentum_summary(market_metrics) else SCALP_SCOUT_MIN_VOLUME
    if vol_ratio < min_volume:
        return False, f"Volume {vol_ratio:.2f}x < {min_volume:.2f}x"
    if market_metrics and market_metrics.get("spread_pct", 0) > SCALP_SCOUT_MAX_SPREAD_PCT:
        return False, f"Spread {market_metrics.get('spread_pct', 0):.2f}% > {SCALP_SCOUT_MAX_SPREAD_PCT:.2f}%"
    if support_res.get("near_resistance"):
        return False, "Near resistance"
    if vol_div.get("bearish"):
        return False, "Bearish volume divergence"

    quality_votes = 0
    reasons = []
    if support_res.get("near_support"):
        quality_votes += 1
        reasons.append("near support")
    if macd.get("crossover"):
        quality_votes += 1
        reasons.append("macd bull cross")
    if stoch.get("oversold"):
        quality_votes += 1
        reasons.append("stoch reset")
    if mi_bonus >= 2 and mi_conf >= 0.45:
        quality_votes += 1
        reasons.append(f"MI +{mi_bonus:.0f}")
    if mi_trend in ("ACCUMULATION", "RECOVERY"):
        quality_votes += 1
        reasons.append(f"MI trend {mi_trend.lower()}")

    fg_value = (snap or {}).get("fear_greed", {}).get("value")
    try:
        fg_num = float(fg_value)
    except (TypeError, ValueError):
        fg_num = 50.0
    if fg_num <= 45:
        quality_votes += 1
        reasons.append(f"fg {fg_num:.0f}")

    if quality_votes < 2:
        return False, "Not enough scout confirmations"
    return True, "Scout scalp: " + ", ".join(reasons[:3])


def _is_scalp_rotation_candidate(sig: dict, snap: dict | None = None, empty_scan_streak: int = 0) -> tuple[bool, str]:
    if not SCALP_ROTATION_ENABLED:
        return False, "Rotation lane disabled"
    if empty_scan_streak < 1:
        return False, f"Empty streak {empty_scan_streak} < 1"
    if sig.get("signal") not in ("HOLD", "WATCH"):
        return False, "Rotation only promotes HOLD/WATCH setups"

    market_metrics = _get_market_summary_metrics(snap, sig.get("symbol", ""))
    if not _is_liquid_momentum_summary(market_metrics):
        return False, "Not a liquid momentum leader"

    regime_name = str(sig.get("regime", {}).get("regime", "UNKNOWN")).upper()
    score = _safe_float(sig.get("score", 0), 0.0)
    probability = _safe_float(sig.get("probability", 0.0), 0.0)
    rsi = _safe_float(sig.get("rsi", 50), 50.0)
    vol_ratio = _safe_float(sig.get("volume_ratio", 1.0), 1.0)
    tf_fast = sig.get("tf_15m") or sig.get("tf_1h", {}) or {}
    vol_div = tf_fast.get("volume_divergence", {}) or {}
    support_res = tf_fast.get("support_resistance", {}) or {}
    stoch = tf_fast.get("stoch", {}) or {}
    macd = tf_fast.get("macd", {}) or {}
    mi_bonus = _safe_float(sig.get("mi_bonus", 0.0), 0.0)

    if regime_name not in ("TRENDING", "TRANSITION"):
        return False, f"Regime {regime_name}"
    context_ok, context_reason = _scalp_entry_context(sig)
    if not context_ok:
        return False, context_reason
    if score < SCALP_ROTATION_SCORE_FLOOR:
        return False, f"Score {score:.0f} < {SCALP_ROTATION_SCORE_FLOOR}"
    if probability < SCALP_ROTATION_MIN_PROB:
        return False, f"Probability {probability:.0%} < {SCALP_ROTATION_MIN_PROB:.0%}"
    if rsi > SCALP_ROTATION_MAX_RSI:
        return False, f"RSI {rsi:.1f} > {SCALP_ROTATION_MAX_RSI}"
    if vol_ratio < SCALP_ROTATION_MIN_VOLUME:
        return False, f"Volume {vol_ratio:.2f}x < {SCALP_ROTATION_MIN_VOLUME:.2f}x"
    if market_metrics.get("spread_pct", 100) > SCALP_ROTATION_MAX_SPREAD_PCT:
        return False, f"Spread {market_metrics.get('spread_pct', 0):.2f}% > {SCALP_ROTATION_MAX_SPREAD_PCT:.2f}%"
    if vol_div.get("bearish"):
        return False, "Bearish volume divergence"
    if support_res.get("near_resistance"):
        return False, "Near resistance"
    if not (stoch.get("oversold") or macd.get("crossover") or mi_bonus >= 2):
        return False, "Not enough rotation confirmations"
    return True, "Rotation scalp: liquid leader"


def _summarize_scalp_gate_failures(signals: list, snap: dict | None = None, empty_scan_streak: int = 0) -> dict:
    summary = {
        "probe": {},
        "scout": {},
        "rotation": {},
        "watch_count": 0,
        "rotation_pool": 0,
    }
    for sig in signals:
        signal_name = sig.get("signal")
        if signal_name == "WATCH":
            summary["watch_count"] += 1
            is_probe, probe_reason = _is_scalp_probe_candidate(sig, snap)
            if not is_probe:
                summary["probe"][probe_reason] = summary["probe"].get(probe_reason, 0) + 1
            is_scout, scout_reason = _is_scalp_scout_candidate(sig, snap, empty_scan_streak=empty_scan_streak)
            if not is_scout:
                summary["scout"][scout_reason] = summary["scout"].get(scout_reason, 0) + 1
        if signal_name in ("HOLD", "WATCH"):
            market_metrics = _get_market_summary_metrics(snap, sig.get("symbol", ""))
            if _is_liquid_momentum_summary(market_metrics):
                summary["rotation_pool"] += 1
                is_rotation, rotation_reason = _is_scalp_rotation_candidate(sig, snap, empty_scan_streak=empty_scan_streak)
                if not is_rotation:
                    summary["rotation"][rotation_reason] = summary["rotation"].get(rotation_reason, 0) + 1
    return summary


def _format_gate_leaders(summary: dict, key: str, limit: int = 3) -> str:
    bucket = summary.get(key, {}) or {}
    if not bucket:
        return "none"
    leaders = sorted(bucket.items(), key=lambda item: (-item[1], item[0]))[:limit]
    return ", ".join(f"{reason} ({count})" for reason, count in leaders)


def _min_edge_bps_for_trade(trade_mode: str) -> int:
    mode = str(trade_mode or "FULL").upper()
    return {
        "FULL": EDGE_MIN_BPS_FULL,
        "SCALP_PROBE": EDGE_MIN_BPS_PROBE,
        "SCALP_SCOUT": EDGE_MIN_BPS_SCOUT,
        "SCALP_ROTATION": EDGE_MIN_BPS_ROTATION,
    }.get(mode, EDGE_MIN_BPS_FULL)


def _min_net_edge_bps_for_trade(trade_mode: str) -> int:
    mode = str(trade_mode or "FULL").upper()
    return {
        "FULL": NET_EDGE_MIN_BPS_FULL,
        "SCALP_PROBE": NET_EDGE_MIN_BPS_PROBE,
        "SCALP_SCOUT": NET_EDGE_MIN_BPS_SCOUT,
        "SCALP_ROTATION": NET_EDGE_MIN_BPS_ROTATION,
    }.get(mode, NET_EDGE_MIN_BPS_FULL)


def _recent_bad_roundtrip_count(symbol: str, lookback_hours: int = ANTI_CHURN_SYMBOL_LOOKBACK_HOURS) -> int:
    sym = str(symbol or "").upper()
    if not sym:
        return 0
    try:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        row = cur.execute(
            """
            SELECT COUNT(*)
            FROM trade_attributions
            WHERE symbol = ?
              AND classification IN ('FEE_CHURN', 'BAD_ENTRY_OR_EXIT')
              AND datetime(created_at) >= datetime('now', ?)
            """,
            (sym, f"-{int(max(1, lookback_hours))} hours"),
        ).fetchone()
        conn.close()
        return int(row[0] or 0) if row else 0
    except Exception:
        return 0


def _effective_net_edge_floor(trade_mode: str, sig: dict, execution_ctx: dict | None = None) -> tuple[int, list[str]]:
    floor = _min_net_edge_bps_for_trade(trade_mode)
    reasons: list[str] = []
    execution_ctx = execution_ctx or {}
    notes = {str(n) for n in (execution_ctx.get("notes", []) or [])}
    regime = str(sig.get("regime", {}).get("regime", "")).upper()
    symbol = sig.get("symbol", "?")

    if "near_resistance" in notes:
        floor += NET_EDGE_RESISTANCE_PREMIUM_BPS
        reasons.append("near_resistance")
    if "reclaim_zone" in notes:
        floor += NET_EDGE_RECLAIM_PREMIUM_BPS
        reasons.append("reclaim_zone")
    if "weak_bid" in notes or "ask_heavy" in notes:
        floor += NET_EDGE_WEAK_BOOK_PREMIUM_BPS
        reasons.append("weak_book")
    if regime == "VOLATILE":
        floor += NET_EDGE_VOLATILE_PREMIUM_BPS
        reasons.append("volatile")

    bad_roundtrips = _recent_bad_roundtrip_count(symbol)
    if bad_roundtrips >= ANTI_CHURN_SYMBOL_MAX_BAD_ROUNDTRIPS:
        floor = max(floor, ANTI_CHURN_STRICT_NET_EDGE_BPS)
        reasons.append(f"recent_churn={bad_roundtrips}")

    return floor, reasons


def _get_execution_intelligence(sig: dict, snap: dict | None = None) -> dict:
    ctx = {
        "score": 50.0,
        "imbalance": 1.0,
        "spread_pct": 0.0,
        "slippage_pct": 0.0,
        "sentiment": "NEUTRAL",
        "notes": [],
    }
    market_metrics = _get_market_summary_metrics(snap, sig.get("symbol", "?"))
    spread_pct = _safe_float(market_metrics.get("spread_pct", 0.0), 0.0)
    vol_idr = _safe_float(market_metrics.get("vol_idr", 0.0), 0.0)
    ctx["spread_pct"] = spread_pct
    if not EXECUTION_INTELLIGENCE_ENABLED:
        ctx["notes"].append("exec_disabled")
        return ctx
    try:
        from aria_market import get_combined_orderbook_depth
        ob = get_combined_orderbook_depth(sig.get("symbol", "?"))
    except Exception:
        ob = {}
    imbalance = _safe_float(ob.get("combined_imbalance", 1.0), 1.0)
    sentiment = str(ob.get("sentiment", "NEUTRAL")).upper()
    ctx["imbalance"] = imbalance
    ctx["sentiment"] = sentiment
    ctx["slippage_pct"] = round(
        max(0.03, spread_pct * 0.35 + max(0.0, (1.0 - min(imbalance, 1.0))) * 0.30),
        4,
    )

    score = 50.0
    if spread_pct <= 0.40:
        score += 9
        ctx["notes"].append("tight_spread")
    elif spread_pct <= 0.80:
        score += 4
        ctx["notes"].append("tradable_spread")
    elif spread_pct >= 1.80:
        score -= 12
        ctx["notes"].append("wide_spread")

    if imbalance >= 1.35:
        score += 10
        ctx["notes"].append("bid_imbalance")
    elif imbalance >= 1.10:
        score += 5
        ctx["notes"].append("lean_bid")
    elif imbalance <= 0.75:
        score -= 12
        ctx["notes"].append("ask_heavy")
    elif imbalance <= 0.92:
        score -= 6
        ctx["notes"].append("weak_bid")

    if sentiment == "STRONG_BUY":
        score += 6
    elif sentiment == "BUY":
        score += 3
    elif sentiment == "SELL":
        score -= 4
    elif sentiment == "STRONG_SELL":
        score -= 8

    tf_1m = sig.get("tf_1m", {}) or {}
    tf_5m = sig.get("tf_5m", {}) or {}
    if tf_1m.get("support_resistance", {}).get("near_support"):
        score += 6
        ctx["notes"].append("micro_support")
    if tf_5m.get("support_resistance", {}).get("near_support"):
        score += 5
        ctx["notes"].append("reclaim_zone")
    if tf_1m.get("macd", {}).get("crossover"):
        score += 4
        ctx["notes"].append("macd_1m")
    if tf_5m.get("macd", {}).get("crossover"):
        score += 5
        ctx["notes"].append("macd_5m")
    if tf_1m.get("ema_trend") == "BULLISH":
        score += 3
    if tf_5m.get("ema_trend") == "BULLISH":
        score += 5
    if tf_5m.get("support_resistance", {}).get("near_resistance"):
        score -= 8
        ctx["notes"].append("near_resistance")
    if vol_idr >= 1_000_000_000:
        score += 4
        ctx["notes"].append("deep_liquidity")
    elif vol_idr < 150_000_000:
        score -= 6
        ctx["notes"].append("thin_book")

    ctx["score"] = max(0.0, min(100.0, round(score, 1)))
    return ctx


def _validate_app_trend_entry(sig: dict) -> tuple[bool, str]:
    if not sig.get("_app_trend"):
        return True, "not app trend"

    tf_1m = sig.get("tf_1m") or {}
    tf_5m = sig.get("tf_5m") or sig.get("tf_15m") or {}
    sr_1m = tf_1m.get("support_resistance", {}) or {}
    sr_5m = tf_5m.get("support_resistance", {}) or {}
    stoch_1m = tf_1m.get("stoch", {}) or {}
    stoch_5m = tf_5m.get("stoch", {}) or {}
    macd_1m = tf_1m.get("macd", {}) or {}
    macd_5m = tf_5m.get("macd", {}) or {}

    rsi = _safe_float(sig.get("rsi", 50), 50.0)
    sell_score = _safe_float(sig.get("sell_score", 0), 0.0)
    change24 = _safe_float(sig.get("change24", 0), 0.0)
    volume_ratio = _safe_float(sig.get("volume_ratio", 1.0), 1.0)
    trend_1m = str(tf_1m.get("ema_trend", sig.get("trend_1m", ""))).upper()
    trend_5m = str(tf_5m.get("ema_trend", sig.get("trend_5m", sig.get("trend_15m", "")))).upper()

    pullback_trigger = any([
        sr_1m.get("near_support"),
        sr_5m.get("near_support"),
        stoch_1m.get("k_cross_d_up"),
        stoch_5m.get("oversold"),
        stoch_5m.get("k_cross_d_up"),
        macd_1m.get("crossover"),
    ])
    reclaim_trigger = macd_5m.get("crossover") and str(tf_1m.get("ema_trend", sig.get("trend_1m", ""))).upper() == "BULLISH"
    continuation_trigger = (
        _APP_TREND_CONTINUATION_ENABLED and
        trend_1m == "BULLISH" and
        trend_5m == "BULLISH" and
        change24 >= _APP_TREND_CONTINUATION_MIN_CHANGE_PCT and
        volume_ratio >= _APP_TREND_CONTINUATION_MIN_VOLUME and
        rsi <= _APP_TREND_CONTINUATION_MAX_RSI and
        sell_score <= _APP_TREND_CONTINUATION_MAX_SELL_SCORE and
        not sr_1m.get("near_resistance") and
        not sr_5m.get("near_resistance") and
        any([
            macd_1m.get("crossover"),
            macd_5m.get("crossover"),
            stoch_1m.get("k_cross_d_up"),
            stoch_5m.get("k_cross_d_up"),
        ])
    )

    if rsi >= _APP_TREND_MAX_RSI and not pullback_trigger:
        return False, f"APP_TREND overheat RSI {rsi:.1f}"
    if sell_score >= _APP_TREND_MAX_SELL_SCORE and not sr_5m.get("near_support"):
        return False, f"APP_TREND sell pressure {sell_score:.0f}"
    if continuation_trigger:
        return True, "app trend healthy continuation"
    if change24 >= 15 and not (pullback_trigger or reclaim_trigger):
        return False, f"APP_TREND chase +{change24:.1f}% without pullback"
    if not (pullback_trigger or reclaim_trigger) and rsi > 54:
        return False, "APP_TREND no pullback/reclaim trigger"
    return True, "app trend pullback/reclaim"


def _estimate_trade_edge_bps(sig: dict, trade_mode: str, snap: dict | None = None) -> tuple[int, str]:
    snap = snap or {}
    mode = str(trade_mode or "FULL").upper()
    market_metrics = _get_market_summary_metrics(snap, sig.get("symbol", ""))
    tf_trigger = sig.get("tf_1m") or {}
    tf_fast = sig.get("tf_5m") or sig.get("tf_15m") or sig.get("tf_1h", {}) or {}
    tf_filter = sig.get("tf_15m") or {}

    score = _safe_float(sig.get("score", 0), 0.0)
    probability = _safe_float(sig.get("probability", 0.0), 0.0)
    vol_ratio = _safe_float(sig.get("volume_ratio", 1.0), 1.0)
    rsi = _safe_float(sig.get("rsi", 50), 50.0)
    sell_score = _safe_float(sig.get("sell_score", 0), 0.0)
    regime_name = str(sig.get("regime", {}).get("regime", "UNKNOWN")).upper()
    spread_pct = _safe_float((market_metrics or {}).get("spread_pct", 0.0), 0.0)
    vol_idr = _safe_float((market_metrics or {}).get("vol_idr", 0.0), 0.0)

    trigger_trend = str(tf_trigger.get("ema_trend", sig.get("trend_1m", "UNKNOWN"))).upper()
    fast_trend = str(tf_fast.get("ema_trend", sig.get("trend_5m", sig.get("trend_15m", "UNKNOWN")))).upper()
    filter_trend = str(tf_filter.get("ema_trend", sig.get("trend_15m", "UNKNOWN"))).upper()
    sr = tf_fast.get("support_resistance", {}) or {}
    vol_div = tf_fast.get("volume_divergence", {}) or {}
    macd = tf_fast.get("macd", {}) or {}
    stoch = tf_fast.get("stoch", {}) or {}

    edge = 0.0
    notes = []

    edge += max(0.0, (score - 48.0) * 2.4)
    edge += max(0.0, (probability - 0.50) * 240.0)

    if trigger_trend == "BULLISH":
        edge += 12
        notes.append("1m trigger")
    if fast_trend == "BULLISH":
        edge += 20
        notes.append("5m trend")
    if filter_trend == "BULLISH":
        edge += 6
    if macd.get("crossover"):
        edge += 10
        notes.append("MACD")
    if stoch.get("oversold") or stoch.get("k_cross_d_up"):
        edge += 8
        notes.append("stoch")
    if sr.get("near_support"):
        edge += 10
        notes.append("support")
    if vol_ratio >= 3.0:
        edge += 26
        notes.append("vol3x")
    elif vol_ratio >= 2.0:
        edge += 18
        notes.append("vol2x")
    elif vol_ratio >= 1.4:
        edge += 10
    elif vol_ratio < 1.1:
        edge -= 10
        notes.append("thin")

    if vol_idr >= 1_000_000_000:
        edge += 14
        notes.append("liq1b")
    elif vol_idr >= 300_000_000:
        edge += 8

    if regime_name == "TRENDING":
        edge += 10
    elif regime_name == "TRANSITION":
        edge += 6
    elif regime_name == "VOLATILE":
        edge += 12
        notes.append("volatile")
    elif regime_name == "RANGING":
        edge -= 5
        notes.append("ranging")

    if spread_pct > 0:
        edge -= min(30.0, spread_pct * 18.0)
    if sr.get("near_resistance"):
        edge -= 14
        notes.append("resist")
    if vol_div.get("bearish"):
        edge -= 10
        notes.append("vol_div_bear")
    if sell_score >= 40:
        edge -= min(14.0, (sell_score - 40.0) * 0.6)
        notes.append("sell_press")
    if rsi >= 68:
        edge -= 12
    elif rsi <= 28:
        edge -= 4

    if mode == "SCALP_ROTATION" and _is_liquid_momentum_summary(market_metrics):
        edge += 8
        notes.append("rotation")
    elif mode == "SCALP_PROBE":
        edge += 4

    edge_bps = max(0, int(round(edge)))
    return edge_bps, ", ".join(notes[:5]) or "neutral"


def _estimate_net_trade_edge_bps(
    sig: dict,
    trade_mode: str,
    snap: dict | None = None,
    gross_edge_bps: int | None = None,
    execution_ctx: dict | None = None,
) -> tuple[int, dict]:
    execution_ctx = execution_ctx or _get_execution_intelligence(sig, snap)
    gross_edge_bps = int(gross_edge_bps if gross_edge_bps is not None else _estimate_trade_edge_bps(sig, trade_mode, snap)[0])
    spread_pct = _safe_float(execution_ctx.get("spread_pct", 0.0), 0.0)
    slippage_pct = _safe_float(execution_ctx.get("slippage_pct", 0.0), 0.0)
    execution_score = _safe_float(execution_ctx.get("score", 50.0), 50.0)
    learning = get_symbol_learning_bias(sig.get("symbol", "?"))

    fee_drag_bps = int(round((TRADE_FEE_BPS_PER_SIDE * 2) + (spread_pct * 35.0) + (slippage_pct * 100.0)))
    execution_adj_bps = int(round((execution_score - 50.0) * 0.8))
    learning_penalty_bps = int(_safe_float(learning.get("penalty_bps", 0), 0))
    net_edge_bps = max(0, gross_edge_bps + execution_adj_bps - fee_drag_bps - learning_penalty_bps)

    notes = list(execution_ctx.get("notes", []) or [])
    if learning_penalty_bps > 0:
        notes.extend(learning.get("notes", []))

    return net_edge_bps, {
        "fee_drag_bps": fee_drag_bps,
        "execution_adj_bps": execution_adj_bps,
        "execution_score": execution_score,
        "spread_pct": spread_pct,
        "slippage_pct": slippage_pct,
        "orderbook_imbalance": _safe_float(execution_ctx.get("imbalance", 1.0), 1.0),
        "learning_penalty_bps": learning_penalty_bps,
        "quality_flags": notes[:8],
        "notes": ", ".join(notes[:6]) or "neutral",
    }


def _fresh_expectancy_snapshot(analytics: dict | None, max_age_hours: int = 12) -> dict | None:
    if not analytics:
        return None
    exp = analytics.get("expectancy", {}) if isinstance(analytics, dict) else {}
    if not isinstance(exp, dict) or exp.get("expectancy") is None:
        return None
    generated_at = analytics.get("generated_at") or exp.get("generated_at")
    if not generated_at:
        return None
    try:
        ts = datetime.fromisoformat(str(generated_at).replace("Z", "+00:00"))
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        age_hours = (datetime.now(timezone.utc) - ts.astimezone(timezone.utc)).total_seconds() / 3600.0
        if age_hours > max_age_hours:
            return None
    except Exception:
        return None
    return exp


def _candidate_priority(sig: dict, snap: dict | None, held: list) -> tuple:
    trade_mode = str(sig.get("_trade_mode", "FULL")).upper()
    mode_rank = {
        "FULL": 0,
        "SCALP_PROBE": 1,
        "SCALP_SCOUT": 2,
        "SCALP_ROTATION": 3,
    }.get(trade_mode, 9)
    market_metrics = _get_market_summary_metrics(snap, sig.get("symbol", ""))
    held_penalty = 1 if str(sig.get("symbol", "")).upper() in {p.upper() for p in held} else 0
    fatigued, _ = _is_symbol_fatigued(sig.get("symbol", ""))
    fatigue_penalty = 1 if fatigued else 0
    return (
        held_penalty,
        fatigue_penalty,
        mode_rank,
        -_safe_float(sig.get("score", 0), 0.0),
        -_safe_float(sig.get("probability", 0), 0.0),
        -_safe_float(market_metrics.get("vol_idr", 0), 0.0),
        _safe_float(market_metrics.get("spread_pct", 99), 99.0),
    )


def _position_map(positions: list[dict] | None) -> dict:
    out = {}
    for p in positions or []:
        sym = str(p.get("symbol", "")).upper()
        if sym:
            out[sym] = p
    return out


def _position_unrealized_pnl_pct(pos: dict | None) -> float:
    pos = pos or {}
    value_idr = _safe_float(pos.get("value_idr", 0), 0.0)
    cost_basis = _safe_float(pos.get("estimated_cost_basis_idr", 0), 0.0)
    if cost_basis <= 0:
        return 0.0
    return ((value_idr - cost_basis) / cost_basis) * 100.0


def _is_recyclable_overhang_position(pos: dict | None) -> bool:
    pos = pos or {}
    value_idr = _safe_float(pos.get("value_idr", 0), 0.0)
    if value_idr < WEAK_BAG_VALUE_THRESHOLD_IDR:
        return False
    if bool(pos.get("external_legacy", 0)):
        return True
    if not bool(pos.get("bot_owned", 0)):
        return False
    return _position_unrealized_pnl_pct(pos) <= WEAK_BOT_RED_PNL_PCT


def _counts_as_slot_position(pos: dict | None) -> bool:
    pos = pos or {}
    if not SLOT_ROUTER_ENABLED:
        return _safe_float(pos.get("value_idr", 0), 0.0) >= 10_000
    value_idr = _safe_float(pos.get("value_idr", 0), 0.0)
    if value_idr < SLOT_MIN_VALUE_IDR:
        return False
    if _is_recyclable_overhang_position(pos):
        return False
    return True


def _slot_positions(positions: list[dict] | None) -> list[dict]:
    return [p for p in (positions or []) if _counts_as_slot_position(p)]


def _pick_slot_recycle_candidate(positions: list[dict] | None) -> dict | None:
    candidates = [p for p in (positions or []) if _is_recyclable_overhang_position(p)]
    if not candidates:
        return None
    return min(
        candidates,
        key=lambda p: (
            _position_unrealized_pnl_pct(p),
            -_safe_float(p.get("value_idr", 0), 0.0),
        ),
    )


def _can_scale_existing_winner(pos: dict | None, sig: dict, net_edge_bps: int) -> tuple[bool, str]:
    pos = pos or {}
    if not WINNER_SCALE_IN_ENABLED:
        return False, "scale_in_disabled"
    if not bool(pos.get("bot_owned", 0)) or bool(pos.get("external_legacy", 0)):
        return False, "not_bot_owned"
    if _safe_float(pos.get("value_idr", 0), 0.0) <= 0:
        return False, "no_position_value"
    pnl_pct = _position_unrealized_pnl_pct(pos)
    if pnl_pct < WINNER_SCALE_MIN_PNL_PCT:
        return False, f"pnl {pnl_pct:.2f}% < {WINNER_SCALE_MIN_PNL_PCT:.2f}%"
    score = _safe_float(sig.get("score", 0), 0.0)
    probability = _safe_float(sig.get("probability", 0.0), 0.0)
    sell_score = _safe_float(sig.get("sell_score", 0), 0.0)
    if net_edge_bps < WINNER_EXPANSION_NET_EDGE_BPS:
        return False, f"net edge {net_edge_bps}bps < {WINNER_EXPANSION_NET_EDGE_BPS}bps"
    if score < WINNER_SCALE_MIN_SCORE:
        return False, f"score {score:.0f} < {WINNER_SCALE_MIN_SCORE}"
    if probability < WINNER_SCALE_MIN_PROBABILITY:
        return False, f"probability {probability:.0%} < {WINNER_SCALE_MIN_PROBABILITY:.0%}"
    if sell_score > WINNER_SCALE_MAX_SELL_SCORE:
        return False, f"sell_score {sell_score:.0f} > {WINNER_SCALE_MAX_SELL_SCORE}"
    return True, f"winner scale-in | pnl={pnl_pct:.2f}% | net={net_edge_bps}bps"


def _is_strong_slot_candidate(sig: dict, net_edge_bps: int) -> bool:
    return (
        _safe_float(sig.get("score", 0), 0.0) >= SLOT_STRONG_SCORE and
        net_edge_bps >= SLOT_STRONG_EDGE_BPS
    )


def _capital_route_position_size(
    symbol: str,
    proposed_idr: float,
    trading_equity: float,
    positions: list[dict] | None,
    net_edge_bps: int,
) -> tuple[float, str]:
    """
    Keep legacy/manual bags from crowding out new winners and keep single-symbol
    concentration under control.
    """
    if not CAPITAL_ROUTER_ENABLED:
        return proposed_idr, "router_disabled"
    symbol = str(symbol or "").upper()
    pos_map = _position_map(positions)
    pos = pos_map.get(symbol, {})
    current_value = _safe_float(pos.get("value_idr", 0), 0.0)
    is_legacy = bool(pos.get("external_legacy", 0))
    cap_pct = LEGACY_SYMBOL_CAP_PCT if is_legacy else BOT_SYMBOL_CAP_PCT
    cap_idr = trading_equity * cap_pct
    routed = proposed_idr
    notes = []

    if current_value > 0:
        room = max(0.0, cap_idr - current_value)
        routed = min(routed, room)
        notes.append(f"cap_room={room:,.0f}")
        if room <= 0:
            return 0.0, f"symbol cap reached ({current_value:,.0f}/{cap_idr:,.0f})"

    recyclable_overhang_value = sum(
        _safe_float(p.get("value_idr", 0), 0.0)
        for p in positions or []
        if _is_recyclable_overhang_position(p)
    )
    if recyclable_overhang_value > 0 and net_edge_bps >= WINNER_EXPANSION_NET_EDGE_BPS:
        boosted = min(trading_equity * BOT_SYMBOL_CAP_PCT, routed * WINNER_EXPANSION_SIZE_MULT)
        if boosted > routed:
            routed = boosted
            notes.append(f"winner_expand@recycle={recyclable_overhang_value:,.0f}")

    return max(0.0, routed), ", ".join(notes) or "router_ok"


def _compute_scalping_momentum(sig: dict, snap: dict | None = None) -> dict:
    snap = snap or {}
    regime_name = str(sig.get("regime", {}).get("regime", "UNKNOWN")).upper()
    probability = _safe_float(sig.get("probability", 0.0), 0.0)
    score = _safe_float(sig.get("score", 0), 0.0)
    rsi = _safe_float(sig.get("rsi", 50), 50.0)
    vol_ratio = _safe_float(sig.get("volume_ratio", 1.0), 1.0)
    sell_score = _safe_float(sig.get("sell_score", 0), 0.0)
    change24 = _safe_float(sig.get("change24", 0), 0.0)
    mi_bonus = _safe_float(sig.get("mi_bonus", 0), 0.0)
    mtf_confirmed = bool(sig.get("mtf_confirmed"))
    tf_fast = sig.get("tf_5m") or sig.get("tf_15m") or sig.get("tf_1h", {}) or {}
    near_resistance = bool(tf_fast.get("support_resistance", {}).get("near_resistance"))
    fast_trend = str(tf_fast.get("ema_trend", sig.get("trend_5m", sig.get("trend_15m", "UNKNOWN")))).upper()
    ctx_trend = str(sig.get("tf_1h", {}).get("ema_trend", sig.get("trend_1h", "UNKNOWN"))).upper()

    momentum = 12.0      # Baseline — neutral market is not zero
    notes = []

    momentum += min(30.0, score * 0.30)
    momentum += min(24.0, probability * 28.0)

    if mtf_confirmed:
        momentum += 8
        notes.append("MTF confirmed")
    else:
        momentum -= 3
        notes.append("MTF weak")

    if regime_name == "TRENDING":
        momentum += 9
        notes.append("Trend regime")
    elif regime_name == "TRANSITION":
        momentum += 4
    elif regime_name == "RANGING":
        momentum -= 6
        notes.append("Ranging")
    elif regime_name == "VOLATILE":
        momentum -= 5
        notes.append("Volatile")

    if fast_trend == "BULLISH":
        momentum += 8
        notes.append("5m bullish")
    elif fast_trend == "BEARISH":
        momentum -= 10
        notes.append("5m bearish")

    if ctx_trend == "BULLISH":
        momentum += 4
    elif ctx_trend == "BEARISH":
        momentum -= 2
        notes.append("1H headwind")

    if 42 <= rsi <= 58:
        momentum += 8
        notes.append("RSI sweet spot")
    elif 35 <= rsi <= 65:
        momentum += 4
    elif rsi >= 70:
        momentum -= 10
        notes.append("RSI hot")
    elif rsi < 30:
        momentum -= 4

    if vol_ratio >= 2.2:
        momentum += 11
        notes.append("Volume surge")
    elif vol_ratio >= 1.5:
        momentum += 7
    elif vol_ratio >= 1.15:
        momentum += 3
    elif vol_ratio >= 0.8:
        momentum += 0           # Normal volume, no penalty
    else:
        momentum -= 3
        notes.append("Thin volume")

    if sell_score >= 50:
        momentum -= 16
        notes.append("High sell pressure")
    elif sell_score >= 40:
        momentum -= 8
    elif sell_score >= 30:
        momentum -= 4

    if near_resistance:
        momentum -= 10
        notes.append("Near resistance")

    if -1.0 <= change24 <= 6.5:
        momentum += 4
    elif change24 > 10:
        momentum -= 6
        notes.append("Extended 24h move")
    elif change24 < -4:
        momentum -= 6
        notes.append("Weak 24h tape")

    momentum += max(-4, min(4, mi_bonus))

    fg_value = snap.get("fear_greed", {}).get("value")
    try:
        fg_num = float(fg_value)
    except (TypeError, ValueError):
        fg_num = 50.0
    if fg_num >= 80:
        momentum -= 4
    elif fg_num <= 20:
        momentum -= 3

    momentum = max(0.0, min(100.0, momentum))
    if momentum >= 70:
        size_mult = 1.10
        cooldown_sec = max(3, SCALP_PRE_TRADE_COOLDOWN_SEC - 2)
        label = "HIGH"
    elif momentum >= 58:
        size_mult = 1.00
        cooldown_sec = SCALP_PRE_TRADE_COOLDOWN_SEC
        label = "GOOD"
    elif momentum >= 48:
        size_mult = 0.82
        cooldown_sec = max(SCALP_PRE_TRADE_COOLDOWN_SEC, STANDARD_PRE_TRADE_COOLDOWN_SEC - 2)
        label = "MIXED"
    else:
        size_mult = 0.60
        cooldown_sec = STANDARD_PRE_TRADE_COOLDOWN_SEC
        label = "WEAK"

    return {
        "score": round(momentum, 1),
        "label": label,
        "size_mult": size_mult,
        "cooldown_sec": cooldown_sec,
        "notes": notes[:4],
    }


def diagnose_scan_health(signals: list, metrics, snap: dict) -> dict:
    """
    Auto-diagnose why scan produced zero trade candidates.
    Returns: {cause, detail, severity}
    """
    total = len(signals)
    buy_count = sum(1 for s in signals if s.get("signal") == "BUY")
    watch_count = sum(1 for s in signals if s.get("signal") == "WATCH")
    no_data = sum(1 for s in signals if s.get("data_quality") == "none")
    volatile = sum(1 for s in signals
                   if str(s.get("regime", {}).get("regime", "")).upper() == "VOLATILE")
    avg_score = sum(s.get("score", 0) for s in signals) / max(total, 1)
    api_errors = getattr(metrics, "api_errors", 0)

    if total == 0:
        return {"cause": "EMPTY_UNIVERSE", "detail": "No coins in scan universe",
                "severity": "WARNING"}
    if no_data > total * 0.5:
        return {"cause": "API_PARTIAL",
                "detail": f"{no_data}/{total} coins have no OHLCV data",
                "severity": "WARNING"}
    if api_errors > 3:
        return {"cause": "API_ERRORS",
                "detail": f"{api_errors} API errors during scan",
                "severity": "WARNING"}
    if volatile > total * 0.4:
        return {"cause": "VOLATILE_MARKET",
                "detail": f"{volatile}/{total} coins in volatile regime",
                "severity": "INFO"}
    if avg_score < 35:
        return {"cause": "FLAT_MARKET",
                "detail": f"Avg score {avg_score:.0f}/100 -- no momentum",
                "severity": "INFO"}
    if buy_count == 0 and watch_count > 0:
        return {"cause": "FILTER_TIGHT",
                "detail": f"{watch_count} WATCH but none passed BUY threshold",
                "severity": "INFO"}
    if snap.get("snapshot_mode") == "FALLBACK":
        return {"cause": "DEGRADED_DATA",
                "detail": "Running on fallback snapshot",
                "severity": "WARNING"}
    return {"cause": "NORMAL_NO_SETUP",
            "detail": "Market conditions don't match entry criteria",
            "severity": "INFO"}


# ── Profit Harvest Strategy ─────────────────────────────────
# When in profit + bearish signal → sell all → split capital vs profit
# Capital recycled for next trade, profit saved for 22:00 withdrawal
HARVEST_MIN_PROFIT_IDR  = float(os.getenv("HARVEST_MIN_PROFIT_IDR",  "15000"))   # Min profit to trigger harvest
HARVEST_SELL_SCORE_MIN  = int(os.getenv("HARVEST_SELL_SCORE_MIN",    "45"))      # Sell score threshold for harvest
HARVEST_PROFIT_RESERVE  = float(os.getenv("HARVEST_PROFIT_RESERVE",  "50")) / 100  # % of profit to reserve for withdrawal
AUTO_SELL_SIGNAL_MIN    = int(os.getenv("AUTO_SELL_SIGNAL_MIN",      "60"))
AUTO_SELL_SMART_EXIT_MIN= int(os.getenv("AUTO_SELL_SMART_EXIT_MIN",  "70"))
AUTO_TIGHTEN_SELL_MIN   = int(os.getenv("AUTO_TIGHTEN_SELL_MIN",     "35"))
MIN_HOLD_MINUTES_SIGNAL_SELL = int(os.getenv("MIN_HOLD_MINUTES_SIGNAL_SELL", "90"))

# ── Logging ──────────────────────────────────────────────────
# Legacy logging kept for backward compat with modules that use standard logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.FileHandler(LOG_FILE, encoding="utf-8", errors="replace"),
        logging.StreamHandler(sys.stdout),
    ]
)
log = logging.getLogger("ARIA")

# ── Structured Logging (new) ─────────────────────────────────
try:
    from aria_logging import (
        StructuredLogger, generate_correlation_id, set_correlation_id,
        get_current_correlation_id, check_error_patterns, rotate_logs,
    )
    slog = StructuredLogger("aria_agent")
    _STRUCTURED_LOGGING = True
except ImportError:
    slog = None
    _STRUCTURED_LOGGING = False

# ── Workflow Engine (new) ─────────────────────────────────────
try:
    from aria_workflow import WorkflowRegistry, WorkflowEngine
    _WORKFLOW_AVAILABLE = True
except ImportError:
    _WORKFLOW_AVAILABLE = False

# ── Market Intelligence (new) ─────────────────────────────────
try:
    from aria_intelligence import MarketIntelligence
    _MI_AVAILABLE = True
except ImportError:
    _MI_AVAILABLE = False

# ── DCA Module (v2.3) ─────────────────────────────────────────
try:
    from aria_dca import (
        init_dca_tables, setup_dca_from_config, execute_dca_cycle,
        get_dca_performance, DCA_ENABLED,
    )
    _DCA_AVAILABLE = True
except ImportError:
    _DCA_AVAILABLE = False
    DCA_ENABLED = False

# ── Grid Trading Module (v2.3) ────────────────────────────────
try:
    from aria_grid import (
        init_grid_tables, auto_manage_grids, get_active_grids,
        get_grid_performance, GRID_ENABLED,
    )
    _GRID_AVAILABLE = True
except ImportError:
    _GRID_AVAILABLE = False
    GRID_ENABLED = False

# ── WebSocket Real-Time Feed (v2.3) ──────────────────────────
try:
    from aria_ws import (
        start_ws, stop_ws, get_price_manager,
        get_ws_client, set_reactive_callback, WS_ENABLED,
    )
    _WS_AVAILABLE = True
except ImportError:
    _WS_AVAILABLE = False
    WS_ENABLED = False

# ── Reactive Engine (v2.3 — event-driven layer) ─────────────
try:
    from aria_reactive import (
        init_reactive_engine, start_reactive, stop_reactive,
        get_reactive_engine,
    )
    _REACTIVE_AVAILABLE = True
except ImportError:
    _REACTIVE_AVAILABLE = False

# ── Sentiment Scoring Engine (v2.3) ──────────────────────────
try:
    from aria_sentiment import (
        compute_composite_sentiment, sentiment_to_signal_adjustment,
        SENTIMENT_ENABLED,
    )
    _SENTIMENT_AVAILABLE = True
except ImportError:
    _SENTIMENT_AVAILABLE = False
    SENTIMENT_ENABLED = False

# ── Module Imports ────────────────────────────────────────────
try:
    from aria_market   import get_full_market_snapshot, get_prices
    from aria_signals  import run_signal_scan
    from aria_risk     import (validate_trade, circuit_breaker,
                                get_stop_loss, get_take_profits,
                                set_trailing_stop, check_trailing_stop,
                                remove_trailing_stop, mark_tp1_sold,
                                auto_adjust_risk,
                                get_risk_profile_summary,
                                check_portfolio_correlation,
                                reload_runtime_risk_config,
                                MAX_OPEN_POSITIONS)
    from aria_trader   import (get_balance, smart_buy, place_order, init_db,
                                check_and_execute_scale_tranches,
                                mark_scale_plan_cancelled,
                                sync_live_fills_to_db,
                                get_account_funded_capital_idr,
                                get_live_equity_snapshot,
                                reconcile_exchange_inventory,
                                get_reconciled_positions)
    from aria_learning import (record_decision, calc_signal_accuracy,
                                get_today_summary, generate_daily_report,
                                save_report_to_db, reconcile_decision_outcomes,
                                generate_session_learning_points,
                                get_deployment_metrics, get_api_anomaly_score,
                                compute_auto_tuning_state, ensure_learning_db,
                                record_execution_review, reconcile_trade_attributions,
                                get_symbol_learning_bias)
    from aria_analytics import (generate_analytics_report, format_report_text,
                                 rolling_performance, load_equity_curve)
    from aria_monitor   import (ScanMetrics, heartbeat, error_log_to_db,
                                 get_error_summary)
except ImportError as e:
    print(f"❌ Import error: {e}")
    print("   Run: pip install -r requirements.txt")
    sys.exit(1)

# ── String sanitizer (prevent surrogate crashes) ─────────────
def _safe(s):
    """Remove Unicode surrogates from strings to prevent UTF-8 crashes."""
    if not isinstance(s, str):
        return s
    return s.encode("utf-8", errors="replace").decode("utf-8", errors="replace")


def apply_runtime_auto_tuning(tuning: dict) -> dict:
    """Apply adaptive thresholds in-process without forcing a restart."""
    if not tuning:
        return {}
    os.environ["BUY_SCORE_THRESHOLD"] = str(tuning.get("buy_score_threshold", os.getenv("BUY_SCORE_THRESHOLD", "60")))
    os.environ["MIN_CONFIDENCE_SCORE"] = str(tuning.get("min_confidence_score", os.getenv("MIN_CONFIDENCE_SCORE", "60")))
    os.environ["MIN_PROBABILITY"] = str(tuning.get("min_probability", os.getenv("MIN_PROBABILITY", "0.55")))
    risk_summary = reload_runtime_risk_config()
    log.info(
        "  Auto-tuning applied | action=%s | BUY>=%s | CONF>=%s | P>=%s",
        tuning.get("action", "HOLD"),
        os.environ["BUY_SCORE_THRESHOLD"],
        os.environ["MIN_CONFIDENCE_SCORE"],
        os.environ["MIN_PROBABILITY"],
    )
    return risk_summary

# ── Telegram ──────────────────────────────────────────────────
class TelegramNotifier:
    def __init__(self, token: str, chat_id: str):
        self.token   = token
        self.chat_id = chat_id
        self.enabled = bool(token and chat_id)

    def send(self, text: str):
        if not self.enabled:
            return
        try:
            import requests
            requests.post(
                f"https://api.telegram.org/bot{self.token}/sendMessage",
                json={"chat_id": self.chat_id, "text": _safe(text), "parse_mode": "HTML"},
                timeout=8
            )
        except Exception as e:
            log.warning(f"Telegram: {e}")

    def send_signal(self, sig: dict):
        emoji    = {"BUY": "🟢", "SELL": "🔴", "WATCH": "🟡"}.get(sig["signal"], "⚪")
        mode_tag = "📝 PAPER" if PAPER_MODE else "🔴 LIVE"
        profile_tag = f"[{TRADING_PROFILE}]"
        if TRADING_PROFILE == "LIVE" and not PAPER_MODE:
            log.warning("  ⚠️  LIVE PROFILE — real money at risk")
        regime   = sig.get("regime", {}).get("regime", "?")
        tf_fast  = sig.get("tf_5m") or sig.get("tf_15m") or sig.get("tf_1h", {}) or {}
        vdiv     = tf_fast.get("volume_divergence", {})
        bias_1m  = sig.get("trend_1m", sig.get("tf_1m", {}).get("ema_trend", "?"))
        bias_5m  = sig.get("trend_5m", tf_fast.get("ema_trend", "?"))
        bias_15m = sig.get("trend_15m", sig.get("tf_15m", {}).get("ema_trend", "?"))
        bias_1h  = sig.get("trend_1h", sig.get("tf_1h", {}).get("ema_trend", "?"))
        div_warn = " ⚠️VOLDIV" if vdiv.get("bearish") else (" 💡VOLDIV" if vdiv.get("bullish") else "")
        self.send(
            f"{emoji} <b>ARIA SIGNAL {profile_tag} [{mode_tag}]</b>\n"
            f"Coin     : <b>{sig['symbol']}/IDR</b>\n"
            f"Signal   : <b>{sig['signal']}</b> ({sig.get('confidence','?')}){div_warn}\n"
            f"Score    : {sig.get('score',0)}/100 | P={sig.get('probability',0):.0%}\n"
            f"Regime   : {regime}\n"
            f"Bias     : 1m {bias_1m} | 5m {bias_5m} | 15m {bias_15m} | 1H {bias_1h}\n"
            f"4H Backdrop: {sig.get('trend_4h','?')}\n"
            f"MTF ✅   : {'Yes' if sig.get('mtf_confirmed') else 'No'}\n"
            f"Price    : Rp {sig.get('price',0):,.0f}\n"
            f"RSI Fast : {sig.get('rsi','-')}\n"
            f"Reason   : {sig.get('reasoning','—')[:120]}"
        )

    def send_trade(self, trade: dict, result: dict, paper: bool = True):
        status = result.get("status", "?")
        emoji  = "✅" if status in ("SIMULATED","EXECUTED") else "⚠️"
        kind   = result.get("order_kind", "MARKET")
        tranche= f" [T{result.get('tranche',1)}]" if result.get("tranche",1) > 1 else ""
        self.send(
            f"{emoji} <b>TRADE {trade['type']} [{('PAPER' if paper else 'LIVE')}] {kind}{tranche}</b>\n"
            f"Pair  : {trade['pair']}\n"
            f"Price : Rp {trade['price']:,.0f}\n"
            f"Qty   : {trade.get('qty',0):.6f}\n"
            f"Total : Rp {trade['total_idr']:,.0f}\n"
            f"SL    : Rp {trade.get('stop_loss',0):,.0f}\n"
            f"TP1   : Rp {trade.get('tp1',0):,.0f}\n"
            f"Score : {trade['score']}/100 | P={trade.get('probability',0):.0%}\n"
            f"Status: {status}"
        )

    def send_news_block(self, news_risk: dict):
        articles = news_risk.get("titles", [])
        art_text = "\n".join([f"  • {t[:60]}" for t in articles[:3]])
        self.send(
            f"📰 <b>NEWS RISK ACTIVE</b>\n"
            f"{news_risk['reason']}\n"
            f"Action: {news_risk.get('recommendation','CAUTION')}\n"
            f"Headlines:\n{art_text}"
        )

    def send_auto_adjust(self, adj: dict):
        emoji = "📉" if adj["action"].startswith("REDUCE") else ("📈" if adj["action"]=="INCREASE" else "➡️")
        self.send(
            f"{emoji} <b>AUTO-ADJUST RISK</b>\n"
            f"Action : {adj['action']}\n"
            f"Old    : {adj['old_multiplier']:.1%} → New: {adj['new_multiplier']:.1%}\n"
            f"Risk%  : {adj['effective_risk_pct']}%\n"
            f"Reason : {adj['reason']}"
        )

    def send_scale_in(self, sym: str, results: list):
        for r in results:
            self.send(
                f"🔁 <b>SCALE-IN T{r.get('tranche','?')}</b>: {sym}\n"
                f"Amount: Rp {r.get('total_idr',0):,.0f}\n"
                f"Status: {r.get('status','?')}"
            )

    def send_trailing_stop_hit(self, sym: str, result: dict):
        reason = result.get("sell_reason", "Trail hit")
        locked = "🔒 " if result.get("profit_locked") else ""
        self.send(
            f"🔔 <b>TRAILING STOP HIT</b>: {sym}\n"
            f"{locked}Reason : {reason}\n"
            f"Trail  : Rp {result['trail_level']:,.0f}\n"
            f"Peak   : Rp {result['peak_price']:,.0f}\n"
            f"PeakPnL: Rp {result.get('peak_profit_idr', 0):,.0f}\n"
            f"P&L    : {result['pnl_pct']:+.2f}%"
        )

    def send_tp1_partial_sell(self, sym: str, qty: float, price: float, value_idr: float):
        self.send(
            f"🎯 <b>TP1 PARTIAL SELL</b>: {sym}\n"
            f"Sold   : {qty:.6f} (50%)\n"
            f"Price  : Rp {price:,.0f}\n"
            f"Value  : Rp {value_idr:,.0f}\n"
            f"Remaining 50% protected by profit-locked trail"
        )

    def send_profit_lock(self, sym: str, peak_idr: float, locked_trail: float):
        self.send(
            f"🔒 <b>PROFIT LOCK</b>: {sym}\n"
            f"Peak profit: Rp {peak_idr:,.0f}\n"
            f"Trail locked at: Rp {locked_trail:,.0f}\n"
            f"Min 50% of peak profit secured"
        )

    def send_sell_signal_exit(self, sym: str, sell_score: int, score: int, reason: str):
        self.send(
            f"🔴 <b>SIGNAL EXIT</b>: {sym}\n"
            f"Sell score: {sell_score}\n"
            f"Buy score : {score}\n"
            f"Reason: {reason}"
        )

    def send_circuit_breaker(self, cb: dict):
        self.send(
            f"🚨 <b>CIRCUIT BREAKER [{cb['mode']}]</b>\n"
            f"{cb.get('trigger','')}\n"
            f"Daily P&L : {cb['daily_pnl']:,.0f} IDR\n"
            f"Size mult : {cb['size_mult']:.0%}"
        )

    def send_daily_report(self, report: str):
        for chunk in [report[i:i+4000] for i in range(0, len(report), 4000)]:
            self.send(f"<pre>{chunk}</pre>")

    def send_analytics(self, analytics: dict):
        self.send(f"<pre>{format_report_text(analytics)}</pre>")

    def send_regime_alert(self, sym: str, regime: str):
        if regime == "VOLATILE":
            self.send(f"⚡ <b>VOLATILE REGIME</b>: {sym}\nPosisi baru diblokir sementara")

    def send_scan_summary(self, scan_num: int, summary: dict, fg: dict,
                          cb_mode: str, held: list, top_coins: list = None):
        """v2.5: Send scan summary to Telegram every cycle so user sees activity."""
        from datetime import datetime, timezone, timedelta
        now_wib = datetime.now(timezone(timedelta(hours=7))).strftime("%H:%M")
        fg_val = fg.get("value", "?")
        fg_lbl = fg.get("label", "?")
        scanned = summary.get("total_scanned", 0)
        buys = summary.get("buy_confirmed", 0)
        volatile = summary.get("volatile_coins", 0)
        ranging = summary.get("ranging_coins", 0)

        # Top 3 coins by score
        top_str = ""
        if top_coins:
            top_3 = sorted(top_coins, key=lambda s: s.get("score", 0), reverse=True)[:3]
            top_str = "\n".join(
                f"  {s.get('symbol','?'):6s} {s.get('signal','?'):4s} "
                f"P={s.get('probability',0):.0%} RSI:{s.get('rsi','?')}"
                for s in top_3
            )

        cb_icon = {"NORMAL": "🟢", "CONSERVATIVE": "🟡",
                   "NO_NEW_POSITIONS": "🟠", "PAUSED": "🔴"}.get(cb_mode, "⚪")
        held_str = ", ".join(held[:5]) if held else "—"

        self.send(
            f"📊 <b>Scan #{scan_num} @ {now_wib} WIB</b>\n"
            f"F&G: {fg_val} ({fg_lbl}) | CB: {cb_icon} {cb_mode}\n"
            f"Coins: {scanned} | BUY: {buys} | VOL: {volatile} | RNG: {ranging}\n"
            f"Holding: {held_str}\n"
            f"<b>Top 3:</b>\n<pre>{top_str}</pre>"
        )

# ── Claude AI ─────────────────────────────────────────────────
def get_claude_client():
    if not AI_DECISION_REASONING_ENABLED:
        return None
    if not ANTHROPIC_KEY:
        return None
    try:
        import anthropic
        return anthropic.Anthropic(api_key=ANTHROPIC_KEY)
    except Exception as e:
        log.warning(f"Claude init failed: {e}")
        return None

def build_deterministic_reasoning(sig: dict, market_snap: dict | None = None, analytics: dict | None = None) -> str:
    """
    Deterministic trade note built only from observable signal fields.
    This keeps execution logic free from LLM hallucination.
    """
    parts = []
    score = int(sig.get("score", 0) or 0)
    probability = float(sig.get("probability", 0) or 0)
    regime = sig.get("regime", {}).get("regime", "?")
    trend_4h = sig.get("trend_4h", "?")
    trend_1m = sig.get("trend_1m", sig.get("tf_1m", {}).get("ema_trend", "?"))
    trend_5m = sig.get("trend_5m", sig.get("tf_5m", {}).get("ema_trend", "?"))
    trend_15m = sig.get("trend_15m", sig.get("tf_15m", {}).get("ema_trend", "?"))
    trend_1h = sig.get("trend_1h", sig.get("tf_1h", {}).get("ema_trend", "?"))
    rsi = sig.get("rsi", 50)
    vol_ratio = float(sig.get("volume_ratio", 1) or 1)
    mi_bonus = int(sig.get("mi_bonus", 0) or 0)
    mi_conf = float(sig.get("mi_confidence", 0) or 0)
    sell_score = int(sig.get("sell_score", 0) or 0)
    tf_fast = sig.get("tf_5m") or sig.get("tf_15m") or sig.get("tf_1h", {}) or {}
    vdiv = tf_fast.get("volume_divergence", {}) or {}
    stoch = tf_fast.get("stoch", {}) or {}
    macd = tf_fast.get("macd", {}) or {}
    sr = tf_fast.get("support_resistance", {}) or {}

    parts.append(f"score={score}/100")
    parts.append(f"P={probability:.0%}")
    parts.append(f"regime={regime}")
    parts.append(f"bias={trend_1m}/{trend_5m}/{trend_15m}/{trend_1h}")
    parts.append(f"4H={trend_4h}")
    parts.append(f"MTF={'yes' if sig.get('mtf_confirmed') else 'no'}")
    parts.append(f"RSI={rsi}")
    if vol_ratio >= 1.2:
        parts.append(f"vol={vol_ratio:.1f}x")
    if stoch.get("oversold"):
        parts.append("stoch_oversold")
    if macd.get("crossover"):
        parts.append("macd_bull_cross")
    if sr.get("near_support"):
        parts.append("near_support")
    if vdiv.get("bullish"):
        parts.append("vol_div_bull")
    elif vdiv.get("bearish"):
        parts.append("vol_div_bear")
    if mi_bonus != 0:
        parts.append(f"mi={mi_bonus:+d}@{mi_conf:.0%}")
    if sell_score >= 35:
        parts.append(f"sell_pressure={sell_score}")

    fg = (market_snap or {}).get("fear_greed", {}) if market_snap else {}
    if fg:
        parts.append(f"fg={fg.get('value', '?')}")

    exp = _fresh_expectancy_snapshot(analytics)
    if isinstance(exp, dict) and exp.get("expectancy") is not None:
        try:
            parts.append(f"exp={float(exp.get('expectancy', 0)):+.3f}")
        except Exception:
            pass

    return " | ".join(parts[:12])


def ai_reasoning(sig: dict, market_snap: dict, analytics: dict, claude) -> str:
    base_reasoning = build_deterministic_reasoning(sig, market_snap, analytics)
    if not claude:
        return base_reasoning
    try:
        fg  = market_snap.get("fear_greed", {})
        exp = _fresh_expectancy_snapshot(analytics) or {}
        prompt = f"""Kamu adalah ARIA, AI trading agent (bahasa Indonesia, max 2 kalimat):

Coin: {sig['symbol']} | Signal: {sig['signal']} | Score: {sig['score']}/100 | P={sig.get('probability',0):.0%}
Regime: {sig.get('regime',{}).get('regime','?')} | Bias: {sig.get('trend_1m', sig.get('tf_1m',{}).get('ema_trend','?'))}/{sig.get('trend_5m', sig.get('tf_5m',{}).get('ema_trend','?'))}/{sig.get('trend_15m', sig.get('tf_15m',{}).get('ema_trend','?'))}/{sig.get('trend_1h', sig.get('tf_1h',{}).get('ema_trend','?'))} | 4H: {sig.get('trend_4h','?')} | MTF: {sig.get('mtf_confirmed',False)}
RSI Fast: {sig.get('rsi',50)} | Volume: {sig.get('volume_ratio',1):.1f}x | Vol divergence bearish: {(sig.get('tf_5m') or sig.get('tf_15m') or sig.get('tf_1h',{})).get('volume_divergence',{}).get('bearish',False)}
F&G: {fg.get('value',50)} ({fg.get('label','Neutral')}) | Expectancy historis: {exp.get('expectancy',0):+.4f}

Jelaskan kenapa sinyal ini {'bagus' if sig['score'] >= 70 else 'perlu hati-hati'}.
Jangan menambah fakta baru di luar data yang diberikan."""

        resp = claude.messages.create(
            model="claude-3-haiku-20240307",
            max_tokens=90,
            messages=[{"role": "user", "content": prompt}]
        )
        ai_text = resp.content[0].text.strip()
        if not ai_text:
            return base_reasoning
        return f"{base_reasoning} | ai_note={_safe(ai_text)[:120]}"
    except Exception as e:
        log.warning(f"Claude: {e}")
        return base_reasoning

# ── DB Helpers ────────────────────────────────────────────────
def save_signals_to_db(signals: list):
    conn = sqlite3.connect(DB_PATH)
    cur  = conn.cursor()
    ts   = datetime.now(timezone.utc).isoformat()
    for s in signals:
        try:
            regime  = s.get("regime", {}).get("regime", "?")
            vdiv    = s.get("tf_1h", {}).get("volume_divergence", {})
            div_tag = "[VDIV-BEAR]" if vdiv.get("bearish") else ("[VDIV-BULL]" if vdiv.get("bullish") else "")
            cur.execute("""
                INSERT INTO signals
                (symbol, signal, score, rsi, volume_ratio, reasoning, action, timestamp)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                s["symbol"], s["signal"], s["score"],
                s.get("rsi", 0), s.get("volume_ratio", 0),
                _safe(f"[{regime}]{div_tag} P={s.get('probability',0):.0%} | {s.get('reasoning','')}"),
                "PENDING", ts
            ))
        except Exception as e:
            log.warning(f"Signal save: {e}")
    conn.commit()
    conn.close()

# ═══════════════════════════════════════════════════════════
# PROFIT HARVEST — Core strategy for micro capital
# ═══════════════════════════════════════════════════════════
#
# Flow: In Profit + Bearish Signal → SELL ALL → Split Capital vs Profit
#   Capital = entry cost → recycled for next trade
#   Profit  = gains     → reserved for 22:00 withdrawal
#
# Example: JELLYJELLY capital 100K + profit 50K = 150K
#   → SELL 150K
#   → 100K capital (reinvest in next potential coin)
#   → 50K × 50% = 25K profit reserved for withdrawal
#   → Remaining 25K stays as extra trading capital
# ═══════════════════════════════════════════════════════════

_harvest_today_profit = 0.0   # Track today's harvested profit
_last_profit_snapshot_ts = 0.0
PROFIT_SNAPSHOT_MIN_INTERVAL_SEC = int(os.getenv("PROFIT_SNAPSHOT_MIN_INTERVAL_SEC", "240"))

def get_position_entry_cost(symbol: str) -> float:
    """
    Get the total IDR cost basis for a held position.
    Prefer reconciled exchange inventory so legacy/manual bags are visible too.
    """
    try:
        positions = reconcile_exchange_inventory()
        pos_map = _position_map(positions)
        pos = pos_map.get(str(symbol or "").upper(), {})
        cost = _safe_float(pos.get("estimated_cost_basis_idr", 0), 0.0)
        if cost > 0:
            return cost
    except Exception as e:
        log.warning(f"  Entry cost lookup failed for {symbol}: {e}")
    return 0.0


def profit_harvest_check(sym: str, coin_qty: float, coin_price: float,
                         sell_score: int, buy_score: int,
                         sig: dict, tg: TelegramNotifier) -> dict:
    """
    Check if we should harvest profit on a held position.

    Triggers when:
    1. Position is in profit (current value > entry cost)
    2. Bearish signals detected (sell_score >= HARVEST_SELL_SCORE_MIN)
    3. Profit exceeds minimum threshold (HARVEST_MIN_PROFIT_IDR)

    Returns: {"should_harvest": bool, "entry_cost": float, "profit_idr": float,
              "reserve_idr": float, "recycle_idr": float, "reason": str}
    """
    global _harvest_today_profit

    current_value = coin_qty * coin_price
    entry_cost = get_position_entry_cost(sym)

    # If we can't determine entry cost, estimate from trailing stop entry
    if entry_cost <= 0:
        trail_result = check_trailing_stop(sym, coin_price, qty=coin_qty)
        if trail_result.get("exists"):
            # Use entry_price from trailing stop × qty as estimate
            from aria_risk import _trailing_stops
            ts = _trailing_stops.get(sym)
            if ts:
                entry_cost = ts.entry_price * coin_qty

    if entry_cost <= 0:
        return {"should_harvest": False, "reason": "Cannot determine entry cost"}

    profit_idr = current_value - entry_cost
    sell_profile = _sell_threshold_profile()
    harvest_min_profit = float(sell_profile.get("harvest_min_profit_idr", HARVEST_MIN_PROFIT_IDR))

    # Check conditions
    if profit_idr < harvest_min_profit:
        return {"should_harvest": False, "reason": f"Profit Rp {profit_idr:,.0f} < min Rp {harvest_min_profit:,.0f}"}

    if sell_score < HARVEST_SELL_SCORE_MIN:
        return {"should_harvest": False, "reason": f"Sell score {sell_score} < min {HARVEST_SELL_SCORE_MIN}"}

    # Calculate split
    profit_reserve = profit_idr * HARVEST_PROFIT_RESERVE   # For withdrawal
    recycle_capital = entry_cost + (profit_idr - profit_reserve)  # For next trade

    reason_parts = []
    rsi = sig.get("rsi", 50)
    if rsi > 70: reason_parts.append(f"RSI overbought ({rsi})")
    if sig.get("tf_1h", {}).get("macd", {}).get("bearish_cross"):
        reason_parts.append("MACD bearish cross")
    if sig.get("tf_4h", {}).get("ema_trend") == "BEARISH":
        reason_parts.append("4H trend BEARISH")
    if sig.get("tf_1h", {}).get("volume_divergence", {}).get("bearish"):
        reason_parts.append("Volume divergence")
    if sig.get("tf_1h", {}).get("candlestick", {}).get("net_bias", 0) <= -4:
        reason_parts.append("Bearish candle pattern")

    reason = "Profit harvest: " + ", ".join(reason_parts) if reason_parts else f"Sell pressure (score={sell_score})"

    return {
        "should_harvest":  True,
        "entry_cost":      round(entry_cost, 0),
        "current_value":   round(current_value, 0),
        "profit_idr":      round(profit_idr, 0),
        "profit_reserve":  round(profit_reserve, 0),    # Goes to withdrawal pool
        "recycle_capital":  round(recycle_capital, 0),   # Stays for next trade
        "profit_pct":      round(profit_idr / entry_cost * 100, 1),
        "sell_score":      sell_score,
        "reason":          reason,
    }


def get_last_buy_age_minutes(sym: str) -> float:
    """Return age (minutes) since latest FILLED BUY for symbol; -1 if unknown."""
    try:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("""
            SELECT MAX(timestamp)
            FROM trades
            WHERE pair = ? AND type = 'BUY' AND status != 'FAILED'
        """, (sym + "IDR",))
        row = cur.fetchone()
        conn.close()
        ts = row[0] if row else None
        if not ts:
            return -1
        ts = str(ts).replace("T", " ").replace("Z", "")
        dt = None
        for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S"):
            try:
                dt = datetime.strptime(ts, fmt)
                break
            except ValueError:
                continue
        if dt is None:
            return -1
        now = datetime.now()
        return max(0.0, (now - dt).total_seconds() / 60.0)
    except Exception:
        return -1


def check_open_trailing_stops(balance: dict, prices_snap: dict, tg: TelegramNotifier) -> tuple:
    """
    Enhanced trailing stop checker with:
    1. Profit Lock detection & alerts
    2. TP1 partial sell execution
    3. Volatile coin tight trail
    4. Full sell on trail trigger

    Returns: (to_sell_full: list, tp1_partial_sells: list of dicts)
    """
    to_sell = []
    tp1_sells = []
    _profit_lock_alerted = getattr(check_open_trailing_stops, "_profit_lock_alerted", set())

    def _safe_float_ts(val):
        try:
            return float(val or 0)
        except (ValueError, TypeError):
            return 0.0
    for sym, qty_raw in balance.items():
        if sym in ("idr","source","server_time","error") or _safe_float_ts(qty_raw) <= 0:
            continue
        qty = _safe_float_ts(qty_raw)
        price_data = prices_snap.get(sym.upper(), {})
        current    = price_data.get("idr", 0)
        if current <= 0:
            continue

        # Pass qty so profit lock can calculate IDR profit
        result = check_trailing_stop(sym.upper(), current, qty=qty)
        if not result.get("exists"):
            continue

        # ── Profit Lock notification (once per coin) ─────────
        if result.get("profit_locked") and sym.upper() not in _profit_lock_alerted:
            _profit_lock_alerted.add(sym.upper())
            tg.send_profit_lock(sym.upper(), result.get("peak_profit_idr", 0),
                                result.get("trail_level", 0))
            log.info(f"  🔒 PROFIT LOCK {sym.upper()}: Peak Rp {result.get('peak_profit_idr',0):,.0f} "
                     f"| Trail locked at Rp {result['trail_level']:,.0f}")

        # ── TP1 partial sell ─────────────────────────────────
        partial_qty = result.get("partial_sell_qty", 0)
        if partial_qty > 0 and not result.get("tp1_sold"):
            tp1_sells.append({
                "symbol": sym.upper(),
                "qty":    partial_qty,
                "price":  current,
            })

        # ── Full trail stop triggered ────────────────────────
        if result.get("triggered"):
            reason = result.get("sell_reason", "Trail hit")
            locked = "🔒" if result.get("profit_locked") else ""
            log.info(f"  🔔 {locked} Trail stop: {sym.upper()} @ Rp {current:,.0f} | "
                     f"PnL: {result['pnl_pct']:+.2f}% | {reason}")
            tg.send_trailing_stop_hit(sym.upper(), result)
            to_sell.append(sym.upper())
            remove_trailing_stop(sym.upper())
            _profit_lock_alerted.discard(sym.upper())
            mark_scale_plan_cancelled(sym.upper())   # Cancel pending tranches
        else:
            locked = "🔒" if result.get("profit_locked") else ""
            vol = "⚡" if result.get("is_volatile") else ""
            log.info(f"  📍 Trail {sym.upper()}: Rp {result['trail_level']:,.0f} | "
                     f"pnl={result['pnl_pct']:+.2f}% | peak_pnl=Rp {result.get('peak_profit_idr',0):,.0f} "
                     f"{locked}{vol}")

    check_open_trailing_stops._profit_lock_alerted = _profit_lock_alerted
    return to_sell, tp1_sells

# ── Core Scan Cycle ───────────────────────────────────────────
def run_scan_cycle(tg: TelegramNotifier, claude, analytics_cache: dict,
                   workflow_engine=None):
    global _risk_cooldown_until_ts, _consecutive_empty_scans
    now = now_wib().strftime("%H:%M:%S")
    log.info(f"═══ ARIA Scan #{run_scan_cycle.count} @ {now} WIB ═══")

    if _risk_cooldown_until_ts > time.time():
        remain = int(_risk_cooldown_until_ts - time.time())
        log.warning(f"  ⏸️ Risk cooldown active ({remain}s remaining) — scan skipped")
        return

    # Set correlation ID for this scan cycle
    corr_id = None
    if _STRUCTURED_LOGGING:
        corr_id = generate_correlation_id()
        set_correlation_id(corr_id)
        slog.info(f"Scan #{run_scan_cycle.count} started", extra={"scan_number": run_scan_cycle.count})

    run_scan_cycle.count += 1
    metrics = ScanMetrics()

    # ── Market Snapshot (includes news_risk) ─────────────────
    snapshot_mode = "FULL"
    try:
        snap = get_full_market_snapshot() or {}
        if not snap.get("prices"):
            raise RuntimeError("snapshot returned no prices")
    except Exception as e:
        snapshot_mode = "FALLBACK"
        metrics.tick_api_error()
        metrics.add_note(f"snapshot_fallback:{type(e).__name__}")
        log.warning(f"  Snapshot degraded-mode: {e}")
        snap = _get_snapshot_fallback()
    snap["snapshot_mode"] = snapshot_mode  # Tag for downstream diagnosis
    prices    = snap.get("prices", {})
    fg        = snap.get("fear_greed", {})
    glo       = snap.get("global", {})
    news_risk = snap.get("news_risk", {"active": False})

    # ── Fallback snapshot tracking ────────────────────────────
    global _consecutive_fallback_scans
    if snapshot_mode == "FALLBACK":
        _consecutive_fallback_scans += 1
        if _consecutive_fallback_scans == _FALLBACK_ALERT_THRESHOLD:
            log.warning(f"  ⚠️ Fallback snapshot active for {_consecutive_fallback_scans} consecutive scans")
            tg.send(
                f"⚠️ <b>DEGRADED MODE</b>\n"
                f"Fallback snapshot for {_consecutive_fallback_scans} consecutive scans.\n"
                f"Decision quality reduced — market data may be stale."
            )
    else:
        if _consecutive_fallback_scans > 0:
            log.info(f"  ✅ Snapshot recovered from {_consecutive_fallback_scans} fallback scans")
        _consecutive_fallback_scans = 0

    # Overlay WebSocket real-time prices if available
    ws_live_count = 0
    if _WS_AVAILABLE and WS_ENABLED:
        try:
            pm = get_price_manager()
            pm.update_api_prices(prices)  # Feed API prices as fallback
            merged = pm.get_prices()
            # Count how many got WS overlay
            for sym, data in merged.items():
                if data.get("ws_live"):
                    ws_live_count += 1
            prices = merged
            snap["prices"] = prices
        except Exception:
            pass
    if ws_live_count > 0:
        log.info(f"  📡 WS live prices: {ws_live_count} pairs")

    log.info(f"  F&G: {fg.get('value','?')} ({fg.get('label','?')}) | "
             f"BTC Dom: {glo.get('btc_dominance','?')}% | "
             f"News risk: {'⚠️ ACTIVE' if news_risk['active'] else 'clear'}")

    # ── News gate ────────────────────────────────────────────
    news_size_mult = 1.0
    if news_risk["active"]:
        rec = news_risk.get("recommendation", "CAUTION")
        if rec == "REDUCE_SIZE":
            news_size_mult = 0.90   # Keep size mostly intact during high-impact news
            tg.send_news_block(news_risk)
            log.warning(f"  📰 News gate: {news_risk['reason']} → size ×0.90")
        else:
            news_size_mult = 0.95   # Mild size reduction for medium-impact news
            log.warning(f"  📰 News gate: {news_risk['reason']} → size ×0.95")

    # ── Signal Scan (MTF) — dynamic coin discovery ────────────
    try:
        results  = run_signal_scan(prices, snap.get("trending_dex",[]), snap.get("trending_cg",[]),
                                   market_snap=snap)
    except Exception as e:
        metrics.tick_api_error()
        metrics.add_note(f"signal_scan_error:{type(e).__name__}")
        log.warning(f"  Signal scan degraded-mode: {e}")
        results = run_signal_scan(prices, [], [], market_snap=None)
    
    # ── APP_TREND Discovery Lane ─────────────────────────────
    app_trend_result = {"coins": [], "details": [], "promoted": [], "blocked": []}
    _app_trend_symbols = set()
    try:
        from aria_market import discover_app_trend_coins
        if snap and snap.get("indodax_summaries"):
            app_trend_result = discover_app_trend_coins(
                snap["indodax_summaries"],
                snap.get("indodax_prices_24h", {})
            )
            _app_trend_symbols = set(app_trend_result.get("coins", []))
            if _app_trend_symbols:
                log.info(f"  APP_TREND promoted {len(_app_trend_symbols)} coins into scan universe")
    except Exception as e:
        log.warning(f"  APP_TREND discovery error: {e}")

    # Merge APP_TREND coins into signal scan (re-scan them if not already)
    if _app_trend_symbols:
        already_scanned = set(s.get("symbol") for s in results.get("signals", []))
        new_trend_coins = [s for s in _app_trend_symbols if s not in already_scanned]
        if new_trend_coins:
            try:
                from aria_signals import analyse_coin_mtf
                for tsym in new_trend_coins:
                    try:
                        a = analyse_coin_mtf(tsym, prices)
                        if a:
                            a["_source_lane"] = "APP_TREND"
                            a["_app_trend"] = True
                            results["signals"].append(a)
                            mtf_str = "V" if a.get("mtf_confirmed") else "-"
                            log.info(f"    APP_TREND {tsym:6} | {a.get('signal','?'):5} | Score:{a.get('score',0):3} | MTF:{mtf_str}")
                    except Exception as e2:
                        log.debug(f"    APP_TREND {tsym} scan error: {e2}")
            except Exception as e:
                log.warning(f"  APP_TREND coin scan error: {e}")

    signals  = results["signals"]
    viral    = results["viral"]
    summ     = results["summary"]
    # ── Data quality guard ────────────────────────────────────
    no_data_count = sum(1 for s in signals if s.get("data_quality") == "none")
    data_thin_ratio = no_data_count / max(len(signals), 1)
    if data_thin_ratio > 0.5:
        metrics.add_note(f"data_thin:{no_data_count}/{len(signals)}")
        log.warning(f"  ⚠️ Data thin: {no_data_count}/{len(signals)} coins have no OHLCV")
    log.info(f"  Snapshot: {snapshot_mode} | Scanned {summ.get('total_scanned',0)} coins "
             f"({summ.get('coins_core','?')} core + {summ.get('coins_dynamic','?')} dynamic + {len(_app_trend_symbols)} app_trend)")
    log.info(f"  BUY confirmed: {summ['buy_confirmed']} | "
             f"RANGING: {summ['ranging_coins']} | VOLATILE: {summ['volatile_coins']}")

    # ── Expand WS for ALL scanned coins (v2.5b: top 30) ────────
    all_scanned = [s["symbol"] for s in signals]
    if all_scanned and _WS_AVAILABLE and WS_ENABLED:
        try:
            new_ws_pairs = [f"{sym.lower()}idr" for sym in all_scanned]
            from aria_ws import update_ws_pairs
            added = update_ws_pairs(new_ws_pairs)
            if added:
                log.info(f"  📡 WS expanded to {len(all_scanned)} coins: +{len(added)} new")
                # Also expand reactive engine watched pairs
                try:
                    from aria_reactive import update_watched_pairs
                    update_watched_pairs(added)
                except Exception:
                    pass
        except Exception as e:
            log.debug(f"  WS expansion skipped: {e}")

    # ── Sentiment Analysis ──────────────────────────────────
    sentiment_adj = {"score_bonus": 0, "size_mult": 1.0, "gate": False, "reason": "N/A"}
    if _SENTIMENT_AVAILABLE and SENTIMENT_ENABLED:
        try:
            # Gather headlines from news risk data
            headlines = news_risk.get("headlines", [])
            trending_dex = snap.get("trending_dex", [])
            trending_cg  = snap.get("trending_cg", [])
            fg_val   = fg.get("value", 50)
            fg_lbl   = fg.get("label", "Neutral")

            comp_sent = compute_composite_sentiment(
                headlines=headlines,
                trending_tokens=trending_dex + trending_cg,
                fg_value=fg_val if isinstance(fg_val, int) else 50,
                fg_label=fg_lbl,
            )
            sentiment_adj = sentiment_to_signal_adjustment(comp_sent["composite"])
            snap["sentiment"] = comp_sent  # Attach to snapshot for downstream use

            log.info(f"  🧠 Sentiment: {comp_sent['composite']:+.1f} ({comp_sent['label']}) | "
                     f"Bias: {comp_sent['signal_bias']} | Adj: {sentiment_adj['score_bonus']:+d}pts, "
                     f"size ×{sentiment_adj['size_mult']:.2f}")
            if sentiment_adj["gate"]:
                log.warning(f"  🚫 Sentiment gate ACTIVE: {sentiment_adj['reason']}")
        except Exception as e:
            log.warning(f"  Sentiment error: {e}")

    # ── Circuit breaker ──────────────────────────────────────
    circuit_breaker.update_volatility(summ["volatile_coins"])
    cb = circuit_breaker.status()
    if cb["mode"] != "NORMAL":
        log.warning(f"  ⚠️  CB Mode: {cb['mode']} | {cb.get('trigger','')}")
        if cb["mode"] == "PAUSED":
            tg.send_circuit_breaker(cb)

    # ── Balance (with retry for 429) ──────────────────────────
    balance  = get_balance()
    if "error" in balance and "429" in str(balance.get("error", "")):
        log.info("  ⏳ Balance 429 — waiting 15s for rate limit recovery...")
        time.sleep(15)
        balance = get_balance()
    if "error" in balance:
        log.warning(f"  ⚠️ Balance fetch error: {balance['error']}")
    idr_bal  = _safe_float(balance.get("idr", CAPITAL))
    _MIN_VALUE_IDR = 10_000  # Ignore dust below Rp 10K
    positions = reconcile_exchange_inventory(balance)
    held = [
        str(p.get("symbol", "")).upper()
        for p in positions
        if _safe_float(p.get("value_idr", 0), 0.0) >= _MIN_VALUE_IDR
    ]
    held_value = sum(_safe_float(p.get("value_idr", 0), 0.0) for p in positions)
    bot_owned_positions = [
        str(p.get("symbol", "")).upper()
        for p in positions
        if bool(p.get("bot_owned", 0)) and _safe_float(p.get("value_idr", 0), 0.0) >= _MIN_VALUE_IDR
    ]
    slot_positions = _slot_positions(positions)
    slot_position_symbols = [str(p.get("symbol", "")).upper() for p in slot_positions]
    legacy_positions = [
        str(p.get("symbol", "")).upper()
        for p in positions
        if bool(p.get("external_legacy", 0)) and _safe_float(p.get("value_idr", 0), 0.0) >= _MIN_VALUE_IDR
    ]
    positions_by_symbol = _position_map(positions)
    capital_ctx = _resolve_live_capital_context(prices=prices, balance=balance)
    trading_equity = max(_safe_float(capital_ctx.get("trading_equity_idr", 0), 0.0), idr_bal + held_value, 1.0)
    funded_capital = _safe_float(capital_ctx.get("funded_capital_idr", CAPITAL), CAPITAL)
    live_asset_symbols = capital_ctx.get("asset_symbols", []) or held
    circuit_breaker.update_exposure(held_value / max(trading_equity, 1), trading_equity)
    log.info(f"  💼 Held: {len(live_asset_symbols)} pos ({', '.join(live_asset_symbols[:8])}) | "
             f"Value: Rp {capital_ctx.get('asset_value_idr', held_value):,.0f} | IDR: Rp {idr_bal:,.0f}")
    log.info(f"  🗂️ Inventory: {len(bot_owned_positions)} bot-owned | {len(legacy_positions)} legacy/manual")
    log.info(f"  🪑 Slot usage: {len(slot_position_symbols)}/{MAX_OPEN_POSITIONS} meaningful slots")
    if funded_capital > trading_equity:
        log.info(
            f"  💳 Capital basis: funded Rp {funded_capital:,.0f} | "
            f"trading equity Rp {trading_equity:,.0f} | drawdown riil Rp {capital_ctx.get('drawdown_real_idr', funded_capital - trading_equity):,.0f} "
            f"({capital_ctx.get('drawdown_real_pct', 0):.2f}%)"
        )
    current_dd_pct = _safe_float(capital_ctx.get("drawdown_real_pct", 0), 0.0)
    dd_hard_stop = current_dd_pct >= MAX_REAL_DRAWDOWN_PCT
    if dd_hard_stop:
        log.warning(
            f"  🛑 Drawdown recovery mode: {current_dd_pct:.2f}% >= {MAX_REAL_DRAWDOWN_PCT:.2f}% "
            f"(high-edge buys only)"
        )

    # ── Scale-in: execute pending tranches ───────────────────
    scaled = check_and_execute_scale_tranches(prices, tg)
    if scaled:
        log.info(f"  🔁 Scale-in executed: {len(scaled)} tranche(s)")

    # ── Check Trailing Stops (with Profit Lock + TP1 Partial Sell) ──
    to_sell, tp1_sells = check_open_trailing_stops(balance, prices, tg)

    # Execute TP1 partial sells FIRST
    for tp1 in tp1_sells:
        sym = tp1["symbol"]
        sell_qty = tp1["qty"]
        sell_price = tp1["price"]
        if sell_qty > 0:
            sell_value = sell_qty * sell_price
            log.info(f"  🎯 TP1 PARTIAL SELL {sym}: {sell_qty:.6f} @ Rp {sell_price:,.0f} = Rp {sell_value:,.0f}")
            result = place_order(
                pair=sym+"IDR", order_type="sell", price=sell_price, coin_qty=sell_qty,
                signal_score=95, reasoning=f"TP1 partial sell (50% of position)", tg_notifier=tg,
            )
            if result.get("status") in ("success", "filled", "open"):
                mark_tp1_sold(sym)
                tg.send_tp1_partial_sell(sym, sell_qty, sell_price, sell_value)
                record_decision(sym, "SELL", 95, "TAKEN",
                                f"TP1 auto partial sell: 50% at Rp {sell_price:,.0f}",
                                {}, sell_price)
            log.info(f"     TP1 sell result: {result.get('status')}")

    # Execute full trail-triggered sells
    for sym in to_sell:
        qty = _safe_float(balance.get(sym.lower(), 0))
        if qty > 0:
            price = _lookup_idr_price(sym, prices)
            result = place_order(
                pair=sym+"IDR", order_type="sell", price=price, coin_qty=qty,
                signal_score=99, reasoning="Trailing stop triggered (profit-locked)", tg_notifier=tg,
            )
            record_decision(sym, "SELL", 99, "TAKEN",
                            f"Trail stop triggered @ Rp {price:,.0f}", {}, price)
            log.info(f"  Trailing sell {sym}: {result.get('status')}")

    # ── Process BUY Signals ──────────────────────────────────
    trade_candidates = []
    entry_empty_streak = _consecutive_empty_scans
    for sig in signals:
        if sig.get("signal") == "BUY":
            sig["_trade_mode"] = "FULL"
            trade_candidates.append(sig)
            continue
        is_probe, probe_reason = _is_scalp_probe_candidate(sig, snap)
        if is_probe:
            sig["_trade_mode"] = "SCALP_PROBE"
            sig["_probe_reason"] = probe_reason
            trade_candidates.append(sig)
            continue
        is_scout, scout_reason = _is_scalp_scout_candidate(sig, snap, empty_scan_streak=entry_empty_streak)
        if is_scout:
            sig["_trade_mode"] = "SCALP_SCOUT"
            sig["_probe_reason"] = scout_reason
            trade_candidates.append(sig)
            continue
        is_rotation, rotation_reason = _is_scalp_rotation_candidate(sig, snap, empty_scan_streak=entry_empty_streak)
        if is_rotation:
            sig["_trade_mode"] = "SCALP_ROTATION"
            sig["_probe_reason"] = rotation_reason
            sig["_mtf_override"] = True
            trade_candidates.append(sig)

    if not trade_candidates:
        metrics.add_note("no_trade_candidates")
        # ── Auto-diagnosis for zero candidates ────────────────
        _consecutive_empty_scans += 1
        diag = diagnose_scan_health(signals, metrics, snap)
        metrics.add_note(f"diag:{diag['cause']}")
        log.info(f"  🔍 Scan diagnosis: {diag['cause']} — {diag['detail']}")
        gate_summary = _summarize_scalp_gate_failures(signals, snap, empty_scan_streak=_consecutive_empty_scans)
        if gate_summary["watch_count"] > 0:
            log.info(
                f"  🧪 Scalp gate blockers | WATCH={gate_summary['watch_count']} | "
                f"probe: {_format_gate_leaders(gate_summary, 'probe')} | "
                f"scout: {_format_gate_leaders(gate_summary, 'scout')}"
            )
        if gate_summary["rotation_pool"] > 0:
            log.info(
                f"  🧭 Rotation blockers | pool={gate_summary['rotation_pool']} | "
                f"rotation: {_format_gate_leaders(gate_summary, 'rotation')}"
            )
        if app_trend_result.get("promoted"):
            log.info(
                f"  APP_TREND active: {', '.join(app_trend_result['promoted'])} | "
                f"blocked: {len(app_trend_result.get('blocked', []))}"
            )
        if _consecutive_empty_scans >= _EMPTY_SCAN_ALERT_THRESHOLD:
            log.warning(f"  ⚠️ {_consecutive_empty_scans} consecutive scans with zero candidates")
            if _consecutive_empty_scans == _EMPTY_SCAN_ALERT_THRESHOLD:
                tg.send(
                    f"⚠️ <b>SCAN DIAGNOSIS</b>\n"
                    f"Zero trade candidates for {_consecutive_empty_scans} consecutive scans.\n"
                    f"Cause: {diag['cause']}\n"
                    f"Detail: {diag['detail']}"
                )
        if _consecutive_empty_scans >= RISK_COOLDOWN_EMPTY_SCANS:
            _risk_cooldown_until_ts = max(
                _risk_cooldown_until_ts,
                time.time() + max(60, RISK_COOLDOWN_MINUTES * 60),
            )
            cooldown_msg = (
                f"🛑 <b>RISK COOLDOWN</b>\n"
                f"Zero-candidate streak: {_consecutive_empty_scans} scans.\n"
                f"Cooling down for {RISK_COOLDOWN_MINUTES} minutes before next scan."
            )
            log.warning(f"  {cooldown_msg.replace(chr(10), ' | ')}")
            tg.send(cooldown_msg)
    else:
        _consecutive_empty_scans = 0
        probe_count = len([s for s in trade_candidates if s.get("_trade_mode") == "SCALP_PROBE"])
        scout_count = len([s for s in trade_candidates if s.get("_trade_mode") == "SCALP_SCOUT"])
        rotation_count = len([s for s in trade_candidates if s.get("_trade_mode") == "SCALP_ROTATION"])
        if probe_count or scout_count or rotation_count:
            log.info(f"  ⚡ Scalp candidates armed: probes={probe_count} scouts={scout_count} rotation={rotation_count}")
        trade_candidates.sort(key=lambda sig: _candidate_priority(sig, snap, held))

    for sig in trade_candidates:

        try:
            trade_mode = sig.get("_trade_mode", "FULL")
            regime_str = sig.get("regime", {}).get("regime", "UNKNOWN")
            atr_1h     = sig.get("tf_1h", {}).get("atr", 0)
            entry      = sig.get("price", 0)
            sr         = sig.get("tf_1h", {}).get("support_resistance", {})
            resistance = sr.get("resistance")
            near_res   = sr.get("near_resistance", False)

            # VOLATILE regime: reduce size, don't skip — scalping thrives in volatility
            if regime_str == "VOLATILE":
                tg.send_regime_alert(sig.get("symbol", "?"), regime_str)
                log.info(f"  ⚡ {sig.get('symbol','?')} VOLATILE — reduced size")

            momentum = _compute_scalping_momentum(sig, snap)
            if trade_mode == "FULL":
                min_momentum = SCALP_MIN_MOMENTUM_FULL
            elif trade_mode == "SCALP_SCOUT":
                min_momentum = max(38, SCALP_MIN_MOMENTUM_PROBE - 6)
            else:
                min_momentum = SCALP_MIN_MOMENTUM_PROBE
            if ADAPTIVE_MOMENTUM_ENABLED and entry_empty_streak > 0:
                relax_steps = max(0, entry_empty_streak - 3)
                relax = min(ADAPTIVE_MOMENTUM_MAX_RELAX, relax_steps * ADAPTIVE_MOMENTUM_STEP)
                if relax > 0:
                    floor = 40 if trade_mode == "FULL" else 35
                    if trade_mode == "SCALP_SCOUT":
                        floor = 32
                    adjusted = max(floor, min_momentum - relax)
                    log.info(
                        f"     🧭 Adaptive momentum: {min_momentum} → {adjusted} "
                        f"(empty_streak={entry_empty_streak}, relax={relax})"
                    )
                    min_momentum = adjusted
            if momentum["score"] < min_momentum:
                reason = f"Momentum {momentum['score']:.1f} < {min_momentum} ({momentum['label']})"
                log.info(f"     ⏸️ {sig.get('symbol','?')} blocked: {reason}")
                record_decision(sig.get("symbol","?"), "BUY", sig.get("score",0), "SKIPPED", reason, {}, entry)
                continue

            # Sentiment gate: block trade if extreme bearish sentiment
            if sentiment_adj.get("gate"):
                log.info(f"  🚫 {sig.get('symbol','?')} blocked by sentiment: {sentiment_adj['reason']}")
                record_decision(sig.get("symbol","?"), "BUY", sig.get("score",0), "SKIPPED",
                                f"Sentiment gate: {sentiment_adj['reason']}", {}, sig.get("price",0))
                continue

            # Apply sentiment score bonus
            orig_score = sig.get("score", 0)
            sig["score"] = orig_score + sentiment_adj.get("score_bonus", 0)
            if sentiment_adj.get("score_bonus", 0) != 0:
                log.info(f"     🧠 Sentiment bonus: {orig_score} → {sig['score']} "
                         f"({sentiment_adj['score_bonus']:+d})")

            effective_score = sig.get("score", 0)
            if trade_mode in ("SCALP_PROBE", "SCALP_SCOUT", "SCALP_ROTATION"):
                effective_score = max(
                    effective_score,
                    SCALP_SCOUT_SCORE_FLOOR if trade_mode == "SCALP_SCOUT"
                    else SCALP_ROTATION_SCORE_FLOOR if trade_mode == "SCALP_ROTATION"
                    else int(os.getenv("MIN_CONFIDENCE_SCORE", os.getenv("BUY_SCORE_THRESHOLD", "60")))
                )
                log.info(
                    f"     ⚡ {trade_mode}: {sig.get('symbol','?')} | "
                    f"score {sig.get('score', 0)} → effective {effective_score} | "
                    f"{sig.get('_probe_reason', 'probe')}"
                )

            log.info(
                f"     ⚡ Momentum: {momentum['score']:.1f}/100 ({momentum['label']}) | "
                f"size×{momentum['size_mult']:.2f} | cooldown={momentum['cooldown_sec']}s"
            )

            edge_bps, edge_notes = _estimate_trade_edge_bps(sig, trade_mode, snap)
            exec_ctx = _get_execution_intelligence(sig, snap)
            net_edge_bps, net_meta = _estimate_net_trade_edge_bps(sig, trade_mode, snap, edge_bps, exec_ctx)
            edge_floor = _min_edge_bps_for_trade(trade_mode)
            net_edge_floor, net_floor_reasons = _effective_net_edge_floor(trade_mode, sig, exec_ctx)
            log.info(f"     📈 Edge: {edge_bps}bps gross | floor={edge_floor}bps | {edge_notes}")
            log.info(
                f"     🧪 Net edge: {net_edge_bps}bps | floor={net_edge_floor}bps | "
                f"exec={net_meta.get('execution_score', 0):.1f} | fee_drag={net_meta.get('fee_drag_bps', 0)}bps | "
                f"{net_meta.get('notes', 'neutral')}"
            )
            if EDGE_GUARD_ENABLED and edge_bps < edge_floor:
                reason = f"Edge {edge_bps}bps < {edge_floor}bps ({edge_notes})"
                log.info(f"     ⏸️ {sig.get('symbol','?')} blocked: {reason}")
                record_execution_review(
                    symbol=sig.get("symbol","?"),
                    side="BUY",
                    lane=trade_mode,
                    decision="SKIPPED",
                    score=effective_score,
                    probability=sig.get("probability", 0.0),
                    edge_gross_bps=edge_bps,
                    edge_net_bps=net_edge_bps,
                    fee_drag_bps=net_meta.get("fee_drag_bps", 0),
                    spread_pct=net_meta.get("spread_pct", 0),
                    slippage_pct=net_meta.get("slippage_pct", 0),
                    execution_score=net_meta.get("execution_score", 0),
                    orderbook_imbalance=net_meta.get("orderbook_imbalance", 1.0),
                    quality_flags=net_meta.get("quality_flags", []),
                    reasoning=reason,
                )
                record_decision(sig.get("symbol","?"), "BUY", sig.get("score",0), "SKIPPED", reason, {}, entry)
                continue
            if EXECUTION_INTELLIGENCE_ENABLED and exec_ctx.get("score", 50.0) < EXECUTION_MIN_SCORE:
                reason = f"Execution score {exec_ctx.get('score', 0):.1f} < {EXECUTION_MIN_SCORE:.1f}"
                log.info(f"     ⏸️ {sig.get('symbol','?')} blocked: {reason}")
                record_execution_review(
                    symbol=sig.get("symbol","?"),
                    side="BUY",
                    lane=trade_mode,
                    decision="SKIPPED",
                    score=effective_score,
                    probability=sig.get("probability", 0.0),
                    edge_gross_bps=edge_bps,
                    edge_net_bps=net_edge_bps,
                    fee_drag_bps=net_meta.get("fee_drag_bps", 0),
                    spread_pct=net_meta.get("spread_pct", 0),
                    slippage_pct=net_meta.get("slippage_pct", 0),
                    execution_score=net_meta.get("execution_score", 0),
                    orderbook_imbalance=net_meta.get("orderbook_imbalance", 1.0),
                    quality_flags=net_meta.get("quality_flags", []),
                    reasoning=reason,
                )
                record_decision(sig.get("symbol","?"), "BUY", sig.get("score",0), "SKIPPED", reason, {}, entry)
                continue
            if NET_EDGE_GUARD_ENABLED and net_edge_bps < net_edge_floor:
                floor_reason = ", ".join(net_floor_reasons) if net_floor_reasons else net_meta.get('notes', 'neutral')
                reason = f"Net edge {net_edge_bps}bps < {net_edge_floor}bps ({floor_reason})"
                log.info(f"     ⏸️ {sig.get('symbol','?')} blocked: {reason}")
                record_execution_review(
                    symbol=sig.get("symbol","?"),
                    side="BUY",
                    lane=trade_mode,
                    decision="SKIPPED",
                    score=effective_score,
                    probability=sig.get("probability", 0.0),
                    edge_gross_bps=edge_bps,
                    edge_net_bps=net_edge_bps,
                    fee_drag_bps=net_meta.get("fee_drag_bps", 0),
                    spread_pct=net_meta.get("spread_pct", 0),
                    slippage_pct=net_meta.get("slippage_pct", 0),
                    execution_score=net_meta.get("execution_score", 0),
                    orderbook_imbalance=net_meta.get("orderbook_imbalance", 1.0),
                    quality_flags=net_meta.get("quality_flags", []),
                    reasoning=reason,
                )
                record_decision(sig.get("symbol","?"), "BUY", sig.get("score",0), "SKIPPED", reason, {}, entry)
                continue

            app_trend_ok, app_trend_reason = _validate_app_trend_entry(sig)
            if not app_trend_ok:
                reason = app_trend_reason
                log.info(f"     ⏸️ {sig.get('symbol','?')} blocked: {reason}")
                record_execution_review(
                    symbol=sig.get("symbol","?"),
                    side="BUY",
                    lane=trade_mode,
                    decision="SKIPPED",
                    score=effective_score,
                    probability=sig.get("probability", 0.0),
                    edge_gross_bps=edge_bps,
                    edge_net_bps=net_edge_bps,
                    fee_drag_bps=net_meta.get("fee_drag_bps", 0),
                    spread_pct=net_meta.get("spread_pct", 0),
                    slippage_pct=net_meta.get("slippage_pct", 0),
                    execution_score=net_meta.get("execution_score", 0),
                    orderbook_imbalance=net_meta.get("orderbook_imbalance", 1.0),
                    quality_flags=net_meta.get("quality_flags", []),
                    reasoning=reason,
                )
                record_decision(sig.get("symbol","?"), "BUY", sig.get("score",0), "SKIPPED", reason, {}, entry)
                continue

            drawdown_recovery_mode = False
            if dd_hard_stop:
                if edge_bps < DRAWDOWN_GUARD_EDGE_BPS:
                    reason = (
                        f"Drawdown recovery: edge {edge_bps}bps < "
                        f"{DRAWDOWN_GUARD_EDGE_BPS}bps ({current_dd_pct:.2f}% DD)"
                    )
                    log.info(f"     ⛔ {sig.get('symbol','?')} blocked: {reason}")
                    record_decision(sig.get("symbol","?"), "BUY", sig.get("score",0), "SKIPPED", reason, {}, entry)
                    continue
                drawdown_recovery_mode = True
                log.warning(
                    f"     🛡️ Drawdown recovery entry allowed: edge {edge_bps}bps | "
                    f"size×{DRAWDOWN_GUARD_SIZE_MULT:.2f}"
                )

            fatigued, fatigue_reason = _is_symbol_fatigued(sig.get("symbol", "?"))
            if fatigued and sig.get("symbol", "?").upper() not in {p.upper() for p in held}:
                reason = f"Rotation skip: {fatigue_reason}"
                log.info(f"     ⏸️ {sig.get('symbol','?')} blocked: {reason}")
                record_decision(sig.get("symbol","?"), "BUY", sig.get("score",0), "SKIPPED", reason, {}, entry)
                continue
            concentrated, concentration_reason = _is_symbol_concentrated(sig.get("symbol", "?"))
            if concentrated and trade_mode == "FULL" and sig.get("symbol", "?").upper() not in {p.upper() for p in held}:
                reason = f"Rotation skip: {concentration_reason}"
                log.info(f"     ⏸️ {sig.get('symbol','?')} blocked: {reason}")
                record_decision(sig.get("symbol","?"), "BUY", sig.get("score",0), "SKIPPED", reason, {}, entry)
                continue

            sig["reasoning"] = _safe(ai_reasoning(sig, snap, analytics_cache, claude))
            tg.send_signal(sig)
            log.info(_safe(f"  → BUY {sig.get('symbol','?')} | MTF={'✅' if sig.get('mtf_confirmed') else '❌'} | "
                     f"P={sig.get('probability',0):.0%} | {sig.get('reasoning','')[:60]}..."))

            held_symbol = str(sig.get("symbol", "")).upper()
            allow_scale_in = False
            scale_in_reason = ""
            if held_symbol in {p.upper() for p in held}:
                allow_scale_in, scale_in_reason = _can_scale_existing_winner(
                    positions_by_symbol.get(held_symbol, {}),
                    sig,
                    net_edge_bps,
                )
                if not allow_scale_in:
                    reason = f"Already holding {sig.get('symbol','?')}"
                    if scale_in_reason:
                        reason = f"{reason} ({scale_in_reason})"
                    log.info(f"     Blocked: {reason}")
                    record_execution_review(
                        symbol=sig.get("symbol","?"),
                        side="BUY",
                        lane=trade_mode,
                        decision="SKIPPED",
                        score=effective_score,
                        probability=sig.get("probability", 0.0),
                        edge_gross_bps=edge_bps,
                        edge_net_bps=net_edge_bps,
                        fee_drag_bps=net_meta.get("fee_drag_bps", 0),
                        spread_pct=net_meta.get("spread_pct", 0),
                        slippage_pct=net_meta.get("slippage_pct", 0),
                        execution_score=net_meta.get("execution_score", 0),
                        orderbook_imbalance=net_meta.get("orderbook_imbalance", 1.0),
                        quality_flags=net_meta.get("quality_flags", []),
                        reasoning=reason,
                    )
                    record_decision(sig.get("symbol","?"), "BUY", sig.get("score",0), "SKIPPED", reason, {}, entry)
                    continue
                log.info(f"     🔁 Scale-in unlocked: {scale_in_reason}")

            val = validate_trade(
                signal_score   = effective_score,
                symbol         = sig.get("symbol", "?"),
                open_positions = slot_position_symbols if LEGACY_POSITION_RISK_EXEMPT else held,
                total_capital  = trading_equity,
                idr_balance    = idr_bal,
                entry_price    = entry,
                atr            = atr_1h,
                regime         = regime_str,
                mtf_confirmed  = sig.get("mtf_confirmed", False) or sig.get("_mtf_override", False),
                probability    = sig.get("probability", 0.5),
            )

            if not val["approved"]:
                if (
                    "Max open positions" in val["reason"] and
                    _is_strong_slot_candidate(sig, net_edge_bps)
                ):
                    recycle_pos = _pick_slot_recycle_candidate(positions)
                    if recycle_pos:
                        recycle_sym = str(recycle_pos.get("symbol", "?")).upper()
                        recycle_qty = _safe_float(balance.get(recycle_sym.lower(), 0))
                        recycle_price = _lookup_idr_price(recycle_sym, prices)
                        recycle_value = _safe_float(recycle_pos.get("value_idr", 0), recycle_qty * recycle_price)
                        recycle_pnl = _position_unrealized_pnl_pct(recycle_pos)
                        if recycle_qty > 0 and recycle_price > 0:
                            log.info(
                                f"     ♻️ Slot recycler: replacing weak bag {recycle_sym} "
                                f"(PnL={recycle_pnl:+.2f}% | Value=Rp {recycle_value:,.0f})"
                            )
                            recycle_result = place_order(
                                pair=recycle_sym+"IDR",
                                order_type="sell",
                                price=recycle_price,
                                coin_qty=recycle_qty,
                                signal_score=WEAK_BOT_SOFT_SELL_SCORE,
                                reasoning=(
                                    f"Slot-aware recycle for stronger setup {sig.get('symbol','?')} | "
                                    f"pnl={recycle_pnl:+.2f}%"
                                ),
                                tg_notifier=tg,
                            )
                            log.info(f"     Slot recycle order: {recycle_result.get('status')}")
                            if recycle_result.get("status") == "EXECUTED":
                                remove_trailing_stop(recycle_sym)
                log.info(f"     Blocked: {val['reason']}")
                record_execution_review(
                    symbol=sig.get("symbol","?"),
                    side="BUY",
                    lane=trade_mode,
                    decision="SKIPPED",
                    score=effective_score,
                    probability=sig.get("probability", 0.0),
                    edge_gross_bps=edge_bps,
                    edge_net_bps=net_edge_bps,
                    fee_drag_bps=net_meta.get("fee_drag_bps", 0),
                    spread_pct=net_meta.get("spread_pct", 0),
                    slippage_pct=net_meta.get("slippage_pct", 0),
                    execution_score=net_meta.get("execution_score", 0),
                    orderbook_imbalance=net_meta.get("orderbook_imbalance", 1.0),
                    quality_flags=net_meta.get("quality_flags", []),
                    reasoning=val["reason"],
                )
                record_decision(sig.get("symbol","?"), "BUY", sig.get("score",0), "SKIPPED",
                                val["reason"], {}, entry)
                continue

            pos = val["position_size"]
            sl  = val["stop_loss"]
            tp  = val["take_profits"]

            # Apply news size reduction
            pos_idr = pos["position_idr"] * news_size_mult
            if news_size_mult < 1.0:
                log.info(f"     📰 News size reduction: Rp {pos['position_idr']:,.0f} → Rp {pos_idr:,.0f}")

            # Apply correlation size reduction
            corr = check_portfolio_correlation(sig.get("symbol","?"), held, snap)
            pos_idr = pos_idr * corr["size_mult"]
            if corr["correlated"]:
                log.warning(f"     🔗 Correlation gate: {corr['reason']} → Rp {pos_idr:,.0f}")

            # Apply sentiment size multiplier
            sent_mult = sentiment_adj.get("size_mult", 1.0)
            if sent_mult != 1.0:
                pos_idr = pos_idr * sent_mult
                log.info(f"     🧠 Sentiment size: ×{sent_mult:.2f} → Rp {pos_idr:,.0f}")

            pos_idr = pos_idr * momentum["size_mult"]
            if momentum["size_mult"] != 1.0:
                log.info(f"     ⚡ Momentum size: ×{momentum['size_mult']:.2f} → Rp {pos_idr:,.0f}")

            if drawdown_recovery_mode:
                original_pos_idr = pos_idr
                pos_idr = pos_idr * DRAWDOWN_GUARD_SIZE_MULT
                log.info(f"     🛡️ Drawdown size: Rp {original_pos_idr:,.0f} → Rp {pos_idr:,.0f}")

            if trade_mode == "SCALP_PROBE":
                original_pos_idr = pos_idr
                pos_idr = max(SCALP_PROBE_MIN_IDR, pos_idr * SCALP_PROBE_SIZE_MULT)
                log.info(f"     ⚡ Probe size: Rp {original_pos_idr:,.0f} → Rp {pos_idr:,.0f}")
            elif trade_mode == "SCALP_SCOUT":
                original_pos_idr = pos_idr
                pos_idr = max(10_000, min(SCALP_PROBE_MIN_IDR, pos_idr * SCALP_SCOUT_SIZE_MULT))
                log.info(f"     ⚡ Scout size: Rp {original_pos_idr:,.0f} → Rp {pos_idr:,.0f}")
            elif trade_mode == "SCALP_ROTATION":
                original_pos_idr = pos_idr
                pos_idr = max(10_000, min(SCALP_PROBE_MIN_IDR, pos_idr * SCALP_ROTATION_SIZE_MULT))
                log.info(f"     ⚡ Rotation size: Rp {original_pos_idr:,.0f} → Rp {pos_idr:,.0f}")

            elif sig.get("_app_trend"):
                original_pos_idr = pos_idr
                pos_idr = max(_APP_TREND_MIN_IDR, min(_APP_TREND_MAX_IDR, pos_idr * _APP_TREND_SIZE_MULT))
                log.info(f"     APP_TREND size: Rp {original_pos_idr:,.0f} -> Rp {pos_idr:,.0f}")

            if allow_scale_in:
                original_pos_idr = pos_idr
                pos_idr = max(10_000, pos_idr * WINNER_SCALE_SIZE_MULT)
                log.info(f"     🔁 Scale-in size: Rp {original_pos_idr:,.0f} → Rp {pos_idr:,.0f}")

            probability = _safe_float(sig.get("probability", 0.0), 0.0)
            idle_cash_ratio = idr_bal / max(trading_equity, 1)
            if (
                sig.get("_app_trend") and
                net_edge_bps >= _APP_TREND_MOMENTUM_NET_EDGE_BPS and
                exec_ctx.get("score", 50.0) >= _APP_TREND_MOMENTUM_EXEC_SCORE and
                probability >= _APP_TREND_MOMENTUM_PROBABILITY and
                idle_cash_ratio >= _APP_TREND_MOMENTUM_IDLE_CASH_PCT
            ):
                original_pos_idr = pos_idr
                pos_idr = min(
                    _APP_TREND_MOMENTUM_MAX_IDR,
                    max(_APP_TREND_MIN_IDR, pos_idr * _APP_TREND_MOMENTUM_SIZE_MULT),
                )
                log.info(
                    f"     APP_TREND momentum size: Rp {original_pos_idr:,.0f} -> Rp {pos_idr:,.0f} "
                    f"(net={net_edge_bps}bps, exec={exec_ctx.get('score', 50.0):.0f}, idle_cash={idle_cash_ratio:.0%})"
                )
            if (
                edge_bps >= HIGH_QUALITY_EDGE_BPS and
                net_edge_bps >= HIGH_QUALITY_NET_EDGE_BPS and
                exec_ctx.get("score", 50.0) >= HIGH_QUALITY_EXEC_SCORE and
                effective_score >= HIGH_QUALITY_SCORE and
                probability >= HIGH_QUALITY_PROBABILITY
            ):
                boost_mult = HIGH_QUALITY_SIZE_BOOST
                if idle_cash_ratio >= IDLE_CASH_SIZE_BOOST_PCT:
                    boost_mult += 0.15
                quality_cap_pct = HIGH_QUALITY_MAX_PCT_FULL if trade_mode == "FULL" else HIGH_QUALITY_MAX_PCT_ALT
                quality_cap_idr = trading_equity * quality_cap_pct
                original_pos_idr = pos_idr
                pos_idr = min(
                    quality_cap_idr,
                    max(HIGH_QUALITY_MIN_IDR, pos_idr * boost_mult),
                )
                log.info(
                    f"     🚀 Quality size: Rp {original_pos_idr:,.0f} → Rp {pos_idr:,.0f} "
                    f"(edge={edge_bps}bps, net={net_edge_bps}bps, idle_cash={idle_cash_ratio:.0%})"
                )

            routed_pos_idr, route_reason = _capital_route_position_size(
                sig.get("symbol", "?"),
                pos_idr,
                trading_equity,
                positions,
                net_edge_bps,
            )
            if routed_pos_idr != pos_idr:
                log.info(f"     🧭 Capital router: Rp {pos_idr:,.0f} → Rp {routed_pos_idr:,.0f} ({route_reason})")
                pos_idr = routed_pos_idr
            elif route_reason != "router_ok":
                log.info(f"     🧭 Capital router: {route_reason}")

            if not PAPER_MODE and pos_idr > idr_bal:
                pos_idr = max(0, idr_bal * 0.995)
            pos_idr = round(pos_idr, 0)
            if pos_idr < 10_000:
                log.info(f"     Blocked: effective size too small after momentum/risk filters (Rp {pos_idr:,.0f})")
                record_decision(sig.get("symbol","?"), "BUY", sig.get("score",0), "SKIPPED",
                                f"Effective size too small after momentum filters: Rp {pos_idr:,.0f}", {}, entry)
                continue

            expected_net_profit_idr = pos_idr * (net_edge_bps / 10000.0)
            if expected_net_profit_idr < MIN_EXPECTED_NET_PROFIT_IDR:
                reason = (
                    f"Expected net profit Rp {expected_net_profit_idr:,.0f} < "
                    f"Rp {MIN_EXPECTED_NET_PROFIT_IDR:,.0f}"
                )
                log.info(f"     ⏸️ {sig.get('symbol','?')} blocked: {reason}")
                record_execution_review(
                    symbol=sig.get("symbol","?"),
                    side="BUY",
                    lane=trade_mode,
                    decision="SKIPPED",
                    score=effective_score,
                    probability=sig.get("probability", 0.0),
                    edge_gross_bps=edge_bps,
                    edge_net_bps=net_edge_bps,
                    fee_drag_bps=net_meta.get("fee_drag_bps", 0),
                    spread_pct=net_meta.get("spread_pct", 0),
                    slippage_pct=net_meta.get("slippage_pct", 0),
                    execution_score=net_meta.get("execution_score", 0),
                    orderbook_imbalance=net_meta.get("orderbook_imbalance", 1.0),
                    quality_flags=net_meta.get("quality_flags", []),
                    reasoning=reason,
                )
                record_decision(sig.get("symbol","?"), "BUY", sig.get("score",0), "SKIPPED", reason, {}, entry)
                continue

            log.info(f"     ✅ Size: Rp {pos_idr:,.0f} | SL: Rp {sl:,.0f} | TP1: Rp {tp.get('tp1',0):,.0f}")
            record_execution_review(
                symbol=sig.get("symbol","?"),
                side="BUY",
                lane=trade_mode,
                decision="TAKEN",
                score=effective_score,
                probability=sig.get("probability", 0.0),
                edge_gross_bps=edge_bps,
                edge_net_bps=net_edge_bps,
                fee_drag_bps=net_meta.get("fee_drag_bps", 0),
                spread_pct=net_meta.get("spread_pct", 0),
                slippage_pct=net_meta.get("slippage_pct", 0),
                execution_score=net_meta.get("execution_score", 0),
                orderbook_imbalance=net_meta.get("orderbook_imbalance", 1.0),
                quality_flags=net_meta.get("quality_flags", []),
                reasoning=f"{edge_notes} | {net_meta.get('notes', 'neutral')}",
            )

            record_decision(
                symbol        = sig.get("symbol","?"),
                signal        = "BUY",
                score         = effective_score,
                action        = "TAKEN",
                reasoning     = (
                    f"[{trade_mode}] {sig.get('reasoning', '')}"
                    if trade_mode != "FULL" else sig.get("reasoning", "")
                ),
                signals_fired = {
                    "RSI":      15 if sig.get("rsi", 50) < 40 else 0,
                    "Volume":   20 if sig.get("volume_ratio", 1) >= 2.3 else 0,
                    "EMA_Trend":15 if sig.get("trend_4h") == "BULLISH" else 0,
                    "MACD":     10 if sig.get("tf_1h",{}).get("macd",{}).get("crossover") else 0,
                    "ADX":       5 if sig.get("tf_1h",{}).get("adx",{}).get("trending") else 0,
                    "Stoch":    10 if sig.get("tf_1h",{}).get("stoch",{}).get("oversold") else 0,
                    "MTF":      15 if sig.get("mtf_confirmed") else 0,
                    "VolDiv":  -12 if sig.get("tf_1h",{}).get("volume_divergence",{}).get("bearish") else
                                 8 if sig.get("tf_1h",{}).get("volume_divergence",{}).get("bullish") else 0,
                },
                entry_price   = entry,
            )

            cooldown_sec = 0 if PAPER_MODE else momentum["cooldown_sec"]
            if metrics.api_errors > 0 or snap.get("snapshot_mode") == "FALLBACK":
                cooldown_sec = max(cooldown_sec, NETWORK_ERROR_BACKOFF_SEC)
            if cooldown_sec > 0:
                log.info(f"     ⏳ Cooldown {cooldown_sec}s before trade...")
                time.sleep(cooldown_sec)

            # Use smart_buy (handles limit order + scale-in automatically)
            result = smart_buy(
                pair            = sig.get("symbol","?") + "IDR",
                entry_price     = entry,
                idr_amount      = pos_idr,
                signal_score    = effective_score,
                reasoning       = (
                    f"[{trade_mode}] {sig.get('reasoning', '')}"
                    if trade_mode != "FULL" else sig.get("reasoning", "")
                ),
                resistance      = resistance,
                near_resistance = near_res,
                tg_notifier     = tg,
            )

            tg.send_trade({
                "pair": sig.get("symbol","?")+"IDR", "type": "BUY",
                "price": entry, "qty": pos_idr/entry if entry else 0,
                "total_idr": pos_idr, "score": effective_score,
                "reasoning": (
                    f"[{trade_mode}] {sig.get('reasoning', '')}"
                    if trade_mode != "FULL" else sig.get("reasoning", "")
                ),
                "stop_loss": sl, "tp1": tp.get("tp1",0),
                "probability": sig.get("probability",0),
            }, result, PAPER_MODE)

            tranches = result.get("pending_tranches", 0)
            if result.get("status") in ("SIMULATED", "EXECUTED") and atr_1h > 0:
                coin_qty_est = pos_idr / entry if entry > 0 else 0
                set_trailing_stop(sig.get("symbol","?"), entry, atr_1h, qty=coin_qty_est)
            log.info(f"     Order: {result.get('status')} | Kind: {result.get('order_kind','MARKET')} | "
                     f"Pending tranches: {tranches}")
        except Exception as e:
            import traceback
            log.error(f"  ❌ Signal processing error for {sig.get('symbol','?')}: {e}\n{traceback.format_exc()}")

    # ── Process SELL Signals & Profit Harvest (v3.0) ────────────
    # Strategy: When in profit + bearish signal → SELL ALL
    #   Split proceeds: Capital (reinvest) + Profit (withdraw at 22:00)
    #
    # Priority order:
    # 1. PROFIT HARVEST: In profit + any bearish signal → sell, split capital/profit
    # 2. SIGNAL SELL: Strong sell signal → sell regardless of profit
    # 3. SMART EXIT: High bearish pressure → sell to prevent losses
    # 4. TIGHTEN: Moderate pressure → lock profit via trailing stop

    for sig in signals:
        sym   = sig.get("symbol", "?").upper()
        if sym not in held:
            continue  # Not holding this coin — nothing to sell

        regime_name = sig.get("regime", {}).get("regime", "UNKNOWN")
        sell_profile = _sell_threshold_profile(regime_name)
        sell_score  = sig.get("sell_score", 0)
        buy_score   = sig.get("score", 0)
        sig_type    = sig.get("signal", "HOLD")

        try:
            coin_qty   = _safe_float(balance.get(sym.lower(), 0))
            coin_price = _lookup_idr_price(sym, prices)
            coin_value = coin_qty * coin_price
            pos_meta = positions_by_symbol.get(sym, {})
            is_legacy_position = bool(pos_meta.get("external_legacy", 0))
            if coin_qty <= 0 or coin_price <= 0:
                continue

            hold_age_min = get_last_buy_age_minutes(sym)
            hold_lock = (
                hold_age_min >= 0 and
                hold_age_min < MIN_HOLD_MINUTES_SIGNAL_SELL
            )

            # ── Path 1: PROFIT HARVEST — In profit + bearish signal ──
            # This is the core strategy: don't let profit evaporate
            harvest = {"should_harvest": False}
            if not hold_lock:
                harvest = profit_harvest_check(
                    sym, coin_qty, coin_price, sell_score, buy_score, sig, tg
                )
            if harvest["should_harvest"]:
                profit_idr = harvest["profit_idr"]
                entry_cost = harvest["entry_cost"]
                reserve    = harvest["profit_reserve"]
                recycle    = harvest["recycle_capital"]
                reason     = harvest["reason"]

                log.info(f"  🌾 PROFIT HARVEST {sym} | "
                         f"Entry: Rp {entry_cost:,.0f} | Value: Rp {coin_value:,.0f} | "
                         f"Profit: Rp {profit_idr:,.0f} ({harvest['profit_pct']:+.1f}%)")
                log.info(f"     📤 Reserve for withdrawal: Rp {reserve:,.0f} | "
                         f"♻️ Recycle capital: Rp {recycle:,.0f}")
                log.info(f"     Reason: {reason}")

                record_decision(sym, "SELL", sell_score, "TAKEN",
                                f"Profit harvest: {reason} | "
                                f"Profit Rp {profit_idr:,.0f}, reserve Rp {reserve:,.0f}",
                                {}, coin_price)
                result = place_order(
                    pair=sym+"IDR", order_type="sell", price=coin_price,
                    coin_qty=coin_qty, signal_score=max(sell_score, 80),
                    reasoning=f"Profit harvest: {reason}",
                    tg_notifier=tg,
                )
                log.info(f"     Harvest sell: {result.get('status')}")
                if result.get("status") == "EXECUTED":
                    _harvest_today_profit += profit_idr

                tg.send(
                    f"🌾 <b>PROFIT HARVEST</b>: {sym}\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━\n"
                    f"Entry cost : Rp {entry_cost:,.0f}\n"
                    f"Sold at    : Rp {coin_value:,.0f}\n"
                    f"Profit     : Rp {profit_idr:,.0f} ({harvest['profit_pct']:+.1f}%)\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━\n"
                    f"📤 Withdraw reserve: Rp {reserve:,.0f}\n"
                    f"♻️ Recycle capital : Rp {recycle:,.0f}\n"
                    f"Sell score: {sell_score} | {reason}\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━\n"
                    f"💡 Capital recycled for next opportunity"
                )
                if result.get("status") == "EXECUTED":
                    remove_trailing_stop(sym)
                else:
                    log.warning(f"     Harvest sell FAILED {sym}: {result.get('error','unknown')}")
                continue

            if (
                is_legacy_position and
                coin_value >= STALE_BAG_VALUE_THRESHOLD_IDR and
                sell_score >= STALE_LEGACY_SOFT_SELL_SCORE and
                sig_type != "BUY"
            ):
                log.info(f"  🧹 LEGACY-REDUCE {sym} | SellScore: {sell_score} | Value: Rp {coin_value:,.0f}")
                result = place_order(
                    pair=sym+"IDR", order_type="sell", price=coin_price,
                    coin_qty=coin_qty, signal_score=max(sell_score, STALE_LEGACY_SOFT_SELL_SCORE),
                    reasoning=f"Legacy reduction: sell_score={sell_score}",
                    tg_notifier=tg,
                )
                log.info(f"     Legacy reduce order: {result.get('status')}")
                if result.get("status") == "EXECUTED":
                    remove_trailing_stop(sym)
                continue

            bot_owned_position = bool(pos_meta.get("bot_owned", 0))
            est_cost_basis = _safe_float(pos_meta.get("estimated_cost_basis_idr", 0), 0.0)
            unrealized_pnl_pct = ((coin_value - est_cost_basis) / est_cost_basis * 100.0) if est_cost_basis > 0 else 0.0
            if (
                (not is_legacy_position) and
                bot_owned_position and
                coin_value >= WEAK_BAG_VALUE_THRESHOLD_IDR and
                sell_score >= WEAK_BOT_SOFT_SELL_SCORE and
                buy_score <= WEAK_BOT_LOW_BUY_SCORE and
                unrealized_pnl_pct <= WEAK_BOT_RED_PNL_PCT and
                sig_type != "BUY" and
                hold_age_min >= WEAK_BAG_MIN_HOLD_MINUTES
            ):
                log.info(
                    f"  ♻️ RECYCLE-WEAK {sym} | PnL={unrealized_pnl_pct:+.2f}% | "
                    f"SellScore: {sell_score} | BuyScore: {buy_score} | Value: Rp {coin_value:,.0f}"
                )
                result = place_order(
                    pair=sym+"IDR", order_type="sell", price=coin_price,
                    coin_qty=coin_qty, signal_score=max(sell_score, WEAK_BOT_SOFT_SELL_SCORE),
                    reasoning=(
                        f"Weak-bag recycle: pnl={unrealized_pnl_pct:+.2f}% "
                        f"sell_score={sell_score} buy_score={buy_score}"
                    ),
                    tg_notifier=tg,
                )
                log.info(f"     Weak recycle order: {result.get('status')}")
                if result.get("status") == "EXECUTED":
                    remove_trailing_stop(sym)
                continue

            # ── Path 2: SIGNAL SELL — explicit SELL + decent sell score ──
            if hold_lock:
                log.info(
                    f"  ⏸️ SELL cooldown {sym} | hold {hold_age_min:.0f}m < "
                    f"{MIN_HOLD_MINUTES_SIGNAL_SELL}m"
                )
            elif sig_type == "SELL" and sell_score >= sell_profile["signal_min"]:
                log.info(f"  🔴 SIGNAL-SELL {sym} | SellScore: {sell_score} | BuyScore: {buy_score} | "
                         f"Qty: {coin_qty} | Value: Rp {coin_value:,.0f}")
                record_decision(sym, "SELL", sell_score, "TAKEN",
                                sig.get("reasoning", "Signal-based sell"),
                                {}, coin_price)
                result = place_order(
                    pair=sym+"IDR", order_type="sell", price=coin_price,
                    coin_qty=coin_qty, signal_score=sell_score,
                    reasoning=f"Auto-sell: SELL signal (sell_score={sell_score})",
                    tg_notifier=tg,
                )
                log.info(f"     SELL order: {result.get('status')}")
                if result.get("status") == "EXECUTED":
                    tg.send_sell_signal_exit(sym, sell_score, buy_score,
                                             sig.get("reasoning", "Bearish signals detected"))
                    remove_trailing_stop(sym)
                else:
                    log.warning(f"     SIGNAL-SELL FAILED {sym}: {result.get('error','unknown')}")
                continue

            # ── Path 3: SMART EXIT — high bearish pressure ───────────
            if (not hold_lock) and sell_score >= sell_profile["smart_exit_min"]:
                log.info(f"  🔴 SMART-EXIT {sym} | SellScore: {sell_score} (high bearish) | "
                         f"BuyScore: {buy_score} | Value: Rp {coin_value:,.0f}")
                record_decision(sym, "SELL", sell_score, "TAKEN",
                                f"Smart exit: sell_score={sell_score} (bearish pressure)",
                                {}, coin_price)
                result = place_order(
                    pair=sym+"IDR", order_type="sell", price=coin_price,
                    coin_qty=coin_qty, signal_score=sell_score,
                    reasoning=f"Smart exit: bearish pressure sell_score={sell_score}",
                    tg_notifier=tg,
                )
                log.info(f"     Smart exit order: {result.get('status')}")
                if result.get("status") == "EXECUTED":
                    tg.send_sell_signal_exit(sym, sell_score, buy_score,
                                             f"Bearish pressure (sell_score={sell_score})")
                    remove_trailing_stop(sym)
                else:
                    log.warning(f"     SMART-EXIT FAILED {sym}: {result.get('error','unknown')}")
                continue

            # ── Path 4: TIGHTEN — moderate bearish → lock profits ────
            if (not hold_lock) and sell_score >= sell_profile["tighten_min"]:
                log.info(f"  ⚠️ {sym} bearish pressure (sell_score={sell_score}) — tightening trail")
                trail_result = check_trailing_stop(sym, coin_price, qty=coin_qty)
                if trail_result.get("exists") and not trail_result.get("profit_locked"):
                    pnl_pct = trail_result.get("pnl_pct", 0)
                    if pnl_pct > 0:
                        from aria_risk import _trailing_stops
                        ts = _trailing_stops.get(sym)
                        if ts:
                            ts.profit_locked = True
                            log.info(f"  🔒 Force profit lock on {sym} (sell_score={sell_score})")
                            tg.send_profit_lock(sym, trail_result.get("peak_profit_idr", 0),
                                                trail_result.get("trail_level", 0))

            # ── Path 5: Low pressure — monitor ──────────────────────
            elif sell_score > 0:
                log.debug(f"  📊 {sym} sell_score={sell_score} (low) — monitoring")

        except Exception as e:
            import traceback
            log.error(f"  ❌ SELL processing error for {sym}: {e}\n{traceback.format_exc()}")

    # ── DCA (Dollar Cost Averaging) ──────────────────────────
    if _DCA_AVAILABLE and DCA_ENABLED:
        try:
            fg_label = fg.get("label", "Neutral")
            dca_buys = execute_dca_cycle(
                prices_snap=prices,
                fg_label=fg_label,
                place_order_fn=place_order if AUTO_TRADE and not PAPER_MODE else None,
                tg_notifier=tg,
            )
            if dca_buys:
                log.info(f"  💰 DCA executed: {len(dca_buys)} buy(s)")
                for db in dca_buys:
                    log.info(f"     DCA {db['symbol']}: Rp {db['amount_idr']:,.0f} "
                             f"@ Rp {db['price']:,.0f} | F&G: {db['fg_label']} (x{db['fg_mult']:.2f})")
        except Exception as e:
            log.warning(f"  DCA cycle error: {e}")

    # ── Grid Trading ──────────────────────────────────────────
    if _GRID_AVAILABLE and GRID_ENABLED:
        try:
            # Build regime map from signals
            regime_map = {}
            for sig in signals:
                sym = sig.get("symbol", "")
                regime_map[sym] = sig.get("regime", {}).get("regime", "UNKNOWN")

            grid_result = auto_manage_grids(
                prices_snap=prices,
                regime_map=regime_map,
                place_order_fn=place_order if AUTO_TRADE and not PAPER_MODE else None,
                tg_notifier=tg,
            )
            new_g = len(grid_result.get("new_grids", []))
            rebal = len(grid_result.get("rebalanced", []))
            fills = len(grid_result.get("fills", []))
            if new_g or rebal or fills:
                log.info(f"  📊 Grid: {new_g} new | {rebal} rebalanced | {fills} fills")
        except Exception as e:
            log.warning(f"  Grid cycle error: {e}")

    # ── Viral Alerts ─────────────────────────────────────────
    for v in viral[:3]:
        if v["viral_score"] >= 70 and not v["rug_risk"]:
            tg.send(
                f"🦠 <b>VIRAL ALERT</b>: {v['symbol']}\n"
                f"Score: {v['viral_score']}/100 | Δ+{v.get('price_change',0):.1f}%\n"
                f"Risk: {v['risk_level']} | ⚠️ Manual check dulu!"
            )

    save_signals_to_db(signals)

    # ── Telegram Scan Summary (v2.5) ─────────────────────────
    try:
        tg.send_scan_summary(
            scan_num=run_scan_cycle.count - 1,
            summary=summ,
            fg=fg,
            cb_mode=cb["mode"],
            held=held,
            top_coins=signals,
        )
    except Exception as e:
        log.debug(f"  Scan summary TG error: {e}")

    # ── Record metrics ───────────────────────────────────────
    metrics.coins_scanned = summ.get("total_scanned", len(signals))
    metrics.signals_found = summ.get("buy_signals", 0) + summ.get("sell_signals", 0)
    metrics.buy_signals   = summ.get("buy_confirmed", 0)
    metrics.flush_to_db()
    log.info(f"  \u23f1\ufe0f Scan complete in {metrics.duration:.1f}s | "
             f"{metrics.coins_scanned} coins | {metrics.buy_signals} buys")
    heartbeat(run_scan_cycle.count)
    upsert_intraday_profit_snapshot()
    try:
        attr = reconcile_trade_attributions(lookback_days=5)
        if attr.get("created", 0):
            log.info(f"  Learning attribution: +{attr['created']} matched round-trip(s)")
    except Exception as e:
        log.debug(f"  Learning attribution skipped: {e}")

    # ── Reactive Engine stats ─────────────────────────
    if _REACTIVE_AVAILABLE:
        try:
            rx = get_reactive_engine()
            if rx:
                rx_stats = rx.get_stats()
                ticks = rx_stats.get("ticks_processed", 0)
                trail_trg = rx_stats.get("trailing_triggered", 0)
                grid_fills = rx_stats.get("grid_fills", 0)
                sig_moves = rx_stats.get("significant_moves", 0)
                if ticks > 0:
                    log.info(f"  ⚡ Reactive: {ticks} ticks | {trail_trg} trail triggers | "
                             f"{grid_fills} grid fills | {sig_moves} significant moves")
                # Reset reference prices so next cycle detects moves from current levels
                rx.reset_reference_prices()
        except Exception:
            pass

    # ── Error pattern detection ───────────────────────
    if _STRUCTURED_LOGGING:
        try:
            check_error_patterns(tg)
            slog.info(f"Scan #{run_scan_cycle.count - 1} completed",
                      extra={"duration_s": metrics.duration,
                             "buy_signals": metrics.buy_signals,
                             "coins": metrics.coins_scanned})
        except Exception:
            pass

run_scan_cycle.count = 1

# ── Daily Jobs ────────────────────────────────────────────────
# ── Profit Check & Withdrawal Alert ──────────────────────────
def run_profit_check_and_withdrawal_alert(tg: TelegramNotifier):
    """Daily profit P&L check at 22:00 WIB. Includes harvest profit tracking."""
    global _harvest_today_profit
    from datetime import datetime, timezone, timedelta
    today_str = datetime.now(timezone(timedelta(hours=7))).strftime("%Y-%m-%d")
    try:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        # Sum today's realized trades (BUY negative, SELL positive)
        cur.execute("""
            SELECT type, COALESCE(SUM(total_idr), 0)
            FROM trades
            WHERE DATE(timestamp) = ? AND status != 'FAILED'
            GROUP BY type
        """, (today_str,))
        rows = dict(cur.fetchall())
        sold = rows.get("SELL", 0)
        bought = rows.get("BUY", 0)
        realized_pnl = sold - bought
        # Count trades
        cur.execute("SELECT COUNT(*) FROM trades WHERE DATE(timestamp) = ?", (today_str,))
        trade_count = cur.fetchone()[0]

        # Count harvest sells specifically
        cur.execute("""
            SELECT COUNT(*), COALESCE(SUM(total_idr), 0) FROM trades
            WHERE DATE(timestamp) = ? AND type = 'SELL'
            AND reasoning LIKE '%harvest%' AND status != 'FAILED'
        """, (today_str,))
        harvest_row = cur.fetchone()
        harvest_count = harvest_row[0] if harvest_row else 0
        harvest_sold = harvest_row[1] if harvest_row else 0

        conn.close()

        withdraw_amt = 0
        if realized_pnl >= PROFIT_TARGET:
            withdraw_amt = realized_pnl * (WITHDRAWAL_PCT / 100)
            emoji = "🎯"
            status = "TARGET HIT ✅"
        elif realized_pnl > 0:
            emoji = "📊"
            status = f"Progress {realized_pnl/PROFIT_TARGET*100:.0f}%"
        else:
            emoji = "📉"
            status = "No profit yet"

        msg = (
            f"{emoji} <b>Daily P&L Report</b> ({today_str})\n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"Trades today: {trade_count}\n"
            f"Bought: Rp {bought:,.0f}\n"
            f"Sold  : Rp {sold:,.0f}\n"
            f"Realized P&L: Rp {realized_pnl:+,.0f}\n"
            f"Target: Rp {PROFIT_TARGET:,.0f} | {status}\n"
        )
        if harvest_count > 0:
            msg += (
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"🌾 Harvest sells: {harvest_count}\n"
                f"🌾 Harvest total: Rp {harvest_sold:,.0f}\n"
            )
        if withdraw_amt > 0:
            msg += (
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"💰 <b>WITHDRAW {WITHDRAWAL_PCT:.0f}% = Rp {withdraw_amt:,.0f}</b>\n"
                f"♻️ Capital for trading: Rp {realized_pnl - withdraw_amt:,.0f}\n"
                f"📋 Please withdraw manually from Indodax\n"
            )
        elif realized_pnl > 0:
            msg += (
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"💡 Below target — all profit stays as trading capital\n"
            )
        tg.send(msg)
        log.info(f"  💰 Daily P&L: Rp {realized_pnl:+,.0f} | {status} | "
                 f"Harvests: {harvest_count}")

        # ── Save daily profit report to DB ──────────────────────
        try:
            conn2 = sqlite3.connect(DB_PATH)
            cur2 = conn2.cursor()
            # Create tables if needed
            cur2.execute("""CREATE TABLE IF NOT EXISTS aria_capital (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                capital_idr REAL NOT NULL, reason TEXT,
                timestamp TEXT DEFAULT CURRENT_TIMESTAMP)""")
            cur2.execute("""CREATE TABLE IF NOT EXISTS profit_daily (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date TEXT UNIQUE, total_asset_idr REAL, capital_idr REAL,
                profit_idr REAL, withdrawn_idr REAL DEFAULT 0,
                trades_count INTEGER DEFAULT 0, note TEXT,
                timestamp TEXT DEFAULT CURRENT_TIMESTAMP)""")

            # Get current capital from DB (or funded-capital fallback)
            cur2.execute("SELECT capital_idr FROM aria_capital ORDER BY id DESC LIMIT 1")
            cap_row = cur2.fetchone()
            if cap_row:
                current_capital = cap_row[0]
            else:
                funded_cap = get_account_funded_capital_idr()
                current_capital = float(funded_cap.get("net_deposit_idr", CAPITAL) or CAPITAL)

            # Get total asset value from Indodax balance
            total_asset = current_capital + realized_pnl

            # Save daily profit record (upsert)
            cur2.execute("""INSERT INTO profit_daily (date, total_asset_idr, capital_idr, profit_idr, withdrawn_idr, trades_count, note)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(date) DO UPDATE SET
                    total_asset_idr=excluded.total_asset_idr,
                    capital_idr=excluded.capital_idr,
                    profit_idr=excluded.profit_idr,
                    withdrawn_idr=excluded.withdrawn_idr,
                    trades_count=excluded.trades_count,
                    note=excluded.note,
                    timestamp=CURRENT_TIMESTAMP
            """, (today_str, total_asset, current_capital, realized_pnl,
                  withdraw_amt, trade_count, status))

            # Update capital if withdrawal happens
            if withdraw_amt > 0:
                new_capital = total_asset - withdraw_amt
                cur2.execute("INSERT INTO aria_capital (capital_idr, reason) VALUES (?, ?)",
                             (new_capital, f"post-withdrawal {today_str}"))
                log.info(f"  💳 Capital updated: Rp {current_capital:,.0f} → Rp {new_capital:,.0f} "
                         f"(withdrew Rp {withdraw_amt:,.0f})")

            conn2.commit()
            conn2.close()
        except Exception as e:
            log.warning(f"  ⚠️ Failed to save profit report: {e}")

        # Reset daily harvest counter
        _harvest_today_profit = 0.0

    except Exception as e:
        log.warning(f"Profit check error: {e}")


def upsert_intraday_profit_snapshot(force: bool = False):
    """
    Persist a lightweight intraday equity snapshot so the dashboard/API keep
    reflecting current VPS state between nightly P&L jobs and across restarts.
    """
    global _last_profit_snapshot_ts

    now_ts = time.time()
    if not force and now_ts - _last_profit_snapshot_ts < max(60, PROFIT_SNAPSHOT_MIN_INTERVAL_SEC):
        return

    try:
        snap = get_live_equity_snapshot()
        funded_capital = _safe_float(snap.get("funded_capital_idr", CAPITAL), CAPITAL)
        trading_equity = _safe_float(snap.get("live_equity_idr", funded_capital), funded_capital)
        today_str = now_wib().strftime("%Y-%m-%d")

        conn2 = sqlite3.connect(DB_PATH)
        cur2 = conn2.cursor()
        cur2.execute("""CREATE TABLE IF NOT EXISTS aria_capital (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            capital_idr REAL NOT NULL, reason TEXT,
            timestamp TEXT DEFAULT CURRENT_TIMESTAMP)""")
        cur2.execute("""CREATE TABLE IF NOT EXISTS profit_daily (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT UNIQUE, total_asset_idr REAL, capital_idr REAL,
            profit_idr REAL, withdrawn_idr REAL DEFAULT 0,
            trades_count INTEGER DEFAULT 0, note TEXT,
            timestamp TEXT DEFAULT CURRENT_TIMESTAMP)""")

        cur2.execute(
            "SELECT withdrawn_idr FROM profit_daily WHERE date=?",
            (today_str,),
        )
        row = cur2.fetchone()
        existing_withdrawn = _safe_float(row[0], 0.0) if row else 0.0

        cur2.execute(
            """
            SELECT COUNT(*)
            FROM trades
            WHERE status='EXECUTED'
              AND substr(datetime(timestamp, '+7 hours'), 1, 10)=?
            """,
            (today_str,),
        )
        trade_count = int((cur2.fetchone() or [0])[0] or 0)

        profit_idr = round(trading_equity - funded_capital, 0)
        note = (
            "Intraday equity snapshot"
            if existing_withdrawn <= 0
            else "Intraday equity snapshot (withdrawal preserved)"
        )

        cur2.execute(
            """
            INSERT INTO profit_daily
                (date, total_asset_idr, capital_idr, profit_idr, withdrawn_idr, trades_count, note)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(date) DO UPDATE SET
                total_asset_idr=excluded.total_asset_idr,
                capital_idr=excluded.capital_idr,
                profit_idr=excluded.profit_idr,
                withdrawn_idr=excluded.withdrawn_idr,
                trades_count=excluded.trades_count,
                note=excluded.note,
                timestamp=CURRENT_TIMESTAMP
            """,
            (
                today_str,
                trading_equity,
                funded_capital,
                profit_idr,
                existing_withdrawn,
                trade_count,
                note,
            ),
        )
        conn2.commit()
        conn2.close()
        _last_profit_snapshot_ts = now_ts
    except Exception as e:
        log.debug(f"Intraday profit snapshot skipped: {e}")

# ── 22:00 Sell All Positions & Pause Trading ─────────────────
def run_nightly_liquidation(tg: TelegramNotifier):
    """
    22:00 WIB: Sell ALL coin positions at market price.
    Then pause trading until 23:00 WIB for user's withdrawal window.
    """
    global _trading_paused
    from datetime import datetime, timezone, timedelta
    from aria_trader import (get_balance, get_open_orders, cancel_order,
                             place_order)
    from aria_market import get_indodax_ticker

    log.info("🔴 ═══ 22:00 NIGHTLY LIQUIDATION START ═══")
    _trading_paused = True
    log.info("  ⏸️  Trading PAUSED — withdrawal window open")

    sold_positions = []
    failed_positions = []
    total_sold_idr = 0

    try:
        # Step 1: Cancel ALL open orders first (free up frozen balance)
        open_orders = get_open_orders()
        cancelled = 0
        for order in open_orders:
            try:
                oid = order.get("order_id", "?")
                pair = order.get("pair", "")
                otype = order.get("type", "buy")
                res = cancel_order(oid, pair, otype)
                if res.get("status") == "CANCELLED":
                    cancelled += 1
                    log.info(f"  ❌ Cancelled order #{oid} ({pair} {otype})")
                time.sleep(0.5)  # Small delay between cancels
            except Exception as e:
                log.warning(f"  ⚠️ Failed to cancel order {order}: {e}")
        if cancelled > 0:
            log.info(f"  ✅ Cancelled {cancelled} open orders")
            time.sleep(2)  # Wait for balances to update after cancels

        # Step 2: Get current balances (after cancels)
        bal = get_balance()
        if "error" in bal:
            log.error(f"  ❌ Cannot get balance: {bal['error']}")
            tg.send("🔴 <b>22:00 Liquidation FAILED</b>\nCannot read balance!")
            return

        # Step 3: Sell every coin with balance > minimum
        MIN_SELL_IDR = 10_000  # Indodax minimum order
        coins_to_sell = []
        for coin, qty in bal.items():
            if coin in ("source", "server_time", "idr", "error"):
                continue
            if not isinstance(qty, (int, float)) or qty <= 0:
                continue
            coins_to_sell.append((coin, qty))

        log.info(f"  📋 Found {len(coins_to_sell)} coins with balance")

        for coin, qty in coins_to_sell:
            pair = f"{coin}_idr"
            try:
                # Get current market price
                ticker = get_indodax_ticker(f"{coin}idr")
                if not ticker or ticker.get("last", 0) <= 0:
                    log.warning(f"  ⚠️ No price for {coin}, skipping")
                    failed_positions.append(f"{coin}: no price data")
                    continue

                market_price = ticker["last"]
                est_value = qty * market_price

                if est_value < MIN_SELL_IDR:
                    log.info(f"  ⏭️  {coin}: Rp {est_value:,.0f} < min, skip")
                    continue

                # Market sell
                log.info(f"  🔴 SELLING {coin}: {qty} @ Rp {market_price:,.0f} "
                         f"(~Rp {est_value:,.0f})")
                result = place_order(
                    pair=pair,
                    order_type="sell",
                    price=market_price,
                    coin_qty=qty,
                    reasoning="nightly_liquidation_22:00",
                    tg_notifier=tg,
                    use_limit=False,  # Market order
                )

                if result.get("status") == "EXECUTED":
                    sold_positions.append(f"{coin.upper()}: Rp {est_value:,.0f}")
                    total_sold_idr += est_value
                    log.info(f"  ✅ SOLD {coin}: {result}")
                else:
                    err = result.get("error", "unknown")
                    failed_positions.append(f"{coin}: {err}")
                    log.warning(f"  ❌ FAILED to sell {coin}: {err}")

                time.sleep(1.5)  # Delay between sells to avoid 429

            except Exception as e:
                failed_positions.append(f"{coin}: {str(e)}")
                log.warning(f"  ❌ Error selling {coin}: {e}")
                time.sleep(1)

        # Step 4: Send Telegram summary
        msg = (
            f"🔴 <b>22:00 Nightly Liquidation</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"Cancelled orders: {cancelled}\n"
            f"Positions sold: {len(sold_positions)}\n"
            f"Total sold: ~Rp {total_sold_idr:,.0f}\n"
        )
        if sold_positions:
            msg += "\n".join(f"  ✅ {p}" for p in sold_positions) + "\n"
        if failed_positions:
            msg += f"\n⚠️ Failed ({len(failed_positions)}):\n"
            msg += "\n".join(f"  ❌ {f}" for f in failed_positions) + "\n"
        msg += (
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"⏸️ <b>Trading PAUSED until 23:00 WIB</b>\n"
            f"💰 Withdraw now if you want!\n"
            f"♻️ At 23:00, trading resumes with remaining capital\n"
        )
        tg.send(msg)
        log.info(f"🔴 ═══ LIQUIDATION DONE: sold {len(sold_positions)}, "
                 f"failed {len(failed_positions)}, ~Rp {total_sold_idr:,.0f} ═══")

    except Exception as e:
        log.error(f"❌ Nightly liquidation error: {e}")
        tg.send(f"🔴 <b>Liquidation error</b>: {e}")


# ── 23:00 Resume Trading ────────────────────────────────────

def run_session_learning_loop(tg: TelegramNotifier, claude):
    """End-session learning loop: reconcile outcomes, summarize lessons, persist report."""
    try:
        rec = reconcile_decision_outcomes(14)
        acc = calc_signal_accuracy(30)
        summ = get_today_summary()
        deployment = get_deployment_metrics()
        api_metrics = get_api_anomaly_score(1)
        tuning = compute_auto_tuning_state(3)
        summ["deployment"] = deployment
        summ["api_anomaly"] = api_metrics
        summ["auto_tuning"] = tuning
        apply_runtime_auto_tuning(tuning)
        points = generate_session_learning_points(summ, acc)
        report = generate_daily_report(
            acc, summ, claude,
            deployment_metrics=deployment,
            api_metrics=api_metrics,
            auto_tuning=tuning,
        )
        save_report_to_db(
            report, summ,
            deployment_metrics=deployment,
            api_metrics=api_metrics,
            auto_tuning=tuning,
        )
        tg.send(
            "?? <b>Session Learning Loop</b>\n"
            f"Outcomes updated: {rec.get('updated', 0)}\n"
            f"Trades today: {summ.get('total_trades', 0)} | Win rate: {summ.get('win_rate', 0)}%\n"
            f"Deployment: {deployment.get('deployment_ratio_pct', 0)}% | "
            f"API anomaly: {api_metrics.get('score', 0)}/100\n"
            f"Tuning: {tuning.get('action', 'HOLD')} "
            f"(BUY>={tuning.get('buy_score_threshold', '-')}, "
            f"CONF>={tuning.get('min_confidence_score', '-')}, "
            f"P>={tuning.get('min_probability', '-')})\n"
            "??\n"
            f"{points}"
        )
        log.info(
            f"  ?? Session learning completed | updated={rec.get('updated',0)} "
            f"| trades={summ.get('total_trades',0)} | win_rate={summ.get('win_rate',0)}% "
            f"| deploy={deployment.get('deployment_ratio_pct', 0)}% "
            f"| anomaly={api_metrics.get('score', 0)} | tuning={tuning.get('action', 'HOLD')}"
        )
    except Exception as e:
        log.warning(f"Session learning loop error: {e}")


def run_end_session_bundle(tg: TelegramNotifier, claude):
    """Single coordinated 22:00 workflow to prevent stack overlap."""
    run_profit_check_and_withdrawal_alert(tg)
    run_nightly_liquidation(tg)
    run_session_learning_loop(tg, claude)

def run_resume_trading(tg: TelegramNotifier):
    """
    23:00 WIB: Resume trading after withdrawal window.
    Recalculate capital from current IDR balance.
    """
    global _trading_paused
    from datetime import datetime, timezone, timedelta
    from aria_trader import get_balance

    log.info("🟢 ═══ 23:00 RESUME TRADING ═══")
    _trading_paused = False

    try:
        # Get current IDR balance (whatever remains after user's withdrawal)
        bal = get_balance()
        current_idr = bal.get("idr", 0)

        # Update capital in DB
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("""CREATE TABLE IF NOT EXISTS aria_capital (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            capital_idr REAL NOT NULL, reason TEXT,
            timestamp TEXT DEFAULT CURRENT_TIMESTAMP)""")
        cur.execute("INSERT INTO aria_capital (capital_idr, reason) VALUES (?, ?)",
                    (current_idr, f"post-withdrawal-window {datetime.now(timezone(timedelta(hours=7))).strftime('%Y-%m-%d')}"))
        conn.commit()
        conn.close()

        msg = (
            f"🟢 <b>23:00 Trading Resumed!</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"💰 Current IDR: Rp {current_idr:,.0f}\n"
            f"♻️ Capital updated for new session\n"
            f"🤖 ARIA is now trading with Rp {current_idr:,.0f}\n"
        )
        tg.send(msg)
        log.info(f"  🟢 Trading resumed! Capital = Rp {current_idr:,.0f}")

    except Exception as e:
        # Even if capital update fails, still resume trading
        _trading_paused = False
        log.error(f"  ❌ Resume trading error: {e}")
        tg.send(f"🟢 Trading resumed (capital update error: {e})")


# ── Portfolio Consolidation ──────────────────────────────────
def run_portfolio_consolidation(tg: TelegramNotifier):
    """Sell tiny positions (< Rp 10K) to free IDR. Runs once at startup."""
    try:
        bal = get_balance()
        stuck = []
        sellable = []
        for coin, info in bal.items():
            if coin == "idr" or not isinstance(info, dict):
                continue
            val_idr = info.get("value_idr", 0)
            if 0 < val_idr < 10000:
                stuck.append(f"{coin.upper()}: Rp {val_idr:,.0f}")
            elif 10000 <= val_idr < 20000:
                sellable.append(coin)

        if stuck:
            log.info(f"  📦 Stuck positions (< Rp 10K min): {', '.join(stuck)}")

        if sellable:
            msg = f"📦 <b>Consolidation</b>: {len(sellable)} tiny positions to sell\n"
            for coin in sellable:
                msg += f"  • {coin.upper()}: ~Rp {bal[coin].get('value_idr',0):,.0f}\n"
            tg.send(msg)
            log.info(f"  📦 Consolidation candidates: {', '.join(s.upper() for s in sellable)}")

        if stuck and not sellable:
            tg.send(f"📦 {len(stuck)} stuck positions below Rp 10K minimum:\n" + "\n".join(stuck))
    except Exception as e:
        log.warning(f"Consolidation check error: {e}")

def run_daily_report(tg: TelegramNotifier, claude, analytics_cache: dict):
    log.info("📋 Daily report...")
    rec    = reconcile_decision_outcomes(7)
    if rec.get("updated", 0) > 0:
        log.info(f"  🧠 Decision outcomes reconciled: {rec['updated']} updated")
    acc    = calc_signal_accuracy(30)
    summ   = get_today_summary()
    deployment = get_deployment_metrics()
    api_metrics = get_api_anomaly_score(1)
    tuning = compute_auto_tuning_state(3)
    summ["deployment"] = deployment
    summ["api_anomaly"] = api_metrics
    summ["auto_tuning"] = tuning
    apply_runtime_auto_tuning(tuning)
    report = generate_daily_report(
        acc, summ, claude,
        deployment_metrics=deployment,
        api_metrics=api_metrics,
        auto_tuning=tuning,
    )
    save_report_to_db(
        report, summ,
        deployment_metrics=deployment,
        api_metrics=api_metrics,
        auto_tuning=tuning,
    )
    tg.send_daily_report(report)

    # ── Log rotation (cleanup old structured logs) ────
    if _STRUCTURED_LOGGING:
        try:
            deleted = rotate_logs()
            if deleted > 0:
                log.info(f"  🗑️ Log rotation: {deleted} old entries removed")
        except Exception:
            pass

def run_weekly_analytics(tg: TelegramNotifier, analytics_cache: dict):
    log.info("📊 Generating performance analytics + auto-adjust...")
    try:
        # Sync live fills first so analytics uses real exchange data
        synced = sync_live_fills_to_db()
        if synced:
            log.info(f"  🔄 Synced {len(synced)} new live fills before analytics")

        analytics = generate_analytics_report(ANALYTICS_DAYS)
        analytics_cache.update(analytics)
        tg.send_analytics(analytics)

        # Auto-adjust risk% based on rolling performance
        adj = auto_adjust_risk(analytics)
        analytics_cache["auto_adjust"] = adj
        if adj["action"] != "HOLD":
            log.info(f"  🔄 Auto-adjust: {adj['action']} | {adj['reason']}")
            tg.send_auto_adjust(adj)
        else:
            log.info(f"  ✅ Risk% unchanged: {adj['effective_risk_pct']}%")

        # Edge degradation alert
        rolling = analytics.get("rolling", {})
        if rolling.get("status") == "EDGE_DEGRADED":
            tg.send(f"⚠️ <b>EDGE DEGRADED</b>\n{rolling.get('recommendation','')}")

        log.info(f"  Grade: {analytics.get('grade','?')} | "
                 f"Sharpe: {analytics.get('sharpe','?')} | "
                 f"Risk mult: {adj['new_multiplier']:.1%}")
    except Exception as e:
        log.warning(f"Analytics error: {e}")

# ── Main ──────────────────────────────────────────────────────
def main():
    log.info(
        "Config bootstrap | source=%s | env_file=%s | exists=%s | profile=%s | paper=%s | auto_trade=%s",
        ENV_BOOTSTRAP["source"],
        ENV_BOOTSTRAP["env_file"],
        ENV_BOOTSTRAP["exists"],
        TRADING_PROFILE,
        PAPER_MODE,
        AUTO_TRADE,
    )
    rp_sum   = get_risk_profile_summary()
    startup_prices = {}
    try:
        startup_prices = (get_full_market_snapshot() or {}).get("prices", {}) or {}
    except Exception:
        startup_prices = {}
    capital_ctx = _resolve_live_capital_context(prices=startup_prices)
    account_capital = _safe_float(capital_ctx.get("funded_capital_idr", CAPITAL), CAPITAL)
    trading_equity = _safe_float(capital_ctx.get("trading_equity_idr", account_capital), account_capital)
    mode_tag = "📝 PAPER" if PAPER_MODE else "🔴 LIVE"
    auto_tag = "🤖 AUTO" if AUTO_TRADE else "👤 MANUAL"
    wf_tag = "WF" if _WORKFLOW_AVAILABLE else "—"
    mi_tag = "MI" if _MI_AVAILABLE else "—"
    sl_tag = "SL" if _STRUCTURED_LOGGING else "—"
    dca_tag = "DCA" if (_DCA_AVAILABLE and DCA_ENABLED) else "—"
    grid_tag = "GRID" if (_GRID_AVAILABLE and GRID_ENABLED) else "—"
    ws_tag = "WS" if (_WS_AVAILABLE and WS_ENABLED) else "—"
    rx_tag = "RX" if (_REACTIVE_AVAILABLE and _WS_AVAILABLE and WS_ENABLED) else "—"
    arch_mode = "REACTIVE+PERIODIC" if (_WS_AVAILABLE and WS_ENABLED) else "PERIODIC-ONLY"
    print("\n" + "═"*58)
    print(f"  🤖 ARIA AI Trading Agent v2.5 | Antigravity")
    print(f"  Mode     : {mode_tag} | Trade: {auto_tag}")
    print(f"  Arch     : {arch_mode}")
    print(f"  Profile  : {rp_sum['profile']} | Risk: {rp_sum['effective_risk_pct']}%")
    print(f"  Capital  : Rp {account_capital:,.0f} funded | Rp {trading_equity:,.0f} trading")
    print(f"  Scan     : Every {PEAK_SCAN_INTERVAL} min peak / {OFFPEAK_SCAN_INTERVAL} min off-peak | WS: real-time")
    print(f"  Modules  : [{wf_tag}] WF | [{mi_tag}] MI | [{sl_tag}] SL | [{dca_tag}] DCA | [{grid_tag}] Grid")
    print(f"  Realtime : [{ws_tag}] WS | [{rx_tag}] Reactive")
    print("═"*58 + "\n")

    if not os.path.exists(".env"):
        print("⚠️  Jalankan: python aria_setup.py\n")
        sys.exit(1)

    init_db()
    try:
        ensure_learning_db()
    except Exception as e:
        log.warning(f"Learning DB bootstrap skipped: {e}")

    # ── Initialize DCA ────────────────────────────────────
    if _DCA_AVAILABLE:
        try:
            init_dca_tables()
            setup_dca_from_config()
            if DCA_ENABLED:
                dca_perf = get_dca_performance()
                log.info(f"DCA module ready: {len(dca_perf)} active schedules")
            else:
                log.info("DCA module loaded (disabled — set DCA_ENABLED=true in .env)")
        except Exception as e:
            log.warning(f"DCA init error: {e}")

    # ── Initialize Grid Trading ─────────────────────────────
    if _GRID_AVAILABLE:
        try:
            init_grid_tables()
            if GRID_ENABLED:
                active_grids = get_active_grids()
                log.info(f"Grid module ready: {len(active_grids)} active grids")
            else:
                log.info("Grid module loaded (disabled — set GRID_ENABLED=true in .env)")
        except Exception as e:
            log.warning(f"Grid init error: {e}")

    tg     = TelegramNotifier(TG_TOKEN, TG_CHAT_ID)
    claude = get_claude_client()

    analytics_cache = {}
    try:
        from aria_analytics import get_latest_analytics
        analytics_cache = get_latest_analytics() or {}
    except Exception as e:
        log.warning(f"Analytics cache load: {e}")

    # ── Initialize Workflow Engine ─────────────────────
    workflow_engine = None
    if _WORKFLOW_AVAILABLE:
        try:
            registry = WorkflowRegistry()
            workflow_engine = WorkflowEngine(registry, tg_notifier=tg)

            # Register workflows
            registry.register(
                name="scan_cycle",
                handler=lambda **kw: run_scan_cycle(
                    tg=tg, claude=claude,
                    analytics_cache=analytics_cache,
                    workflow_engine=workflow_engine),
                schedule_desc=f"every {PEAK_SCAN_INTERVAL} min peak / {OFFPEAK_SCAN_INTERVAL} min off-peak",
                timeout_sec=int(os.getenv("WORKFLOW_SCAN_TIMEOUT_SEC", "120")),
                max_retries=int(os.getenv("WORKFLOW_MAX_RETRIES", "2")),
            )
            registry.register(
                name="daily_report",
                handler=lambda **kw: run_daily_report(tg, claude, analytics_cache),
                schedule_desc=f"daily at {REPORT_HOUR:02d}:00 WIB",
                timeout_sec=int(os.getenv("WORKFLOW_REPORT_TIMEOUT_SEC", "60")),
                max_retries=1,
            )
            registry.register(
                name="weekly_analytics",
                handler=lambda **kw: run_weekly_analytics(tg, analytics_cache),
                schedule_desc="Sunday 08:00 WIB",
                timeout_sec=120,
                max_retries=1,
            )
            log.info("Workflow engine initialized with 3 workflows")
        except Exception as e:
            log.warning(f"Workflow engine init failed: {e}")
            workflow_engine = None

    # ── Initialize Market Intelligence ─────────────────
    if _MI_AVAILABLE:
        try:
            mi = MarketIntelligence()
            log.info(f"Market Intelligence engine ready (MI_ENABLED={mi.enabled})")
        except Exception as e:
            log.warning(f"MI init: {e}")

    # ── Initialize Reactive Engine (event-driven) ──────────
    reactive = None
    if _REACTIVE_AVAILABLE and _WS_AVAILABLE and WS_ENABLED:
        try:
            # Define fast signal callback for significant price moves
            def _on_significant_move(pair, pct_change, direction):
                """Called by ReactiveEngine when price moves > threshold.
                v2.5b: Now logs + can trigger early scan on big moves."""
                symbol = pair.replace("idr", "").upper()
                log.info(f"  ⚡ Fast signal: {symbol} {direction} {abs(pct_change):.1f}%")
                # Pump buys are handled directly by ReactiveEngine (v2.5b)
                # This callback handles the logging and any extra logic

            reactive = init_reactive_engine(
                tg_notifier=tg,
                place_order_fn=place_order if AUTO_TRADE and not PAPER_MODE else None,
                on_significant_move=_on_significant_move,
            )
            # Wire reactive callback to WS BEFORE starting WS
            set_reactive_callback(reactive.on_tick)
            start_reactive()
            log.info("Reactive engine initialized (event-driven trailing stops + grid fills)")
        except Exception as e:
            log.warning(f"Reactive engine init error: {e}")
            reactive = None

    # ── Start WebSocket ────────────────────────────────────
    if _WS_AVAILABLE and WS_ENABLED:
        try:
            ws_ok = start_ws()
            if ws_ok:
                ws_mode = "REACTIVE" if reactive else "OVERLAY-ONLY"
                log.info(f"WebSocket real-time feed started ({ws_mode})")
            else:
                log.warning("WebSocket failed to start (check websocket-client package)")
        except Exception as e:
            log.warning(f"WebSocket init error: {e}")

    if tg.enabled:
        tg.send(
            f"🤖 <b>ARIA v2.5 Started</b>\n"
            f"{mode_tag} | {auto_tag}\n"
            f"Arch: <b>{arch_mode}</b>\n"
            f"Profile: {rp_sum['profile']} | Risk%: {rp_sum['effective_risk_pct']}\n"
            f"Capital: Rp {account_capital:,.0f} funded | Rp {trading_equity:,.0f} trading | "
            f"Scan: {PEAK_SCAN_INTERVAL}m peak / {OFFPEAK_SCAN_INTERVAL}m off-peak\n"
            f"Modules: WF={'✅' if _WORKFLOW_AVAILABLE else '❌'} "
            f"| MI={'✅' if _MI_AVAILABLE else '❌'} "
            f"| SL={'✅' if _STRUCTURED_LOGGING else '❌'} "
            f"| DCA={'✅' if (_DCA_AVAILABLE and DCA_ENABLED) else '❌'} "
            f"| Grid={'✅' if (_GRID_AVAILABLE and GRID_ENABLED) else '❌'}\n"
            f"Realtime: WS={'✅' if (_WS_AVAILABLE and WS_ENABLED) else '❌'} "
            f"| Reactive={'✅' if reactive else '❌'}"
        )
        log.info("Telegram ✅")
    if claude:
        log.info("Claude AI ✅")

    try:
        startup_tuning = compute_auto_tuning_state(3)
        apply_runtime_auto_tuning(startup_tuning)
        log.info(
            "  Startup tuning | action=%s | win_rate_3d=%s%% | deploy=%s%% | anomaly=%s",
            startup_tuning.get("action", "HOLD"),
            startup_tuning.get("win_rate_3d", 0),
            startup_tuning.get("deployment_ratio_pct", 0),
            startup_tuning.get("api_anomaly_score", 0),
        )
    except Exception as e:
        log.warning(f"Startup auto-tuning skipped: {e}")

    _running = [True]
    def _shutdown(sig, frame):
        log.info("🛑 Graceful shutdown...")
        _running[0] = False
        # Stop Reactive Engine first (depends on WS)
        if _REACTIVE_AVAILABLE and reactive:
            try:
                stop_reactive()
                log.info("  Reactive engine stopped")
            except Exception:
                pass
        # Stop WebSocket
        if _WS_AVAILABLE and WS_ENABLED:
            try:
                stop_ws()
                log.info("  WebSocket stopped")
            except Exception:
                pass
        tg.send("🛑 ARIA dihentikan.")
        sys.exit(0)

    signal.signal(signal.SIGINT,  _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)

    # ── Session-Aware Scan Scheduling (v2.5) ──────────────
    # Peak hours (EU-US overlap): 20:00-23:00 WIB → scan every SCAN_INTERVAL min
    # Off-peak: scan every SCAN_INTERVAL * 2 min
    # Research: EU-US overlap 13:00-16:00 UTC = 20:00-23:00 WIB is highest volume
    PEAK_START_WIB = int(os.getenv("PEAK_HOUR_START_WIB", "19"))  # 19:00 WIB
    PEAK_END_WIB   = int(os.getenv("PEAK_HOUR_END_WIB",   "23"))  # 23:00 WIB
    OFFPEAK_INTERVAL = OFFPEAK_SCAN_INTERVAL

    _last_scan_ts = [0]
    _scan_inflight = [False]
    def _runtime_heartbeat():
        heartbeat(run_scan_cycle.count)
        if _last_scan_ts[0] > 0:
            stale_for = time.time() - _last_scan_ts[0]
            stale_limit = max(600, OFFPEAK_INTERVAL * 120)
            if stale_for > stale_limit:
                log.warning(f"  ⚠️ Scan inactivity detected: {stale_for/60:.1f}m since last completed scan")
    def _session_aware_scan():
        """Run scan with dynamic interval based on WIB trading session."""
        global _trading_paused
        from datetime import datetime, timezone, timedelta
        now_wib = datetime.now(timezone(timedelta(hours=7)))
        hour_wib = now_wib.hour

        # ── Check trading pause (22:00-23:00 withdrawal window) ──
        if _trading_paused:
            # Only log every 5 minutes to avoid spam
            if int(time.time()) % 300 < 2:
                log.info(f"  ⏸️  Trading PAUSED (withdrawal window) — "
                         f"{hour_wib:02d}:{now_wib.minute:02d} WIB")
            return

        is_peak = PEAK_START_WIB <= hour_wib < PEAK_END_WIB
        interval = PEAK_SCAN_INTERVAL if is_peak else OFFPEAK_INTERVAL
        elapsed = time.time() - _last_scan_ts[0]
        if elapsed < (interval * 60 - 5):  # Not time yet
            return
        _last_scan_ts[0] = time.time()
        session_tag = "PEAK" if is_peak else "OFF-PEAK"
        log.info(f"  📅 Session: {session_tag} ({hour_wib:02d}:00 WIB) | interval={interval}m")
        if _scan_inflight[0]:
            log.info("  ⏳ Previous scan still running — skip trigger")
            return
        _scan_inflight[0] = True
        try:
            if workflow_engine:
                workflow_engine.execute("scan_cycle")
            else:
                run_scan_cycle(tg, claude, analytics_cache)
        finally:
            _scan_inflight[0] = False

    # Schedule daily/weekly jobs
    if workflow_engine:
        schedule.every().day.at(f"{REPORT_HOUR:02d}:00").do(
            workflow_engine.execute, workflow_name="daily_report")
        schedule.every().sunday.at("08:00").do(
            workflow_engine.execute, workflow_name="weekly_analytics")
    else:
        schedule.every().day.at(f"{REPORT_HOUR:02d}:00").do(
            run_daily_report, tg=tg, claude=claude, analytics_cache=analytics_cache)
        schedule.every().sunday.at("08:00").do(
            run_weekly_analytics, tg=tg, analytics_cache=analytics_cache)

    # 22:00 WIB: coordinated end-session bundle (P&L + liquidation + learning loop)
    schedule.every().day.at(f"{WITHDRAWAL_HOUR:02d}:00").do(
        run_end_session_bundle, tg=tg, claude=claude)
    log.info(f"  🔴 End-session bundle scheduled at {WITHDRAWAL_HOUR:02d}:00 WIB")

    # 23:00 WIB: Resume trading with recalculated capital
    schedule.every().day.at(f"{RESUME_HOUR:02d}:00").do(
        run_resume_trading, tg=tg)
    log.info(f"  🟢 Trading resume scheduled at {RESUME_HOUR:02d}:00 WIB")

    # Session-aware scan: check every minute, run based on session interval
    schedule.every(1).minutes.do(_session_aware_scan)
    schedule.every(5).minutes.do(_runtime_heartbeat)

    # Portfolio consolidation check at startup
    run_portfolio_consolidation(tg)

    log.info("🚀 First scan starting now...")
    _scan_inflight[0] = True
    try:
        if workflow_engine:
            workflow_engine.execute("scan_cycle")
        else:
            run_scan_cycle(tg, claude, analytics_cache)
    finally:
        _scan_inflight[0] = False
    _last_scan_ts[0] = time.time()
    log.info(f"⏰ Scan interval: {PEAK_SCAN_INTERVAL}m (peak) / {OFFPEAK_INTERVAL}m (off-peak). Ctrl+C to stop.\n")

    while _running[0]:
        schedule.run_pending()
        time.sleep(1)

if __name__ == "__main__":
    if "--dry-run" in sys.argv:
        os.environ["PAPER_TRADING"]      = "true"
        os.environ["AUTO_TRADE_ENABLED"] = "false"
        print("🧪 DRY RUN — analisa only, no execution\n")
    if "--paper" in sys.argv:
        os.environ["PAPER_TRADING"] = "true"
        print("📝 PAPER MODE\n")
    if "--debug" in sys.argv:
        logging.getLogger().setLevel(logging.DEBUG)
    main()
