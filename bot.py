#!/usr/bin/env python3
"""Meridian Calm Momentum — live paper-trading bot for predicted.gg.

Stdlib only. Small, steady long positions in BTC/ETH/SOL when trend
(EMA9 > EMA21, price > EMA21 on 5m candles) and 1h momentum agree.
Sized for an MPPM gamma=10 score: tiny exposure, quick take-profit,
tighter stop-loss, hard daily-loss and profit-lock brakes, flat book
20 minutes before the deadline. See STRATEGY.md.

Environment:
  CT_API_KEY    predicted.gg API key (required, never printed)
  COMMIT8       first 8 hex chars of the submitted commit (required)
  STATE_PATH    state file (default /tmp/meridian-state.json)
  DEADLINE_UTC  ISO deadline (default 2026-12-22T21:15:00Z)

Usage: python3 bot.py [--once]
"""

import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

API_BASE = "https://predicted.gg"
COINBASE_BASE = "https://api.exchange.coinbase.com"
USER_AGENT = "Mozilla/5.0"
SYMBOLS = ["BTC-USD", "ETH-USD", "SOL-USD"]

MAX_PER_ASSET = 4000.0      # USD notional
TRANCHE = 2000.0            # USD per entry tranche
MAX_TOTAL = 9000.0          # USD total exposure
MICRO_TRANCHE = 600.0       # USD fallback tranche
TAKE_PROFIT = 0.0025        # +0.25%
STOP_LOSS = -0.0018         # -0.18%
DAILY_LOSS_LIMIT = -60.0    # realized USD -> close all, stop
PROFIT_LOCK = 120.0         # realized USD (+ >=12 fills) -> close, stop
PROFIT_LOCK_MIN_FILLS = 12
MICRO_MIN_FILLS = 10
MICRO_IDLE_SECONDS = 45 * 60
TRANCHE_COOLDOWN = 15 * 60
POLL_SECONDS = 60
FLAT_BEFORE_DEADLINE = timedelta(minutes=20)


def log(message):
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"[{stamp}] {message}", flush=True)


def parse_deadline(raw):
    text = (raw or "2026-12-22T21:15:00Z").strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def fmt_qty(qty):
    text = f"{qty:.10f}".rstrip("0").rstrip(".")
    return text if text else "0"


def as_float(value, default=None):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


class State:
    """Persisted counter, fills, realized P&L, and local position book."""

    def __init__(self, path):
        self.path = path
        self.data = {
            "counter": 0,
            "fills": 0,
            "realized": 0.0,
            "book": {},            # symbol -> {qty, avg_price}
            "last_buy_ts": {},     # symbol -> epoch seconds
            "last_strong_ts": None,
            "stopped": False,
            "stop_reason": None,
        }
        try:
            with open(path, "r", encoding="utf-8") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, dict):
                self.data.update(loaded)
        except (OSError, ValueError):
            pass
        if not self.data.get("last_strong_ts"):
            self.data["last_strong_ts"] = time.time()
        self.save()

    def save(self):
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self.data, fh, indent=2)
            os.replace(tmp, self.path)
        except OSError as exc:
            log(f"state save failed: {exc}")

    def next_counter(self):
        self.data["counter"] = int(self.data.get("counter", 0)) + 1
        self.save()
        return self.data["counter"]


class Client:
    def __init__(self, api_key, commit8, state):
        self.api_key = api_key
        self.commit8 = commit8
        self.state = state

    def _request(self, method, url, payload=None, auth=False, timeout=20):
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
        data = None
        if auth:
            headers["Authorization"] = f"Bearer {self.api_key}"
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, method=method,
                                         headers=headers)
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", "replace")
        return json.loads(raw) if raw.strip() else {}

    def get_json(self, url, auth=False):
        for attempt in range(3):
            try:
                return self._request("GET", url, auth=auth)
            except urllib.error.HTTPError as exc:
                if exc.code == 429 and attempt < 2:
                    wait = self._retry_after(exc)
                    log(f"GET 429, waiting {wait:.0f}s")
                    time.sleep(wait)
                    continue
                raise

    @staticmethod
    def _retry_after(exc):
        raw = exc.headers.get("Retry-After") if exc.headers else None
        seconds = as_float(raw, 5.0)
        return max(1.0, min(seconds, 120.0))

    def place_order(self, symbol, side, qty):
        """Market order with idempotent client_order_id; retries reuse it."""
        n = self.state.next_counter()
        client_order_id = f"mf1.{self.commit8}.{n}"
        payload = {
            "client_order_id": client_order_id,
            "symbol": symbol,
            "asset_class": "crypto",
            "side": side,
            "qty": fmt_qty(qty),
            "type": "market",
            "time_in_force": "gtc",
        }
        last_error = None
        for attempt in range(4):
            try:
                body = self._request("POST", API_BASE + "/v1/orders",
                                     payload=payload, auth=True)
                self._record_fill(body)
                log(f"order ok {client_order_id} {side} {fmt_qty(qty)} "
                    f"{symbol} fills={self.state.data['fills']}")
                return body
            except urllib.error.HTTPError as exc:
                detail = ""
                try:
                    detail = exc.read().decode("utf-8", "replace")[:300]
                except Exception:
                    pass
                last_error = f"HTTP {exc.code}: {detail}"
                if exc.code == 429:
                    wait = self._retry_after(exc)
                    log(f"order 429 {client_order_id}, waiting {wait:.0f}s")
                    time.sleep(wait)
                    continue
                if 400 <= exc.code < 500:
                    break  # rejected; retrying the same order will not help
                time.sleep(min(2 ** attempt, 15))
            except Exception as exc:  # network error: safe to retry, same id
                last_error = f"{type(exc).__name__}: {exc}"
                time.sleep(min(2 ** attempt, 15))
        log(f"order failed {client_order_id} {side} {symbol}: {last_error}")
        return None

    def _record_fill(self, body):
        """Count a fill conservatively from whatever the response shows."""
        order = body.get("order", body) if isinstance(body, dict) else {}
        if not isinstance(order, dict):
            order = {}
        status = str(order.get("status", "")).lower()
        filled_qty = as_float(
            order.get("filled_qty", order.get("filled_quantity")), 0.0)
        rejected = status in {"rejected", "cancelled", "canceled", "expired"}
        if not rejected and (filled_qty > 0 or status in {
                "filled", "partially_filled", "accepted", "new",
                "open", "pending", ""}):
            self.state.data["fills"] = int(self.state.data.get("fills", 0)) + 1
            self.state.save()


def ema(values, period):
    if len(values) < period:
        return None
    k = 2.0 / (period + 1)
    result = sum(values[:period]) / period
    for value in values[period:]:
        result = value * k + result * (1 - k)
    return result


def fetch_candles(client, symbol):
    url = (f"{COINBASE_BASE}/products/{symbol}/candles?granularity=300")
    rows = client.get_json(url)
    closes = []
    if isinstance(rows, list):
        for row in reversed(rows):  # API returns newest first
            if isinstance(row, (list, tuple)) and len(row) >= 5:
                close = as_float(row[4])
                if close and close > 0:
                    closes.append(close)
    return closes


def fetch_price(client, symbol):
    body = client.get_json(f"{COINBASE_BASE}/products/{symbol}/ticker")
    if isinstance(body, dict):
        price = as_float(body.get("price"))
        if price and price > 0:
            return price
    return None


def normalize_symbol(raw):
    return str(raw or "").upper().replace("/", "-").replace("_", "-")


def parse_positions(body):
    """Return {symbol: {qty, avg_price}} or None if unparseable."""
    items = None
    if isinstance(body, list):
        items = body
    elif isinstance(body, dict):
        for key in ("positions", "data", "items", "results"):
            if isinstance(body.get(key), list):
                items = body[key]
                break
    if items is None:
        return None
    positions = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        symbol = normalize_symbol(item.get("symbol") or item.get("asset"))
        qty = as_float(item.get("qty", item.get("quantity",
                       item.get("position_qty"))))
        if not symbol or qty is None or abs(qty) < 1e-12:
            continue
        if str(item.get("side", "")).lower() == "short" and qty > 0:
            qty = -qty
        avg = as_float(item.get("avg_entry_price",
                       item.get("average_entry_price",
                       item.get("entry_price", item.get("avg_price")))))
        positions[symbol] = {"qty": qty, "avg_price": avg}
    return positions


def find_realized(body):
    if isinstance(body, dict):
        for key in ("realized_pnl", "realized_pl", "realised_pnl",
                    "realized_profit_loss"):
            value = as_float(body.get(key))
            if value is not None:
                return value
        for value in body.values():
            found = find_realized(value)
            if found is not None:
                return found
    return None


class Bot:
    def __init__(self, client, state, deadline):
        self.client = client
        self.state = state
        self.deadline = deadline

    # -- bookkeeping -------------------------------------------------
    def positions(self):
        """Server positions if readable, else the local book."""
        try:
            parsed = parse_positions(
                self.client.get_json(API_BASE + "/v1/positions", auth=True))
        except Exception as exc:
            log(f"positions fetch failed, using local book: {exc}")
            parsed = None
        book = self.state.data.get("book", {})
        if parsed is None:
            return {s: dict(p) for s, p in book.items() if abs(p["qty"]) > 1e-12}
        for symbol, pos in parsed.items():
            if not pos.get("avg_price") and symbol in book:
                pos["avg_price"] = book[symbol].get("avg_price")
        # Keep the local book in sync with the server view.
        self.state.data["book"] = {
            s: {"qty": p["qty"], "avg_price": p.get("avg_price")}
            for s, p in parsed.items()
        }
        self.state.save()
        return parsed

    def realized(self):
        local = as_float(self.state.data.get("realized"), 0.0)
        try:
            account = self.client.get_json(API_BASE + "/v1/account",
                                           auth=True)
            server = find_realized(account)
            if server is not None:
                return server
        except Exception as exc:
            log(f"account fetch failed: {exc}")
        return local

    def record_buy(self, symbol, qty, price):
        book = self.state.data.setdefault("book", {})
        current = book.get(symbol, {"qty": 0.0, "avg_price": None})
        old_qty = as_float(current.get("qty"), 0.0)
        old_avg = as_float(current.get("avg_price"), price)
        new_qty = old_qty + qty
        book[symbol] = {
            "qty": new_qty,
            "avg_price": (old_qty * old_avg + qty * price) / new_qty
            if new_qty > 0 else price,
        }
        self.state.data.setdefault("last_buy_ts", {})[symbol] = time.time()
        self.state.save()

    def record_sell(self, symbol, qty, price, avg_price):
        if avg_price:
            gain = (price - avg_price) * qty
            self.state.data["realized"] = (
                as_float(self.state.data.get("realized"), 0.0) + gain)
            log(f"realized {gain:+.2f} USD on {symbol} "
                f"(total {self.state.data['realized']:+.2f})")
        book = self.state.data.setdefault("book", {})
        remaining = as_float(book.get(symbol, {}).get("qty"), qty) - qty
        if remaining <= 1e-12:
            book.pop(symbol, None)
        else:
            book[symbol]["qty"] = remaining
        self.state.save()

    def close_position(self, symbol, pos, price, reason):
        if not price:
            # Feed may have failed this minute; try once more so the
            # realized P&L bookkeeping still gets an exit price.
            try:
                price = fetch_price(self.client, symbol)
            except Exception as exc:
                log(f"exit price {symbol} unavailable: {exc}")
        qty = pos["qty"]
        side = "sell" if qty > 0 else "buy"
        log(f"closing {symbol} qty={fmt_qty(abs(qty))} ({reason})")
        body = self.client.place_order(symbol, side, abs(qty))
        if body is not None and qty > 0 and price:
            self.record_sell(symbol, qty, price, pos.get("avg_price"))
        elif body is not None:
            self.state.data.get("book", {}).pop(symbol, None)
            self.state.save()
        return body is not None

    def close_all(self, positions, prices, reason):
        for symbol, pos in list(positions.items()):
            try:
                self.close_position(symbol, pos, prices.get(symbol), reason)
            except Exception as exc:
                log(f"close {symbol} error: {type(exc).__name__}: {exc}")

    def stop(self, reason):
        self.state.data["stopped"] = True
        self.state.data["stop_reason"] = reason
        self.state.save()
        log(f"stopping: {reason}")

    # -- one iteration -----------------------------------------------
    def iterate(self):
        if self.state.data.get("stopped"):
            log(f"already stopped ({self.state.data.get('stop_reason')})")
            return False

        now = datetime.now(timezone.utc)
        prices, signals = {}, {}
        for symbol in SYMBOLS:
            try:
                price = fetch_price(self.client, symbol)
                closes = fetch_candles(self.client, symbol)
            except Exception as exc:
                log(f"feed {symbol} failed: {type(exc).__name__}: {exc}")
                continue
            if price is None and closes:
                price = closes[-1]
            if price is None or len(closes) < 30:
                log(f"feed {symbol} insufficient data, skipping")
                continue
            prices[symbol] = price
            ema9, ema21 = ema(closes, 9), ema(closes, 21)
            momentum = (closes[-1] / closes[-13] - 1.0
                        if len(closes) > 13 else 0.0)
            signals[symbol] = {
                "ema9": ema9, "ema21": ema21, "momentum": momentum,
                "strong": bool(ema9 and ema21 and ema9 > ema21
                               and price > ema21 and momentum > 0),
                "trend_up": bool(ema9 and ema21 and ema9 > ema21),
            }
            log(f"{symbol} price={price:.2f} ema9={ema9:.2f} "
                f"ema21={ema21:.2f} mom1h={momentum * 100:+.3f}% "
                f"strong={signals[symbol]['strong']}")

        positions = self.positions()
        realized = self.realized()
        fills = int(self.state.data.get("fills", 0))
        log(f"positions={ {s: round(p['qty'], 8) for s, p in positions.items()} } "
            f"realized={realized:+.2f} fills={fills}")

        if any(s.get("strong") for s in signals.values()):
            self.state.data["last_strong_ts"] = time.time()
            self.state.save()

        # Hard brakes first.
        if now >= self.deadline - FLAT_BEFORE_DEADLINE:
            self.close_all(positions, prices, "deadline flat")
            self.stop("20 minutes before deadline")
            return False
        if realized <= DAILY_LOSS_LIMIT:
            self.close_all(positions, prices, "daily loss limit")
            self.stop(f"realized {realized:+.2f} <= {DAILY_LOSS_LIMIT}")
            return False
        if realized >= PROFIT_LOCK and fills >= PROFIT_LOCK_MIN_FILLS:
            self.close_all(positions, prices, "profit lock")
            self.stop(f"realized {realized:+.2f} with {fills} fills")
            return False

        # Take-profit / stop-loss on open longs.
        for symbol, pos in list(positions.items()):
            price, avg = prices.get(symbol), pos.get("avg_price")
            if pos["qty"] <= 0 or not price or not avg:
                continue
            move = price / avg - 1.0
            if move >= TAKE_PROFIT:
                self.close_position(symbol, pos, price,
                                    f"take-profit {move * 100:+.3f}%")
                positions.pop(symbol, None)
            elif move <= STOP_LOSS:
                self.close_position(symbol, pos, price,
                                    f"stop-loss {move * 100:+.3f}%")
                positions.pop(symbol, None)

        exposure = sum(abs(p["qty"]) * prices.get(s, p.get("avg_price") or 0)
                       for s, p in positions.items())
        now_ts = time.time()

        # Staged entries on strong signals.
        for symbol in SYMBOLS:
            signal = signals.get(symbol)
            if not signal or not signal["strong"]:
                continue
            price = prices[symbol]
            held = positions.get(symbol, {"qty": 0.0, "avg_price": None})
            held_notional = abs(held["qty"]) * price
            if held_notional >= MAX_PER_ASSET or exposure >= MAX_TOTAL:
                continue
            last_buy = as_float(
                self.state.data.get("last_buy_ts", {}).get(symbol), 0.0)
            if held["qty"] > 0 and now_ts - last_buy < TRANCHE_COOLDOWN:
                continue  # stage tranches, do not chase every minute
            if (held["qty"] > 0 and held.get("avg_price")
                    and price > held["avg_price"] * 1.0015):
                continue  # already ran; wait for a calmer add
            notional = min(TRANCHE, MAX_PER_ASSET - held_notional,
                           MAX_TOTAL - exposure)
            if notional < 100:
                continue
            qty = notional / price
            log(f"entry {symbol} notional={notional:.0f} qty={fmt_qty(qty)}")
            if self.client.place_order(symbol, "buy", qty) is not None:
                self.record_buy(symbol, qty, price)
                positions[symbol] = self.state.data["book"][symbol]
                exposure += notional

        # Micro-tranche fallback so a quiet race still generates fills.
        idle = now_ts - as_float(self.state.data.get("last_strong_ts"),
                                 now_ts)
        if (fills < MICRO_MIN_FILLS and idle >= MICRO_IDLE_SECONDS
                and exposure + MICRO_TRANCHE <= MAX_TOTAL):
            candidates = [s for s in SYMBOLS
                          if signals.get(s, {}).get("trend_up")
                          and s not in positions]
            if candidates:
                best = max(candidates,
                           key=lambda s: signals[s]["momentum"])
                price = prices[best]
                qty = MICRO_TRANCHE / price
                log(f"micro entry {best} notional={MICRO_TRANCHE:.0f} "
                    f"after {idle / 60:.0f}m without a strong signal")
                if self.client.place_order(best, "buy", qty) is not None:
                    self.record_buy(best, qty, price)
                self.state.data["last_strong_ts"] = now_ts
                self.state.save()
        return True


def main(argv):
    api_key = os.environ.get("CT_API_KEY", "").strip()
    commit8 = os.environ.get("COMMIT8", "").strip().lower()
    if not api_key:
        print("CT_API_KEY is required", file=sys.stderr)
        return 2
    if len(commit8) != 8 or any(c not in "0123456789abcdef"
                                for c in commit8):
        print("COMMIT8 must be the first 8 hex chars of the commit",
              file=sys.stderr)
        return 2
    state = State(os.environ.get("STATE_PATH", "/tmp/meridian-state.json"))
    deadline = parse_deadline(os.environ.get("DEADLINE_UTC"))
    bot = Bot(Client(api_key, commit8, state), state, deadline)
    once = "--once" in argv
    log(f"meridian-calm-momentum starting commit8={commit8} "
        f"deadline={deadline.isoformat()} once={once}")
    while True:
        try:
            keep_going = bot.iterate()
        except Exception as exc:  # one bad iteration must not kill the bot
            log(f"iteration error: {type(exc).__name__}: {exc}")
            keep_going = not state.data.get("stopped")
        if once or not keep_going:
            return 0
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
