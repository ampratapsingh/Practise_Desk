import { useCallback, useEffect, useState } from "react";
import { UserPlus, X } from "lucide-react";
import { api } from "../api";
import type { ClientWorkspace, FirmMember } from "../types";

interface Props {
  firmId: string;
  clients: ClientWorkspace[];
  onClose: () => void;
}

export function ManageFirmModal({ firmId, clients, onClose }: Props) {
  const [members, setMembers] = useState<FirmMember[]>([]);
  const [email, setEmail] = useState("");
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("demo-password-123");
  const [role, setRole] = useState<"admin" | "accountant" | "client_user">("accountant");
  const [assignClientByUser, setAssignClientByUser] = useState<Record<string, string>>({});
  const [msg, setMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadMembers = useCallback(async () => {
    try {
      const list = await api.listMembers(firmId);
      setMembers(list);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load members");
    }
  }, [firmId]);

  useEffect(() => {
    loadMembers();
  }, [loadMembers]);

  async function handleInvite(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setMsg(null);
    try {
      await api.inviteMember(firmId, {
        email: email.trim(),
        full_name: fullName.trim(),
        password,
        role,
      });
      setEmail("");
      setFullName("");
      setMsg("Member added to firm.");
      await loadMembers();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to add member");
    }
  }

  async function handleAssign(userId: string) {
    const clientId = assignClientByUser[userId] || clients[0]?.id;
    if (!clientId) return;
    setError(null);
    setMsg(null);
    try {
      await api.assignClient(firmId, clientId, userId);
      setMsg("Client workspace assigned.");
      await loadMembers();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to assign client");
    }
  }

  const clientName = (id: string) => clients.find((c) => c.id === id)?.code || id;

  return (
    <div
      style={{
        position: "fixed",
        inset: 0,
        background: "rgba(15, 23, 42, 0.45)",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        zIndex: 50,
        padding: 16,
      }}
    >
      <div className="card" style={{ width: "100%", maxWidth: 680, maxHeight: "85vh", overflowY: "auto" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
          <h3 style={{ margin: 0 }}>Manage Firm Members & Client Access</h3>
          <button className="btn btn-sm" onClick={onClose}>
            <X size={14} />
          </button>
        </div>

        <form onSubmit={handleInvite} style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8, marginBottom: 14 }}>
          <input
            className="input"
            placeholder="Full name"
            value={fullName}
            onChange={(e) => setFullName(e.target.value)}
            required
          />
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
            placeholder="Initial password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
          />
          <select className="input" value={role} onChange={(e) => setRole(e.target.value as typeof role)}>
            <option value="accountant">Accountant</option>
            <option value="client_user">Client User</option>
            <option value="admin">Admin</option>
          </select>
          <button className="btn btn-primary" type="submit" style={{ gridColumn: "1 / -1", justifyContent: "center" }}>
            <UserPlus size={15} /> Add / Invite Member
          </button>
        </form>

        {msg && <div style={{ color: "var(--success-text)", background: "var(--success-bg)", padding: 8, borderRadius: 6, marginBottom: 10 }}>{msg}</div>}
        {error && <div style={{ color: "var(--error-text)", background: "var(--error-bg)", padding: 8, borderRadius: 6, marginBottom: 10 }}>{error}</div>}

        <table>
          <thead>
            <tr>
              <th>Member</th>
              <th>Role</th>
              <th>Assigned Clients</th>
              <th>Assign Client</th>
            </tr>
          </thead>
          <tbody>
            {members.map((m) => (
              <tr key={m.user_id}>
                <td>
                  <strong>{m.full_name}</strong>
                  <div style={{ fontSize: 11, color: "var(--muted)" }}>{m.email}</div>
                </td>
                <td><code>{m.role}</code></td>
                <td>
                  {m.role === "owner" || m.role === "admin"
                    ? "All firm clients"
                    : m.assigned_client_ids.length > 0
                    ? m.assigned_client_ids.map(clientName).join(", ")
                    : "None"}
                </td>
                <td>
                  {m.role !== "owner" && m.role !== "admin" && clients.length > 0 ? (
                    <div style={{ display: "flex", gap: 4 }}>
                      <select
                        className="input"
                        style={{ padding: "3px 6px", fontSize: 12 }}
                        value={assignClientByUser[m.user_id] || clients[0].id}
                        onChange={(e) =>
                          setAssignClientByUser((prev) => ({ ...prev, [m.user_id]: e.target.value }))
                        }
                      >
                        {clients.map((c) => (
                          <option key={c.id} value={c.id}>
                            {c.code}
                          </option>
                        ))}
                      </select>
                      <button className="btn btn-sm" type="button" onClick={() => handleAssign(m.user_id)}>
                        Assign
                      </button>
                    </div>
                  ) : (
                    "—"
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
