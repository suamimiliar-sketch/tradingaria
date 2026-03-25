"""
ARIA Strategy V3: Big Position + Profit-IDR Trailing Stop
=========================================================
1. Update .env: RISK_PCT_PER_TRADE=85, MAX_OPEN_POSITIONS=2
2. Patch aria_agent.py: Add profit-IDR trailing stop to reactive handler
3. Restart PM2
"""
import os, sys, re

BASE = "/var/www/aria-trading"
ENV = os.path.join(BASE, "aria_agent.py")
ENVF = os.path.join(BASE, ".env")

# ── STEP 1: Update .env ──────────────────────────────────
print("=" * 50)
print("STEP 1: Updating .env")
print("=" * 50)

with open(ENVF, "r") as f:
    env = f.read()

changes = {
    "MAX_OPEN_POSITIONS": "2",
}

for key, val in changes.items():
    pattern = re.compile(rf'^{key}=.*$', re.MULTILINE)
    if pattern.search(env):
        env = pattern.sub(f'{key}={val}', env)
        print(f"  Updated {key}={val}")
    else:
        env += f'\n{key}={val}\n'
        print(f"  Added {key}={val}")

# Add RISK_PCT_PER_TRADE if not exists, or update
if 'RISK_PCT_PER_TRADE' in env:
    env = re.sub(r'^RISK_PCT_PER_TRADE=.*$', 'RISK_PCT_PER_TRADE=85', env, flags=re.MULTILINE)
    print("  Updated RISK_PCT_PER_TRADE=85")
else:
    env += '\nRISK_PCT_PER_TRADE=85\n'
    print("  Added RISK_PCT_PER_TRADE=85")

# Add PROFIT_TRAIL_ENABLED
if 'PROFIT_TRAIL_ENABLED' not in env:
    env += '\nPROFIT_TRAIL_ENABLED=true\n'
    print("  Added PROFIT_TRAIL_ENABLED=true")

with open(ENVF, "w") as f:
    f.write(env)
print("  .env saved OK")

# ── STEP 2: Patch aria_agent.py ──────────────────────────
print("\n" + "=" * 50)
print("STEP 2: Patching aria_agent.py - Profit IDR Trailing")
print("=" * 50)

AGENT = os.path.join(BASE, "aria_agent.py")

PROFIT_TRAIL_CODE = '''
            # -- Profit-IDR Trailing Stop (V3) --
            _entry_p = result.get("entry_price", 0)
            _peak_p_idr = result.get("peak_profit_idr", 0)
            if _entry_p > 0 and qty > 0 and _peak_p_idr > 0:
                _cur_profit_idr = (current - _entry_p) * qty
                _pk = _peak_p_idr
                _cp = _cur_profit_idr
                _do_sell = False
                _trail_reason = ""
                if _pk >= 100000 and _cp < _pk - 10000:
                    _do_sell = True
                    _trail_reason = f"Peak Rp{_pk:,.0f} drop to Rp{_cp:,.0f} (lock 90K+)"
                elif _pk >= 70000 and _cp < _pk - 6000:
                    _do_sell = True
                    _trail_reason = f"Peak Rp{_pk:,.0f} drop to Rp{_cp:,.0f} (lock 64K+)"
                elif _pk >= 50000 and _cp < _pk - 5000:
                    _do_sell = True
                    _trail_reason = f"Peak Rp{_pk:,.0f} drop to Rp{_cp:,.0f} (lock 45K+)"
                elif _pk >= 30000 and _cp < _pk - 3000:
                    _do_sell = True
                    _trail_reason = f"Peak Rp{_pk:,.0f} drop to Rp{_cp:,.0f} (lock 27K+)"

                if _do_sell:
                    log.info(f"  PROFIT TRAIL SELL: {sym.upper()} | {_trail_reason}")
                    tg.send_trailing_stop_hit(sym.upper(), result)
                    to_sell.append(sym.upper())
                    remove_trailing_stop(sym.upper())
                    _profit_lock_alerted.discard(sym.upper())
                    mark_scale_plan_cancelled(sym.upper())
                    continue
            # -- End Profit-IDR Trailing --

'''

with open(AGENT, "r") as f:
    code = f.read()

if "Profit-IDR Trailing Stop" in code:
    print("  ALREADY PATCHED - skipping")
else:
    # Find the "Full trail stop triggered" section
    # Look for 'if result.get("triggered"):'  after check_trailing_stop
    # We need the one inside check_open_trailing_stops function

    # Strategy: find the pattern that marks the full trail stop section
    # The code has: # — Full trail stop triggered OR # -- Full trail stop triggered
    markers = [
        '            # \u2014 Full trail stop triggered',  # em dash
        '            # -- Full trail stop triggered',
        '            # \u2500\u2500 Full trail stop triggered',  # box drawing
    ]

    inserted = False
    for marker in markers:
        if marker in code:
            code = code.replace(marker, PROFIT_TRAIL_CODE + marker, 1)
            print(f"  INSERTED before: Full trail stop triggered")
            inserted = True
            break

    if not inserted:
        # Fallback: find 'if result.get("triggered"):' after 'tp1_sells.append'
        # Use regex to find the right location
        pattern = r'(            if partial_qty > 0 and not result\.get\("tp1_sold"\):.*?tp1_sells\.append\(\{.*?\}\)\n)(            #)'
        match = re.search(pattern, code, re.DOTALL)
        if match:
            insert_pos = match.end(1)
            code = code[:insert_pos] + PROFIT_TRAIL_CODE + code[insert_pos:]
            print("  INSERTED via regex fallback (after tp1_sells)")
            inserted = True

    if not inserted:
        # Last fallback: find 'if result.get("triggered"):' that comes after check_trailing_stop
        # Search for the second occurrence (first is in a different function)
        idx = code.find('if result.get("triggered"):')
        if idx > 0:
            # Find the start of this line
            line_start = code.rfind('\n', 0, idx) + 1
            code = code[:line_start] + PROFIT_TRAIL_CODE + code[line_start:]
            print("  INSERTED via last fallback (before triggered check)")
            inserted = True

    if not inserted:
        print("  ERROR: Could not find insertion point!")
        sys.exit(1)

    with open(AGENT, "w") as f:
        f.write(code)
    print("  aria_agent.py saved OK")

# ── STEP 3: Restart PM2 ─────────────────────────────────
print("\n" + "=" * 50)
print("STEP 3: Restarting PM2")
print("=" * 50)
os.system("cd /var/www/aria-trading && pm2 restart aria-agent")
print("  PM2 restart issued")

# ── STEP 4: Verify ──────────────────────────────────────
print("\n" + "=" * 50)
print("VERIFICATION")
print("=" * 50)
os.system('grep RISK_PCT_PER_TRADE /var/www/aria-trading/.env')
os.system('grep MAX_OPEN_POSITIONS /var/www/aria-trading/.env')
os.system('grep -c "Profit-IDR Trailing Stop" /var/www/aria-trading/aria_agent.py')
print("\nDONE! Strategy V3 deployed.")
print("- Position size: 85% of capital per trade")
print("- Max positions: 2")
print("- Profit-IDR trailing: active")
print("  Peak >= 100K -> sell if drops 10K")
print("  Peak >=  70K -> sell if drops 6K")
print("  Peak >=  50K -> sell if drops 5K")
print("  Peak >=  30K -> sell if drops 3K")
