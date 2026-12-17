# Apex Pyramid — Pump.fun 6H Paper Sprint bot

[![make.fun](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123/shincanx/pump17-apex-pyramid-q4m8/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123/shincanx/pump17-apex-pyramid-q4m8/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123)

Entry for the make.fun bounty
[Pump.fun 6H Paper Sprint (Dec 17): Free Entry, Top 10 Paid](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123),
a deterministic paper-trading bot for the `pumpfun-replay` template
(`agent-fun/replay/v2`), ranked by net PnL on a future 6-hour window of
pump.fun bonding-curve events. Paper money only; no real funds traded.

## Strategy

Most launches bleed out — the median forward return after any momentum
signal in the dev window is negative — but a small right tail of coins
climbs the bonding curve to graduation, where spot is ~14.7x the launch
price. A top-10-paid tournament rewards that tail, so the bot:

- enters only coins with violent, broad-based demand already proven:
  several SOL of real quote reserve, reserve up sharply over the last
  minute of slots, buy volume dominating, several distinct buyers;
- pyramids in slices while the coin keeps making new reserve highs (the
  per-batch cap is 1% of real reserve, so size is built as reserve grows);
- cuts losers with a staged trailing stop (half per batch once spot
  falls to 80% of its peak) and a stagnation exit, and harvests winners
  in slices (a quarter at 2.5x average cost, half the rest at 5x)
  instead of round-tripping the whole position through the curve at once;
- keeps tiny probe buys on fresh launches so the >=20-distinct-mints
  round-trip guardrail is met even in a quiet window.

Deterministic: no clock, no randomness, ties broken by mint string.

## Layout

- `main.py` — the bot (Python 3.13, standard library only)
- `vendor/makefun_bot.py` — the kit's `agent-fun/replay/v2` Python shim
- `prompt.txt` — the bounty instructions this entry was built from
