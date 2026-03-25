#!/usr/bin/env python3
"""
Patch aria_agent.py to fix duplicate buy bug.
ROOT CAUSE: When balance API returns 429, held=[] so validate_trade
thinks 0 positions exist and buys coins already owned.
FIX: Add balance_ok flag; skip BUY phase when balance is unreliable.
"""
import re

FILE = "/var/www/aria-trading/aria_agent.py"

with open(FILE, "r") as f:
    code = f.read()

changes = 0

# ── PATCH 1: Add balance_ok flag after balance error warning ──
old1 = '''    if "error" in balance:
        log.warning(f"  ⚠️ Balance fetch error: {balance['error']}")
    def _safe_float(val):'''

new1 = '''    balance_ok = "error" not in balance
    if not balance_ok:
        log.warning(f"  ⚠️ Balance fetch error: {balance['error']}")
    def _safe_float(val):'''

if old1 in code:
    code = code.replace(old1, new1, 1)
    changes += 1
    print(f"PATCH 1 applied: balance_ok flag added")
else:
    print(f"PATCH 1 SKIP: pattern not found")

# ── PATCH 2: Skip BUY phase when balance is unreliable ──
old2 = '''    # ── Process BUY Signals ──────────────────────────────────
    for sig in signals:
        if sig.get("signal") != "BUY":
            continue

        try:'''

new2 = '''    # ── Process BUY Signals ──────────────────────────────────
    _buy_skip_logged = False
    for sig in signals:
        if sig.get("signal") != "BUY":
            continue

        # Guard: skip ALL buys if balance data is unreliable (429/error)
        if not balance_ok:
            if not _buy_skip_logged:
                log.warning("  ⚠️ Skipping ALL buys — balance data unreliable (API 429/error)")
                _buy_skip_logged = True
            continue

        try:'''

if old2 in code:
    code = code.replace(old2, new2, 1)
    changes += 1
    print(f"PATCH 2 applied: BUY skip guard added")
else:
    print(f"PATCH 2 SKIP: pattern not found")

# ── PATCH 3: Also add nightly liquidation cancel of ALL open orders ──
# (The frozen LINK order shows that the 22:00 liquidation should
#  cancel open orders more aggressively)
# Check if run_nightly_liquidation already cancels open orders
if "openOrders" in code or "cancel_all" in code or "get_open_orders" in code:
    print("PATCH 3 SKIP: open order cancel already present in nightly liquidation")
else:
    print("PATCH 3 INFO: Consider adding open order cancel to nightly liquidation")

with open(FILE, "w") as f:
    f.write(code)

print(f"\nTotal patches applied: {changes}")
print(f"File size: {len(code)} bytes")
