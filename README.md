# TRADE PERFORMER

A post-trade analysis assistant for US equities. Import your trades (CSV, JSON, or FIX) or enter them by hand, see all of them in one blotter, find out how well they were executed, and ask questions about the results. Python calculates every number. The language model only chooses tools and writes the explanation, and each figure in its answer is checked against the tool results before you see it.

This is an atomcamp AI Bootcamp final project for learning. It does not place orders, predict prices, or give investment advice.

## Set up (Windows, PowerShell)

You need Python 3.14 and [Docker Desktop](https://www.docker.com/products/docker-desktop/). Docker runs the database (PostgreSQL 18), so open Docker Desktop before you start. The app itself runs with Python. It also works [without Docker](#without-docker).

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.lock
.venv\Scripts\python -m pip install --no-deps -e .
Copy-Item .env.example .env                           # the settings; put a password of your own in place of each CHANGE_ME
docker compose up -d --wait                           # starts the database; the first time it downloads PostgreSQL (161 MB)
.venv\Scripts\python -m alembic upgrade head          # creates the tables
.venv\Scripts\python scripts\seed_events.py           # loads the event list
.venv\Scripts\python scripts\ingest_research.py       # indexes the papers; downloads a small model the first time
.venv\Scripts\python -m streamlit run app.py
```

From then on the database starts together with Docker Desktop. After a restart of the computer, open Docker Desktop, wait until it is running, and run only the last line.

| Command | What it does |
|---|---|
| `docker compose stop` | Stops the database. Your data stays. |
| `docker compose up -d --wait` | Starts it again and waits until it is ready |
| `docker compose down -v` | **Deletes the database with all your sessions and trades** |

Only programs on your computer can reach the database, on port 5435. If that port is taken, change it in `compose.yaml` and in `.env`. The passwords in `.env` count only when the database is created, so do not change them later.

The app and the tests use separate database logins. Neither is an administrator, and each can open only its own database.

### The new website

A new website is being built in `web` (Angular with Angular Material and Tailwind CSS). It uses the same database and the same calculations, so both show the same sessions, trades, and figures. `tests/api/test_both_websites.py` compares them with the demo files. You need [Node.js](https://nodejs.org/) 24.15 or newer.

```powershell
cd web
npm ci                                                # installs the exact versions of package-lock.json
npm run build
cd ..
.venv\Scripts\python -m trade_performer.api           # opens http://localhost:8600
```

From then on only the last line is needed. It starts the website together with its API. Only programs on your computer can reach it. `WEB_PORT` in `.env` or `--port` changes the port, and `--no-browser` does not open the browser.

| Page | In the new website |
|---|---|
| Sessions, light and dark look, choice of the analysis | Ready |
| Overview: result, main figures, findings, strategies, imports, and the last analyses | Ready |
| Import of CSV, JSON, and FIX, with a check before anything is stored | Ready |
| Blotter with the analysis of each trade, trade tickets, and the analysis of selected trades | Ready |
| Performance: a new analysis with its choices, results, slippage against the normal range, P&L curve with drawdown, nine breakdowns, findings, all trades, data and method | Ready |
| Assistant, Knowledge base, Historical events | Not yet. Use the Streamlit app, which stays until the new website can do everything |

### Without Docker

Install PostgreSQL 18; only its programs are needed. Then run this in place of the two lines with `Copy-Item` and `docker compose`:

```powershell
.venv\Scripts\python scripts\dev_db.py start          # creates a private database and the .env file with new passwords
```

After a restart of the computer, run it again before you start the app. `dev_db.py stop` stops the database. If PostgreSQL is not in `C:\Program Files\PostgreSQL\18\bin`, set `PG_BIN` first. This database uses port 5433. If that port is taken, set `PG_PORT`.

## Try it with the demo files

Slippage, timing, and the market trend need market prices. Install the [demo prices](#demo-prices) or set up a data provider (see [Settings](#settings-env)). Everything else works without them.

1. **Overview**: create a session.
2. **Import**: choose `data/samples/demo_executions.csv`, set the timezone to America/New_York, validate the file, and import it. The page then lists what was found in the new trades. `demo_with_errors.csv` shows how bad rows are reported, and `demo_orders.fix` goes in the FIX tab.
3. **Blotter**: the column **Findings** says what was found in each trade. Press **Analysis** in a row to see the details in the side panel. Enter a trade of your own with **New trade** (see [Blotter and trade tickets](#blotter-and-trade-tickets)).
4. **Performance**: run an analysis of all trades and look through the tabs.
5. **Knowledge base**: search the published evidence that the assistant uses.
6. **Assistant**: ask a question. This needs a language model (see below).

Your data stays until you delete the session on the Overview page.

The interface is written for trading professionals, so it calls the papers "published market evidence". `tests/e2e/test_pages.py` checks the wording. Look and colours are set in `.streamlit/config.toml`. When something fails unexpectedly, the page shows a short message and the details are in the terminal.

The demo trades are invented, and the prices around them are real prices from a public sample. `demo_executions.csv` has 388 closed trades in 67 US stocks and funds from August to December 2026. One of the companies was listed on 19 November 2026, so you can see how the app handles a new symbol. `demo_orders.fix` is a FIX log with nine large trades that were worked by algorithms. [data/samples/SOURCES.md](data/samples/SOURCES.md) says what to look for in the files and where the prices come from.

### Demo prices

The offline prices for the demo trades are one file, `data/samples/market/prices.zip` (2 MB). It is not in Git, because it is replaced from time to time. This command makes it, and makes it again when you want new prices:

```powershell
.venv\Scripts\python scripts\prepare_sample_market_data.py    # downloads 300 MB of free prices from Kaggle and keeps what the demo trades need
```

You can also copy the file from another computer into this folder. Start the app again afterwards. The old file is replaced only when the new one is complete and Kaggle still has all days of the demo trades. Keep a copy of it in a safe place, because it may not be possible to make the same file again later.

The file covers the days of the demo trades, so other months need new demo trades first. It is only for the demo: your own trades get their prices from the data providers, and the order cost model is trained with the prices of `scripts\collect_prices.py` (see [below](#train-the-order-cost-model-mlops-optional)).

## Blotter and trade tickets

The blotter lists every trade of the session: those from your brokers' files and FIX logs, and those that you entered. The columns **Source** and **Broker** show where each one comes from. Every trade is analysed as soon as it arrives, and the column **Findings** shows the outcome (see [How a trade is checked](#how-a-trade-is-checked)).

- **Analysis**, the button in every row, opens a panel beside the table. It shows the result and the findings for that trade, the price chart with entry and exit, the execution quality, and the market trend. Its other tabs show the fills and the original FIX messages or file rows.
- **Analyse selected** runs a full analysis of the rows that you ticked and opens it on the Performance page.
- **New trade** opens a ticket for a trade that has already been executed. The app never sends an order to a broker. To try it with the offline prices: buy 100 DIS, ordered on 2026-12-18 at 10:00:03 and filled at 10:00:05 for 127.68, and closed with an order at 10:45:08, filled at 10:45:10 for 128.89.
- **Close this position**, in the panel of an open trade, opens a ticket with the matching symbol, side, quantity, broker, and strategy.
- **Delete ticket**, in the panel, removes a ticket with its fills and messages. Imported files stay until the session is deleted.

A ticket is stored as FIX 4.4 messages and goes through the same import as a broker's log. **FIX messages** on the ticket shows them before you save:

| On the ticket | FIX tag |
|---|---|
| Symbol, side, quantity | 55, 54, 38 |
| Order type, limit price, stop price | 40, 44, 99 |
| Order time | 60 of the order message (35=D). Without an order time there is no order message, because nothing is invented. |
| Fill price, fill time | 31, and 60 of the execution report (35=8) |
| Fees | 12, with 13=3 (a total amount) |
| Broker, execution ID | 56 of the order and 49 of the report, 17 |
| Manual or algorithmic | 21: 3 for manual, 1 for algorithmic |
| Algorithm and its settings | 847, and the tags in the next table |
| Strategy, planned stop, planned target | 20001, 20002, 20003 |

If you choose **Algorithmic**, the ticket asks for the algorithm and shows only the fields that belong to it. The opening and the closing order each have their own algorithm. All fields are optional, except those in bold:

| Algorithm | Tag 847 | Fields, with their tags |
|---|---|---|
| VWAP | 1 | Start time (168), end time (126), max % of volume (849) |
| TWAP | 1001 | Start time (168), end time (126), minutes between slices (848), max % of volume (849) |
| POV, percentage of volume | 2 | **Target % of volume** (849), min and max % of volume (848), start time (168), end time (126) |
| Implementation shortfall | 1002 | Urgency (848), max % of volume (849), start time (168), end time (126) |
| Target close | 1003 | Start time (168), urgency (848), max % of volume (849) |
| Iceberg | 1004 | **Display quantity** (111), start time (168), end time (126) |
| Liquidity seeking | 1005 | Minimum fill quantity (110), urgency (848), start time (168), end time (126) |
| Minimise market impact | 3 | Max % of volume (849), start time (168), end time (126) |
| Other algorithm | 1000 | Name and settings in your own words (848) |

FIX 4.4 has no tag for some settings. They stand together in tag 848, for example `MinPercent=5; MaxPercent=20`. Percentages in tag 849 are written as a fraction: 10% is `0.1`. The blotter shows the algorithm by name, and the tab **Fills** of the panel lists its settings. To add another algorithm, give it a code and a name in `src/trade_performer/domain/fix_tags.py`, and its fields in `algorithms.py` beside it. The ticket, the checks, and the FIX messages follow from there.

FIX leaves the values of tag 847 from 1000 upwards, the contents of tag 848, and the tags from 20000 to 39999 to the two parties. The app reads its own codes and tags only in messages that it wrote itself. In the log of a broker, a trade counts as algorithmic with 847 or 529=E, and as manual with 21=3 or 529=D. If no tag says it, or the tags contradict each other, the blotter shows "Not recorded".

## How a trade is checked

Every trade goes through the same rules as soon as it is in the blotter, whether it was entered or imported. The panel lists for each rule what was found, what is in order, or why the rule could not be applied.

| Rule | It reports | It needs |
|---|---|---|
| Fill prices | A price that the market did not have from 30 minutes before to 30 minutes after the fill. Most of these are typing errors in the price or the time | One-minute prices |
| Slippage | A slippage above the [normal range](#how-slippage-is-judged) for orders like these | Order time, one-minute prices, order cost model |
| Market trend | A position against the daily trend of the entry day | Daily prices |
| Planned risk/reward | A planned reward below 1.5 times the planned risk | Planned stop and target |
| Exit | A gain after which the price moved on, within 30 minutes, by at least as much as the trade had captured | One-minute prices |
| Limits | A loss, a position value, or a session outside your limits | The limits under `rules` in `config/analysis_defaults.yaml`, which are not set at first |
| Opening trade | A sell that closes no position, and the most likely reason: another broker, another strategy, or an earlier time | |
| Several trades together | Unusual results of a strategy, repeated positions against the trend, many quick losses of an algorithm, and a changed result per trade | 3 positions against the trend. For the others 30 closed trades of a strategy, and 60 for a changed result |

A fill counts as outside the market when it is more than 10 bps away from the highest or lowest price, and also more than two usual spreads of the stock at that time of day. Trades below a round lot do not count in the official high and low, so real fills can lie a little outside. This was tested with 1,414 real fills of `investor_trades` (see [Training material](#training-material)): with 10 bps alone, 4.1% of them would have been reported, and with the spread 0.1%.

Findings in the blotter are calculated when it opens and are not stored. New trades do not change an analysis that was already saved: **Performance** says when trades were added after it, and the assistant also uses saved analyses. Run a new analysis there to include them.

## How slippage is judged

Slippage is the difference between your fill and the market price just before the order, in basis points (1 bp = $1 per $10,000). Some of it is normal: an order pays a part of the spread, and the price moves until the fill. The app calculates what is normal for each order, from properties that every stock has. It does not know any symbol by name, so a stock that was listed last week is treated in the same way as AAPL.

| Step | Calculated from | Industry standard behind it |
|---|---|---|
| 1. Properties of the stock | Price, and trading volume in USD and daily price range of the 20 trading days before the trade. A new listing has fewer days, and their number counts too | Average daily volume and volatility, the usual inputs of transaction cost analysis |
| 2. Spread | These properties | Never below the smallest price step: 1 cent from $1 upwards (SEC Rule 612) |
| 3. Expected cost | The part of the spread that such orders usually pay, from the spread, order value, order type, broker, and time of day | Effective over quoted spread (E/Q), from the reports that brokers must publish (SEC Rule 605) |
| 4. Extra cost of large orders | Order value as a share of the daily volume, and volatility | Square-root law of market impact, with the factor measured in the reports |
| 5. Normal range | Usual price movement at this time of day, the time until the fill, and the uncertainty of the expected cost | Price movement grows with the square root of time. The range holds 9 of 10 ordinary fills |

The steps 2 and 3 are small models that this project trained (see [Train the order cost model](#train-the-order-cost-model-mlops-optional)). The result is stored with every run and shown in four places: on the Performance page for the whole run and in the **Breakdown** for each group, in the panel of a trade in the blotter, and in the answers of the assistant, which can also calculate the usual cost of an order in a stock that you never traded.

- **Normal, above normal, better than normal** compare your slippage with the range. The slippage score, a part of the efficiency score, is 100 at or below the expected cost, 50 at the edge of the normal range, and 0 at twice that distance.
- **Several trades together** have a narrower range than one trade, because the price movements even out. The uncertainty of the expected cost stays, so the range never gets narrower than that.
- **New listings:** with fewer than 20 trading days behind it, a stock is marked as new. A new listing usually has a wider spread than an older stock that trades as much, and the model learned by how much from the listings of three months. Its range is wider as well, because less is known about it. On its first day, the app uses the one-minute prices before the order.
- **Orders without an expected cost:** orders that waited for their price (limit orders away from the market, stop orders, orders sent before the open), and fills outside regular trading hours. The page gives the reason.
- **Algorithmic orders** are compared with one market order of the full size, sent at once.
- **"May be only chance"** in the Breakdown: the app deals the same trades out to the groups at random, 2,000 times. If the averages then differ at least as much in 5 of 100 cases or more, the difference proves nothing.

The expected cost is an average of many orders of private investors, not a promise for a single one. The broker reports measure each order when it arrives, so they do not show the full impact of a large order that is split over the day.

## Settings (`.env`)

| Setting | Use |
|---|---|
| `LLM_API_KEY` | Your Claude API key. Create it at [platform.claude.com](https://platform.claude.com). API use is paid with credits. |
| `LLM_PROVIDER`, `LLM_MODEL` | Language model for the assistant: `anthropic` and `claude-opus-5-6`. For an OpenAI-compatible service, use `openai` and set `LLM_BASE_URL`. |
| `LLM_EFFORT` | Claude only: `low`, `medium`, or `high`. Lower is cheaper and faster. It applies to writing the answer; the steps before it always use `low`. |
| `LLM_DAILY_BUDGET`, `LLM_TOTAL_BUDGET` | Limits in US dollars, 0.50 a day and 4.50 in total unless you change them. See [What the assistant costs](#what-the-assistant-costs). |
| `ALPACA_API_KEY`, `ALPACA_SECRET_KEY` | Prices and trading volumes of every US stock and fund, from all exchanges. Free with an [Alpaca](https://alpaca.markets) account, and used first. The free plan leaves out the last 15 minutes. Alpaca allows personal use only, so do not show these prices to other people: use the offline sample for a demo. |
| `DATABENTO_API_KEY`, `TWELVE_DATA_API_KEY` | Further sources, used when the first has no prices. Databento charges for what is loaded. |
| No keys | The app uses the offline sample, which is the file with the [demo prices](#demo-prices): 67 US stocks and funds, only on the days of the demo trades from August to December 2026. |
| `MARKET_DATA_OFFLINE=true` | Use only the offline sample, even when keys are set. Good for demos: nothing is spent and the figures stay the same. |
| `ORDER_COST_PATH` | Folder of the trained order cost model (see [How slippage is judged](#how-slippage-is-judged)). Without its files, slippage is scored with a fixed limit and there is no expected cost. |
| `APP_ROLE=maintainer` | Shows the list of papers on the Knowledge base page, which other users do not see. There you can also add and remove papers and switch on Historical Events. Restart the app after a change. |
| `MIN_SIMILARITY` | Lowest similarity a passage needs. Every model needs its own value. 0.42 belongs to `Snowflake/snowflake-arctic-embed-m-v1.5` and comes from `scripts/evaluate_retrieval.py`; `BAAI/bge-small-en-v1.5` needs 0.70. |

`config/symbol_map.csv` holds the symbols that a data provider writes differently. Limits and scoring rules are in `config/analysis_defaults.yaml`. Every run stores the settings it used.

The assistant sends your question, the last messages, and the results it needs (figures, rule findings, market prices, passages from papers) to Anthropic. It does not send your files or the full list of trades. When you ask about one symbol, the results can contain your open trades in it and up to five closed ones with their time, price, quantity, result, broker, and strategy. Claude Opus 5.6 requires 30-day data retention there. Do not type account numbers into questions.

To test the language model, run the demo analysis in the app and then `scripts/evaluate_assistant.py --sample`, which asks seven questions for about 0.35 US dollars and shows the exact cost. Without `--sample` it asks all 46, which costs about 2 to 4 US dollars. Before the first question it checks for free whether the analysis and the prices fit the questions; `--check` does only that. It starts no new question once the run has cost 2.50 US dollars, so add `--max-cost 4` for a full run. The limits in `.env` apply as well, so raise `LLM_DAILY_BUDGET` too. It reports each target from SRS Section 9.5 and writes the answers to `.local/evaluation` for the two checks that a person must make.

### What the assistant costs

Claude charges for what is sent (input) and what is written (output, with the model's thinking). The app limits both:

| Limit | Value |
|---|---|
| Output of one request | 1,000 tokens to sort the question, 1,500 to choose tools, 3,000 to write the answer (6,000 with `LLM_EFFORT=high`) |
| Requests for one question | 6: one to sort it, up to 3 to choose tools, up to 2 to write the answer. A request that finds the service busy is sent once more. |
| Question | 2,000 characters |
| Earlier messages | the last 10, together at most 6,000 characters |
| Results of the tools | about 32,000 characters. Papers are sent in full only to the step that writes the answer. What does not fit is left out, and the page says so. |
| Money | `LLM_DAILY_BUDGET` and `LLM_TOTAL_BUDGET`. The Assistant page shows how much is used. |

The cost of every reply is stored in the database (`audit_events`, action `LLM_CALL`). Once a limit is reached, no new question starts. A question that has already started is finished, so the total can pass the limit by the cost of that question. The count is an estimate from the published prices and begins with this version. Your real balance is in the [Claude Console](https://platform.claude.com/spending/billing). Set a monthly limit there too, under [Spend limits](https://platform.claude.com/spending/spend-limits): it also covers uses of the key outside this app.

The token limits are in `src/trade_performer/infrastructure/llm/chat.py`, the character limits in `src/trade_performer/agent/graph.py`, and the prices in `src/trade_performer/infrastructure/llm/budget.py`.

**Never share or commit `.env`.** Leave out `.env`, `.local`, and `.venv` when you hand in the project.

## Research papers

`data/research/catalogue.yaml` lists the papers with their licences. A maintainer can also add or remove papers on the Knowledge base page. To add one here, put the PDF in `data/research`, add an entry, and run `ingest_research.py` again. Papers marked `NOT_CLEARED` are not searched. Papers marked `PERSONAL_STUDY` are searched, but their PDFs are in `data/research/private`, which Git ignores, because no licence to share the files was found. Leave that folder out when you publish the project; `ingest_research.py` then reports these papers as missing and indexes the rest. The language model is not trained on the papers: the app finds the relevant passages and gives them to the model together with the question, so every statement can be traced to a page.

## Tests

```powershell
.venv\Scripts\python -m pytest tests\unit                       # no database needed
.venv\Scripts\python -m pytest tests\integration tests\e2e tests\api   # uses the separate test database
.venv\Scripts\python scripts\benchmark.py                       # speed on 10,000 fills
.venv\Scripts\python scripts\evaluate_retrieval.py              # does search find the right paper?
.venv\Scripts\python scripts\evaluate_assistant.py              # scores the language model on 46 questions; makes paid calls
```

For the new website, in the folder `web`:

```powershell
npm run lint                                          # code style, and which layer may use which
npm test                                              # the parts of the website, without a server
npm run build; npm run e2e                            # the whole website in Chrome, with its API
```

`npm run e2e` empties the test database first, so do not run it together with the Python tests. It never reads your keys. GitHub does not run the tests of the website yet.

GitHub runs the code-style check and all Python tests, on Linux with a temporary PostgreSQL 18 database, after every push to `main` and for every pull request (`.github/workflows/tests.yml`). It needs no keys and makes no paid calls. The few tests of the demo prices and of the trained order cost model are skipped there, because Git does not have these files. All other tests use the prices in `tests/fixtures/samples/market`. These are invented (`scripts/make_test_prices.py`), so they may be in Git. The results are under **Actions** in the repository. To see them before a change reaches `main`, push the change to a branch and open a pull request.

## Model tracking (MLOps, optional)

The search model finds the passages that the assistant reads. This section shows how its versions are recorded, and the next one how it is trained. The app runs without any of these tools:

| Tool | What it does here | What it receives |
|---|---|---|
| [MLflow](https://mlflow.org) | Records the scores of every search model, and which one is in use | Nothing leaves this computer |
| Google Colab | Trains a search model on a GPU | The text of the training papers, all with a CC BY 4.0 licence |
| Hugging Face | Keeps the files of a trained model in a private repository | The model and its test result |
| GitHub Actions | Runs all tests after every push | The code, no keys |

```powershell
.venv\Scripts\python -m pip install -r requirements-mlops.lock              # needed once
.venv\Scripts\python scripts\evaluate_retrieval.py --track my-run           # scores the search and records the result
.venv\Scripts\python scripts\mlflow_ui.py                                   # dashboard on http://127.0.0.1:5000, experiment "paper-search"
```

Each run stores the model and its exact version, the index settings, a fingerprint of the papers and of the questions, the Git commit, all scores, and the result of each question. Compare only runs that have the same fingerprints. The records stay in `.local/mlflow` on this computer, and the usage reports that MLflow sends by default are switched off.

The app first used `BAAI/bge-small-en-v1.5`. `Snowflake/snowflake-arctic-embed-m-v1.5` replaced it on 28 December 2026, because it passed the rule for new models that is described below. `search-v2` is the same model after the training of this project. It did not pass, so the app keeps the untrained one.

| | `bge-small-en-v1.5` (used first) | `arctic-embed-m-v1.5` (in use) | `search-v2` (trained, not accepted) |
|---|---|---|---|
| 31 general questions: right paper first | 27 | 30 | 30 |
| 31 general questions: right paper in the first six | 30 | 31 | 31 |
| 78 questions on the test papers: right passage first | 28% | 31% | 40% |
| 78 questions on the test papers: right passage in the first six | 60% | 78% | 74% |
| 78 questions on the test papers: mean reciprocal rank | 0.396 | 0.473 | 0.519 |
| Time for one search | 19 ms | 43 ms | not measured |
| Time to build the index, once | 6 minutes | 18 minutes | not measured |

The mean reciprocal rank is the average of 1 ÷ the place of the first right passage, so 1 would be perfect. Each model was compared with the one before it:

- `arctic-embed-m-v1.5` was better in 96% of the resamples of the questions (the rule needs 95%). The 95% interval for the change is -0.006 to +0.161, so the size of the gain is uncertain.
- `search-v2` was better in only 88%, with an interval of -0.030 to +0.123. It puts the right passage first more often, but finds it less often among the first six, which are the ones the assistant reads.

### Which model is in use

MLflow also has a register with the name `search-model`. It shows the model in use (`champion`), a model that was compared with it (`challenger`), and where the files of each are:

```powershell
.venv\Scripts\python scripts\register_model.py arctic-embed-m-v1.5 champion https://huggingface.co/Snowflake/snowflake-arctic-embed-m-v1.5
.venv\Scripts\python scripts\register_model.py search-v2 challenger https://huggingface.co/YOUR-NAME/trade-performer-search/tree/search-v2
```

The first name is a run that you recorded with `--track`. A model that was not accepted cannot become the champion. The register is only a record: the app uses the model that is set in `EMBEDDING_MODEL`. To see it, start the dashboard and open http://127.0.0.1:5000/#/models/search-model.

## Fine-tune the search model (MLOps, optional)

The language model that writes the answers is not trained. Only the model that finds passages is. The notebook trains three candidates on questions about finance papers and keeps the one that does best on the two validation papers: `Snowflake/snowflake-arctic-embed-m-v1.5`, `BAAI/bge-base-en-v1.5`, and the smaller `BAAI/bge-small-en-v1.5`. The first one is in use now. All three use the same vocabulary, so the passages and the test questions stay valid. The two larger models have 109 instead of 33 million parameters. They need the GPU for training only; the app runs them on a normal processor.

1. **Prepare the data:** `.venv\Scripts\python scripts\prepare_training_data.py` writes `.local/training/training_data.zip`.
2. **Train in Google Colab:** open `notebooks/fine_tune_search_model.ipynb` there, choose a T4 GPU, run all cells, and upload the zip file when asked. Give each attempt a new `MODEL_NAME`: `search-v2` is taken, and `search-v1` is only the example used below.
3. **Compare on this computer:** unpack the model into `.local/models/search-v1` and run `.venv\Scripts\python scripts\compare_search_models.py .local\models\search-v1 --track search-v1`. The first time, this takes several minutes, and longer for a larger model.
4. **Use it, only if it was accepted:** set `EMBEDDING_MODEL=.local/models/search-v1` and the suggested `MIN_SIMILARITY` in `.env`, then run `scripts\ingest_research.py` to rebuild the index. To go back, restore the two old values and run it again.
5. **Keep the model and its result, accepted or not:** open `notebooks/upload_search_model.ipynb` in Colab and follow its steps. It stores both in a private repository on Hugging Face. Then enter the model in the register (see above). The only key you need is a Hugging Face token. Save it in Colab under **Secrets** as `HF_TOKEN`, never in the notebook or in this project, and delete it after the upload.

**First training, 28 December 2026.** The notebook trained on 2,780 questions about 14 papers, written by the open model `Qwen/Qwen3-4B`. `arctic-embed-m-v1.5` was the best of the three candidates: its mean reciprocal rank on the two validation papers rose from 0.609 to 0.693. On the 10 test papers the gain was too uncertain to accept the model, as the table above shows. More training papers are the most likely way to a better one, but this has not been tested. Every further attempt on the same 78 questions makes a lucky pass more likely, so make at most one, or write new questions first.

To see whether another open model is worth a training, switch on section 9 of the notebook. It compares `Qwen3-Embedding-0.6B`, `bge-m3`, and `arctic-embed-m-v2.0` with the best trained model on the validation papers. The app needs changes before it can use one of them.

A new model is accepted only if it finds the right passage better in papers it has not seen (in at least 95% of the resamples of the test questions), still finds every paper it found before, and still separates off-topic questions. `data/training/split.yaml` says which papers are for training, validation, and testing. Only CC BY 4.0 papers are used for training. The text of the test papers is not uploaded for training.

The 78 test questions in `tests/evaluation/passage_questions.yaml` were written by an AI assistant. Check them in `.local/training/test_questions_review.html`, which step 1 creates. Do not share that file: it contains text from the papers for personal study. They are harder than the 31 questions above, because the exact passage must be found and not only the right paper. The table in the section before has the results.

## Train the order cost model (MLOps, optional)

```powershell
.venv\Scripts\python -m pip install -r requirements-mlops.lock              # needed once
.venv\Scripts\python scripts\collect_training_material.py                   # downloads the broker reports (free)
.venv\Scripts\python scripts\collect_prices.py                              # prices of the whole market, with your free Alpaca account; about 90 minutes
.venv\Scripts\python scripts\train_cost_model.py --track my-run             # spread and cost; about 5 to 10 minutes
.venv\Scripts\python scripts\train_day_pattern.py --track my-run            # time of day and normal range; about 2 minutes
.venv\Scripts\python scripts\train_cost_model.py --final-test               # once, with a month that the model has never seen
```

The two trained files are in `data/models/order_cost`. `--track` records the run in MLflow (experiments `order-cost` and `order-cost-day-pattern`).

**What it learned from.** The reports of ten US brokers for August to October 2026: 315 million market orders and marketable limit orders in 12,358 stocks and funds. The properties of each stock come from daily prices. The time of day was learned from 5.3 million one-minute prices of 218 stocks and funds, ten days of the whole market, and 150,654 pairs of bid and ask, all from Alpaca.

**How good it is.** Average error of the expected cost per order, in basis points:

| Orders | Aug to Oct: model | Simple rule | One number | November: model | Simple rule | One number | Within the stated uncertainty, November |
|---|---|---|---|---|---|---|---|
| All | 1.81 | 1.93 | 3.60 | **3.27** | 3.30 | 6.89 | 91% |
| Busy stocks (from 20,000 reported orders a month) | 1.33 | 1.42 | 2.69 | **2.46** | 2.42 | 5.18 | 94% |
| Other stocks | 2.72 | 2.96 | 5.68 | **4.40** | 4.60 | 9.91 | 83% |
| Quiet stocks (below 1,000) | 11.4 | 11.7 | 18.6 | **10.8** | 11.1 | 19.7 | 70% |
| Orders from 200,000 USD | 1.28 | 1.54 | 2.37 | **1.35** | 1.49 | 2.28 | 94% |
| Orders from 1 million USD | 3.73 | 3.43 | 5.09 | **6.62** | 4.98 | 8.37 | 73% |
| All, when the broker is not known | 3.47 |  | 3.60 | **4.20** |  | 6.89 | 95% |

- **August to October** is a cross-check: each order was calculated by a model that had seen neither its stock nor its month.
- **November** is the final test, made once with the finished model on 49 million orders from the six brokers that had published by 30 December 2026. The model expected 6.9 bps on average, and the orders really cost 7.1 bps. The errors are larger than before mostly because the brokers with the cheapest orders, such as Fidelity, are missing: for the same six brokers it was 2.6 to 2.8 bps in the months before.
- **One number** is the same cost for every order. The **simple rule** is the calculated spread times the usual share for this broker, order size, and type.

The model halves the error of one number, also in a month that it had not seen. Most of that comes from the calculated spread: the simple rule uses it too and was almost as good in November. The model was better than the rule at five of the six brokers and worse at Public. For orders from 1 million USD the rule is better.

**New listings in November** (18 stocks and 89 funds). An order in ANT, by far the largest of them, cost 0.9 bps. The model expected 3.3 bps with one day of prices, and 0.9 to 1.0 bps with three or more. The typical new fund was calculated well (9 to 10 bps, really 8.7), but new funds with many orders were expected too dear, so over all orders the model expected three to four times the real cost. The 17 small new stocks were expected too cheap, at less than half of their real cost. For this reason the uncertainty that the app states is much wider for new listings: it held about 9 of 10 orders in the small new stocks and nearly all of the others.

**The normal range** was tested in November and December with 61,961 invented orders: a random moment, and a fill at the real bid and ask some seconds or minutes later. 90% were inside (90% in the first five minutes, 88% at midday, 94% in the afternoon), and the same share in stocks that the model had not seen. For 143 stocks and funds in their first five days after the listing it was 88%, and 91% with the uncertainty of the expected cost, which the app adds. In the first five minutes of a day, prices move 5 times as much as at midday.

**Why no table by symbol.** A table with the past cost of each symbol is a little more exact for the stocks in it: learned from September and tested on October, its error was 1.94 bps, against 2.17 for the calculation and 3.73 for one number. But it knows nothing about a new listing, and it is out of date as soon as a stock trades differently than before.

**The files are not in Git.** The model learned the trading volume and the price movement from Alpaca's prices. Alpaca's terms allow personal use and do not say clearly whether figures calculated from the prices may be published, so `.gitignore` leaves out `data/models/order_cost`. Databento's terms do not allow it either without a written approval. Anyone who clones the repository creates both files with the commands above and a free Alpaca account of their own. Until then the app still works, but it scores slippage with a fixed limit and shows no expected cost.

## Training material

`data/training/materials.yaml` lists material for trainings, collected on 29 and 30 December 2026, with the source, licence, and checksum of each file. The order cost model has learned from the execution reports, and the investor trades have set the limit of the price rule. The other kinds have not been used yet.

| Kind | Contents | For |
|---|---|---|
| `execution_reports` | Monthly Rule 605 reports of ten US brokers for August to October 2026, and of six for November: what the orders cost, per stock, order size, and order type | The [order cost model](#train-the-order-cost-model-mlops-optional) |
| `papers` | 66 open papers on trading costs, price impact, execution algorithms, the trading day, and investor behaviour: 49 for training, 5 for validation, 12 for a new test | The search model |
| `official_texts` | Six texts of the SEC that define and measure execution quality. Two of them are proposals, not rules in force | The search model |
| `investor_trades` | 1,650 real trades of one anonymous investor, 2020 to 2024 | [Checking fill prices](#how-a-trade-is-checked) with real trades |

The files (500 MB) are in `data/external/training_material`, which Git ignores. `.venv\Scripts\python scripts\collect_training_material.py` checks them and downloads what is missing. The execution reports state no licence: use them for training only and do not pass them on. The reports of November 2026 were used once, for the final test of the order cost model. For the next model, keep the reports of a later month aside in the same way.

## Where things are

| Folder | Contents |
|---|---|
| `src/trade_performer/domain` | Trading rules, calculations, and the FIX format, without any input or output |
| `src/trade_performer/application` | Use cases: import, enter trades, blotter, analyse, research, compare, ask. `ports` describes what they need from outside |
| `src/trade_performer/infrastructure` | The adapters for the ports: database, file readers, market data, search index, models |
| `data/samples` | The demo files, and in `market` the [demo prices](#demo-prices), which are not in Git |
| `data/models/order_cost` | The trained order cost model: `model.json` (spread and cost) and `day_pattern.json` (time of day and normal range). Not in Git |
| `src/trade_performer/agent` | The assistant: LangGraph flow, tools, prompts, and the check of its answers |
| `src/trade_performer/presenters` | Texts and number formats that both websites share |
| `src/trade_performer/api` | The API of the new website, and the command that starts both |
| `app.py`, `views`, `src/trade_performer/ui` | Streamlit pages |
| `web/src/app/domain` | Website: rules of the screens in plain TypeScript, for example filters, tickets, and scales |
| `web/src/app/application` | Website: what each page knows and can do, and what it needs from outside (`ports`) |
| `web/src/app/infrastructure` | Website: requests to the API, the address of the page, and what the browser stores |
| `web/src/app/presentation` | Website: the screens, with controls of Angular Material and styles of Tailwind CSS |
| `design` | The design of the new website: every screen as an HTML page, colours, and styles |
| `notebooks` | Fine-tuning of the search model in Google Colab, and storing it on Hugging Face |
| `scripts` | Set-up, demo data, papers, training of the order cost model, evaluation, and the register of search models |
| `.github/workflows` | The tests that GitHub runs |
| `docs` | Requirements (SRS) and Technical Implementation Plan |

The project follows the Clean Architecture: the domain knows nothing of the other layers, the use cases know only the domain and their own ports, and the database, the API, and the screens stand outside. `src/trade_performer/bootstrap.py` and `web/src/app/app.config.ts` are the only places that connect them. `tests/unit/test_architecture.py` checks this for all Python code of the app, without exceptions. `npm run lint` checks the website.

## Known limits

- US equities in US dollars only.
- The offline prices are unofficial and cover only the days of the demo trades, in regular hours. On some days there is one price every two or five minutes.
- Slippage needs the order time. Without it the app shows N/A and says why.
- The app does not know the bid and ask at the time of an order. It compares the fill with the last one-minute price before the order, so the slippage of a single trade is mostly movement of the price. The normal range shows how much of that is usual.
- The expected cost was learned from orders of private investors at ten US brokers, in regular trading hours. It is uncertain for the first days after a listing, new funds, stocks that hardly trade, and orders above 1 million USD. The cost level of a coming month can also be different. The page marks new listings and very large orders.
- With provider keys, prices are downloaded for each symbol and day as soon as new trades are in the blotter. With Alpaca this is free and took 16 to 40 seconds for the 67 symbols of the demo file. Databento uses credits and can take several minutes. The prices are then stored, so the next time is fast. Missing prices are looked up again after 15 minutes.
- FIX 4.2, 4.4, and FIXT.1.1 with FIX 5.0 are supported, for orders, cancels, replaces, and execution reports. The fee of a fill is read from tag 12 only when it is certain: with a known tag 13, in US dollars, and without further fees in tag 136.
- A fill closes a position only when symbol, broker, and strategy are the same. If a sell closes nothing for this reason, its findings say so.
- Each order on a ticket has one fill. Enter partial fills as separate tickets. A ticket cannot be changed: delete it and enter it again.
- The settings of an algorithm are stored and shown, but not evaluated: the app does not compare a fill with the VWAP or TWAP of the market.
