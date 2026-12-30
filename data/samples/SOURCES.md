# Sources of the sample data

## Trades and FIX log: invented

`demo_executions.csv`, `demo_round_trips.json`, `demo_with_errors.csv`, and `demo_orders.fix` are **invented**. No real person or account traded them, and the brokers and the trader do not exist. No openly licensed records of real trades from August to December 2026 were found on Kaggle, Hugging Face, or GitHub (searched in December 2026).

`scripts/make_demo_data.py` writes the four files from the list of orders in `plan/orders.csv`. The list was made like this:

- **Stocks and times** are chosen at random (seed 203), along a story for each strategy. An idea was kept only when the real prices afterwards gave the result that its story needs. So the results use knowledge of the future. They say nothing about real trading or about these stocks.
- **Prices** are invented near the real market. Each order starts from the middle between the bid and the ask of its second, and pays an invented part of the spread, which depends on its broker. The bid and ask prices came from a free Alpaca account. They may not be passed on and are not in this repository.
- **Fees** are 0.35 USD for each fill and 0.0035 USD for each share.
- The errors in `demo_with_errors.csv` and the damaged and repeated messages in `demo_orders.fix` are deliberate.

## Prices: public sample

`market/prices.zip` holds real prices only. Git ignores it, because it is replaced from time to time: `scripts/prepare_sample_market_data.py` makes a new one (see "Demo prices" in `README.md`). It cuts the prices from two Kaggle datasets of the same publisher:

- https://www.kaggle.com/datasets/benjaminpo/finance-dataset (daily prices; the file of 30 December 2026 is from version 116)
- https://www.kaggle.com/datasets/benjaminpo/finance-dataset-intraday (prices of one, two, and five minutes; from version 86)

The publisher marks both CC0-1.0 (public domain) and adds: "Underlying quotes come from Yahoo Finance; use of this dataset should comply with Yahoo's terms of use." Whether the publisher was allowed to pass on Yahoo's prices could not be confirmed. Use them for this demo only.

| 67 symbols | |
|---|---|
| Large US companies | AAPL, AMD, AMZN, AVGO, BA, BAC, CAT, COIN, COST, CRM, CVX, DAL, DIS, FCX, GOOGL, GS, HD, HOOD, INTC, JNJ, JPM, KO, LLY, META, MRNA, MSFT, NEE, NEM, NFLX, NKE, NVDA, PLD, PLTR, TSLA, UBER, UNH, V, VST, WMT, XOM |
| Smaller companies | BOOT, CAKE, CALM, HIMS, PLAB, SFM, SHAK, UFPT, UPST, WGS |
| Cheap shares | AMC, GRAB, JBLU, LCID, PLUG |
| A share of about 5,000 USD, which trades rarely | NVR |
| Share classes | BF.B, BRK.B |
| Foreign companies | ARM, ASML, MELI, PDD |
| Funds | QQQ, TLT |
| First listed in 2026 | CBRS (14 May), SPCX (12 June), ANT (19 November) |

The file has two tables for each stock, which any spreadsheet program can open:

- `*_1d.csv`: one price a day with volume, from 125 trading days before the first demo trade to the last one (2 February to 28 December 2026). MSFT also has 1 October 2019 to 30 June 2020, for the comparison with the market crash of 2020.
- `*_1m.csv`: prices during the day, only for the days on which the demo files have an order or a fill in this stock.

What to know about them:

- They are not official exchange prices. On 17 days they were compared with the prices of the whole US market: half of the closing prices were exactly the same, 99 of 100 were less than 0.11% away, and the largest difference was 1.2%. The daily volumes are those of the whole market. Cheap shares have whole cents only, and one cent is 0.3% to 1% of the price of AMC or PLUG.
- Nothing was filled in. The publisher has one-minute prices for some weeks only. On other days the sample has one price every two or five minutes. Such a price is stored under the last minute that it covers, so the app never knows it too early.
- In some minutes the publisher has the trading volume of the whole day so far instead of that of the minute. These volumes are set to 0, which means that the volume is not known. One price of ANT from before its first trade was left out.
- There are no prices before the open and after the close. The app says so for the few demo trades at these times.
- Daily prices are adjusted for splits. None of these stocks had a split between February and December 2026 (checked with a list of corporate actions).
- The daily price of 22 September 2026 is missing for 33 stocks. The price of SPCX on 16 June 2026 was left out, because the publisher took it before the market closed.

## What the demo files show

Import `demo_executions.csv` with the timezone America/New_York and run an analysis of all trades. It has 388 closed and 8 open trades, at least 70 closed trades in each month from August to December 2026.

| Where to look | What was built in | What the app shows |
|---|---|---|
| Breakdown by strategy | TREND-3 has a real advantage, and DISC (decided by feel) loses | A difference like this appears by chance in less than 1 of 100 cases |
| Breakdown by peak hours, by broker, and by direction | Nothing | The averages differ, but such differences often appear by chance |
| Execution costs by broker | DemoBroker A pays about a third of the half spread, like many brokers. B pays one and a half times the half spread, and C fills close to the middle between bid and ask | B is above the normal range for these orders, and C is better than normal. A, every strategy, and the whole run are inside it, so the average alone hides the difference |
| ORB-1 | Buys and sells breakouts after the open. In the first half hour most of them fail | A loss before 10:00 and a gain after it, and the finding "false signals" |
| MR-2 | Works until October. From November it holds positions for longer and wins less often | The finding "possible drift", and a loss since November |
| DISC | Small gains and large losses, often against the market trend, almost half of the trades without a stop | Findings about early exits, low planned reward, and repeated trades against the trend |
| SWING-4 | Held overnight for up to eight trading days, some positions built or closed in steps | Trades over several days. Two were held over a quarterly report (NFLX on 20 October, NVDA on 17 November) |
| ANT | Traded on its first day, 19 November 2026, and six more times until 21 December | An expected cost from the first day on, with a note that the stock is new. No market trend, because that needs 60 days |
| Special days | Trades around the Fed decisions (16 September, 28 October, 9 December, 14:00), and on the short days (27 November, 24 December) | The session times of these days |
| Orders that wait | Limit orders away from the market, stop orders, orders sent before the open, and trades outside regular hours | No expected cost, and the reason |

`demo_orders.fix` has two parts:

| Orders | What they show |
|---|---|
| F1 to F7 (AAPL and DIS, 15 December 2026) | F1 is filled in two parts, and one report arrives twice. F2 is replaced with a lower limit. The broker corrects the price of F3 and takes back a fill of F4. F5 is rejected. F6 is partly filled and then cancelled. F7 is a stop order. One line is damaged, so its checksum is wrong |
| BL1 to BL9 (strategy BLOCK-5) | Nine large trades. Their 18 orders were worked by the nine algorithms of the trade ticket, in 6 to 30 fills over up to two hours, and show the settings of the algorithm. The largest one is MSFT with about 2.7 million USD |

`demo_with_errors.csv` has seven rows. Two are accepted and make one small trade, four have an error (a missing price, an option, a day without a time, a negative quantity), and one is a duplicate. The trade has a strategy of its own (IMPORT-TEST), so it does not change the others. `demo_round_trips.json` has two finished trades. `tests/integration/test_demo_files.py` checks everything on this page.

## Research papers

Licences and links are in [`../research/catalogue.yaml`](../research/catalogue.yaml).
