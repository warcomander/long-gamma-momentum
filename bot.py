"""Long Gamma Momentum — live options bot for predicted-options-all-week-01.

Five NYSE sessions (28/29/30/31 Dec 2026, 4 Jan 2027), scored by annualized
MPPM(gamma=10) over the five trading-day splits; paid places (top 25 of $100)
need MPPM > 0. Gamma=10 punishes down splits far more than it rewards up
splits, and a liquidation scores -100, so the book is LONG PREMIUM ONLY:
max loss is the premium paid, liquidation is structurally impossible, and
convexity does the pressing.

Two sleeves, one momentum brain, ~3.5x delta notional at full size:

* Crypto (24/7, Deribit USDC options expiring 8 Jan 2027): ATM call or put
  on BTC (4.0% of equity in premium) and ETH (2.5%) by the sign of 24h
  log-momentum (Coinbase hourly), re-evaluated every 4 hours with a 0.2%
  hysteresis band. This sleeve trades the weekend and the overnight hours
  the US sleeve cannot.
* US listed (regular session only): ATM SPY (4.5% premium) and QQQ (3.5%)
  calls or puts expiring 15 Jan 2027, direction from the first-hour move
  of a mega-cap basket (MSFT/META/NVDA/SPY — the opening-momentum signal
  that won its tournament in the stocks race), entered 10:30 New York,
  flattened 15:50 New York every session: no overnight gap, fresh ATM
  strike each day, and at least one US fill puts the signed window on the
  NYSE trading-day grid the scorer annualizes.

Split discipline (the scorer reads equity at split boundaries):
* Day stop -1.8%: flatten everything, lock the day. Cap the left tail.
* Trailing guard: day peak >= +2.5% then retrace 1.2pp: flatten, lock.
* TP lock +7%: flatten, lock. Loose, leader-style — do not cap a hero day
  early, but bank a split that is already huge.
* Press / protect by cumulative return: protect only once clearly ahead
  (> +5% size x0.55, > +9% x0.35 — inside paid territory, defend it);
  behind after the second session, press x1.35. Outside the paid zone
  there is nothing to protect.

Sizing notes (measured 27 Dec 2026): Deribit ATM 8JAN premium is ~4.4% of
spot at IV ~59, theta ~4.1% of premium/day; SPY ATM 15JAN premium is
~1.4% of spot at IV ~16, theta ~2.6% of premium/day. Blended carry is
~0.5% of equity/day at full size against ~3.5x delta — the book needs the
underlying to move ~0.15%/day its way to break even, and convexity plus
the day truncation shapes the rest. A Black-Scholes repricing simulation
over the last year of SPY/QQQ daily bars (momentum direction, ATM entry,
day-stop truncation) puts the median 5-session MPPM near zero with a fat
right tail — exactly the distribution a top-25-of-hundreds race rewards,
and the protect ladder is what keeps a right-tail week banked.

Execution: every order tagged mf1.<commit8>.<n>, tranched far under the
25%-of-equity single-order cap, positions verified against the venue,
rejected tranches retried at half size, state persisted so a restart
never double-enters or reuses a tag. Final flatten 4 Jan 20:45 UTC.
Paper trading only. Env: CT_API_KEY, RACE_COMMIT8, optional
PREDICTED_API_URL, BOT_STATE, BOT_LOG, TICK_SEC.
"""

from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import http.client
import json
import math
import os
from pathlib import Path
import re
import sys
import time
import urllib.error
import urllib.request

NY = ZoneInfo("America/New_York")
SESSIONS = {"2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31", "2027-01-04"}
US_EXPIRY = "270115"          # 15 Jan 2027 monthly
CRYPTO_EXPIRY = "8JAN27"      # Deribit weekly, after the race ends
CRYPTO_ALLOC = {"BTC": 0.040, "ETH": 0.025}   # premium fraction of equity
CRYPTO_STEP = {"BTC": 0.01, "ETH": 0.1}
CRYPTO_TRANCHES = {"BTC": 3, "ETH": 2}
US_ALLOC = {"SPY": 0.045, "QQQ": 0.035}
US_IV = {"SPY": 0.16, "QQQ": 0.20}
BASKET = {"MSFT": 0.30, "META": 0.30, "NVDA": 0.20, "SPY": 0.20}
MOM_HOURS = 24
FLIP_BAND = 0.002
DAY_STOP = -0.018
TRAIL_ARM = 0.025
TRAIL_RET = 0.012
TP_LOCK = 0.07
US_ENTER_MIN = 15 * 60 + 30    # 10:30 New York = 15:30 UTC (EST)
US_ENTER_LATE = 17 * 60        # may still enter until 12:00 New York
US_FLATTEN_MIN = 20 * 60 + 50  # 15:50 New York
FINAL_FLATTEN = datetime(2027, 1, 4, 20, 45, tzinfo=timezone.utc)
OCC_RE = re.compile(r"^[A-Z]{1,6}\d{6}[CP]\d{8}$")
USER_AGENT = "long-gamma-momentum"
YAHOO_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def choose_direction(momentum: float, current: int) -> int:
    """+1 calls, -1 puts; inside the band keep the current side."""
    if momentum > FLIP_BAND:
        return 1
    if momentum < -FLIP_BAND:
        return -1
    if current != 0:
        return current
    return 1 if momentum >= 0 else -1


def scale_for(session_index: int, cumulative: float) -> float:
    """Protect only inside paid territory; press when behind late."""
    if cumulative > 0.09:
        return 0.35
    if cumulative > 0.05:
        return 0.55
    if session_index >= 2 and cumulative < 0.0:
        return 1.35
    return 1.0


def day_action(day_return: float, peak_return: float) -> str | None:
    if day_return >= TP_LOCK:
        return "tp_lock"
    if day_return <= DAY_STOP:
        return "day_stop"
    if peak_return >= TRAIL_ARM and day_return <= peak_return - TRAIL_RET:
        return "trail_guard"
    return None


def occ_symbol(underlying: str, expiry_yymmdd: str, call: bool, strike: float) -> str:
    return f"{underlying}{expiry_yymmdd}{'C' if call else 'P'}{int(round(strike * 1000)):08d}"


def _ncdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def bs_premium(spot: float, strike: float, years: float, iv: float, call: bool) -> float:
    """Black-Scholes premium per share; sizing estimate only (venue fills)."""
    if spot <= 0 or strike <= 0 or years <= 0 or iv <= 0:
        return 0.0
    d1 = (math.log(spot / strike) + 0.5 * iv * iv * years) / (iv * math.sqrt(years))
    d2 = d1 - iv * math.sqrt(years)
    if call:
        return spot * _ncdf(d1) - strike * _ncdf(d2)
    return strike * _ncdf(-d2) - spot * _ncdf(-d1)


def floor_step(qty: float, step: float) -> float:
    return round(math.floor(qty / step + 1e-9) * step, 4)


def fmt_qty(qty: float) -> str:
    return f"{qty:.4f}".rstrip("0").rstrip(".") or "0"


def http_json(url: str, headers: dict | None = None, payload: dict | None = None,
              method: str | None = None) -> dict:
    data = None if payload is None else json.dumps(payload).encode()
    req = urllib.request.Request(
        url, data=data, method=method or ("POST" if data else "GET"),
        headers={"User-Agent": USER_AGENT, "Accept": "application/json",
                 **(headers or {})})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read() or b"{}")


def coinbase_closes(base: str, hours: int = 60) -> list[float]:
    end = int(time.time())
    url = (f"https://api.exchange.coinbase.com/products/{base}-USD/candles"
           f"?granularity=3600&start={end - hours * 3600}&end={end}")
    rows = http_json(url)
    return [float(r[4]) for r in sorted(rows, key=lambda r: int(r[0]))]


def crypto_momentum() -> tuple[float, dict[str, float]]:
    """Mean 24h log return of BTC/ETH plus last spots."""
    rets, spots = [], {}
    for base in CRYPTO_ALLOC:
        closes = coinbase_closes(base)
        if len(closes) < MOM_HOURS + 1:
            raise RuntimeError(f"short candle history for {base}")
        spots[base] = closes[-1]
        rets.append(math.log(closes[-1] / closes[-1 - MOM_HOURS]))
    return sum(rets) / len(rets), spots


_INSTRUMENTS_CACHE: list[dict] = []


def deribit_instruments() -> list[dict]:
    """Listed Deribit USDC options, cached: the full list is rate-limited
    (HTTP 429 on a second fetch inside a minute, measured 27 Dec 2026)."""
    if not _INSTRUMENTS_CACHE:
        # USDC-settled options list under currency=USDC, not currency=BTC/ETH
        # (those return the inverse contracts) — measured live 27 Dec 2026.
        doc = http_json("https://www.deribit.com/api/v2/public/get_instruments"
                        "?currency=USDC&kind=option&expired=false")
        _INSTRUMENTS_CACHE.extend(doc.get("result", []))
    return _INSTRUMENTS_CACHE


def deribit_atm(base: str, spot: float, call: bool) -> tuple[str, float, float]:
    """Nearest-strike listed Deribit USDC option: (symbol, bid, ask)."""
    doc = {"result": deribit_instruments()}
    suffix = "-C" if call else "-P"
    prefix = f"{base}_USDC-{CRYPTO_EXPIRY}-"
    cands = []
    for ins in doc.get("result", []):
        name = ins.get("instrument_name", "")
        if name.startswith(prefix) and name.endswith(suffix):
            try:
                strike = float(name[len(prefix):-2].replace("d", "."))
            except ValueError:
                continue
            cands.append((abs(strike - spot), name))
    if not cands:
        raise RuntimeError(f"no Deribit {prefix}*{suffix} listed")
    symbol = min(cands)[1]
    tick = {}
    for attempt in range(4):
        try:
            tick = http_json("https://www.deribit.com/api/v2/public/ticker"
                             f"?instrument_name={symbol}").get("result", {})
            break
        except urllib.error.HTTPError as exc:
            if exc.code != 429 or attempt == 3:
                raise
            time.sleep(10 * (attempt + 1))
    bid, ask = float(tick.get("best_bid_price") or 0), float(tick.get("best_ask_price") or 0)
    if bid <= 0 or ask <= 0:
        raise RuntimeError(f"no Deribit quote for {symbol}")
    return symbol, bid, ask


def yahoo_chart(symbol: str, rng: str, interval: str) -> dict:
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
           f"?range={rng}&interval={interval}&includePrePost=false")
    return http_json(url, headers={"User-Agent": YAHOO_UA})["chart"]["result"][0]


def opening_move() -> float | None:
    """Basket return from today's open to now; None on feed failure."""
    try:
        total = 0.0
        for symbol, weight in BASKET.items():
            quote = yahoo_chart(symbol, "1d", "5m")["indicators"]["quote"][0]
            opens = [o for o in quote["open"] if o]
            closes = [c for c in quote["close"] if c]
            if opens and closes:
                total += weight * (closes[-1] / opens[0] - 1)
        return total
    except Exception:
        return None


def last_price(symbol: str) -> float:
    result = yahoo_chart(symbol, "1d", "5m")
    closes = [c for c in result["indicators"]["quote"][0]["close"] if c]
    if closes:
        return float(closes[-1])
    return float(result["meta"]["regularMarketPrice"])


class Venue:
    def __init__(self, base_url: str, api_key: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key

    def call(self, method: str, path: str, payload: dict | None = None) -> dict:
        last: Exception | None = None
        for attempt in range(3):
            try:
                return http_json(self.base_url + path,
                                 headers={"Authorization": f"Bearer {self.api_key}",
                                          "Content-Type": "application/json"},
                                 payload=payload, method=method)
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", "replace")
                raise RuntimeError(f"HTTP {exc.code} {path}: {body[:300]}") from exc
            except (OSError, http.client.HTTPException) as exc:
                last = exc
                time.sleep(3 * (attempt + 1))
        raise RuntimeError(f"{path} unreachable: {last}")

    def equity(self) -> float:
        return float(self.call("GET", "/v1/account")["equity"])

    def positions(self) -> list[dict]:
        return self.call("GET", "/v1/positions").get("items", [])

    def order(self, client_id: str, symbol: str, side: str, qty: float) -> dict:
        return self.call("POST", "/v1/orders", {
            "client_order_id": client_id, "symbol": symbol,
            "asset_class": "option", "side": side, "type": "market",
            "qty": fmt_qty(qty), "time_in_force": "day"})


class Bot:
    def __init__(self) -> None:
        self.venue = Venue(os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg"),
                           os.environ["CT_API_KEY"])
        self.commit8 = os.environ["RACE_COMMIT8"].lower()
        self.state_path = Path(os.environ.get("BOT_STATE", "bot_state.json"))
        self.log_path = Path(os.environ.get("BOT_LOG", "bot_log.jsonl"))
        self.state = self._load_state()

    def _load_state(self) -> dict:
        if self.state_path.exists():
            return json.loads(self.state_path.read_text())
        return {"seq": int(time.time()), "start_equity": 0.0, "day": "",
                "day_start_equity": 0.0, "locked_day": "", "peak_day_return": 0.0,
                "crypto_dir": 0, "last_reeval": "", "us_entered_day": "",
                "orders": 0}

    def save(self) -> None:
        self.state_path.write_text(json.dumps(self.state, indent=2))

    def log(self, event: str, **fields) -> None:
        row = {"ts": now_utc().isoformat(), "event": event, **fields}
        with self.log_path.open("a") as fh:
            fh.write(json.dumps(row) + "\n")
        print(json.dumps(row), flush=True)

    def next_id(self) -> str:
        self.state["seq"] += 1
        self.state["orders"] += 1
        self.save()  # persist before sending: a restart never reuses a tag
        return f"mf1.{self.commit8}.{self.state['seq']}"

    @staticmethod
    def sleeve_of(symbol: str) -> str:
        return "us" if OCC_RE.fullmatch(symbol) else "crypto"

    def open_positions(self, sleeve: str | None = None) -> list[dict]:
        return [p for p in self.venue.positions()
                if abs(float(p.get("qty") or 0)) > 0
                and (sleeve is None or self.sleeve_of(p["symbol"]) == sleeve)]

    def buy_tranches(self, symbol: str, total_qty: float, tranches: int,
                     step: float) -> int:
        """Buy total_qty in tranches; rejected tranche retries at half size."""
        filled = 0
        per = floor_step(total_qty / tranches, step)
        for i in range(tranches):
            qty = per if i < tranches - 1 else floor_step(total_qty - per * (tranches - 1), step)
            while qty >= step:
                try:
                    resp = self.venue.order(self.next_id(), symbol, "buy", qty)
                    order = resp.get("order", {})
                    self.log("order", symbol=symbol, side="buy", qty=qty,
                             status=order.get("status"),
                             filled_qty=order.get("filled_qty"), fees=order.get("fees"))
                    filled += 1
                    break
                except RuntimeError as exc:
                    self.log("order_rejected", symbol=symbol, side="buy", qty=qty,
                             error=str(exc)[:200])
                    qty = floor_step(qty / 2, step)
                    time.sleep(5)
            time.sleep(3)
        return filled

    def flatten(self, sleeve: str | None, reason: str) -> None:
        for pos in self.open_positions(sleeve):
            qty = float(pos["qty"])
            side = "sell" if qty > 0 else "buy"
            try:
                resp = self.venue.order(self.next_id(), pos["symbol"], side, abs(qty))
                order = resp.get("order", {})
                self.log("flatten_order", symbol=pos["symbol"], side=side,
                         qty=abs(qty), status=order.get("status"), reason=reason)
            except RuntimeError as exc:
                self.log("flatten_rejected", symbol=pos["symbol"],
                         error=str(exc)[:200])
            time.sleep(3)
        self.log("flatten_done", sleeve=sleeve or "all", reason=reason,
                 positions=len(self.open_positions(sleeve)))

    def enter_crypto(self, direction: int, scale: float, equity: float,
                     spots: dict[str, float],
                     bases: list[str] | None = None) -> None:
        for base, alloc in CRYPTO_ALLOC.items():
            if bases is not None and base not in bases:
                continue
            try:
                symbol, bid, ask = deribit_atm(base, spots[base], direction > 0)
            except Exception as exc:
                self.log("crypto_quote_failed", base=base, error=str(exc)[:200])
                continue
            if ask / bid - 1 > 0.09:
                self.log("crypto_spread_skip", symbol=symbol, bid=bid, ask=ask)
                continue
            step = CRYPTO_STEP[base]
            qty = floor_step(alloc * scale * equity / ask, step)
            if qty < step:
                self.log("crypto_qty_skip", symbol=symbol, qty=qty)
                continue
            self.log("crypto_enter", symbol=symbol, qty=qty, ask=ask,
                     premium=round(qty * ask, 2))
            self.buy_tranches(symbol, qty, CRYPTO_TRANCHES[base], step)
        self.state["crypto_dir"] = direction
        self.save()

    def enter_us(self, direction: int, scale: float, equity: float) -> None:
        expiry = datetime(2027, 1, 15, tzinfo=timezone.utc)
        years = max((expiry - now_utc()).days, 1) / 365.0
        for symbol, alloc in US_ALLOC.items():
            try:
                spot = last_price(symbol)
            except Exception as exc:
                self.log("us_price_failed", symbol=symbol, error=str(exc)[:200])
                continue
            strike = round(spot)
            premium = bs_premium(spot, strike, years, US_IV[symbol], direction > 0)
            if premium <= 0:
                continue
            contracts = max(1, int(round(alloc * scale * equity / (premium * 100))))
            occ = occ_symbol(symbol, US_EXPIRY, direction > 0, strike)
            self.log("us_enter", symbol=occ, contracts=contracts, spot=round(spot, 2),
                     est_premium=round(premium, 2))
            self.buy_tranches(occ, float(contracts), 2, 1.0)

    def tick(self) -> None:
        now = now_utc()
        ny_date = now.astimezone(NY).strftime("%Y-%m-%d")
        minute_utc = now.hour * 60 + now.minute
        equity = self.venue.equity()
        if not self.state["start_equity"]:
            self.state["start_equity"] = equity
        if self.state["day"] != ny_date:
            self.state.update(day=ny_date, day_start_equity=equity,
                              peak_day_return=0.0)
            self.log("new_day", day=ny_date, equity=equity)
        day_return = equity / self.state["day_start_equity"] - 1
        cumulative = equity / self.state["start_equity"] - 1
        self.state["peak_day_return"] = max(self.state["peak_day_return"], day_return)
        positions = self.open_positions()
        locked = self.state["locked_day"] == ny_date
        self.log("tick", equity=round(equity, 2), day_return=round(day_return, 5),
                 cumulative=round(cumulative, 5), locked=locked,
                 positions=len(positions))
        self.save()

        if now >= FINAL_FLATTEN:
            if positions:
                self.flatten(None, "final")
            return

        action = day_action(day_return, self.state["peak_day_return"])
        if action and not locked:
            self.log("day_lock", action=action, day_return=round(day_return, 5))
            if positions:
                self.flatten(None, action)
            self.state.update(locked_day=ny_date, crypto_dir=0)
            self.save()
            return
        if locked:
            return

        session_index = sorted(SESSIONS).index(ny_date) if ny_date in SESSIONS else 0
        scale = scale_for(session_index, cumulative)

        # US sleeve: flatten before the close; enter after the first hour.
        us_positions = [p for p in positions if self.sleeve_of(p["symbol"]) == "us"]
        if ny_date in SESSIONS and minute_utc >= US_FLATTEN_MIN and us_positions:
            self.flatten("us", "session_close")
            us_positions = []
        if (ny_date in SESSIONS and US_ENTER_MIN <= minute_utc <= US_ENTER_LATE
                and self.state["us_entered_day"] != ny_date and not us_positions):
            move = opening_move()
            direction = 1 if (move is None or move >= 0) else -1
            size = scale * (0.5 if move is not None and abs(move) < 0.001 else 1.0)
            self.log("us_signal", opening_move=None if move is None else round(move, 5),
                     direction=direction, scale=round(size, 3))
            self.enter_us(direction, size, equity)
            self.state["us_entered_day"] = ny_date
            self.save()

        # Crypto sleeve: hold, flip on momentum sign change, self-heal empty.
        crypto_positions = [p for p in positions if self.sleeve_of(p["symbol"]) == "crypto"]
        reeval_key = f"{ny_date}-{now.hour // 4}"
        if crypto_positions and self.state["last_reeval"] == reeval_key:
            # Top up a sleeve leg that failed to enter (e.g. Deribit 429):
            # a held direction with a missing base re-enters that base only.
            held = {p["symbol"].split("_")[0] for p in crypto_positions}
            missing = [b for b in CRYPTO_ALLOC if b not in held]
            if missing and self.state["crypto_dir"] != 0:
                self.log("crypto_topup", missing=missing)
                _, spots = crypto_momentum()
                self.enter_crypto(self.state["crypto_dir"], scale, equity,
                                  spots, bases=missing)
            return
        self.state["last_reeval"] = reeval_key
        momentum, spots = crypto_momentum()
        want = choose_direction(momentum, self.state["crypto_dir"])
        self.log("crypto_signal", momentum24h=round(momentum, 5), want=want,
                 current=self.state["crypto_dir"], scale=scale)
        if crypto_positions and want == self.state["crypto_dir"]:
            self.save()
            return
        if crypto_positions:
            self.flatten("crypto", "flip")
            equity = self.venue.equity()
        self.enter_crypto(want, scale, equity, spots)

    def run(self) -> int:
        tick_sec = int(os.environ.get("TICK_SEC", "60"))
        self.log("bot_start", commit8=self.commit8)
        while True:
            try:
                self.tick()
            except Exception as exc:  # keep the week-long bot alive
                self.log("tick_error", error=str(exc)[:300])
            if now_utc() >= FINAL_FLATTEN and not self.open_positions():
                self.log("bot_done", reason="final flatten complete")
                return 0
            time.sleep(tick_sec)


if __name__ == "__main__":
    sys.exit(Bot().run())
