import { useEffect, useState } from "react";
import { AlertTriangle, Download } from "lucide-react";
import { api, fetchProtectedBlobUrl, getToken } from "../api";
import type { ExtractionResponse } from "../types";

interface Props {
  firmId: string;
  clientId: string;
  docId: string;
  initialPage?: number;
  initialBbox?: number[] | null;
}

export function ExtractionInspector({ firmId, clientId, docId, initialPage = 1, initialBbox = null }: Props) {
  const [data, setData] = useState<ExtractionResponse | null>(null);
  const [pageIdx, setPageIdx] = useState(0);
  const [activeBbox, setActiveBbox] = useState<number[] | null>(initialBbox);
  const [imgUrl, setImgUrl] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setError(null);
    api
      .getExtraction(firmId, clientId, docId)
      .then((res) => {
        setData(res);
        const idx = Math.max(0, Math.min(res.pages.length - 1, initialPage - 1));
        setPageIdx(idx);
        setActiveBbox(initialBbox);
      })
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load extraction"));
  }, [firmId, clientId, docId, initialPage, initialBbox]);

  useEffect(() => {
    if (!data || !data.pages[pageIdx]) {
      setImgUrl(null);
      return;
    }
    const page = data.pages[pageIdx];
    const bboxQ = activeBbox ? `?bbox=${activeBbox.join(",")}` : "";
    let revoked = false;
    let currentUrl: string | null = null;

    fetchProtectedBlobUrl(`${page.image_url}${bboxQ}`)
      .then((url) => {
        if (revoked) {
          URL.revokeObjectURL(url);
        } else {
          currentUrl = url;
          setImgUrl(url);
        }
      })
      .catch(() => setImgUrl(null));

    return () => {
      revoked = true;
      if (currentUrl) URL.revokeObjectURL(currentUrl);
    };
  }, [data, pageIdx, activeBbox]);

  async function handleExportJson() {
    const token = getToken();
    const res = await fetch(`/api/firms/${firmId}/clients/${clientId}/documents/${docId}/export`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${data?.filename || docId}.extraction.json`;
    a.click();
    URL.revokeObjectURL(url);
  }

  if (error) return <div className="card" style={{ color: "var(--error-text)" }}>{error}</div>;
  if (!data) return <div className="card">Loading extraction...</div>;

  const page = data.pages[pageIdx];

  return (
    <div>
      <div className="card" style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
        <div>
          <strong>{data.filename}</strong>{" "}
          <span className={`badge badge-${data.status}`}>{data.status}</span>{" "}
          <span style={{ color: "var(--muted)", fontSize: 12 }}>({data.page_count} pages)</span>
        </div>
        <button className="btn btn-sm" onClick={handleExportJson}>
          <Download size={14} /> Export JSON
        </button>
      </div>

      {data.invoice && (
        <div className="card">
          <h4 style={{ margin: "0 0 8px 0" }}>Structured Invoice</h4>
          {data.invoice.has_total_mismatch && (
            <div
              style={{
                background: "var(--warn-bg)",
                color: "var(--warn-text)",
                padding: 8,
                borderRadius: 6,
                marginBottom: 10,
                display: "flex",
                gap: 6,
                alignItems: "center",
              }}
            >
              <AlertTriangle size={16} />
              <span>{data.invoice.warnings.join(" ")}</span>
            </div>
          )}
          <div style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 8, marginBottom: 10 }}>
            <div><strong>Vendor:</strong> {data.invoice.vendor ?? "—"}</div>
            <div><strong>Invoice #:</strong> {data.invoice.invoice_number ?? "—"}</div>
            <div><strong>Date:</strong> {data.invoice.invoice_date ?? "—"}</div>
            <div><strong>Currency:</strong> {data.invoice.currency ?? "—"}</div>
            <div><strong>Displayed Total:</strong> {data.invoice.displayed_total ?? "—"}</div>
            <div><strong>Computed Total:</strong> {data.invoice.computed_total ?? "—"}</div>
          </div>

          {data.invoice.line_items.length > 0 && (
            <div style={{ maxHeight: 220, overflowY: "auto" }}>
              <table>
                <thead>
                  <tr>
                    <th>Description</th>
                    <th>Qty</th>
                    <th>Unit Price</th>
                    <th>Amount</th>
                    <th>Page</th>
                  </tr>
                </thead>
                <tbody>
                  {data.invoice.line_items.map((li, i) => (
                    <tr key={i}>
                      <td>{li.description}</td>
                      <td>{li.quantity ?? "—"}</td>
                      <td>{li.unit_price ?? "—"}</td>
                      <td>{li.amount ?? "—"}</td>
                      <td>{li.page_number}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {page && (
        <div className="card">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 }}>
            <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
              {data.pages.map((p, idx) => (
                <button
                  key={p.page_number}
                  className={`btn btn-sm ${idx === pageIdx ? "btn-primary" : ""}`}
                  onClick={() => {
                    setPageIdx(idx);
                    setActiveBbox(null);
                  }}
                >
                  Page {p.page_number}
                </button>
              ))}
            </div>
            <span style={{ fontSize: 12, color: "var(--muted)" }}>
              Method: <code>{page.extraction_method}</code>
            </span>
          </div>

          {page.warnings.length > 0 && (
            <div style={{ background: "var(--warn-bg)", color: "var(--warn-text)", padding: 8, borderRadius: 6, marginBottom: 8, fontSize: 12 }}>
              {page.warnings.join(" | ")}
            </div>
          )}

          {page.flagged_regions.length > 0 && (
            <div style={{ background: "var(--error-bg)", color: "var(--error-text)", padding: 8, borderRadius: 6, marginBottom: 8, fontSize: 12 }}>
              <strong>Flagged for Review ({page.flagged_regions.length}):</strong>{" "}
              {page.flagged_regions.map((fr, i) => (
                <button
                  key={i}
                  className="btn btn-sm"
                  style={{ marginLeft: 6 }}
                  onClick={() => setActiveBbox(fr.bbox)}
                >
                  {fr.reason}
                </button>
              ))}
            </div>
          )}

          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
            <div>
              <h4 style={{ margin: "0 0 6px 0" }}>Page Transcription (Reading Order)</h4>
              <pre
                style={{
                  whiteSpace: "pre-wrap",
                  background: "#f8fafc",
                  border: "1px solid var(--border)",
                  padding: 10,
                  borderRadius: 6,
                  maxHeight: 460,
                  overflowY: "auto",
                  fontSize: 12,
                  margin: 0,
                }}
              >
                {page.transcription || "(No text extracted)"}
              </pre>
            </div>
            <div>
              <h4 style={{ margin: "0 0 6px 0" }}>
                Source Page Image {activeBbox ? "(Highlighted)" : ""}
              </h4>
              {imgUrl ? (
                <img
                  src={imgUrl}
                  alt={`Page ${page.page_number}`}
                  style={{ width: "100%", border: "1px solid var(--border)", borderRadius: 6 }}
                />
              ) : (
                <div style={{ color: "var(--muted)" }}>Loading page image...</div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
