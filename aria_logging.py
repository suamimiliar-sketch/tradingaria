# ═══════════════════════════════════════════════════════════
# ARIA — Structured Logging System v1.0
# Provides: StructuredLogger, correlation IDs, perf_log,
#           error aggregation, log rotation, pattern detection
# ═══════════════════════════════════════════════════════════
import os
import sys
import json
import time
import uuid
import sqlite3
import logging
import threading
import traceback as tb_mod
from datetime import datetime, timezone, timedelta
from contextlib import contextmanager
from functools import wraps
from dotenv import load_dotenv

load_dotenv()

DB_PATH         = os.getenv("DB_PATH", "aria.db")
LOG_FILE        = os.getenv("LOG_FILE", "aria.log")
LOG_TO_DB       = os.getenv("LOG_TO_DB", "true").lower() == "true"
LOG_RETENTION   = int(os.getenv("LOG_RETENTION_DAYS", "30"))
DEFAULT_LEVEL   = os.getenv("LOG_LEVEL", "INFO").upper()

# ═══════════════════════════════════════════════════════════
# CORRELATION ID — Thread-local propagation
# ═══════════════════════════════════════════════════════════

_ctx = threading.local()

def generate_correlation_id() -> str:
    """Generate a UUID4 correlation ID for a scan cycle."""
    return str(uuid.uuid4())[:12]

def set_correlation_id(cid: str):
    """Set the correlation ID for the current thread."""
    _ctx.correlation_id = cid

def get_current_correlation_id() -> str:
    """Get the current thread's correlation ID (or None)."""
    return getattr(_ctx, "correlation_id", None)

def set_workflow_id(wid: str):
    """Set the workflow run ID for the current thread."""
    _ctx.workflow_id = wid

def get_current_workflow_id() -> str:
    return getattr(_ctx, "workflow_id", None)

# ═══════════════════════════════════════════════════════════
# DB SETUP
# ═══════════════════════════════════════════════════════════

def _conn():
    return sqlite3.connect(DB_PATH, timeout=10)

def init_logging_db():
    """Create structured_logs and error_aggregation tables."""
    conn = _conn()
    cur  = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS structured_logs (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp       TEXT    NOT NULL,
            level           TEXT    NOT NULL,
            module          TEXT    NOT NULL,
            function        TEXT,
            message         TEXT    NOT NULL,
            correlation_id  TEXT,
            workflow_id     TEXT,
            symbol          TEXT,
            extra_data      TEXT,
            duration_ms     REAL
        )
    """)
    cur.execute("""
        CREATE INDEX IF NOT EXISTS idx_logs_correlation
        ON structured_logs(correlation_id)
    """)
    cur.execute("""
        CREATE INDEX IF NOT EXISTS idx_logs_module_level
        ON structured_logs(module, level)
    """)
    cur.execute("""
        CREATE INDEX IF NOT EXISTS idx_logs_timestamp
        ON structured_logs(timestamp)
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS error_aggregation (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            module          TEXT    NOT NULL,
            error_type      TEXT    NOT NULL,
            occurrence_count INTEGER DEFAULT 1,
            first_seen      TEXT    NOT NULL,
            last_seen       TEXT    NOT NULL,
            sample_message  TEXT,
            alerted         INTEGER DEFAULT 0,
            UNIQUE(module, error_type)
        )
    """)
    conn.commit()
    conn.close()

# Auto-init on import
try:
    init_logging_db()
except Exception:
    pass

# ═══════════════════════════════════════════════════════════
# STRUCTURED LOGGER
# ═══════════════════════════════════════════════════════════

# Cache the standard root logger setup state
_root_configured = False

def _ensure_root_logger():
    """Configure root logger once (file + stdout). Called lazily."""
    global _root_configured
    if _root_configured:
        return
    root = logging.getLogger()
    if not root.handlers:
        root.setLevel(logging.DEBUG)
        fmt = logging.Formatter(
            "%(asctime)s [%(levelname)s] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        fh = logging.FileHandler(LOG_FILE, encoding="utf-8", errors="replace")
        fh.setFormatter(fmt)
        sh = logging.StreamHandler(sys.stdout)
        sh.setFormatter(fmt)
        root.addHandler(fh)
        root.addHandler(sh)
    _root_configured = True


class StructuredLogger:
    """
    Drop-in replacement for logging.getLogger() that also writes
    structured entries to the structured_logs table and supports
    per-module log levels via LOG_LEVEL_{MODULE} env vars.
    """

    def __init__(self, module: str):
        self.module = module
        _ensure_root_logger()
        self._log = logging.getLogger(f"ARIA.{module}")

        # Per-module log level from env
        env_key    = f"LOG_LEVEL_{module.upper().replace('.', '_').replace(' ', '_')}"
        level_name = os.getenv(env_key, DEFAULT_LEVEL).upper()
        self._level = getattr(logging, level_name, logging.INFO)
        self._log.setLevel(self._level)

    def info(self, message: str, symbol: str = None, **extra):
        if self._level <= logging.INFO:
            self._emit("INFO", message, symbol=symbol, **extra)

    def warning(self, message: str, symbol: str = None, **extra):
        if self._level <= logging.WARNING:
            self._emit("WARNING", message, symbol=symbol, **extra)

    def error(self, message: str, error: Exception = None,
              symbol: str = None, **extra):
        if error:
            extra["error_type"] = type(error).__name__
            extra["traceback"] = tb_mod.format_exc()[:2000]
            aggregate_error(self.module, type(error).__name__, str(error)[:500])
        self._emit("ERROR", message, symbol=symbol, **extra)

    def debug(self, message: str, symbol: str = None, **extra):
        if self._level <= logging.DEBUG:
            self._emit("DEBUG", message, symbol=symbol, **extra)

    def critical(self, message: str, symbol: str = None, **extra):
        self._emit("CRITICAL", message, symbol=symbol, **extra)

    def _emit(self, level: str, message: str, symbol: str = None,
              duration_ms: float = None, **extra):
        """Log via standard logging and persist to DB."""
        cid = get_current_correlation_id()
        wid = get_current_workflow_id()

        # Sanitize message to prevent surrogate crashes in FileHandler
        message = self._safe_str(message)

        # Standard logging output
        prefix = f"[{cid[:8]}] " if cid else ""
        sym_tag = f"[{symbol}] " if symbol else ""
        log_fn = getattr(self._log, level.lower(), self._log.info)
        log_fn(f"{prefix}{sym_tag}{message}")

        # Persist to DB (non-blocking, best-effort)
        if LOG_TO_DB:
            self._persist_to_db(level, message, symbol, cid, wid,
                                extra, duration_ms)

    @staticmethod
    def _safe_str(s):
        """Remove surrogates from strings to prevent UTF-8 encoding crashes."""
        if not isinstance(s, str):
            return s
        return s.encode("utf-8", errors="replace").decode("utf-8", errors="replace")

    def _persist_to_db(self, level: str, message: str, symbol: str,
                       correlation_id: str, workflow_id: str,
                       extra: dict, duration_ms: float = None):
        """Write structured log entry to structured_logs table."""
        try:
            ts   = datetime.now(timezone.utc).isoformat()
            func = extra.pop("function", None)
            conn = _conn()
            conn.execute("""
                INSERT INTO structured_logs
                (timestamp, level, module, function, message,
                 correlation_id, workflow_id, symbol, extra_data, duration_ms)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                ts, level, self.module, func,
                self._safe_str(message[:1000]),
                correlation_id, workflow_id, symbol,
                json.dumps(extra, default=str, ensure_ascii=True)[:2000] if extra else None,
                duration_ms,
            ))
            conn.commit()
            conn.close()
        except Exception:
            pass  # Never let logging failure crash the main process

# ═══════════════════════════════════════════════════════════
# PERFORMANCE LOGGING DECORATOR
# ═══════════════════════════════════════════════════════════

def perf_log(module: str, function: str = None):
    """
    Decorator that auto-logs execution time for key functions.
    Usage: @perf_log("aria_market", "get_full_market_snapshot")
    """
    def decorator(func):
        fn_name = function or func.__name__

        @wraps(func)
        def wrapper(*args, **kwargs):
            start  = time.time()
            result = func(*args, **kwargs)
            dur_ms = (time.time() - start) * 1000
            logger = StructuredLogger(module)
            logger.debug(
                f"{fn_name} completed in {dur_ms:.0f}ms",
                duration_ms=dur_ms,
                function=fn_name,
            )
            return result
        return wrapper
    return decorator


@contextmanager
def perf_context(module: str, operation: str, symbol: str = None):
    """
    Context manager for timing code blocks.
    Usage:
        with perf_context("aria_market", "fetch_prices"):
            ...
    """
    start  = time.time()
    yield
    dur_ms = (time.time() - start) * 1000
    logger = StructuredLogger(module)
    logger.debug(
        f"{operation} completed in {dur_ms:.0f}ms",
        symbol=symbol,
        duration_ms=dur_ms,
        function=operation,
    )

# ═══════════════════════════════════════════════════════════
# ERROR AGGREGATION
# ═══════════════════════════════════════════════════════════

def aggregate_error(module: str, error_type: str, message: str):
    """Upsert into error_aggregation table. Increment count, update last_seen."""
    ts = datetime.now(timezone.utc).isoformat()
    try:
        conn = _conn()
        cur  = conn.cursor()
        cur.execute("""
            INSERT INTO error_aggregation
                (module, error_type, occurrence_count, first_seen, last_seen, sample_message)
            VALUES (?, ?, 1, ?, ?, ?)
            ON CONFLICT(module, error_type) DO UPDATE SET
                occurrence_count = occurrence_count + 1,
                last_seen = excluded.last_seen,
                sample_message = excluded.sample_message
        """, (module, error_type, ts, ts, message[:500]))
        conn.commit()
        conn.close()
    except Exception:
        pass

def check_error_patterns(tg_notifier=None) -> list:
    """
    Detect recurring errors (3+ in last 1 hour) and alert via Telegram.
    Returns list of detected patterns for logging.
    """
    one_hour_ago = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    patterns = []
    try:
        conn = _conn()
        conn.row_factory = sqlite3.Row
        rows = conn.execute("""
            SELECT module, error_type, occurrence_count, sample_message
            FROM error_aggregation
            WHERE last_seen >= ? AND occurrence_count >= 3 AND alerted = 0
        """, (one_hour_ago,)).fetchall()

        for row in rows:
            pattern = {
                "module":     row["module"],
                "error_type": row["error_type"],
                "count":      row["occurrence_count"],
                "message":    row["sample_message"][:100],
            }
            patterns.append(pattern)

            # Mark as alerted
            conn.execute(
                "UPDATE error_aggregation SET alerted = 1 WHERE module = ? AND error_type = ?",
                (row["module"], row["error_type"]),
            )

            # Telegram alert
            if tg_notifier:
                tg_notifier.send(
                    f"⚠️ <b>RECURRING ERROR</b>\n"
                    f"Module: {row['module']}\n"
                    f"Type: {row['error_type']}\n"
                    f"Count: {row['occurrence_count']}x in 1h\n"
                    f"Message: {row['sample_message'][:80]}"
                )

        conn.commit()
        conn.close()
    except Exception:
        pass
    return patterns

def reset_error_aggregation():
    """Reset alerted flag for error aggregation (called daily)."""
    try:
        conn = _conn()
        conn.execute("UPDATE error_aggregation SET alerted = 0, occurrence_count = 0")
        conn.commit()
        conn.close()
    except Exception:
        pass

# ═══════════════════════════════════════════════════════════
# LOG ROTATION
# ═══════════════════════════════════════════════════════════

def rotate_logs(retention_days: int = None):
    """Delete structured_logs older than retention_days."""
    days   = retention_days or LOG_RETENTION
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    try:
        conn = _conn()
        cur  = conn.cursor()
        cur.execute("DELETE FROM structured_logs WHERE timestamp < ?", (cutoff,))
        deleted = cur.rowcount
        conn.commit()
        conn.close()
        if deleted > 0:
            logger = StructuredLogger("aria_logging")
            logger.info(f"Log rotation: deleted {deleted} entries older than {days} days")
    except Exception:
        pass

# ═══════════════════════════════════════════════════════════
# QUERY HELPERS (for dashboard / health API)
# ═══════════════════════════════════════════════════════════

def get_log_summary(hours: int = 24) -> dict:
    """Get log level counts for the last N hours."""
    since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    result = {"DEBUG": 0, "INFO": 0, "WARNING": 0, "ERROR": 0, "CRITICAL": 0}
    try:
        conn = _conn()
        rows = conn.execute("""
            SELECT level, COUNT(*) as cnt
            FROM structured_logs WHERE timestamp >= ?
            GROUP BY level
        """, (since,)).fetchall()
        for row in rows:
            result[row[0]] = row[1]
        conn.close()
    except Exception:
        pass
    return result

def get_recent_errors(limit: int = 10) -> list:
    """Get the most recent error log entries."""
    try:
        conn = _conn()
        conn.row_factory = sqlite3.Row
        rows = conn.execute("""
            SELECT timestamp, module, message, correlation_id, symbol, extra_data
            FROM structured_logs
            WHERE level IN ('ERROR', 'CRITICAL')
            ORDER BY id DESC LIMIT ?
        """, (limit,)).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    except Exception:
        return []

def get_slow_operations(min_ms: float = 5000, limit: int = 10) -> list:
    """Get operations that exceeded min_ms duration."""
    try:
        conn = _conn()
        conn.row_factory = sqlite3.Row
        rows = conn.execute("""
            SELECT timestamp, module, function, message, duration_ms, symbol
            FROM structured_logs
            WHERE duration_ms >= ? AND duration_ms IS NOT NULL
            ORDER BY duration_ms DESC LIMIT ?
        """, (min_ms, limit)).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    except Exception:
        return []

def get_logs_by_correlation(correlation_id: str) -> list:
    """Get all log entries for a specific correlation ID."""
    try:
        conn = _conn()
        conn.row_factory = sqlite3.Row
        rows = conn.execute("""
            SELECT timestamp, level, module, function, message, symbol, duration_ms
            FROM structured_logs
            WHERE correlation_id = ?
            ORDER BY id ASC
        """, (correlation_id,)).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    except Exception:
        return []

def get_error_aggregation_summary() -> list:
    """Get all error aggregation entries, sorted by occurrence count."""
    try:
        conn = _conn()
        conn.row_factory = sqlite3.Row
        rows = conn.execute("""
            SELECT module, error_type, occurrence_count, first_seen,
                   last_seen, sample_message, alerted
            FROM error_aggregation
            ORDER BY occurrence_count DESC
            LIMIT 20
        """).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    except Exception:
        return []

# ═══════════════════════════════════════════════════════════
# SELF-TEST
# ═══════════════════════════════════════════════════════════

if __name__ == "__main__":
    print("=== ARIA Structured Logging Self-Test ===\n")

    # Test correlation ID
    cid = generate_correlation_id()
    set_correlation_id(cid)
    print(f"  Correlation ID: {cid}")
    assert get_current_correlation_id() == cid

    # Test StructuredLogger
    log = StructuredLogger("self_test")
    log.info("Test info message")
    log.warning("Test warning", symbol="BTC")
    log.debug("Test debug with extra", extra_field="value")

    # Test error logging with aggregation
    try:
        raise ValueError("Test error for logging system")
    except Exception as e:
        log.error("Caught test error", error=e, symbol="ETH")

    # Test perf_log decorator
    @perf_log("self_test", "slow_function")
    def _slow():
        time.sleep(0.05)
        return 42

    result = _slow()
    assert result == 42

    # Test perf_context
    with perf_context("self_test", "timed_block", symbol="SOL"):
        time.sleep(0.02)

    # Test error aggregation
    for _ in range(3):
        aggregate_error("test_module", "TestError", "repeated error message")

    patterns = check_error_patterns()
    print(f"  Error patterns detected: {len(patterns)}")

    # Test log summary
    summary = get_log_summary(1)
    print(f"  Log summary (1h): {summary}")

    # Test recent errors
    errors = get_recent_errors(5)
    print(f"  Recent errors: {len(errors)}")

    # Test correlation trace
    trace = get_logs_by_correlation(cid)
    print(f"  Logs for correlation {cid}: {len(trace)} entries")

    # Test log rotation (with very short retention for test)
    rotate_logs(retention_days=365)  # Won't delete anything recent

    print("\n  Log summary:", json.dumps(get_log_summary(1), indent=2))
    print("  Error aggregation:", json.dumps(get_error_aggregation_summary(), indent=2))

    print("\n[OK] Structured Logging module OK")
