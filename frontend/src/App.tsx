import { useCallback, useEffect, useState } from "react";
import { Building2, FileText, LogOut, MessageSquare, RefreshCw, Upload } from "lucide-react";
import { api, getToken, setToken } from "./api";
import { AuthScreen } from "./components/AuthScreen";
import { EvidenceChat } from "./components/EvidenceChat";
import { ExtractionInspector } from "./components/ExtractionInspector";
import { ManageFirmModal } from "./components/ManageFirmModal";
import type {
  AuthResponse,
  Citation,
  ClientWorkspace,
  DocumentItem,
  FirmMembership,
  UserSummary,
} from "./types";

export function App() {
  const [user, setUser] = useState<UserSummary | null>(null);
  const [firms, setFirms] = useState<FirmMembership[]>([]);
  const [activeFirmId, setActiveFirmId] = useState<string>("");
  const [clients, setClients] = useState<ClientWorkspace[]>([]);
  const [activeClientId, setActiveClientId] = useState<string>("");

  const [docs, setDocs] = useState<DocumentItem[]>([]);
  const [jobByDoc, setJobByDoc] = useState<Record<string, string>>({});
  const [selectedDocId, setSelectedDocId] = useState<string>("");
  const [inspectPage, setInspectPage] = useState<number>(1);
  const [inspectBbox, setInspectBbox] = useState<number[] | null>(null);
  const [tab, setTab] = useState<"chat" | "inspector">("chat");

  const [uploading, setUploading] = useState(false);
  const [simTransient, setSimTransient] = useState(false);
  const [uploadMsg, setUploadMsg] = useState<string | null>(null);
  const [newClientName, setNewClientName] = useState("");
  const [newClientCode, setNewClientCode] = useState("");
  const [showNewClient, setShowNewClient] = useState(false);
  const [showManageFirm, setShowManageFirm] = useState(false);

  // Restore session on mount
  useEffect(() => {
    if (!getToken()) return;
    api
      .me()
      .then((res) => {
        setUser(res.user);
        setFirms(res.firms);
        if (res.firms.length > 0) setActiveFirmId(res.firms[0].firm_id);
      })
      .catch(() => setToken(null));
  }, []);

  const loadClients = useCallback(async (firmId: string) => {
    if (!firmId) return;
    const list = await api.listClients(firmId);
    setClients(list);
    setActiveClientId(list[0]?.id || "");
    setSelectedDocId("");
    setDocs([]);
  }, []);

  useEffect(() => {
    if (activeFirmId) loadClients(activeFirmId);
  }, [activeFirmId, loadClients]);

  const loadDocuments = useCallback(async () => {
    if (!activeFirmId || !activeClientId) return;
    const list = await api.listDocuments(activeFirmId, activeClientId);
    setDocs(list);
  }, [activeFirmId, activeClientId]);

  useEffect(() => {
    setSelectedDocId("");
    setUploadMsg(null);
    if (activeFirmId && activeClientId) loadDocuments();
  }, [activeFirmId, activeClientId, loadDocuments]);

  // Auto-poll while any document is Queued or Processing
  useEffect(() => {
    const hasPending = docs.some((d) => d.status === "Queued" || d.status === "Processing");
    if (!hasPending) return;
    const timer = setInterval(() => {
      loadDocuments();
    }, 1800);
    return () => clearInterval(timer);
  }, [docs, loadDocuments]);

  function handleAuth(res: AuthResponse) {
    setUser(res.user);
    setFirms(res.firms);
    if (res.firms.length > 0) setActiveFirmId(res.firms[0].firm_id);
  }

  function handleLogout() {
    setToken(null);
    setUser(null);
    setFirms([]);
    setActiveFirmId("");
    setClients([]);
    setActiveClientId("");
    setDocs([]);
  }

  async function handleUpload(e: React.ChangeEvent<HTMLInputElement>) {
    const files = e.target.files ? Array.from(e.target.files) : [];
    e.target.value = "";
    if (!files.length || !activeFirmId || !activeClientId) return;
    setUploading(true);
    setUploadMsg(null);
    try {
      const res = await api.uploadDocuments(activeFirmId, activeClientId, files, simTransient);
      const nextJobs = { ...jobByDoc };
      let dedupCount = 0;
      for (const item of res.uploaded) {
        if (item.job_id) nextJobs[item.document_id] = item.job_id;
        if (item.deduplicated) dedupCount += 1;
      }
      setJobByDoc(nextJobs);
      setUploadMsg(
        `Accepted ${res.uploaded.length} file(s)` +
          (dedupCount > 0 ? ` (${dedupCount} deduplicated by SHA-256)` : "")
      );
      await loadDocuments();
    } catch (err) {
      setUploadMsg(err instanceof Error ? err.message : "Upload failed");
    } finally {
      setUploading(false);
    }
  }

  async function handleRetry(docId: string) {
    const jobId = jobByDoc[docId];
    if (!jobId) return;
    await api.retryJob(activeFirmId, activeClientId, jobId);
    await loadDocuments();
  }

  async function handleCreateClient(e: React.FormEvent) {
    e.preventDefault();
    if (!newClientName.trim() || !newClientCode.trim()) return;
    const created = await api.createClient(activeFirmId, newClientName.trim(), newClientCode.trim());
    setClients((prev) => [...prev, created]);
    setActiveClientId(created.id);
    setNewClientName("");
    setNewClientCode("");
    setShowNewClient(false);
  }

  function handleInspectCitation(c: Citation) {
    setSelectedDocId(c.document_id);
    setInspectPage(c.page_number);
    setInspectBbox(c.bbox || null);
    setTab("inspector");
  }

  if (!user) {
    return <AuthScreen onAuth={handleAuth} />;
  }

  const activeFirm = firms.find((f) => f.firm_id === activeFirmId);
  const canAdmin = activeFirm?.role === "owner" || activeFirm?.role === "admin";
  const readyDocs = docs.filter((d) => d.status === "Ready");

  return (
    <div>
      <header className="topbar">
        <div className="brand">
          <Building2 size={18} />
          Practice Desk
        </div>

        <div className="tenant-bar">
          <span style={{ fontSize: 12, color: "#94a3b8" }}>Firm:</span>
          <select value={activeFirmId} onChange={(e) => setActiveFirmId(e.target.value)}>
            {firms.map((f) => (
              <option key={f.firm_id} value={f.firm_id}>
                {f.firm_name} ({f.role})
              </option>
            ))}
          </select>

          <span style={{ fontSize: 12, color: "#94a3b8" }}>Client:</span>
          <select value={activeClientId} onChange={(e) => setActiveClientId(e.target.value)}>
            {clients.length === 0 && <option value="">No assigned clients</option>}
            {clients.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name} ({c.code})
              </option>
            ))}
          </select>

          {canAdmin && (
            <>
              <button type="button" onClick={() => setShowNewClient((v) => !v)}>
                + Client
              </button>
              <button type="button" onClick={() => setShowManageFirm(true)}>
                Manage Firm
              </button>
            </>
          )}

          <span style={{ fontSize: 12, color: "#cbd5e1" }}>{user.full_name}</span>
          <button type="button" onClick={handleLogout} title="Sign out">
            <LogOut size={14} />
          </button>
        </div>
      </header>

      {showNewClient && (
        <form
          onSubmit={handleCreateClient}
          style={{
            display: "flex",
            gap: 8,
            padding: "10px 20px",
            background: "#e2e8f0",
            alignItems: "center",
          }}
        >
          <strong>New Client Workspace:</strong>
          <input
            className="input"
            style={{ width: 220 }}
            placeholder="Client name"
            value={newClientName}
            onChange={(e) => setNewClientName(e.target.value)}
            required
          />
          <input
            className="input"
            style={{ width: 140 }}
            placeholder="Code (e.g. ACME)"
            value={newClientCode}
            onChange={(e) => setNewClientCode(e.target.value)}
            required
          />
          <button className="btn btn-primary btn-sm" type="submit">
            Create
          </button>
          <button className="btn btn-sm" type="button" onClick={() => setShowNewClient(false)}>
            Cancel
          </button>
        </form>
      )}

      <div className="layout">
        <aside className="sidebar">
          <div style={{ padding: 14, borderBottom: "1px solid var(--border)" }}>
            <label
              className="btn btn-primary"
              style={{ width: "100%", justifyContent: "center", marginBottom: 8 }}
            >
              <Upload size={15} />
              {uploading ? "Uploading..." : "Upload PDF / PNG / JPEG"}
              <input
                type="file"
                multiple
                accept=".pdf,.png,.jpg,.jpeg"
                onChange={handleUpload}
                disabled={uploading || !activeClientId}
                style={{ display: "none" }}
              />
            </label>

            <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 12, color: "var(--muted)" }}>
              <input
                type="checkbox"
                checked={simTransient}
                onChange={(e) => setSimTransient(e.target.checked)}
              />
              Simulate transient error (test retry)
            </label>

            {uploadMsg && (
              <div style={{ marginTop: 8, fontSize: 12, color: "var(--primary)" }}>{uploadMsg}</div>
            )}
          </div>

          <div style={{ flex: 1, overflowY: "auto", padding: 12 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
              <strong style={{ fontSize: 12, color: "var(--muted)" }}>
                DOCUMENTS ({docs.length}/50)
              </strong>
              <button className="btn btn-sm" onClick={loadDocuments} title="Refresh">
                <RefreshCw size={12} />
              </button>
            </div>

            {docs.map((d) => (
              <div
                key={d.id}
                className={`doc-item ${selectedDocId === d.id ? "selected" : ""}`}
                onClick={() => {
                  setSelectedDocId(d.id);
                  setInspectPage(1);
                  setInspectBbox(null);
                  if (d.status === "Ready") setTab("inspector");
                }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 6 }}>
                  <span style={{ fontWeight: 600, fontSize: 13, wordBreak: "break-word" }}>
                    {d.filename}
                  </span>
                  <span className={`badge badge-${d.status}`}>{d.status}</span>
                </div>
                <div style={{ fontSize: 11, color: "var(--muted)", marginTop: 4 }}>
                  {(d.byte_size / 1024).toFixed(1)} KB · {d.page_count}p
                </div>
                {d.status === "Failed" && (
                  <div style={{ marginTop: 6, fontSize: 11, color: "var(--error-text)" }}>
                    Stage: <strong>{d.failure_stage}</strong> — {d.error_message}
                    {jobByDoc[d.id] && (
                      <button
                        className="btn btn-sm"
                        style={{ marginTop: 4, display: "block" }}
                        onClick={(e) => {
                          e.stopPropagation();
                          handleRetry(d.id);
                        }}
                      >
                        Retry Job
                      </button>
                    )}
                  </div>
                )}
              </div>
            ))}
          </div>
        </aside>

        <main className="main-pane">
          <div className="tabs">
            <button
              className={`tab-btn ${tab === "chat" ? "active" : ""}`}
              onClick={() => setTab("chat")}
            >
              <MessageSquare size={14} style={{ verticalAlign: "middle", marginRight: 6 }} />
              Evidence Chat
            </button>
            <button
              className={`tab-btn ${tab === "inspector" ? "active" : ""}`}
              onClick={() => setTab("inspector")}
            >
              <FileText size={14} style={{ verticalAlign: "middle", marginRight: 6 }} />
              Extraction Inspector
            </button>
          </div>

          <div className="panel-scroll">
            {!activeClientId ? (
              <div className="card">Select or create a client workspace to begin.</div>
            ) : tab === "chat" ? (
              <EvidenceChat
                firmId={activeFirmId}
                clientId={activeClientId}
                readyDocs={readyDocs}
                onInspectCitation={handleInspectCitation}
              />
            ) : selectedDocId ? (
              <ExtractionInspector
                firmId={activeFirmId}
                clientId={activeClientId}
                docId={selectedDocId}
                initialPage={inspectPage}
                initialBbox={inspectBbox}
              />
            ) : (
              <div className="card">Select a Ready document from the sidebar to inspect its extraction.</div>
            )}
          </div>
        </main>
      </div>

      {showManageFirm && (
        <ManageFirmModal
          firmId={activeFirmId}
          clients={clients}
          onClose={() => setShowManageFirm(false)}
        />
      )}
    </div>
  );
}
export default App;
