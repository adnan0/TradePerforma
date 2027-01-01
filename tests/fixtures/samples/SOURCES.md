# Fixed examples for the tests

These files never change, because the tests know their results. The app itself uses `data/samples`.

- `demo_*`: invented trades from January to March 2025.
- `market`: invented prices of AAPL, MSFT, and TSLA. None of them comes from an exchange or a data provider, so they may be in Git. `scripts/make_test_prices.py` makes them, always the same: each stock takes a random path through the fills of the demo trades.
- The prices have gaps on purpose, so that these cases are tested as well: the one-minute prices and the MSFT prices of 2019 and 2020 have no trading volume, and the first and last five minutes of each session are missing. On all other days the volume is always the same: AAPL 50,000,000, MSFT 20,000,000, and TSLA 80,000,000 shares.
