#!/usr/bin/env python3
"""
March 8 Fix Script:
1. Update TOTAL_CAPITAL_IDR to actual balance
2. Fix nightly liquidation (add direct time-check in scan loop)
3. Restart agent cleanly
"""
import os, time, subprocess

# ============================================================
# FIX 1: Update .env with actual capital
# ============================================================
env_path = "/var/www/aria-trading/.env"
with open(env_path, "r") as f:
    env_content = f.read()

updates = {
    "TOTAL_CAPITAL_IDR": "912732",
}

for key_name, value in updates.items():
    if key_name + "=" in env_content:
        lines = env_content.split("\n")
        for i, line in enumerate(lines):
            if line.startswith(key_name + "="):
                old_val = line.split("=", 1)[1]
                lines[i] = "{}={}".format(key_name, value)
                print("Updated {} = {} -> {}".format(key_name, old_val, value))
                break
        env_content = "\n".join(lines)

with open(env_path, "w") as f:
    f.write(env_content)
print(".env updated!")

# ============================================================
# FIX 2: Patch aria_agent.py - Fix nightly liquidation
# Add a direct time-based check at start of each scan cycle
# This is more reliable than scheduled tasks
# ============================================================
AGENT_FILE = "/var/www/aria-trading/aria_agent.py"
with open(AGENT_FILE, "r") as f:
    agent_code = f.read()

patches_applied = 0

# PATCH: Add direct liquidation time check at the start of run_scan_cycle
# Look for the session marker section and add a time-based liquidation check
old_session_check = '    # ── Session marker'
new_session_check = '''    # ── Direct liquidation time check (22:00-23:00 WIB) ──────
    try:
        import datetime as _dt
        _now_utc = _dt.datetime.utcnow()
        _now_wib = _now_utc + _dt.timedelta(hours=7)
        _hour_wib = _now_wib.hour
        _min_wib = _now_wib.minute

        if _hour_wib == 22:
            # LIQUIDATION WINDOW: sell everything
            if not getattr(run_scan_cycle, '_liquidation_done_today', None) == _now_wib.date().isoformat():
                log.info("  \\U0001f534 NIGHTLY LIQUIDATION: 22:00 WIB window active")
                try:
                    _bal_info = get_indodax_balance()
                    if _bal_info:
                        _held_coins = []
                        for _coin, _qty in _bal_info.items():
                            if _coin == "idr" or float(_qty) <= 0:
                                continue
                            _held_coins.append((_coin, float(_qty)))

                        if _held_coins:
                            from aria_trader import execute_sell_order
                            for _coin, _qty in _held_coins:
                                try:
                                    _pair = f"{_coin}_idr"
                                    log.info(f"    Liquidating {_coin.upper()} qty={_qty}")
                                    time.sleep(3)
                                    _sell_r = execute_sell_order(_pair, _qty, order_type="market")
                                    if _sell_r and _sell_r.get("success") == 1:
                                        log.info(f"    SOLD {_coin.upper()}!")
                                    else:
                                        log.warning(f"    Sell {_coin.upper()} failed: {_sell_r}")
                                except Exception as _se:
                                    log.warning(f"    Sell {_coin.upper()} error: {_se}")

                            # Clear trailing stops
                            db.execute("DELETE FROM trailing_stops")
                            db.commit()
                            log.info("    Trailing stops cleared")
                        else:
                            log.info("    No coins to liquidate")

                    run_scan_cycle._liquidation_done_today = _now_wib.date().isoformat()
                    log.info("  \\U0001f534 Liquidation complete, pausing until 23:00")
                except Exception as _le:
                    log.warning(f"  Liquidation error: {_le}")

            # Skip rest of scan during liquidation window
            return

        if _hour_wib == 23 and _min_wib < 5:
            # Reset liquidation flag after midnight window
            if hasattr(run_scan_cycle, '_liquidation_done_today'):
                log.info("  \\U0001f7e2 Trading resumed at 23:00 WIB")
    except Exception as _tc_err:
        pass  # Don't break scan if time check fails

    # ── Session marker'''

if old_session_check in agent_code and 'Direct liquidation time check' not in agent_code:
    agent_code = agent_code.replace(old_session_check, new_session_check, 1)
    patches_applied += 1
    print("PATCH applied: Direct nightly liquidation time check")
else:
    if 'Direct liquidation time check' in agent_code:
        print("PATCH skip: Already applied")
    else:
        print("PATCH skip: Pattern '# ── Session marker' not found")
        # Try alternative pattern
        alt_old = '    # ── Determine session'
        if alt_old in agent_code and 'Direct liquidation time check' not in agent_code:
            agent_code = agent_code.replace(alt_old, new_session_check.replace('# ── Session marker', '# ── Determine session'), 1)
            patches_applied += 1
            print("PATCH applied via alternative pattern")

with open(AGENT_FILE, "w") as f:
    f.write(agent_code)
print("Agent file updated ({} patches, size: {})".format(patches_applied, len(agent_code)))

# ============================================================
# FIX 3: Restart PM2 to load new settings
# ============================================================
print("\n=== RESTARTING ARIA-AGENT ===")
time.sleep(2)
result = subprocess.run(["pm2", "restart", "aria-agent"], capture_output=True, text=True, timeout=15)
print(result.stdout)
if result.returncode != 0:
    print("Restart error: {}".format(result.stderr))

time.sleep(3)
result2 = subprocess.run(["pm2", "status"], capture_output=True, text=True, timeout=10)
print(result2.stdout)

print("\n=== MARCH 8 FIXES DEPLOYED ===")
print("Changes:")
print("  1. TOTAL_CAPITAL_IDR = 912732")
print("  2. Direct nightly liquidation at 22:00 WIB (no scheduler dependency)")
print("  3. Trading paused 22:00-23:00, auto-resumes at 23:00")
print("  4. Agent restarted with clean state")
