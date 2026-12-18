import json
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.dependencies import TenantContext, require_client_access
from app.models import ChatMessage, ChatSession, Document
from app.schemas import (
    AskRequest,
    AskResponse,
    ChatMessageOut,
    ChatSessionOut,
    CitationOut,
)
from app.services.retrieval import (
    build_cache_key,
    get_cached_response,
    retrieve_evidence,
    store_cached_response,
    synthesize_answer_with_meta,
)

router = APIRouter(prefix="/api/firms/{firm_id}/clients/{client_id}/chat", tags=["chat"])


def _active_model_id() -> str:
    return settings.gemini_model if settings.gemini_api_key else "local-extractive-v1"


@router.get("/sessions", response_model=list[ChatSessionOut])
def list_chat_sessions(ctx: TenantContext = Depends(require_client_access), db: Session = Depends(get_db)):
    return (
        db.query(ChatSession)
        .filter(
            ChatSession.firm_id == ctx.firm.id,
            ChatSession.client_workspace_id == ctx.client.id,
            ChatSession.user_id == ctx.user.id,
        )
        .order_by(ChatSession.created_at.desc())
        .all()
    )


@router.post("/sessions", response_model=ChatSessionOut, status_code=status.HTTP_201_CREATED)
def create_chat_session(ctx: TenantContext = Depends(require_client_access), db: Session = Depends(get_db)):
    session = ChatSession(
        firm_id=ctx.firm.id,
        client_workspace_id=ctx.client.id,
        user_id=ctx.user.id,
        title="New Session",
    )
    db.add(session)
    db.commit()
    db.refresh(session)
    return session


@router.get("/sessions/{session_id}/messages", response_model=list[ChatMessageOut])
def get_session_messages(
    session_id: str,
    ctx: TenantContext = Depends(require_client_access),
    db: Session = Depends(get_db),
):
    session = (
        db.query(ChatSession)
        .filter(
            ChatSession.id == session_id,
            ChatSession.firm_id == ctx.firm.id,
            ChatSession.client_workspace_id == ctx.client.id,
            ChatSession.user_id == ctx.user.id,
        )
        .first()
    )
    if not session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Chat session not found in this workspace")

    rows = (
        db.query(ChatMessage)
        .filter(ChatMessage.session_id == session.id)
        .order_by(ChatMessage.created_at.asc())
        .all()
    )
    return [
        ChatMessageOut(
            id=m.id,
            session_id=m.session_id,
            role=m.role,  # type: ignore[arg-type]
            content=m.content,
            citations=[CitationOut(**c) for c in json.loads(m.citations_json or "[]")],
            cache_hit=m.cache_hit,
            created_at=m.created_at,
        )
        for m in rows
    ]


@router.post("/ask", response_model=AskResponse)
def ask_question(
    payload: AskRequest,
    ctx: TenantContext = Depends(require_client_access),
    db: Session = Depends(get_db),
):
    # Verify session isolation if session_id provided
    if payload.session_id:
        session = (
            db.query(ChatSession)
            .filter(
                ChatSession.id == payload.session_id,
                ChatSession.firm_id == ctx.firm.id,
                ChatSession.client_workspace_id == ctx.client.id,
                ChatSession.user_id == ctx.user.id,
            )
            .first()
        )
        if not session:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Chat session not found in this client workspace",
            )
    else:
        session = ChatSession(
            firm_id=ctx.firm.id,
            client_workspace_id=ctx.client.id,
            user_id=ctx.user.id,
            title=payload.question[:60],
        )
        db.add(session)
        db.flush()

    # Verify document scope if document_id provided
    if payload.document_id:
        doc = (
            db.query(Document)
            .filter(
                Document.id == payload.document_id,
                Document.firm_id == ctx.firm.id,
                Document.client_workspace_id == ctx.client.id,
            )
            .first()
        )
        if not doc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found in this workspace")
        if doc.status != "Ready":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Document is '{doc.status}' and not yet Ready for search",
            )

    model_id = _active_model_id()
    index_version = ctx.client.index_version
    cache_key = build_cache_key(
        firm_id=ctx.firm.id,
        client_id=ctx.client.id,
        document_id=payload.document_id,
        question=payload.question,
        index_version=index_version,
        model_id=model_id,
    )

    cached = None if payload.bypass_cache else get_cached_response(db, cache_key)
    cache_hit = cached is not None

    if cached is not None:
        answer = cached["answer"]
        citations = [CitationOut(**c) for c in cached["citations"]]
        synthesis_mode = cached.get("synthesis_mode", "cached")
        synthesis_note = cached.get("synthesis_note")
    else:
        passages = retrieve_evidence(
            db,
            firm_id=ctx.firm.id,
            client_id=ctx.client.id,
            question=payload.question,
            document_id=payload.document_id,
            top_k=6,
        )
        answer, synthesis_mode, synthesis_note = synthesize_answer_with_meta(payload.question, passages)

        # If honest no-answer, do not attach misleading citations
        if answer.strip().lower().startswith("not found in the indexed documents"):
            citations = []
        else:
            citations = []
            for p in passages:
                bbox_q = f"?bbox={','.join(str(v) for v in p.bbox)}" if p.bbox else ""
                citations.append(
                    CitationOut(
                        document_id=p.document_id,
                        filename=p.filename,
                        page_number=p.page_number,
                        section_title=p.section_title,
                        passage=p.content,
                        bbox=p.bbox,
                        text_anchor=p.text_anchor,
                        image_url=f"/api/firms/{ctx.firm.id}/clients/{ctx.client.id}/documents/{p.document_id}/pages/{p.page_number}/image{bbox_q}",
                    )
                )

        store_cached_response(
            db,
            cache_key=cache_key,
            firm_id=ctx.firm.id,
            client_id=ctx.client.id,
            index_version=index_version,
            model_id=model_id,
            payload={
                "answer": answer,
                "citations": [c.model_dump() for c in citations],
                "synthesis_mode": synthesis_mode,
                "synthesis_note": synthesis_note,
            },
        )

    # Save user and assistant messages
    user_msg = ChatMessage(
        session_id=session.id,
        firm_id=ctx.firm.id,
        client_workspace_id=ctx.client.id,
        role="user",
        content=payload.question,
        citations_json="[]",
        cache_hit=False,
    )
    asst_msg = ChatMessage(
        session_id=session.id,
        firm_id=ctx.firm.id,
        client_workspace_id=ctx.client.id,
        role="assistant",
        content=answer,
        citations_json=json.dumps([c.model_dump() for c in citations]),
        cache_hit=cache_hit,
    )
    db.add_all([user_msg, asst_msg])
    db.commit()
    db.refresh(asst_msg)

    return AskResponse(
        session_id=session.id,
        message_id=asst_msg.id,
        answer=answer,
        citations=citations,
        cache_hit=cache_hit,
        cache_key=cache_key[:16],
        index_version=index_version,
        model_id=model_id,
        synthesis_mode=synthesis_mode,
        synthesis_note=synthesis_note,
    )
