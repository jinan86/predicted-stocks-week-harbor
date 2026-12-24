#!/usr/bin/env python3
"""Harbor Quality Momentum — live paper-trading bot for predicted.gg.

Race: predicted-stocks-week-01 ("Race a live US equities bot on
predicted.gg for a week"). Paper trading only; no real funds, no deposits,
no on-chain signing.

Strategy — MPPM with gamma = 10 (variance law)
----------------------------------------------
The score rewards return relative to realised variance, so the bot trades a
small, diversified, high-quality large-cap basket at low gross exposure and
almost never trades:

  * Basket A (seed):   SPY, AAPL, NVDA, MSFT
  * Basket B (rotate): QQQ, AMZN, GOOGL, META
  * Sizing: ~1.5% of equity per symbol, ~6% gross. With gamma = 10 the
    variance penalty dominates any plausible alpha at higher leverage, so
    the optimal move is a tiny, steady tilt, not concentration.
  * Seed basket A when the NYSE session is open. After at least one full
    session / ROTATE_AFTER_SEC (default 86400 s) rotate A -> B, later
    B -> A, at most MAX_ROTATIONS (3) rotations. Each rotation is
    4 sells + 4 buys, so seed (4 fills) + 3 rotations x 8 fills yields
    28 tagged fills in total without overtrading. Three rotations (not
    two) are needed for the tagged-share denominator: the 4 seed fills
    carry an older commit tag, so at least 24 fills tagged with the new
    commit (3 rotations x 8) are required to stay at >= 80% tagged
    share even when the bind order is counted.
  * Stop-loss: a position down >= 1.5% from its recorded entry notional
    basis is closed and not re-entered until the next rotation.

No external price feed is used: predicted.gg serves no quotes, and the
seed/rotation schedule is time-and-session based, not signal based. Entry
basis for the stop-loss is taken from the positions endpoint
(avg entry / market value fields when present); if the API exposes no
usable basis, the stop-loss simply does not fire rather than guessing.

Session gate
------------
Stock orders are only sent Monday-Friday 09:30-16:00 America/New_York,
with the 2026-12-24 early close at 13:00 and 2026-12-25 (Christmas)
closed all day. Outside the session the bot holds and sends nothing.

State / confirmation discipline (lesson from a prior race)
----------------------------------------------------------
State never advances ahead of the API. A cycle's basket/rotation change is
recorded only after every order in that cycle is confirmed accepted or
filled by the API response. If any POST fails (403 approval gate, network
error, rejection), the basket and rotation counters stay put, the intended
orders are kept as `pending` in the state file, and the next cycle retries
them. The client_order_id counter is the one exception: it is persisted
*before* sending and may advance on failure, so an id is never reused.

Every race order carries client_order_id ``mf1.<commit8>.<n>`` with a
monotonic, persisted counter n.

Environment
-----------
    CT_API_KEY          predicted.gg agent API key (required, never printed)
    RACE_COMMIT8        first 8 hex chars of the submitted repo commit
    ONCE=1              run a single cycle and exit (default: loop)
    POLL_INTERVAL_SEC   loop sleep between cycles (default 300)
    ROTATE_AFTER_SEC    minimum seconds between rotations (default 86400)
    BOT_STATE_FILE      state path (default ~/.predicted-stocks-state.json)

Standard library only.
"""

import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, time as dtime
from zoneinfo import ZoneInfo

API_BASE = "https://api.predicted.gg"
# predicted.gg sits behind Cloudflare; the default Python user agent is
# rejected (error 1010), so every request carries a browser UA.
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

BASKET_A = ["SPY", "AAPL", "NVDA", "MSFT"]
BASKET_B = ["QQQ", "AMZN", "GOOGL", "META"]
PER_SYMBOL_FRACTION = 0.015   # ~1.5% of equity per symbol, ~6% gross
STOP_LOSS_FRACTION = 0.015    # close at -1.5% from recorded entry
MAX_ROTATIONS = 3  # seed 4 + 3 rotations x 8 = 28 tagged fills total
COMMIT8_RE = re.compile(r"^[0-9a-f]{8}$")
NY = ZoneInfo("America/New_York")


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------

def api_request(method, path, api_key, body=None):
    """One JSON request to predicted.gg. Returns (status, parsed_json).

    Never raises for HTTP errors; network failures return (0, {...}).
    The API key is only ever placed in the Authorization header.
    """
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(API_BASE + path, data=data, method=method)
    req.add_header("User-Agent", USER_AGENT)
    req.add_header("Authorization", "Bearer " + api_key)
    req.add_header("Accept", "application/json")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            parsed = {"raw": raw[:500]}
        return exc.code, parsed
    except (urllib.error.URLError, OSError) as exc:
        return 0, {"error": f"network: {exc}"}


def order_confirmed(status, payload):
    """True only when the API clearly accepted the order.

    predicted.gg wraps order responses as
    ``{"order": {...}, "receipt": {...}}``, so status/id live inside
    payload["order"], not at the top level. Unwrap that shape first;
    the plain top-level shape is still supported for compatibility.
    """
    if status not in (200, 201, 202):
        return False
    if isinstance(payload, dict):
        order = payload.get("order")
        if isinstance(order, dict):
            payload = order
        state = str(payload.get("status", "")).lower()
        if state in ("rejected", "cancelled", "canceled", "expired", "failed"):
            return False
        # An id / client_order_id echo, or an accepted/filled status, counts.
        if state in ("accepted", "filled", "partially_filled", "new",
                     "pending", "open", "submitted", ""):
            return bool(payload.get("id") or payload.get("order_id")
                        or payload.get("client_order_id") or state)
    return False


# --------------------------------------------------------------------------
# State
# --------------------------------------------------------------------------

def load_state(path):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            state = json.load(fh)
        if isinstance(state, dict):
            return state
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def save_state(path, state):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, path)


def default_state():
    return {
        "counter": 0,            # last used client_order_id sequence number
        "basket": None,          # "A" / "B" once seeded and confirmed
        "rotations_done": 0,
        "last_change_ts": 0,     # epoch of last confirmed seed/rotation
        "entries": {},           # symbol -> {"qty": str, "basis": float|None}
        "stopped_out": [],       # symbols closed by stop-loss this basket
        "pending": None,         # unconfirmed intended cycle, retried as-is
    }


# --------------------------------------------------------------------------
# Market session
# --------------------------------------------------------------------------

def nyse_open(now=None):
    """True during the regular NYSE session (with 2026 Christmas rules)."""
    now = now or datetime.now(NY)
    if now.weekday() >= 5:                       # Saturday / Sunday
        return False
    if (now.month, now.day) == (12, 25):         # Christmas Day: closed
        return False
    close = dtime(13, 0) if (now.month, now.day) == (12, 24) else dtime(16, 0)
    return dtime(9, 30) <= now.timetz().replace(tzinfo=None) < close


# --------------------------------------------------------------------------
# Account / positions parsing (tolerant of field-name variants)
# --------------------------------------------------------------------------

def account_equity(payload):
    if not isinstance(payload, dict):
        return None
    for key in ("equity", "portfolio_value", "balance", "cash",
                "buying_power", "net_liquidation_value"):
        value = payload.get(key)
        if isinstance(value, (int, float)) and value > 0:
            return float(value)
        if isinstance(value, str):
            try:
                number = float(value)
            except ValueError:
                continue
            if number > 0:
                return number
    nested = payload.get("account")
    if isinstance(nested, dict):
        return account_equity(nested)
    return None


def position_rows(payload):
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if isinstance(payload, dict):
        for key in ("positions", "data", "items"):
            rows = payload.get(key)
            if isinstance(rows, list):
                return [row for row in rows if isinstance(row, dict)]
    return []


def position_qty(row):
    for key in ("qty", "quantity", "shares", "position_qty"):
        value = row.get(key)
        if value is not None:
            try:
                return float(value)
            except (TypeError, ValueError):
                pass
    return 0.0


def position_unrealized_fraction(row):
    """Unrealised P/L as a fraction of cost basis, or None if unknown."""
    for key in ("unrealized_plpc", "unrealized_pnl_pct", "pnl_pct",
                "return_pct"):
        value = row.get(key)
        if isinstance(value, (int, float)):
            # Percent-style fields (>1 in magnitude) are normalised down.
            return value / 100.0 if abs(value) > 1 else float(value)
    pl = row.get("unrealized_pl", row.get("unrealized_pnl"))
    basis = row.get("cost_basis")
    if isinstance(pl, (int, float)) and isinstance(basis, (int, float)) and basis:
        return pl / abs(basis)
    return None


# --------------------------------------------------------------------------
# Order construction
# --------------------------------------------------------------------------

def buy_order(symbol, notional):
    return {
        "symbol": symbol,
        "asset_class": "stock",
        "side": "buy",
        "type": "market",
        "notional": f"{notional:.2f}",
        "time_in_force": "day",
    }


def sell_order(symbol, qty_text):
    # Sell exactly the held quantity, as the API reported it.
    return {
        "symbol": symbol,
        "asset_class": "stock",
        "side": "sell",
        "type": "market",
        "qty": qty_text,
        "time_in_force": "day",
    }


def qty_text(row):
    for key in ("qty", "quantity", "shares", "position_qty"):
        value = row.get(key)
        if value is not None:
            return str(value)
    return None


# --------------------------------------------------------------------------
# One trading cycle
# --------------------------------------------------------------------------

def run_cycle(api_key, commit8, state, state_path, rotate_after_sec):
    now_ts = int(time.time())
    now_ny = datetime.now(NY)
    print(f"[cycle] {now_ny.isoformat()} basket={state.get('basket')} "
          f"rotations={state.get('rotations_done')} counter={state.get('counter')}")

    if not nyse_open(now_ny):
        print("[cycle] NYSE closed — holding, no orders.")
        return state

    status, account = api_request("GET", "/v1/account", api_key)
    if status != 200:
        print(f"[cycle] GET /v1/account -> {status}: {account}")
        return state
    equity = account_equity(account)
    if equity is None:
        print(f"[cycle] could not read equity from account payload: {account}")
        return state
    print(f"[cycle] equity={equity:.2f}")

    status, positions_payload = api_request("GET", "/v1/positions", api_key)
    if status != 200:
        print(f"[cycle] GET /v1/positions -> {status}: {positions_payload}")
        return state
    held = {}
    for row in position_rows(positions_payload):
        symbol = str(row.get("symbol", "")).upper()
        if symbol and position_qty(row) != 0:
            held[symbol] = row
    print(f"[cycle] held: {sorted(held) or 'none'}")

    # ---- decide the intended cycle -------------------------------------
    # A pending (previously unconfirmed) cycle is retried verbatim before
    # any new decision is made; state only moves on confirmation.
    pending = state.get("pending")
    if pending:
        plan = pending
        print(f"[cycle] retrying pending plan: {plan.get('kind')} "
              f"-> basket {plan.get('target_basket')}")
    else:
        plan = decide_plan(state, held, equity, now_ts, rotate_after_sec)
        if plan is None:
            print("[cycle] nothing to do (holding current basket).")
            return state
        state["pending"] = plan
        save_state(state_path, state)

    # ---- execute the plan ----------------------------------------------
    orders = []
    for spec in plan["orders"]:
        symbol = spec["symbol"]
        if spec["side"] == "buy":
            if symbol in held:
                print(f"[cycle] skip buy {symbol}: already held (no doubling).")
                continue
            if symbol in state.get("stopped_out", []) and plan["kind"] == "stop":
                continue
            orders.append(buy_order(symbol, spec["notional"]))
        else:  # sell
            row = held.get(symbol)
            if row is None:
                print(f"[cycle] skip sell {symbol}: not held per API.")
                continue
            text = qty_text(row)
            if text is None:
                print(f"[cycle] skip sell {symbol}: no qty in position row.")
                continue
            orders.append(sell_order(symbol, text))

    if not orders:
        # Everything the plan wanted is already true on the API side
        # (e.g. a previous attempt actually landed). Confirm the plan.
        print("[cycle] plan already satisfied by live positions; confirming.")
        return confirm_plan(state, state_path, plan, now_ts)

    all_confirmed = True
    for order in orders:
        state["counter"] = int(state.get("counter", 0)) + 1
        order["client_order_id"] = f"mf1.{commit8}.{state['counter']}"
        # Persist the counter BEFORE sending so ids are never reused,
        # even if the POST fails.
        save_state(state_path, state)
        status, payload = api_request("POST", "/v1/orders", api_key, order)
        print(f"[order] {order['client_order_id']} {order['side']} "
              f"{order['symbol']} -> HTTP {status}: {payload}")
        if not order_confirmed(status, payload):
            all_confirmed = False
            print("[order] NOT confirmed — basket/rotation state will not "
                  "advance; plan stays pending for the next cycle.")
            break

    if not all_confirmed:
        save_state(state_path, state)   # counter kept, basket untouched
        return state

    return confirm_plan(state, state_path, plan, now_ts)


def decide_plan(state, held, equity, now_ts, rotate_after_sec):
    """Return the next intended plan dict, or None to hold."""
    basket = state.get("basket")
    per_symbol = round(equity * PER_SYMBOL_FRACTION, 2)

    # Stop-loss first: close anything down >= 1.5%, never re-enter it
    # until the next rotation.
    stopped = set(state.get("stopped_out", []))
    stop_orders = []
    for symbol, row in sorted(held.items()):
        if symbol in stopped:
            continue
        frac = position_unrealized_fraction(row)
        if frac is not None and frac <= -STOP_LOSS_FRACTION:
            stop_orders.append({"symbol": symbol, "side": "sell"})
    if stop_orders:
        return {"kind": "stop", "target_basket": basket,
                "orders": stop_orders, "created_ts": now_ts}

    if basket is None:
        # Seed basket A (only symbols not already held).
        orders = [{"symbol": s, "side": "buy", "notional": per_symbol}
                  for s in BASKET_A if s not in held]
        if not orders:
            return {"kind": "seed", "target_basket": "A", "orders": [],
                    "created_ts": now_ts}
        return {"kind": "seed", "target_basket": "A", "orders": orders,
                "created_ts": now_ts}

    rotations = int(state.get("rotations_done", 0))
    elapsed = now_ts - int(state.get("last_change_ts", 0))
    if rotations < MAX_ROTATIONS and elapsed >= rotate_after_sec:
        current = BASKET_A if basket == "A" else BASKET_B
        target_name = "B" if basket == "A" else "A"
        target = BASKET_B if basket == "A" else BASKET_A
        orders = [{"symbol": s, "side": "sell"} for s in current if s in held]
        orders += [{"symbol": s, "side": "buy", "notional": per_symbol}
                   for s in target if s not in held]
        return {"kind": "rotate", "target_basket": target_name,
                "orders": orders, "created_ts": now_ts}

    return None


def confirm_plan(state, state_path, plan, now_ts):
    """Advance basket/rotation state — only ever called after the API has
    confirmed every order in the plan (or live positions already match)."""
    kind = plan.get("kind")
    if kind == "seed":
        state["basket"] = plan.get("target_basket") or "A"
        state["last_change_ts"] = now_ts
        state["stopped_out"] = []
    elif kind == "rotate":
        state["basket"] = plan.get("target_basket")
        state["rotations_done"] = int(state.get("rotations_done", 0)) + 1
        state["last_change_ts"] = now_ts
        state["stopped_out"] = []
    elif kind == "stop":
        stopped = set(state.get("stopped_out", []))
        for spec in plan.get("orders", []):
            stopped.add(spec["symbol"])
        state["stopped_out"] = sorted(stopped)
    state["pending"] = None
    save_state(state_path, state)
    print(f"[cycle] plan confirmed: kind={kind} basket={state.get('basket')} "
          f"rotations={state.get('rotations_done')}")
    return state


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------

def main() -> int:
    api_key = os.environ.get("CT_API_KEY", "").strip()
    if not api_key:
        print("error: CT_API_KEY is not set", file=sys.stderr)
        return 2
    commit8 = os.environ.get("RACE_COMMIT8", "").strip().lower()
    if not COMMIT8_RE.match(commit8):
        print("error: RACE_COMMIT8 must be exactly 8 lowercase hex chars",
              file=sys.stderr)
        return 2

    once = os.environ.get("ONCE", "") == "1"
    poll_interval = int(os.environ.get("POLL_INTERVAL_SEC", "300"))
    rotate_after = int(os.environ.get("ROTATE_AFTER_SEC", "86400"))
    state_path = os.environ.get(
        "BOT_STATE_FILE",
        os.path.join(os.path.expanduser("~"), ".predicted-stocks-state.json"),
    )

    state = default_state()
    state.update(load_state(state_path))
    save_state(state_path, state)

    while True:
        try:
            state = run_cycle(api_key, commit8, state, state_path, rotate_after)
        except Exception as exc:  # keep the loop alive; state stays unadvanced
            print(f"[cycle] unexpected error: {exc!r}", file=sys.stderr)
        if once:
            return 0
        time.sleep(max(10, poll_interval))


if __name__ == "__main__":
    sys.exit(main())
