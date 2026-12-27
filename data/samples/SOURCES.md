# Sources of the sample data

## Trades and FIX log: synthetic

`demo_executions.csv`, `demo_round_trips.json`, `demo_with_errors.csv`, and `demo_orders.fix` are **invented** by `scripts/make_demo_data.py`. No real person or account traded them. No openly licensed dataset of real equity executions or equity FIX logs was found on Kaggle, Hugging Face, or GitHub (searched in December 2026).

- The fills are placed near real market prices, so slippage and timing can be calculated.
- The random seed is 1. It was chosen because one strategy gains and one loses, which shows more in a demo. The results say nothing about real trading.
- The errors in `demo_with_errors.csv` and the damaged and repeated messages in `demo_orders.fix` are deliberate.

## Prices: public sample

`market/*.csv` and `market/*.csv.gz` are cut from these Kaggle datasets by `scripts/prepare_sample_market_data.py`:

- https://www.kaggle.com/datasets/yug201/aapl-price-dataset-all-timeframe
- https://www.kaggle.com/datasets/yug201/msft-price-dataset-all-timeframe
- https://www.kaggle.com/datasets/yug201/tsla-price-dataset-all-timeframe

The uploader marks them CC0 (public domain) and names IC Markets, a broker, as the source of the prices. Whether the uploader was allowed to publish the broker's prices could not be confirmed. Use them for this demo only.

| | Daily | One minute |
|---|---|---|
| AAPL, TSLA | 2024-03-01 to 2025-03-07 | 2025-01-06 to 2025-03-07 |
| MSFT | the same, and 2019-10-01 to 2020-06-30 | the same |

What to know about them:

- They are a broker's prices, not official exchange prices, and have no volume.
- The first and last five minutes of each session are missing.
- The original times are New York time plus five hours all year, not UTC. The script corrects this. The correction was checked against nine price jumps at 14:00 on Federal Reserve days.
- AAPL and TSLA are not adjusted for their splits of 31 August 2020, so only ranges without a split are used.

## Research papers

Licences and links are in [`../research/catalogue.yaml`](../research/catalogue.yaml).
