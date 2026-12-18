<div align="center">

# Practice Desk — Document Intelligence for Accountants

**Multi-tenant SaaS for accounting practices: isolated firm & client workspaces, tiered PDF/OCR extraction, background job recovery, and clause-level evidence search with visual citations.**

[![Live Demo](https://img.shields.io/badge/Live%20Demo-practice--desk--86bw.onrender.com-0284c7?style=for-the-badge&logo=render&logoColor=white)](https://practice-desk-86bw.onrender.com)
[![Tests](https://img.shields.io/badge/Pytest-11%20Passed-16a34a?style=for-the-badge&logo=pytest&logoColor=white)](backend/tests)
[![Evaluation](https://img.shields.io/badge/Eval%20Suite-8%2F8%20Checks-16a34a?style=for-the-badge&logo=checkmarx&logoColor=white)](EVALUATION.md)

### Tech Stack

![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white)
![SQLAlchemy](https://img.shields.io/badge/SQLAlchemy-D71F00?style=flat-square&logo=sqlalchemy&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite%20FTS5-003B57?style=flat-square&logo=sqlite&logoColor=white)
![Google Gemini](https://img.shields.io/badge/Gemini%203.5%20Flash%20Lite-8E75B2?style=flat-square&logo=googlegemini&logoColor=white)
![React](https://img.shields.io/badge/React%2018-61DAFB?style=flat-square&logo=react&logoColor=black)
![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?style=flat-square&logo=typescript&logoColor=white)
![Vite](https://img.shields.io/badge/Vite-646CFF?style=flat-square&logo=vite&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-2496ED?style=flat-square&logo=docker&logoColor=white)

</div>

---

## Live Demo

- **URL**: [https://practice-desk-86bw.onrender.com](https://practice-desk-86bw.onrender.com)
- **Demo Password** (for all seeded accounts below): `demo-password-123`

| Role | Email | Scope |
|---|---|---|
| Firm 1 Owner | `owner@northstar.demo` | Northstar Advisory LLP (all 3 clients: `JUNIPER`, `MERIDIAN`, `CEDAR`) |
| Accountant | `alice@northstar.demo` | Assigned to `JUNIPER` & `MERIDIAN` only (`CEDAR` denied `403`) |
| Accountant | `bob@northstar.demo` | Assigned to `CEDAR` only |
| Client User | `juniper.client@northstar.demo` | `JUNIPER` workspace only |
| Firm 2 Owner | `owner@apex.demo` | Apex Tax & Audit (`APEX-LOG` — isolated from Firm 1) |

---

## Screenshots

### 1. Extraction Inspector (`vision_ocr` + Structured Invoice + Source Page)
![Extraction Inspector](docs/screenshots/inspector.png)

### 2. Evidence Chat (Buried Clause Retrieval + Grounded Citations + Scoped Cache)
![Evidence Chat](docs/screenshots/evidence_chat.png)

### 3. Multi-Tenant Firm & Client Access Management
![Manage Firm Modal](docs/screenshots/manage_firm.png)

---

## Core Capabilities

- **Multi-Tenant Firm & Client Isolation**:
  - Signup creates an isolated solo or named firm (`owner`) and never grants access to existing firms.
  - Server-side RBAC (`owner`, `admin`, `accountant`, `client_user`) enforced on files, job status, extraction JSON, exports, page images/crops, search, and chat sessions.
  - Switching client workspaces resets chat context immediately.
- **Tiered Document Extraction & Traceability**:
  - **Tier 1 (`PyMuPDF` + `pdfplumber`)**: Reading-order text, dense multi-page tables (e.g., 173-row GST register), and normalized `0..1000` bounding boxes.
  - **Tier 2 (`Gemini Vision` + `RapidOCR` fallback)**: Handles scanned PDFs, mixed-format packets, rotated images, and handwritten notes, flagging illegible/ambiguous regions rather than guessing.
  - Structured invoice parser keeps missing values `null` (distinct from `0`) and flags row-sum vs. displayed-total mismatches.
- **Idempotent Background Processing & Recovery**:
  - Uploads return `202 Accepted` immediately with `document_id` and `job_id` (`Queued -> Processing -> Ready | Failed` with `failure_stage`).
  - Exact-bytes `SHA-256` deduplication per workspace; same filename with different bytes creates a new document.
  - Safe retries clean up partial artifacts so retries never duplicate output; broken files fail without blocking other jobs.
- **Clause-Level Hybrid Search & Scoped Query Cache**:
  - SQLite `FTS5` + hierarchical section tracking + multi-term coverage retrieves buried clauses (e.g., Page 13 override in a 24-page agreement) and returns `"Not found in the indexed documents."` when unsupported.
  - Scoped cache keyed by `firm_id:client_id:doc_scope:query:index_version:model_id` automatically invalidates when new documents become `Ready`.

---

## Architecture & Evaluation Docs

| Document | Contents |
|---|---|
| [HLD/README.md](HLD/README.md) | System diagram with tenant boundaries, scale assumptions, backlog/latency signals, per-firm OCR limits, degradation & cost trade-offs |
| [LLD/README.md](LLD/README.md) | ER data model, API contracts, RBAC matrix, job state machine, retry/dedup rules, citation mapping, upload-to-search sequence diagram |
| [EVALUATION.md](EVALUATION.md) | 8 repeatable checks across extraction, retrieval, cache invalidation, recovery, and cross-tenant isolation |

---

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
Interactive OpenAPI docs: `http://127.0.0.1:8000/docs`.

### 2. Frontend (React + Vite + TypeScript)
```bash
cd frontend
npm install
npm run dev
```
Open `http://127.0.0.1:5173`.

---

## Running Tests & Evaluation
```bash
cd backend
./.venv/bin/pytest -v
./.venv/bin/python eval_suite.py
```

---

## Single-Container Deployment (Docker / Render)
FastAPI automatically serves `frontend/dist` when present, deploying both backend and frontend as one service:
- **Docker**: `docker build -t practice-desk . && docker run -p 8000:8000 -e SECRET_KEY=your-secret practice-desk`
- **Render**: Connect this repository using [render.yaml](render.yaml) and set `GEMINI_API_KEY` in the service's Environment Variables.

---

## Input Limits & Disclosed Tools / APIs
- **Accepted formats**: `PDF`, `PNG`, `JPEG` (validated by extension and magic bytes).
- **Limits**: `25 MB` max per file, `50` non-failed documents per client workspace (configurable via `.env`).
- **Backend**: `FastAPI`, `SQLAlchemy`, `SQLite` (`WAL` + `FTS5`), `PyJWT`, `bcrypt`.
- **Extraction & AI**: `PyMuPDF` (`fitz`), `pdfplumber`, `Pillow`, `rapidocr-onnxruntime` (local fallback), `google-genai` (`gemini-3.5-flash-lite` when `GEMINI_API_KEY` is configured).
- **Frontend**: `React 18`, `TypeScript`, `Vite`, `lucide-react`.
