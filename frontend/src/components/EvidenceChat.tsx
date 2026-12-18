import { useEffect, useState } from "react";
import { Send } from "lucide-react";
import { api } from "../api";
import type { ChatMessage, Citation, DocumentItem } from "../types";

interface Props {
  firmId: string;
  clientId: string;
  readyDocs: DocumentItem[];
  onInspectCitation: (citation: Citation) => void;
}

export function EvidenceChat({ firmId, clientId, readyDocs, onInspectCitation }: Props) {
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [question, setQuestion] = useState("");
  const [selectedDocId, setSelectedDocId] = useState<string>("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [lastMeta, setLastMeta] = useState<{ cache_hit: boolean; index_version: number; cache_key: string } | null>(
    null
  );

  // Reset chat context completely whenever firmId or clientId changes
  useEffect(() => {
    setSessionId(null);
    setMessages([]);
    setSelectedDocId("");
    setLastMeta(null);
    setError(null);
  }, [firmId, clientId]);

  async function handleAsk(e: React.FormEvent) {
    e.preventDefault();
    if (!question.trim() || loading) return;
    setError(null);
    setLoading(true);
    const qText = question.trim();
    setQuestion("");

    try {
      const res = await api.ask(firmId, clientId, {
        question: qText,
        document_id: selectedDocId || null,
        session_id: sessionId,
      });
      setSessionId(res.session_id);
      setLastMeta({
        cache_hit: res.cache_hit,
        index_version: res.index_version,
        cache_key: res.cache_key,
      });
      const updated = await api.getChatMessages(firmId, clientId, res.session_id);
      setMessages(updated);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Query failed");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", height: "100%" }}>
      <div className="card" style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <strong>Scope:</strong>
          <select
            className="input"
            style={{ width: "auto", padding: "5px 8px" }}
            value={selectedDocId}
            onChange={(e) => setSelectedDocId(e.target.value)}
          >
            <option value="">All Ready documents ({readyDocs.length})</option>
            {readyDocs.map((d) => (
              <option key={d.id} value={d.id}>
                {d.filename}
              </option>
            ))}
          </select>
        </div>
        {lastMeta && (
          <div style={{ fontSize: 12, color: "var(--muted)" }}>
            <span className={`badge ${lastMeta.cache_hit ? "badge-Ready" : "badge-Queued"}`}>
              {lastMeta.cache_hit ? "Cache Hit" : "Fresh"}
            </span>{" "}
            index v{lastMeta.index_version} · key <code>{lastMeta.cache_key}</code>
          </div>
        )}
      </div>

      <div style={{ flex: 1, overflowY: "auto", marginBottom: 12 }}>
        {messages.length === 0 && (
          <div className="card" style={{ color: "var(--muted)" }}>
            Ask a plain-language question about the Ready documents in this client workspace. Answers are grounded
            strictly in indexed passages with page citations.
          </div>
        )}
        {messages.map((m) => (
          <div
            key={m.id}
            className="card"
            style={{
              background: m.role === "user" ? "#eff6ff" : "#ffffff",
            }}
          >
            <div style={{ fontSize: 11, fontWeight: 700, color: "var(--muted)", marginBottom: 4 }}>
              {m.role === "user" ? "YOU" : "PRACTICE DESK"}
              {m.role === "assistant" && m.cache_hit ? " · CACHED" : ""}
            </div>
            <div style={{ whiteSpace: "pre-wrap", lineHeight: 1.5 }}>{m.content}</div>
            {m.citations.length > 0 && (
              <div style={{ marginTop: 8 }}>
                {m.citations.map((c, idx) => (
                  <div key={idx} className="citation-card" onClick={() => onInspectCitation(c)}>
                    <div style={{ fontSize: 12, fontWeight: 600, color: "var(--primary)" }}>
                      [{c.filename}, p. {c.page_number}] — {c.section_title}
                    </div>
                    <div style={{ fontSize: 12, color: "#334155", marginTop: 4 }}>{c.passage}</div>
                  </div>
                ))}
              </div>
            )}
          </div>
        ))}
      </div>

      {error && (
        <div style={{ color: "var(--error-text)", background: "var(--error-bg)", padding: 8, borderRadius: 6, marginBottom: 8 }}>
          {error}
        </div>
      )}

      <form onSubmit={handleAsk} style={{ display: "flex", gap: 8 }}>
        <input
          className="input"
          placeholder="Ask about suppliers, GSTINs, invoice totals, or agreement clauses..."
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          disabled={loading}
        />
        <button className="btn btn-primary" type="submit" disabled={loading}>
          <Send size={15} /> {loading ? "Searching..." : "Ask"}
        </button>
      </form>
    </div>
  );
}
