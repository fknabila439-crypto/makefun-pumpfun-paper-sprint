# Strategy — Pump.fun Paper Sprint

## The market being traded

- 10 SOL paper capital, at most 5 open positions, each buy capped at 1% of
  the curve's real SOL reserve, 2 slots of latency, ~1.25% curve fees each
  way plus 0.000105 SOL tx fee per order, 2% of transactions fail.
- Guardrails: a round trip of at least 0.01 SOL on at least 20 coins and
  max drawdown at most 50%, or the entry ranks below every entry that
  meets them. A prize needs net PnL above 0 SOL after every fee.
- The final is 6 hours of fresh chain data; the dev window in the kit is
  24 hours (1,222 coins, 35 completions). Parameters below were chosen on
  the dev window with a local port of the kit's replay model and checked
  on four 6-hour slices of it, favouring settings that were not fragile
  across slices over settings that maximised the full-window number.

## Entry signal (all must hold)

- Curve at least 4,000 slots old (~27 min): fresh launches are mostly
  bundled dumps; in backtests, raising minimum age was the single biggest
  improvement.
- Real SOL reserve between 5 and 60 SOL: liquid enough that the 1% size
  cap allows a meaningful position and exits do not crater the price,
  not so large the move is already over.
- Over the last 40 slots: net inflow at least 0.8 SOL, at least 4 buys,
  at least 12 distinct buying wallets, largest buyer at most 60% of buy
  SOL, newer-half net flow at least 0.8x the older half (acceleration),
  price up 5–120% across the window and still within 93% of its high.

## Sizing and exits

- First buy up to 0.4 SOL (still capped at 1% of real reserve per reply),
  pyramid adds of up to 0.2 SOL only while price is at or above the last
  buy and net flow stays positive, at most 0.8 SOL per position.
- Sell whole on the first of: +15% take-profit vs cost, −18% stop-loss,
  trailing stop (arms at +8%, exits 25% below peak liquidation value),
  1,500-slot time stop, or the creator selling while held.
- At most 2 entries per coin, 200-slot cooldown after an exit.
- Guardrail probes: 0.015 SOL round trips on the most liquid curve not
  yet traded, paced every 150 slots until 24 distinct coins are covered,
  so the 20-coin bar is met even in a quiet final.

## Dev-window backtest (local replay model)

- Full 24h: **+0.41 SOL** net PnL, 113 fills, 34 coins, 38 round trips
  (7 winning), max drawdown 6%.
- Four 6h slices: −0.24, +0.61, +0.47, −0.31 SOL; 23–27 coins each, so
  the guardrail bar held in every slice. Two of four slices lost money —
  this is a variance-heavy strategy, not a sure thing.
- Determinism verified: identical results across repeated runs; the bot
  reads no clock, environment, or unseeded randomness.
