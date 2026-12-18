from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
import time
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import settings
from app.models import ClientWorkspace, Document, DocumentChunk, QueryCache

_STOP_WORDS = {
    "a", "an", "and", "are", "as", "at", "be", "been", "being", "by", "can",
    "did", "do", "does", "for", "from", "had", "has", "have", "how", "i", "if",
    "in", "into", "is", "it", "its", "of", "on", "or", "our", "out", "should",
    "state", "that", "the", "their", "them", "there", "these", "they", "this",
    "to", "us", "was", "we", "were", "what", "when", "where", "which", "who",
    "whom", "whose", "why", "will", "with", "would", "you", "your",
}

CACHE_TTL_MINUTES = 15
CACHE_MAX_ENTRIES_PER_WORKSPACE = 100


@dataclass
class RetrievedPassage:
    chunk_id: str
    document_id: str
    filename: str
    page_number: int
    section_title: str
    content: str
    bbox: list[float] | None
    text_anchor: str | None
    score: float
    matched_terms: int


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _extract_query_terms(question: str) -> list[str]:
    tokens = re.findall(r"[a-z0-9]+", question.lower())
    meaningful = [t for t in tokens if len(t) >= 2 and t not in _STOP_WORDS]
    # Deduplicate preserving order
    seen: set[str] = set()
    unique: list[str] = []
    for t in meaningful:
        if t not in seen:
            seen.add(t)
            unique.append(t)
    return unique


def retrieve_evidence(
    db: Session,
    firm_id: str,
    client_id: str,
    question: str,
    document_id: str | None = None,
    top_k: int = 6,
) -> list[RetrievedPassage]:
    """
    Retrieve ranked clause-level passages ONLY from Ready documents in (firm_id, client_id).
    """
    terms = _extract_query_terms(question)
    if not terms:
        return []

    fts_query = " OR ".join(f'"{t}"' for t in terms)

    sql = """
        SELECT
            c.id AS chunk_id,
            c.document_id AS document_id,
            d.filename AS filename,
            c.page_number AS page_number,
            c.section_title AS section_title,
            c.content AS content,
            c.bbox_json AS bbox_json,
            c.text_anchor AS text_anchor,
            bm25(chunks_fts) AS bm25_score
        FROM chunks_fts
        JOIN document_chunks c ON c.id = chunks_fts.chunk_id
        JOIN documents d ON d.id = c.document_id
        WHERE chunks_fts MATCH :fts_query
          AND d.firm_id = :firm_id
          AND d.client_workspace_id = :client_id
          AND d.status = 'Ready'
    """
    params: dict = {
        "fts_query": fts_query,
        "firm_id": firm_id,
        "client_id": client_id,
    }
    if document_id:
        sql += " AND d.id = :document_id"
        params["document_id"] = document_id

    sql += " ORDER BY bm25_score ASC LIMIT 40"

    rows = db.execute(text(sql), params).mappings().all()
    if not rows:
        return []

    candidates: list[RetrievedPassage] = []
    for r in rows:
        content_low = (r["content"] or "").lower()
        section_low = (r["section_title"] or "").lower()
        combined = f"{section_low} {content_low}"

        matched = sum(
            1 for t in terms
            if re.search(rf"\b{re.escape(t[:5] if len(t) >= 6 else t)}", combined)
        )
        if matched == 0:
            continue

        coverage = matched / len(terms)
        section_hits = sum(1 for t in terms if re.search(rf"\b{re.escape(t)}", section_low))
        bm25_pos = max(0.0, -float(r["bm25_score"]))

        # Hybrid score: heavy weight on multi-term coverage + section match + BM25
        final_score = (coverage * 10.0) + (section_hits * 1.5) + min(bm25_pos, 10.0) * 0.4

        bbox = json.loads(r["bbox_json"]) if r["bbox_json"] else None
        candidates.append(
            RetrievedPassage(
                chunk_id=r["chunk_id"],
                document_id=r["document_id"],
                filename=r["filename"],
                page_number=int(r["page_number"]),
                section_title=r["section_title"] or r["filename"],
                content=r["content"],
                bbox=bbox,
                text_anchor=r["text_anchor"],
                score=final_score,
                matched_terms=matched,
            )
        )

    candidates.sort(key=lambda x: x.score, reverse=True)

    # Filter out weak single-term matches when the query has 3+ meaningful terms and better matches exist
    if candidates and len(terms) >= 3 and candidates[0].matched_terms >= 2:
        candidates = [c for c in candidates if c.matched_terms >= 2]

    return candidates[:top_k]


def _synthesize_with_gemini(question: str, passages: list[RetrievedPassage]) -> tuple[str | None, str | None]:
    if not settings.gemini_api_key or not passages:
        return None, None
    try:
        from google import genai
        from google.genai import types

        context_blocks = []
        for idx, p in enumerate(passages, 1):
            context_blocks.append(
                f"[Source {idx}] File: {p.filename} | Page: {p.page_number} | Section: {p.section_title}\n"
                f"{p.content}"
            )
        context_str = "\n\n---\n\n".join(context_blocks)

        prompt = (
            "You are an accounting & legal document assistant. Answer the user's question using ONLY the provided sources.\n"
            "Rules:\n"
            "1. Cite every factual claim inline as [filename, p. N].\n"
            "2. Separate the bill-to party, seller/supplier, manufacturer, and GST registrant. Never infer a relationship or GSTIN not explicitly stated.\n"
            "3. If passages conflict or one overrides/amends another, present both citations and explain the distinction/precedence.\n"
            "4. If the provided sources do not contain enough evidence to answer the question, reply EXACTLY: Not found in the indexed documents.\n\n"
            f"Question: {question}\n\n"
            f"Sources:\n{context_str}"
        )
        client = genai.Client(
            api_key=settings.gemini_api_key,
            http_options=types.HttpOptions(timeout=25_000),
        )
        resp = None
        for attempt in range(2):
            try:
                resp = client.models.generate_content(
                    model=settings.gemini_model,
                    contents=prompt,
                    config=types.GenerateContentConfig(temperature=0.0),
                )
                break
            except Exception as exc:
                msg = str(exc)
                if ("503" in msg or "429" in msg or "UNAVAILABLE" in msg) and attempt == 0:
                    time.sleep(2)
                    continue
                raise
        text_out = (resp.text or "").strip()
        if not text_out:
            return None, "Gemini returned an empty response"
        return text_out, None
    except Exception as exc:
        return None, f"{type(exc).__name__}: {str(exc)[:180]}"


def synthesize_answer_with_meta(question: str, passages: list[RetrievedPassage]) -> tuple[str, str, str | None]:
    """
    Produce (answer, synthesis_mode, synthesis_note) from retrieved passages.
    """
    terms = _extract_query_terms(question)
    if not passages or not terms:
        return "Not found in the indexed documents.", "no_evidence", None

    # Check distinct query terms covered per document across retrieved passages
    # (e.g., an invoice header has 'SUPPLIER' while its line-item table has 'steel')
    terms_by_doc: dict[str, set[str]] = {}
    for p in passages:
        combined = f"{p.section_title} {p.content}".lower()
        doc_terms = terms_by_doc.setdefault(p.document_id, set())
        for t in terms:
            if re.search(rf"\b{re.escape(t[:5] if len(t) >= 6 else t)}", combined):
                doc_terms.add(t)

    max_doc_terms = max((len(v) for v in terms_by_doc.values()), default=0)
    if len(terms) >= 2 and max_doc_terms < 2:
        return "Not found in the indexed documents.", "no_evidence", None

    llm_answer, llm_err = _synthesize_with_gemini(question, passages)
    if llm_answer:
        return llm_answer, "gemini", None

    # Deterministic grounded synthesis fallback
    lines = ["Based on the indexed documents:"]
    for p in passages[:4]:
        snippet = p.content.strip().replace("\n", " ")
        if len(snippet) > 360:
            snippet = snippet[:357] + "..."
        lines.append(f"- [{p.filename}, p. {p.page_number} — {p.section_title}]: {snippet}")
    return "\n".join(lines), "local_fallback", llm_err


def synthesize_answer(question: str, passages: list[RetrievedPassage]) -> str:
    answer, _, _ = synthesize_answer_with_meta(question, passages)
    return answer


def build_cache_key(
    firm_id: str,
    client_id: str,
    document_id: str | None,
    question: str,
    index_version: int,
    model_id: str,
) -> str:
    norm_q = " ".join(question.strip().lower().split())
    raw = f"{firm_id}:{client_id}:{document_id or 'ALL'}:{norm_q}:{index_version}:{model_id}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def get_cached_response(db: Session, cache_key: str) -> dict | None:
    now = _utcnow()
    entry = db.query(QueryCache).filter(QueryCache.cache_key == cache_key).first()
    if not entry:
        return None
    expires_at = entry.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at <= now:
        db.delete(entry)
        db.commit()
        return None
    return json.loads(entry.response_json)


def store_cached_response(
    db: Session,
    cache_key: str,
    firm_id: str,
    client_id: str,
    index_version: int,
    model_id: str,
    payload: dict,
) -> None:
    now = _utcnow()
    expires_at = now + timedelta(minutes=CACHE_TTL_MINUTES)

    existing = db.query(QueryCache).filter(QueryCache.cache_key == cache_key).first()
    if existing:
        existing.response_json = json.dumps(payload)
        existing.expires_at = expires_at
    else:
        # Enforce max entries per workspace (evict oldest)
        count = (
            db.query(QueryCache)
            .filter(QueryCache.firm_id == firm_id, QueryCache.client_workspace_id == client_id)
            .count()
        )
        if count >= CACHE_MAX_ENTRIES_PER_WORKSPACE:
            oldest = (
                db.query(QueryCache)
                .filter(QueryCache.firm_id == firm_id, QueryCache.client_workspace_id == client_id)
                .order_by(QueryCache.created_at.asc())
                .first()
            )
            if oldest:
                db.delete(oldest)

        db.add(
            QueryCache(
                cache_key=cache_key,
                firm_id=firm_id,
                client_workspace_id=client_id,
                index_version=index_version,
                model_id=model_id,
                response_json=json.dumps(payload),
                expires_at=expires_at,
            )
        )
    db.commit()
