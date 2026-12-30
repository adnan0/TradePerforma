# Fixed examples for the tests

These files never change, because the tests know their results. The app itself uses `data/samples`.

- `demo_*`: invented trades from January to March 2025.
- `market`: prices of AAPL, MSFT, and TSLA from the public Kaggle sample `yug201`, with the first and last five minutes of each session missing.
- The daily trading volume in `market/*_1d.csv` is invented: AAPL 50,000,000, MSFT 20,000,000, and TSLA 80,000,000 shares on every day from March 2024 on. The sample has no volume, and the expected cost of an order needs one. The MSFT prices of 2019 and 2020 stay without volume, so that this case is tested as well.
