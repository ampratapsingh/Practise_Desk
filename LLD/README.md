# Practice Desk — Low-Level Design (LLD)

## 1. Data Model (ER Diagram)

```mermaid
erDiagram
    FIRM ||--o{ FIRM_MEMBERSHIP : has
    USER ||--o{ FIRM_MEMBERSHIP : holds
    FIRM ||--o{ CLIENT_WORKSPACE : owns
    CLIENT_WORKSPACE ||--o{ CLIENT_ASSIGNMENT : grants
    USER ||--o{ CLIENT_ASSIGNMENT : assigned_to
    CLIENT_WORKSPACE ||--o{ DOCUMENT : contains
    DOCUMENT ||--o{ PROCESSING_JOB : tracks
    DOCUMENT ||--o{ DOCUMENT_PAGE : has
    DOCUMENT ||--o| EXTRACTED_INVOICE : parses
    DOCUMENT ||--o{ DOCUMENT_CHUNK : indexes
    CLIENT_WORKSPACE ||--o{ CHAT_SESSION : scopes
    CHAT_SESSION ||--o{ CHAT_MESSAGE : contains
    CLIENT_WORKSPACE ||--o{ QUERY_CACHE : caches
```

## 2. API Contracts

### Auth & Tenancy
- `POST /api/auth/signup` -> `201`: Creates user + new isolated `Firm` (`owner`). Never joins an existing firm.
- `POST /api/auth/login` -> `200`: Returns JWT bearer token + user's firm memberships.
- `GET /api/auth/me` -> `200`: Current user + firms.
- `GET/POST /api/firms/{firm_id}/members` (`owner`/`admin` only): List or invite/create firm members.
- `GET /api/firms/{firm_id}/clients`: Lists all firm clients for `owner`/`admin`; lists only assigned clients for `accountant`/`client_user`.
- `POST /api/firms/{firm_id}/clients` (`owner`/`admin` only): Create client workspace.
- `POST /api/firms/{firm_id}/clients/{client_id}/assign` (`owner`/`admin` only): Assign firm member to client workspace.

### Documents, Jobs & Extraction
- `POST /api/firms/{firm_id}/clients/{client_id}/documents` -> `202 Accepted`: Batch upload (`PDF`, `PNG`, `JPEG`, max 25 MB/file, max 50 non-failed docs/workspace). Returns `document_id`, `job_id`, `sha256`, `deduplicated`.
- `GET .../documents` & `GET .../documents/{doc_id}`: List/get document metadata and status.
- `GET .../jobs/{job_id}`: Job status, `attempts`, `max_attempts`, `failure_stage`, `error_message`.
- `POST .../jobs/{job_id}/retry`: Resets a `Failed` job to `Queued` if `attempts < max_attempts`.
- `GET .../documents/{doc_id}/extraction`: Page-by-page transcription, structured tables/blocks, warnings, flagged regions, and parsed invoice.
- `GET .../documents/{doc_id}/export`: Downloadable JSON export.
- `GET .../documents/{doc_id}/pages/{page_number}/image?bbox=x0,y0,x1,y1&crop=false`: Upright PNG with optional highlight overlay or cropped region.

### Search & Chat
- `GET/POST .../chat/sessions`, `GET .../chat/sessions/{session_id}/messages`
- `POST .../chat/ask`: Grounded Q&A over `Ready` documents (`document_id` optional), returning `answer`, `citations`, `cache_hit`, `cache_key`, `index_version`, `model_id`.

## 3. Access Control Matrix

| Role | Create/List Firm Clients & Members | Access Assigned Client Docs/Chat/Exports | Access Unassigned Client in Same Firm | Access Other Firm |
|---|---|---|---|---|
| `owner` / `admin` | Allowed | Allowed (all firm clients) | N/A (all firm clients) | `403 Forbidden` |
| `accountant` | `403 Forbidden` | Allowed | `403 Forbidden` | `403 Forbidden` |
| `client_user` | `403 Forbidden` | Allowed (own workspace only) | `403 Forbidden` | `403 Forbidden` |

## 4. Job States, Retry & Deduplication Rules
- **State Machine**: `Queued -> Processing -> Ready | Failed`.
- **Startup Recovery**: On worker start, any job left in `Processing` from a prior crash is reset to `Queued` if `attempts < max_attempts`, else marked `Failed`.
- **Idempotent Retries**: Before running `extraction`, `cleanup_document_artifacts(db, doc_id)` deletes any partial `DocumentPage`, `ExtractedInvoice`, `DocumentChunk`, and `chunks_fts` rows for `doc_id`.
- **SHA-256 Deduplication**: Uploading identical bytes within the same `(firm_id, client_workspace_id)` where `status != 'Failed'` returns the existing `document_id` with `deduplicated: true`. Uploading different bytes with the same filename creates a new `document_id`.

## 5. Citation Mapping
- Every `DocumentPage` stores `image_path` (upright 150-DPI PNG) and `DocumentChunk` stores `page_number` (1-based), `section_title`, `bbox_json` (normalized `0..1000` `[x0, y0, x1, y1]`), and `text_anchor`.
- Every `CitationOut` includes `image_url = /api/firms/{firm_id}/clients/{client_id}/documents/{doc_id}/pages/{page_number}/image?bbox=...`, which enforces `require_client_access` before rendering the highlighted page or crop.

## 6. Upload-to-Search Sequence Diagram

```mermaid
sequenceDiagram
    participant C as Client UI
    participant API as FastAPI Router
    participant DB as SQLite / FTS5
    participant W as Background Worker

    C->>API: POST /documents (PDF/PNG/JPEG)
    API->>API: Validate magic bytes, size, SHA-256 dedup
    API->>DB: Insert Document(Queued) + ProcessingJob(Queued)
    API-->>C: 202 Accepted (document_id, job_id)

    W->>DB: Claim Queued job -> Processing (attempts += 1)
    W->>W: Cleanup prior artifacts (idempotent)
    W->>W: Tier 1 (PyMuPDF/pdfplumber) / Tier 2 (Orientation + Vision/RapidOCR)
    W->>DB: Write DocumentPage, ExtractedInvoice, DocumentChunk, chunks_fts
    W->>DB: Mark Ready + increment ClientWorkspace.index_version

    C->>API: POST /chat/ask (question)
    API->>DB: Check QueryCache (key includes index_version)
    alt Cache Miss
        API->>DB: Search chunks_fts WHERE status='Ready' AND firm_id & client_id
        API->>API: Synthesize grounded answer + citations
        API->>DB: Store QueryCache
    end
    API-->>C: 200 OK (answer, citations, cache_hit)
```
