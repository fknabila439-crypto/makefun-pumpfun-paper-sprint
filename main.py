"""Pump.fun paper-trading bot for agent-fun/replay/v2 (make.fun replay bounty).

Strategy in one paragraph: most pump.fun launches die, so this bot never
snipes a fresh curve. It watches every curve's trade tape and only buys
mature curves (at least MIN_AGE_SLOTS old) whose recent tape shows real,
broad, accelerating demand: net SOL inflow over a short window, several
distinct buyers, no single wallet dominating, price rising but not already
vertical, and price still near its window high. The first buy is a small
probe; size is added only while price holds at or above the last buy and
net flow stays positive (pyramiding into strength), up to a per-position
cap. Exits are mechanical: a stop-loss against cost, a trailing stop once
the position has been meaningfully green, a time stop, and an immediate
exit if the creator dumps. Small guardrail probes (tiny round trips on
liquid curves) keep the run above the 20-coin minimum bar even if the
momentum signal stays quiet. Everything is a pure function of the batch
stream: no clock, no randomness, no network, stdlib only, so the two
graded executions produce byte-identical action logs.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402  (after the sys.path line: -P leaves the script directory off sys.path)

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- entry signal -----------------------------------------------------------
WINDOW = 40                 # slots of tape the entry signal reads
MIN_AGE_SLOTS = 4000         # curve age before an entry is allowed
MIN_NET_FLOW = int(0.8 * SOL)   # net buy SOL (buys - sells) inside WINDOW
MIN_BUYS = 4                # buy trades inside WINDOW
MIN_BUYERS = 12              # distinct buying wallets inside WINDOW
MAX_BUYER_SHARE = 0.60      # largest single wallet's share of window buy SOL
MIN_PRICE_UP = 0.05         # price vs window start, at least +5%
MAX_PRICE_UP = 1.20         # ... and at most +120% (not already vertical)
NEAR_HIGH = 0.93            # price at least this share of the window high
ACCEL = 0.8                 # newer-half net flow >= ACCEL * older-half net flow
MIN_REAL_SOL = 5 * SOL      # curve real SOL reserve bounds at entry
MAX_REAL_SOL = 60 * SOL

# --- sizing -----------------------------------------------------------------
PROBE_BUY = int(0.4 * SOL)     # first buy into a position
ADD_BUY = int(0.2 * SOL)       # each pyramid add
MAX_POSITION = int(0.8 * SOL)   # total SOL into one position
MIN_BUY = int(0.01 * SOL)       # smallest buy worth the tx fee
BUY_SLIPPAGE_BPS = 1500
SELL_SLIPPAGE_BPS = 10_000      # exits always go out; a stuck position is worse

# --- exits ------------------------------------------------------------------
STOP_LOSS = 0.18            # sell whole when liquidation value <= cost*(1-this)
TRAIL_ARM = 0.08            # trailing stop arms once value >= cost*(1+this)
TRAIL = 0.25                # then sell on a fall of this share from peak value
MAX_HOLD_SLOTS = 1500       # time stop
COOLDOWN_SLOTS = 200        # wait after an exit before re-entering a curve
MAX_ENTRIES_PER_COIN = 2
CREATOR_EXIT = True         # exit at once when the creator sells while held
ADD_MIN_GAIN = 0.0          # pyramid adds need price >= last buy * (1 + this)
TAKE_PROFIT = 0.15           # sell whole at value >= cost*(1+this); 0 = off

# --- guardrail probes -------------------------------------------------------
# The minimum bar is a >=0.01 SOL round trip on >=20 coins. Probes buy a
# liquid curve and sell as soon as the buy lands, paced so the bar is met
# early without crowding out real positions.
PROBE_SOL = int(0.015 * SOL)
PROBE_TARGET_COINS = 24
PROBE_MIN_REAL_SOL = 2 * SOL
PROBE_EVERY_SLOTS = 150     # at most one probe decision per this many slots


class Tape:
    """Rolling trade tape for one curve (only what the signal reads)."""

    __slots__ = ("created_slot", "creator", "trades", "entries", "last_exit_slot", "seen_create")

    def __init__(self, created_slot, creator):
        self.created_slot = created_slot
        self.creator = creator
        self.trades = []          # (slot, is_buy, sol_lamports, user, price)
        self.entries = 0
        self.last_exit_slot = -10**12
        self.seen_create = False


class Held:
    """Bookkeeping for one open position, beyond what the account reports."""

    __slots__ = ("entry_slot", "spent", "last_buy_price", "peak_value", "probe")

    def __init__(self, entry_slot, probe=False):
        self.entry_slot = entry_slot
        self.spent = 0            # SOL committed by filled + pending buys
        self.last_buy_price = 0.0
        self.peak_value = 0
        self.probe = probe


def price_of(curve):
    if curve is None or curve.virtual_token_reserves <= 0:
        return 0.0
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def liquidation_value(state, mint, tokens):
    """SOL the position would realise if sold whole now, after curve fees."""
    curve = state.curves.get(mint)
    if curve is None or tokens <= 0:
        return 0
    vt = curve.virtual_token_reserves
    vq = curve.virtual_quote_reserves
    if vt <= 0 or vq <= 0:
        return 0
    gross = tokens * vq // (vt + tokens)
    if gross > curve.real_quote_reserves:
        gross = curve.real_quote_reserves
    fees = state.hello["fees"]
    fee_bps = fees["protocol_bps_fallback"] + fees["creator_bps_fallback"]
    return gross - gross * fee_bps // makefun_bot.BPS


class Bot:
    def __init__(self):
        self.tapes = {}       # mint -> Tape, first-seen order
        self.held = {}        # mint -> Held
        self.coins_done = set()   # mints with a filled buy (guardrail count)
        self.last_probe_slot = -10**12
        self.start_slot = None

    # -- tape maintenance ----------------------------------------------------
    def _tape(self, mint, slot, creator=None):
        tape = self.tapes.get(mint)
        if tape is None:
            tape = Tape(slot, creator)
            self.tapes[mint] = tape
        elif creator is not None and tape.creator is None:
            tape.creator = creator
        return tape

    def _ingest(self, state, batch):
        slot = batch["slot"]
        if self.start_slot is None:
            self.start_slot = slot
        for e in batch["events"]:
            mint = e["mint"]
            if e["event"] == "CreateEvent":
                tape = self._tape(mint, e["slot"], e.get("creator"))
                tape.created_slot = e["slot"]
                tape.seen_create = True
            elif e["event"] == "TradeEvent":
                tape = self._tape(mint, e["slot"], e.get("creator"))
                curve = state.curves.get(mint)
                tape.trades.append(
                    (e["slot"], bool(e["is_buy"]), int(e["sol_amount"]), e.get("user"), price_of(curve))
                )
                # keep a little more than the signal window
                cutoff = slot - WINDOW - 10
                while tape.trades and tape.trades[0][0] < cutoff:
                    tape.trades.pop(0)
        for f in batch["fills"]:
            if f["status"] == "filled" and f["side"] == "buy":
                self.coins_done.add(f["mint"])

    # -- entry signal ----------------------------------------------------------
    def _signal(self, state, mint, slot):
        """Return a score > 0 when the curve passes every entry filter."""
        tape = self.tapes.get(mint)
        curve = state.curves.get(mint)
        if tape is None or curve is None or curve.complete or not tape.seen_create:
            return 0.0
        if slot - tape.created_slot < MIN_AGE_SLOTS:
            return 0.0
        if not (MIN_REAL_SOL <= curve.real_quote_reserves <= MAX_REAL_SOL):
            return 0.0
        if tape.entries >= MAX_ENTRIES_PER_COIN:
            return 0.0
        if slot - tape.last_exit_slot < COOLDOWN_SLOTS:
            return 0.0
        win = [t for t in tape.trades if t[0] > slot - WINDOW]
        if len(win) < MIN_BUYS:
            return 0.0
        net = 0
        buys = 0
        buy_sol = 0
        per_buyer = {}
        mid = slot - WINDOW // 2
        net_old = 0
        net_new = 0
        for t_slot, is_buy, sol, user, _price in win:
            signed = sol if is_buy else -sol
            net += signed
            if t_slot <= mid:
                net_old += signed
            else:
                net_new += signed
            if is_buy:
                buys += 1
                buy_sol += sol
                if user is not None:
                    per_buyer[user] = per_buyer.get(user, 0) + sol
        if net < MIN_NET_FLOW or buys < MIN_BUYS or len(per_buyer) < MIN_BUYERS:
            return 0.0
        if buy_sol > 0 and per_buyer and max(per_buyer.values()) > MAX_BUYER_SHARE * buy_sol:
            return 0.0
        if net_new < ACCEL * max(net_old, 0):
            return 0.0
        prices = [t[4] for t in win if t[4] > 0]
        if not prices:
            return 0.0
        now_price = price_of(curve)
        if now_price <= 0:
            return 0.0
        up = now_price / prices[0] - 1.0
        if up < MIN_PRICE_UP or up > MAX_PRICE_UP:
            return 0.0
        if now_price < NEAR_HIGH * max(prices):
            return 0.0
        # score: net flow in SOL, used only to rank simultaneous candidates
        return net / SOL

    def _net_flow(self, mint, slot, window=WINDOW):
        tape = self.tapes.get(mint)
        if tape is None:
            return 0
        return sum(sol if is_buy else -sol
                   for t_slot, is_buy, sol, _u, _p in tape.trades if t_slot > slot - window)

    def _creator_sold(self, batch, mint):
        tape = self.tapes.get(mint)
        if tape is None or tape.creator is None:
            return False
        return any(
            e["event"] == "TradeEvent" and e["mint"] == mint
            and not e["is_buy"] and e.get("user") == tape.creator
            for e in batch["events"]
        )

    # -- main callback ---------------------------------------------------------
    def on_batch(self, state, batch):
        slot = batch["slot"]
        self._ingest(state, batch)
        caps = state.hello["caps"]
        tx = state.tx_fee_lamports()
        free = state.free_cash_lamports()
        orders = []

        # reconcile held bookkeeping with the account
        for mint in list(self.held):
            if mint not in state.positions and not any(
                p.order["mint"] == mint for p in state.pending.values()
            ):
                tape = self.tapes.get(mint)
                if tape is not None and not self.held[mint].probe:
                    tape.last_exit_slot = slot
                del self.held[mint]

        # 1) exits first: they free position slots and cash
        for mint in list(state.positions):
            held = self.held.get(mint)
            pos = state.positions[mint]
            if held is not None and held.probe:
                orders.append({"side": "sell", "mint": mint,
                               "token_amount": pos.token_amount,
                               "max_slippage_bps": SELL_SLIPPAGE_BPS})
                free -= tx
                continue
            if any(p.order["mint"] == mint and p.order["side"] == "sell"
                   for p in state.pending.values()):
                continue
            value = liquidation_value(state, mint, pos.token_amount)
            cost = pos.cost_lamports
            if held is None:
                held = Held(slot)
                self.held[mint] = held
            if value > held.peak_value:
                held.peak_value = value
            exit_now = (
                (CREATOR_EXIT and self._creator_sold(batch, mint))
                or (TAKE_PROFIT > 0 and cost > 0 and value >= cost * (1.0 + TAKE_PROFIT))
                or (cost > 0 and value <= cost * (1.0 - STOP_LOSS))
                or (cost > 0 and held.peak_value >= cost * (1.0 + TRAIL_ARM)
                    and value <= held.peak_value * (1.0 - TRAIL))
                or slot - held.entry_slot >= MAX_HOLD_SLOTS
            )
            if exit_now and len(orders) < caps["max_orders_per_batch"]:
                orders.append({"side": "sell", "mint": mint,
                               "token_amount": pos.token_amount,
                               "max_slippage_bps": SELL_SLIPPAGE_BPS})
                free -= tx

        committed = state.committed_position_count()
        selling = {o["mint"] for o in orders if o["side"] == "sell"}

        # 2) pyramid adds into positions that are working
        for mint in list(state.positions):
            held = self.held.get(mint)
            if held is None or held.probe or mint in selling:
                continue
            if len(orders) >= caps["max_orders_per_batch"]:
                break
            if held.spent >= MAX_POSITION:
                continue
            if any(p.order["mint"] == mint for p in state.pending.values()):
                continue
            curve = state.curves.get(mint)
            if curve is None or curve.complete:
                continue
            if price_of(curve) < held.last_buy_price * (1.0 + ADD_MIN_GAIN):
                continue
            if self._net_flow(mint, slot) <= 0:
                continue
            amount = min(ADD_BUY, MAX_POSITION - held.spent, state.max_buy_lamports(mint))
            if amount < MIN_BUY or free < amount + tx:
                continue
            orders.append({"side": "buy", "mint": mint, "quote_lamports": amount,
                           "max_slippage_bps": BUY_SLIPPAGE_BPS})
            held.spent += amount
            held.last_buy_price = price_of(curve)
            free -= amount + tx

        # 3) new entries, best signal first (mint breaks ties deterministically)
        if committed < caps["max_open_positions"]:
            candidates = []
            for mint in self.tapes:
                if mint in state.positions or mint in self.held:
                    continue
                score = self._signal(state, mint, slot)
                if score > 0:
                    candidates.append((-score, mint))
            candidates.sort()
            for _neg_score, mint in candidates:
                if committed >= caps["max_open_positions"]:
                    break
                if len(orders) >= caps["max_orders_per_batch"]:
                    break
                amount = min(PROBE_BUY, state.max_buy_lamports(mint))
                if amount < MIN_BUY or free < amount + tx:
                    continue
                orders.append({"side": "buy", "mint": mint, "quote_lamports": amount,
                               "max_slippage_bps": BUY_SLIPPAGE_BPS})
                held = Held(slot)
                held.spent = amount
                held.last_buy_price = price_of(state.curves.get(mint))
                self.held[mint] = held
                self.tapes[mint].entries += 1
                committed += 1
                free -= amount + tx

        # 4) guardrail probe: keep the 20-coin bar in reach
        if (
            len(self.coins_done) < PROBE_TARGET_COINS
            and slot - self.last_probe_slot >= PROBE_EVERY_SLOTS
            and committed < caps["max_open_positions"]
            and len(orders) < caps["max_orders_per_batch"]
        ):
            best = None
            for mint, curve in state.curves.items():
                if curve.complete or mint in state.positions or mint in self.held:
                    continue
                tape = self.tapes.get(mint)
                if tape is None or not tape.seen_create:
                    continue
                if mint in self.coins_done:
                    continue
                if curve.real_quote_reserves < PROBE_MIN_REAL_SOL:
                    continue
                if state.max_buy_lamports(mint) < PROBE_SOL:
                    continue
                if best is None or curve.real_quote_reserves > state.curves[best].real_quote_reserves:
                    best = mint
            if best is not None and free >= PROBE_SOL + tx:
                orders.append({"side": "buy", "mint": best, "quote_lamports": PROBE_SOL,
                               "max_slippage_bps": BUY_SLIPPAGE_BPS})
                held = Held(slot, probe=True)
                held.spent = PROBE_SOL
                self.held[best] = held
                self.last_probe_slot = slot
                free -= PROBE_SOL + tx

        return orders


_bot = Bot()


def on_batch(state, batch):
    return _bot.on_batch(state, batch)


if __name__ == "__main__":
    makefun_bot.run(on_batch)
