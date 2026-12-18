# Practice Desk — Document Intelligence for Accountants

Multi-tenant SaaS prototype for accounting practices: isolated firms and client workspaces, background document extraction (digital PDFs, dense tables, scanned/rotated/handwritten pages), clause-level hybrid search with page/bounding-box citations, and scoped query caching.

## Architecture & Docs
- **High-Level Design**: [HLD/README.md](HLD/README.md)
- **Low-Level Design**: [LLD/README.md](LLD/README.md)
- **Evaluation Report**: [EVALUATION.md](EVALUATION.md)

## Local Setup & Run

### 1. Backend (FastAPI + Background Worker)
```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp ../.env.example .env   # Optional: add GEMINI_API_KEY for Vision OCR + LLM synthesis
uvicorn app.main:app --reload --port 8000
```
API docs are available at `http://127.0.0.1:8000/docs`.

### 2. Frontend (React + Vite + TypeScript)
```bash
cd frontend
npm install
npm run dev
```
Open `http://127.0.0.1:5173`.

## Running Tests & Repeatable Evaluation
```bash
cd backend
./.venv/bin/pytest -v
./.venv/bin/python eval_suite.py
```

## Single-Container Deployment (Render / Railway / Docker)
FastAPI automatically serves `frontend/dist` when present, so the entire app deploys as one web service:
- **Docker**: `docker build -t practice-desk . && docker run -p 8000:8000 -e SECRET_KEY=your-secret practice-desk`
- **Render**: Connect the public GitHub repo using [render.yaml](render.yaml) (free-tier Docker web service). Optionally set `GEMINI_API_KEY` in the platform's environment variables.

## Input Limits & Seeded Demo Accounts
- **Accepted formats**: `PDF`, `PNG`, `JPEG` (validated by extension and magic bytes).
- **Limits**: `25 MB` max per file, `50` non-failed documents per client workspace (configurable via `.env`).
- **Seeded Demo Accounts** (password: `demo-password-123`):
  - `owner@northstar.demo` (Firm 1: Northstar Advisory LLP — Owner)
  - `alice@northstar.demo` (Accountant assigned to `Juniper Transit` & `Meridian Venue Works`)
  - `bob@northstar.demo` (Accountant assigned to `Cedar Fulfilment`)
  - `juniper.client@northstar.demo` (Client User assigned to `Juniper Transit` only)
  - `owner@apex.demo` (Firm 2: Apex Tax & Audit — Owner)

## Tools, Libraries & Models Used
- **Backend**: `FastAPI`, `SQLAlchemy`, `SQLite` (`WAL` + `FTS5`), `PyJWT`, `bcrypt`.
- **Extraction & OCR**: `PyMuPDF` (`fitz`), `pdfplumber`, `Pillow`, `rapidocr-onnxruntime` (local CPU fallback), and optional `google-genai` (`gemini-2.5-flash` when `GEMINI_API_KEY` is set).
- **Frontend**: `React 18`, `TypeScript`, `Vite`, `lucide-react`.
