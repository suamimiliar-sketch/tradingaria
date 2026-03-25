#!/usr/bin/env python3
"""
ARIA APP_TREND Discovery Lane — Deployment Script
Run on VPS: python3 deploy_app_trend.py
Patches aria_market.py and aria_agent.py to add APP_TREND discovery.
"""
import re, shutil, os, sys

DEPLOY_DIR = "/var/www/aria-trading"
os.chdir(DEPLOY_DIR)

def backup(fn):
    shutil.copy2(fn, fn + ".bak_apptrend")
    print(f"  Backed up {fn}")

def read(fn):
    with open(fn, "r") as f:
        return f.read()

def write(fn, content):
    with open(fn, "w") as f:
        f.write(content)
    print(f"  Wrote {fn} ({len(content)} bytes)")

# ============================================================
# PATCH aria_market.py
# ============================================================
print("=" * 60)
print("PATCHING aria_market.py — APP_TREND discovery lane")
print("=" * 60)

backup("aria_market.py")
market = read("aria_market.py")

# 1. Add discover_app_trend_coins() function after discover_top_coins()
APP_TREND_FUNC = '''

# ===============================================================
# APP_TREND Discovery Lane v1.0
# Discovers trending coins similar to what the Indodax app surfaces.
# Separate from the core scalp discovery - purely additive.
# ===============================================================

_APP_TREND_ENABLED        = os.getenv("APP_TREND_ENABLED", "true").lower() == "true"
_APP_TREND_MAX_COINS      = int(os.getenv("APP_TREND_MAX_COINS", "5"))
_APP_TREND_MIN_VOL_IDR    = float(os.getenv("APP_TREND_MIN_VOL_IDR", "100000000"))
_APP_TREND_MAX_SPREAD_PCT = float(os.getenv("APP_TREND_MAX_SPREAD_PCT", "3.0"))
_APP_TREND_MIN_PRICE_IDR  = float(os.getenv("APP_TREND_MIN_PRICE_IDR", "1"))
_APP_TREND_CACHE_SEC      = int(os.getenv("APP_TREND_CACHE_SEC", "300"))

_app_trend_cache = {"coins": [], "details": [], "ts": 0}


def discover_app_trend_coins(indodax_summaries: dict, prices_24h: dict = None) -> dict:
    """
    Discover trending coins like the Indodax app surfaces.
    Uses /api/summaries tickers + prices_24h for true 24h change.

    Returns: {
        "coins": ["NXA", "FUEL", ...],
        "details": [{...}, ...],
        "promoted": ["NXA"],
        "blocked": [{"symbol": "BR", "reason": "spread 6.2% > 3.0%"}, ...]
    }
    """
    if not _APP_TREND_ENABLED:
        return {"coins": [], "details": [], "promoted": [], "blocked": []}

    if time.time() - _app_trend_cache["ts"] < _APP_TREND_CACHE_SEC and _app_trend_cache["coins"]:
        return {"coins": _app_trend_cache["coins"], "details": _app_trend_cache["details"],
                "promoted": _app_trend_cache["coins"], "blocked": []}

    if not indodax_summaries or not isinstance(indodax_summaries, dict):
        return {"coins": [], "details": [], "promoted": [], "blocked": []}

    tickers = indodax_summaries
    p24h = prices_24h or {}

    candidates = []
    for pair_key, ticker in tickers.items():
        try:
            pk = str(pair_key).lower().replace("_", "")
            if not pk.endswith("idr"):
                continue
            sym_raw = pk[:-3]  # strip 'idr'
            sym = sym_raw.upper()

            if sym in _SCAN_EXCLUDE:
                continue
            if not isinstance(ticker, dict):
                continue

            last = float(ticker.get("last", 0))
            vol_idr = float(ticker.get("vol_idr", 0))
            high = float(ticker.get("high", last))
            low = float(ticker.get("low", last))
            buy = float(ticker.get("buy", last))
            sell = float(ticker.get("sell", last))

            if last <= 0 or last < _APP_TREND_MIN_PRICE_IDR:
                continue

            spread_pct = ((sell - buy) / last * 100) if last > 0 else 100.0
            range_pct = ((high - low) / last * 100) if last > 0 else 0.0
            close_loc = ((last - low) / max(high - low, 1e-9)) if high > low else 0.5
            close_loc = max(0.0, min(1.0, close_loc))

            # True 24h change from prices_24h
            p24_key = pk  # e.g. 'nxaidr'
            p24_val = float(p24h.get(p24_key, 0)) if p24h else 0
            if p24_val > 0 and last > 0:
                change_24h = (last - p24_val) / p24_val * 100
            else:
                # Estimate from range + location
                change_24h = range_pct * (close_loc - 0.3)

            candidates.append({
                "symbol": sym,
                "last": last,
                "vol_idr": vol_idr,
                "high": high,
                "low": low,
                "buy": buy,
                "sell": sell,
                "spread_pct": spread_pct,
                "range_pct": range_pct,
                "close_loc": close_loc,
                "change_24h": change_24h,
                "name": ticker.get("name", sym),
            })
        except (ValueError, TypeError, KeyError):
            continue

    if not candidates:
        return {"coins": [], "details": [], "promoted": [], "blocked": []}

    # Score each candidate for app-trend momentum
    max_vol = max(c["vol_idr"] for c in candidates) or 1
    max_range = max(c["range_pct"] for c in candidates) or 1

    for c in candidates:
        vol_score = min(100, (math.log10(max(c["vol_idr"], 1)) / math.log10(max(max_vol, 10))) * 100)
        range_score = min(100, (c["range_pct"] / max(max_range, 1)) * 100)
        close_score = c["close_loc"] * 100
        change_score = min(100, max(0, c["change_24h"] * 3))  # 33% change = 100 score
        spread_penalty = min(40, c["spread_pct"] * 15)

        c["trend_score"] = (
            change_score * 0.30 +
            range_score * 0.20 +
            close_score * 0.15 +
            vol_score * 0.25 +
            (100 - spread_penalty) * 0.10
        )

    candidates.sort(key=lambda c: c["trend_score"], reverse=True)

    # Apply safety filters and promote
    promoted = []
    blocked = []
    already_in_core = set(_CORE_COINS) | _KNOWN_COINS

    for c in candidates:
        if len(promoted) >= _APP_TREND_MAX_COINS:
            break

        sym = c["symbol"]

        if c["vol_idr"] < _APP_TREND_MIN_VOL_IDR:
            blocked.append({"symbol": sym, "reason": f"vol Rp{c['vol_idr']/1e6:.0f}M < {_APP_TREND_MIN_VOL_IDR/1e6:.0f}M", "score": c["trend_score"]})
            continue
        if c["spread_pct"] > _APP_TREND_MAX_SPREAD_PCT:
            blocked.append({"symbol": sym, "reason": f"spread {c['spread_pct']:.1f}% > {_APP_TREND_MAX_SPREAD_PCT}%", "score": c["trend_score"]})
            continue
        if c["range_pct"] < 2.0:
            blocked.append({"symbol": sym, "reason": f"range {c['range_pct']:.1f}% < 2.0%", "score": c["trend_score"]})
            continue
        if c["close_loc"] < 0.20:
            blocked.append({"symbol": sym, "reason": f"dumping loc={c['close_loc']:.2f}", "score": c["trend_score"]})
            continue
        if c["change_24h"] < 1.0:
            blocked.append({"symbol": sym, "reason": f"change {c['change_24h']:.1f}% < 1.0%", "score": c["trend_score"]})
            continue

        # Skip coins already in core/known - they are already covered
        if sym in already_in_core:
            continue

        promoted.append(sym)

    log.info(f"  APP_TREND scan: {len(candidates)} total, {len(promoted)} promoted, {len(blocked)} safety-blocked")
    if promoted:
        details_str = ", ".join(
            f"{c['symbol']}(chg={c['change_24h']:+.1f}%/spr={c['spread_pct']:.1f}%/vol=Rp{c['vol_idr']/1e9:.2f}B)"
            for c in candidates if c["symbol"] in set(promoted)
        )
        log.info(f"  App Trend Leaders: {details_str}")
    if blocked[:5]:
        block_str = ", ".join(f"{b['symbol']}:{b['reason']}" for b in blocked[:5])
        log.info(f"  App Trend Blocked: {block_str}")

    _app_trend_cache["coins"] = promoted
    _app_trend_cache["details"] = [c for c in candidates[:30]]
    _app_trend_cache["ts"] = time.time()

    return {
        "coins": promoted,
        "details": [c for c in candidates[:30]],
        "promoted": promoted,
        "blocked": blocked[:10],
    }
'''

# Insert after discover_top_coins function (find the return at the end)
marker = "    return result"
# Find the LAST occurrence of "    return result" in the discover_top_coins function area
# More specific: find the end of discover_top_coins
idx = market.find("def discover_top_coins(")
if idx < 0:
    print("ERROR: discover_top_coins not found!")
    sys.exit(1)

# Find the next function def or class after discover_top_coins
next_func = market.find("\ndef ", idx + 10)
if next_func < 0:
    next_func = len(market)

# Insert APP_TREND function right before the next function
market = market[:next_func] + "\n" + APP_TREND_FUNC + market[next_func:]
print("  Inserted discover_app_trend_coins() function")

# 2. Update get_full_market_snapshot to include prices_24h
old_summ = '''    indodax_summaries = {}
    try:
        summ_data = _get(f"{IDX_BASE}/summaries")
        if summ_data and isinstance(summ_data, dict) and "tickers" in summ_data:
            indodax_summaries = summ_data["tickers"]
            print(f"  [MARKET] \\xf0\\x9f\\x93\\x8b Loaded {len(indodax_summaries)} Indodax summaries")
    except Exception:
        pass'''

# Try a simpler match
if 'indodax_summaries = {}' in market and 'indodax_summaries = summ_data["tickers"]' in market:
    # Replace the summaries block to also capture prices_24h
    old_block = '    indodax_summaries = {}\n    try:\n        summ_data = _get(f"{IDX_BASE}/summaries")\n        if summ_data and isinstance(summ_data, dict) and "tickers" in summ_data:\n            indodax_summaries = summ_data["tickers"]\n            print(f"  [MARKET]'

    # Find it with regex
    pattern = r'(    indodax_summaries = \{\}\n    try:\n        summ_data = _get\(f"\{IDX_BASE\}/summaries"\)\n        if summ_data.*?tickers.*?\n.*?Loaded.*?summaries"\)\n    except Exception:\n        pass)'
    match = re.search(pattern, market, re.DOTALL)
    if match:
        new_summ = '''    indodax_summaries = {}
    indodax_prices_24h = {}
    try:
        summ_data = _get(f"{IDX_BASE}/summaries")
        if summ_data and isinstance(summ_data, dict):
            if "tickers" in summ_data:
                indodax_summaries = summ_data["tickers"]
                print(f"  [MARKET] Loaded {len(indodax_summaries)} Indodax summaries")
            if "prices_24h" in summ_data:
                indodax_prices_24h = summ_data["prices_24h"]
                print(f"  [MARKET] Loaded {len(indodax_prices_24h)} prices_24h entries")
    except Exception:
        pass'''
        market = market[:match.start()] + new_summ + market[match.end():]
        print("  Updated snapshot to capture prices_24h")
    else:
        print("  WARNING: Could not find summaries block pattern, will add prices_24h manually")
        # Fallback: just add indodax_prices_24h after indodax_summaries = {}
        market = market.replace(
            '    indodax_summaries = {}',
            '    indodax_summaries = {}\n    indodax_prices_24h = {}',
            1
        )
else:
    print("  WARNING: summaries block not found as expected")

# Add prices_24h and app_trend to the return dict
if '"indodax_summaries":   indodax_summaries,' in market:
    market = market.replace(
        '"indodax_summaries":   indodax_summaries,',
        '"indodax_summaries":   indodax_summaries,\n        "indodax_prices_24h":  indodax_prices_24h,',
        1
    )
    print("  Added indodax_prices_24h to snapshot return")
elif '"indodax_summaries": indodax_summaries,' in market:
    market = market.replace(
        '"indodax_summaries": indodax_summaries,',
        '"indodax_summaries": indodax_summaries,\n        "indodax_prices_24h": indodax_prices_24h,',
        1
    )
    print("  Added indodax_prices_24h to snapshot return (alt format)")
else:
    print("  WARNING: Could not add prices_24h to return dict")

write("aria_market.py", market)

# ============================================================
# PATCH aria_agent.py
# ============================================================
print()
print("=" * 60)
print("PATCHING aria_agent.py — APP_TREND integration")
print("=" * 60)

backup("aria_agent.py")
agent = read("aria_agent.py")

# 1. Add APP_TREND env vars near the top (after existing env vars)
APP_TREND_VARS = '''
# ── APP_TREND sizing (smaller starter for trending unknowns) ──
_APP_TREND_SIZE_MULT = float(os.getenv("APP_TREND_SIZE_MULT", "0.5"))
_APP_TREND_MAX_IDR   = float(os.getenv("APP_TREND_MAX_IDR", "30000"))
_APP_TREND_MIN_IDR   = float(os.getenv("APP_TREND_MIN_IDR", "10000"))
'''

# Find a good insertion point - after SCALP_ROTATION_SIZE_MULT or similar
if "SCALP_ROTATION_SIZE_MULT" in agent:
    idx = agent.find("SCALP_ROTATION_SIZE_MULT")
    eol = agent.find("\n", idx)
    agent = agent[:eol+1] + APP_TREND_VARS + agent[eol+1:]
    print("  Added APP_TREND sizing vars")
elif "SCALP_PROBE_SIZE_MULT" in agent:
    idx = agent.find("SCALP_PROBE_SIZE_MULT")
    eol = agent.find("\n", idx)
    agent = agent[:eol+1] + APP_TREND_VARS + agent[eol+1:]
    print("  Added APP_TREND sizing vars (after probe)")
else:
    # Find after the imports section
    idx = agent.find("# ── Scan")
    if idx > 0:
        agent = agent[:idx] + APP_TREND_VARS + "\n" + agent[idx:]
        print("  Added APP_TREND sizing vars (before scan section)")

# 2. Integrate APP_TREND into the scan cycle
# Find the signal scan section and add app_trend discovery + merge

# Find where run_signal_scan is called
scan_call = "results  = run_signal_scan(prices, snap.get"
if scan_call not in agent:
    scan_call = "results = run_signal_scan(prices, snap.get"

if scan_call in agent:
    idx = agent.find(scan_call)
    # Find the line before the try block that contains this
    # We want to add APP_TREND discovery AFTER the signal scan results

    # Find signals = results["signals"]
    signals_line = 'signals  = results["signals"]'
    if signals_line not in agent:
        signals_line = 'signals = results["signals"]'

    if signals_line in agent:
        idx = agent.find(signals_line)
        # Insert APP_TREND merge right before this line
        APP_TREND_MERGE = '''
    # ── APP_TREND Discovery Lane ─────────────────────────────
    app_trend_result = {"coins": [], "details": [], "promoted": [], "blocked": []}
    _app_trend_symbols = set()
    try:
        from aria_market import discover_app_trend_coins
        if snap and snap.get("indodax_summaries"):
            app_trend_result = discover_app_trend_coins(
                snap["indodax_summaries"],
                snap.get("indodax_prices_24h", {})
            )
            _app_trend_symbols = set(app_trend_result.get("coins", []))
            if _app_trend_symbols:
                log.info(f"  APP_TREND promoted {len(_app_trend_symbols)} coins into scan universe")
    except Exception as e:
        log.warning(f"  APP_TREND discovery error: {e}")

    # Merge APP_TREND coins into signal scan (re-scan them if not already)
    if _app_trend_symbols:
        already_scanned = set(s.get("symbol") for s in results.get("signals", []))
        new_trend_coins = [s for s in _app_trend_symbols if s not in already_scanned]
        if new_trend_coins:
            try:
                from aria_signals import analyse_coin_mtf
                for tsym in new_trend_coins:
                    try:
                        a = analyse_coin_mtf(tsym, prices)
                        if a:
                            a["_source_lane"] = "APP_TREND"
                            a["_app_trend"] = True
                            results["signals"].append(a)
                            mtf_str = "V" if a.get("mtf_confirmed") else "-"
                            log.info(f"    APP_TREND {tsym:6} | {a.get('signal','?'):5} | Score:{a.get('score',0):3} | MTF:{mtf_str}")
                    except Exception as e2:
                        log.debug(f"    APP_TREND {tsym} scan error: {e2}")
            except Exception as e:
                log.warning(f"  APP_TREND coin scan error: {e}")

'''
        agent = agent[:idx] + APP_TREND_MERGE + "    " + agent[idx:]
        print("  Inserted APP_TREND merge into scan cycle")
    else:
        print("  WARNING: Could not find signals line")
else:
    print("  WARNING: Could not find run_signal_scan call")

# 3. Add APP_TREND to the scan summary log
# Find the log line with "Scanned" and add app_trend count
scanned_log = 'core + {summ.get("coins_dynamic","?")} dynamic)'
if scanned_log in agent:
    agent = agent.replace(
        scanned_log,
        scanned_log.rstrip(')') + ' + {len(_app_trend_symbols)} app_trend)',
        1
    )
    print("  Updated scan summary log with app_trend count")

# 4. Add APP_TREND size reduction in the buy execution section
# Find where SCALP_PROBE sizing is applied and add APP_TREND after it
probe_size_block = 'if trade_mode == "SCALP_PROBE":'
if probe_size_block in agent:
    # Find the elif SCALP_ROTATION block after it
    rotation_block = 'elif trade_mode == "SCALP_ROTATION":'
    if rotation_block in agent:
        idx = agent.find(rotation_block)
        # Find the end of the rotation block (next elif/if at same indent)
        # Look for the line after the log.info for rotation size
        rotation_log = 'Rotation size:'
        if rotation_log in agent:
            idx2 = agent.find(rotation_log, idx)
            eol = agent.find("\n", idx2)
            # Add APP_TREND sizing after rotation
            APP_TREND_SIZE = '''
            elif sig.get("_app_trend"):
                original_pos_idr = pos_idr
                pos_idr = max(_APP_TREND_MIN_IDR, min(_APP_TREND_MAX_IDR, pos_idr * _APP_TREND_SIZE_MULT))
                log.info(f"     APP_TREND size: Rp {original_pos_idr:,.0f} -> Rp {pos_idr:,.0f}")
'''
            agent = agent[:eol+1] + APP_TREND_SIZE + agent[eol+1:]
            print("  Added APP_TREND position sizing")

# 5. Mark APP_TREND coins in the trade candidate selection
# When processing BUY signals, tag app_trend coins
# Find the for loop processing trade_candidates
trade_cand_start = "for sig in signals:"
if trade_cand_start in agent:
    # Find the first occurrence in the BUY signal processing section
    # (there might be multiple for sig in signals loops)
    buy_section = 'if sig.get("signal") == "BUY":'
    idx = agent.find(buy_section)
    if idx > 0:
        # Find the for loop just before this
        for_idx = agent.rfind("for sig in signals:", 0, idx)
        if for_idx > 0:
            # Insert app_trend flag propagation at start of loop body
            loop_body_start = agent.find("\n", for_idx) + 1
            # Add indent-aware insertion
            APP_TREND_FLAG = '        # Propagate APP_TREND lane flag\n        if sig.get("_app_trend"):\n            sig["_source_lane"] = "APP_TREND"\n'
            # Find the "if sig.get" line
            first_if = agent.find('        if sig.get("signal") == "BUY":', for_idx)
            if first_if > 0:
                agent = agent[:first_if] + APP_TREND_FLAG + "        " + agent[first_if:]
                print("  Added APP_TREND flag propagation in trade candidates")

# 6. Add APP_TREND to the scalp gate diagnostics
gate_leaders = "_summarize_scalp_gate_failures"
if gate_leaders in agent:
    # Add app_trend stats to the gate summary log
    gate_log = 'Rotation blockers'
    if gate_log in agent:
        idx = agent.find(gate_log)
        eol = agent.find("\n", idx)
        # Find the closing paren of the f-string
        close = agent.find(")", eol)
        eol2 = agent.find("\n", close)
        APP_TREND_LOG = '''
        if app_trend_result.get("promoted"):
            log.info(
                f"  APP_TREND active: {', '.join(app_trend_result['promoted'])} | "
                f"blocked: {len(app_trend_result.get('blocked', []))}"
            )
'''
        agent = agent[:eol2+1] + APP_TREND_LOG + agent[eol2+1:]
        print("  Added APP_TREND diagnostics to gate summary")

write("aria_agent.py", agent)

# ============================================================
# PATCH .env — Add APP_TREND config
# ============================================================
print()
print("=" * 60)
print("PATCHING .env — APP_TREND configuration")
print("=" * 60)

env = read(".env")
if "APP_TREND_ENABLED" not in env:
    env += """
# ── APP_TREND Discovery Lane ──
APP_TREND_ENABLED=true
APP_TREND_MAX_COINS=5
APP_TREND_MIN_VOL_IDR=100000000
APP_TREND_MAX_SPREAD_PCT=3.0
APP_TREND_SIZE_MULT=0.5
APP_TREND_MAX_IDR=30000
APP_TREND_MIN_IDR=10000
SCAN_DISCOVER_ALL=true
"""
    write(".env", env)
    print("  Added APP_TREND env vars")
else:
    print("  APP_TREND env vars already present")

print()
print("=" * 60)
print("DEPLOYMENT COMPLETE")
print("=" * 60)
print("Next: pm2 restart aria-agent && pm2 logs aria-agent --lines 80 --nostream")
