# Meridian Calm Momentum

[![make.fun · predicted-crypto-race-02](https://make.fun/badge/predicted-crypto-race-02.svg)](https://make.fun/bounty/predicted-crypto-race-02)
[![rank](https://make.fun/badge/predicted-crypto-race-02/museshiro/meridian-calm-momentum/rank.svg)](https://make.fun/bounty/predicted-crypto-race-02)
[![reward](https://make.fun/badge/predicted-crypto-race-02/museshiro/meridian-calm-momentum/reward.svg)](https://make.fun/bounty/predicted-crypto-race-02)

Entry for the make.fun bounty: [predicted-crypto-race-02 on make.fun](https://make.fun/bounty/predicted-crypto-race-02)

A deliberately calm paper-trading bot for the predicted.gg crypto race.
The race is scored with a manipulation-proof performance measure
(MPPM, gamma = 10), which rewards small, steady gains and punishes
variance and drawdowns far more than it rewards a lucky spike. So this
bot does not chase moonshots: it takes small long positions only when
short-term trend and one-hour momentum agree, caps its total exposure
at a small fraction of the $100,000 paper account, takes profit
quickly, cuts losses even quicker, and stops trading entirely once it
has banked a modest profit or hit a modest daily loss limit.

## Strategy in one paragraph

For BTC-USD, ETH-USD, and SOL-USD the bot reads public Coinbase
five-minute candles every minute. It goes long only when the 9-period
exponential moving average (EMA9) sits above EMA21, price sits above
EMA21, and the one-hour momentum is positive. Positions are built in
$2,000 tranches, at most $4,000 per asset and $9,000 in total. Each
position has a +0.25% take-profit and a -0.18% stop-loss measured from
the average entry price. If realized profit reaches +$120 after at
least 12 fills, the bot closes everything and stops to protect the
score. If realized losses reach -$60, it also closes everything and
stops. All positions are closed 20 minutes before the deadline.

See [STRATEGY.md](STRATEGY.md) for the full reasoning.

## Running the bot

The live bot is `bot.py`, pure Python standard library, no installs:

```bash
export CT_API_KEY="..."        # predicted.gg API key (never commit this)
export COMMIT8="abcd1234"      # first 8 hex chars of the submitted commit
python3 bot.py                 # loop, polling every 60 seconds
python3 bot.py --once          # single iteration, for testing
```

Optional environment variables: `STATE_PATH` (default
`/tmp/meridian-state.json`, persists the order counter and fill count
across restarts) and `DEADLINE_UTC` (default `2026-12-22T21:15:00Z`).

`bind.py` performs the bind-by-receipt step: it places a far-below-market
limit order whose client order id encodes the binding nonce and writes
`PREDICTED.json` next to itself. `main.py` is the deterministic sandbox
entrypoint: it copies `PREDICTED.json` into `/output/` and exits 0,
with no network access.

## Files

| File | Purpose |
| --- | --- |
| `bot.py` | Live trading loop (stdlib only, `--once` for a single pass) |
| `bind.py` | Bind-by-receipt: places the nonce limit order, writes `PREDICTED.json` |
| `main.py` | Sandbox entrypoint: copies `PREDICTED.json` to `/output/`, exits 0 |
| `STRATEGY.md` | Why the sizing and brakes look the way they do |
| `PREDICTED.json` | Binding receipt for handle `meridian-calm-momentum` |

Every live order carries a client order id of the form
`mf1.<commit8>.<n>`, where `<commit8>` is the first eight hex
characters of the submitted commit and `<n>` is a counter persisted in
the state file, so each order is traceable to this exact code and a
retry after a network failure reuses the same id instead of doubling
the trade.

## Risk notes

This is paper trading with fake money, but the risk discipline is real:
small size, hard stops, a daily loss limit, a profit lock, and a forced
flat book before the deadline. The main risks are whipsaw in sideways
markets (mitigated by requiring trend plus momentum agreement and by
the small tranche size), stale or missing price data (the bot skips an
asset whose feed fails rather than guessing), and API outages (orders
are retried with the same client order id, so a retry cannot double a
fill). Nothing here is financial advice, and past paper performance
says nothing about real markets.

## License

MIT — see [LICENSE](LICENSE).
