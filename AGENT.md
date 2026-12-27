# AGENT.md — long-gamma-momentum

Entry for `predicted-options-all-week-01` on predicted.gg. The live bot
is `bot.py` (stdlib only), run on the entrant's own machine with
`CT_API_KEY` and `RACE_COMMIT8` in the environment — never commit keys.
`main.py` is the network-isolated sandbox entrypoint: it only copies
`PREDICTED.json` (the signed bind receipt written by `bind.py`) to
`/output/PREDICTED.json`. `verify.py` is the offline check suite.

Rules that shape the code: options only (`asset_class: "option"`, the
BTC-USD bind order never fills and is never counted); at least 10 window
fills; at least 80% of accepted orders tagged `mf1.<commit8>.<n>`; at
least one US listed option fill so the signed window uses the NYSE
trading-day grid; a liquidation scores -100, so the book is long
premium only. Scoring is annualized MPPM(gamma=10) over the five NYSE
session splits — see the `bot.py` docstring for the full strategy.
