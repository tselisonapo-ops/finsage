/** Access.jsx — Commerce workspace users, roles & authorization model. */

import { useState } from "react";
import { UserPlus, ShieldCheck, Fingerprint } from "lucide-react";
import { commerceApi } from "../services/commerceApi.js";
import { PageHead, Card, Stat, Table, Tag, Modal, toast, useAsync, StatsSkeleton } from "../components/ui.jsx";
import { num, fmtDate, initials } from "../utils/format.js";

const ROLES = [
  ["Commerce Administrator", "Full workspace configuration"],
  ["Commerce Manager", "Orders, catalogue and channel operations"],
  ["Marketplace Manager", "Connections, listings and sync"],
  ["Catalogue Manager", "Products, variants and pricing"],
  ["Inventory Manager", "Stock, reservations and adjustments"],
  ["Fulfilment Operator", "Picking, packing and dispatch"],
  ["Finance Analyst", "Settlements and reconciliation"],
  ["Finance Approver", "Settlement approvals and GL posting"],
  ["Read-only Auditor", "View-only access for audit purposes"],
];

export function Access() {
  const { loading, data } = useAsync(() => commerceApi.workspaceUsers(), []);
  const [inviteOpen, setInviteOpen] = useState(false);
  const counts = data?.counts || {};

  return (
    <>
      <PageHead
        kicker="Security & governance"
        title="Users & Access"
        desc="Control who can access Commerce and what each person can do."
        actions={
          <>
            <button className="btn" onClick={() => toast("Access audit exported", "info")}>
              <Fingerprint size={15} /> Access audit
            </button>
            <button className="btn primary" onClick={() => setInviteOpen(true)}>
              <UserPlus size={15} /> Invite user
            </button>
          </>
        }
      />

      {loading ? (
        <StatsSkeleton count={3} />
      ) : (
        <div className="grid cols-3" style={{ marginBottom: 18 }}>
          <Stat index={0} label="Commerce administrators" value={counts.admins || 0} tone="purple" sub="full workspace configuration" format={(v) => num(v)} />
          <Stat index={1} label="Operations users" value={counts.operations || 0} sub="orders, inventory and fulfilment" format={(v) => num(v)} />
          <Stat index={2} label="Finance users" value={counts.finance || 0} tone="green" sub="settlements and reconciliation" format={(v) => num(v)} />
        </div>
      )}

      <Card title="Workspace members" className="rise" style={{ "--i": 2 }}>
        <Table
          keyField="email"
          empty="No members yet"
          columns={[
            {
              key: "name", label: "User",
              render: (u) => (
                <div style={{ display: "flex", alignItems: "center", gap: 11 }}>
                  <div className="avatar" style={{ width: 32, height: 32, fontSize: 11 }}>{initials(u.name)}</div>
                  <div>
                    <div className="cell-main">{u.name}</div>
                    <div className="cell-sub">{u.email}</div>
                  </div>
                </div>
              ),
            },
            { key: "role", label: "Role" },
            { key: "scope", label: "Commerce access" },
            { key: "last_active", label: "Last active", render: (u) => fmtDate(u.last_active) },
            { key: "status", label: "Status", render: (u) => <Tag>{u.status}</Tag> },
          ]}
          rows={data?.members || []}
        />
      </Card>

      <div className="grid cols-2" style={{ marginTop: 16 }}>
        <Card title="Available Commerce roles" sub="Configurable per company" className="rise" style={{ "--i": 3 }}>
          <div style={{ display: "grid", gap: 9 }}>
            {ROLES.map(([role, desc]) => (
              <div key={role} className="channel-row">
                <span className="stat-icon" style={{ width: 28, height: 28 }}>
                  <ShieldCheck size={13} />
                </span>
                <div className="channel-info">
                  <b style={{ fontSize: 12.5 }}>{role}</b>
                  <small>{desc}</small>
                </div>
              </div>
            ))}
          </div>
        </Card>

        <Card title="Authorization model" className="rise" style={{ "--i": 4 }}>
          <div style={{ color: "var(--muted)", fontSize: 13, lineHeight: 1.75 }}>
            <p style={{ marginTop: 0 }}>
              Commerce access is granted <b style={{ color: "var(--text)" }}>separately
              from Accounting access</b>. The workspace reuses FinSage identity
              and company tenancy, but enforces Commerce-specific entitlements,
              role permissions and session policies.
            </p>
            <ul style={{ paddingLeft: 18, margin: "10px 0" }}>
              <li>A Commerce-only employee never gains Accounting access</li>
              <li>Every API request re-validates membership + entitlement + permission server-side</li>
              <li>Company isolation is enforced at the schema level</li>
              <li>All sensitive operations are audit-logged</li>
            </ul>
            <p style={{ marginBottom: 0 }}>
              The Commerce launcher tile in FinSage is hidden for companies
              without a retail profile, and for users without Commerce access.
            </p>
          </div>
        </Card>
      </div>

      <InviteModal open={inviteOpen} onClose={() => setInviteOpen(false)} />
    </>
  );
}

function InviteModal({ open, onClose }) {
  const [email, setEmail] = useState("");
  const [role, setRole] = useState("Commerce Operator");
  const [busy, setBusy] = useState(false);

  async function submit(e) {
    e.preventDefault();
    setBusy(true);
    try {
      await commerceApi.inviteUser({ email, role });
      toast(`Invitation sent to ${email}`, "ok");
      onClose();
      setEmail("");
    } catch (err) {
      if (err.status === 404) toast("User service not deployed yet — invite simulated", "warn");
      else toast(err.message || "Invite failed", "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Invite a Commerce user"
      sub="They will only see the Commerce workspace — never Accounting"
      footer={
        <>
          <button className="btn" onClick={onClose}>Cancel</button>
          <button className="btn primary" disabled={busy || !email} onClick={submit}>
            {busy ? "Sending…" : "Send invitation"}
          </button>
        </>
      }
    >
      <form onSubmit={submit}>
        <label className="form-label">Email address</label>
        <input className="field" style={{ width: "100%" }} type="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="colleague@company.co.za" />
        <label className="form-label">Commerce role</label>
        <select className="field" style={{ width: "100%" }} value={role} onChange={(e) => setRole(e.target.value)}>
          {ROLES.map(([r]) => <option key={r}>{r}</option>)}
        </select>
      </form>
    </Modal>
  );
}
