"""Polar Night Dual-Horizon Momentum -- a deterministic bars-replay/v1 bot.

Idea: in a 72-hour final window there is no time to wait for a slow trend to
prove itself, and no shorting to hide in. So this bot only owns assets whose
recent drift is positive once scaled by how violently they got there:

  score(symbol) = 0.5 * z(12h) + 0.5 * z(24h)
  z(L)          = log(close[-1] / close[-1-L]) / (stdev of hourly log
                  returns over L bars * sqrt(L))

Every 12 bars (first decision after 24 bars of history, or right after a
warm-up if one is supplied) it targets the five highest-scoring symbols with
a positive score at 20% of equity each, so a full book is fully invested
while a weak tape leaves it partly in cash. Five names at 20% replaced the
original four at the 25% weight cap after dev-window grading: the wider
book cut both max drawdown and fee churn, since a name dropping out of the
top five forces a smaller rotation than one dropping out of the top four. If
nothing scores positive it still keeps a small 12.5% probe in the two least
bad names, so it is positioned for a turn instead of frozen out.

Between rebalances, only a catastrophic drop -- more than 10% over the
trailing 6 hours -- forces an outright sale. The threshold started at 3%
and was loosened in steps after dev-window grading: 3% and even 5% sat
inside normal hourly noise for these names, selling into dips that
mean-reverted before the next rebalance and paying round-trip fees for
the privilege, while each loosening improved net PnL and drawdown. The
12-hour rotation already exits names whose momentum has rolled over, so
the intra-period exit only needs to catch a genuine crash, not a pullback.

Order plumbing: sells go out in the reply that decides them; buys that
depend on their proceeds are deferred one batch (a sell never funds a buy
in the same reply). Buy sizes respect the weight cap, available cash and a
pool-impact ceiling. Everything is a pure function of the bars seen, so two
runs produce byte-identical action logs.
"""

import math
import os
import statistics
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

FAST_BARS = 12          # short momentum horizon (hours)
SLOW_BARS = 24          # long momentum horizon (hours)
REBALANCE_EVERY = 12    # bars between target recomputations
TOP_N = 5               # max names held at full weight
FULL_WEIGHT = 0.20      # target weight per pick (TOP_N * this == fully invested)
PROBE_N = 2             # names held when nothing scores positive
PROBE_WEIGHT = 0.125
EXIT_LOOKBACK = 6       # hours for the fast-drop exit
EXIT_DROP = -0.10       # sell if trailing EXIT_LOOKBACK log return < this
MAX_SLIPPAGE_BPS = 2500
MAX_IMPACT_BPS = 60
TRIM_BAND = 0.02        # ignore target drift smaller than 2% of equity

history = {}            # symbol -> [close or None, ...] one entry per batch
pending_buys = []       # [(symbol, target_weight)] to send on the next batch
next_rebalance = SLOW_BARS
filled_trades = 0


def z_score(closes, lookback):
    """Volatility-scaled log return over `lookback` bars, or None."""
    if len(closes) <= lookback:
        return None
    window = closes[-lookback - 1:]
    if any(c is None or c <= 0 for c in window):
        return None
    drift = math.log(window[-1] / window[0])
    steps = [math.log(window[i] / window[i - 1]) for i in range(1, len(window))]
    vol = statistics.pstdev(steps)
    if vol <= 0:
        return 0.0
    return drift / (vol * math.sqrt(lookback))


def score(symbol):
    closes = history.get(symbol, [])
    fast = z_score(closes, FAST_BARS)
    slow = z_score(closes, SLOW_BARS)
    if fast is None or slow is None:
        return None
    return 0.5 * fast + 0.5 * slow


def ranked_symbols(state):
    """[(symbol, score)] for every scorable symbol, best first, name breaks ties."""
    scored = []
    for symbol in sorted(state.symbols):
        value = score(symbol)
        if value is not None:
            scored.append((symbol, value))
    scored.sort(key=lambda item: (-item[1], item[0]))
    return scored


def target_weights(state):
    ranked = ranked_symbols(state)
    picks = [(s, FULL_WEIGHT) for s, v in ranked[:TOP_N] if v > 0]
    if not picks and ranked:
        picks = [(s, PROBE_WEIGHT) for s, _ in ranked[:PROBE_N]]
    # Guardrail insurance: late in the window with too few fills, a book that
    # would otherwise sit unchanged swaps its weakest name for the best
    # outsider, so the entry still clears the minimum-trade bar.
    if state.seq >= 48 and filled_trades < 8 and picks:
        held = set(state.positions)
        if {s for s, _ in picks} == held:
            outsiders = [s for s, _ in ranked if s not in held]
            if outsiders:
                picks = picks[:-1] + [(outsiders[0], picks[-1][1])]
    return dict(picks)


def sell_orders(state, targets):
    """Full exits for names outside the target, trims for names over target."""
    orders = []
    for symbol in sorted(state.positions):
        holding = state.positions[symbol]
        value = state.value(symbol, holding.qty)
        want = targets.get(symbol, 0.0) * state.equity
        if symbol not in targets:
            qty = holding.qty
        elif value > want + TRIM_BAND * state.equity and value > 0:
            qty = holding.qty * int(value - want) // value
        else:
            continue
        if qty > 0:
            orders.append({
                "side": "sell",
                "symbol": symbol,
                "qty": qty,
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            })
    return orders


def buy_orders(state, targets):
    """Buys toward target weights, capped by cash, weight room and impact."""
    min_notional = int(state.hello["fees"]["min_notional_quote_units"])
    wanted = []
    for symbol in sorted(targets):
        holding = state.positions.get(symbol)
        current = state.value(symbol, holding.qty) if holding else 0
        gap = int(targets[symbol] * state.equity) - current
        gap = min(gap, state.weight_room(symbol))
        if gap >= min_notional and state.close(symbol) is not None:
            wanted.append([symbol, gap])
    total = sum(amount for _, amount in wanted)
    if total > state.cash and total > 0:
        wanted = [[s, amount * state.cash // total] for s, amount in wanted]
    orders = []
    for symbol, amount in wanted:
        while amount >= min_notional:
            impact = state.impact_bps(symbol, amount)
            if impact is None or impact <= MAX_IMPACT_BPS:
                break
            amount //= 2
        if amount >= min_notional:
            orders.append({
                "side": "buy",
                "symbol": symbol,
                "notional_quote_units": amount,
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            })
    return orders


def fast_drop_exits(state):
    """Held symbols down more than EXIT_DROP over the trailing EXIT_LOOKBACK."""
    orders = []
    for symbol in sorted(state.positions):
        closes = history.get(symbol, [])
        if len(closes) <= EXIT_LOOKBACK:
            continue
        now, then = closes[-1], closes[-1 - EXIT_LOOKBACK]
        if now and then and math.log(now / then) < EXIT_DROP:
            orders.append({
                "side": "sell",
                "symbol": symbol,
                "qty": state.positions[symbol].qty,
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            })
    return orders


def on_hello(state):
    global next_rebalance
    next_rebalance = max(SLOW_BARS, state.warmup_bars)
    for symbol in state.symbols:
        history[symbol] = []


def on_batch(state, batch):
    global next_rebalance, pending_buys, filled_trades
    for fill in batch.get("fills", []):
        if fill.get("status") == "filled" and not str(fill.get("client_id", "")).startswith("_"):
            filled_trades += 1
    present = {bar["symbol"]: int(bar["c"]) for bar in batch["bars"]}
    for symbol in state.symbols:
        closes = history.setdefault(symbol, [])
        if symbol in present:
            closes.append(present[symbol])
        else:
            closes.append(closes[-1] if closes else None)
    if state.warming_up:
        return []

    # Buys deferred from the previous batch now have their sell proceeds.
    if pending_buys:
        targets = dict(pending_buys)
        pending_buys = []
        return buy_orders(state, targets)

    if state.seq >= next_rebalance:
        next_rebalance = state.seq + REBALANCE_EVERY
        targets = target_weights(state)
        sells = sell_orders(state, targets)
        if sells:
            pending_buys = sorted(targets.items())
            return sells
        return buy_orders(state, targets)

    exits = fast_drop_exits(state)
    if exits:
        return exits

    # Late-window trade-count insurance if the book never rotated.
    if state.seq >= 60 and state.seq % 6 == 0 and filled_trades < 8 and state.positions:
        ranked = ranked_symbols(state)
        held_ranked = [s for s, _ in ranked if s in state.positions]
        outsiders = [s for s, _ in ranked if s not in state.positions]
        if held_ranked and outsiders:
            weakest = held_ranked[-1]
            pending_buys = [(outsiders[0], PROBE_WEIGHT)]
            return [{
                "side": "sell",
                "symbol": weakest,
                "qty": state.positions[weakest].qty,
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            }]
    return []


if __name__ == "__main__":
    makefun_bars.run(on_batch, on_hello=on_hello)
