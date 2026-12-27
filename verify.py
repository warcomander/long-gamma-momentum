"""Offline verification: strategy units, bind schema, sandbox determinism."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bind as bind_mod
import bot

FAILS = []


def check(name: str, cond: bool) -> None:
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAILS.append(name)


# Direction hysteresis
check("mom up -> calls", bot.choose_direction(0.01, 0) == 1)
check("mom down -> puts", bot.choose_direction(-0.01, 0) == -1)
check("band keeps calls", bot.choose_direction(0.001, 1) == 1)
check("band keeps puts", bot.choose_direction(-0.001, -1) == -1)
check("band flat uses sign", bot.choose_direction(-0.001, 0) == -1)

# Press / protect ladder
check("base scale", bot.scale_for(0, 0.0) == 1.0)
check("protect ahead", bot.scale_for(2, 0.06) == 0.55)
check("protect far ahead", bot.scale_for(3, 0.10) == 0.35)
check("press behind late", bot.scale_for(3, -0.01) == 1.35)
check("no press early behind", bot.scale_for(0, -0.01) == 1.0)

# Day discipline
check("tp lock", bot.day_action(0.07, 0.07) == "tp_lock")
check("day stop", bot.day_action(-0.018, 0.0) == "day_stop")
check("trail guard", bot.day_action(0.013, 0.026) == "trail_guard")
check("mid day no action", bot.day_action(0.005, 0.010) is None)
check("small peak no trail", bot.day_action(0.0, 0.011) is None)

# Sizing caps: every tranche far under the 25%-of-equity order cap,
# planned first-day fills >= 10 (crypto 5 + US 4 entry + 2 exit).
check("crypto tranche cap",
      all(a / bot.CRYPTO_TRANCHES[b] <= 0.25 for b, a in bot.CRYPTO_ALLOC.items()))
check("us tranche cap", all(a / 2 <= 0.25 for a in bot.US_ALLOC.values()))
check("premium at risk bounded",
      sum(bot.CRYPTO_ALLOC.values()) + sum(bot.US_ALLOC.values()) <= 0.20)
check("fills plan >=10",
      sum(bot.CRYPTO_TRANCHES.values()) + 2 * len(bot.US_ALLOC) + len(bot.US_ALLOC) >= 10)

# OCC symbol + Black-Scholes sizing estimate sanity
check("occ call", bot.occ_symbol("SPY", "270115", True, 740) == "SPY270115C00740000")
check("occ put", bot.occ_symbol("QQQ", "270115", False, 681) == "QQQ270115P00681000")
check("occ regex", bool(bot.OCC_RE.fullmatch("SPY270115C00740000")))
check("crypto not occ", not bot.OCC_RE.fullmatch("BTC_USDC-8JAN27-50000-C"))
atm = bot.bs_premium(740, 740, 19 / 365, 0.16, True)
check("bs atm premium sane", 8.0 < atm < 13.0)
check("bs put-call parity",
      abs(bot.bs_premium(740, 740, 19 / 365, 0.16, False) - atm) < 0.01)
check("floor step", bot.floor_step(0.237, 0.01) == 0.23
      and bot.floor_step(1.25, 0.1) == 1.2)
check("fmt qty", bot.fmt_qty(0.23) == "0.23" and bot.fmt_qty(12.0) == "12")

# Bind nonce shape + determinism
nonce = bind_mod.bind_nonce("predicted-options-all-week-01", "acct", "agt_x")
check("nonce shape", bool(re.fullmatch(r"mf1:[a-z2-7]{40}", nonce)))
check("nonce deterministic",
      nonce == bind_mod.bind_nonce("predicted-options-all-week-01", "acct", "agt_x"))

# PREDICTED.json schema
root = Path(__file__).resolve().parent
doc = json.loads((root / "PREDICTED.json").read_text())
check("predicted handle", bool(doc.get("handle")) and "<" not in doc["handle"])
check("predicted nonce",
      bool(re.fullmatch(r"mf1:[a-z2-7]{40}", doc["order"]["client_order_id"])))
check("predicted receipt signature", bool(doc["receipt"].get("signature")))
check("predicted size cap", (root / "PREDICTED.json").stat().st_size <= 16384)
check("bind order never fills", doc["order"]["symbol"] == "BTC-USD"
      and doc["order"]["limit_price"] == "1"
      and str(doc["order"].get("filled_qty")) in ("0", "0.0"))

# Sandbox entrypoint: two runs byte-identical (grader condition)
with tempfile.TemporaryDirectory() as tmp:
    outs = []
    for i in range(2):
        out_dir = Path(tmp) / f"out{i}"
        env = {**os.environ, "MAKEFUN_BOT_DIR": str(root),
               "MAKEFUN_OUTPUT_DIR": str(out_dir)}
        proc = subprocess.run([sys.executable, "-P", "-s", str(root / "main.py")],
                              env=env, capture_output=True, text=True, timeout=30)
        check(f"sandbox run {i} exit 0", proc.returncode == 0)
        outs.append((out_dir / "PREDICTED.json").read_bytes())
    check("sandbox byte-identical",
          outs[0] == outs[1] == (root / "PREDICTED.json").read_bytes())

print("FAILS:", FAILS if FAILS else "none")
raise SystemExit(1 if FAILS else 0)
