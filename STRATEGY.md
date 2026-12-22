# Strategy — Meridian Calm Momentum

## The scoring function decides the strategy

The race is scored with MPPM (manipulation-proof performance measure)
at gamma = 10. Compared with raw return, MPPM at that gamma heavily
penalizes variance and drawdown: a strategy that makes +0.1% smoothly
scores better than one that swings +3% / -2.8% to end at the same
place, and a deep drawdown is very hard to climb out of in score
terms even if the account recovers. With a $100,000 paper account,
the winning move is therefore not maximum return — it is a small,
positive, boring equity curve with as little downside wiggle as
possible.

Everything below follows from that one fact.

## Small size on purpose

- At most $4,000 notional per asset, $9,000 total exposure — under
  10% of the account even when fully deployed. A bad hour can only
  dent the equity curve, never crater it.
- Entries are staged in $2,000 tranches, so a signal that immediately
  fails costs half of what a full-size entry would.
- Take-profit at +0.25% and stop-loss at -0.18% from average entry.
  The stop is tighter than the target, and both are small enough that
  no single position can move the score much in either direction.

## Only trade when trend and momentum agree

Long only, and only when all three hold on five-minute Coinbase
candles: EMA9 above EMA21, price above EMA21, and positive one-hour
momentum. Requiring agreement filters out most sideways chop, where a
trend follower otherwise bleeds a little on every whipsaw — exactly
the slow variance MPPM punishes. When nothing agrees, the bot simply
holds cash; in this scoring system, flat is a position with a
perfectly smooth curve.

The one concession to activity: if fewer than 10 fills have happened
and no strong signal has appeared for 45 minutes, the bot may open a
single $600 micro-tranche in the best-momentum asset that still has
EMA9 above EMA21. That keeps the entry alive and generating fills
without meaningfully adding variance.

## Hard brakes

- Daily loss limit: realized P&L at or below -$60 → close everything,
  stop for the race. A capped small loss preserves most of the score;
  trading to "win it back" is how small losses become drawdowns.
- Profit lock: realized P&L at or above +$120 with at least 12 fills
  → close everything and stop. Once a smooth gain is banked, further
  trading mostly adds variance, which the score punishes more than
  the extra return rewards.
- Deadline flat: all positions closed 20 minutes before the deadline,
  so the final mark is cash, not an open position at the mercy of the
  last candles.

## Operational safety

Orders carry idempotent client order ids (`mf1.<commit8>.<n>`) with a
counter persisted across restarts, so network retries can never
double a fill. HTTP 429 responses are honored via Retry-After. Every
iteration is wrapped so one failed request or bad payload never kills
the bot, and an asset with a broken price feed is skipped rather than
traded on a guessed price.
