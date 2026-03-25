# ═══════════════════════════════════════════════════════════
# ARIA — Workflow Monitoring & Error Tracking v1.0
# Provides: error_log_to_db, scan_timer, heartbeat, get_health_status
# ═══════════════════════════════════════════════════════════
import os
import sys
import time
import sqlite3
import logging
import traceback as tb_mod
from datetime import datetime, timezone
from contextlib import contextmanager

DB_PATH  = os.getenv("DB_PATH", "aria.db")
log      = logging.getLogger("ARIA.monitor")

_NOISE_PATTERNS = (
    "read timed out",
    "connect timeout",
    "connection timeout",
    "max retries exceeded",
    "expecting value: line 1 column 1",
    "news fetch failed",
)
_DEGRADED_PATTERNS = (
    "market guard blocked",
    "429",
    "too many requests",
    "nonce",
    "insufficient",
    "invalid amount",
    "order failed",
    "cancelorder failed",
)

# Optional imports for extended health status
try:
    from aria_workflow import WorkflowEngine
    _WORKFLOW_AVAILABLE = True
except ImportError:
    _WORKFLOW_AVAILABLE = False

try:
    from aria_intelligence import MarketIntelligence
    _MI_AVAILABLE = True
except ImportError:
    _MI_AVAILABLE = False

try:
    from aria_logging import get_error_aggregation_summary, get_slow_operations
    _LOGGING_AVAILABLE = True
except ImportError:
    _LOGGING_AVAILABLE = False

# ═══════════════════════════════════════════════════════════
# DB SETUP
# ═══════════════════════════════════════════════════════════

def _conn():
    return sqlite3.connect(DB_PATH)


def classify_error_severity(module: str, function: str, err_type: str, err_msg: str) -> str:
    text = f"{module} {function} {err_type} {err_msg}".lower()
    if any(pat in text for pat in _NOISE_PATTERNS):
        return "NOISE"
    if any(pat in text for pat in _DEGRADED_PATTERNS):
        return "DEGRADED"
    return "CRITICAL"

def init_monitor_db():
    """Create monitoring tables if they don't exist."""
    conn = _conn()
    cur  = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS errors (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp       TEXT    NOT NULL,
            module          TEXT    NOT NULL,
            function        TEXT    NOT NULL,
            error_type      TEXT,
            error_msg       TEXT,
            severity        TEXT    DEFAULT 'CRITICAL',
            traceback_text  TEXT,
            resolved        INTEGER DEFAULT 0
        )
    """)
    try:
        cur.execute("ALTER TABLE errors ADD COLUMN severity TEXT DEFAULT 'CRITICAL'")
    except Exception:
        pass
    cur.execute("""
        CREATE TABLE IF NOT EXISTS scan_metrics (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp       TEXT    NOT NULL,
            duration_sec    REAL,
            coins_scanned   INTEGER DEFAULT 0,
            signals_found   INTEGER DEFAULT 0,
            buy_signals     INTEGER DEFAULT 0,
            api_errors      INTEGER DEFAULT 0,
            notes           TEXT
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS heartbeat (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp       TEXT    NOT NULL,
            memory_mb       REAL,
            scan_count      INTEGER DEFAULT 0,
            uptime_sec      REAL    DEFAULT 0,
            status          TEXT    DEFAULT 'OK'
        )
    """)
    conn.commit()
    conn.close()
    log.info("Monitor DB tables initialized")

# Auto-init on import
try:
    init_monitor_db()
except Exception:
    pass  # DB might not be writable yet during setup

# ═══════════════════════════════════════════════════════════
# ERROR LOGGING
# ═══════════════════════════════════════════════════════════

_ERROR_CACHE = []  # buffer if DB write fails temporarily

def error_log_to_db(module: str, function: str, error: Exception,
                    traceback_text: str = None):
    """
    Persist an error to the errors table.
    Also logs via standard logging.
    """
    ts = datetime.now(timezone.utc).isoformat()
    err_type = type(error).__name__
    err_msg  = str(error)[:500]
    severity = classify_error_severity(module, function, err_type, err_msg)
    if traceback_text is None:
        traceback_text = tb_mod.format_exc()

    if severity == "NOISE":
        log.info(f"[{module}.{function}] {severity} {err_type}: {err_msg}")
    elif severity == "DEGRADED":
        log.warning(f"[{module}.{function}] {severity} {err_type}: {err_msg}")
    else:
        log.error(f"[{module}.{function}] {severity} {err_type}: {err_msg}")

    try:
        conn = _conn()
        conn.execute("""
            INSERT INTO errors (timestamp, module, function, error_type,
                                error_msg, severity, traceback_text)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (ts, module, function, err_type, err_msg, severity, traceback_text[:2000]))
        conn.commit()
        conn.close()
    except Exception as db_err:
        log.warning(f"Error DB write failed: {db_err}")
        _ERROR_CACHE.append({
            "ts": ts, "module": module, "function": function,
            "error": err_msg, "severity": severity, "traceback": traceback_text[:500],
        })

def safe_execute(module: str, function: str):
    """
    Decorator: wraps a function with error logging.
    Usage: @safe_execute("aria_trader", "place_order")
    """
    def decorator(func):
        def wrapper(*args, **kwargs):
            try:
                return func(*args, **kwargs)
            except Exception as e:
                error_log_to_db(module, function, e)
                return None
        wrapper.__name__ = func.__name__
        wrapper.__doc__  = func.__doc__
        return wrapper
    return decorator

# ═══════════════════════════════════════════════════════════
# SCAN CYCLE TIMER
# ═══════════════════════════════════════════════════════════

class ScanMetrics:
    """Accumulate metrics during a scan cycle, then flush to DB."""
    def __init__(self):
        self.start_time    = time.time()
        self.coins_scanned = 0
        self.signals_found = 0
        self.buy_signals   = 0
        self.api_errors    = 0
        self.notes         = []

    def tick_coin(self):
        self.coins_scanned += 1

    def tick_signal(self, is_buy: bool = False):
        self.signals_found += 1
        if is_buy:
            self.buy_signals += 1

    def tick_api_error(self):
        self.api_errors += 1

    def add_note(self, note: str):
        self.notes.append(note)

    @property
    def duration(self) -> float:
        return round(time.time() - self.start_time, 2)

    def flush_to_db(self):
        """Persist scan metrics to DB. Called manually or by scan_timer context."""
        ts = datetime.now(timezone.utc).isoformat()
        try:
            conn = _conn()
            conn.execute("""
                INSERT INTO scan_metrics
                (timestamp, duration_sec, coins_scanned, signals_found,
                 buy_signals, api_errors, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (ts, self.duration, self.coins_scanned,
                  self.signals_found, self.buy_signals,
                  self.api_errors, "; ".join(self.notes) or None))
            conn.commit()
            conn.close()
        except Exception as e:
            log.warning(f"Scan metrics save failed: {e}")

@contextmanager
def scan_timer():
    """
    Context manager that times a scan cycle and saves metrics to DB.

    Usage:
        with scan_timer() as metrics:
            metrics.tick_coin()
            metrics.tick_signal(is_buy=True)
        # auto-saved to DB on exit
    """
    metrics = ScanMetrics()
    try:
        yield metrics
    finally:
        ts = datetime.now(timezone.utc).isoformat()
        try:
            conn = _conn()
            conn.execute("""
                INSERT INTO scan_metrics
                (timestamp, duration_sec, coins_scanned, signals_found,
                 buy_signals, api_errors, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (ts, metrics.duration, metrics.coins_scanned,
                  metrics.signals_found, metrics.buy_signals,
                  metrics.api_errors, "; ".join(metrics.notes) or None))
            conn.commit()
            conn.close()
        except Exception as e:
            log.warning(f"Scan metrics save failed: {e}")

# ═══════════════════════════════════════════════════════════
# HEARTBEAT
# ═══════════════════════════════════════════════════════════

_START_TIME  = time.time()
_SCAN_COUNT  = 0

def heartbeat(scan_count: int = None):
    """Record that the agent is still alive."""
    global _SCAN_COUNT
    if scan_count is not None:
        _SCAN_COUNT = scan_count

    ts       = datetime.now(timezone.utc).isoformat()
    uptime   = round(time.time() - _START_TIME, 1)

    # Memory usage (psutil optional, with Linux/Unix fallbacks)
    mem_mb = 0
    try:
        import psutil
        proc   = psutil.Process(os.getpid())
        mem_mb = round(proc.memory_info().rss / 1024 / 1024, 1)
    except ImportError:
        try:
            if os.name == "posix":
                # Linux: VmRSS is reported in kB inside /proc/self/status.
                with open("/proc/self/status", "r", encoding="utf-8", errors="ignore") as fh:
                    for line in fh:
                        if line.startswith("VmRSS:"):
                            parts = line.split()
                            mem_mb = round(float(parts[1]) / 1024.0, 1)
                            break
            if not mem_mb:
                import resource
                rss_kb = float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss or 0)
                # Linux usually reports KB; macOS reports bytes.
                if rss_kb > 1024 * 1024:
                    mem_mb = round(rss_kb / 1024.0 / 1024.0, 1)
                else:
                    mem_mb = round(rss_kb / 1024.0, 1)
        except Exception:
            try:
                # Last-resort fallback for minimal environments.
                mem_mb = round(sys.getsizeof(object()) / 1024.0 / 1024.0, 4)
            except Exception:
                pass

    try:
        conn = _conn()
        conn.execute("""
            INSERT INTO heartbeat (timestamp, memory_mb, scan_count, uptime_sec, status)
            VALUES (?, ?, ?, ?, 'OK')
        """, (ts, mem_mb, _SCAN_COUNT, uptime))
        conn.commit()
        conn.close()
    except Exception as e:
        log.warning(f"Heartbeat save failed: {e}")

# ═══════════════════════════════════════════════════════════
# HEALTH STATUS (read-only, for dashboard/API)
# ═══════════════════════════════════════════════════════════

def get_health_status() -> dict:
    """
    Return comprehensive health status for /api/agent/health endpoint.
    """
    uptime_sec = round(time.time() - _START_TIME, 1)
    status = {
        "status":       "OK",
        "uptime_sec":   uptime_sec,
        "uptime_human": _fmt_duration(uptime_sec),
        "scan_count":   _SCAN_COUNT,
        "last_scan":    None,
        "avg_scan_sec": None,
        "errors_24h":   0,
        "critical_errors_24h": 0,
        "degraded_errors_24h": 0,
        "noise_errors_24h": 0,
        "recent_errors": [],
        "last_heartbeat": None,
    }

    try:
        conn = _conn()
        conn.row_factory = sqlite3.Row

        # Last scan
        row = conn.execute(
            "SELECT * FROM scan_metrics ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if row:
            status["last_scan"] = {
                "timestamp":     row["timestamp"],
                "duration_sec":  row["duration_sec"],
                "coins_scanned": row["coins_scanned"],
                "signals_found": row["signals_found"],
                "buy_signals":   row["buy_signals"],
                "api_errors":    row["api_errors"],
            }

        # Avg scan duration (last 20)
        rows = conn.execute(
            "SELECT AVG(duration_sec) as avg_dur FROM "
            "(SELECT duration_sec FROM scan_metrics ORDER BY id DESC LIMIT 20)"
        ).fetchone()
        if rows and rows["avg_dur"]:
            status["avg_scan_sec"] = round(rows["avg_dur"], 2)

        # Errors last 24h
        since_24h = datetime.now(timezone.utc).isoformat()[:10]
        err_count = conn.execute(
            "SELECT COUNT(*) as cnt FROM errors WHERE timestamp >= ? AND COALESCE(severity, 'CRITICAL') != 'NOISE'",
            (since_24h,)
        ).fetchone()
        status["errors_24h"] = err_count["cnt"] if err_count else 0

        sev_rows = conn.execute(
            "SELECT COALESCE(severity, 'CRITICAL') as severity, COUNT(*) as cnt "
            "FROM errors WHERE timestamp >= ? GROUP BY COALESCE(severity, 'CRITICAL')",
            (since_24h,)
        ).fetchall()
        for row in sev_rows:
            sev = row["severity"]
            if sev == "CRITICAL":
                status["critical_errors_24h"] = row["cnt"]
            elif sev == "DEGRADED":
                status["degraded_errors_24h"] = row["cnt"]
            elif sev == "NOISE":
                status["noise_errors_24h"] = row["cnt"]

        # Recent 5 errors
        errs = conn.execute(
            "SELECT timestamp, module, function, error_type, error_msg, COALESCE(severity, 'CRITICAL') as severity "
            "FROM errors WHERE COALESCE(severity, 'CRITICAL') != 'NOISE' "
            "ORDER BY id DESC LIMIT 5"
        ).fetchall()
        status["recent_errors"] = [dict(e) for e in errs]

        # Last heartbeat
        hb = conn.execute(
            "SELECT * FROM heartbeat ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if hb:
            status["last_heartbeat"] = {
                "timestamp":  hb["timestamp"],
                "memory_mb":  hb["memory_mb"],
                "scan_count": hb["scan_count"],
                "uptime_sec": hb["uptime_sec"],
            }

        conn.close()

        # ── Workflow dashboard (if available) ─────────────
        if _WORKFLOW_AVAILABLE:
            try:
                engine = WorkflowEngine.__new__(WorkflowEngine)
                engine.tg_notifier = None
                dashboard = engine.get_workflow_dashboard()
                status["workflows"] = {
                    "total_registered": len(dashboard.get("workflows", [])),
                    "active_runs":     dashboard.get("active_runs", 0),
                    "success_24h":     dashboard.get("success_24h", 0),
                    "failed_24h":      dashboard.get("failed_24h", 0),
                    "recent_events":   dashboard.get("recent_events", [])[:5],
                    "workflows":       dashboard.get("workflows", []),
                }
            except Exception:
                status["workflows"] = {"error": "workflow dashboard unavailable"}

        # ── Market Intelligence dashboard (if available) ──
        if _MI_AVAILABLE:
            try:
                mi = MarketIntelligence()
                mi_dash = mi.get_mi_dashboard_data()
                status["market_intelligence"] = {
                    "latest_scores":    mi_dash.get("latest_scores", []),
                    "avg_composite":    mi_dash.get("avg_composite", 0),
                    "total_records_24h":mi_dash.get("total_records_24h", 0),
                    "trend_detection":  mi_dash.get("trend_signals", []),
                }
            except Exception:
                status["market_intelligence"] = {"error": "MI dashboard unavailable"}

        # ── Structured logging insights (if available) ────
        if _LOGGING_AVAILABLE:
            try:
                status["error_aggregation"] = get_error_aggregation_summary(hours=24)
                status["slow_operations"]   = get_slow_operations(threshold_ms=5000, limit=5)
            except Exception:
                pass

        # Overall status
        if status["degraded_errors_24h"] > 10:
            status["status"] = "DEGRADED"
        if status["critical_errors_24h"] > 0 or status["degraded_errors_24h"] > 50:
            status["status"] = "CRITICAL"

    except Exception as e:
        status["status"] = "DB_ERROR"
        status["db_error"] = str(e)

    return status

def _fmt_duration(seconds: float) -> str:
    hours = int(seconds // 3600)
    mins  = int((seconds % 3600) // 60)
    if hours > 0:
        return f"{hours}h {mins}m"
    return f"{mins}m"

# ═══════════════════════════════════════════════════════════
# CONVENIENCE: get recent error summary for Telegram
# ═══════════════════════════════════════════════════════════

def get_error_summary(hours: int = 24) -> str:
    """Human-readable error summary for Telegram daily report."""
    health = get_health_status()
    count  = health["errors_24h"]
    if count == 0:
        return "✅ Zero errors in last 24h"
    lines = [f"⚠️ {count} error(s) in last 24h:"]
    for e in health["recent_errors"][:3]:
        lines.append(f"  • [{e['module']}.{e['function']}] {e['error_type']}: {e['error_msg'][:60]}")
    return "\n".join(lines)


if __name__ == "__main__":
    import json
    print("=== ARIA Monitor Self-Test ===")
    # Test error logging
    try:
        raise ValueError("Test error for monitoring")
    except Exception as e:
        error_log_to_db("self_test", "__main__", e)
    # Test scan timer
    with scan_timer() as m:
        m.tick_coin()
        m.tick_signal(is_buy=True)
        time.sleep(0.1)
    # Test heartbeat
    heartbeat(scan_count=1)
    # Print health
    print(json.dumps(get_health_status(), indent=2, default=str))
    print("\n[OK] Monitor module OK")
