"""Momentum trend bot for agent-fun/bars-replay/v1 (BTC race, 24h, 1-minute bars).

Strategy, written from scratch for this competition:

  * Trend filter: a slow exponential moving average (140 bars) against a
    faster one (35 bars) on the 1-minute closes of CBBTC.  An uptrend is a
    fresh fast-over-slow cross, confirmed by a positive 60-bar return.
  * Entry: on that confirmed cross, buy one third of equity.  Scale in up
    to two more rungs of one third each while the trend keeps confirming
    (price above the average entry cost and the 60-bar return still
    positive), so a false cross only risks a third of the capital.
  * Exits (sell the whole position): the fast EMA crosses back under the
    slow EMA, the close falls 200 bps under the highest close since entry
    (trailing stop), or the close reaches 400 bps above the average entry
    cost (take profit).
  * After an exit the bot waits 30 bars before it may enter again, and it
    never enters in the last 30 bars of the published 1,440-bar window.

The bot is causal and deterministic: it reads only the bars the harness
has sent it, never the clock, the environment or unseeded randomness, and
it holds no state between runs.  All money is integer quote units
(1 USDC = 1,000,000 units); EMAs are plain floats, computed the same way
in every execution.

Protocol: the vendored shim in vendor/ owns the wire (see
vendor/makefun_bars.py); this file only decides orders.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"

# --- strategy parameters (tuned on the published dev window; the plateau
#     around them is broad, not a knife-edge fit) ---
FAST_LEN = 35          # fast EMA length, bars
SLOW_LEN = 140         # slow EMA length, bars
MOM_WIN = 60           # momentum window, bars
MOM_THR_BPS = 20       # momentum needed to confirm an entry, bps
MAX_RUNGS = 3          # ladder rungs, each a third of equity
ADD_GAP_BPS = 20       # price above average cost before adding a rung, bps
TRAIL_BPS = 200        # trailing stop under the peak close since entry, bps
TAKE_PROFIT_BPS = 400  # take profit above the average entry cost, bps
COOLDOWN_BARS = 30     # bars to wait after an exit before re-entering
MIN_HISTORY = SLOW_LEN + 15   # bars of closes needed before trading
WINDOW_BARS = 1440     # published window length; no entries in the last 30
MAX_SLIPPAGE_BPS = 300
BPS = 10000


class TrendBot:
    """State for one run.  All fields are rebuilt from the wire each run."""

    def __init__(self, state):
        self.state = state
        sym = state.symbols[SYMBOL]
        self.qty_scale = sym["qty_scale"]
        self.price_scale = sym["price_scale"]
        self.quote_scale = state.hello["capital"]["quote_scale"]
        self.closes = []
        self.ema_fast = None
        self.ema_slow = None
        self.prev_fast = None
        self.prev_slow = None
        self.peak = 0          # highest close since entry
        self.cooldown = 0
        # Ladder rungs committed (a rung counts when its buy is sent, so
        # the next rung can follow on the next bar while the trend is
        # running; a rejected buy un-commits it again, see on_batch).
        self.rungs = 0

    def avg_cost_price(self):
        """Average entry price of the open position, in price units."""
        holding = self.state.positions.get(SYMBOL)
        if holding is None or holding.qty <= 0:
            return 0
        return holding.cost * 10 ** (self.qty_scale + self.price_scale) // (
            holding.qty * 10 ** self.quote_scale
        )

    def on_batch(self, state, batch):
        # Fold the fills this batch reports into the ladder count.
        for fill in batch.get("fills", []):
            if fill.get("symbol") != SYMBOL:
                continue
            if fill.get("side") == "buy" and fill.get("status") == "rejected":
                # The rung never landed: it may be committed again.
                self.rungs = max(0, self.rungs - 1)
            elif fill.get("side") == "sell" and fill.get("status") == "filled":
                self.rungs = 0
                self.peak = 0

        bar = None
        for b in batch.get("bars", []):
            if b.get("symbol") == SYMBOL:
                bar = b
                break
        if bar is None:
            return []  # no CBBTC bar this minute: nothing to decide on
        close = int(bar["c"])
        self.closes.append(close)

        if state.warming_up:
            return []  # build history only; warm-up orders are rejected

        # Update the EMAs (seeded on the first close seen).
        alpha_fast = 2.0 / (FAST_LEN + 1)
        alpha_slow = 2.0 / (SLOW_LEN + 1)
        self.prev_fast, self.prev_slow = self.ema_fast, self.ema_slow
        if self.ema_fast is None:
            self.ema_fast = float(close)
            self.ema_slow = float(close)
        else:
            self.ema_fast = alpha_fast * close + (1.0 - alpha_fast) * self.ema_fast
            self.ema_slow = alpha_slow * close + (1.0 - alpha_slow) * self.ema_slow

        n = len(self.closes)
        if self.cooldown > 0:
            self.cooldown -= 1
        if n < MIN_HISTORY:
            return []

        holding = self.state.positions.get(SYMBOL)
        qty = holding.qty if holding is not None else 0
        if qty <= 0:
            return self._maybe_enter(close, n)
        return self._maybe_exit_or_add(close, n, qty)

    def _momentum_bps(self):
        """Return over MOM_WIN bars, in bps (float)."""
        n = len(self.closes)
        if n <= MOM_WIN:
            return 0.0
        old = self.closes[-1 - MOM_WIN]
        return (self.closes[-1] - old) * 10000.0 / old

    def _maybe_enter(self, close, n):
        if n >= WINDOW_BARS - 30:
            return []
        if self.cooldown > 0:
            return []
        if self.prev_fast is None or self.prev_slow is None:
            return []
        cross_up = self.prev_fast <= self.prev_slow and self.ema_fast > self.ema_slow
        if not cross_up:
            return []
        if self._momentum_bps() <= MOM_THR_BPS:
            return []
        return self._buy_rung()

    def _maybe_exit_or_add(self, close, n, qty):
        avg_cost = self.avg_cost_price()
        if close > self.peak:
            self.peak = close
        # Exits, in order: trend reversal, trailing stop, take profit.
        if self.ema_fast < self.ema_slow:
            return self._sell_all(qty)
        if close * BPS < self.peak * (BPS - TRAIL_BPS):
            return self._sell_all(qty)
        if avg_cost > 0 and close * BPS > avg_cost * (BPS + TAKE_PROFIT_BPS):
            return self._sell_all(qty)
        # Scale in while the trend keeps confirming.
        if self.rungs < MAX_RUNGS and n < WINDOW_BARS - 30:
            if (
                avg_cost > 0
                and close * BPS > avg_cost * (BPS + ADD_GAP_BPS)
                and self.ema_fast > self.ema_slow
                and self._momentum_bps() > 0
            ):
                return self._buy_rung()
        return []

    def _buy_rung(self):
        amount = self.state.equity // MAX_RUNGS
        if amount > self.state.cash:
            amount = self.state.cash
        if amount < 1_000_000:  # below the 1 USDC minimum notional
            return []
        self.rungs += 1
        return [
            {
                "side": "buy",
                "symbol": SYMBOL,
                "notional_quote_units": amount,
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            }
        ]

    def _sell_all(self, qty):
        self.cooldown = COOLDOWN_BARS
        return [
            {
                "side": "sell",
                "symbol": SYMBOL,
                "qty": qty,
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            }
        ]


def main():
    bot = None

    def on_hello(state):
        nonlocal bot
        bot = TrendBot(state)

    def on_batch(state, batch):
        return bot.on_batch(state, batch)

    makefun_bars.run(on_batch, on_hello=on_hello)


if __name__ == "__main__":
    main()
