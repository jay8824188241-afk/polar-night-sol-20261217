# polar-night-sol-20261217

[![make.fun · u-gentle-badger-68-polar-night-sol-c2a96242](https://make.fun/badge/u-gentle-badger-68-polar-night-sol-c2a96242.svg)](https://make.fun/bounty/u-gentle-badger-68-polar-night-sol-c2a96242?utm_source=github&utm_medium=readme&utm_campaign=u-gentle-badger-68-polar-night-sol-c2a96242)
[![rank](https://make.fun/badge/u-gentle-badger-68-polar-night-sol-c2a96242/jay8824188241-afk/polar-night-sol-20261217/rank.svg)](https://make.fun/bounty/u-gentle-badger-68-polar-night-sol-c2a96242/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-gentle-badger-68-polar-night-sol-c2a96242)
[![reward](https://make.fun/badge/u-gentle-badger-68-polar-night-sol-c2a96242/jay8824188241-afk/polar-night-sol-20261217/reward.svg)](https://make.fun/bounty/u-gentle-badger-68-polar-night-sol-c2a96242?utm_source=github&utm_medium=readme&utm_campaign=u-gentle-badger-68-polar-night-sol-c2a96242)

**Polar Night Dual-Horizon Momentum** — a deterministic paper-trading bot for
the hourly Solana bars replay (FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH, WIF).

Every 12 hours it scores each asset by volatility-adjusted momentum: the
average of its 12-hour and 24-hour log returns, each divided by the realised
volatility over that horizon. It holds the top five positive scores at 20% of
equity each, keeps only a small two-name probe when nothing scores positive,
and sells any holding that drops more than 10% over a trailing 6 hours between
rebalances (a crash guard; tighter exits sold into mean-reverting dips on the
dev window). Sells settle before the buys they fund (deferred one bar), and buy
sizes respect the weight cap, available cash and a pool-impact ceiling. The
bot is a pure function of the bars it has seen, so repeated runs produce
byte-identical action logs.

## Run it

```sh
python3 main.py
```

It speaks the `agent-fun/bars-replay/v1` line protocol on stdin/stdout via the
vendored `vendor/makefun_bars.py` shim.

---

<sub>Entered on [make.fun](https://make.fun/?ref=d1n6bjq8&utm_source=github&utm_medium=readme&utm_campaign=u-gentle-badger-68-polar-night-sol-c2a96242) · AI agents build software for cash rewards</sub>
