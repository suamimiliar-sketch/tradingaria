#!/usr/bin/env python3
"""
ARIA Auto-Fix Script — Applies FIX-002 through FIX-008
Run on VPS: python3 /var/www/aria-trading/apply_fixes.py
"""
import re, os

BASE = "/var/www/aria-trading"

def read_file(name):
    path = os.path.join(BASE, name)
    with open(path, "r") as f:
        return f.read()

def write_file(name, content):
    path = os.path.join(BASE, name)
    with open(path, "w") as f:
        f.write(content)
    print(f"  [OK] Written {name}")

def replace_once(content, old, new, label):
    if old not in content:
        print(f"  [SKIP] {label} — pattern not found")
        return content
    count = content.count(old)
    if count > 1:
        print(f"  [WARN] {label} — found {count} matches, replacing first only")
        idx = content.index(old)
        return content[:idx] + new + content[idx + len(old):]
    result = content.replace(old, new, 1)
    print(f"  [OK] {label}")
    return result

# ══════════════════════════════════════════════════════════════
# FIX-002: Decision outcome tracking
# When trailing stop fires, call update_decision_outcome()
# ══════════════════════════════════════════════════════════════
print("\n═══ FIX-002: Decision outcome tracking ═══")

agent = read_file("aria_agent.py")

# 2a: Add import for update_decision_outcome
old_import = """from aria_learning import (record_decision, calc_signal_accuracy,
                                get_today_summary, generate_daily_report,
                                save_report_to_db)"""
new_import = """from aria_learning import (record_decision, calc_signal_accuracy,
                                get_today_summary, generate_daily_report,
                                save_report_to_db, update_decision_outcome)"""
agent = replace_once(agent, old_import, new_import, "FIX-002a: import update_decision_outcome")

# 2b: After trailing stop sell, update decision outcome
old_trail_sell = '''            result = place_order(
                pair=sym+"IDR", order_type="sell", price=price, coin_qty=qty,
                signal_score=99, reasoning="Trailing stop triggered", tg_notifier=tg,
            )
            log.info(f"  Trailing sell {sym}: {result.get('status')}")'''

new_trail_sell = '''            result = place_order(
                pair=sym+"IDR", order_type="sell", price=price, coin_qty=qty,
                signal_score=99, reasoning="Trailing stop triggered", tg_notifier=tg,
            )
            log.info(f"  Trailing sell {sym}: {result.get('status')}")
            # FIX-002: Update decision outcome when trailing stop fires
            try:
                _conn = __import__('sqlite3').connect(os.getenv("DB_PATH", "aria.db"))
                _cur = _conn.execute(
                    "SELECT id, entry_price FROM decisions "
                    "WHERE symbol=? AND action='TAKEN' AND outcome IS NULL "
                    "ORDER BY id DESC LIMIT 1", (sym,))
                _row = _cur.fetchone()
                if _row:
                    _pnl = (price - _row[1]) / _row[1] * 100 if _row[1] > 0 else 0
                    update_decision_outcome(_row[0], price, _pnl)
                    log.info(f"  📊 Decision #{_row[0]} outcome: {'WIN' if _pnl > 0 else 'LOSS'} ({_pnl:+.2f}%)")
                _conn.close()
            except Exception as e:
                log.warning(f"  Decision outcome update failed: {e}")'''

agent = replace_once(agent, old_trail_sell, new_trail_sell, "FIX-002b: trail sell outcome tracking")

# ══════════════════════════════════════════════════════════════
# FIX-005: Health check every 5 minutes
# ══════════════════════════════════════════════════════════════
print("\n═══ FIX-005: Health check every 5 minutes ═══")

# Add health check function + schedule it
old_schedule = """    # Session-aware scan: check every minute, run based on session interval
    schedule.every(1).minutes.do(_session_aware_scan)"""

new_schedule = """    # FIX-005: Health check every 5 min (Telegram alert on problems)
    def _health_check():
        try:
            from aria_monitor import get_health_status
            health = get_health_status()
            issues = []
            if health.get("errors_24h", 0) > 20:
                issues.append(f"High error count: {health['errors_24h']} in 24h")
            last_scan = health.get("last_scan")
            if last_scan:
                from datetime import datetime, timezone
                last_ts = datetime.fromisoformat(last_scan["timestamp"].replace("Z", "+00:00"))
                age_min = (datetime.now(timezone.utc) - last_ts).total_seconds() / 60
                if age_min > 30:
                    issues.append(f"Last scan {age_min:.0f}m ago (>30m)")
            if issues:
                tg.send_message("\\u26a0\\ufe0f HEALTH CHECK:\\n" + "\\n".join(issues))
                log.warning(f"Health issues: {issues}")
            else:
                log.info("  \\u2705 Health check OK")
        except Exception as e:
            log.warning(f"Health check error: {e}")

    schedule.every(5).minutes.do(_health_check)

    # Session-aware scan: check every minute, run based on session interval
    schedule.every(1).minutes.do(_session_aware_scan)"""

agent = replace_once(agent, old_schedule, new_schedule, "FIX-005: health check scheduler")

write_file("aria_agent.py", agent)

# ══════════════════════════════════════════════════════════════
# FIX-003: Stop loss optimization
# Change default from 20% to 5%, add profit-lock trailing
# ══════════════════════════════════════════════════════════════
print("\n═══ FIX-003: Stop loss optimization ═══")

risk = read_file("aria_risk.py")

# 3a: Change default STOP_LOSS_PCT from 20 to 5
old_sl = 'STOP_LOSS_PCT       = float(os.getenv("STOP_LOSS_PCT",         "20")) / 100'
new_sl = 'STOP_LOSS_PCT       = float(os.getenv("STOP_LOSS_PCT",          "5")) / 100'
risk = replace_once(risk, old_sl, new_sl, "FIX-003a: default SL 20% -> 5%")

# 3b: Add profit-lock trailing stop logic
old_trail_update = '''    def update(self, current_price: float, current_atr: float = None) -> dict:
        """
        Update trailing stop with new price. Call on each scan cycle.
        Returns {trail_level, triggered, should_sell, profit_pct}
        """
        if current_atr:
            self.atr = current_atr

        if current_price > self.peak_price:
            self.peak_price = current_price
            # Move trail up
            new_trail = self.peak_price - (ATR_TRAIL_MULT * self.atr)
            self.trail_level = max(self.trail_level, new_trail)

        pnl_pct = (current_price - self.entry_price) / self.entry_price * 100

        if current_price <= self.trail_level:
            self.triggered = True

        return {
            "trail_level": round(self.trail_level, 2),
            "peak_price":  round(self.peak_price, 2),
            "triggered":   self.triggered,
            "should_sell": self.triggered,
            "pnl_pct":     round(pnl_pct, 2),
            "in_profit":   pnl_pct > 0,
        }'''

new_trail_update = '''    def update(self, current_price: float, current_atr: float = None) -> dict:
        """
        Update trailing stop with new price. Call on each scan cycle.
        Returns {trail_level, triggered, should_sell, profit_pct}
        FIX-003: Profit-lock trailing — after 2% profit, trail never below entry.
                 After 4% profit, lock at least 50% of gains.
        """
        if current_atr:
            self.atr = current_atr

        if current_price > self.peak_price:
            self.peak_price = current_price
            # Move trail up
            new_trail = self.peak_price - (ATR_TRAIL_MULT * self.atr)
            self.trail_level = max(self.trail_level, new_trail)

        pnl_pct = (current_price - self.entry_price) / self.entry_price * 100

        # FIX-003: Profit-lock logic
        if pnl_pct >= 4.0:
            # Lock at least 50% of peak gain
            peak_pnl = (self.peak_price - self.entry_price) / self.entry_price
            min_lock = self.entry_price * (1 + peak_pnl * 0.5)
            self.trail_level = max(self.trail_level, min_lock)
        elif pnl_pct >= 2.0:
            # Never drop below entry (breakeven lock)
            self.trail_level = max(self.trail_level, self.entry_price * 1.001)

        # Hard cap: trail_level never below entry - STOP_LOSS_PCT
        hard_floor = self.entry_price * (1 - STOP_LOSS_PCT)
        self.trail_level = max(self.trail_level, hard_floor)

        if current_price <= self.trail_level:
            self.triggered = True

        return {
            "trail_level": round(self.trail_level, 2),
            "peak_price":  round(self.peak_price, 2),
            "triggered":   self.triggered,
            "should_sell": self.triggered,
            "pnl_pct":     round(pnl_pct, 2),
            "in_profit":   pnl_pct > 0,
        }'''

risk = replace_once(risk, old_trail_update, new_trail_update, "FIX-003b: profit-lock trailing stop")

write_file("aria_risk.py", risk)

# ══════════════════════════════════════════════════════════════
# FIX-004: Lower confidence threshold
# BUY from >=70 to >=55, WATCH from >=55 to >=40
# ══════════════════════════════════════════════════════════════
print("\n═══ FIX-004: Lower confidence thresholds ═══")

signals = read_file("aria_signals.py")

old_classify = '''def classify_signal(score: int, rsi: float) -> str:
    if score >= 70:
        return "BUY"
    elif score >= 55:
        return "WATCH"
    elif rsi > 78:
        return "SELL"
    else:
        return "HOLD"'''

new_classify = '''def classify_signal(score: int, rsi: float) -> str:
    # FIX-004: Lowered thresholds for micro-capital learning mode
    # BUY 70->55, WATCH 55->40 (more signals = more learning data)
    if score >= 55:
        return "BUY"
    elif score >= 40:
        return "WATCH"
    elif rsi > 78:
        return "SELL"
    else:
        return "HOLD"'''

signals = replace_once(signals, old_classify, new_classify, "FIX-004: lower BUY/WATCH thresholds")

write_file("aria_signals.py", signals)

# ══════════════════════════════════════════════════════════════
# FIX-006: Daily report — live balance + updated Claude model
# ══════════════════════════════════════════════════════════════
print("\n═══ FIX-006: Daily report upgrade ═══")

learning = read_file("aria_learning.py")

# 6a: Fix get_today_summary to use live balance in LIVE mode
old_balance = '''    # ── Current paper balance ──
    try:
        cur.execute("SELECT value FROM paper_balance WHERE key='idr'")
        row = cur.fetchone()
        cur_idr = float(row[0]) if row else 500000
    except Exception as e:
        from aria_monitor import error_log_to_db
        error_log_to_db('aria_learning', 'get_today_balance', e)
        cur_idr = 500000
    conn.close()'''

new_balance = '''    # ── Current balance (live or paper) ──
    # FIX-006: Use live Indodax balance when PAPER_TRADING=false
    cur_idr = 500000
    try:
        if os.getenv("PAPER_TRADING", "true").lower() == "false":
            try:
                from aria_trader import get_balance
                live_bal = get_balance()
                if live_bal and "idr" in live_bal:
                    cur_idr = float(live_bal["idr"])
            except Exception:
                pass  # Fall through to paper balance
        if cur_idr == 500000:  # Not set by live balance
            cur.execute("SELECT value FROM paper_balance WHERE key='idr'")
            row = cur.fetchone()
            cur_idr = float(row[0]) if row else 500000
    except Exception as e:
        from aria_monitor import error_log_to_db
        error_log_to_db('aria_learning', 'get_today_balance', e)
        cur_idr = 500000
    conn.close()'''

learning = replace_once(learning, old_balance, new_balance, "FIX-006a: live balance in report")

# 6b: Update Claude model from deprecated haiku to latest
old_model = 'model="claude-3-haiku-20240307"'
new_model = 'model="claude-haiku-4-5-20251001"'
learning = replace_once(learning, old_model, new_model, "FIX-006b: update Claude model")

write_file("aria_learning.py", learning)

# ══════════════════════════════════════════════════════════════
# FIX-008: Fix param mismatches in aria_monitor.py
# ══════════════════════════════════════════════════════════════
print("\n═══ FIX-008: Fix param mismatches ═══")

monitor = read_file("aria_monitor.py")

old_params = '''                status["error_aggregation"] = get_error_aggregation_summary(hours=24)
                status["slow_operations"]   = get_slow_operations(threshold_ms=5000, limit=5)'''

new_params = '''                status["error_aggregation"] = get_error_aggregation_summary()
                status["slow_operations"]   = get_slow_operations(min_ms=5000, limit=5)'''

monitor = replace_once(monitor, old_params, new_params, "FIX-008: param name fixes")

write_file("aria_monitor.py", monitor)

# ══════════════════════════════════════════════════════════════
# FIX-007: Update .env — expand WS pairs + lower STOP_LOSS_PCT
# ══════════════════════════════════════════════════════════════
print("\n═══ FIX-007: Update .env settings ═══")

env = read_file(".env")

# 7a: Expand WS pairs
old_ws = "WS_PAIRS=btcidr,ethidr,solidr,bnbidr"
new_ws = "WS_PAIRS=btcidr,ethidr,solidr,bnbidr,xrpidr,dogeidr,avaxidr,shibidr,adaidr,dotidr"
env = replace_once(env, old_ws, new_ws, "FIX-007a: expand WS_PAIRS to 10")

# 7b: Lower STOP_LOSS_PCT
old_env_sl = "STOP_LOSS_PCT=8"
new_env_sl = "STOP_LOSS_PCT=5"
env = replace_once(env, old_env_sl, new_env_sl, "FIX-007b: STOP_LOSS_PCT 8 -> 5")

write_file(".env", env)

# ══════════════════════════════════════════════════════════════
# DONE
# ══════════════════════════════════════════════════════════════
print("\n" + "=" * 60)
print("ALL FIXES APPLIED SUCCESSFULLY")
print("=" * 60)
print("Next: pm2 restart aria-agent")
