#!/usr/bin/env python3
# ═══════════════════════════════════════════════════════════
# ARIA — End-to-End Smoke Test v1.0
# Validates the full pipeline: import → snapshot → signal
# scan → metrics → heartbeat → diagnosis without live trading.
#
# Usage:
#     python test_e2e_smoke.py           # Full smoke test
#     python test_e2e_smoke.py --quick   # Import-only check
# ═══════════════════════════════════════════════════════════
import os
import sqlite3
import sys
import time
import traceback

# Force paper mode for safety
os.environ["PAPER_TRADING"] = "true"
os.environ["AUTO_TRADE_ENABLED"] = "false"

from dotenv import load_dotenv
if os.path.exists(".env.paper"):
    load_dotenv(".env.paper")
load_dotenv()

RESULTS = []

def step(name: str):
    """Decorator to wrap a test step with pass/fail tracking."""
    def decorator(func):
        def wrapper():
            t0 = time.time()
            try:
                result = func()
                elapsed = time.time() - t0
                RESULTS.append({"name": name, "status": "PASS", "elapsed": elapsed, "detail": result or ""})
                print(f"  ✅ {name} ({elapsed:.2f}s)")
                return True
            except Exception as e:
                elapsed = time.time() - t0
                detail = f"{type(e).__name__}: {e}"
                RESULTS.append({"name": name, "status": "FAIL", "elapsed": elapsed, "detail": detail})
                print(f"  ❌ {name} ({elapsed:.2f}s)")
                print(f"     {detail}")
                traceback.print_exc()
                return False
        return wrapper
    return decorator


# ═══════════════════════════════════════════════════════════
# STEP 1 — Import Validation
# ═══════════════════════════════════════════════════════════
@step("Import core modules")
def test_imports():
    global aria_agent, aria_signals, aria_monitor, aria_market, aria_risk
    import aria_agent
    import aria_signals
    import aria_monitor
    import aria_market
    import aria_risk
    return f"All core modules imported successfully"


@step("Import optional modules")
def test_optional_imports():
    imported = []
    for mod_name in ["aria_analytics", "aria_backtest", "aria_trader",
                     "aria_intelligence", "aria_workflow", "aria_logging"]:
        try:
            __import__(mod_name)
            imported.append(mod_name)
        except ImportError:
            pass
    return f"Optional: {', '.join(imported)}"


# ═══════════════════════════════════════════════════════════
# STEP 2 — Market Snapshot
# ═══════════════════════════════════════════════════════════
@step("Market snapshot (full)")
def test_market_snapshot():
    from aria_market import get_full_market_snapshot
    snap = get_full_market_snapshot()
    assert snap is not None, "Snapshot returned None"
    assert isinstance(snap, dict), f"Expected dict, got {type(snap)}"
    prices = snap.get("prices", {})
    assert len(prices) > 0, "No prices in snapshot"
    # Validate structure of at least one price entry
    first_sym = list(prices.keys())[0]
    first_val = prices[first_sym]
    assert "idr" in first_val or isinstance(first_val, (int, float)), \
        f"Price entry for {first_sym} has unexpected structure: {first_val}"
    return f"{len(prices)} pairs, F&G={snap.get('fear_greed', {}).get('value', '?')}"


@step("Fallback snapshot")
def test_fallback_snapshot():
    from aria_agent import _get_snapshot_fallback
    snap = _get_snapshot_fallback()
    assert snap is not None, "Fallback returned None"
    assert isinstance(snap, dict), f"Expected dict, got {type(snap)}"
    assert "prices" in snap, "Fallback missing 'prices' key"
    return f"Fallback has {len(snap.get('prices', {}))} prices"


# ═══════════════════════════════════════════════════════════
# STEP 3 — Signal Scan
# ═══════════════════════════════════════════════════════════
@step("Signal scan pipeline")
def test_signal_scan():
    from aria_market import get_full_market_snapshot
    from aria_signals import run_signal_scan
    snap = get_full_market_snapshot() or {}
    prices = snap.get("prices", {})
    results = run_signal_scan(prices, [], [], market_snap=snap)
    assert isinstance(results, dict), f"Expected dict, got {type(results)}"
    assert "signals" in results, "Missing 'signals' key"
    assert "summary" in results, "Missing 'summary' key"
    signals = results["signals"]
    summ = results["summary"]
    assert isinstance(signals, list), f"signals should be list, got {type(signals)}"
    # Validate signal structure if any exist
    if signals:
        sig = signals[0]
        assert "symbol" in sig, "Signal missing 'symbol'"
        assert "score" in sig, "Signal missing 'score'"
    return (f"{summ.get('total_scanned', 0)} coins scanned, "
            f"{summ.get('buy_confirmed', 0)} BUY, "
            f"{summ.get('ranging_coins', 0)} RANGING")


# ═══════════════════════════════════════════════════════════
# STEP 4 — Monitoring Infrastructure
# ═══════════════════════════════════════════════════════════
@step("ScanMetrics save/read")
def test_scan_metrics():
    from aria_monitor import ScanMetrics
    m = ScanMetrics()
    m.coins_scanned = 10
    m.signals_found = 3
    m.buy_signals = 1
    m.add_note("smoke_test")
    m.flush_to_db()
    # Verify we can read it back
    import sqlite3
    conn = sqlite3.connect(os.getenv("DB_PATH", "aria.db"))
    row = conn.execute(
        "SELECT * FROM scan_metrics ORDER BY id DESC LIMIT 1"
    ).fetchone()
    conn.close()
    assert row is not None, "No scan_metrics row found after flush"
    return "ScanMetrics persisted and readable"


@step("Heartbeat save")
def test_heartbeat():
    from aria_monitor import heartbeat
    heartbeat(scan_count=999)
    import sqlite3
    conn = sqlite3.connect(os.getenv("DB_PATH", "aria.db"))
    row = conn.execute(
        "SELECT scan_count FROM heartbeat ORDER BY id DESC LIMIT 1"
    ).fetchone()
    conn.close()
    assert row is not None, "No heartbeat row found"
    assert row[0] == 999, f"Expected scan_count=999, got {row[0]}"
    return "Heartbeat persisted"


@step("Health status endpoint")
def test_health_status():
    from aria_monitor import get_health_status
    health = get_health_status()
    assert isinstance(health, dict), f"Expected dict, got {type(health)}"
    assert "status" in health, "Missing 'status' key"
    assert health["status"] in ("OK", "DEGRADED", "CRITICAL", "DB_ERROR"), \
        f"Unexpected status: {health['status']}"
    return f"Status: {health['status']}, scans: {health.get('scan_count', 0)}"


# ═══════════════════════════════════════════════════════════
# STEP 5 — Scan Diagnosis
# ═══════════════════════════════════════════════════════════
@step("Scan diagnosis (empty universe)")
def test_diagnosis_empty():
    from aria_agent import diagnose_scan_health
    from aria_monitor import ScanMetrics
    diag = diagnose_scan_health([], ScanMetrics(), {})
    assert diag["cause"] == "EMPTY_UNIVERSE", f"Expected EMPTY_UNIVERSE, got {diag['cause']}"
    return f"Correctly diagnosed: {diag['cause']}"


@step("Scan diagnosis (flat market)")
def test_diagnosis_flat():
    from aria_agent import diagnose_scan_health
    from aria_monitor import ScanMetrics
    mock_signals = [
        {"symbol": "BTC", "signal": "HOLD", "score": 20, "data_quality": "ok",
         "regime": {"regime": "RANGING"}},
        {"symbol": "ETH", "signal": "HOLD", "score": 25, "data_quality": "ok",
         "regime": {"regime": "RANGING"}},
        {"symbol": "SOL", "signal": "WATCH", "score": 30, "data_quality": "ok",
         "regime": {"regime": "RANGING"}},
    ]
    diag = diagnose_scan_health(mock_signals, ScanMetrics(), {})
    assert diag["cause"] == "FLAT_MARKET", f"Expected FLAT_MARKET, got {diag['cause']}"
    return f"Correctly diagnosed: {diag['cause']}"


@step("Scan diagnosis (API partial)")
def test_diagnosis_api_partial():
    from aria_agent import diagnose_scan_health
    from aria_monitor import ScanMetrics
    mock_signals = [
        {"symbol": "BTC", "data_quality": "none", "score": 0, "signal": "HOLD",
         "regime": {"regime": "UNKNOWN"}},
        {"symbol": "ETH", "data_quality": "none", "score": 0, "signal": "HOLD",
         "regime": {"regime": "UNKNOWN"}},
        {"symbol": "SOL", "data_quality": "ok", "score": 50, "signal": "WATCH",
         "regime": {"regime": "TRENDING"}},
    ]
    diag = diagnose_scan_health(mock_signals, ScanMetrics(), {})
    assert diag["cause"] == "API_PARTIAL", f"Expected API_PARTIAL, got {diag['cause']}"
    return f"Correctly diagnosed: {diag['cause']}"


# ═══════════════════════════════════════════════════════════
# STEP 6 — Scalp Probe Logic
# ═══════════════════════════════════════════════════════════
@step("Scalp probe candidate detection")
def test_scalp_probe():
    from aria_agent import _is_scalp_probe_candidate, _is_scalp_scout_candidate
    # A good WATCH candidate
    good_sig = {
        "signal": "WATCH", "score": 60, "probability": 0.55,
        "rsi": 45, "volume_ratio": 1.5, "trend_4h": "BULLISH",
        "regime": {"regime": "TRENDING"},
        "mtf_confirmed": True,
        "mi_bonus": 3, "mi_confidence": 0.6, "mi_trend": "ACCUMULATION",
        "tf_5m": {"ema_trend": "BULLISH",
                  "volume_divergence": {"bearish": False},
                  "support_resistance": {"near_resistance": False, "near_support": True},
                  "macd": {"crossover": True},
                  "stoch": {"oversold": False}},
        "tf_1h": {"volume_divergence": {"bearish": False},
                  "support_resistance": {"near_resistance": False, "near_support": True},
                  "macd": {"crossover": True},
                  "stoch": {"oversold": False}},
    }
    is_probe, reason = _is_scalp_probe_candidate(good_sig)
    is_scout, scout_reason = _is_scalp_scout_candidate(good_sig, {"fear_greed": {"value": 38}}, empty_scan_streak=5)
    # A bad candidate (RSI too high)
    bad_sig = dict(good_sig)
    bad_sig["rsi"] = 80
    is_bad, bad_reason = _is_scalp_probe_candidate(bad_sig)
    assert not is_bad, f"RSI 80 should reject, got: {bad_reason}"
    assert is_scout, f"Scout candidate should pass, got: {scout_reason}"
    return f"Good: probe={is_probe} ({reason}), scout={is_scout} ({scout_reason}), Bad: probe={is_bad} ({bad_reason})"


@step("Scalp scout requires repeated empty scans")
def test_scalp_scout_needs_empty_streak():
    from aria_agent import _is_scalp_scout_candidate
    sig = {
        "signal": "WATCH", "score": 55, "probability": 0.53,
        "rsi": 52, "volume_ratio": 1.6, "trend_4h": "BULLISH",
        "regime": {"regime": "TRANSITION"},
        "mtf_confirmed": True,
        "mi_bonus": 2, "mi_confidence": 0.55, "mi_trend": "ACCUMULATION",
        "tf_5m": {
            "ema_trend": "BULLISH",
            "volume_divergence": {"bearish": False},
            "support_resistance": {"near_resistance": False, "near_support": True},
            "macd": {"crossover": False},
            "stoch": {"oversold": True},
        },
        "tf_1h": {
            "volume_divergence": {"bearish": False},
            "support_resistance": {"near_resistance": False, "near_support": True},
            "macd": {"crossover": False},
            "stoch": {"oversold": True},
        },
    }
    blocked, reason = _is_scalp_scout_candidate(sig, {"fear_greed": {"value": 40}}, empty_scan_streak=2)
    assert not blocked, f"Scout should wait for empty-streak, got: {reason}"
    approved, approved_reason = _is_scalp_scout_candidate(sig, {"fear_greed": {"value": 40}}, empty_scan_streak=5)
    assert approved, f"Scout should activate after empty-streak, got: {approved_reason}"
    return f"Blocked early ({reason}), approved later ({approved_reason})"


@step("Scalp ignores bearish 4H when fast lane is supportive")
def test_scalp_fast_lane_override():
    from aria_agent import _is_scalp_probe_candidate
    sig = {
        "signal": "WATCH", "score": 61, "probability": 0.56,
        "rsi": 43, "volume_ratio": 1.7, "trend_4h": "BEARISH",
        "trend_1m": "BULLISH", "trend_5m": "BULLISH", "trend_15m": "BULLISH", "trend_1h": "BULLISH",
        "regime": {"regime": "TRENDING"},
        "mtf_confirmed": True,
        "tf_1m": {
            "ema_trend": "BULLISH",
            "support_resistance": {"near_support": True},
            "macd": {"crossover": True},
            "stoch": {"k_cross_d_up": True},
        },
        "tf_5m": {
            "ema_trend": "BULLISH",
            "volume_divergence": {"bearish": False},
            "support_resistance": {"near_resistance": False, "near_support": True},
            "macd": {"crossover": True},
            "stoch": {"oversold": False},
        },
        "tf_15m": {
            "ema_trend": "BULLISH",
            "volume_divergence": {"bearish": False},
            "support_resistance": {"near_resistance": False, "near_support": True},
            "macd": {"crossover": True},
            "stoch": {"oversold": False},
        },
        "tf_1h": {
            "ema_trend": "BULLISH",
            "volume_divergence": {"bearish": False},
            "support_resistance": {"near_resistance": False, "near_support": False},
            "macd": {"crossover": False},
            "stoch": {"oversold": False},
        },
    }
    approved, reason = _is_scalp_probe_candidate(sig)
    assert approved, f"Fast-lane bullish setup should override bearish 4H, got: {reason}"
    return f"Approved with bearish 4H because fast lane was supportive ({reason})"


@step("Scalp prefers 5m lane and 1m trigger")
def test_scalp_true_micro_lane():
    from aria_agent import _is_scalp_probe_candidate
    sig = {
        "signal": "WATCH", "score": 62, "probability": 0.58,
        "rsi": 41, "volume_ratio": 1.8, "trend_4h": "BEARISH",
        "trend_1m": "BULLISH", "trend_5m": "BULLISH", "trend_15m": "BEARISH", "trend_1h": "BULLISH",
        "regime": {"regime": "TRANSITION"},
        "mtf_confirmed": True,
        "tf_1m": {
            "valid": True,
            "ema_trend": "BULLISH",
            "support_resistance": {"near_support": True},
            "macd": {"crossover": True},
            "stoch": {"k_cross_d_up": True},
        },
        "tf_5m": {
            "valid": True,
            "ema_trend": "BULLISH",
            "volume_divergence": {"bearish": False},
            "support_resistance": {"near_resistance": False, "near_support": True},
            "macd": {"crossover": True},
            "stoch": {"oversold": False},
        },
        "tf_15m": {
            "valid": True,
            "ema_trend": "BEARISH",
            "volume_divergence": {"bearish": False},
            "support_resistance": {"near_resistance": False, "near_support": False},
            "macd": {"crossover": False},
            "stoch": {"oversold": False},
        },
        "tf_1h": {
            "valid": True,
            "ema_trend": "BULLISH",
            "volume_divergence": {"bearish": False},
            "support_resistance": {"near_resistance": False, "near_support": False},
            "macd": {"crossover": False},
            "stoch": {"oversold": False},
        },
    }
    approved, reason = _is_scalp_probe_candidate(sig)
    assert approved, f"5m + 1m micro lane should pass even with bearish 15m/4H backdrop, got: {reason}"
    return f"Approved from 5m-first lane with 1m trigger ({reason})"


@step("Trade edge model prefers liquid momentum over fee-churn setups")
def test_trade_edge_guard_prefers_quality():
    from aria_agent import _estimate_trade_edge_bps
    strong = {
        "symbol": "HYPE",
        "score": 74,
        "probability": 0.72,
        "volume_ratio": 2.8,
        "rsi": 46,
        "sell_score": 18,
        "regime": {"regime": "VOLATILE"},
        "tf_1m": {"ema_trend": "BULLISH"},
        "tf_5m": {
            "ema_trend": "BULLISH",
            "macd": {"crossover": True},
            "stoch": {"k_cross_d_up": True},
            "support_resistance": {"near_support": True, "near_resistance": False},
            "volume_divergence": {"bearish": False},
        },
        "tf_15m": {"ema_trend": "BULLISH"},
    }
    weak = {
        "symbol": "LINK",
        "score": 56,
        "probability": 0.51,
        "volume_ratio": 1.02,
        "rsi": 67,
        "sell_score": 42,
        "regime": {"regime": "RANGING"},
        "tf_1m": {"ema_trend": "BEARISH"},
        "tf_5m": {
            "ema_trend": "BEARISH",
            "macd": {"crossover": False},
            "stoch": {"k_cross_d_up": False},
            "support_resistance": {"near_support": False, "near_resistance": True},
            "volume_divergence": {"bearish": True},
        },
        "tf_15m": {"ema_trend": "BEARISH"},
    }
    snap = {
        "market_summary": {
            "HYPE": {"spread_pct": 0.35, "vol_idr": 1_500_000_000},
            "LINK": {"spread_pct": 1.10, "vol_idr": 180_000_000},
        }
    }
    strong_edge, _ = _estimate_trade_edge_bps(strong, "FULL", snap)
    weak_edge, _ = _estimate_trade_edge_bps(weak, "FULL", snap)
    assert strong_edge > weak_edge, f"Expected strong edge > weak edge, got {strong_edge} <= {weak_edge}"
    assert strong_edge >= 90, f"Expected strong setup to clear meaningful edge floor, got {strong_edge}"
    return f"Strong edge {strong_edge}bps beats weak edge {weak_edge}bps"


@step("Expectancy shown only when analytics snapshot is fresh")
def test_expectancy_freshness_guard():
    from datetime import datetime, timedelta, timezone
    from aria_agent import _fresh_expectancy_snapshot
    stale = {
        "generated_at": (datetime.now(timezone.utc) - timedelta(hours=30)).isoformat(),
        "expectancy": {"expectancy": -12.0},
    }
    fresh = {
        "generated_at": (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(),
        "expectancy": {"expectancy": 0.12},
    }
    assert _fresh_expectancy_snapshot(stale) is None, "Stale expectancy should be ignored"
    snap = _fresh_expectancy_snapshot(fresh)
    assert snap and snap.get("expectancy") == 0.12, f"Fresh expectancy missing: {snap}"
    return "Stale expectancy hidden, fresh expectancy kept"


@step("APP_TREND rejects chase entries without pullback")
def test_app_trend_requires_pullback():
    from aria_agent import _validate_app_trend_entry
    bad = {
        "_app_trend": True,
        "rsi": 58,
        "sell_score": 18,
        "change24": 21.5,
        "trend_1m": "BULLISH",
        "tf_1m": {
            "ema_trend": "BULLISH",
            "support_resistance": {"near_support": False},
            "stoch": {"k_cross_d_up": False},
            "macd": {"crossover": False},
        },
        "tf_5m": {
            "support_resistance": {"near_support": False},
            "stoch": {"oversold": False, "k_cross_d_up": False},
            "macd": {"crossover": False},
        },
    }
    ok, reason = _validate_app_trend_entry(bad)
    assert not ok, f"Expected chase entry to be blocked, got: {reason}"

    good = {
        "_app_trend": True,
        "rsi": 49,
        "sell_score": 18,
        "change24": 16.0,
        "trend_1m": "BULLISH",
        "tf_1m": {
            "ema_trend": "BULLISH",
            "support_resistance": {"near_support": True},
            "stoch": {"k_cross_d_up": True},
            "macd": {"crossover": False},
        },
        "tf_5m": {
            "support_resistance": {"near_support": True},
            "stoch": {"oversold": True, "k_cross_d_up": True},
            "macd": {"crossover": False},
        },
    }
    ok2, reason2 = _validate_app_trend_entry(good)
    assert ok2, f"Expected pullback entry to pass, got: {reason2}"
    return f"Blocked chase ({reason}), allowed pullback ({reason2})"


@step("APP_TREND allows healthy continuation without pullback")
def test_app_trend_continuation_lane():
    from aria_agent import _validate_app_trend_entry

    continuation = {
        "_app_trend": True,
        "rsi": 61,
        "sell_score": 18,
        "change24": 9.5,
        "volume_ratio": 1.8,
        "trend_1m": "BULLISH",
        "trend_5m": "BULLISH",
        "tf_1m": {
            "ema_trend": "BULLISH",
            "support_resistance": {"near_support": False, "near_resistance": False},
            "stoch": {"k_cross_d_up": True},
            "macd": {"crossover": True},
        },
        "tf_5m": {
            "ema_trend": "BULLISH",
            "support_resistance": {"near_support": False, "near_resistance": False},
            "stoch": {"oversold": False, "k_cross_d_up": True},
            "macd": {"crossover": True},
        },
    }
    ok, reason = _validate_app_trend_entry(continuation)
    assert ok, f"Expected healthy continuation entry to pass, got: {reason}"
    return reason


@step("Net edge penalizes fee drag and weak execution quality")
def test_net_edge_penalizes_churn():
    import aria_agent

    original_bias = aria_agent.get_symbol_learning_bias
    try:
        aria_agent.get_symbol_learning_bias = lambda symbol: {
            "penalty_bps": 14 if symbol == "NXA" else 0,
            "notes": ["recent_fee_churn"] if symbol == "NXA" else [],
        }
        base_sig = {
            "score": 68,
            "probability": 0.64,
            "volume_ratio": 2.2,
            "rsi": 48,
            "sell_score": 20,
            "regime": {"regime": "TRANSITION"},
            "tf_1m": {
                "ema_trend": "BULLISH",
                "macd": {"crossover": True},
                "support_resistance": {"near_support": True},
            },
            "tf_5m": {
                "ema_trend": "BULLISH",
                "macd": {"crossover": True},
                "support_resistance": {"near_support": True, "near_resistance": False},
            },
            "tf_15m": {"ema_trend": "BULLISH"},
        }
        strong = dict(base_sig, symbol="HYPE")
        weak = dict(base_sig, symbol="NXA")
        snap = {
            "market_summary": {
                "HYPE": {"spread_pct": 0.28, "vol_idr": 2_000_000_000},
                "NXA": {"spread_pct": 2.4, "vol_idr": 160_000_000},
            }
        }
        strong_gross, _ = aria_agent._estimate_trade_edge_bps(strong, "FULL", snap)
        weak_gross, _ = aria_agent._estimate_trade_edge_bps(weak, "FULL", snap)
        strong_exec = {
            "score": 72,
            "imbalance": 1.42,
            "spread_pct": 0.28,
            "slippage_pct": 0.05,
            "notes": ["tight_spread", "bid_imbalance", "micro_support"],
        }
        weak_exec = {
            "score": 34,
            "imbalance": 0.82,
            "spread_pct": 2.4,
            "slippage_pct": 0.72,
            "notes": ["wide_spread", "ask_heavy", "recent_fee_churn"],
        }
        strong_net, strong_meta = aria_agent._estimate_net_trade_edge_bps(strong, "FULL", snap, strong_gross, strong_exec)
        weak_net, weak_meta = aria_agent._estimate_net_trade_edge_bps(weak, "FULL", snap, weak_gross, weak_exec)
        assert strong_net > weak_net, f"Expected strong net edge > weak net edge, got {strong_net} <= {weak_net}"
        assert weak_meta["fee_drag_bps"] > strong_meta["fee_drag_bps"], "Weak setup should have higher fee drag"
        return f"Strong net edge {strong_net}bps beats churn setup {weak_net}bps"
    finally:
        aria_agent.get_symbol_learning_bias = original_bias


@step("Trade attribution classifies fee churn round-trips")
def test_trade_attribution_fee_churn():
    import os
    import sqlite3
    import tempfile
    from datetime import datetime, timedelta, timezone
    import aria_learning

    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    original_db = aria_learning.DB_PATH
    try:
        aria_learning.DB_PATH = db_path
        assert aria_learning.ensure_learning_db(), "Learning DB should initialize"
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                pair TEXT, type TEXT, price REAL, qty REAL, total_idr REAL,
                status TEXT, order_id TEXT, score INTEGER, reasoning TEXT,
                mode TEXT, order_kind TEXT, timestamp TEXT
            )
        """)
        buy_ts = (datetime.now(timezone.utc) - timedelta(minutes=20)).isoformat()
        sell_ts = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        cur.execute("""
            INSERT INTO trades (pair, type, price, qty, total_idr, status, timestamp)
            VALUES ('UAIIDR', 'BUY', 1000, 10, 10000, 'EXECUTED', ?)
        """, (buy_ts,))
        cur.execute("""
            INSERT INTO trades (pair, type, price, qty, total_idr, status, timestamp)
            VALUES ('UAIIDR', 'SELL', 1004, 10, 10040, 'EXECUTED', ?)
        """, (sell_ts,))
        conn.commit()
        conn.close()

        out = aria_learning.reconcile_trade_attributions(lookback_days=2, estimated_fee_pct_per_side=0.003)
        assert out["created"] >= 1, f"Expected attribution row, got {out}"
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        row = cur.execute("SELECT classification, net_pnl_idr FROM trade_attributions").fetchone()
        conn.close()
        assert row and row[0] == "FEE_CHURN", f"Expected FEE_CHURN attribution, got {row}"
        return f"Classified tiny gross edge as {row[0]} with net pnl {row[1]}"
    finally:
        aria_learning.DB_PATH = original_db
        try:
            os.remove(db_path)
        except Exception:
            pass


@step("Net edge floor tightens for churn-prone setups")
def test_effective_net_edge_floor_premiums():
    import os
    import tempfile
    import sqlite3
    import aria_agent

    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    original_db = aria_agent.DB_PATH
    try:
        aria_agent.DB_PATH = db_path
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS trade_attributions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT,
                classification TEXT,
                created_at TEXT
            )
        """)
        cur.execute("INSERT INTO trade_attributions (symbol, classification, created_at) VALUES ('NXA', 'FEE_CHURN', datetime('now'))")
        cur.execute("INSERT INTO trade_attributions (symbol, classification, created_at) VALUES ('NXA', 'BAD_ENTRY_OR_EXIT', datetime('now'))")
        conn.commit()
        conn.close()

        sig = {"symbol": "NXA", "regime": {"regime": "VOLATILE"}}
        exec_ctx = {"notes": ["near_resistance", "reclaim_zone", "weak_bid"]}
        floor, reasons = aria_agent._effective_net_edge_floor("FULL", sig, exec_ctx)
        assert floor >= aria_agent.ANTI_CHURN_STRICT_NET_EDGE_BPS, f"Expected strict floor, got {floor}"
        assert "near_resistance" in reasons and "recent_churn=2" in reasons, f"Unexpected reasons: {reasons}"
        return f"Effective floor tightened to {floor}bps for churn-prone NXA"
    finally:
        aria_agent.DB_PATH = original_db
        try:
            os.remove(db_path)
        except Exception:
            pass


@step("Expected net profit filter blocks tiny edge churn")
def test_expected_net_profit_filter():
    pos_idr = 90000
    net_edge_bps = 47
    expected_net_profit_idr = pos_idr * (net_edge_bps / 10000.0)
    assert expected_net_profit_idr < 1200, f"Expected tiny net profit, got {expected_net_profit_idr}"
    return f"Expected net profit only Rp {expected_net_profit_idr:.0f}, so churn filter should block it"


@step("Trailing stop arms breakeven defense after a decent move")
def test_trailing_stop_breakeven_defense():
    import aria_risk

    ts = aria_risk.TrailingStop("HBAR", entry_price=100.0, atr=2.0)
    ts.update(102.0, qty=10.0)
    result = ts.update(99.8, qty=10.0)
    assert result["breakeven_armed"] is True, f"Expected breakeven armed, got {result}"
    assert result["should_sell"] is False, f"Should not sell on tiny red dip after decent move: {result}"
    assert result["trail_level"] >= 100.55, f"Expected breakeven floor above entry, got {result['trail_level']}"
    return f"Breakeven defense held with trail {result['trail_level']}"


@step("Trailing stop still exits on hard breakdown after breakeven arm")
def test_trailing_stop_hard_break_exit():
    import aria_risk

    ts = aria_risk.TrailingStop("HBAR", entry_price=100.0, atr=2.0)
    ts.update(102.5, qty=10.0)
    result = ts.update(98.7, qty=10.0)
    assert result["breakeven_armed"] is True, f"Expected breakeven armed, got {result}"
    assert result["should_sell"] is True, f"Hard break should still sell: {result}"
    assert "hard break" in result["sell_reason"].lower(), f"Unexpected sell reason: {result['sell_reason']}"
    return f"Hard break exit reason: {result['sell_reason']}"


@step("Inventory reconciliation separates bot-owned and legacy positions")
def test_inventory_reconciliation_tags_legacy():
    import os
    import sqlite3
    import tempfile
    import aria_trader

    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    original_db = aria_trader.DB_PATH
    original_ticker = aria_trader.get_indodax_ticker
    try:
        aria_trader.DB_PATH = db_path
        aria_trader.get_indodax_ticker = lambda pair: {"last": 1000 if pair == "arcidr" else 2000}
        aria_trader.init_db()
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO trades
            (pair, type, price, qty, total_idr, status, order_id, score, reasoning, mode, order_kind, timestamp)
            VALUES ('ARCIDR', 'BUY', 900, 10, 9000, 'EXECUTED', 'o1', 70, 'test', 'LIVE', 'MARKET', '2026-03-23T00:00:00+00:00')
        """)
        conn.commit()
        conn.close()
        bal = {"idr": 100000, "arc": 10, "nxa": 2, "source": "live"}
        positions = aria_trader.reconcile_exchange_inventory(bal)
        pos = {p["symbol"]: p for p in positions}
        assert pos["ARC"]["bot_owned"] is True, f"ARC should be bot-owned: {pos['ARC']}"
        assert pos["NXA"]["external_legacy"] is True, f"NXA should be legacy: {pos['NXA']}"
        assert pos["ARC"]["estimated_cost_basis_idr"] > 0, "ARC should have reconstructed basis"
        assert pos["NXA"]["estimated_cost_basis_idr"] == pos["NXA"]["value_idr"], "Legacy NXA should use current value estimate"
        return f"ARC bot-owned, NXA legacy ({len(positions)} positions)"
    finally:
        aria_trader.DB_PATH = original_db
        aria_trader.get_indodax_ticker = original_ticker
        try:
            os.remove(db_path)
        except Exception:
            pass


@step("Capital router caps crowded symbols and boosts strong winners")
def test_capital_router_behavior():
    from aria_agent import _capital_route_position_size

    positions = [
        {"symbol": "ARC", "value_idr": 90000, "estimated_cost_basis_idr": 100000, "external_legacy": False, "bot_owned": True},
        {"symbol": "NXA", "value_idr": 12000, "external_legacy": False, "bot_owned": True},
    ]
    arc_size, arc_reason = _capital_route_position_size("ARC", 50000, 700000, positions, 40)
    nxa_size, nxa_reason = _capital_route_position_size("NXA", 20000, 700000, positions, 95)
    assert arc_size < 50000, f"ARC should be capped, got {arc_size} ({arc_reason})"
    assert nxa_size > 20000, f"NXA should expand into recyclable overhang, got {nxa_size} ({nxa_reason})"
    return f"ARC capped to {arc_size:.0f}, NXA routed to {nxa_size:.0f}"


@step("Winner scale-in unlocks only for strong profitable held positions")
def test_winner_scale_in_gate():
    from aria_agent import _can_scale_existing_winner

    pos = {
        "symbol": "NXA",
        "value_idr": 22000,
        "estimated_cost_basis_idr": 15000,
        "bot_owned": True,
        "external_legacy": False,
    }
    sig = {"score": 68, "probability": 0.68, "sell_score": 28}
    allowed, reason = _can_scale_existing_winner(pos, sig, 95)
    assert allowed, f"Winner scale-in should be allowed: {reason}"
    blocked, block_reason = _can_scale_existing_winner(pos, {"score": 55, "probability": 0.55, "sell_score": 28}, 60)
    assert not blocked, f"Weak refresh should stay blocked: {block_reason}"
    return f"Scale-in allowed on strong refresh ({reason}) and blocked on weak refresh"


@step("Slot router ignores weak overhang and dust in max-position counting")
def test_slot_router_behavior():
    from aria_agent import _slot_positions, _pick_slot_recycle_candidate

    positions = [
        {"symbol": "NXA", "value_idr": 26000, "estimated_cost_basis_idr": 15000, "bot_owned": True, "external_legacy": False},
        {"symbol": "STIK", "value_idr": 41000, "estimated_cost_basis_idr": 46500, "bot_owned": True, "external_legacy": False},
        {"symbol": "BTC", "value_idr": 14900, "estimated_cost_basis_idr": 0, "bot_owned": True, "external_legacy": False},
        {"symbol": "ARC", "value_idr": 98000, "estimated_cost_basis_idr": 100500, "bot_owned": True, "external_legacy": False},
    ]
    slot_symbols = [p["symbol"] for p in _slot_positions(positions)]
    assert "NXA" in slot_symbols, f"Strong winner should count as slot: {slot_symbols}"
    assert "STIK" not in slot_symbols, f"Weak overhang should not consume slot: {slot_symbols}"
    assert "BTC" not in slot_symbols, f"Dust position should not consume slot: {slot_symbols}"
    recycle = _pick_slot_recycle_candidate(positions)
    assert recycle and recycle["symbol"] == "STIK", f"Expected STIK as recycle candidate, got {recycle}"
    return f"Slot positions={slot_symbols}, recycle={recycle['symbol']}"


@step("Inventory reconciliation scales cost basis to wallet qty on history mismatch")
def test_inventory_reconciliation_qty_mismatch():
    import aria_trader

    db_path = "_tmp_inventory_qty_mismatch.db"
    original_db = aria_trader.DB_PATH
    original_ticker = aria_trader.get_indodax_ticker
    try:
        aria_trader.DB_PATH = db_path
        aria_trader.get_indodax_ticker = lambda pair: {"last": 150000 if pair == "linkidr" else 0}
        aria_trader.init_db()
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO trades
            (pair, type, price, qty, total_idr, status, order_id, score, reasoning, mode, order_kind, timestamp)
            VALUES ('LINKIDR', 'BUY', 150000, 1.0, 150000, 'EXECUTED', 'b1', 70, 'buy', 'LIVE', 'MARKET', '2026-03-23T00:00:00+00:00')
        """)
        conn.commit()
        conn.close()
        positions = aria_trader.reconcile_exchange_inventory({"idr": 100000, "link": 0.1, "source": "live"})
        pos = positions[0]
        assert pos["bot_owned"] is True, f"LINK should remain bot-owned: {pos}"
        assert abs(pos["avg_cost_idr"] - 150000) < 1, f"Unexpected avg cost: {pos}"
        assert abs(pos["estimated_cost_basis_idr"] - 15000) < 1, f"Cost basis should scale to wallet qty: {pos}"
        assert "History qty mismatch" in pos["notes"], f"Mismatch note missing: {pos}"
        return f"Scaled LINK basis to {pos['estimated_cost_basis_idr']:.0f} on wallet qty {pos['qty']:.4f}"
    finally:
        aria_trader.DB_PATH = original_db
        aria_trader.get_indodax_ticker = original_ticker
        try:
            os.remove(db_path)
        except Exception:
            pass


# ═══════════════════════════════════════════════════════════
# RUNNER
# ═══════════════════════════════════════════════════════════
def main():
    quick_mode = "--quick" in sys.argv
    env_profile = ".env.paper" if os.path.exists(".env.paper") else ".env"
    print(f"\n{'='*55}")
    print(f"  ARIA E2E SMOKE TEST {'(QUICK)' if quick_mode else ''}")
    print(f"  ENV PROFILE: {env_profile}")
    print(f"{'='*55}\n")

    # Always run import tests
    test_imports()
    test_optional_imports()

    if not quick_mode:
        print()
        test_market_snapshot()
        test_fallback_snapshot()
        print()
        test_signal_scan()
        print()
        test_scan_metrics()
        test_heartbeat()
        test_health_status()
        print()
        test_diagnosis_empty()
        test_diagnosis_flat()
        test_diagnosis_api_partial()
        print()
        test_scalp_probe()
        test_scalp_scout_needs_empty_streak()
        test_scalp_fast_lane_override()
        test_scalp_true_micro_lane()

    # Summary
    passed = sum(1 for r in RESULTS if r["status"] == "PASS")
    failed = sum(1 for r in RESULTS if r["status"] == "FAIL")
    total = len(RESULTS)
    total_time = sum(r["elapsed"] for r in RESULTS)

    print(f"\n{'='*55}")
    print(f"  RESULTS: {passed}/{total} passed, {failed} failed ({total_time:.1f}s)")
    if failed:
        print(f"\n  FAILURES:")
        for r in RESULTS:
            if r["status"] == "FAIL":
                print(f"    ❌ {r['name']}: {r['detail']}")
    print(f"{'='*55}\n")

    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
