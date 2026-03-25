# ═══════════════════════════════════════════════════════════
# ARIA — Workflow Execution & Monitoring Engine v1.0
# Provides: WorkflowRegistry, WorkflowEngine, workflow events,
#           dependency tracking, dashboard API, Telegram alerts
# ═══════════════════════════════════════════════════════════
import os
import json
import time
import sqlite3
import threading
from datetime import datetime, timezone, timedelta
from enum import Enum
from dotenv import load_dotenv

load_dotenv()

DB_PATH    = os.getenv("DB_PATH", "aria.db")
MAX_RETRIES_DEFAULT = int(os.getenv("WORKFLOW_MAX_RETRIES", "2"))
ALERT_CONSECUTIVE   = int(os.getenv("WORKFLOW_ALERT_CONSECUTIVE_FAILURES", "3"))

from aria_logging import (
    StructuredLogger, generate_correlation_id,
    set_correlation_id, get_current_correlation_id,
    set_workflow_id, check_error_patterns,
)

log = StructuredLogger("aria_workflow")

# ═══════════════════════════════════════════════════════════
# DB SETUP
# ═══════════════════════════════════════════════════════════

def _conn():
    return sqlite3.connect(DB_PATH, timeout=10)

def init_workflow_db():
    """Create workflow tables if they don't exist."""
    conn = _conn()
    cur  = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS workflow_registry (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            name            TEXT    UNIQUE NOT NULL,
            schedule_desc   TEXT,
            timeout_sec     INTEGER DEFAULT 300,
            max_retries     INTEGER DEFAULT 1,
            dependencies    TEXT,
            enabled         INTEGER DEFAULT 1,
            created_at      TEXT    NOT NULL
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS workflow_runs (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            workflow_name   TEXT    NOT NULL,
            correlation_id  TEXT    NOT NULL,
            state           TEXT    DEFAULT 'PENDING',
            started_at      TEXT,
            finished_at     TEXT,
            duration_sec    REAL,
            input_summary   TEXT,
            output_summary  TEXT,
            error_msg       TEXT,
            retry_count     INTEGER DEFAULT 0,
            triggered_by    TEXT
        )
    """)
    cur.execute("""
        CREATE INDEX IF NOT EXISTS idx_runs_workflow
        ON workflow_runs(workflow_name)
    """)
    cur.execute("""
        CREATE INDEX IF NOT EXISTS idx_runs_correlation
        ON workflow_runs(correlation_id)
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS workflow_events (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            workflow_run_id INTEGER NOT NULL,
            correlation_id  TEXT    NOT NULL,
            event_name      TEXT    NOT NULL,
            event_data      TEXT,
            timestamp       TEXT    NOT NULL
        )
    """)
    cur.execute("""
        CREATE INDEX IF NOT EXISTS idx_events_run
        ON workflow_events(workflow_run_id)
    """)
    conn.commit()
    conn.close()
    log.info("Workflow DB tables initialized")

# Auto-init on import
try:
    init_workflow_db()
except Exception:
    pass

# ═══════════════════════════════════════════════════════════
# WORKFLOW STATE
# ═══════════════════════════════════════════════════════════

class WorkflowState(Enum):
    PENDING  = "PENDING"
    RUNNING  = "RUNNING"
    SUCCESS  = "SUCCESS"
    FAILED   = "FAILED"
    TIMEOUT  = "TIMEOUT"

# ═══════════════════════════════════════════════════════════
# WORKFLOW REGISTRY
# ═══════════════════════════════════════════════════════════

class WorkflowRegistry:
    """Manages workflow definitions and metadata."""

    def __init__(self):
        self._workflows = {}

    def register(self, name: str, handler: callable,
                 schedule_desc: str = "",
                 timeout_sec: int = 300,
                 max_retries: int = None,
                 dependencies: list = None):
        """Register a workflow by name with its handler function."""
        self._workflows[name] = {
            "name":          name,
            "handler":       handler,
            "schedule_desc": schedule_desc,
            "timeout_sec":   timeout_sec,
            "max_retries":   max_retries if max_retries is not None else MAX_RETRIES_DEFAULT,
            "dependencies":  dependencies or [],
        }
        # Persist to DB (upsert)
        ts = datetime.now(timezone.utc).isoformat()
        try:
            conn = _conn()
            conn.execute("""
                INSERT INTO workflow_registry
                    (name, schedule_desc, timeout_sec, max_retries, dependencies, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    schedule_desc = excluded.schedule_desc,
                    timeout_sec   = excluded.timeout_sec,
                    max_retries   = excluded.max_retries,
                    dependencies  = excluded.dependencies
            """, (
                name, schedule_desc, timeout_sec,
                max_retries if max_retries is not None else MAX_RETRIES_DEFAULT,
                json.dumps(dependencies or [], ensure_ascii=True),
                ts,
            ))
            conn.commit()
            conn.close()
        except Exception as e:
            log.warning(f"Registry DB save failed: {e}")

        log.info(f"Registered workflow: {name} (timeout={timeout_sec}s, retries={max_retries or MAX_RETRIES_DEFAULT})")

    def get(self, name: str) -> dict:
        """Get workflow definition by name."""
        return self._workflows.get(name)

    def list_all(self) -> list:
        """Return all registered workflows (without handler refs)."""
        return [
            {k: v for k, v in wf.items() if k != "handler"}
            for wf in self._workflows.values()
        ]

# ═══════════════════════════════════════════════════════════
# WORKFLOW ENGINE
# ═══════════════════════════════════════════════════════════

class WorkflowEngine:
    """Executes workflows with state tracking, events, and retries."""

    def __init__(self, registry: WorkflowRegistry, tg_notifier=None):
        self.registry = registry
        self.tg       = tg_notifier
        self._current_run_id = None

    def execute(self, workflow_name: str, triggered_by: str = None,
                **kwargs) -> dict:
        """
        Execute a registered workflow with full lifecycle:
        1. Generate correlation_id
        2. Create workflow_run record (PENDING -> RUNNING)
        3. Call handler with all kwargs
        4. Update state to SUCCESS/FAILED
        5. Retry on failure if retries remain
        6. Alert after consecutive failures
        Returns: {run_id, correlation_id, state, duration_sec, output_summary}
        """
        wf = self.registry.get(workflow_name)
        if not wf:
            log.error(f"Workflow not found: {workflow_name}")
            return {"state": "NOT_FOUND", "error": f"Workflow '{workflow_name}' not registered"}

        # 1. Generate correlation ID
        cid = generate_correlation_id()
        set_correlation_id(cid)

        # 2. Create run record
        run_id = self._create_run(workflow_name, cid, triggered_by, kwargs)
        self._current_run_id = run_id
        set_workflow_id(str(run_id))

        log.info(f"Starting workflow '{workflow_name}' [run={run_id}, cid={cid}]")

        # 3. Execute with retry
        max_retries = wf.get("max_retries", MAX_RETRIES_DEFAULT)
        last_error  = None
        state       = WorkflowState.FAILED
        output      = None
        duration    = 0

        for attempt in range(max_retries + 1):
            start_time = time.time()
            try:
                self._update_state(run_id, WorkflowState.RUNNING)
                self.emit_event(run_id, "workflow_started", {
                    "attempt": attempt + 1,
                    "max_retries": max_retries,
                })

                # Call the handler
                output = wf["handler"](**kwargs)

                duration = round(time.time() - start_time, 2)
                state    = WorkflowState.SUCCESS
                self._update_state(run_id, state, duration=duration,
                                   output_summary=_summarize_output(output))
                self.emit_event(run_id, "workflow_completed", {
                    "duration_sec": duration,
                    "attempt": attempt + 1,
                })
                log.info(
                    f"Workflow '{workflow_name}' completed in {duration:.1f}s [run={run_id}]"
                )
                break

            except Exception as e:
                import traceback
                duration   = round(time.time() - start_time, 2)
                last_error = str(e)[:500]
                tb_str     = traceback.format_exc()
                log.error(
                    f"Workflow '{workflow_name}' failed (attempt {attempt+1}/{max_retries+1}): {e}\n{tb_str}",
                    error=e,
                )
                self.emit_event(run_id, "workflow_error", {
                    "attempt": attempt + 1,
                    "error": last_error,
                    "duration_sec": duration,
                })

                if attempt < max_retries:
                    log.info(f"Retrying workflow '{workflow_name}'...")
                    self._update_retry(run_id, attempt + 1)
                    time.sleep(2)  # Brief pause before retry
                else:
                    state = WorkflowState.FAILED
                    self._update_state(run_id, state, duration=duration,
                                       error_msg=last_error)

        # 4. Check consecutive failures and alert
        if state == WorkflowState.FAILED:
            self._check_consecutive_failures(workflow_name)

        self._current_run_id = None
        return {
            "run_id":         run_id,
            "correlation_id": cid,
            "state":          state.value,
            "duration_sec":   duration,
            "output_summary": _summarize_output(output) if output else None,
            "error":          last_error if state == WorkflowState.FAILED else None,
        }

    def emit_event(self, run_id: int = None, event_name: str = "",
                   event_data: dict = None):
        """Record a workflow step event."""
        rid = run_id or self._current_run_id
        if not rid:
            return
        cid = get_current_correlation_id() or ""
        ts  = datetime.now(timezone.utc).isoformat()
        try:
            conn = _conn()
            conn.execute("""
                INSERT INTO workflow_events
                    (workflow_run_id, correlation_id, event_name, event_data, timestamp)
                VALUES (?, ?, ?, ?, ?)
            """, (rid, cid, event_name,
                  json.dumps(event_data, default=str, ensure_ascii=True)[:2000] if event_data else None,
                  ts))
            conn.commit()
            conn.close()
        except Exception as e:
            log.warning(f"Event save failed: {e}")

    def get_current_run_id(self) -> int:
        """Get the current workflow run ID (for event emission from handlers)."""
        return self._current_run_id

    # ── Internal DB methods ──────────────────────────────────

    def _create_run(self, name: str, cid: str, triggered_by: str,
                    kwargs: dict) -> int:
        ts = datetime.now(timezone.utc).isoformat()
        input_summary = {k: str(v)[:50] for k, v in kwargs.items()
                         if k not in ("tg", "claude", "tg_notifier")}
        try:
            conn = _conn()
            cur  = conn.cursor()
            cur.execute("""
                INSERT INTO workflow_runs
                    (workflow_name, correlation_id, state, started_at,
                     input_summary, triggered_by)
                VALUES (?, ?, 'PENDING', ?, ?, ?)
            """, (name, cid, ts,
                  json.dumps(input_summary, default=str, ensure_ascii=True)[:1000],
                  triggered_by))
            run_id = cur.lastrowid
            conn.commit()
            conn.close()
            return run_id
        except Exception as e:
            log.error(f"Create run record failed: {e}")
            return 0

    def _update_state(self, run_id: int, state: WorkflowState,
                      duration: float = None, output_summary: str = None,
                      error_msg: str = None):
        ts = datetime.now(timezone.utc).isoformat()
        try:
            conn = _conn()
            conn.execute("""
                UPDATE workflow_runs SET
                    state = ?, finished_at = ?, duration_sec = ?,
                    output_summary = ?, error_msg = ?
                WHERE id = ?
            """, (state.value, ts if state != WorkflowState.RUNNING else None,
                  duration, output_summary, error_msg, run_id))
            conn.commit()
            conn.close()
        except Exception as e:
            log.warning(f"Update run state failed: {e}")

    def _update_retry(self, run_id: int, retry_count: int):
        try:
            conn = _conn()
            conn.execute(
                "UPDATE workflow_runs SET retry_count = ?, state = 'PENDING' WHERE id = ?",
                (retry_count, run_id),
            )
            conn.commit()
            conn.close()
        except Exception:
            pass

    def _check_consecutive_failures(self, workflow_name: str):
        """Alert if last N runs all failed."""
        try:
            conn = _conn()
            rows = conn.execute("""
                SELECT state FROM workflow_runs
                WHERE workflow_name = ?
                ORDER BY id DESC LIMIT ?
            """, (workflow_name, ALERT_CONSECUTIVE)).fetchall()
            conn.close()

            if len(rows) >= ALERT_CONSECUTIVE:
                all_failed = all(r[0] in ("FAILED", "TIMEOUT") for r in rows)
                if all_failed and self.tg:
                    self.tg.send(
                        f"🚨 <b>WORKFLOW ALERT</b>\n"
                        f"Workflow: {workflow_name}\n"
                        f"Failed {ALERT_CONSECUTIVE} consecutive times!\n"
                        f"Check logs for details."
                    )
                    log.critical(
                        f"Workflow '{workflow_name}' failed {ALERT_CONSECUTIVE} consecutive times"
                    )
        except Exception:
            pass

# ═══════════════════════════════════════════════════════════
# DASHBOARD / STATUS API
# ═══════════════════════════════════════════════════════════

def get_workflow_dashboard() -> dict:
    """
    Return comprehensive workflow status for dashboard/health API:
    - All registered workflows with last run info
    - Success rate per workflow (last 50 runs)
    - Average duration per workflow
    - Currently running workflows
    - Last N events
    """
    result = {
        "workflows":       [],
        "active_runs":     [],
        "recent_events":   [],
        "total_runs_24h":  0,
        "success_rate_24h": 0,
    }
    try:
        conn = _conn()
        conn.row_factory = sqlite3.Row

        # Registered workflows with last run
        reg_rows = conn.execute(
            "SELECT name, schedule_desc, timeout_sec, max_retries, enabled "
            "FROM workflow_registry ORDER BY name"
        ).fetchall()

        for reg in reg_rows:
            name = reg["name"]
            # Last run
            last = conn.execute(
                "SELECT state, duration_sec, started_at, error_msg "
                "FROM workflow_runs WHERE workflow_name = ? "
                "ORDER BY id DESC LIMIT 1",
                (name,),
            ).fetchone()
            # Success rate (last 50)
            stats = conn.execute("""
                SELECT COUNT(*) as total,
                       SUM(CASE WHEN state='SUCCESS' THEN 1 ELSE 0 END) as successes,
                       AVG(duration_sec) as avg_dur
                FROM (SELECT state, duration_sec FROM workflow_runs
                      WHERE workflow_name = ? ORDER BY id DESC LIMIT 50)
            """, (name,)).fetchone()

            result["workflows"].append({
                "name":           name,
                "schedule":       reg["schedule_desc"],
                "timeout_sec":    reg["timeout_sec"],
                "enabled":        bool(reg["enabled"]),
                "last_run": {
                    "state":      last["state"] if last else None,
                    "duration":   last["duration_sec"] if last else None,
                    "started_at": last["started_at"] if last else None,
                    "error":      last["error_msg"] if last else None,
                } if last else None,
                "stats": {
                    "total_runs":    stats["total"] if stats else 0,
                    "success_rate":  round(
                        (stats["successes"] or 0) / max(stats["total"] or 1, 1) * 100, 1
                    ) if stats else 0,
                    "avg_duration":  round(stats["avg_dur"] or 0, 2) if stats else 0,
                },
            })

        # Currently running
        active = conn.execute(
            "SELECT id, workflow_name, correlation_id, started_at "
            "FROM workflow_runs WHERE state = 'RUNNING'"
        ).fetchall()
        result["active_runs"] = [dict(a) for a in active]

        # Recent events (last 20)
        events = conn.execute(
            "SELECT workflow_run_id, event_name, event_data, timestamp "
            "FROM workflow_events ORDER BY id DESC LIMIT 20"
        ).fetchall()
        result["recent_events"] = [dict(e) for e in events]

        # 24h totals
        since_24h = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
        totals = conn.execute("""
            SELECT COUNT(*) as total,
                   SUM(CASE WHEN state='SUCCESS' THEN 1 ELSE 0 END) as successes
            FROM workflow_runs WHERE started_at >= ?
        """, (since_24h,)).fetchone()
        result["total_runs_24h"]   = totals["total"] or 0
        result["success_rate_24h"] = round(
            (totals["successes"] or 0) / max(totals["total"] or 1, 1) * 100, 1
        )

        conn.close()
    except Exception as e:
        result["error"] = str(e)

    return result

def get_workflow_run_history(workflow_name: str, limit: int = 20) -> list:
    """Get recent runs for a specific workflow."""
    try:
        conn = _conn()
        conn.row_factory = sqlite3.Row
        rows = conn.execute("""
            SELECT id, correlation_id, state, started_at, finished_at,
                   duration_sec, error_msg, retry_count
            FROM workflow_runs
            WHERE workflow_name = ?
            ORDER BY id DESC LIMIT ?
        """, (workflow_name, limit)).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    except Exception:
        return []

def get_workflow_events(run_id: int) -> list:
    """Get all events for a specific workflow run."""
    try:
        conn = _conn()
        conn.row_factory = sqlite3.Row
        rows = conn.execute("""
            SELECT event_name, event_data, timestamp
            FROM workflow_events
            WHERE workflow_run_id = ?
            ORDER BY id ASC
        """, (run_id,)).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    except Exception:
        return []

def get_dependency_chain(correlation_id: str) -> list:
    """Trace which workflows triggered downstream actions for a correlation_id."""
    try:
        conn = _conn()
        conn.row_factory = sqlite3.Row
        rows = conn.execute("""
            SELECT id, workflow_name, correlation_id, state,
                   duration_sec, triggered_by
            FROM workflow_runs
            WHERE correlation_id = ? OR triggered_by = ?
            ORDER BY id ASC
        """, (correlation_id, correlation_id)).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    except Exception:
        return []

# ═══════════════════════════════════════════════════════════
# HELPERS
# ═══════════════════════════════════════════════════════════

def _summarize_output(output) -> str:
    """Create a brief summary of a workflow's output."""
    if output is None:
        return None
    if isinstance(output, dict):
        # Extract key metrics
        summary = {}
        for key in ("buy_confirmed", "signals_found", "errors", "grade",
                     "state", "total_trades", "status"):
            if key in output:
                summary[key] = output[key]
        if not summary:
            summary = {k: str(v)[:50] for k, v in list(output.items())[:5]}
        return json.dumps(summary, default=str, ensure_ascii=True)[:500]
    return str(output)[:500]

# ═══════════════════════════════════════════════════════════
# SELF-TEST
# ═══════════════════════════════════════════════════════════

if __name__ == "__main__":
    print("=== ARIA Workflow Engine Self-Test ===\n")

    registry = WorkflowRegistry()

    # Register test workflows
    def _mock_scan(**kwargs):
        time.sleep(0.05)
        return {"buy_confirmed": 2, "signals_found": 5}

    def _mock_failing(**kwargs):
        raise RuntimeError("Simulated failure for testing")

    registry.register("test_scan", _mock_scan, schedule_desc="every 1 min", timeout_sec=10)
    registry.register("test_fail", _mock_failing, schedule_desc="manual", max_retries=1)

    print(f"  Registered: {[w['name'] for w in registry.list_all()]}")

    # Test successful execution
    engine = WorkflowEngine(registry)
    result = engine.execute("test_scan", foo="bar")
    print(f"  Scan result: state={result['state']}, duration={result['duration_sec']}s")
    assert result["state"] == "SUCCESS"

    # Test with events
    engine.emit_event(result["run_id"], "custom_event", {"test": True})

    # Test failing workflow (with retry)
    result2 = engine.execute("test_fail")
    print(f"  Fail result: state={result2['state']}, error={result2['error'][:50]}")
    assert result2["state"] == "FAILED"

    # Test dashboard
    dashboard = get_workflow_dashboard()
    print(f"\n  Dashboard:")
    print(f"    Workflows: {len(dashboard['workflows'])}")
    print(f"    Total runs 24h: {dashboard['total_runs_24h']}")
    print(f"    Success rate 24h: {dashboard['success_rate_24h']}%")

    for wf in dashboard["workflows"]:
        lr = wf.get("last_run") or {}
        print(f"    [{wf['name']}] last={lr.get('state','—')} "
              f"success_rate={wf['stats']['success_rate']}% "
              f"avg_dur={wf['stats']['avg_duration']}s")

    # Test run history
    history = get_workflow_run_history("test_scan")
    print(f"  Run history for test_scan: {len(history)} runs")

    # Test events
    events = get_workflow_events(result["run_id"])
    print(f"  Events for run {result['run_id']}: {len(events)}")

    # Test dependency chain
    chain = get_dependency_chain(result["correlation_id"])
    print(f"  Dependency chain: {len(chain)} entries")

    print("\n[OK] Workflow Engine module OK")
