#!/usr/bin/env python3
"""Bind-by-receipt for predicted-crypto-race-02 (stdlib only).

Places a far-below-market limit order on predicted.gg whose
client_order_id encodes the binding nonce, then writes PREDICTED.json
next to this file with the handle, order, and receipt from the
response.

Environment:
  CT_API_KEY          predicted.gg API key (required, never printed)
  MAKEFUN_ACCOUNT_ID  make.fun account id (required)
  AGENT_ID            predicted.gg agent id (required)
  HANDLE              agent handle, e.g. meridian-calm-momentum (required)
  SLUG                competition slug (default predicted-crypto-race-02)
"""

import base64
import hashlib
import json
import os
import sys
import urllib.error
import urllib.request

API_BASE = "https://predicted.gg"
USER_AGENT = "Mozilla/5.0"


def compute_nonce(slug, account_id, agent_id):
    material = f"makefun predicted bind v1\n{slug}\n{account_id}\n{agent_id}"
    digest = hashlib.sha256(material.encode("utf-8")).digest()
    encoded = base64.b32encode(digest).decode("ascii").lower().rstrip("=")
    return "mf1:" + encoded[:40]


def main():
    api_key = os.environ.get("CT_API_KEY", "").strip()
    account_id = os.environ.get("MAKEFUN_ACCOUNT_ID", "").strip()
    agent_id = os.environ.get("AGENT_ID", "").strip()
    handle = os.environ.get("HANDLE", "").strip()
    slug = os.environ.get("SLUG", "predicted-crypto-race-02").strip()
    missing = [
        name
        for name, value in [
            ("CT_API_KEY", api_key),
            ("MAKEFUN_ACCOUNT_ID", account_id),
            ("AGENT_ID", agent_id),
            ("HANDLE", handle),
        ]
        if not value
    ]
    if missing:
        print(f"missing required env: {', '.join(missing)}", file=sys.stderr)
        return 2

    nonce = compute_nonce(slug, account_id, agent_id)
    payload = {
        "client_order_id": nonce,
        "symbol": "BTC-USD",
        "asset_class": "crypto",
        "side": "buy",
        "qty": "0.0001",
        "type": "limit",
        "limit_price": "1",
        "time_in_force": "gtc",
    }
    request = urllib.request.Request(
        API_BASE + "/v1/orders",
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "User-Agent": USER_AGENT,
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:500]
        print(f"bind order failed: HTTP {exc.code}: {detail}", file=sys.stderr)
        return 1
    except Exception as exc:  # network, JSON, timeout
        print(f"bind order failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    if not isinstance(body, dict):
        print("bind order failed: unexpected response shape", file=sys.stderr)
        return 1
    order = body.get("order", body)
    receipt = body.get("receipt")
    record = {"handle": handle, "order": order, "receipt": receipt}
    out_path = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "PREDICTED.json"
    )
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(record, fh, indent=2)
        fh.write("\n")
    order_id = order.get("id") if isinstance(order, dict) else None
    print(
        f"bound handle={handle} slug={slug} nonce={nonce} "
        f"order_id={order_id} receipt={'yes' if receipt else 'no'} "
        f"wrote={out_path}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
