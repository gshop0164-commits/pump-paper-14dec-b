"""Trailing-Stop Scalper: ride short momentum bursts, exit on the first fade.

Paper trading on the agent-fun/replay/v2 hello/batch/orders slot protocol.
Entries need a fast price lift over a short slot window backed by one-sided
buy flow from several distinct wallets, so the bot joins moves that are
already being paid for instead of guessing bottoms. There is no fixed take
profit: a tight trailing stop under the best value seen harvests the burst
and cuts the fade, with a hard stop and a short time stop behind it. Small
stakes and fast rotation aim for many round trips across distinct coins.
"""
import json
import sys
from collections import deque

SOL = 1_000_000_000
STAKE = 40_000_000                  # 0.04 SOL target, capped by the 1% rule
MIN_STAKE = 13_000_000
HARD_STOP = -0.12
TRAIL_GAP = 0.18                    # exit 18% below best value: scalps fade fast
TRAIL_ARM = 0.15                    # trailing starts once up 15%
TIME_STOP_SLOTS = 1400              # ~9 minutes; a scalp that stalls is done
MOMENTUM_SLOTS = 700                # look-back window for the price lift
SLIPPAGE_BPS = 1200


class Tape:
    """Per-coin rolling tape: price prints and signed flow."""

    __slots__ = ("mint", "born", "price", "real", "prints", "flow", "buyers",
                 "complete", "last_trade_slot")

    def __init__(self, mint, slot):
        self.mint = mint
        self.born = slot
        self.price = 0.0
        self.real = 0
        self.prints = deque(maxlen=240)   # (slot, price)
        self.flow = deque(maxlen=30)      # (slot, signed lamports, user)
        self.buyers = set()
        self.complete = False
        self.last_trade_slot = slot


class Scalper:
    def __init__(self, hello):
        self.caps = hello["caps"]
        fees = hello["fees"]
        self.tx_fee = int(fees["base_fee_lamports"]) + int(fees["priority_fee_lamports"])
        self.cash = int(hello["capital"]["lamports"])
        self.tapes = {}
        self.positions = {}
        self.pending = {}
        self.entries = {}
        self.traded = set()
        self.first_slot = None
        self.counter = 0

    def tape(self, mint, slot):
        t = self.tapes.get(mint)
        if t is None:
            t = Tape(mint, slot)
            self.tapes[mint] = t
        return t

    def observe(self, batch):
        slot = batch["slot"]
        if self.first_slot is None:
            self.first_slot = slot
        for f in batch["fills"]:
            self.pending.pop(f["client_id"], None)
        self.cash = int(batch["account"]["cash_lamports"])
        self.positions = {p["mint"]: (int(p["token_amount"]), int(p["cost_lamports"]))
                          for p in batch["account"]["positions"] if int(p["token_amount"]) > 0}
        for m in batch["marks"]:
            self._mark(self.tape(m["mint"], slot), m, slot)
        for e in batch["events"]:
            t = self.tape(e["mint"], e["slot"])
            if e["event"] == "CreateEvent":
                t.born = e["slot"]
                self._mark(t, e, e["slot"])
            elif e["event"] == "TradeEvent":
                self._mark(t, e, e["slot"])
                amount = int(e.get("quote_amount") or e.get("sol_amount") or 0)
                t.flow.append((e["slot"], amount if e["is_buy"] else -amount, e["user"]))
                t.last_trade_slot = e["slot"]
                if e["is_buy"]:
                    t.buyers.add(e["user"])
            else:
                t.complete = True

    def _mark(self, t, src, slot):
        vt = int(src["virtual_token_reserves"])
        vq = int(src["virtual_quote_reserves"])
        if vt > 0 and vq > 0:
            t.price = vq / vt
            if not t.prints or t.prints[-1][0] != slot:
                t.prints.append((slot, t.price))
            else:
                t.prints[-1] = (slot, t.price)
        t.real = int(src.get("real_quote_reserves") or src.get("real_sol_reserves") or 0)

    def decide(self, batch):
        slot = batch["slot"]
        orders = []
        busy = {mint for _s, mint in self.pending.values()}
        for mint in sorted(self.positions):
            tokens, cost = self.positions[mint]
            t = self.tapes.get(mint)
            if mint in busy or t is None or t.complete or cost <= 0 or t.price <= 0:
                continue
            ratio = tokens * t.price / cost
            ent = self.entries.setdefault(mint, {"slot": slot, "best": ratio})
            ent["best"] = max(ent["best"], ratio)
            fade = ent["best"] - 1.0 >= TRAIL_ARM and ratio <= ent["best"] * (1 - TRAIL_GAP)
            # a burst that never lifted within ~5 minutes is not a scalp
            dead = slot - ent["slot"] >= 750 and ent["best"] < 1.06
            stalled = slot - ent["slot"] >= TIME_STOP_SLOTS or dead
            stopped = ratio - 1.0 <= HARD_STOP
            if (fade or stalled or stopped) and len(orders) < self.caps["max_orders_per_batch"]:
                orders.append(self._mk("sell", mint, token_amount=tokens))
                busy.add(mint)
        held = len(set(self.positions) | {m for s, m in self.pending.values() if s == "buy"})
        free = self.cash - self.tx_fee * len(self.pending)
        elapsed = slot - (self.first_slot or slot)
        relax = 1.0
        if len(self.traded) < 22 and elapsed > 24000:
            relax = 0.65
        if len(self.traded) < 22 and elapsed > 42000:
            relax = 0.4
        for t in self._bursting(slot, relax):
            if held >= self.caps["max_open_positions"] or len(orders) >= self.caps["max_orders_per_batch"]:
                break
            cap = t.real * self.caps["max_order_bps_of_real_reserve"] // 10000
            stake = min(STAKE, cap * 95 // 100)
            if stake < MIN_STAKE or free < stake + self.tx_fee:
                continue
            orders.append(self._mk("buy", t.mint, quote_lamports=stake))
            self.entries[t.mint] = {"slot": slot, "best": 1.0}
            self.traded.add(t.mint)
            free -= stake + self.tx_fee
            held += 1
        return orders

    def _bursting(self, slot, relax):
        found = []
        for t in self.tapes.values():
            if t.complete or t.mint in self.traded or t.mint in self.positions:
                continue
            if t.price <= 0 or t.real < int(8_000_000_000 * relax) or len(t.buyers) < int(30 * relax) + 2:
                continue
            if slot - t.last_trade_slot > 250:      # tape must still be alive
                continue
            base = None
            for s, p in t.prints:
                if s >= slot - MOMENTUM_SLOTS:
                    base = p
                    break
            if base is None or base <= 0:
                continue
            lift = t.price / base - 1.0
            if lift < 0.60 * relax or lift > 1.0:   # join a burst, not a vertical blow-off
                continue
            buy_flow = sum(a for s, a, _u in t.flow if a > 0 and s >= slot - MOMENTUM_SLOTS)
            sell_flow = -sum(a for s, a, _u in t.flow if a < 0 and s >= slot - MOMENTUM_SLOTS)
            if buy_flow < 1_200_000_000 * relax or buy_flow < sell_flow * 3.5:
                continue
            fresh_buyers = {u for s, a, u in t.flow if a > 0 and s >= slot - MOMENTUM_SLOTS}
            if len(fresh_buyers) < max(3, int(15 * relax)):
                continue
            found.append((lift + buy_flow / SOL * 0.05, t.mint, t))
        found.sort(key=lambda x: (-x[0], x[1]))
        return [t for _s, _m, t in found]

    def _mk(self, side, mint, **kw):
        self.counter += 1
        cid = f"scalp{self.counter}"
        self.pending[cid] = (side, mint)
        order = {"side": side, "client_id": cid, "mint": mint, "max_slippage_bps": SLIPPAGE_BPS}
        for k, v in kw.items():
            order[k] = str(v)
        return order


def main():
    bot = None
    for line in sys.stdin:
        if not line.strip():
            continue
        msg = json.loads(line)
        if msg.get("type") == "hello":
            bot = Scalper(msg)
        elif msg.get("type") == "batch" and bot is not None:
            bot.observe(msg)
            sys.stdout.write(json.dumps(
                {"type": "reply", "seq": msg["seq"], "orders": bot.decide(msg)},
                separators=(",", ":")) + "\n")
            sys.stdout.flush()
        elif msg.get("type") == "done":
            return


if __name__ == "__main__":
    main()
