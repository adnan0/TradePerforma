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

1. **Overview**: create a session.
2. **Import**: choose `data/samples/demo_executions.csv`, set the timezone to America/New_York, validate the file, and import it. `demo_with_errors.csv` shows how bad rows are reported, and `demo_orders.fix` goes in the FIX tab.
3. **Performance**: run an analysis and look through the tabs.
4. **Knowledge base**: search the published evidence that the assistant uses.
5. **Assistant**: ask a question. This needs a language model (see below).

Your data stays until you delete the session on the Overview page.

The interface is written for trading professionals, so it calls the papers "published market evidence". `tests/e2e/test_pages.py` checks the wording. Look and colours are set in `.streamlit/config.toml`. When something fails unexpectedly, the page shows a short message and the details are in the terminal.

The demo trades are synthetic. The prices around them come from a public sample. See [data/samples/SOURCES.md](data/samples/SOURCES.md).

## Settings (`.env`)

| Setting | Use |
|---|---|
| `LLM_API_KEY` | Your Claude API key. Create it at [platform.claude.com](https://platform.claude.com). API use is paid with credits. |
| `LLM_PROVIDER`, `LLM_MODEL` | Language model for the assistant: `anthropic` and `claude-opus-5-6`. For an OpenAI-compatible service, use `openai` and set `LLM_BASE_URL`. |
| `LLM_EFFORT` | Claude only: `low`, `medium`, or `high`. Lower is cheaper and faster. It applies to writing the answer; the steps before it always use `low`. |
| `LLM_DAILY_BUDGET`, `LLM_TOTAL_BUDGET` | Limits in US dollars, 0.50 a day and 4.50 in total unless you change them. See [What the assistant costs](#what-the-assistant-costs). |
| `DATABENTO_API_KEY`, `TWELVE_DATA_API_KEY` | Real market data. Without them the app uses the offline sample, which covers AAPL, MSFT, and TSLA from January to March 2025. |
| `ALPACA_API_KEY`, `ALPACA_SECRET_KEY` | Latest price only (IEX feed) |
| `MARKET_DATA_OFFLINE=true` | Use only the offline sample, even when keys are set. Good for demos: nothing is spent and the figures stay the same. |
| `APP_ROLE=maintainer` | Shows the list of papers on the Knowledge base page, which other users do not see. There you can also add and remove papers and switch on Historical Events. Restart the app after a change. |
| `MIN_SIMILARITY` | Lowest similarity a passage needs. Every model needs its own value. 0.42 belongs to `Snowflake/snowflake-arctic-embed-m-v1.5` and comes from `scripts/evaluate_retrieval.py`; `BAAI/bge-small-en-v1.5` needs 0.70. |

`config/symbol_map.csv` holds the symbols that a data provider writes differently. Limits and scoring rules are in `config/analysis_defaults.yaml`. Every run stores the settings it used.

The assistant sends your question, the last messages, and the results it needs (figures, rule findings, market prices, passages from papers) to Anthropic. It does not send your files or the full list of trades. Claude Opus 5.6 requires 30-day data retention there. Do not type account numbers into questions.

To test the language model, run the demo analysis in the app and then `scripts/evaluate_assistant.py --sample`, which asks six questions and shows the cost. Without `--sample` it asks all 38 and starts no new question once the run has cost 2.50 US dollars (`--max-cost`). The limits in `.env` apply as well, so raise `LLM_DAILY_BUDGET` for a full run. It reports each target from SRS Section 9.5 and writes the answers to `.local/evaluation` for the two checks that a person must make.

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
.venv\Scripts\python -m pytest tests\integration tests\e2e      # uses the separate test database
.venv\Scripts\python scripts\benchmark.py                       # speed on 10,000 fills
.venv\Scripts\python scripts\evaluate_retrieval.py              # does search find the right paper?
.venv\Scripts\python scripts\evaluate_assistant.py              # scores the language model on 38 questions; makes paid calls
```

GitHub also runs the code-style check and all tests, on Linux with a temporary PostgreSQL 18 database, after every push to `main` and for every pull request (`.github/workflows/tests.yml`). It needs no keys and makes no paid calls. The results are under **Actions** in the repository. To see them before a change reaches `main`, push the change to a branch and open a pull request.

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

## Where things are

| Folder | Contents |
|---|---|
| `src/trade_performer/domain` | Trading rules and calculations, without any input or output |
| `src/trade_performer/application` | Use cases: import, analyse, research, compare, ask |
| `src/trade_performer/infrastructure` | Database, file and FIX readers, market data, search index, models |
| `src/trade_performer/agent` | The assistant: LangGraph flow, tools, prompts, and the check of its answers |
| `app.py`, `views` | Streamlit pages |
| `notebooks` | Fine-tuning of the search model in Google Colab, and storing it on Hugging Face |
| `scripts` | Set-up, demo data, papers, evaluation, and the register of search models |
| `.github/workflows` | The tests that GitHub runs |
| `docs` | Requirements (SRS) and Technical Implementation Plan |

## Known limits

- US equities in US dollars only.
- The offline prices are unofficial, have no volume, and miss the first and last five minutes of each day.
- Slippage needs the order time. Without it the app shows N/A and says why.
- With provider keys, the first analysis of a period downloads one-minute prices for each symbol and day. This uses credits and can take several minutes. The prices are then stored, so later runs are fast.
- FIX 4.2, 4.4, and FIXT.1.1 with FIX 5.0 are supported, for orders, cancels, replaces, and execution reports.
