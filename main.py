#!/usr/bin/env python3
"""Hourly Solana bars bot: momentum rotation with drawdown guard.

Speaks agent-fun/bars-replay/v1 directly: reads a hello line, then one
batch per hourly bar, and answers each batch with one reply line holding
its orders. Deterministic: no clock, no environment, no randomness.
"""
import json
import math
import sys

MAJORS = ("SOL", "JITOSOL", "WETH", "RAY")
REBALANCE_EVERY = 12
TOP_N = 3
TARGET_WEIGHT = 0.24
STOP_LOSS = 0.96
MAX_SLIPPAGE_BPS = 1000


class Bot:
    def __init__(self, hello):
        self.hello = hello
        self.symbols = [s["symbol"] for s in hello["symbols"]]
        self.meta = {s["symbol"]: s for s in hello["symbols"]}
        self.quote_scale = int(hello["capital"]["quote_scale"])
        self.warmup = int(hello.get("warmup_bars", 0))
        self.closes = {s: [] for s in self.symbols}
        self.latest = {}
        self.cash = int(hello["capital"]["quote_units"])
        self.equity = self.cash
        self.positions = {}
        self.peak_equity = self.equity
        self.counter = 0
        self.pending_buy = False
        self.started = False

    def next_id(self):
        self.counter += 1
        return "o%d" % self.counter

    def value(self, symbol, qty):
        bar = self.latest.get(symbol)
        if bar is None or qty <= 0:
            return 0
        meta = self.meta[symbol]
        price = int(bar["c"])
        num = qty * price * (10 ** self.quote_scale)
        den = 10 ** (int(meta["qty_scale"]) + int(meta["price_scale"]))
        return num // den

    def held_value(self, symbol):
        pos = self.positions.get(symbol)
        if not pos:
            return 0
        return self.value(symbol, pos[0])

    def apply_batch(self, batch):
        for bar in batch.get("bars", []):
            sym = bar["symbol"]
            if sym not in self.closes:
                self.closes[sym] = []
                if sym not in self.symbols:
                    self.symbols.append(sym)
            self.latest[sym] = bar
            self.closes[sym].append(int(bar["c"]))
        account = batch["account"]
        self.cash = int(account["cash_quote_units"])
        self.equity = int(account["equity_quote_units"])
        self.positions = {}
        for pos in account.get("positions", []):
            qty = int(pos["qty"])
            if qty > 0:
                self.positions[pos["symbol"]] = (qty, int(pos["cost_quote_units"]))
        if self.equity > self.peak_equity:
            self.peak_equity = self.equity

    def ret(self, symbol, hours):
        series = self.closes.get(symbol, [])
        if len(series) < 2:
            return None
        back = min(hours, len(series) - 1)
        old = series[-1 - back]
        if old <= 0:
            return None
        return series[-1] / old - 1.0

    def volatility(self, symbol, hours=24):
        series = self.closes.get(symbol, [])
        if len(series) < 4:
            return 0.02
        window = series[-(hours + 1):]
        rets = []
        for i in range(1, len(window)):
            if window[i - 1] > 0:
                rets.append(math.log(window[i] / window[i - 1]))
        if len(rets) < 3:
            return 0.02
        mean = sum(rets) / len(rets)
        var = sum((r - mean) ** 2 for r in rets) / len(rets)
        return math.sqrt(var)

    def ema_gap(self, symbol):
        series = self.closes.get(symbol, [])
        if len(series) < 8:
            return 0.0
        def ema(span):
            alpha = 2.0 / (span + 1.0)
            acc = float(series[0])
            for price in series[1:]:
                acc = alpha * price + (1.0 - alpha) * acc
            return acc
        slow = ema(24)
        if slow <= 0:
            return 0.0
        return ema(6) / slow - 1.0

    def score(self, symbol):
        r6 = self.ret(symbol, 6)
        r12 = self.ret(symbol, 12)
        r24 = self.ret(symbol, 24)
        if r6 is None:
            return None
        blend = 0.45 * r6
        blend += 0.35 * (r12 if r12 is not None else r6)
        blend += 0.20 * (r24 if r24 is not None else r6)
        blend += 0.60 * self.ema_gap(symbol)
        vol = self.volatility(symbol)
        return blend - 0.35 * vol

    def targets(self):
        scored = []
        for sym in self.symbols:
            if sym not in self.latest:
                continue
            value = self.score(sym)
            if value is not None:
                scored.append((value, sym))
        if not scored:
            # First bar of a window with no warm-up: start in the liquid
            # majors so capital is working while momentum history builds.
            return {s: TARGET_WEIGHT * 0.75 for s in MAJORS if s in self.latest}
        scored.sort(key=lambda item: (-item[0], item[1]))
        drawdown = 0.0
        if self.peak_equity > 0:
            drawdown = 1.0 - self.equity / self.peak_equity
        if drawdown > 0.18:
            return {}
        scale = 0.5 if drawdown > 0.12 else 1.0
        # Market regime: when the whole board trends down over 12h, cash
        # beats buy-and-hold, so shrink or drop exposure entirely.
        board = [self.ret(s, 12) for s in self.symbols if s in self.latest]
        board = [r for r in board if r is not None]
        width = TOP_N
        if board:
            mean_ret = sum(board) / len(board)
            if mean_ret < -0.05:
                return {}
            if mean_ret < -0.02:
                scale *= 0.4
            elif mean_ret < 0:
                scale *= 0.7
            elif mean_ret > 0.01:
                # Rising board: widen to four names near the weight cap
                # so exposure can match buy-and-hold.
                width = TOP_N + 1
                scale = min(1.02, scale * 1.02)
        chosen = [sym for value, sym in scored[:width] if value > 0.002]
        if not chosen and not self.started:
            chosen = [s for s in MAJORS if s in self.latest][:TOP_N]
        result = {}
        for sym in chosen:
            result[sym] = TARGET_WEIGHT * scale
        return result

    def stop_orders(self):
        orders = []
        for sym in sorted(self.positions):
            qty, cost = self.positions[sym]
            current = self.value(sym, qty)
            if cost > 0 and current > 0 and current < STOP_LOSS * cost:
                orders.append({
                    "side": "sell",
                    "client_id": self.next_id(),
                    "symbol": sym,
                    "qty": str(qty),
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                })
        return orders

    def decide(self, seq):
        if seq < self.warmup:
            return []
        stops = self.stop_orders()
        if stops:
            self.pending_buy = True
            return stops
        due = (not self.started) or self.pending_buy
        due = due or ((seq - self.warmup) % REBALANCE_EVERY == 0)
        if not due:
            return []
        target = self.targets()
        sells = []
        buys = []
        for sym in sorted(set(list(self.positions) + list(target))):
            want = int(target.get(sym, 0.0) * self.equity)
            have = self.held_value(sym)
            if have > want + self.equity // 100:
                qty, _cost = self.positions[sym]
                excess = have - want
                sell_qty = qty if want == 0 else max(1, qty * excess // have)
                if sell_qty > qty:
                    sell_qty = qty
                sells.append({
                    "side": "sell",
                    "client_id": self.next_id(),
                    "symbol": sym,
                    "qty": str(sell_qty),
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                })
            elif want > have + self.equity // 100:
                room = int(0.245 * self.equity) - have
                amount = min(want - have, room)
                if amount > 0:
                    buys.append((sym, amount))
        if sells:
            self.pending_buy = True
            self.started = True
            return sells[:16]
        orders = []
        budget = int(self.cash * 0.995)
        for sym, amount in buys:
            spend = min(amount, budget)
            if spend < 1000000:
                continue
            budget -= spend
            orders.append({
                "side": "buy",
                "client_id": self.next_id(),
                "symbol": sym,
                "notional_quote_units": str(spend),
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            })
        self.pending_buy = False
        self.started = True
        return orders[:16]


def main():
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            bot = Bot(msg)
        elif kind == "batch":
            if bot is None:
                raise SystemExit("batch before hello")
            bot.apply_batch(msg)
            orders = bot.decide(int(msg["seq"]))
            reply = {"type": "reply", "seq": msg["seq"], "orders": orders}
            out.write(json.dumps(reply, separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            break


if __name__ == "__main__":
    main()
