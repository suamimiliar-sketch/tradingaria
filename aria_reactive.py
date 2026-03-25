# ═══════════════════════════════════════════════════════════
# ARIA — Reactive Engine v1.0
# Event-driven architecture layer:
#   - Receives WS price ticks via on_price_update callback
#   - INSTANTLY checks trailing stops (protect profits)
#   - INSTANTLY checks grid fills (capture spread)
#   - Detects significant price moves → triggers fast signal check
#   - Replaces poll-only approach with hybrid reactive + periodic
#
# Architecture:
#   WS tick → ReactiveEngine.on_tick()
#     ├── check_trailing_stops()   (every tick)
#     ├── check_grid_fills()       (every tick)
#     ├── detect_significant_move() (accumulate, trigger on threshold)
#     └── emit alerts               (Telegram)
#
#   Periodic scan (30-60 min) still handles:
#     - Full market snapshot + MI intelligence
#     - Multi-timeframe signal analysis
#     - DCA cycle checks
#     - Sentiment scoring
#     - Analytics & reporting
# ═══════════════════════════════════════════════════════════
import os
import time
import threading
import logging
import sqlite3
from datetime import datetime, timezone
from collections import defaultdict
from dotenv import load_dotenv

load_dotenv()
log = logging.getLogger("ARIA.reactive")

DB_PATH = os.getenv("DB_PATH", "aria.db")
PAPER_MODE = os.getenv("PAPER_TRADING", "true").lower() == "true"
AUTO_TRADE = os.getenv("AUTO_TRADE_ENABLED", "false").lower() == "true"

# ── Reactive Configuration ──────────────────────────────────
# Significant move threshold — triggers fast signal check
SIGNIFICANT_MOVE_PCT = float(os.getenv("REACTIVE_MOVE_THRESHOLD_PCT", "2.0"))
# Minimum seconds between fast signal checks per pair
FAST_CHECK_COOLDOWN_SEC = int(os.getenv("REACTIVE_FAST_CHECK_COOLDOWN", "60"))
# v2.5b: Pump detection parameters
PUMP_THRESHOLD_PCT = float(os.getenv("REACTIVE_PUMP_THRESHOLD_PCT", "8.0"))  # +8% = pump
PUMP_BUY_ENABLED = os.getenv("REACTIVE_PUMP_BUY", "true").lower() == "true"
PUMP_BUY_IDR = float(os.getenv("REACTIVE_PUMP_BUY_IDR", "25000"))  # Small position for pump trades
PUMP_TRAIL_PCT = float(os.getenv("REACTIVE_PUMP_TRAIL_PCT", "5.0"))  # Tight trailing stop: 5%
# Minimum seconds between trailing stop checks (avoid spamming same check)
TRAIL_CHECK_MIN_INTERVAL = float(os.getenv("REACTIVE_TRAIL_INTERVAL", "1.0"))
# Minimum seconds between grid fill checks per pair
GRID_CHECK_MIN_INTERVAL = float(os.getenv("REACTIVE_GRID_INTERVAL", "2.0"))
# Price alert thresholds (optional user-set alerts)
ALERT_COOLDOWN_SEC = int(os.getenv("REACTIVE_ALERT_COOLDOWN", "600"))

# ── Stats ──────────────────────────────────────────────────
_reactive_stats = {
    "ticks_processed":      0,
    "trailing_checks":      0,
    "trailing_triggered":   0,
    "grid_checks":          0,
    "grid_fills":           0,
    "significant_moves":    0,
    "fast_signals":         0,
    "pump_detected":        0,
    "pump_buys":            0,
    "started_at":           None,
    "last_tick":            None,
}


class ReactiveEngine:
    """
    Event-driven engine that reacts to WebSocket price ticks in real-time.

    Wired as the on_price_update callback for IndodaxWebSocket.
    Performs instant checks that can't wait for the 15-30 min scan cycle:
    - Trailing stop monitoring (protect profit)
    - Grid order fill detection (capture spread)
    - Significant price move detection (fast signal pre-check)

    Thread-safe: all callbacks run on the WS reader thread.
    Heavy operations (place_order) are dispatched to a worker thread.
    """

    def __init__(self, tg_notifier=None, place_order_fn=None,
                 on_significant_move=None):
        """
        Args:
            tg_notifier:        TelegramNotifier instance for alerts
            place_order_fn:     Real order execution fn (or None for paper)
            on_significant_move: Callback fn(pair, pct_change, direction) for fast checks
        """
        self.tg = tg_notifier
        self.place_order_fn = place_order_fn if AUTO_TRADE and not PAPER_MODE else None
        self.on_significant_move_cb = on_significant_move

        # Price tracking for move detection
        self._lock = threading.Lock()
        self._reference_prices = {}    # {pair: {"price": float, "ts": float}}
        self._last_trail_check = {}    # {symbol: timestamp}
        self._last_grid_check = {}     # {pair: timestamp}
        self._last_fast_check = {}     # {pair: timestamp}
        self._last_alert = {}          # {pair: timestamp}
        self._price_history = defaultdict(list)  # {pair: [(ts, price), ...]} last N ticks
        self._tick_counts = defaultdict(int)     # {pair: count} for heartbeat
        self._last_heartbeat = 0                 # timestamp of last heartbeat log

        # Worker thread for heavy operations (order execution)
        self._action_queue = []
        self._action_lock = threading.Lock()
        self._worker_thread = None
        self._running = False

        # Module availability flags (set during init)
        self._trail_available = False
        self._grid_available = False
        self._grid_enabled = False

        # Watched pairs filter — only process ticks for these
        ws_pairs = os.getenv("WS_PAIRS", "btcidr,ethidr,solidr,bnbidr")
        self._watched_pairs = set(p.strip().lower() for p in ws_pairs.split(",") if p.strip())
        log.info(f"Reactive watching {len(self._watched_pairs)} pairs: {', '.join(sorted(self._watched_pairs))}")

        # Cached function references (avoid import loops)
        self._check_trailing_stop = None
        self._remove_trailing_stop = None
        self._mark_scale_plan_cancelled = None
        self._get_active_grids = None
        self._check_grid_fills_fn = None
        self._fill_grid_order_fn = None
        self._get_balance = None

        log.info("ReactiveEngine initialized")

    def setup_modules(self):
        """
        Late-import modules to avoid circular imports.
        Called once after all modules are loaded.
        """
        # Trailing stops from aria_risk
        try:
            from aria_risk import (check_trailing_stop, remove_trailing_stop,
                                   set_trailing_stop)
            from aria_trader import place_order, get_balance, mark_scale_plan_cancelled
            self._check_trailing_stop = check_trailing_stop
            self._remove_trailing_stop = remove_trailing_stop
            self._mark_scale_plan_cancelled = mark_scale_plan_cancelled
            self._get_balance = get_balance
            self._trail_available = True
            log.info("  Reactive: trailing stop module linked")
        except ImportError as e:
            log.warning(f"  Reactive: trailing stop unavailable: {e}")

        # Grid from aria_grid
        try:
            from aria_grid import (get_active_grids, check_grid_fills,
                                   fill_grid_order, GRID_ENABLED)
            self._get_active_grids = get_active_grids
            self._check_grid_fills_fn = check_grid_fills
            self._fill_grid_order_fn = fill_grid_order
            self._grid_available = True
            self._grid_enabled = GRID_ENABLED
            if GRID_ENABLED:
                log.info("  Reactive: grid module linked (ENABLED)")
            else:
                log.info("  Reactive: grid module linked (disabled)")
        except ImportError as e:
            log.warning(f"  Reactive: grid module unavailable: {e}")

    def start(self):
        """Start the action worker thread."""
        if self._running:
            return
        self._running = True
        self._worker_thread = threading.Thread(
            target=self._action_worker, daemon=True, name="ReactiveWorker")
        self._worker_thread.start()
        _reactive_stats["started_at"] = datetime.now(timezone.utc).isoformat()
        log.info("ReactiveEngine worker started")

    def stop(self):
        """Stop the action worker thread."""
        self._running = False
        if self._worker_thread and self._worker_thread.is_alive():
            self._worker_thread.join(timeout=5)
        log.info("ReactiveEngine stopped")

    # ═══════════════════════════════════════════════════════════
    # MAIN TICK HANDLER — called by WS on every price update
    # ═══════════════════════════════════════════════════════════

    def on_tick(self, pair: str, price_data: dict):
        """
        Called by IndodaxWebSocket on_price_update for every price tick.

        Args:
            pair:       e.g. "btcidr"
            price_data: {"last": float, "buy": float, "sell": float, ...}
        """
        try:
            price = price_data.get("last", 0)
            if price <= 0:
                return

            # Only process pairs we're actively watching (skip 400+ others from summary feed)
            if self._watched_pairs and pair not in self._watched_pairs:
                return

            now = time.time()
            _reactive_stats["ticks_processed"] += 1
            _reactive_stats["last_tick"] = datetime.now(timezone.utc).isoformat()

            # Extract symbol: btcidr → BTC
            symbol = pair.replace("idr", "").upper()
            pair_upper = pair.upper()  # BTCIDR

            # ── 1. Check Trailing Stops (most critical) ────────
            if self._trail_available:
                last_trail = self._last_trail_check.get(symbol, 0)
                if now - last_trail >= TRAIL_CHECK_MIN_INTERVAL:
                    self._check_trailing(symbol, price, now)
                    self._last_trail_check[symbol] = now

            # ── 2. Check Grid Fills ────────────────────────────
            if self._grid_available and self._grid_enabled:
                last_grid = self._last_grid_check.get(pair_upper, 0)
                if now - last_grid >= GRID_CHECK_MIN_INTERVAL:
                    self._check_grids(pair_upper, symbol, price, now)
                    self._last_grid_check[pair_upper] = now

            # ── 3. Detect Significant Price Move ───────────────
            self._check_significant_move(pair, symbol, price, now)

            # Track price history (keep last 60 ticks per pair for analysis)
            with self._lock:
                hist = self._price_history[pair]
                hist.append((now, price))
                if len(hist) > 60:
                    self._price_history[pair] = hist[-60:]

            # ── 4. Tick heartbeat (every 5 min) ──────────────
            self._tick_counts[pair] += 1
            if now - self._last_heartbeat >= 300:  # 5 minutes
                self._last_heartbeat = now
                total = sum(self._tick_counts.values())
                active = len(self._tick_counts)
                top5 = sorted(self._tick_counts.items(), key=lambda x: -x[1])[:5]
                top_str = ", ".join(f"{p.replace('idr','').upper()}:{c}" for p, c in top5)
                log.info(f"  📡 WS heartbeat: {total} ticks | {active} active pairs | "
                         f"Top: {top_str}")
                self._tick_counts = defaultdict(int)  # Reset

        except Exception as e:
            log.warning(f"Reactive tick error ({pair}): {e}")

    # ═══════════════════════════════════════════════════════════
    # TRAILING STOP — instant check on every tick
    # ═══════════════════════════════════════════════════════════

    def _check_trailing(self, symbol: str, current_price: float, now: float):
        """Check if trailing stop is triggered for this symbol."""
        _reactive_stats["trailing_checks"] += 1

        result = self._check_trailing_stop(symbol, current_price)
        if not result.get("exists"):
            return

        # ── TP1 partial sell via reactive engine ─────────────
        partial_qty = result.get("partial_sell_qty", 0)
        if partial_qty > 0 and not result.get("tp1_sold"):
            log.info(f"  ⚡ REACTIVE TP1: {symbol} @ Rp {current_price:,.0f} | "
                     f"Partial sell: {partial_qty:.6f}")
            if self.tg:
                try:
                    self.tg.send(
                        f"⚡🎯 <b>REACTIVE TP1 HIT</b>\n"
                        f"Coin: <b>{symbol}</b>\n"
                        f"Price: Rp {current_price:,.0f}\n"
                        f"Selling 50% ({partial_qty:.6f})\n"
                        f"⚡ Detected in <1s via WebSocket"
                    )
                except Exception:
                    pass
            self._queue_action({
                "type": "tp1_partial_sell",
                "symbol": symbol,
                "price": current_price,
                "qty": partial_qty,
                "timestamp": now,
            })

        if result.get("triggered"):
            _reactive_stats["trailing_triggered"] += 1
            pnl_pct = result.get("pnl_pct", 0)
            reason  = result.get("sell_reason", "Trail hit")
            locked  = "🔒 " if result.get("profit_locked") else ""

            log.info(f"  ⚡ {locked}REACTIVE trail stop: {symbol} @ Rp {current_price:,.0f} | "
                     f"PnL: {pnl_pct:+.2f}% | {reason}")

            # Send immediate Telegram alert
            if self.tg:
                try:
                    self.tg.send(
                        f"⚡ <b>REACTIVE TRAIL STOP</b>\n"
                        f"Coin: <b>{symbol}</b>\n"
                        f"{locked}Reason: {reason}\n"
                        f"Price: Rp {current_price:,.0f}\n"
                        f"PnL: {pnl_pct:+.2f}%\n"
                        f"Trail: Rp {result.get('trail_level', 0):,.0f}\n"
                        f"Peak PnL: Rp {result.get('peak_profit_idr', 0):,.0f}\n"
                        f"Action: {'🔴 SELL' if self.place_order_fn else '📝 PAPER'}\n"
                        f"⚡ Detected in <1s via WebSocket"
                    )
                except Exception:
                    pass

            # Remove trailing stop
            self._remove_trailing_stop(symbol)
            if self._mark_scale_plan_cancelled:
                try:
                    self._mark_scale_plan_cancelled(symbol)
                except Exception:
                    pass

            # Queue sell order (executed by worker thread)
            self._queue_action({
                "type": "trailing_sell",
                "symbol": symbol,
                "price": current_price,
                "pnl_pct": pnl_pct,
                "timestamp": now,
            })

    # ═══════════════════════════════════════════════════════════
    # GRID FILLS — instant check on every tick
    # ═══════════════════════════════════════════════════════════

    def _check_grids(self, pair_upper: str, symbol: str,
                     current_price: float, now: float):
        """Check if any grid orders should be filled at current price."""
        _reactive_stats["grid_checks"] += 1

        try:
            grids = self._get_active_grids()
            for grid in grids:
                if grid["pair"] != pair_upper:
                    continue

                fills = self._check_grid_fills_fn(grid["id"], current_price)
                for order in fills:
                    _reactive_stats["grid_fills"] += 1
                    mode = "LIVE" if self.place_order_fn else "PAPER"

                    result = self._fill_grid_order_fn(
                        order=order,
                        fill_price=current_price,
                        mode=mode,
                        place_order_fn=self.place_order_fn,
                    )

                    log.info(f"  ⚡ REACTIVE grid fill: {result['pair']} {result['side']} "
                             f"L{result['level']} @ Rp {current_price:,.0f} "
                             f"PnL: Rp {result.get('pnl', 0):,.0f}")

                    if self.tg:
                        try:
                            emoji = "🟢" if result["side"] == "BUY" else "🔴"
                            self.tg.send(
                                f"⚡ <b>REACTIVE GRID FILL</b>\n"
                                f"{emoji} {result['pair']} {result['side']} "
                                f"@ Level {result['level']}\n"
                                f"Price: Rp {current_price:,.0f}\n"
                                f"PnL: Rp {result.get('pnl', 0):,.0f}\n"
                                f"Mode: {mode}\n"
                                f"⚡ Filled in <2s via WebSocket"
                            )
                        except Exception:
                            pass
        except Exception as e:
            log.warning(f"Reactive grid check error: {e}")

    # ═══════════════════════════════════════════════════════════
    # SIGNIFICANT MOVE DETECTION — fast signal pre-check
    # ═══════════════════════════════════════════════════════════

    def _check_significant_move(self, pair: str, symbol: str,
                                 current_price: float, now: float):
        """
        Detect if price has moved significantly since last reference.
        If so, fire a callback for fast signal pre-check.
        """
        significant = False
        pct_change = 0.0
        direction = "UP"
        ref_price = 0.0

        with self._lock:
            ref = self._reference_prices.get(pair)

            if ref is None:
                # First tick — set reference
                self._reference_prices[pair] = {"price": current_price, "ts": now}
                return

            ref_price = ref["price"]
            if ref_price <= 0:
                self._reference_prices[pair] = {"price": current_price, "ts": now}
                return

            # Calculate % change from reference
            pct_change = ((current_price - ref_price) / ref_price) * 100
            direction = "UP" if pct_change > 0 else "DOWN"

            if abs(pct_change) < SIGNIFICANT_MOVE_PCT:
                return  # Not significant — skip entirely

            # Significant move detected
            significant = True
            _reactive_stats["significant_moves"] += 1

            # Check cooldown
            last_fast = self._last_fast_check.get(pair, 0)
            if now - last_fast < FAST_CHECK_COOLDOWN_SEC:
                # Reset reference but don't trigger (cooldown)
                self._reference_prices[pair] = {"price": current_price, "ts": now}
                return

            self._last_fast_check[pair] = now
            # Reset reference price to current
            self._reference_prices[pair] = {"price": current_price, "ts": now}

        # Log the significant move (only when >= threshold)
        log.info(f"  📊 Significant move: {symbol} {direction} {abs(pct_change):.1f}% "
                 f"(Rp {ref_price:,.0f} → Rp {current_price:,.0f})")

        # Send Telegram alert (with cooldown)
        if self.tg:
            last_alert = self._last_alert.get(pair, 0)
            if now - last_alert >= ALERT_COOLDOWN_SEC:
                self._last_alert[pair] = now
                emoji = "🚀" if direction == "UP" else "📉"
                try:
                    self.tg.send(
                        f"{emoji} <b>PRICE MOVE: {symbol}</b>\n"
                        f"Change: {pct_change:+.1f}%\n"
                        f"Price: Rp {current_price:,.0f}\n"
                        f"⚡ Real-time WebSocket detection"
                    )
                except Exception:
                    pass

        # ── v2.5b: Pump detection → reactive BUY ──────────────
        if (PUMP_BUY_ENABLED and direction == "UP"
                and abs(pct_change) >= PUMP_THRESHOLD_PCT):
            _reactive_stats["pump_detected"] += 1
            log.info(f"  🚀 PUMP DETECTED: {symbol} +{pct_change:.1f}% "
                     f"(threshold: {PUMP_THRESHOLD_PCT}%)")

            # Volume check via recent tick frequency (proxy for volume)
            tick_count = len(self._price_history.get(pair, []))
            if tick_count >= 5:  # At least 5 ticks = active trading
                self._queue_action({
                    "type": "pump_buy",
                    "symbol": symbol,
                    "price": current_price,
                    "pct_change": pct_change,
                    "idr_amount": PUMP_BUY_IDR,
                    "timestamp": now,
                })
            else:
                log.info(f"  🚀 Pump skipped (low tick activity: {tick_count} ticks)")

        # Fire callback for fast signal analysis
        if self.on_significant_move_cb:
            try:
                self.on_significant_move_cb(pair, pct_change, direction)
                _reactive_stats["fast_signals"] += 1
            except Exception as e:
                log.warning(f"Fast check callback error: {e}")

    # ═══════════════════════════════════════════════════════════
    # ACTION WORKER THREAD — executes orders off the WS thread
    # ═══════════════════════════════════════════════════════════

    def _queue_action(self, action: dict):
        """Add an action to the execution queue (thread-safe)."""
        with self._action_lock:
            self._action_queue.append(action)

    def _action_worker(self):
        """
        Worker thread that processes queued actions.
        Runs order execution off the WebSocket thread to avoid blocking ticks.
        """
        while self._running:
            action = None
            with self._action_lock:
                if self._action_queue:
                    action = self._action_queue.pop(0)

            if action is None:
                time.sleep(0.1)  # Don't busy-wait
                continue

            try:
                self._execute_action(action)
            except Exception as e:
                log.error(f"Reactive action error: {e}")

    def _execute_action(self, action: dict):
        """Execute a queued action (trailing sell, pump buy, etc.)."""
        atype = action.get("type")

        if atype == "trailing_sell":
            symbol = action["symbol"]
            price = action["price"]

            if not self.place_order_fn:
                log.info(f"  📝 PAPER trailing sell: {symbol} @ Rp {price:,.0f}")
                return

            # Get actual balance to sell
            try:
                balance = self._get_balance()
                qty = float(balance.get(symbol.lower(), 0))
                if qty <= 0:
                    log.warning(f"  Trailing sell {symbol}: no balance to sell")
                    return

                from aria_trader import place_order
                result = place_order(
                    pair=symbol + "IDR",
                    order_type="sell",
                    price=price,
                    coin_qty=qty,
                    signal_score=99,
                    reasoning="Reactive trailing stop triggered (WS)",
                    tg_notifier=self.tg,
                )
                log.info(f"  ⚡ Reactive sell executed: {symbol} | {result.get('status')}")
            except Exception as e:
                log.error(f"  Reactive trailing sell error for {symbol}: {e}")

        elif atype == "tp1_partial_sell":
            symbol = action["symbol"]
            price = action["price"]
            sell_qty = action.get("qty", 0)

            if not self.place_order_fn or sell_qty <= 0:
                log.info(f"  📝 PAPER TP1 partial sell: {symbol} @ Rp {price:,.0f}")
                return

            try:
                from aria_trader import place_order
                from aria_risk import mark_tp1_sold
                result = place_order(
                    pair=symbol + "IDR",
                    order_type="sell",
                    price=price,
                    coin_qty=sell_qty,
                    signal_score=95,
                    reasoning=f"Reactive TP1 partial sell (50%)",
                    tg_notifier=self.tg,
                )
                if result.get("status") in ("success", "filled", "open"):
                    mark_tp1_sold(symbol)
                log.info(f"  ⚡🎯 Reactive TP1 sell: {symbol} | {result.get('status')}")
                _reactive_stats["tp1_partial_sells"] = _reactive_stats.get("tp1_partial_sells", 0) + 1
            except Exception as e:
                log.error(f"  Reactive TP1 sell error for {symbol}: {e}")

        elif atype == "pump_buy":
            symbol = action["symbol"]
            price = action["price"]
            pct_change = action.get("pct_change", 0)
            idr_amount = action.get("idr_amount", PUMP_BUY_IDR)

            log.info(f"  🚀 PUMP BUY: {symbol} @ Rp {price:,.0f} (+{pct_change:.1f}%) | Rp {idr_amount:,.0f}")

            try:
                from aria_trader import place_order
                from aria_risk import set_trailing_stop

                result = place_order(
                    pair=symbol + "IDR",
                    order_type="buy",
                    price=price,
                    idr_amount=idr_amount,
                    signal_score=85,
                    reasoning=f"Reactive pump buy: +{pct_change:.1f}% detected via WS",
                    tg_notifier=self.tg,
                )
                status = result.get("status", "?")
                log.info(f"  🚀 Pump buy result: {symbol} | {status}")
                _reactive_stats["pump_buys"] += 1

                # Set tight trailing stop immediately
                if status in ("EXECUTED", "SIMULATED"):
                    try:
                        # Use tight trail: PUMP_TRAIL_PCT of entry price
                        atr_approx = price * PUMP_TRAIL_PCT / 100
                        set_trailing_stop(symbol, price, atr_approx)
                        log.info(f"  🔒 Pump trail set: {symbol} @ {PUMP_TRAIL_PCT}% = Rp {atr_approx:,.0f}")
                    except Exception as e:
                        log.warning(f"  Pump trail set error: {e}")

                # Telegram notification
                if self.tg:
                    self.tg.send(
                        f"🚀 <b>PUMP BUY EXECUTED</b>\n"
                        f"Coin: <b>{symbol}</b>\n"
                        f"Move: +{pct_change:.1f}%\n"
                        f"Price: Rp {price:,.0f}\n"
                        f"Amount: Rp {idr_amount:,.0f}\n"
                        f"Trail: {PUMP_TRAIL_PCT}%\n"
                        f"Status: {status}\n"
                        f"⚡ Reactive WS detection"
                    )
            except Exception as e:
                log.error(f"  Pump buy error for {symbol}: {e}")

    # ═══════════════════════════════════════════════════════════
    # PRICE ALERTS — user-configurable price levels
    # ═══════════════════════════════════════════════════════════

    def set_price_alert(self, symbol: str, target_price: float,
                        direction: str = "above"):
        """
        Set a price alert that fires when price crosses target.
        direction: "above" or "below"
        """
        with self._lock:
            key = f"{symbol}_{direction}_{target_price}"
            if not hasattr(self, "_price_alerts"):
                self._price_alerts = {}
            self._price_alerts[key] = {
                "symbol": symbol,
                "target": target_price,
                "direction": direction,
                "active": True,
            }
        log.info(f"Price alert set: {symbol} {direction} Rp {target_price:,.0f}")

    # ═══════════════════════════════════════════════════════════
    # STATUS & STATS
    # ═══════════════════════════════════════════════════════════

    def get_stats(self) -> dict:
        """Get reactive engine statistics."""
        stats = _reactive_stats.copy()
        with self._lock:
            stats["tracked_pairs"] = len(self._reference_prices)
            stats["price_history_pairs"] = len(self._price_history)
            stats["pending_actions"] = len(self._action_queue)
        return stats

    def get_recent_prices(self, pair: str, n: int = 10) -> list:
        """Get last N price ticks for a pair."""
        with self._lock:
            return list(self._price_history.get(pair.lower(), []))[-n:]

    def reset_reference_prices(self):
        """Reset all reference prices (e.g., after a full scan cycle)."""
        with self._lock:
            self._reference_prices.clear()
        log.debug("Reference prices reset")


# ═══════════════════════════════════════════════════════════
# MODULE-LEVEL SINGLETON
# ═══════════════════════════════════════════════════════════

_reactive_engine = None

def get_reactive_engine() -> ReactiveEngine:
    """Get the global ReactiveEngine instance."""
    global _reactive_engine
    return _reactive_engine

def init_reactive_engine(tg_notifier=None, place_order_fn=None,
                         on_significant_move=None) -> ReactiveEngine:
    """Create and configure the global ReactiveEngine."""
    global _reactive_engine
    _reactive_engine = ReactiveEngine(
        tg_notifier=tg_notifier,
        place_order_fn=place_order_fn,
        on_significant_move=on_significant_move,
    )
    _reactive_engine.setup_modules()
    return _reactive_engine

def start_reactive() -> bool:
    """Start the reactive engine's worker thread."""
    if _reactive_engine:
        _reactive_engine.start()
        return True
    return False

def update_watched_pairs(new_pairs: list):
    """Expand the reactive engine's watched pairs set."""
    if _reactive_engine is None:
        return
    added = []
    for p in new_pairs:
        p_lower = p.strip().lower()
        if p_lower not in _reactive_engine._watched_pairs:
            _reactive_engine._watched_pairs.add(p_lower)
            added.append(p_lower)
    if added:
        log.info(f"Reactive pairs expanded: +{len(added)} → {len(_reactive_engine._watched_pairs)} total")

def stop_reactive():
    """Stop the reactive engine."""
    global _reactive_engine
    if _reactive_engine:
        _reactive_engine.stop()
        _reactive_engine = None
