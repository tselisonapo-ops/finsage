import { useEffect, useState, useCallback } from "react";
import { useNavigate } from "react-router-dom";
import {
  Plus,
  Search,
  Copy,
  CheckCircle2,
  ChevronRight,
  MessageSquare,
  X,
  TriangleAlert,
} from "lucide-react";

import Shell from "../components/Shell";
import { opsApi, getCompanyId } from "../api/api";

// ─── Status pills ────────────────────────────────────────────────
// Styled with .status-pill + inquiry status variants defined in
// styles.css so the badges match the rest of FinSage Nexus instead of
// the off-brand inline styling this page used to carry.
const STATUS_LABELS = {
  draft: "Draft",
  sent: "Sent",
  responded: "Responded",
  quote_requested: "Quote requested",
  quote_submitted: "Quote submitted",
  accepted: "Accepted",
  rejected: "Rejected",
  closed: "Closed",
};

function StatusPill({ status }) {
  return (
    <span className={`status-pill inquiry-${status}`}>
      {STATUS_LABELS[status] || status.replaceAll("_", " ")}
    </span>
  );
}

// ─── New inquiry drawer ──────────────────────────────────────────
function NewInquiryDrawer({ onClose, onCreated }) {
  const cid = getCompanyId();
  const [form, setForm] = useState({
    inquiry_type: "vendor",
    vendor_id: "",
    customer_id: "",
    title: "",
    description: "",
    scope_of_work: "",
    recipient_name: "",
    recipient_email: "",
    recipient_phone: "",
    quote_template_items: [],
  });
  const [vendors, setVendors] = useState([]);
  const [customers, setCustomers] = useState([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [templateLine, setTemplateLine] = useState({
    description: "",
    qty: 1,
    unit: "",
  });

  useEffect(() => {
    opsApi
      .procurementVendors(cid)
      .then(r => setVendors(r?.vendors || r?.rows || []))
      .catch(() => setVendors([]));
    opsApi
      .customers?.(cid)
      .then(r => setCustomers(r?.customers || r?.rows || []))
      .catch(() => setCustomers([]));
  }, [cid]);

  const set = (k, v) => setForm(f => ({ ...f, [k]: v }));

  function addTemplateLine() {
    if (!templateLine.description) return;
    set("quote_template_items", [
      ...form.quote_template_items,
      { ...templateLine, unit_price: null },
    ]);
    setTemplateLine({ description: "", qty: 1, unit: "" });
  }

  function removeTemplateLine(i) {
    set(
      "quote_template_items",
      form.quote_template_items.filter((_, idx) => idx !== i)
    );
  }

  async function submit(e) {
    e.preventDefault();
    setError("");
    if (!form.title || !form.description) {
      setError("Title and description are required.");
      return;
    }
    setBusy(true);
    try {
      const payload = { ...form };
      if (form.inquiry_type === "vendor") delete payload.customer_id;
      else delete payload.vendor_id;
      const result = await opsApi.createInquiry(cid, payload);
      onCreated(result);
    } catch (err) {
      setError(err.message || "Failed to create inquiry");
      setBusy(false);
    }
  }

  return (
    <div className="drawer-backdrop" onMouseDown={onClose}>
      <aside
        className="request-drawer inquiry-drawer-wide"
        onMouseDown={e => e.stopPropagation()}
      >
        <header className="drawer-header">
          <div>
            <span className="eyebrow dark">PORTAL</span>
            <h2>New inquiry</h2>
          </div>
          <button
            type="button"
            className="icon-btn"
            onClick={onClose}
          >
            <X size={18} />
          </button>
        </header>

        {error && (
          <div className="alert alert-error">
            <TriangleAlert size={16} />
            <span>{error}</span>
          </div>
        )}

        <form className="drawer-form" onSubmit={submit}>
          <label>Inquiry type</label>
          <select
            value={form.inquiry_type}
            onChange={e => set("inquiry_type", e.target.value)}
          >
            <option value="vendor">Vendor</option>
            <option value="customer">Customer</option>
          </select>

          {form.inquiry_type === "vendor" ? (
            <>
              <label>Vendor (optional)</label>
              <select
                value={form.vendor_id}
                onChange={e => set("vendor_id", e.target.value)}
              >
                <option value="">— Select vendor —</option>
                {vendors.map(v => (
                  <option key={v.id} value={v.id}>
                    {v.name}
                  </option>
                ))}
              </select>
            </>
          ) : (
            <>
              <label>Customer (optional)</label>
              <select
                value={form.customer_id}
                onChange={e => set("customer_id", e.target.value)}
              >
                <option value="">— Select customer —</option>
                {customers.map(c => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </select>
            </>
          )}

          <div className="inquiry-grid-3">
            <div>
              <label>Recipient name</label>
              <input
                value={form.recipient_name}
                onChange={e => set("recipient_name", e.target.value)}
                placeholder="Jane Doe"
              />
            </div>
            <div>
              <label>Recipient email</label>
              <input
                type="email"
                value={form.recipient_email}
                onChange={e => set("recipient_email", e.target.value)}
                placeholder="jane@company.com"
              />
            </div>
            <div>
              <label>Recipient phone</label>
              <input
                value={form.recipient_phone}
                onChange={e => set("recipient_phone", e.target.value)}
                placeholder="+27 …"
              />
            </div>
          </div>

          <label>Title</label>
          <input
            value={form.title}
            onChange={e => set("title", e.target.value)}
            placeholder="e.g. Office furniture supply inquiry"
            required
          />

          <label>Description</label>
          <textarea
            rows="4"
            value={form.description}
            onChange={e => set("description", e.target.value)}
            placeholder="Describe what you need…"
            required
          />

          <label>Scope of work</label>
          <textarea
            rows="3"
            value={form.scope_of_work}
            onChange={e => set("scope_of_work", e.target.value)}
            placeholder="Detailed scope, specs, delivery requirements…"
          />

          <label>Quote template lines (optional)</label>
          <p className="inquiry-hint">
            The counterparty fills in pricing for these lines on the portal.
          </p>

          {form.quote_template_items.map((line, i) => (
            <div
              className="inquiry-template-row"
              key={i}
            >
              <span>{line.description}</span>
              <small>
                Qty {line.qty}
                {line.unit ? ` ${line.unit}` : ""}
              </small>
              <button
                type="button"
                onClick={() => removeTemplateLine(i)}
                aria-label="Remove line"
              >
                <X size={14} />
              </button>
            </div>
          ))}

          <div className="inquiry-template-add">
            <input
              value={templateLine.description}
              onChange={e =>
                setTemplateLine(t => ({ ...t, description: e.target.value }))
              }
              placeholder="Item description"
            />
            <input
              type="number"
              min="0"
              value={templateLine.qty}
              onChange={e =>
                setTemplateLine(t => ({ ...t, qty: e.target.value }))
              }
              placeholder="Qty"
            />
            <input
              value={templateLine.unit}
              onChange={e =>
                setTemplateLine(t => ({ ...t, unit: e.target.value }))
              }
              placeholder="Unit"
            />
            <button
              type="button"
              className="ghost-btn"
              onClick={addTemplateLine}
            >
              Add
            </button>
          </div>

          <div className="drawer-actions">
            <button
              type="button"
              className="ghost-btn"
              onClick={onClose}
            >
              Cancel
            </button>
            <button type="submit" className="primary-btn" disabled={busy}>
              {busy ? "Creating…" : "Create & send link"}
            </button>
          </div>
        </form>
      </aside>
    </div>
  );
}

// ─── Main page ───────────────────────────────────────────────────
export default function InquiriesPage() {
  const cid = getCompanyId();
  const nav = useNavigate();

  const [session, setSession] = useState(null);
  const [tab, setTab] = useState("vendor");
  const [inquiries, setInquiries] = useState([]);
  const [loading, setLoading] = useState(true);
  const [search, setSearch] = useState("");
  const [showForm, setShowForm] = useState(false);
  const [copiedId, setCopiedId] = useState(null);
  const [justCreated, setJustCreated] = useState(null);

  const load = useCallback(() => {
    setLoading(true);
    opsApi
      .session(cid)
      .then(setSession)
      .catch(() => {});
    opsApi
      .listInquiries(cid, { type: tab })
      .then(r => setInquiries(r?.inquiries || []))
      .catch(() => setInquiries([]))
      .finally(() => setLoading(false));
  }, [cid, tab]);

  useEffect(() => {
    load();
  }, [load]);

  function copyLink(inq) {
    const origin = window.location.origin;
    const link = `${origin}/vendor-portal/inquiry/${inq.id}`;
    navigator.clipboard.writeText(link).then(() => {
      setCopiedId(inq.id);
      setTimeout(() => setCopiedId(null), 2000);
    });
  }

  function handleCreated(result) {
    setShowForm(false);
    setJustCreated(result);
    load();
  }

  const filtered = inquiries.filter(
    inq =>
      !search ||
      inq.inquiry_no?.toLowerCase().includes(search.toLowerCase()) ||
      inq.title?.toLowerCase().includes(search.toLowerCase()) ||
      inq.recipient_name?.toLowerCase().includes(search.toLowerCase()) ||
      inq.vendor_name?.toLowerCase().includes(search.toLowerCase()) ||
      inq.customer_name?.toLowerCase().includes(search.toLowerCase())
  );

  return (
    <Shell session={session} active="inquiries">
      <div className="page-header">
        <div>
          <span className="eyebrow dark">PORTAL</span>
          <h1>Inquiries</h1>
          <p>
            Send and track vendor & customer inquiries and quote requests.
          </p>
        </div>

        <button
          type="button"
          className="primary-btn"
          onClick={() => setShowForm(true)}
        >
          <Plus size={17} /> New inquiry
        </button>
      </div>

      {justCreated?.token && (
        <div className="alert alert-success inquiry-created">
          <CheckCircle2 size={18} />
          <div className="inquiry-created-body">
            <strong>
              Inquiry {justCreated.inquiry_no} created — share the portal
              link with the counterparty:
            </strong>
            <div className="inquiry-created-row">
              <code>
                {window.location.origin}/vendor-portal/inquiry/
                {justCreated.id}
              </code>
              <button
                type="button"
                className="ghost-btn"
                onClick={() =>
                  navigator.clipboard.writeText(
                    `${window.location.origin}/vendor-portal/inquiry/${justCreated.id}`
                  )
                }
              >
                <Copy size={14} /> Copy
              </button>
            </div>
            <small>
              The secure token is embedded in this link — keep it inside
              your organisation.
            </small>
          </div>
          <button
            type="button"
            className="icon-btn"
            onClick={() => setJustCreated(null)}
            aria-label="Dismiss"
          >
            <X size={16} />
          </button>
        </div>
      )}

      <section className="surface-card">
        <div className="request-toolbar inquiry-toolbar">
          <div className="inquiry-tabs">
            {["vendor", "customer"].map(t => (
              <button
                key={t}
                type="button"
                className={`inquiry-tab ${
                  tab === t ? "active" : ""
                }`}
                onClick={() => setTab(t)}
              >
                {t === "vendor" ? "Vendor" : "Customer"} inquiries
              </button>
            ))}
          </div>

          <div className="search-box">
            <Search size={16} />
            <input
              value={search}
              onChange={e => setSearch(e.target.value)}
              placeholder="Search inquiries…"
            />
          </div>
        </div>

        <div className="inquiry-list">
          {loading ? (
            <div className="beautiful-empty">
              <MessageSquare />
              <h3>Loading inquiries…</h3>
              <p>Fetching your vendor and customer inquiries.</p>
            </div>
          ) : filtered.length === 0 ? (
            <div className="beautiful-empty">
              <MessageSquare />
              <h3>No inquiries yet</h3>
              <p>
                Create your first inquiry and share the secure portal link
                with the counterparty.
              </p>
              <button
                type="button"
                className="primary-btn"
                onClick={() => setShowForm(true)}
              >
                <Plus size={16} /> New inquiry
              </button>
            </div>
          ) : (
            filtered.map(inq => (
              <button
                key={inq.id}
                type="button"
                className="inquiry-row"
                onClick={() => nav(`/inquiries/${inq.id}`)}
              >
                <div className="request-ref">
                  <span className="request-icon">
                    <MessageSquare size={16} />
                  </span>
                  <div>
                    <strong>{inq.inquiry_no}</strong>
                    <small>
                      {inq.vendor_name ||
                        inq.customer_name ||
                        (inq.inquiry_type === "vendor"
                          ? "Vendor"
                          : "Customer")}
                    </small>
                  </div>
                </div>

                <div className="request-title">
                  <strong>{inq.title}</strong>
                  <small>
                    {inq.recipient_name ||
                      inq.recipient_email ||
                      "No recipient yet"}
                  </small>
                </div>

                <StatusPill status={inq.status} />

                <span className="inquiry-created">
                  {inq.created_at
                    ? new Date(inq.created_at).toLocaleDateString()
                    : "—"}
                </span>

                <span className="inquiry-row-actions">
                  <span
                    role="button"
                    tabIndex={-1}
                    className={`inquiry-link-chip ${
                      copiedId === inq.id ? "copied" : ""
                    }`}
                    title="Copy portal link"
                    onClick={e => {
                      e.stopPropagation();
                      copyLink(inq);
                    }}
                  >
                    <Copy size={13} />
                    {copiedId === inq.id ? "Copied" : "Link"}
                  </span>
                  <ChevronRight size={16} />
                </span>
              </button>
            ))
          )}
        </div>
      </section>

      {showForm && (
        <NewInquiryDrawer
          onClose={() => setShowForm(false)}
          onCreated={handleCreated}
        />
      )}
    </Shell>
  );
}
