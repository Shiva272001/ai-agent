# Multi-Agent AI Research & Data Analyst

Upload CSV/Excel files, ask in plain English, and five LangGraph agents clean, analyze, chart and report on your data.
**Google Gemini is the only external API used.**

## Architecture

```
Browser (Bootstrap + Plotly.js)  ──fetch/polling──►  Flask (auth, validation, routes)
                                                         │ background thread per run
                                                         ▼
 START → Coordinator → Cleaning → Analyst → Visualization → Report → END
          (Gemini)      pandas     pandas     Plotly+MPL    (Gemini + ReportLab)
              └── conditional edges: visualization / report are skipped if the plan doesn't need them,
                  and any agent failure routes straight to END
SQLite: users, datasets, analysis_runs, run_steps (real per-agent status shown in the UI)
```

**Safety design**
- Gemini only (1) turns your prompt into a JSON *plan* validated by Pydantic and (2) writes narrative text.
- All numbers come from pandas/numpy via a fixed whitelist: `describe, top_n, group_agg, monthly_trend, pct_share, correlation`.
- No `exec`/`eval`/generated code. Column names from Gemini are mapped to real columns or discarded.
- The narrative is **verified**: any number not present in the computed facts causes it to be rejected and replaced with a rule-based narrative.
- If no API key is set (or Gemini errors), the app falls back to a keyword planner and says so in the UI. It never fakes results.
- The API key lives only in the server-side `.env`. Uploads are checked for extension, size, content signature and parseability.
- Privacy note: column names, dtypes and 3 sample values per column, plus computed facts, are sent to Gemini. Raw files never are.

## Setup (VS Code)

```bash
python -m venv venv
venv\Scripts\Activate.ps1          # Windows PowerShell   |   source venv/bin/activate   (macOS/Linux)
pip install -r requirements.txt
copy .env.example .env             # Windows              |   cp .env.example .env
```
Edit `.env`: set `SECRET_KEY` (`python -c "import secrets; print(secrets.token_hex(32))"`) and `GEMINI_API_KEY`
(from https://aistudio.google.com). If a model name errors, change `GEMINI_MODEL`.

In VS Code: `Ctrl+Shift+P` → *Python: Select Interpreter* → pick `venv`.

## Run

```bash
python app.py
```
Open http://127.0.0.1:5000, register, go to **New Analysis**, upload `sample_data/sales_data.csv`.
The database (`instance/app.db`) is created automatically on first start.

## Test prompts
1. `Analyze my sales data, identify the top five products, calculate monthly revenue, detect sales trends, create visualizations, and generate a PDF report.`
2. `Show the percentage share of revenue by region as a pie chart.`
3. `Find correlations between the numeric columns.`
4. `Show the top 3 products by quantity and the average revenue by region.`

## Automated tests
```bash
pytest -v
```
Covers cleaning, statistics (checked against independent pandas results), LangGraph routing, the Gemini path (mocked), number verification, upload validation, auth, per-user isolation, chart + PDF generation.

## Manual test checklist
| Area | How | Expected |
|---|---|---|
| Upload | Upload `sales_data.csv` and `.xlsx` | 432 rows, 7 columns, preview shown |
| Validation | Rename a `.txt` to `.csv` with binary content, or upload a `.exe` | Clear red error message |
| Cleaning | Run prompt 1 | 12 duplicates removed, 25 missing values handled, `Revenue` text → number |
| Agent flow | Watch the workflow panel | Nodes go Waiting → Running → Done with timings |
| Routing | Run prompt 2 (no "report") | Report agent shows *Skipped*, no PDF button |
| Charts | Any run with charts | Interactive Plotly charts; theme toggle re-colors them |
| PDF | Prompt 1 → *PDF report* | 3-page PDF with tables, charts, recommendations |
| Errors | Stop and restart with no `GEMINI_API_KEY` | Badge shows rule-based mode; analysis still works |

## Project layout
```
app.py, config.py, requirements.txt, .env.example
app/            Flask app factory, models, auth/, main/ routes
app/agents/     coordinator, cleaning, analyst, visualization, report, graph (LangGraph), llm (Gemini)
app/tools/      cleaning_tools, analysis_tools (whitelist), chart_tools, pdf_tools
app/services/   file_service (validation), run_service (background execution + step logging)
app/templates/  base, login, register, dashboard, analyze, history, error
app/static/     css/style.css, js/app.js (theme), js/analyze.js (upload, chat, workflow, charts)
sample_data/    sales_data.csv, sales_data.xlsx, generate_samples.py
tests/          pytest suite
storage/        uploads, cleaned, charts, reports (git-ignored)   logs/app.log
```

## Notes and limits
- Excel: the first sheet is read. CSV delimiter (`, ; tab |`) is auto-detected. Max 10 MB (`MAX_UPLOAD_MB`), 200,000 rows.
- Missing numbers are filled with the column median and missing text with "Unknown". Every fill is listed in the report. Outliers are flagged, never removed.
- Runs execute in a background thread and the UI polls for status. For multi-user production use, move to a task queue (Celery/RQ) and a production WSGI server.
