import { useState } from "react";
import { api, setToken } from "../api";
import type { AuthResponse } from "../types";

interface Props {
  onAuth: (auth: AuthResponse) => void;
}

const DEMO_ACCOUNTS = [
  { label: "Northstar Owner", email: "owner@northstar.demo" },
  { label: "Alice (Juniper & Meridian)", email: "alice@northstar.demo" },
  { label: "Bob (Cedar only)", email: "bob@northstar.demo" },
  { label: "Juniper Client User", email: "juniper.client@northstar.demo" },
  { label: "Apex Owner (Firm 2)", email: "owner@apex.demo" },
];

export function AuthScreen({ onAuth }: Props) {
  const [mode, setMode] = useState<"login" | "signup">("login");
  const [email, setEmail] = useState("owner@northstar.demo");
  const [password, setPassword] = useState("demo-password-123");
  const [fullName, setFullName] = useState("");
  const [firmName, setFirmName] = useState("");
  const [isSolo, setIsSolo] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      const res =
        mode === "login"
          ? await api.login(email, password)
          : await api.signup({
              email,
              full_name: fullName,
              password,
              firm_name: firmName || undefined,
              is_solo: isSolo,
            });
      setToken(res.access_token);
      onAuth(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Authentication failed");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="auth-wrap">
      <div className="auth-card">
        <h2 style={{ marginTop: 0 }}>Practice Desk</h2>
        <p style={{ color: "var(--muted)", marginTop: -8, marginBottom: 16 }}>
          Multi-tenant document intelligence for accounting practices
        </p>

        <div style={{ display: "flex", gap: 8, marginBottom: 16 }}>
          <button
            type="button"
            className={`btn ${mode === "login" ? "btn-primary" : ""}`}
            onClick={() => setMode("login")}
          >
            Sign In
          </button>
          <button
            type="button"
            className={`btn ${mode === "signup" ? "btn-primary" : ""}`}
            onClick={() => setMode("signup")}
          >
            Create Practice
          </button>
        </div>

        <form onSubmit={handleSubmit} style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          {mode === "signup" && (
            <>
              <input
                className="input"
                placeholder="Full name"
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                required
              />
              <input
                className="input"
                placeholder="Practice / Firm name (optional for solo)"
                value={firmName}
                onChange={(e) => setFirmName(e.target.value)}
              />
              <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 13 }}>
                <input
                  type="checkbox"
                  checked={isSolo}
                  onChange={(e) => setIsSolo(e.target.checked)}
                />
                Solo one-person practice
              </label>
            </>
          )}
          <input
            className="input"
            type="email"
            placeholder="Email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            required
          />
          <input
            className="input"
            type="password"
            placeholder="Password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
          />

          {error && (
            <div style={{ color: "var(--error-text)", background: "var(--error-bg)", padding: 8, borderRadius: 6 }}>
              {error}
            </div>
          )}

          <button className="btn btn-primary" type="submit" disabled={loading}>
            {loading ? "Working..." : mode === "login" ? "Sign In" : "Create Isolated Practice"}
          </button>
        </form>

        {mode === "login" && (
          <div style={{ marginTop: 18, borderTop: "1px solid var(--border)", paddingTop: 12 }}>
            <div style={{ fontSize: 12, color: "var(--muted)", marginBottom: 8 }}>
              Seeded demo accounts (password: <code>demo-password-123</code>):
            </div>
            <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
              {DEMO_ACCOUNTS.map((acc) => (
                <button
                  key={acc.email}
                  type="button"
                  className="btn btn-sm"
                  onClick={() => {
                    setEmail(acc.email);
                    setPassword("demo-password-123");
                  }}
                >
                  {acc.label}
                </button>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
