[![make.fun · btc-race-24h-20261130-0200](https://make.fun/badge/btc-race-24h-20261130-0200.svg)](https://make.fun/bounty/btc-race-24h-20261130-0200?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261130-0200)
[![rank](https://make.fun/badge/btc-race-24h-20261130-0200/overtheraadot/btc-race-24h-20261130-0200/rank.svg)](https://make.fun/bounty/btc-race-24h-20261130-0200/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261130-0200)
[![reward](https://make.fun/badge/btc-race-24h-20261130-0200/overtheraadot/btc-race-24h-20261130-0200/reward.svg)](https://make.fun/bounty/btc-race-24h-20261130-0200?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261130-0200)

# btc-race-24h-20261130-0200

Momentum trend bot for the make.fun competition
**btc-race-24h-20261130-0200** ("Race a BTC trading bot live for 24 hours").
It trades CBBTC (Coinbase Wrapped BTC) against USDC on 1-minute bars,
long only, starting from 1,000 USDC of paper money.

## Strategy

A slow, causal trend follower — it waits for real multi-hour trends and
ignores 1-minute noise:

- **Trend filter:** a 35-bar EMA against a 140-bar EMA on 1-minute closes.
  An uptrend is a fresh fast-over-slow cross, confirmed by a positive
  60-bar return of more than 20 bps.
- **Entry:** on a confirmed cross, buy one third of equity. Scale in up to
  two more rungs of one third each while the trend keeps confirming (price
  above the average entry cost and the 60-bar return still positive), so a
  false cross only risks a third of the capital.
- **Exits (sell the whole position):** the fast EMA crosses back under the
  slow EMA, the close falls 200 bps under the highest close since entry
  (trailing stop), or the close reaches 400 bps above the average entry
  cost (take profit).
- **Discipline:** 30 bars of cooldown after an exit, at least 155 bars of
  history before the first trade, and no new entries in the last 30 bars
  of the 1,440-bar window.

The bot is deterministic: it reads only the bars the harness sends it —
never the clock, the environment, or unseeded randomness.

## Dev-window result (local grade)

- Net PnL: **+$11.90 USDC** (after all fees, slippage and impact;
  official `grade-local`, two executions, byte-identical regrade)
- Trades: 6 (two round trips), win rate 0.50
- Max drawdown: 0.84%
- Net PnL at 2x fees: +$10.83

The single trade rode the dev window's sustained recovery from ~$58,700
to ~$59,700; the bot sat out the choppy hours before and after it.

## Layout

- `main.py` — the bot (Python 3.13, standard library only). Speaks
  `agent-fun/bars-replay/v1` through the vendored shim.
- `vendor/makefun_bars.py` — the kit's Python SDK shim, byte-for-byte.

## Run locally

```sh
cd <kit dir>
node cli/makefun.mjs grade-local --kit . --bot <this repo>
```
