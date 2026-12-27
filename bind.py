"""Bind-by-receipt for predicted-options-all-week-01 (stdlib only).

Computes the deterministic mf1: nonce over slug + make.fun account id +
predicted.gg agent id, places one far-below-touch resting BTC-USD limit
buy (qty 0.0001, limit 1, gtc — never fills, never counted as a race
fill), and writes the signed receipt to PREDICTED.json at the repo root.

Env: CT_API_KEY, MAKEFUN_ACCOUNT_ID, PREDICTED_AGENT_ID,
PREDICTED_AGENT_HANDLE. Keys are never committed.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import time
import urllib.request

SLUG = "predicted-options-all-week-01"
USER_AGENT = "long-gamma-momentum"


def bind_nonce(slug: str, account_id: str, agent_id: str) -> str:
    preimage = f"makefun predicted bind v1\n{slug}\n{account_id}\n{agent_id}".encode()
    encoded = base64.b32encode(hashlib.sha256(preimage).digest()).decode().rstrip("=").lower()
    return f"mf1:{encoded[:40]}"


def main() -> int:
    nonce = bind_nonce(SLUG, os.environ["MAKEFUN_ACCOUNT_ID"],
                       os.environ["PREDICTED_AGENT_ID"])
    payload = {"client_order_id": nonce, "symbol": "BTC-USD",
               "asset_class": "crypto", "side": "buy", "type": "limit",
               "qty": "0.0001", "limit_price": "1", "time_in_force": "gtc"}
    accepted = None
    for attempt in range(4):
        req = urllib.request.Request(
            "https://api.predicted.gg/v1/orders",
            data=json.dumps(payload).encode(), method="POST",
            headers={"Authorization": f"Bearer {os.environ['CT_API_KEY']}",
                     "Content-Type": "application/json", "User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                accepted = json.loads(resp.read())
            break
        except OSError:
            if attempt == 3:
                raise
            time.sleep(3 * (attempt + 1))
    doc = {"handle": os.environ["PREDICTED_AGENT_HANDLE"],
           "order": accepted["order"], "receipt": accepted["receipt"]}
    out = Path(__file__).resolve().parent / "PREDICTED.json"
    out.write_text(json.dumps(doc, indent=2) + "\n")
    print(f"bound {doc['handle']} nonce={nonce} "
          f"order={accepted['receipt'].get('order_id')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
