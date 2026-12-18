# Practice Desk — High-Level Design (HLD)

## 1. System Architecture & Tenant Boundaries

```mermaid
flowchart LR
    U["Accountant / Client Browser"] -->|"HTTPS + JWT"| GW["API Gateway / FastAPI"]
    GW -->|"Auth + RBAC Guard<br/>(firm_id, client_id)"| API["Stateless App Tier"]

    API -->|"Write raw bytes<br/>firm_id/client_id/doc_id"| OBJ["Object Storage (S3 / Local FS)"]
    API -->|"Enqueue Job (202)<br/>SHA-256 Dedup"| DB[("Primary DB<br/>PostgreSQL / SQLite")]
    API -->|"Check Scoped Cache<br/>key: firm:client:doc:q:ver:model"| CACHE[("Query Cache")]
    API -->|"Hybrid Search<br/>status = Ready only"| IDX[("Search Index<br/>FTS5 / OpenSearch + Vector")]

    subgraph Workers["Async Processing Pool (Fair-Share Per-Firm)"]
        W1["Tier 1 Worker<br/>PyMuPDF + pdfplumber"]
        W2["Tier 2 OCR/Vision Worker<br/>Orientation + Gemini Vision / RapidOCR"]
    end

    DB -->|"Claim Queued Job"| W1
    OBJ -->|"Read File"| W1
    W1 -->|"Low text density / image"| W2
    W2 -->|"Transcription + BBoxes"| W1
    W1 -->|"Atomic Commit + Bump index_version"| DB
    W1 -->|"Upsert Chunks"| IDX
```

## 2. Production-Scale Assumptions (Thousands of Accountants)

| Dimension | Assumption |
|---|---|
| Firms (Tenants) | 2,000 independent accounting practices |
| Total Accountants & Client Users | 10,000 registered users (~2,500 daily active) |
| Client Workspaces | ~25,000 active workspaces (~12 per firm avg) |
| Document Inflow | ~50,000 documents/day (~250,000 pages/day; peak 10x during filing week = ~30 pages/sec) |
| Query Traffic | ~150,000 chat queries/day (~5–15 QPS sustained, ~40 QPS peak) |
| Average Document Mix | 70% digital PDFs (invoices, registers, agreements), 30% scanned/handwritten PDFs & images |

## 3. Independent Scaling Strategy
1. **Stateless API & Chat Tier**: Auto-scales horizontally on CPU / request latency (handles auth, upload streaming, cache lookups, and LLM orchestration).
2. **Tier 1 Digital Extraction Workers**: CPU-bound (`PyMuPDF` + `pdfplumber`), scales on `Queued` digital job depth. Fast (~50–200 ms/page).
3. **Tier 2 OCR / Vision Workers**: Memory/GPU/API-bound. Isolated in a separate worker pool so slow OCR scans never block digital PDFs or chat queries.
4. **Storage & Index**:
   - Raw PDFs and rendered page PNGs in S3-compatible object storage (lifecycle-tiered after 90 days).
   - Metadata, job state, and RBAC in PostgreSQL (partitioned/indexed by `firm_id, client_workspace_id`).
   - Search index (OpenSearch / `pgvector` + BM25) sharded/routed by `firm_id` for tenant locality.

## 4. Backlog & Latency Detection Signals
- **Ingestion Backlog**: `queued_jobs_count` per tier, `oldest_queued_job_age_seconds` (alert if > 120s for digital, > 600s for OCR).
- **Per-Firm Fairness**: Active OCR jobs per `firm_id` and per-firm queue wait time p95.
- **Query Performance**: Retrieval p95 latency (`chunks_fts`/index query > 300ms), end-to-end `/chat/ask` p95 (> 3s), and `query_cache` hit ratio.
- **Failure Rates**: `Failed` job rate split by `failure_stage` (`extraction` vs. `indexing`).

## 5. Bounding OCR Work (Noisy-Neighbor Prevention)
- **Two-Tier Routing**: Only pages with `< 40` selectable characters and image content enter Tier 2 OCR, avoiding wasted OCR on 24-page digital agreements or 173-row digital registers.
- **Per-Firm Concurrency & Token Bucket**: Each `firm_id` is capped at `N` concurrent Tier 2 OCR pages (e.g., 4 concurrent pages/firm) and dequeued via weighted fair queuing (round-robin across firms with queued work), preventing one busy firm's 50-PDF batch from starving other firms.

## 6. Dependency Slowdown & Failure Handling
- **External Vision / LLM Slow or Unavailable**:
  - Strict per-request timeout (e.g., 15s) + circuit breaker.
  - Tier 2 falls back automatically to local `RapidOCR` so ingestion continues degraded-but-functional.
  - Chat synthesis falls back to grounded extractive passage citations without hallucinating.
- **Transient Failures**: Bounded retries (`max_attempts = 3`) with exponential backoff; idempotent artifact cleanup guarantees no duplicate chunks or pages on retry.
- **Search Isolation**: Existing `Ready` documents remain 100% searchable while new uploads or retries are in flight.

## 7. Storage, Indexing & Cost Trade-Offs
- **Tiered Extraction**: Running `PyMuPDF` + `pdfplumber` on digital pages (zero API cost, ~100ms/page) and invoking Vision LLM only on scanned/handwritten pages cuts Vision API cost by ~70% while improving table & coordinate accuracy on digital PDFs.
- **Scoped Query Cache**: Caching `(firm_id, client_id, doc_scope, normalized_query, index_version, model_id)` eliminates repeated LLM synthesis cost for common filing-week questions while guaranteeing zero stale answers via `index_version` invalidation.
- **Local Prototype vs. Production**: The prototype uses SQLite WAL + `FTS5` and a persistent DB-backed worker thread; all repository boundaries (`firm_id`, `client_workspace_id`) and pipeline stages map 1:1 to PostgreSQL + Redis/SQS + S3 in production.
