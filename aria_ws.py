# ═══════════════════════════════════════════════════════════
# ARIA — WebSocket Real-Time Data Feed v2.0
# Indodax Centrifugo WebSocket integration:
#   - Live ticker prices via wss://ws3.indodax.com/ws/
#   - Centrifugo auth with static JWT token
#   - Auto-reconnect with exponential backoff
#   - Thread-safe price cache for instant market reads
#   - Centrifugo ping (method 7) to maintain connection
#   - Callbacks for price update events
# ═══════════════════════════════════════════════════════════
import os
import json
import time
import threading
import logging
from datetime import datetime, timezone
from collections import defaultdict

log = logging.getLogger("ARIA.ws")

# ── Configuration ──────────────────────────────────────────
WS_ENABLED   = os.getenv("WS_ENABLED", "false").lower() == "true"
WS_URL       = os.getenv("WS_URL", "wss://ws3.indodax.com/ws/")
WS_PAIRS     = os.getenv("WS_PAIRS", "btcidr,ethidr,solidr,bnbidr")
WS_RECONNECT_MAX = int(os.getenv("WS_RECONNECT_MAX_SEC", "60"))

# Static public JWT token for Indodax Centrifugo (expires 2031)
# Published in official docs: github.com/btcid/indodax-official-api-docs
CENTRIFUGO_TOKEN = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
    ".eyJleHAiOjE5NDY2MTg0MTV9"
    ".UR1lBM6Eqh0yWz-PVirw1uPCxe60FdchR8eNVdsskeo"
)

# Try importing websocket-client (pip install websocket-client)
try:
    import websocket
    _WS_LIBRARY = True
except ImportError:
    _WS_LIBRARY = False
    log.warning("websocket-client not installed. Run: pip install websocket-client")


class IndodaxWebSocket:
    """
    Indodax WebSocket client for real-time price data.

    Usage:
        ws = IndodaxWebSocket(pairs=["btcidr", "ethidr"])
        ws.start()
        price = ws.get_price("btcidr")  # instant cached price
        ws.stop()
    """

    def __init__(self, pairs: list = None, on_price_update=None):
        """
        Args:
            pairs:           List of pair strings e.g. ["btcidr", "ethidr"]
            on_price_update: Callback fn(pair, price_data) called on each tick
        """
        self.pairs = pairs or [p.strip().lower() for p in WS_PAIRS.split(",")]
        self.on_price_update = on_price_update

        # Thread-safe price cache
        self._lock = threading.Lock()
        self._prices = {}         # {pair: {last, buy, sell, high, low, vol, ts}}
        self._connected = False
        self._running = False
        self._ws = None
        self._thread = None
        self._reconnect_delay = 1  # Start at 1 second

        # Stats
        self._stats = {
            "messages":     0,
            "reconnects":   0,
            "last_msg":     None,
            "connected_at": None,
            "errors":       0,
        }

    # ── Public API ─────────────────────────────────────────

    def start(self):
        """Start WebSocket connection in background thread."""
        if not _WS_LIBRARY:
            log.error("Cannot start WS: websocket-client not installed")
            return False
        if self._running:
            log.warning("WebSocket already running")
            return True

        self._running = True
        self._thread = threading.Thread(target=self._run_loop, daemon=True,
                                         name="IndodaxWS")
        self._thread.start()
        log.info(f"WebSocket started for {len(self.pairs)} pairs: {', '.join(self.pairs)}")
        return True

    def stop(self):
        """Stop WebSocket connection."""
        self._running = False
        if self._ws:
            try:
                self._ws.close()
            except Exception:
                pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5)
        log.info("WebSocket stopped")

    def get_price(self, pair: str) -> dict:
        """
        Get latest cached price for a pair.
        Returns: {last, buy, sell, high, low, vol, ts} or empty dict
        """
        with self._lock:
            return self._prices.get(pair.lower(), {}).copy()

    def get_all_prices(self) -> dict:
        """Get all cached prices. Returns: {pair: {last, buy, sell, ...}}"""
        with self._lock:
            return {k: v.copy() for k, v in self._prices.items()}

    def is_connected(self) -> bool:
        return self._connected

    def get_stats(self) -> dict:
        return self._stats.copy()

    def get_price_for_snapshot(self) -> dict:
        """
        Get prices formatted for ARIA market snapshot compatibility.
        Returns: {SYMBOL: {"idr": price, "usd": 0, "btc": 0, ...}}
        """
        result = {}
        with self._lock:
            for pair, data in self._prices.items():
                # Extract symbol (e.g., btcidr → BTC)
                symbol = pair.replace("idr", "").upper()
                result[symbol] = {
                    "idr":        data.get("last", 0),
                    "usd":        0,     # WS doesn't provide USD — API fallback
                    "btc":        0,
                    "change_24h": 0,
                    "volume_24h": data.get("vol", 0),
                    "ws_live":    True,
                    "ws_ts":      data.get("ts", ""),
                    "bid":        data.get("buy", 0),
                    "ask":        data.get("sell", 0),
                    "high_24h":   data.get("high", 0),
                    "low_24h":    data.get("low", 0),
                }
        return result

    # ── Internal ───────────────────────────────────────────

    def _run_loop(self):
        """Main reconnect loop — runs in background thread."""
        while self._running:
            try:
                self._connect()
            except Exception as e:
                log.warning(f"WS connection error: {e}")
                self._stats["errors"] += 1

            if not self._running:
                break

            # Exponential backoff
            delay = min(self._reconnect_delay, WS_RECONNECT_MAX)
            log.info(f"WS reconnecting in {delay}s...")
            time.sleep(delay)
            self._reconnect_delay = min(self._reconnect_delay * 2, WS_RECONNECT_MAX)
            self._stats["reconnects"] += 1

    def _connect(self):
        """Establish WebSocket connection to Centrifugo."""
        self._ws = websocket.WebSocketApp(
            WS_URL,
            on_open=self._on_open,
            on_message=self._on_message,
            on_error=self._on_error,
            on_close=self._on_close,
        )

        # Start Centrifugo ping thread (method 7, not native WS ping)
        self._start_centrifugo_ping()

        # run_forever blocks until connection is closed
        # suppress_origin=True prevents 403 Forbidden from Centrifugo
        # Disable native WS ping — we use Centrifugo method 7 instead
        self._ws.run_forever(
            ping_interval=0,
            reconnect=0,  # We handle reconnect ourselves
            suppress_origin=True,
        )

    def _on_open(self, ws):
        """Authenticate with Centrifugo, then subscribe to channels."""
        self._connected = True
        self._reconnect_delay = 1  # Reset backoff on successful connect
        self._stats["connected_at"] = datetime.now(timezone.utc).isoformat()
        self._authenticated = False
        self._msg_id = 1
        log.info(f"WS connected to {WS_URL}")

        # Step 1: Send Centrifugo authentication with static JWT
        auth_msg = json.dumps({
            "params": {"token": CENTRIFUGO_TOKEN},
            "id": self._msg_id,
        })
        self._msg_id += 1
        try:
            ws.send(auth_msg)
            log.info("WS auth token sent, waiting for confirmation...")
        except Exception as e:
            log.error(f"WS auth send failed: {e}")

    def _subscribe_all(self, ws):
        """Subscribe to all configured channels after auth succeeds."""
        # Subscribe to chart:tick-{pair} for each pair
        for pair in self.pairs:
            channel = f"chart:tick-{pair.lower()}"
            sub_msg = json.dumps({
                "method": 1,
                "params": {"channel": channel},
                "id": self._msg_id,
            })
            self._msg_id += 1
            try:
                ws.send(sub_msg)
                log.info(f"WS subscribed: {channel}")
            except Exception as e:
                log.warning(f"WS subscribe error for {pair}: {e}")

        # Subscribe to market:order-book for bid/ask spread
        for pair in self.pairs:
            channel = f"market:order-book-{pair.lower()}"
            sub_msg = json.dumps({
                "method": 1,
                "params": {"channel": channel},
                "id": self._msg_id,
            })
            self._msg_id += 1
            try:
                ws.send(sub_msg)
                log.debug(f"WS subscribed: {channel}")
            except Exception:
                pass

        # Subscribe to market:summary-24h for broader data
        try:
            summary_msg = json.dumps({
                "method": 1,
                "params": {"channel": "market:summary-24h"},
                "id": self._msg_id,
            })
            self._msg_id += 1
            ws.send(summary_msg)
            log.info("WS subscribed: market:summary-24h")
        except Exception:
            pass

        log.info(f"WS subscriptions complete — {len(self.pairs)} pairs")

    def _on_message(self, ws, message):
        """Process incoming Centrifugo WebSocket message.

        Auth response:
          {"id":1, "result":{"client":"...","version":"...","expires":true,"ttl":N}}

        chart:tick-{pair} push:
          {"result":{"channel":"chart:tick-btcidr",
                     "data":{"data":[[epoch, seq, price, vol]], "offset":N}}}

        market:summary-24h push:
          {"result":{"channel":"market:summary-24h",
                     "data":{"data":[[pair, epoch, last, low, high, prev, vol_idr, vol_coin]],
                             "offset":N}}}

        market:order-book-{pair} push:
          {"result":{"channel":"market:order-book-btcidr",
                     "data":{"data":{"pair":"btcidr",
                                     "ask":[{"price":...,"btc_volume":...}],
                                     "bid":[{"price":...,"btc_volume":...}]},
                             "offset":N}}}
        """
        try:
            data = json.loads(message)
            self._stats["messages"] += 1
            self._stats["last_msg"] = datetime.now(timezone.utc).isoformat()

            # ── Auth response (has "id" matching our auth id) ──
            if "id" in data and not self._authenticated:
                result = data.get("result", {})
                if isinstance(result, dict) and "client" in result:
                    self._authenticated = True
                    client_id = result.get("client", "?")
                    log.info(f"WS authenticated! client={client_id}")
                    # Now safe to subscribe
                    self._subscribe_all(ws)
                    return
                elif "error" in data:
                    err = data["error"]
                    log.error(f"WS auth failed: {err}")
                    return

            # ── Subscription confirmation (has "id" + "result" but no channel) ──
            if "id" in data:
                result = data.get("result", {})
                if isinstance(result, dict) and "channel" not in result:
                    return  # Just a subscribe ACK, skip

            # ── Push data (has "result" with "channel") ──
            result = data.get("result", {})
            if not isinstance(result, dict):
                return

            channel = result.get("channel", "")
            if not channel:
                return

            payload = result.get("data", {})
            if not isinstance(payload, dict):
                return

            # ── chart:tick-{pair} → live price ticks ──
            if channel.startswith("chart:tick-"):
                pair = channel.replace("chart:tick-", "").lower()
                tick_rows = payload.get("data", [])
                # tick_rows is [[epoch, seq, price, vol], ...]
                if isinstance(tick_rows, list):
                    for row in tick_rows:
                        if isinstance(row, list) and len(row) >= 3:
                            price = float(row[2])
                            vol = float(row[3]) if len(row) > 3 else 0
                            if price > 0:
                                self._update_price(pair, {
                                    "last": price,
                                    "buy": price,
                                    "sell": price,
                                    "vol": vol,
                                })

            # ── market:order-book-{pair} → bid/ask spread ──
            elif channel.startswith("market:order-book-"):
                pair = channel.replace("market:order-book-", "").lower()
                book = payload.get("data", {})
                if isinstance(book, dict):
                    asks = book.get("ask", [])
                    bids = book.get("bid", [])
                    best_ask = float(asks[0]["price"]) if asks else 0
                    best_bid = float(bids[0]["price"]) if bids else 0
                    if best_ask > 0 or best_bid > 0:
                        with self._lock:
                            if pair in self._prices:
                                if best_ask > 0:
                                    self._prices[pair]["sell"] = best_ask
                                if best_bid > 0:
                                    self._prices[pair]["buy"] = best_bid

            # ── market:summary-24h → periodic market overview ──
            elif channel == "market:summary-24h":
                summary_rows = payload.get("data", [])
                # summary_rows is [[pair, epoch, last, low, high, prev, vol_idr, vol_coin], ...]
                if isinstance(summary_rows, list):
                    for row in summary_rows:
                        if isinstance(row, list) and len(row) >= 6:
                            pair = str(row[0]).lower().replace("_", "")
                            self._update_price(pair, {
                                "last":  float(row[2]),
                                "low":   float(row[3]),
                                "high":  float(row[4]),
                                "vol":   float(row[6]) if len(row) > 6 else 0,
                            })

        except json.JSONDecodeError:
            log.debug(f"WS non-JSON message: {message[:100]}")
        except Exception as e:
            log.warning(f"WS message processing error: {e}")

    def _on_error(self, ws, error):
        log.warning(f"WS error: {error}")
        self._stats["errors"] += 1

    def _on_close(self, ws, close_status_code, close_msg):
        self._connected = False
        log.info(f"WS closed: {close_status_code} {close_msg}")

    def _start_centrifugo_ping(self):
        """Start a thread that sends Centrifugo ping (method 7) every 25s."""
        def _ping_loop():
            ping_id = 900
            while self._running and self._ws:
                time.sleep(25)
                if self._connected and self._authenticated and self._ws:
                    try:
                        self._ws.send(json.dumps({"method": 7, "id": ping_id}))
                        ping_id += 1
                        log.debug("WS centrifugo ping sent")
                    except Exception:
                        break  # Connection lost, exit ping loop
        t = threading.Thread(target=_ping_loop, daemon=True, name="WS-Ping")
        t.start()

    def _update_price(self, pair: str, data: dict):
        """Update price cache from ticker data."""
        try:
            price_data = {
                "last":  float(data.get("last", 0)),
                "buy":   float(data.get("buy", 0)),
                "sell":  float(data.get("sell", 0)),
                "high":  float(data.get("high", 0)),
                "low":   float(data.get("low", 0)),
                "vol":   float(data.get("vol_idr", data.get("vol", 0))),
                "ts":    datetime.now(timezone.utc).isoformat(),
            }

            with self._lock:
                self._prices[pair] = price_data

            # Fire callback
            if self.on_price_update:
                try:
                    self.on_price_update(pair, price_data)
                except Exception as e:
                    log.warning(f"WS price callback error: {e}")

        except (ValueError, TypeError) as e:
            log.debug(f"WS price parse error for {pair}: {e}")

    def update_pairs(self, new_pairs: list) -> list:
        """
        Subscribe to additional pairs while connected.
        Returns list of newly added pairs (skips already-subscribed ones).
        """
        added = []
        for pair in new_pairs:
            p = pair.strip().lower()
            if p in self.pairs:
                continue
            self.pairs.append(p)
            added.append(p)

            # Subscribe live if connected and authenticated
            if self._connected and self._authenticated and self._ws:
                try:
                    # chart:tick channel
                    ch = f"chart:tick-{p}"
                    msg = json.dumps({"method": 1, "params": {"channel": ch}, "id": self._msg_id})
                    self._msg_id += 1
                    self._ws.send(msg)
                    log.info(f"WS live-subscribed: {ch}")
                    # order-book channel
                    ob_ch = f"market:order-book-{p}"
                    ob_msg = json.dumps({"method": 1, "params": {"channel": ob_ch}, "id": self._msg_id})
                    self._msg_id += 1
                    self._ws.send(ob_msg)
                except Exception as e:
                    log.debug(f"WS live subscribe error for {p}: {e}")

        if added:
            log.info(f"WS pairs expanded: +{len(added)} → {len(self.pairs)} total")
        return added

    def _process_trade(self, pair: str, data: dict):
        """Process real-time trade data (optional enrichment)."""
        # For now, just update the last price from trade data
        try:
            price = float(data.get("price", 0))
            if price > 0:
                with self._lock:
                    if pair in self._prices:
                        self._prices[pair]["last"] = price
                        self._prices[pair]["ts"] = datetime.now(timezone.utc).isoformat()
        except (ValueError, TypeError):
            pass


# ═══════════════════════════════════════════════════════════
# PRICE MANAGER — merges WS live + API fallback
# ═══════════════════════════════════════════════════════════

class PriceManager:
    """
    Manages price data from multiple sources:
    1. WebSocket (real-time, preferred)
    2. REST API (fallback, polled)

    Provides unified get_prices() interface for the rest of ARIA.
    """

    def __init__(self, ws_client: IndodaxWebSocket = None):
        self.ws = ws_client
        self._api_prices = {}    # Fallback prices from REST API
        self._lock = threading.Lock()

    def update_api_prices(self, prices: dict):
        """Update fallback API prices from market snapshot."""
        with self._lock:
            self._api_prices = prices.copy()

    def get_prices(self) -> dict:
        """
        Get best available prices.
        Uses WS prices if available and fresh (< 30s old),
        otherwise falls back to API prices.
        """
        result = {}

        # Start with API prices as base
        with self._lock:
            result = self._api_prices.copy()

        # Overlay WS prices if available and fresh
        if self.ws and self.ws.is_connected():
            ws_prices = self.ws.get_price_for_snapshot()
            now = datetime.now(timezone.utc)

            for symbol, ws_data in ws_prices.items():
                ws_ts = ws_data.get("ws_ts", "")
                is_fresh = True
                if ws_ts:
                    try:
                        ts = datetime.fromisoformat(ws_ts)
                        if ts.tzinfo is None:
                            ts = ts.replace(tzinfo=timezone.utc)
                        age = (now - ts).total_seconds()
                        is_fresh = age < 30  # Consider stale after 30 seconds
                    except (ValueError, TypeError):
                        is_fresh = False

                if is_fresh and ws_data.get("idr", 0) > 0:
                    # Merge WS data into result, preserving API fields WS doesn't provide
                    if symbol in result:
                        result[symbol]["idr"] = ws_data["idr"]
                        result[symbol]["bid"] = ws_data.get("bid", result[symbol].get("bid", 0))
                        result[symbol]["ask"] = ws_data.get("ask", result[symbol].get("ask", 0))
                        result[symbol]["high_24h"] = ws_data.get("high_24h", result[symbol].get("high_24h", 0))
                        result[symbol]["low_24h"] = ws_data.get("low_24h", result[symbol].get("low_24h", 0))
                        result[symbol]["ws_live"] = True
                    else:
                        result[symbol] = ws_data

        return result

    def get_source_info(self) -> dict:
        """Get info about price data sources."""
        ws_connected = self.ws.is_connected() if self.ws else False
        ws_stats = self.ws.get_stats() if self.ws else {}
        return {
            "ws_connected": ws_connected,
            "ws_messages":  ws_stats.get("messages", 0),
            "ws_errors":    ws_stats.get("errors", 0),
            "ws_reconnects": ws_stats.get("reconnects", 0),
            "api_pairs":    len(self._api_prices),
        }


# ═══════════════════════════════════════════════════════════
# MODULE-LEVEL SINGLETON
# ═══════════════════════════════════════════════════════════

_ws_instance = None
_price_manager = None
_reactive_callback = None   # ReactiveEngine.on_tick callback

def get_ws_client() -> IndodaxWebSocket:
    """Get or create the global WebSocket client."""
    global _ws_instance
    if _ws_instance is None and WS_ENABLED and _WS_LIBRARY:
        pairs = [p.strip().lower() for p in WS_PAIRS.split(",")]
        _ws_instance = IndodaxWebSocket(pairs=pairs, on_price_update=_reactive_callback)
    return _ws_instance

def get_price_manager() -> PriceManager:
    """Get or create the global PriceManager."""
    global _price_manager
    if _price_manager is None:
        ws = get_ws_client()
        _price_manager = PriceManager(ws_client=ws)
    return _price_manager

def set_reactive_callback(callback):
    """
    Set the reactive engine callback BEFORE starting WS.
    This callback fires on every price tick: callback(pair, price_data)
    where pair = "btcidr" and price_data = {last, buy, sell, ...}
    """
    global _reactive_callback, _ws_instance
    _reactive_callback = callback
    # If WS already exists, wire the callback directly
    if _ws_instance is not None:
        _ws_instance.on_price_update = callback
        log.info("Reactive callback hot-wired to existing WS client")

def start_ws():
    """Start the WebSocket client if enabled."""
    if not WS_ENABLED:
        return False
    ws = get_ws_client()
    if ws:
        return ws.start()
    return False

def stop_ws():
    """Stop the WebSocket client."""
    global _ws_instance
    if _ws_instance:
        _ws_instance.stop()
        _ws_instance = None

def update_ws_pairs(new_pairs: list) -> list:
    """
    Expand WS subscriptions for new pairs (e.g., BUY-signal coins).
    Returns list of newly added pair strings.
    """
    if _ws_instance is None:
        return []
    return _ws_instance.update_pairs(new_pairs)


# ═══════════════════════════════════════════════════════════
# CLI
# ═══════════════════════════════════════════════════════════

if __name__ == "__main__":
    logging.basicConfig(level=logging.DEBUG, format="%(asctime)s [%(levelname)s] %(message)s")

    print("ARIA WebSocket Module v1.0")
    print("=" * 40)
    print(f"WS URL:   {WS_URL}")
    print(f"Pairs:    {WS_PAIRS}")
    print(f"Enabled:  {WS_ENABLED}")
    print(f"Library:  {'✅ websocket-client' if _WS_LIBRARY else '❌ not installed'}")

    if not _WS_LIBRARY:
        print("\nInstall: pip install websocket-client")
        exit(1)

    # Quick test
    def on_update(pair, data):
        print(f"  📡 {pair}: Rp {data['last']:,.0f} | bid={data['buy']:,.0f} ask={data['sell']:,.0f}")

    ws = IndodaxWebSocket(on_price_update=on_update)
    ws.start()

    try:
        print("\nListening for price updates (Ctrl+C to stop)...\n")
        while True:
            time.sleep(5)
            stats = ws.get_stats()
            print(f"  Stats: {stats['messages']} msgs | "
                  f"connected={ws.is_connected()} | "
                  f"errors={stats['errors']}")
    except KeyboardInterrupt:
        print("\nStopping...")
        ws.stop()
