from datetime import datetime
from typing import Literal
from pydantic import BaseModel, EmailStr, Field


RoleType = Literal["owner", "admin", "accountant", "client_user"]


class SignupRequest(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=6, max_length=128)
    firm_name: str | None = Field(default=None, max_length=255)
    is_solo: bool = True


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class UserSummary(BaseModel):
    id: str
    email: str
    full_name: str


class FirmMembershipOut(BaseModel):
    firm_id: str
    firm_name: str
    firm_slug: str
    is_solo: bool
    role: RoleType


class ClientWorkspaceOut(BaseModel):
    id: str
    firm_id: str
    name: str
    code: str
    index_version: int
    created_at: datetime


class AuthResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserSummary
    firms: list[FirmMembershipOut]


class MeResponse(BaseModel):
    user: UserSummary
    firms: list[FirmMembershipOut]


class InviteMemberRequest(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=6, max_length=128)
    role: Literal["admin", "accountant", "client_user"]


class MemberOut(BaseModel):
    user_id: str
    email: str
    full_name: str
    role: RoleType
    assigned_client_ids: list[str]


class CreateClientRequest(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    code: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


class AssignClientRequest(BaseModel):
    user_id: str


DocumentStatus = Literal["Queued", "Processing", "Ready", "Failed"]
FailureStage = Literal["extraction", "indexing"]


class DocumentOut(BaseModel):
    id: str
    firm_id: str
    client_workspace_id: str
    filename: str
    mime_type: str
    byte_size: int
    sha256: str
    status: DocumentStatus
    failure_stage: FailureStage | None = None
    error_message: str | None = None
    page_count: int
    created_at: datetime
    updated_at: datetime


class JobOut(BaseModel):
    id: str
    firm_id: str
    client_workspace_id: str
    document_id: str
    status: DocumentStatus
    failure_stage: FailureStage | None = None
    error_message: str | None = None
    attempts: int
    max_attempts: int
    created_at: datetime
    updated_at: datetime


class UploadItemResult(BaseModel):
    document_id: str
    job_id: str
    filename: str
    sha256: str
    status: DocumentStatus
    deduplicated: bool


class BatchUploadResponse(BaseModel):
    uploaded: list[UploadItemResult]


class CitationOut(BaseModel):
    document_id: str
    filename: str
    page_number: int
    section_title: str
    passage: str
    bbox: list[float] | None = None
    text_anchor: str | None = None
    image_url: str


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    document_id: str | None = None
    session_id: str | None = None
    bypass_cache: bool = False


class AskResponse(BaseModel):
    session_id: str
    message_id: str
    answer: str
    citations: list[CitationOut]
    cache_hit: bool
    cache_key: str
    index_version: int
    model_id: str
    synthesis_mode: str = "local_fallback"
    synthesis_note: str | None = None


class ChatSessionOut(BaseModel):
    id: str
    firm_id: str
    client_workspace_id: str
    title: str
    created_at: datetime


class ChatMessageOut(BaseModel):
    id: str
    session_id: str
    role: Literal["user", "assistant"]
    content: str
    citations: list[CitationOut]
    cache_hit: bool
    created_at: datetime

