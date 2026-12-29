# AI Sales Analyst

A local AI-powered CRUD REST API built with **Python**, **FastAPI**, **SQLAlchemy**, **SQLite** (`sales.db`), and **Ollama** (`llama3.2:3b`). Manage sales records over REST, then ask plain-English questions that a local Llama model translates into read-only SQL, runs safely against `sales`, and summarizes in one sentence. No paid API or cloud AI service is used.

## Architecture

```mermaid
flowchart LR
    Client["Client (curl / HTTP)"] --> API["FastAPI (127.0.0.1:8000)"]
    API -->|CRUD / History| ORM["SQLAlchemy Session"]
    ORM --> DB[("SQLite sales.db\n(sales, query_history)")]
    API -->|"POST /ai/ask"| AI["Ollama Client (httpx)\ntemperature=0, stream=false"]
    AI -->|"http://localhost:11434/api/chat"| Ollama["Ollama (llama3.2:3b)"]
    AI -->|"Untrusted SQL"| Safety["SQL Safety Layer\n1 SELECT only + mode=ro +\nset_authorizer + 100 rows + 5s"]
    Safety --> DB
    Safety -->|"Columns + Rows"| AI
    AI -->|"One-sentence answer"| API
```

## Setup

### 1. Prerequisites

- Python 3.14+ (tested on Python 3.14.7)
- [Ollama](https://ollama.com) running locally on `http://localhost:11434`

Pull the local model:

```bash
ollama pull llama3.2:3b
```

*(On Windows, if `ollama` is not yet on `PATH`, run `& "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe" pull llama3.2:3b`.)*

### 2. Virtual environment and dependencies

**Linux / WSL:**

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

**Windows (PowerShell):**

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 3. Seed the database

`seed.py` creates `sales.db` (if missing) and inserts 500 deterministic sales rows dated in 2026 across 10 products, 4 categories (`Accessories`, `Electronics`, `Home`, `Office`), and regions `North`, `South`, `East`, `West` (fixed seed `42`). Rerunning it skips seeding if rows already exist so no duplicates are created.

```bash
.venv/bin/python seed.py
# Windows PowerShell: .\.venv\Scripts\python.exe seed.py
```

### 4. Configuration (environment variables)

| Variable | Default | Purpose |
| --- | --- | --- |
| `OLLAMA_MODEL` | `llama3.2:3b` | Local Ollama model name |
| `OLLAMA_TIMEOUT_SECONDS` | `60` | `httpx` timeout for Ollama requests |
| `DATABASE_PATH` | `./sales.db` | Path to the SQLite database file |

### 5. Run the API

```bash
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
# Windows PowerShell: .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

### 6. Run tests

```bash
.venv/bin/pytest -v
# Windows PowerShell: .\.venv\Scripts\python.exe -m pytest -v
```

Latest verified test run: **`55 passed, 1 warning`** (the warning is a `StarletteDeprecationWarning` from `fastapi.testclient` recommending `httpx2`).

## Endpoints & `curl` Examples

Revenue is **not** stored in the `sales` table; it is computed as `quantity * unit_price`.

### Health check

```bash
curl http://127.0.0.1:8000/health
```

### Create a sale (`201 Created`)

```bash
curl -X POST http://127.0.0.1:8000/sales \
  -H "Content-Type: application/json" \
  -d '{
    "sale_date": "2026-06-15",
    "product": "Laptop",
    "category": "Electronics",
    "region": "North",
    "quantity": 2,
    "unit_price": 999.99
  }'
```

### List sales (`limit`, `offset`)

```bash
curl "http://127.0.0.1:8000/sales?limit=5&offset=0"
```

### Get a sale by ID (`200 OK` / `404 Not Found`)

```bash
curl http://127.0.0.1:8000/sales/1
```

### Update a sale (`200 OK` / `404 Not Found`)

```bash
curl -X PUT http://127.0.0.1:8000/sales/1 \
  -H "Content-Type: application/json" \
  -d '{
    "sale_date": "2026-06-15",
    "product": "Laptop",
    "category": "Electronics",
    "region": "West",
    "quantity": 3,
    "unit_price": 999.99
  }'
```

### Delete a sale (`204 No Content` / `404 Not Found`)

```bash
curl -X DELETE http://127.0.0.1:8000/sales/1
```

### Ask a question in plain English (`POST /ai/ask`)

```bash
curl -X POST http://127.0.0.1:8000/ai/ask \
  -H "Content-Type: application/json" \
  -d '{"question": "What is the total revenue by region, ordered from highest to lowest?"}'
```

Example real response from local `llama3.2:3b`:

```json
{
  "answer": "The total revenue by region, ordered from highest to lowest, is East with $429,491.44, followed by North with $389,632.66, then South with $351,495.07, and finally West with $302,431.50.",
  "sql": "SELECT ROUND(SUM(quantity * unit_price), 2) AS total_revenue, region FROM sales GROUP BY region ORDER BY total_revenue DESC",
  "columns": ["total_revenue", "region"],
  "rows": [[429491.44, "East"], [389632.66, "North"], [351495.07, "South"], [302431.5, "West"]],
  "response_time_ms": 23657
}
```

Every attempt (both successes and failures) is saved to `query_history`.

### History endpoints

```bash
curl http://127.0.0.1:8000/history
curl -X DELETE http://127.0.0.1:8000/history/1
```

## SQL Safety Design

All model-generated SQL is treated as untrusted and must pass every layer in [app/sql_safety.py](app/sql_safety.py):

1. **Single `SELECT` validation:** Scans outside string literals, rejects empty queries, comments (`--`, `/*`), multiple statements (anything after `;`), non-`SELECT` statements (including `WITH` CTEs), and forbidden write/DDL/meta keywords (`DELETE`, `DROP`, `UPDATE`, `INSERT`, `ALTER`, `CREATE`, `ATTACH`, `PRAGMA`, etc.).
2. **Read-only SQLite connection:** Opens `sales.db` with URI `?mode=ro` and executes `PRAGMA query_only = ON`.
3. **`set_authorizer` allowlist:** Only allows `SQLITE_SELECT`, `SQLITE_READ` on the `sales` table (blocking `query_history`, `sqlite_master`, and any other table), and an explicit allowlist of safe aggregate, date/time (`strftime`, `date`, `datetime`, `julianday`, `time`, `unixepoch`), math, conditional, and string functions (blocking functions like `zeroblob`).
4. **Row limit:** Reads at most **100 rows** using `cursor.fetchmany(100)`.
5. **Timeout:** Uses SQLite's `set_progress_handler` to abort queries exceeding **5 seconds** (`SQLTimeoutError`, HTTP `504`).

`tests/test_sql_safety.py` verifies both the full validator pipeline and direct `set_authorizer` bypass attempts for `DELETE`, `DROP`, `UPDATE`, multiple statements, and reading `query_history`.

## Evaluation Results

`eval/questions.json` contains **30 questions** with reference SQL (**20 `tune`**, **10 `test`**). None of the `test` questions are placed in the system prompt (verified by `tests/test_eval.py`).

Run the evaluation against your local Ollama server:

```bash
.venv/bin/python eval/run_eval.py
```

Real measured results against `llama3.2:3b` on the seeded 500-row `sales.db`:

- **Total:** `27/30` passed (**`90.0%` accuracy**)
  - **`tune`:** `19/20` (**`95.0%`**)
  - **`test`:** `8/10` (**`80.0%`**)
- **Failures:** `3`
- **Average response time (SQL generation + execution):** `4243.1 ms`

Observed failures:

| ID | Split | Question | What happened |
| --- | --- | --- | --- |
| `#16` | `tune` | Which product sold the most total units? | Returned `[['Desk Lamp']]` (right product, omitted the `SUM(quantity)` column `646`). |
| `#26` | `test` | What is the total revenue by month in 2026, ordered by month? | Divided `SUM(quantity * unit_price)` by `12.0` even though it already grouped by month. |
| `#30` | `test` | How many Desk Lamp sales happened in the first half of 2026? | Compared `strftime('%Y-%m', sale_date)` (`'2026-01'`) `BETWEEN '2026-01-01' AND '2026-06-30'`, excluding January (`24` vs `25`). |

## `systemd` Deployment (Linux / WSL 2 with systemd)

The unit file is at [deploy/ai-sales-analyst.service](deploy/ai-sales-analyst.service). Before installing it, edit `User`, `WorkingDirectory`, and `ExecStart` to match your Linux username and project folder.

```bash
# Install and enable on boot
sudo cp deploy/ai-sales-analyst.service /etc/systemd/system/ai-sales-analyst.service
sudo systemd-analyze verify /etc/systemd/system/ai-sales-analyst.service
sudo systemctl daemon-reload
sudo systemctl enable --now ai-sales-analyst.service

# Check status and control the service
sudo systemctl status ai-sales-analyst.service
sudo systemctl restart ai-sales-analyst.service
sudo systemctl stop ai-sales-analyst.service

# View logs
journalctl -u ai-sales-analyst.service -f
```

## Limitations

- **Small local model accuracy:** `llama3.2:3b` scored `90.0%` overall (`80.0%` on held-out `test` questions) and can still produce subtle SQL mistakes such as dividing grouped totals by 12 or mixing date formats in `BETWEEN`.
- **Latency and memory:** On CPU-only hardware, SQL generation averaged `4.2s` per query (the first end-to-end `/ai/ask` call took `23.7s` including cold model load and answer generation). `llama3.2:3b` also needs roughly 2–3 GB of free RAM.
- **No live `systemd` verification on Windows:** Development and tests ran natively on Windows; `deploy/ai-sales-analyst.service` directives are checked by `tests/test_service_file.py`, but `systemd-analyze verify` and `systemctl` must be run on Linux (or WSL 2 Ubuntu with `systemd` enabled).
- **Query scope:** AI queries are restricted to a single `SELECT` against `sales` with no `WITH` CTEs, a 100-row cap, and a 5-second timeout.
- **No authentication or TLS:** The server binds to `127.0.0.1:8000` and is intended for local use only.
- **Seeding behavior:** `seed.py` skips inserting if `sales` already contains any row; it prevents duplicates on rerun but will not top up a partially populated table.
