import type {
  AskResponse,
  AuthResponse,
  ChatMessage,
  ChatSession,
  ClientWorkspace,
  DocumentItem,
  ExtractionResponse,
  FirmMember,
  UploadItemResult,
} from "./types";

const TOKEN_KEY = "pd_access_token";

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null): void {
  if (token) localStorage.setItem(TOKEN_KEY, token);
  else localStorage.removeItem(TOKEN_KEY);
}

async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = getToken();
  const headers = new Headers(init.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (!(init.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  const res = await fetch(path, { ...init, headers });
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    try {
      const err = await res.json();
      msg = err.detail || msg;
    } catch {
      // ignore
    }
    throw new Error(msg);
  }
  return res.json() as Promise<T>;
}

export async function fetchProtectedBlobUrl(path: string): Promise<string> {
  const token = getToken();
  const res = await fetch(path, {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
  if (!res.ok) throw new Error(`Failed to load asset (${res.status})`);
  const blob = await res.blob();
  return URL.createObjectURL(blob);
}

export const api = {
  login: (email: string, password: string) =>
    apiFetch<AuthResponse>("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    }),

  signup: (payload: {
    email: string;
    full_name: string;
    password: string;
    firm_name?: string;
    is_solo: boolean;
  }) =>
    apiFetch<AuthResponse>("/api/auth/signup", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  me: () => apiFetch<{ user: AuthResponse["user"]; firms: AuthResponse["firms"] }>("/api/auth/me"),

  listClients: (firmId: string) => apiFetch<ClientWorkspace[]>(`/api/firms/${firmId}/clients`),

  createClient: (firmId: string, name: string, code: string) =>
    apiFetch<ClientWorkspace>(`/api/firms/${firmId}/clients`, {
      method: "POST",
      body: JSON.stringify({ name, code }),
    }),

  listMembers: (firmId: string) => apiFetch<FirmMember[]>(`/api/firms/${firmId}/members`),

  inviteMember: (
    firmId: string,
    payload: { email: string; full_name: string; password: string; role: "admin" | "accountant" | "client_user" }
  ) =>
    apiFetch<FirmMember>(`/api/firms/${firmId}/members`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  assignClient: (firmId: string, clientId: string, userId: string) =>
    apiFetch<{ assigned: boolean; already_assigned: boolean }>(
      `/api/firms/${firmId}/clients/${clientId}/assign`,
      {
        method: "POST",
        body: JSON.stringify({ user_id: userId }),
      }
    ),

  listDocuments: (firmId: string, clientId: string) =>
    apiFetch<DocumentItem[]>(`/api/firms/${firmId}/clients/${clientId}/documents`),

  uploadDocuments: (
    firmId: string,
    clientId: string,
    files: File[],
    simulateTransientError = false
  ) => {
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f));
    const q = simulateTransientError ? "?simulate_transient_error=true" : "";
    return apiFetch<{ uploaded: UploadItemResult[] }>(
      `/api/firms/${firmId}/clients/${clientId}/documents${q}`,
      { method: "POST", body: fd }
    );
  },

  retryLatestFailedDoc: async (firmId: string, clientId: string, _docId: string) => {
    // List jobs isn't exposed directly; we can retry by job_id if stored, or we can add a doc retry convenience.
    throw new Error("Use job_id retry");
  },

  retryJob: (firmId: string, clientId: string, jobId: string) =>
    apiFetch(`/api/firms/${firmId}/clients/${clientId}/jobs/${jobId}/retry`, { method: "POST" }),

  getExtraction: (firmId: string, clientId: string, docId: string) =>
    apiFetch<ExtractionResponse>(
      `/api/firms/${firmId}/clients/${clientId}/documents/${docId}/extraction`
    ),

  listChatSessions: (firmId: string, clientId: string) =>
    apiFetch<ChatSession[]>(`/api/firms/${firmId}/clients/${clientId}/chat/sessions`),

  getChatMessages: (firmId: string, clientId: string, sessionId: string) =>
    apiFetch<ChatMessage[]>(
      `/api/firms/${firmId}/clients/${clientId}/chat/sessions/${sessionId}/messages`
    ),

  ask: (
    firmId: string,
    clientId: string,
    payload: { question: string; document_id?: string | null; session_id?: string | null }
  ) =>
    apiFetch<AskResponse>(`/api/firms/${firmId}/clients/${clientId}/chat/ask`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
};
