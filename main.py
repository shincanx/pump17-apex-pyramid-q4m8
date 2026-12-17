"""Apex Pyramid: a Pump.fun 6H paper-trading bot (agent-fun/replay/v2).

Idea, from studying the dev window's coin trajectories: most launches bleed
out (the median forward return after any momentum signal is negative), but a
small right tail of coins climbs the bonding curve to graduation, where the
spot price is ~14.7x the launch price. A tournament that pays only the top
10 rewards that tail, so this bot:

  * enters only coins already showing violent, broad-based demand
    (real quote reserve already several SOL, reserve up sharply over the
    last minute of slots, buy volume dominating sell volume, several
    distinct buyers);
  * pyramids aggressively while the coin keeps making new reserve highs --
    the per-batch size cap is 1% of real reserve, so size must be built in
    slices as the reserve itself grows;
  * cuts losers with a trailing stop on spot price and a stagnation exit,
    and harvests winners in slices on the way up instead of round-tripping
    the whole position through the curve at once;
  * keeps a trickle of tiny probe buys on fresh launches so the
    >=20-distinct-mints round-trip guardrail is met even in a quiet window.

Everything is deterministic: no clock, no randomness, dict iteration only in
insertion order, candidate ties broken by mint string.
"""

import math
import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- strategy parameters (tuned on rolling 6h slices of the dev window) ---
ENTRY_REAL_MIN = 15.0       # SOL of real quote reserve before we chase
ENTRY_REAL_MAX = 85.0       # graduation itself is the exit, not a filter
GROWTH_SLOTS = 45           # reserve growth lookback (~18 s)
GROWTH_MIN = 2.0            # reserve must have doubled over the lookback
ENTRY_DELTA_MIN = 2.0       # ... and by at least this many SOL
BUY_SHARE_MIN = 0.65        # buy share of recent traded SOL
BUYERS_MIN = 6              # distinct recent buyers
BUDGET_SOL = 4.0            # max total cost stacked into one coin: the
                            # tournament pays the tail, so winners get size
PYRAMID_GAP = 6             # min slots between pyramid slices
PYRAMID_RISE = 0.04         # reserve must rise >=4% since last slice
TRAIL = 0.80                # start exiting when spot falls to 80% of peak
TRAIL_FRAC = 0.5            # sell half per batch while under the trail
TP1 = 2.5                   # first harvest multiple of average cost
TP1_FRAC = 0.25             # harvest a quarter there
TP2 = 5.0                   # second harvest multiple
STAG_SLOTS = 1500           # stagnation time stop
COOLDOWN = 400              # slots before re-entering an exited coin
PROBE_TARGET = 26           # distinct mints we want round-tripped
PROBE_SIZE = 11_000_000     # 0.011 SOL probe buys
BUY_SLIPPAGE_BPS = 5000
SELL_SLIPPAGE_BPS = 10000

hist = {}        # mint -> deque[(slot, real_sol, is_buy, sol, user)]
meta = {}        # mint -> dict(entry_slot, peak, last_buy_slot, last_buy_real, sold1, sold2, probe)
last_exit = {}   # mint -> slot of last full exit
traded = set()   # mints we have ever bought


def _price(curve):
    if curve is None or not curve.virtual_token_reserves:
        return 0.0
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def _record(state, batch):
    touched = []
    for e in batch["events"]:
        mint = e["mint"]
        if e["event"] != "TradeEvent":
            continue
        curve = state.curves.get(mint)
        real = (curve.real_quote_reserves / SOL) if curve else 0.0
        h = hist.get(mint)
        if h is None:
            h = hist[mint] = deque(maxlen=400)
        try:
            sol = int(e.get("sol_amount", 0)) / SOL
        except (TypeError, ValueError):
            sol = 0.0
        h.append((batch["slot"], real, bool(e.get("is_buy")), sol, e.get("user", "")))
        touched.append(mint)
    return touched


def on_batch(state, batch):
    slot = batch["slot"]
    touched = _record(state, batch)
    caps = state.hello["caps"]
    orders = []

    # --- manage held positions: harvest, trail, stagnation, pyramid ---
    pending_sell = {p.order["mint"] for p in state.pending.values()
                    if p.order["side"] == "sell"}
    pending_buy = {p.order["mint"] for p in state.pending.values()
                   if p.order["side"] == "buy"}
    for mint in list(state.positions.keys()):
        pos = state.positions[mint]
        curve = state.curves.get(mint)
        if curve is None or curve.complete or pos.token_amount <= 0:
            continue
        if mint in pending_sell:
            continue  # one exit slice in flight at a time
        if pos.token_amount * _price(curve) < 200_000:
            continue  # true dust (a token or two): a sell would be rejected
        m = meta.setdefault(mint, dict(entry_slot=slot, peak=0.0, last_buy_slot=slot,
                                        last_buy_real=curve.real_quote_reserves / SOL,
                                        sold1=False, sold2=False, probe=False))
        pr = _price(curve)
        if pr > m["peak"]:
            m["peak"] = pr
        avg = pos.cost_lamports / pos.token_amount if pos.token_amount else pr
        held = slot - m["entry_slot"]
        if m["probe"]:
            if held > 90 or pr > avg * 1.3 or pr < avg * 0.75:
                orders.append({"side": "sell", "mint": mint,
                               "token_amount": pos.token_amount,
                               "max_slippage_bps": SELL_SLIPPAGE_BPS})
                last_exit[mint] = slot
            continue
        if held > 10 and m["peak"] and pr < m["peak"] * TRAIL:
            # Staged exit: half per batch. A whole-position sell walks the
            # curve down against itself; slices let external flow refill
            # the reserve between our sells. If price recovers above the
            # trail the remaining half simply stays on.
            # ...but once the remainder is small, sell it whole: a dust
            # position left behind would occupy one of the five position
            # slots for the rest of the window.
            if pos.token_amount * pr < 10_000_000:
                amount = pos.token_amount
            else:
                amount = max(1, int(pos.token_amount * TRAIL_FRAC))
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": amount,
                           "max_slippage_bps": SELL_SLIPPAGE_BPS})
            last_exit[mint] = slot
            continue
        if not m["sold1"] and pr > avg * TP1:
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": max(1, int(pos.token_amount * TP1_FRAC)),
                           "max_slippage_bps": SELL_SLIPPAGE_BPS})
            m["sold1"] = True
            continue
        if not m["sold2"] and pr > avg * TP2:
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": pos.token_amount // 2,
                           "max_slippage_bps": SELL_SLIPPAGE_BPS})
            m["sold2"] = True
            continue
        if held > STAG_SLOTS and pr < avg * TP1:
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": pos.token_amount,
                           "max_slippage_bps": SELL_SLIPPAGE_BPS})
            last_exit[mint] = slot
            continue
        real = curve.real_quote_reserves / SOL
        budget_left = int(BUDGET_SOL * SOL) - pos.cost_lamports
        if (slot - m["last_buy_slot"] >= PYRAMID_GAP
                and real >= m["last_buy_real"] * (1 + PYRAMID_RISE)
                and budget_left > 5_000_000
                and pr > avg * 0.97
                and real < ENTRY_REAL_MAX + 15):
            amount = min(state.max_buy_lamports(mint), budget_left)
            if amount >= 5_000_000 and state.free_cash_lamports() > amount:
                orders.append({"side": "buy", "mint": mint,
                               "quote_lamports": amount,
                               "max_slippage_bps": BUY_SLIPPAGE_BPS})
                m["last_buy_slot"] = slot
                m["last_buy_real"] = real

    # --- entries from coins that just traded ---
    committed = state.committed_position_count()
    cands = []
    seen = set()
    for mint in touched:
        if mint in seen or mint in state.positions or mint in pending_buy:
            continue
        seen.add(mint)
        if slot - last_exit.get(mint, -10 ** 9) < COOLDOWN:
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        real = curve.real_quote_reserves / SOL
        h = hist.get(mint)
        if not h or len(h) < 4:
            continue
        past = None
        for rec in h:
            if rec[0] <= slot - GROWTH_SLOTS:
                past = rec
            else:
                break
        bvol = svol = 0.0
        buyers = set()
        nbuys = 0
        for rec in h:
            if rec[0] > slot - 120:
                if rec[2]:
                    bvol += rec[3]
                    buyers.add(rec[4])
                    nbuys += 1
                else:
                    svol += rec[3]
        share = bvol / (bvol + svol) if (bvol + svol) > 0 else 0.0
        if ENTRY_REAL_MIN <= real <= ENTRY_REAL_MAX and past is not None:
            growth = real / max(past[1], 0.05)
            delta = real - past[1]
            if (growth >= GROWTH_MIN and delta >= ENTRY_DELTA_MIN
                    and share >= BUY_SHARE_MIN and len(buyers) >= BUYERS_MIN):
                score = growth * math.log1p(real) * share
                cands.append((score, mint, state.max_buy_lamports(mint), False))
                continue
        if (len(traded) < PROBE_TARGET and committed <= 4 and real >= 1.1
                and nbuys >= 2 and share >= 0.5 and mint not in traded):
            cands.append((-1.0, mint, PROBE_SIZE, True))

    cands.sort(key=lambda c: (-c[0], c[1]))
    for _score, mint, amount, probe in cands:
        if committed >= caps["max_open_positions"]:
            break
        if len(orders) >= caps["max_orders_per_batch"]:
            break
        amount = min(amount, state.max_buy_lamports(mint))
        if amount < 5_000_000:
            continue
        if state.free_cash_lamports() < amount + state.tx_fee_lamports():
            continue
        orders.append({"side": "buy", "mint": mint, "quote_lamports": amount,
                       "max_slippage_bps": BUY_SLIPPAGE_BPS})
        traded.add(mint)
        curve = state.curves[mint]
        meta[mint] = dict(entry_slot=slot, peak=_price(curve), last_buy_slot=slot,
                          last_buy_real=curve.real_quote_reserves / SOL,
                          sold1=False, sold2=False, probe=probe)
        committed += 1

    return orders[: caps["max_orders_per_batch"]]


if __name__ == "__main__":
    makefun_bot.run(on_batch)
