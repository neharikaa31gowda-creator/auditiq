# AuditIQ — AI-Powered Enterprise Audit and Compliance Platform

AuditIQ is a working audit assistant for finance and risk teams. Upload a
transaction file, and it:

- detects anomalous transactions with an explainable ML model,
- scores each transaction's risk (0–100) with human-readable reasons,
- cites the relevant rule from a local compliance rulebook for each finding,
- generates a real audit report (JSON + Markdown) from the actual findings,
- and routes findings through a human approval workflow
  (pending → approved / rejected / escalated) with a full audit trail.

> **Status:** a student portfolio project by Neharika (CS Engineering,
> AI/ML). It is **not** a certified audit tool, it holds **no real client
> data**, and its compliance rules are **illustrative, not legal advice**.
> All built-in data is clearly labelled **synthetic**.

## Why this matters

Audit and risk teams at firms like Deloitte, PwC, EY and KPMG spend much of
their time on the same pattern: find the unusual transactions, explain why
they are unusual, cite the rule that applies, and get a human to decide.
AuditIQ automates the first three steps and keeps the human in charge of
the last one — which is exactly how a real audit workflow should work.

## Architecture

```mermaid
flowchart LR
    U[Reviewer / browser] -->|CSV, documents, API key| FE[Static dashboard<br/>static/index.html]
    FE -->|REST + X-API-Key| API[FastAPI<br/>app/main.py]
    API --> ML[IsolationForest<br/>app/ml.py]
    API --> RAG[TF-IDF retrieval<br/>app/rag.py]
    API --> DB[(SQLite<br/>SQLAlchemy)]
    ML --> DB
    RAG --> RB[Compliance rulebook<br/>data/compliance_rules.json]
    API --> REP[Audit report<br/>JSON + Markdown]
```

## How the ML works

**Anomaly detection — IsolationForest (scikit-learn).**
Features per transaction: amount, log-amount, day of week, weekend flag,
round-amount flag, and one-hot category / department. The model is trained
on the uploaded dataset itself (`contamination=0.08`, 200 trees,
`random_state=42`), so it learns what "normal" looks like for *that*
dataset. Its decision function is scaled to an anomaly score 0–100.

**Risk score (0–100) — explainable, not a black box.**
`risk = 0.55 × anomaly score + rule boosts`, capped at 100. Boosts:

| Signal | Boost | Reason shown to the reviewer |
| --- | --- | --- |
| Amount > 3 std devs above mean | +25 | exact z-score and amounts |
| Amount > 2 std devs above mean | +15 | exact z-score and amounts |
| Round amount ≥ $1,000 | +10 | "round amounts need supporting detail" |
| Vendor seen ≤ 2 times | +12 | rare-vendor warning |
| Duplicate vendor + amount + date | +20 | duplicate-payment flag |
| Weekend posting | +8 | day of week named |
| Anomaly score ≥ 70 | — | model score quoted |

Every boost is returned as a readable reason on the finding, so a reviewer
can challenge it.

**Document intelligence — TF-IDF retrieval (scikit-learn).**
The rulebook (`data/compliance_rules.json`, rules like `SOX-01`,
`GST-02`, `AML-01`) and any uploaded `.txt`/`.md`/`.csv` documents are
indexed with TF-IDF. A query — or a finding's vendor, category and
description — returns the top matches with rule ID, excerpt and cosine
similarity score. These are the citations attached to findings and reports.

## Quick start

### Local

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # default API key: dev-auditiq-key (demo only)
uvicorn app.main:app --reload --port 8000
```

Open http://127.0.0.1:8000 — the dashboard. API docs: http://127.0.0.1:8000/docs

### Docker

```bash
docker compose up --build
# or: docker build -t auditiq . && docker run -p 8000:8000 auditiq
```

### Try it in 60 seconds

1. Click **Generate 2,000 synthetic transactions** (or load the 200-row
   sample in `data/sample_transactions.csv`).
2. Click **Run anomaly detection**.
3. Inspect findings, approve / reject / escalate one, then
   **Generate report**.

### Synthetic data

```bash
python scripts/generate_synthetic_data.py --count 2000 --out data/sample_transactions.csv
```

The generator creates realistic-looking transactions and injects labelled
anomalies (~4%): duplicate invoices, round amounts ($5,000 / $10,000 /
$15,000), weekend postings, and out-of-policy vendors. It is invented
data — never present it as real company data.

## API

All `/api/*` routes require the header `X-API-Key: <AUDITIQ_API_KEY>`
(default `dev-auditiq-key`, demo only — set a real secret in production
and put the app behind proper authentication).

| Method | Endpoint | What it does |
| --- | --- | --- |
| GET | `/health` | Service status + row counts (no auth) |
| GET | `/` | Dashboard |
| GET | `/api/stats` | Totals, risk by department, risk distribution |
| POST | `/api/upload-csv` | Upload CSV (`date, vendor, amount, category, department, description`) |
| POST | `/api/generate-synthetic` | `{"count": 2000}` — insert synthetic rows |
| GET | `/api/transactions` | Paginated list, optional `?department=` |
| POST | `/api/analyze` | Run IsolationForest; creates findings (risk ≥ 50) |
| GET | `/api/findings` | Filter by `status`, `department`, `min_risk` |
| GET | `/api/findings/{id}` | One finding with reasons + citations |
| POST | `/api/findings/{id}/status` | `{"status": "approved"\|"rejected"\|"escalated"\|"pending", "reviewer", "note"}` |
| GET | `/api/findings/{id}/trail` | Audit trail for a finding |
| POST | `/api/documents/upload` | Upload `.txt` / `.md` / `.csv` |
| GET | `/api/documents` | List uploaded documents |
| POST | `/api/documents/search` | `{"query", "top_k"}` → rule citations |
| GET | `/api/report` | JSON audit report from real findings |
| GET | `/api/report.md` | Same report as Markdown |
| POST | `/api/reset` | Delete all transactions, findings, documents |

Approval transitions are enforced: `pending → approved/rejected/escalated`,
`approved → escalated`, `rejected → escalated/pending`,
`escalated → approved/rejected/pending`. Invalid transitions return 400.

## Tests

```bash
python -m pytest -q
```

9 tests covering: health, auth rejection, CSV upload validation, anomaly
detection, risk scoring and department aggregation, document retrieval
citations, approval workflow transitions + audit trail, report generation
(JSON and Markdown), and error handling (empty analysis, unknown finding,
invalid input). CI runs them on every push (`.github/workflows/ci.yml`).

## Tech stack — and why each piece is there

| Technology | Justification |
| --- | --- |
| Python 3.12, FastAPI + Uvicorn | Typed, fast REST API with built-in `/docs` |
| SQLite + SQLAlchemy | Zero-setup persistence; enough for a demo, swappable via `DATABASE_URL` |
| scikit-learn (IsolationForest, TF-IDF) | Local, explainable ML — no API keys, no external LLM |
| pandas / numpy | CSV parsing and feature engineering |
| Static HTML/CSS/JS (no build step) | Dashboard served by FastAPI; every button calls a real endpoint |
| Docker + GitHub Actions | Reproducible runs and CI |

## Limitations and future improvements

- **Auth is a demo API key**, not production authentication; there is no
  per-user access control or role-based permissions.
- **SQLite is single-file** — fine for a demo, not for concurrent teams;
  PostgreSQL would be the next step.
- **The model trains on the uploaded data itself**, so with very small or
  very clean datasets the anomaly threshold is less meaningful; a
  pre-trained baseline and precision/recall evaluation on labelled data
  would improve this.
- **Rules are illustrative** (`SOX-01`, `GST-02`, …) — they are not a real
  firm's methodology and must not be used as legal or audit advice.
- **No OCR / PDF parsing yet** — documents are text only; adding PDF
  extraction and a vector database would extend document intelligence.
- **No streaming or real-time ingestion** — data arrives by CSV upload.
- Single-instance deployment; no background job queue for large analyses.
