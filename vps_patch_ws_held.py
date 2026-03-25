#!/usr/bin/env python3
"""Patch: Add held coins to WebSocket tracking for trailing stop monitoring."""

FILE = "/var/www/aria-trading/aria_agent.py"
with open(FILE, "r") as f:
    code = f.read()

# Insert WS expansion for held coins after the held log line
old = '''             f"Value: Rp {held_value:,.0f} | IDR: Rp {idr_bal:,.0f}")

    # ── Scale-in: execute pending tranches ───────────────────'''

new = '''             f"Value: Rp {held_value:,.0f} | IDR: Rp {idr_bal:,.0f}")

    # ── Expand WS to cover ALL held coins (for trailing stop monitoring) ──
    if held and _WS_AVAILABLE and WS_ENABLED:
        try:
            held_ws_pairs = [f"{sym.lower()}idr" for sym in held]
            from aria_ws import update_ws_pairs
            ws_added = update_ws_pairs(held_ws_pairs)
            if ws_added:
                log.info(f"  📡 WS +held: {len(ws_added)} new ({', '.join([p.replace('idr','').upper() for p in ws_added])})")
                try:
                    from aria_reactive import update_watched_pairs
                    update_watched_pairs(ws_added)
                except Exception:
                    pass
        except Exception as e:
            log.debug(f"  WS held expansion skipped: {e}")

    # ── Scale-in: execute pending tranches ───────────────────'''

if old in code:
    code = code.replace(old, new, 1)
    print("PATCH applied: WS expansion for held coins")
else:
    print("PATCH SKIP: pattern not found")

with open(FILE, "w") as f:
    f.write(code)
print("File size:", len(code))
