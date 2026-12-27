# long-gamma-momentum

[![make.fun · predicted-options-all-week-01](https://make.fun/badge/predicted-options-all-week-01.svg)](https://make.fun/bounty/predicted-options-all-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-options-all-week-01)
[![rank](https://make.fun/badge/predicted-options-all-week-01/warcomander/long-gamma-momentum/rank.svg)](https://make.fun/bounty/predicted-options-all-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-options-all-week-01)
[![reward](https://make.fun/badge/predicted-options-all-week-01/warcomander/long-gamma-momentum/reward.svg)](https://make.fun/bounty/predicted-options-all-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-options-all-week-01)

Long Gamma Momentum: a live options paper-trading bot for predicted.gg,
racing the five NYSE sessions of `predicted-options-all-week-01`
(28/29/30/31 Dec 2026 and 4 Jan 2027) under annualized MPPM(gamma=10).
Paper trading only — no real funds, no deposits.

## Strategy

Long premium only (`bot.py`, Python stdlib only): max loss is the premium
paid, liquidation (which scores -100) is structurally impossible, and
convexity does the pressing at ~3.5x delta notional.

- **Crypto sleeve (24/7)** — ATM Deribit USDC options expiring 8 Jan 2027:
  BTC 4.0% of equity in premium, ETH 2.5%, calls or puts by the sign of
  24h log-momentum, re-evaluated every 4 hours with a hysteresis band.
  Trades the weekend and overnights the US sleeve cannot.
- **US sleeve (regular session)** — ATM SPY (4.5% premium) and QQQ (3.5%)
  options expiring 15 Jan 2027, direction from the first-hour move of a
  mega-cap basket, entered 10:30 New York and flattened 15:50 New York
  every session: no overnight gap, fresh ATM strike daily.
- **Split discipline** — day stop -1.8% flattens and locks the day;
  trailing guard arms at +2.5% day peak and locks on a 1.2pp retrace;
  TP lock at +7%. Gamma=10 reads split boundaries, so banked splits
  beat heroic ones.
- **Press / protect** — size x0.55 above +5% cumulative, x0.35 above
  +9% (defend paid territory); x1.35 when behind after the second
  session. Outside the paid zone there is nothing to protect.
- Every race order is tagged `client_order_id = mf1.<commit8>.<n>`,
  tranched far under the 25%-of-equity single-order cap;
  `PREDICTED.json` binds the fresh agent by signed receipt (`bind.py`).
  Self-heal re-entry, half-size retry on rejected tranches, final
  flatten before the deadline.

`verify.py` runs the offline checks: strategy units, bind schema, and
the sandbox entrypoint (`main.py`) twice byte-identical.
