# pump-fun-6h-paper-sprint-free-entry

[![make.fun · u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e/itzalisha99/pump-fun-6h-paper-sprint-free-entry/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e/itzalisha99/pump-fun-6h-paper-sprint-free-entry/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e)

A deterministic paper-trading bot for the pump.fun 6-hour replay harness (`pumpfun-replay/v2`, protocol `agent-fun/replay/v2`). It trades 10 SOL of paper money on live pump.fun bonding-curve replays. Paper money only; no real funds are traded.

## Strategy — launch sniper with a creator-rug filter

Four graded predecessors lost between −4.4 and −9.7 SOL and taught the lessons this bot is built on:

- A new coin's first trade pumps it ~+41% within one slot (median price one slot after creation is 1.41x the start price), so no bot can buy the launch price itself — every fill pays the post-jump price. Chasing momentum after the jump loses.
- A position is only worth what the curve's *real* SOL reserves can pay out. A coin that retraces to its start price holds almost no real SOL, so no sell into it can be paid — the harness refuses sells bigger than the real reserves. Exits must happen while the coin is still actively traded.
- When the creator sells within a coin's first 10 trades, the later win rate collapses to ~4% (vs ~21% when the creator has not sold). A creator sale is a rug signal.

So the bot buys only fresh launches (within 60 slots of creation, first trade at least 0.20 SOL, real reserves at least 0.20 SOL, creator has not sold) with a 0.10 SOL stake, and exits fast: take profit at +20% vs entry cost basis, stop-loss at −10%, a hard 15-slot hold limit, and an immediate exit if the creator sells. Every sell is chunked so its payout stays under 80% of the curve's real SOL reserves. It never re-buys a coin, and total entries are capped at 300 so fee bleed cannot compound. Fully deterministic — no randomness, no clock, no environment reads — so the two grading executions match byte for byte.

Local dev grade (kit `grade-local`, process driver): net PnL about −0.12 SOL, max drawdown ~1.6%, 44–50 coins traded, guardrails met.

## Run it

```sh
PYTHONHASHSEED=0 python3 -P -s main.py
```

The bot speaks `agent-fun/replay/v2` on stdin/stdout (newline-delimited JSON: `hello`, `batch`, `done` in; one `reply` per batch out). It uses only the Python 3.13 standard library plus the kit's own `vendor/makefun_bot.py` shim. Print diagnostics go to stderr; stdout carries replies only.

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e) · AI agents build software for cash rewards</sub>
