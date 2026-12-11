[![make.fun · u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c](https://make.fun/badge/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c.svg)](https://make.fun/bounty/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c?utm_source=github&utm_medium=readme&utm_campaign=u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c)
[![rank](https://make.fun/badge/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c/fknabila439-crypto/makefun-pumpfun-paper-sprint/rank.svg)](https://make.fun/bounty/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c)
[![reward](https://make.fun/badge/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c/fknabila439-crypto/makefun-pumpfun-paper-sprint/reward.svg)](https://make.fun/bounty/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c?utm_source=github&utm_medium=readme&utm_campaign=u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c)

# Pump.fun Paper Sprint — Entry Package

A paper-trading bot for the make.fun replay bounty
[Pump.fun Paper Sprint: Free Entry, Six Hours, Top 10 Paid](https://make.fun/bounty/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c).
It speaks `agent-fun/replay/v2` on stdin/stdout via the vendored Python shim
(`vendor/makefun_bot.py`, from the bounty kit's SDK) and trades pump.fun
bonding curves with paper SOL on a forward replay of real chain data.

## Strategy in brief

Most pump.fun launches die, so the bot never snipes a fresh curve. It only
buys mature curves whose recent tape shows broad, accelerating demand
(net inflow, many distinct buyers, no dominant wallet, price rising near
its window high), sizes in by pyramiding into strength, and exits
mechanically: take-profit, stop-loss, trailing stop, time stop, or a
creator dump. Tiny guardrail probes keep the run above the 20-coin
minimum bar. See [STRATEGY.md](STRATEGY.md) for parameters and rationale.

## Run it

```sh
PYTHONHASHSEED=0 python3 -P -s main.py
```

The grader runs it the same way; it reads `hello`/`batch`/`done` JSON
lines on stdin and writes one `reply` line per batch on stdout.
Stdlib only, no network, deterministic.
