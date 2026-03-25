import json
import os
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path


APP_DIR = Path(os.getenv("ARIA_APP_DIR", ".")).resolve()
LOG_DIR = APP_DIR / "logs"
STATUS_PATH = LOG_DIR / "watchdog-status.json"
ALERT_LOG_PATH = LOG_DIR / "watchdog-alerts.log"
AGENT_OUT = LOG_DIR / "aria-agent-out.log"
AGENT_ERR = LOG_DIR / "aria-agent-error.log"

CHECK_INTERVAL_SEC = int(os.getenv("WATCHDOG_INTERVAL_SEC", "60"))
MAX_ALLOWED_RESTARTS_PER_HOUR = int(os.getenv("WATCHDOG_MAX_RESTARTS_PER_HOUR", "6"))
MAX_ALLOWED_ERRORS_PER_HOUR = int(os.getenv("WATCHDOG_MAX_ERRORS_PER_HOUR", "30"))
MAX_ALLOWED_WS_RECONNECTS_PER_HOUR = int(os.getenv("WATCHDOG_MAX_WS_RECONNECTS_PER_HOUR", "25"))
_PREV_RESTARTS = {}
_RESTART_EVENTS = []


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _append_alert(msg: str):
    ALERT_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with ALERT_LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(f"{_utc_now_iso()} | {msg}\n")


def _read_tail_lines(path: Path, n: int = 2000) -> list[str]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8", errors="replace") as f:
        lines = f.readlines()
    return lines[-n:]


def _count_recent(lines: list[str], needle: str, horizon_sec: int = 3600) -> int:
    now = time.time()
    count = 0
    for ln in lines:
        if needle.lower() not in ln.lower():
            continue
        # Log format begins with "YYYY-MM-DD HH:MM:SS"
        ts = ln[:19]
        try:
            dt = datetime.strptime(ts, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
            if now - dt.timestamp() <= horizon_sec:
                count += 1
        except Exception:
            # If timestamp parse fails, still count as signal.
            count += 1
    return count


def _pm2_jlist() -> list[dict]:
    try:
        out = subprocess.check_output(["pm2", "jlist"], text=True, stderr=subprocess.STDOUT)
        return json.loads(out)
    except Exception:
        return []


def collect_status() -> dict:
    procs = _pm2_jlist()
    proc_map = {}
    for p in procs:
        name = p.get("name")
        pm2_env = p.get("pm2_env", {})
        proc_map[name] = {
            "status": pm2_env.get("status"),
            "restarts": int(pm2_env.get("restart_time", 0)),
            "uptime_ms": int(pm2_env.get("pm_uptime", 0)),
            "unstable_restarts": int(pm2_env.get("unstable_restarts", 0)),
        }

    out_lines = _read_tail_lines(AGENT_OUT, n=2500)
    err_lines = _read_tail_lines(AGENT_ERR, n=1200)
    err_like = _count_recent(out_lines, " error ") + _count_recent(err_lines, "error")
    ws_reconnect = _count_recent(out_lines, "WS reconnecting")
    ws_closed = _count_recent(out_lines, "WS closed")

    return {
        "ts_utc": _utc_now_iso(),
        "processes": proc_map,
        "signals_1h": {
            "error_like": err_like,
            "ws_reconnect": ws_reconnect,
            "ws_closed": ws_closed,
        },
        "thresholds": {
            "max_restarts_per_hour": MAX_ALLOWED_RESTARTS_PER_HOUR,
            "max_errors_per_hour": MAX_ALLOWED_ERRORS_PER_HOUR,
            "max_ws_reconnects_per_hour": MAX_ALLOWED_WS_RECONNECTS_PER_HOUR,
        },
    }


def evaluate_and_alert(status: dict):
    global _PREV_RESTARTS, _RESTART_EVENTS
    p = status.get("processes", {})
    agent = p.get("aria-agent", {})
    now = time.time()
    curr_restarts = int(agent.get("restarts", 0))
    prev_restarts = int(_PREV_RESTARTS.get("aria-agent", curr_restarts))
    _PREV_RESTARTS["aria-agent"] = curr_restarts
    if curr_restarts > prev_restarts:
        for _ in range(curr_restarts - prev_restarts):
            _RESTART_EVENTS.append(now)
    one_hour_ago = now - 3600
    _RESTART_EVENTS = [t for t in _RESTART_EVENTS if t >= one_hour_ago]
    if len(_RESTART_EVENTS) >= MAX_ALLOWED_RESTARTS_PER_HOUR:
        _append_alert(f"RESTART_SPIKE aria-agent restarts_1h={len(_RESTART_EVENTS)}")
    signals = status.get("signals_1h", {})
    if int(signals.get("error_like", 0)) >= MAX_ALLOWED_ERRORS_PER_HOUR:
        _append_alert(f"ERROR_SPIKE count={signals.get('error_like')}")
    if int(signals.get("ws_reconnect", 0)) >= MAX_ALLOWED_WS_RECONNECTS_PER_HOUR:
        _append_alert(f"WS_RECONNECT_SPIKE count={signals.get('ws_reconnect')}")


def main():
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    while True:
        status = collect_status()
        STATUS_PATH.write_text(json.dumps(status, indent=2), encoding="utf-8")
        evaluate_and_alert(status)
        time.sleep(max(10, CHECK_INTERVAL_SEC))


if __name__ == "__main__":
    main()
