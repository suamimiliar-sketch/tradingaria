import re, sys

AGENT = "/var/www/aria-trading/aria_agent.py"

PATCH = '''
    # ── Direct liquidation time check (22:00-23:00 WIB) ──────
    try:
        import datetime as _dt
        _now_utc = _dt.datetime.utcnow()
        _now_wib = _now_utc + _dt.timedelta(hours=7)
        _hour_wib = _now_wib.hour

        if _hour_wib == 22:
            if not getattr(run_scan_cycle, '_liq_done', None) == _now_wib.date().isoformat():
                log.info("NIGHTLY LIQUIDATION: 22:00 WIB window active")
                try:
                    _bal = get_indodax_balance()
                    if _bal:
                        _coins = [(c, float(q)) for c, q in _bal.items() if c != "idr" and float(q) > 0]
                        if _coins:
                            from aria_trader import execute_sell_order
                            for _c, _q in _coins:
                                try:
                                    log.info(f"  Liquidating {_c.upper()} qty={_q}")
                                    time.sleep(3)
                                    execute_sell_order(f"{_c}_idr", _q, order_type="market")
                                except Exception as _e:
                                    log.warning(f"  Sell {_c} err: {_e}")
                            try:
                                db.execute("DELETE FROM trailing_stops")
                                db.commit()
                            except:
                                pass
                except Exception as _be:
                    log.warning(f"  Liquidation balance err: {_be}")
                run_scan_cycle._liq_done = _now_wib.date().isoformat()
            log.info("  Skipping scan - liquidation window")
            return

        if _hour_wib == 23 and _now_wib.minute < 5:
            if hasattr(run_scan_cycle, '_liq_done'):
                log.info("Trading resumed at 23:00 WIB")
                del run_scan_cycle._liq_done
    except Exception:
        pass

'''

with open(AGENT, "r") as f:
    code = f.read()

# Check if already patched
if "Direct liquidation time check" in code:
    print("ALREADY PATCHED - skipping")
    sys.exit(0)

# Find insertion point: before "# ── Session marker" or "# ── Determine session"
markers = ["    # ── Session marker", "    # ── Determine session"]
inserted = False
for m in markers:
    if m in code:
        code = code.replace(m, PATCH + m, 1)
        inserted = True
        print(f"INSERTED before: {m}")
        break

if not inserted:
    # Fallback: find run_scan_cycle function and insert after docstring
    print("ERROR: Could not find insertion marker")
    sys.exit(1)

with open(AGENT, "w") as f:
    f.write(code)

print("PATCH APPLIED OK")
