# TRADE PERFORMER

A post-trade analysis assistant for US equities. Import your trades (CSV, JSON, or FIX), see how well they were executed, and ask questions about the results. Python calculates every number. The language model only chooses tools and writes the explanation, and each figure in its answer is checked against the tool results before you see it.

This is an atomcamp AI Bootcamp final project for learning. It does not place orders, predict prices, or give investment advice.

## Set up (Windows, PowerShell)

You need Python 3.14 and PostgreSQL 18 (only its programs; the app runs its own private database on port 5433).

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.lock
.venv\Scripts\python -m pip install --no-deps -e .
.venv\Scripts\python scripts\dev_db.py start          # creates the database and the .env file
.venv\Scripts\python -m alembic upgrade head          # creates the tables
.venv\Scripts\python scripts\seed_events.py           # loads the event list
.venv\Scripts\python scripts\ingest_research.py       # indexes the papers; downloads a small model the first time
.venv\Scripts\python -m streamlit run app.py
```

If PostgreSQL is not in `C:\Program Files\PostgreSQL\18\bin`, set `PG_BIN` first. If port 5433 is taken, set `PG_PORT`. After a restart of the computer, only `dev_db.py start` and the last line are needed. `dev_db.py stop` stops the database.

The app and the tests use separate database logins. Neither is an administrator, and each can open only its own database.

## Try it with the demo files

1. **Home**: create a session.
2. **Data Import**: choose `data/samples/demo_executions.csv`, set the timezone to America/New_York, check the file, and import it. `demo_with_errors.csv` shows how bad rows are reported, and `demo_orders.fix` goes in the FIX tab.
3. **Analysis**: run the analysis and look through the tabs.
4. **Research Library**: search the papers.
5. **Assistant**: ask a question. This needs a language model (see below).

Your data stays until you delete the session on the Home page.

The demo trades are synthetic. The prices around them come from a public sample. See [data/samples/SOURCES.md](data/samples/SOURCES.md).

## Settings (`.env`)

| Setting | Use |
|---|---|
| `LLM_API_KEY` | Your Claude API key. Create it at [platform.claude.com](https://platform.claude.com). API use is paid with credits. |
| `LLM_PROVIDER`, `LLM_MODEL` | Language model for the assistant: `anthropic` and `claude-opus-5-6`. For an OpenAI-compatible service, use `openai` and set `LLM_BASE_URL`. |
| `LLM_EFFORT` | Claude only: `low`, `medium`, or `high`. Lower is cheaper and faster. |
| `DATABENTO_API_KEY`, `TWELVE_DATA_API_KEY` | Real market data. Without them the app uses the offline sample, which covers AAPL, MSFT, and TSLA from January to March 2025. |
| `ALPACA_API_KEY`, `ALPACA_SECRET_KEY` | Latest price only (IEX feed) |
| `MARKET_DATA_OFFLINE=true` | Use only the offline sample, even when keys are set. Good for demos: nothing is spent and the figures stay the same. |
| `APP_ROLE=maintainer` | Lets you add papers and switch on Historical Events (both on the Research Library page) |
| `MIN_SIMILARITY` | Lowest similarity a passage needs. The value 0.70 comes from `scripts/evaluate_retrieval.py`. |

`config/symbol_map.csv` holds the symbols that a data provider writes differently. Limits and scoring rules are in `config/analysis_defaults.yaml`. Every run stores the settings it used.

The assistant sends your question, the last messages, and the results it needs (figures, rule findings, market prices, passages from papers) to Anthropic. It does not send your files or the full list of trades. Claude Opus 5.6 requires 30-day data retention there. Do not type account numbers into questions.

To test the language model, run the demo analysis in the app and then `scripts/evaluate_assistant.py --sample`, which asks six questions and shows the cost. Without `--sample` it asks all 36 and starts no new question once the estimated cost reaches 2.50 US dollars (`--max-cost`). It reports each target from SRS Section 9.5 and writes the answers to `.local/evaluation` for the two checks that a person must make.

**Never share or commit `.env`.** Leave out `.env`, `.local`, and `.venv` when you hand in the project.

## Research papers

`data/research/catalogue.yaml` lists the papers with their licences. A maintainer can also add or remove papers on the Research Library page. To add one here, put the PDF in `data/research`, add an entry, and run `ingest_research.py` again. Papers marked `NOT_CLEARED` are not searched. Papers marked `PERSONAL_STUDY` are searched, but their PDFs are in `data/research/private`, which Git ignores, because no licence to share the files was found. Leave that folder out when you publish the project; `ingest_research.py` then reports these papers as missing and indexes the rest. The model is not trained on the papers: the app finds the relevant passages and gives them to the model together with the question, so every statement can be traced to a page.

## Tests

```powershell
.venv\Scripts\python -m pytest tests\unit                       # no database needed
.venv\Scripts\python -m pytest tests\integration tests\e2e      # uses the separate test database
.venv\Scripts\python scripts\benchmark.py                       # speed on 10,000 fills
.venv\Scripts\python scripts\evaluate_retrieval.py              # does search find the right paper?
.venv\Scripts\python scripts\evaluate_assistant.py              # scores the language model on 36 questions; makes paid calls
```

## Where things are

| Folder | Contents |
|---|---|
| `src/trade_performer/domain` | Trading rules and calculations, without any input or output |
| `src/trade_performer/application` | Use cases: import, analyse, research, compare, ask |
| `src/trade_performer/infrastructure` | Database, file and FIX readers, market data, search index, models |
| `src/trade_performer/agent` | The assistant: LangGraph flow, tools, prompts, and the check of its answers |
| `app.py`, `views` | Streamlit pages |
| `docs` | Requirements (SRS) and Technical Implementation Plan |

## Known limits

- US equities in US dollars only.
- The offline prices are unofficial, have no volume, and miss the first and last five minutes of each day.
- Slippage needs the order time. Without it the app shows N/A and says why.
- With provider keys, the first analysis of a period downloads one-minute prices for each symbol and day. This uses credits and can take several minutes. The prices are then stored, so later runs are fast.
- FIX 4.2, 4.4, and FIXT.1.1 with FIX 5.0 are supported, for orders, cancels, replaces, and execution reports.
