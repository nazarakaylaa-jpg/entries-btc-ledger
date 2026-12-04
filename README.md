# BTC Ledger bot — "Calm Dip Buyer"

Entry for make.fun competition
`u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4`
("BTC Ledger: Trade 14 Assets, Keep the Most BTC").

The bot starts with 1 BTC of paper money and trades ETH, SOL and RAY
against BTC on 15-minute candles. It buys only when an asset's close has
dipped at least 1.75% below its trailing 24-hour mean, 50% of total
holdings per buy, at most two positions at once, and exits on a +10%
take-profit or a 3% trailing stop. See `STRATEGY.md` for the full reasoning
and the practice-window numbers.

## Run

```sh
python3 -P -s main.py < candles.jsonl
```

One JSON candle line in on stdin, one JSON decision out on stdout, flushed,
until EOF. Python 3.13 standard library only; no network, no files, no
randomness, integer arithmetic only — two runs on the same input give
byte-identical decisions.

## Practice result (exact replay of the house rules, 1–4 Dec 2026)

- Score: **1,086,729,325,140 pBTC**
- Final BTC: **1.096275081719**
- Worst drawdown: **0.8707%**
- Trades: **4** (buy RAY step 219, buy SOL step 220, sell RAY step 248,
  sell SOL step 268), zero rejected orders

Baselines on the same window: hold 1,000,000,000,000 pBTC (0 trades);
house momentum baseline 620,892,344,722 pBTC (440 trades, 21.20% drawdown).

## License

MIT — see `LICENSE`.
