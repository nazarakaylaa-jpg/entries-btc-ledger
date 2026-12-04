# STRATEGY.md — BTC Ledger bot: "Calm Dip Buyer"

## The idea in one paragraph

Buy an asset only after it has dipped meaningfully below its own recent
average, in size, and get out on a fixed take-profit or a trailing stop.
Do almost nothing the rest of the time. The score is final BTC times
(1 − worst drawdown), so every trade has to earn its 0.3% fee twice over
(once in, once out) and every deep drawdown is punished directly; the
winning shape on the practice leaderboard is therefore 1–8 calm trades,
not churn. This bot makes 4 trades on the practice window.

## What the data said (practice window, 1–4 Dec 2026, 288 steps)

- All three assets rose 7–10% against BTC over the window, but the rise was
  not smooth: closes dip below their trailing 24h mean and then bounce.
  Measured on the practice data, a close below its 24h mean predicts a
  positive 24h forward return (correlation of dip vs forward return −0.40
  for ETH, −0.40 for SOL, −0.60 for RAY). Dip-buying is the edge; chasing
  green candles is not (the house momentum baseline scores 0.621 BTC after
  440 trades and 21% drawdown — fees eat it alive).
- ETH never dipped even 0.5% below its 24h mean in the whole window; SOL
  dipped past 2.00% once, RAY three times. So the dip bar cannot be set
  deep: at 2.25% the bot would have bought only RAY; at 3% it would not
  have traded at all. (Revision note, 4 Dec: the bar was raised 1.75% →
  2.00% after the sweep showed 2.00% scores higher — 1.0933 BTC vs
  1.0867 BTC — with a lower drawdown, 0.83% vs 0.87%.)
- Trend filters were tried and dropped: requiring close above EMA48 or
  EMA12 above EMA48 vetoed every single dip in the practice window
  (0 trades). A dip below the mean happens while price is below its slow
  average — that is what a dip is. No trend filter is used.

## The rules, exactly

Per asset, per 15-minute close (prices are exact integers in pBTC):

- **History:** keep the last 400 closes; trailing mean = mean of the last
  96 closes (24h). EMAs are still computed but unused (see above).
- **Buy** (only when holding nothing of the asset, no order pending, fewer
  than 2 positions open, and the cooldown after a sell has expired):
  `close < mean96 × (1 − 2.00%)`, sized at **50% of total holdings**.
  50% is deliberate: with two positions maximum, two 50% buys commit the
  whole ledger and no more; a 60% size would leave the second buy rejected
  for insufficient BTC (verified in the sweep).
- **Sell** (only when holding, nothing pending, held at least 4 steps):
  - take-profit: `close ≥ entry fill open × 1.10` (+10%), or
  - trailing stop: `close < peak close since entry × (1 − 3%)`.
  The trailing stop never fired on the practice window; it is a safety net
  for the final window, bounding a failed dip-buy to roughly −3% on that
  half of the ledger. Sell size is 100% of total holdings (closes the
  whole position; a sell asking for more than the position sells it all).
- **Cooldown:** 8 steps (2h) after a sell before re-buying the same asset,
  so a stop-out does not instantly re-enter the same falling asset.
- **Late-window relaxation:** an entry with no filled trade ranks below
  every entry that traded and takes no prize, so if no buy has filled by
  step 264 the dip bar lowers to 1.00%, and to 0.50% at step 276. It never
  fires once a buy has filled (it did not fire on the practice window).
  The steps sit late on purpose: relaxing at step 192 was tested and
  scored worse, because it pre-empted the real dip signal.
- **No buy on the first lines:** the bot needs 96 closes of history before
  its first signal. Blindly buying at the open was tested (INIT_BUY) and
  scored 1.010 BTC — far worse than waiting for the dip.

## What the bot tracks (a mirror of the replay's ledger)

The bot never sees its balance; it reconstructs it exactly with the same
integer formulas as the rules: BTC balance starts at 1,000,000,000,000
pBTC; a buy decided on a line fills at the next candle's open of that
asset (`qty = floor(floor(spend × 9970/10000) × 10^12 / open)`), a sell
fills the same way (`proceeds = floor(floor(qty × open / 10^12) × 9970 /
10000)`); an order whose asset has no candle at the next step is rejected
and the bot retries from a clean state. A pending order whose fill step
has already passed without any candle for that asset is cleared as soon
as a later line arrives, so it cannot block a position slot forever
(verified by a synthetic feed-gap test; never fires on the practice
window, where no candle is missing). Total holdings E = BTC + Σ
positions at latest close, and buy/sell sizes are computed on that E, so
the bot's percentages match the grader's. All arithmetic is integer; there
is no float, no randomness, no clock, no network, no file I/O — two runs
on the same input give byte-identical decisions.

## Practice result (exact replay of the house rules)

| | score (pBTC) | final BTC | worst drawdown | trades |
|---|---|---|---|---|
| This bot | 1,093,336,359,210 | 1.102466122766 | 0.8281% | 4 |
| Hold (never trades) | 1,000,000,000,000 | 1.000000000000 | 0% | 0 |
| Momentum baseline (house) | 620,892,344,722 | 0.787967223127 | 21.2032% | 440 |

Practice trades: buy SOL 50% at step 221, buy RAY 50% at step 221, sell
RAY at step 248 (+10% take-profit), sell SOL at step 268 (+10%
take-profit). Fees paid: 6,317,350,421 pBTC. Zero rejected orders.

Practice rank-1 on the live dev leaderboard is 1,081,466,829,561 pBTC, so
this bot's practice score would sit above it — but the practice window is
one 3-day sample and the final window (11–14 Dec) is unseen data. The
parameters were therefore chosen on plateaus, not spikes: DIP 1.50–2.00%,
mean window 96–144, take-profit 10–12% and trailing stop 3–8% all score
within ~2% of each other, while the rejected alternatives (trend filters,
blind first-line buys, 60% sizing, mean-reversion exits) score clearly
worse. The main risk is a final window with no 2.00% dip at all; the
late-window relaxation is the answer to that, and the trailing stop is the
answer to a dip that keeps falling.

## Files

- `main.py` — the bot (Python 3.13 stdlib only, reads stdin, writes stdout).
- `README.md` — how to run it.
