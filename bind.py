#!/usr/bin/env python3
"""Bind this repo's predicted.gg agent to the make.fun account.

Places one harmless, far-from-market limit order whose client_order_id is a
deterministic nonce derived from the make.fun account id and the predicted
agent id, then writes PREDICTED.json (handle, order, receipt) next to this
script. The order (0.0001 BTC at limit price 1, GTC) is a binding marker,
not a trade anyone expects to fill.

Environment:
    CT_API_KEY             predicted.gg agent API key (never printed)
    MAKEFUN_ACCOUNT_ID     make.fun account id
    PREDICTED_AGENT_ID     predicted.gg agent id
    PREDICTED_AGENT_HANDLE predicted.gg agent handle

Standard library only.
"""

import base64
import hashlib
import json
import os
import sys
import urllib.error
import urllib.request

API_BASE = "https://api.predicted.gg"
# predicted.gg sits behind Cloudflare; the default Python user agent is
# rejected (error 1010), so every request carries a browser UA.
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
COMPETITION_SLUG = "predicted-stocks-week-01"


def binding_nonce(account_id: str, agent_id: str) -> str:
    material = (
        "makefun predicted bind v1\n"
        + COMPETITION_SLUG + "\n"
        + account_id + "\n"
        + agent_id
    ).encode("utf-8")
    digest = hashlib.sha256(material).digest()
    # RFC 4648 base32, lowercase, padding stripped; first 40 chars.
    encoded = base64.b32encode(digest).decode("ascii").rstrip("=").lower()
    return "mf1:" + encoded[:40]


def main() -> int:
    api_key = os.environ.get("CT_API_KEY", "").strip()
    account_id = os.environ.get("MAKEFUN_ACCOUNT_ID", "").strip()
    agent_id = os.environ.get("PREDICTED_AGENT_ID", "").strip()
    handle = os.environ.get("PREDICTED_AGENT_HANDLE", "").strip()
    missing = [name for name, value in (
        ("CT_API_KEY", api_key),
        ("MAKEFUN_ACCOUNT_ID", account_id),
        ("PREDICTED_AGENT_ID", agent_id),
        ("PREDICTED_AGENT_HANDLE", handle),
    ) if not value]
    if missing:
        print("error: missing env: " + ", ".join(missing), file=sys.stderr)
        return 2

    nonce = binding_nonce(account_id, agent_id)
    order = {
        "client_order_id": nonce,
        "symbol": "BTC-USD",
        "asset_class": "crypto",
        "side": "buy",
        "type": "limit",
        "qty": "0.0001",
        "limit_price": "1",
        "time_in_force": "gtc",
    }

    req = urllib.request.Request(
        API_BASE + "/v1/orders",
        data=json.dumps(order).encode("utf-8"),
        method="POST",
    )
    req.add_header("User-Agent", USER_AGENT)
    req.add_header("Authorization", "Bearer " + api_key)
    req.add_header("Accept", "application/json")
    req.add_header("Content-Type", "application/json")

    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            status = resp.status
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        status = exc.code
        raw = exc.read().decode("utf-8", "replace")
        print(f"error: POST /v1/orders -> HTTP {status}: {raw[:500]}",
              file=sys.stderr)
        return 1
    except (urllib.error.URLError, OSError) as exc:
        print(f"error: POST /v1/orders failed: {exc}", file=sys.stderr)
        return 1

    try:
        receipt = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        receipt = {"raw": raw}

    # predicted.gg wraps the signed receipt one level deep
    # ({order, receipt:{version,...}}); make.fun entry_link expects
    # receipt.version at the top level of the receipt object.
    if isinstance(receipt, dict) and isinstance(receipt.get("receipt"), dict):
        receipt = receipt["receipt"]

    payload = {"handle": handle, "order": order, "receipt": receipt}
    out_path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "PREDICTED.json")
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, sort_keys=True)
        fh.write("\n")

    print(f"bound handle={handle} nonce={nonce} HTTP {status} -> {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
