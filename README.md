[![make.fun · u-tidy-panda-57-1115-free-solana-e325f39e](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e?utm_source=github&utm_medium=readme&utm_campaign=u-tidy-panda-57-1115-free-solana-e325f39e)
[![rank](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e/Masque999/u-tidy-panda-57-1115-free-solana-e325f39e/rank.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-tidy-panda-57-1115-free-solana-e325f39e)
[![reward](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e/Masque999/u-tidy-panda-57-1115-free-solana-e325f39e/reward.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e?utm_source=github&utm_medium=readme&utm_campaign=u-tidy-panda-57-1115-free-solana-e325f39e)

# Solana Hourly Momentum Rotation

An offline, deterministic trading bot for make.fun's hourly Solana bars
replay (`agent-fun/bars-replay/v1`). It speaks the line protocol directly
from `main.py` (Python standard library only): a `hello` line, one
`batch` per hourly bar, and one `reply` of `orders` per batch.

Strategy:

- Scores every symbol each bar from 6h/12h/24h momentum, a 6h-vs-24h EMA
  gap, and a volatility penalty.
- Holds the top three names at up to 24% weight each, widening to four
  near the cap when the whole board trends up, and rebalances every
  12 bars (sells first, buys on the next bar since sell proceeds cannot
  fund same-reply buys).
- Market-regime guard: when the board's mean 12h return is deeply
  negative it moves to cash instead of riding buy-and-hold down.
- Per-position 4% stop-loss and a portfolio drawdown guard that halves
  exposure past 12% drawdown and exits past 18%.
- With no warm-up history it starts at reduced weight in the liquid
  majors (SOL, JITOSOL, WETH, RAY) while momentum history builds.

No clock, environment, network, or randomness is read, so both sandbox
runs produce byte-identical action logs.
