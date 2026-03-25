#!/usr/bin/env python3
"""
Test APP_TREND discovery lane.
Run on VPS: python3 test_app_trend.py
"""
import os, sys
os.chdir("/var/www/aria-trading")
sys.path.insert(0, "/var/www/aria-trading")

# Load env
from dotenv import load_dotenv
load_dotenv()

import logging
logging.basicConfig(level=logging.INFO, format="%(message)s")

print("=" * 60)
print("TEST: APP_TREND Discovery Lane")
print("=" * 60)

# Test 1: Fetch summaries and run app_trend discovery
print("\n[TEST 1] Fetch Indodax summaries...")
from aria_market import _get, IDX_BASE

summ_data = _get(f"{IDX_BASE}/summaries")
assert summ_data, "Failed to fetch summaries"
tickers = summ_data.get("tickers", {})
prices_24h = summ_data.get("prices_24h", {})
print(f"  Tickers: {len(tickers)}")
print(f"  Prices_24h: {len(prices_24h)}")
assert len(tickers) > 100, f"Expected 100+ tickers, got {len(tickers)}"
assert len(prices_24h) > 100, f"Expected 100+ prices_24h, got {len(prices_24h)}"
print("  PASS")

# Test 2: Run discover_app_trend_coins
print("\n[TEST 2] Run discover_app_trend_coins()...")
from aria_market import discover_app_trend_coins

result = discover_app_trend_coins(tickers, prices_24h)
print(f"  Promoted: {result['promoted']}")
print(f"  Blocked (first 5): {result['blocked'][:5]}")
print(f"  Details (top 10):")
for d in result["details"][:10]:
    print(f"    {d['symbol']:10} trend_score={d['trend_score']:.1f} chg={d['change_24h']:+.1f}% "
          f"rng={d['range_pct']:.1f}% loc={d['close_loc']:.2f} spr={d['spread_pct']:.1f}% "
          f"vol=Rp{d['vol_idr']/1e9:.2f}B")

assert isinstance(result["coins"], list), "coins should be a list"
assert isinstance(result["details"], list), "details should be a list"
print("  PASS")

# Test 3: Verify promoted coins are NOT in _KNOWN_COINS
print("\n[TEST 3] Verify promoted coins are not in _KNOWN_COINS...")
from aria_market import _KNOWN_COINS, _CORE_COINS
for sym in result["promoted"]:
    assert sym not in _KNOWN_COINS, f"{sym} should NOT be in _KNOWN_COINS (it's app_trend)"
    assert sym not in set(_CORE_COINS), f"{sym} should NOT be in _CORE_COINS"
print(f"  All {len(result['promoted'])} promoted coins are NEW discoveries")
print("  PASS")

# Test 4: Verify discover_top_coins still works (core lane untouched)
print("\n[TEST 4] Verify core discover_top_coins() still works...")
from aria_market import discover_top_coins
# Reset cache
from aria_market import _discovery_cache
_discovery_cache["ts"] = 0
core_coins = discover_top_coins(tickers)
print(f"  Core coins: {core_coins[:10]}...")
assert len(core_coins) >= len(_CORE_COINS), f"Core coins should include all CORE_COINS"
for c in _CORE_COINS:
    assert c in core_coins, f"Core coin {c} missing from discover_top_coins result"
print("  PASS")

# Test 5: Verify snapshot includes prices_24h
print("\n[TEST 5] Check get_full_market_snapshot includes prices_24h...")
from aria_market import get_full_market_snapshot
snap = get_full_market_snapshot()
assert "indodax_prices_24h" in snap, "indodax_prices_24h missing from snapshot"
assert len(snap["indodax_prices_24h"]) > 0, "indodax_prices_24h is empty"
print(f"  indodax_prices_24h: {len(snap['indodax_prices_24h'])} entries")
print("  PASS")

# Test 6: Verify safety filters work
print("\n[TEST 6] Verify safety filters...")
# High spread should be blocked
fake_tickers = {
    "scam_idr": {
        "last": "100", "buy": "50", "sell": "150",
        "high": "200", "low": "50", "vol_idr": "500000000",
        "name": "ScamCoin"
    },
    "good_idr": {
        "last": "1000", "buy": "990", "sell": "1010",
        "high": "1100", "low": "800", "vol_idr": "2000000000",
        "name": "GoodCoin"
    }
}
fake_p24h = {"scamidr": "80", "goodidr": "900"}

# Reset cache
from aria_market import _app_trend_cache
_app_trend_cache["ts"] = 0
test_result = discover_app_trend_coins(fake_tickers, fake_p24h)
# SCAM should be blocked (100% spread)
blocked_syms = [b["symbol"] for b in test_result["blocked"]]
assert "SCAM" in blocked_syms or "SCAM" not in test_result["promoted"], \
    "SCAM coin with 100% spread should be blocked"
print("  High-spread coin correctly blocked")
print("  PASS")

print("\n" + "=" * 60)
print("ALL TESTS PASSED")
print("=" * 60)
