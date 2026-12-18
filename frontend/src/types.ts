export type RoleType = "owner" | "admin" | "accountant" | "client_user";

export interface FirmMembership {
  firm_id: string;
  firm_name: string;
  firm_slug: string;
  is_solo: boolean;
  role: RoleType;
}

export interface UserSummary {
  id: string;
  email: string;
  full_name: string;
}

export interface AuthResponse {
  access_token: string;
  token_type: string;
  user: UserSummary;
  firms: FirmMembership[];
}

export interface ClientWorkspace {
  id: string;
  firm_id: string;
  name: string;
  code: string;
  index_version: number;
  created_at: string;
}

export interface FirmMember {
  user_id: string;
  email: string;
  full_name: string;
  role: RoleType;
  assigned_client_ids: string[];
}

export type DocumentStatus = "Queued" | "Processing" | "Ready" | "Failed";

export interface DocumentItem {
  id: string;
  firm_id: string;
  client_workspace_id: string;
  filename: string;
  mime_type: string;
  byte_size: number;
  sha256: string;
  status: DocumentStatus;
  failure_stage: "extraction" | "indexing" | null;
  error_message: string | null;
  page_count: number;
  created_at: string;
  updated_at: string;
}

export interface UploadItemResult {
  document_id: string;
  job_id: string;
  filename: string;
  sha256: string;
  status: DocumentStatus;
  deduplicated: boolean;
}

export interface ExtractionResponse {
  document_id: string;
  firm_id: string;
  client_workspace_id: string;
  filename: string;
  mime_type: string;
  status: DocumentStatus;
  page_count: number;
  pages: Array<{
    page_number: number;
    extraction_method: string;
    transcription: string;
    structured: {
      blocks?: Array<{ text: string; bbox: number[]; kind: string }>;
      tables?: Array<{ headers: string[]; rows: string[][]; bbox: number[] }>;
      handwritten_notes?: Array<{ text: string; bbox: number[] }>;
    };
    warnings: string[];
    flagged_regions: Array<{ reason: string; bbox: number[]; text_hint: string }>;
    image_url: string;
  }>;
  invoice: {
    vendor: string | null;
    invoice_number: string | null;
    invoice_date: string | null;
    currency: string | null;
    displayed_total: number | null;
    computed_total: number | null;
    has_total_mismatch: boolean;
    line_items: Array<{
      description: string;
      quantity: number | null;
      unit_price: number | null;
      amount: number | null;
      page_number: number;
    }>;
    warnings: string[];
  } | null;
}

export interface Citation {
  document_id: string;
  filename: string;
  page_number: number;
  section_title: string;
  passage: string;
  bbox: number[] | null;
  text_anchor: string | null;
  image_url: string;
}

export interface AskResponse {
  session_id: string;
  message_id: string;
  answer: string;
  citations: Citation[];
  cache_hit: boolean;
  cache_key: string;
  index_version: number;
  model_id: string;
}

export interface ChatSession {
  id: string;
  firm_id: string;
  client_workspace_id: string;
  title: string;
  created_at: string;
}

export interface ChatMessage {
  id: string;
  session_id: string;
  role: "user" | "assistant";
  content: string;
  citations: Citation[];
  cache_hit: boolean;
  created_at: string;
}
