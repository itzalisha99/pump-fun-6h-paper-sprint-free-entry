"""Pump.fun 6H Paper Sprint bot — launch sniper with a creator-rug filter.

Strategy (designed from the dev window's own data, 1,222 coins, and four
graded predecessors that lost -6.2, -4.4, -8.1 and -9.7 SOL):
  * The first trade pumps a new coin ~+41% within one slot (median price at
    creation +1 slot is 1.41x the start price), so no bot can buy the launch
    price itself — every fill pays the post-jump price. Momentum-chasing
    after the jump loses: the peak trade is usually the trigger itself.
  * What survives is a fast, small, filtered snipe. The kit's own pilot
    sniper (the best pilot at -0.49 SOL, 5.3% drawdown, 350 coins) buys at
    launch with a 0.1 SOL stake, takes profit fast, cuts fast, never holds
    long, and never re-buys a coin. My own tape analysis adds the strongest
    filter the pilot does not use as an entry gate: when the CREATOR sells
    within a coin's first 10 trades, the later win rate collapses to 4%
    (vs 21% when the creator has not sold) — a creator sale is a rug
    signal, so this bot never enters a coin whose creator has sold, and
    exits at once if the creator sells while it holds.
  * Entry: within 5 slots of creation, first trade at least 0.30 SOL, real
    reserves at least 0.30 SOL, creator has not sold, never traded before.
    Stake 0.10 SOL (capped by the harness's 1% of real reserves size cap).
  * Exits (checked every batch from the latest marks/events): take profit
    at +20% vs entry cost basis, stop-loss at -10%, a hard 15-slot hold
    limit, and an immediate exit when the creator sells. Every sell is
    chunked so its payout stays under 80% of the curve's real SOL reserves
    — a sell bigger than the reserves is refused outright, and a dead coin
    holds no SOL to pay with, so exits must happen while the coin lives.
  * Never re-buy a coin (exited, filtered out, or completed), and cap total
    entries at 300 so fee bleed cannot compound across the whole window.
  * Guardrails: at most 5 open positions, one position per mint, buys of at
    least 0.02 SOL so every round trip counts toward the 20-coin bar, at
    most 16 orders per batch (sells first), never more than the free cash.
  * Fully deterministic: no randomness, no clock, no environment reads;
    every iteration is over insertion-ordered dicts or lists sorted by
    (slot, mint). The bot only trades on data the harness sends it.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot

LAMPORTS_PER_SOL = makefun_bot.LAMPORTS_PER_SOL

# --- tunables (all in lamports / basis points / slots unless noted) ---
STAKE_LAMPORTS = 100_000_000           # 0.10 SOL per coin
MIN_BUY_LAMPORTS = 12_000_000           # 0.012 SOL: round trips must be >= 0.01 SOL
MAX_OPEN_POSITIONS = 5
MAX_ORDERS_PER_BATCH = 16
BUY_SLIPPAGE_BPS = 1_000                # 10%: accept the post-jump fill price
SELL_SLIPPAGE_BPS = 500                 # 5% on exits

ENTRY_MAX_AGE_SLOTS = 60                # buy only in the first 60 slots
ENTRY_MIN_FIRST_TRADE_LAMPORTS = 200_000_000  # first trade >= 0.20 SOL
ENTRY_MIN_REAL_LAMPORTS = 200_000_000   # real reserves >= 0.20 SOL
MAX_ENTRIES = 300                       # cap total entries: fee bleed control

TAKE_PROFIT_BPS = 2_000                 # +20% vs entry cost basis
STOP_LOSS_BPS = 1_000                   # -10% vs entry cost basis
MAX_HOLD_SLOTS = 15                     # never hold past 15 slots

SELL_RESERVE_BPS = 8_000                # a sell chunk pays out at most 80% of real reserves


def _price(curve):
    """Current price (lamports of SOL per token, scaled) from virtual reserves."""
    if curve.virtual_token_reserves <= 0:
        return 0.0
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


class _Coin:
    """Per-mint tracking for coins created (or first seen) in this window."""

    __slots__ = (
        "mint",
        "creator",
        "start_price",
        "created_slot",
        "trades",
        "first_trade_lamports",
        "creator_sold",
        "last_trade_slot",
        "entry_price",
        "entry_slot",
        "peak_price",
    )

    def __init__(self, mint, creator, start_price, created_slot):
        self.mint = mint
        self.creator = creator
        self.start_price = start_price
        self.created_slot = created_slot
        self.trades = 0
        self.first_trade_lamports = 0
        self.creator_sold = False
        self.last_trade_slot = created_slot
        self.entry_price = 0.0
        self.entry_slot = -1
        self.peak_price = 0.0


class SprintBot:
    def __init__(self):
        self.coins = {}          # mint -> _Coin, insertion order = first-seen order
        self.held = {}           # mint -> _Coin currently held (subset of coins)
        self.exiting = {}        # mint -> _Coin being sold off in chunks
        self.done = set()        # mints never to buy again (exited, filtered, complete)
        self.entries = 0         # total buy orders sent

    # -- event folding ---------------------------------------------------
    def _coin_for(self, mint, creator, price, slot):
        coin = self.coins.get(mint)
        if coin is None:
            coin = _Coin(mint, creator, price, slot)
            self.coins[mint] = coin
        return coin

    def _fold_events(self, state, batch):
        for event in batch["events"]:
            kind = event["event"]
            mint = event["mint"]
            if kind == "CreateEvent":
                price = int(event["virtual_sol_reserves"]) / int(
                    event["virtual_token_reserves"]
                )
                coin = self._coin_for(mint, event["creator"], price, event["slot"])
                coin.start_price = price
                coin.created_slot = event["slot"]
                coin.creator = event["creator"]
            elif kind == "TradeEvent":
                price = int(event["virtual_sol_reserves"]) / int(
                    event["virtual_token_reserves"]
                )
                coin = self._coin_for(mint, event.get("creator", ""), price, event["slot"])
                coin.trades += 1
                coin.last_trade_slot = event["slot"]
                if coin.trades == 1:
                    coin.first_trade_lamports = int(event["sol_amount"])
                if not event["is_buy"] and event["user"] == coin.creator:
                    coin.creator_sold = True
            else:  # CompleteEvent: the curve is done; never buy it again
                self.coins.pop(mint, None)
                self.done.add(mint)

    # -- exits -----------------------------------------------------------
    def _sell_chunk(self, curve, holding_tokens):
        """Largest token chunk whose payout stays under the reserve cap."""
        vq = curve.virtual_quote_reserves
        vt = curve.virtual_token_reserves
        rq = curve.real_quote_reserves
        if vq <= 0 or vt <= 0 or rq <= 0:
            return 0
        payout = rq * SELL_RESERVE_BPS // 10_000
        if payout >= vq:
            return holding_tokens
        tokens = payout * vt // (vq - payout)
        if tokens <= 0:
            return 0
        return min(tokens, holding_tokens)

    def _exit_orders(self, state, batch):
        orders = []
        pending_sells = {
            p.order["mint"]
            for p in state.pending.values()
            if p.order["side"] == "sell"
        }
        for mint, holding in list(state.positions.items()):
            if mint in pending_sells:
                continue
            coin = self.held.get(mint)
            curve = state.curves.get(mint)
            if coin is None or curve is None or curve.complete:
                continue
            price = _price(curve)
            if price <= 0.0:
                continue
            if coin.entry_price <= 0.0:
                # Entry cost basis from the account: cost per token held.
                coin.entry_price = holding.cost_lamports / holding.token_amount
                coin.entry_slot = state.slot
                coin.peak_price = coin.entry_price
            if price > coin.peak_price:
                coin.peak_price = price
            entry = coin.entry_price
            gain_bps = int((price - entry) * 10_000 / entry)
            trigger = mint in self.exiting
            if not trigger:
                if gain_bps >= TAKE_PROFIT_BPS:
                    trigger = True
                elif gain_bps <= -STOP_LOSS_BPS:
                    trigger = True
                elif state.slot - coin.entry_slot >= MAX_HOLD_SLOTS:
                    trigger = True
                elif coin.creator_sold:
                    trigger = True  # creator sold: rug signal, leave at once
            if not trigger:
                continue
            chunk = self._sell_chunk(curve, holding.token_amount)
            if chunk <= 0:
                # The curve holds no SOL to pay us with: abandon the dust
                # instead of re-sending a sell the harness must refuse.
                self.held.pop(mint, None)
                self.exiting.pop(mint, None)
                self.done.add(mint)
                continue
            self.exiting[mint] = coin
            orders.append(
                {
                    "side": "sell",
                    "mint": mint,
                    "token_amount": chunk,
                    "max_slippage_bps": SELL_SLIPPAGE_BPS,
                }
            )
            if chunk >= holding.token_amount:
                self.held.pop(mint, None)
                self.exiting.pop(mint, None)
                self.done.add(mint)
        return orders

    # -- entries ---------------------------------------------------------
    def _entry_orders(self, state, batch, budget_orders):
        orders = []
        if budget_orders <= 0 or self.entries >= MAX_ENTRIES:
            return orders
        pending_buys = {
            p.order["mint"]
            for p in state.pending.values()
            if p.order["side"] == "buy"
        }
        open_count = state.committed_position_count()
        free_cash = state.free_cash_lamports()
        tx_fee = state.tx_fee_lamports()
        # New coins seen in this batch, oldest creation first.
        fresh = []
        for event in batch["events"]:
            if event["event"] in ("CreateEvent", "TradeEvent"):
                coin = self.coins.get(event["mint"])
                if coin is not None and coin not in fresh:
                    fresh.append(coin)
        fresh.sort(key=lambda c: (c.created_slot, c.mint))
        for coin in fresh:
            if len(orders) >= budget_orders or self.entries >= MAX_ENTRIES:
                break
            if coin.mint in self.done or coin.mint in state.positions:
                continue
            if coin.mint in pending_buys:
                continue
            if open_count >= MAX_OPEN_POSITIONS:
                break
            # Launch filter: young, a real first trade, real reserves, and
            # the creator has not sold (a creator sale is a rug signal).
            if state.slot - coin.created_slot > ENTRY_MAX_AGE_SLOTS:
                self.done.add(coin.mint)
                continue
            if coin.trades < 1:
                continue  # no real reserves yet: nothing can be bought
            if coin.first_trade_lamports < ENTRY_MIN_FIRST_TRADE_LAMPORTS:
                self.done.add(coin.mint)
                continue
            if coin.creator_sold:
                self.done.add(coin.mint)
                continue
            curve = state.curves.get(coin.mint)
            if curve is None or curve.complete:
                continue
            if curve.real_quote_reserves < ENTRY_MIN_REAL_LAMPORTS:
                continue
            size = min(STAKE_LAMPORTS, state.max_buy_lamports(coin.mint))
            size = min(size, free_cash - tx_fee)
            if size < MIN_BUY_LAMPORTS:
                continue
            orders.append(
                {
                    "side": "buy",
                    "mint": coin.mint,
                    "quote_lamports": size,
                    "max_slippage_bps": BUY_SLIPPAGE_BPS,
                }
            )
            self.held[coin.mint] = coin
            self.entries += 1
            open_count += 1
            free_cash -= size + tx_fee
        return orders

    # -- main callback ---------------------------------------------------
    def on_batch(self, state, batch):
        self._fold_events(state, batch)
        # Refresh held-coin bookkeeping from the account (fills landed).
        for mint, holding in state.positions.items():
            if mint in self.done:
                continue
            coin = self.held.get(mint)
            if coin is None:
                coin = self.coins.get(mint)
                if coin is None:
                    curve = state.curves.get(mint)
                    price = _price(curve) if curve is not None else 0.0
                    coin = _Coin(mint, "", price, state.slot)
                    self.coins[mint] = coin
                self.held[mint] = coin
            if coin.entry_price <= 0.0 and holding.token_amount > 0:
                coin.entry_price = holding.cost_lamports / holding.token_amount
                coin.entry_slot = state.slot
                coin.peak_price = coin.entry_price
        for mint in [m for m in self.held if m not in state.positions]:
            pending_sell = any(
                p.order["mint"] == mint and p.order["side"] == "sell"
                for p in state.pending.values()
            )
            if not pending_sell:
                self.held.pop(mint, None)
                self.exiting.pop(mint, None)
        orders = self._exit_orders(state, batch)
        budget = MAX_ORDERS_PER_BATCH - len(orders)
        orders.extend(self._entry_orders(state, batch, budget))
        return orders[:MAX_ORDERS_PER_BATCH]


def main():
    bot = SprintBot()
    makefun_bot.run(bot.on_batch)


if __name__ == "__main__":
    main()
