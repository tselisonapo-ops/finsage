import { useState, useEffect, useCallback } from "react";
import { useNavigate, useParams } from "react-router-dom";
import {
  ArrowLeft,
  Copy,
  ExternalLink,
  CheckCircle2,
  XCircle,
  MessageSquare,
  FileText,
  Send,
  Download,
  X,
  TriangleAlert,
} from "lucide-react";

import Shell from "../components/Shell";
import { opsApi, getCompanyId } from "../api/api";

// ─── Status flow model ───────────────────────────────────────────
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

const STATUS_FLOW = [
  "sent",
  "responded",
  "quote_requested",
  "quote_submitted",
  "accepted",
  "rejected",
];

function StatusPill({ status }) {
  return (
    <span className={`status-pill inquiry-${status}`}>
      {STATUS_LABELS[status] || status.replaceAll("_", " ")}
    </span>
  );
}

function InfoList({ rows }) {
  const visible = rows.filter(
    ([, value]) =>
      value !== null && value !== undefined && value !== ""
  );
  if (!visible.length) return null;
  return (
    <dl className="inquiry-info">
      {visible.map(([label, value]) => (
        <div className="inquiry-info-row" key={label}>
          <dt>{label}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

function DetailCard({ title, icon, children }) {
  return (
    <section className="surface-card">
      <div className="section-heading">
        <div>
          <h2>{title}</h2>
        </div>
        {icon}
      </div>
      {children}
    </section>
  );
}

// ─── Request quote drawer ────────────────────────────────────────
function RequestQuoteDrawer({ inquiry, onClose, onDone }) {
  const cid = getCompanyId();
  const [form, setForm] = useState({
    quote_request_notes: "",
    quote_required_by_date: "",
    quote_template_items: inquiry.quote_template_items || [],
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [newLine, setNewLine] = useState({ description: "", qty: 1, unit: "" });

  const set = (k, v) => setForm(f => ({ ...f, [k]: v }));

  function addLine() {
    if (!newLine.description) return;
    set("quote_template_items", [...form.quote_template_items, { ...newLine }]);
    setNewLine({ description: "", qty: 1, unit: "" });
  }

  async function submit(e) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      await opsApi.requestInquiryQuote(cid, inquiry.id, form);
      onDone();
    } catch (err) {
      setError(err.message || "Failed to send quote request");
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
            <span className="eyebrow dark">{inquiry.inquiry_no}</span>
            <h2>Request a quote</h2>
          </div>
          <button type="button" className="icon-btn" onClick={onClose}>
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
          <label>Request notes / instructions</label>
          <textarea
            rows="4"
            value={form.quote_request_notes}
            onChange={e => set("quote_request_notes", e.target.value)}
            placeholder="Specify what you need priced, delivery terms, etc."
          />

          <label>Quote required by</label>
          <input
            type="date"
            value={form.quote_required_by_date}
            onChange={e => set("quote_required_by_date", e.target.value)}
          />

          <label>Quote line items (optional template)</label>

          {form.quote_template_items.map((line, i) => (
            <div className="inquiry-template-row" key={i}>
              <span>{line.description}</span>
              <small>
                Qty {line.qty}
                {line.unit ? ` ${line.unit}` : ""}
              </small>
              <button
                type="button"
                onClick={() =>
                  set(
                    "quote_template_items",
                    form.quote_template_items.filter(
                      (_, idx) => idx !== i
                    )
                  )
                }
                aria-label="Remove line"
              >
                <X size={14} />
              </button>
            </div>
          ))}

          <div className="inquiry-template-add">
            <input
              value={newLine.description}
              onChange={e =>
                setNewLine(n => ({ ...n, description: e.target.value }))
              }
              placeholder="Item description"
            />
            <input
              type="number"
              min="0"
              value={newLine.qty}
              onChange={e => setNewLine(n => ({ ...n, qty: e.target.value }))}
              placeholder="Qty"
            />
            <input
              value={newLine.unit}
              onChange={e => setNewLine(n => ({ ...n, unit: e.target.value }))}
              placeholder="Unit"
            />
            <button type="button" className="ghost-btn" onClick={addLine}>
              Add
            </button>
          </div>

          <div className="drawer-actions">
            <button type="button" className="ghost-btn" onClick={onClose}>
              Cancel
            </button>
            <button type="submit" className="primary-btn" disabled={busy}>
              {busy ? "Sending…" : "Send quote request"}
            </button>
          </div>
        </form>
      </aside>
    </div>
  );
}

// ─── Close inquiry drawer ────────────────────────────────────────
function CloseInquiryDrawer({ inquiry, onClose, onDone }) {
  const cid = getCompanyId();
  const [decision, setDecision] = useState("accepted");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit() {
    setBusy(true);
    setError("");
    try {
      await opsApi.closeInquiry(cid, inquiry.id, { decision });
      onDone();
    } catch (err) {
      setError(err.message || "Could not close the inquiry");
      setBusy(false);
    }
  }

  return (
    <div className="drawer-backdrop" onMouseDown={onClose}>
      <aside
        className="request-drawer inquiry-drawer-narrow"
        onMouseDown={e => e.stopPropagation()}
      >
        <header className="drawer-header">
          <div>
            <span className="eyebrow dark">{inquiry.inquiry_no}</span>
            <h2>Close inquiry</h2>
          </div>
          <button type="button" className="icon-btn" onClick={onClose}>
            <X size={18} />
          </button>
        </header>

        {error && (
          <div className="alert alert-error">
            <TriangleAlert size={16} />
            <span>{error}</span>
          </div>
        )}

        <div className="inquiry-decision-list">
          {["accepted", "rejected"].map(d => (
            <label
              key={d}
              className={`inquiry-decision ${
                decision === d ? "selected" : ""
              } ${d}`}
            >
              <input
                type="radio"
                name="decision"
                value={d}
                checked={decision === d}
                onChange={() => setDecision(d)}
              />
              {d === "accepted" ? (
                <CheckCircle2 size={18} />
              ) : (
                <XCircle size={18} />
              )}
              <strong>
                {d === "accepted"
                  ? "Close as accepted"
                  : "Close as rejected"}
              </strong>
            </label>
          ))}
        </div>

        <div className="drawer-actions">
          <button type="button" className="ghost-btn" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="primary-btn"
            onClick={submit}
            disabled={busy}
          >
            {busy ? "Closing…" : "Close inquiry"}
          </button>
        </div>
      </aside>
    </div>
  );
}

// ─── Main page ───────────────────────────────────────────────────
export default function InquiryDetailPage() {
  const { inquiryId } = useParams();
  const cid = getCompanyId();
  const nav = useNavigate();

  const [session, setSession] = useState(null);
  const [inquiry, setInquiry] = useState(null);
  const [loading, setLoading] = useState(true);
  const [modal, setModal] = useState(null); // "request_quote" | "close"
  const [copied, setCopied] = useState(false);
  const [converting, setConverting] = useState(false);
  const [convertError, setConvertError] = useState("");

  const load = useCallback(() => {
    setLoading(true);
    opsApi
      .session(cid)
      .then(setSession)
      .catch(() => {});
    opsApi
      .getInquiry(cid, inquiryId)
      .then(r => setInquiry(r))
      .catch(() => setInquiry(null))
      .finally(() => setLoading(false));
  }, [cid, inquiryId]);

  useEffect(() => {
    load();
  }, [load]);

  function copyPortalLink() {
    const link = `${window.location.origin}/vendor-portal/inquiry/${inquiryId}`;
    navigator.clipboard.writeText(link).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    });
  }

  async function convertToProcurement() {
    setConverting(true);
    setConvertError("");
    try {
      const res = await opsApi.convertInquiryToProcurement(
        cid,
        inquiry.id,
        {}
      );
      nav(`/procurement/${res.case_id}`);
    } catch (err) {
      setConvertError(err.message || "Conversion failed");
      setConverting(false);
    }
  }

  if (loading)
    return (
      <Shell session={session} active="inquiries">
        <div className="loading-screen">Loading inquiry…</div>
      </Shell>
    );

  if (!inquiry)
    return (
      <Shell session={session} active="inquiries">
        <div className="beautiful-empty">
          <MessageSquare />
          <h3>Inquiry not found</h3>
          <p>It may have been deleted or the link is out of date.</p>
        </div>
      </Shell>
    );

  const isClosed = ["accepted", "rejected", "closed"].includes(
    inquiry.status
  );
  const documents = inquiry.documents || [];
  const currentIdx = STATUS_FLOW.indexOf(inquiry.status);

  return (
    <Shell session={session} active="inquiries">
      <button
        type="button"
        className="inquiry-back-link"
        onClick={() => nav("/inquiries")}
      >
        <ArrowLeft size={16} /> Back to inquiries
      </button>

      <div className="page-header inquiry-detail-head">
        <div>
          <span className="eyebrow dark">{inquiry.inquiry_no}</span>
          <h1>{inquiry.title}</h1>
          <p>
            {inquiry.inquiry_type === "vendor"
              ? "Vendor"
              : "Customer"}{" "}
            inquiry · <StatusPill status={inquiry.status} />
          </p>
        </div>

        <div className="inquiry-actions">
          <button
            type="button"
            className="ghost-btn"
            onClick={copyPortalLink}
          >
            <Copy size={16} /> {copied ? "Copied!" : "Copy portal link"}
          </button>

          {inquiry.status === "responded" && (
            <button
              type="button"
              className="primary-btn"
              onClick={() => setModal("request_quote")}
            >
              <Send size={16} /> Request quote
            </button>
          )}

          {inquiry.status === "quote_submitted" &&
            !inquiry.converted_case_id &&
            inquiry.inquiry_type === "vendor" && (
              <button
                type="button"
                className="primary-btn"
                onClick={convertToProcurement}
                disabled={converting}
              >
                <CheckCircle2 size={16} />
                {converting ? "Converting…" : "Convert to procurement"}
              </button>
            )}

          {!isClosed &&
            ["quote_submitted", "responded", "sent"].includes(
              inquiry.status
            ) && (
              <button
                type="button"
                className="ghost-btn inquiry-close-btn"
                onClick={() => setModal("close")}
              >
                <XCircle size={16} /> Close inquiry
              </button>
            )}
        </div>
      </div>

      {convertError && (
        <div className="alert alert-error">
          <TriangleAlert size={16} />
          <span>{convertError}</span>
        </div>
      )}

      <div className="inquiry-detail-grid">
        {/* ── LEFT: main content ── */}
        <div className="inquiry-detail-main">
          <DetailCard title="Inquiry details" icon={<MessageSquare />}>
            <InfoList
              rows={[
                ["Description", inquiry.description],
                ["Scope of work", inquiry.scope_of_work],
                ["Vendor", inquiry.vendor_name],
                ["Customer", inquiry.customer_name],
                [
                  "Created",
                  inquiry.created_at
                    ? new Date(inquiry.created_at).toLocaleString()
                    : null,
                ],
              ]}
            />
          </DetailCard>

          {inquiry.responded_at && (
            <DetailCard
              title="Counterparty response"
              icon={<MessageSquare />}
            >
              <InfoList
                rows={[
                  [
                    "Responded by",
                    inquiry.responded_by_name ||
                      inquiry.responded_by_email,
                  ],
                  [
                    "Responded at",
                    new Date(inquiry.responded_at).toLocaleString(),
                  ],
                  ["Lead time", inquiry.response_lead_time],
                  ["Availability", inquiry.response_availability],
                ]}
              />
              {inquiry.response_text && (
                <p className="inquiry-note">
                  {inquiry.response_text}
                </p>
              )}
            </DetailCard>
          )}

          {inquiry.quote_requested_at && (
            <DetailCard title="Quote request details" icon={<Send />}>
              <InfoList
                rows={[
                  [
                    "Requested at",
                    new Date(inquiry.quote_requested_at).toLocaleString(),
                  ],
                  ["Required by", inquiry.quote_required_by_date],
                ]}
              />
              {inquiry.quote_request_notes && (
                <p className="inquiry-note">
                  {inquiry.quote_request_notes}
                </p>
              )}
              {(inquiry.quote_template_items || []).length > 0 && (
                <div className="inquiry-lines">
                  <span className="eyebrow dark">TEMPLATE ITEMS</span>
                  <table className="hr-table">
                    <thead>
                      <tr>
                        <th>Description</th>
                        <th>Qty</th>
                        <th>Unit</th>
                      </tr>
                    </thead>
                    <tbody>
                      {inquiry.quote_template_items.map((line, i) => (
                        <tr key={i}>
                          <td>{line.description}</td>
                          <td>{line.qty}</td>
                          <td>{line.unit || "—"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </DetailCard>
          )}

          {inquiry.quote_submitted_at && (
            <DetailCard title="Submitted quote" icon={<FileText />}>
              <InfoList
                rows={[
                  ["Reference", inquiry.quote_reference],
                  [
                    "Amount",
                    inquiry.quote_amount
                      ? `${inquiry.quote_currency || "ZAR"} ${Number(
                          inquiry.quote_amount
                        ).toLocaleString(undefined, {
                          minimumFractionDigits: 2,
                        })}`
                      : null,
                  ],
                  ["Valid until", inquiry.quote_valid_until],
                  ["Payment terms", inquiry.quote_payment_terms],
                  ["Delivery terms", inquiry.quote_delivery_terms],
                  [
                    "Submitted at",
                    new Date(inquiry.quote_submitted_at).toLocaleString(),
                  ],
                ]}
              />
              {inquiry.quote_file_url && (
                <a
                  className="inquiry-file-link"
                  href={inquiry.quote_file_url}
                  target="_blank"
                  rel="noreferrer"
                >
                  <Download size={15} />
                  {inquiry.quote_file_name || "Download quote file"}
                </a>
              )}
              {inquiry.quote_details &&
                Array.isArray(inquiry.quote_details?.lines) &&
                inquiry.quote_details.lines.length > 0 && (
                  <div className="inquiry-lines">
                    <span className="eyebrow dark">QUOTE LINES</span>
                    <table className="hr-table">
                      <thead>
                        <tr>
                          <th>Description</th>
                          <th>Qty</th>
                          <th>Unit price</th>
                          <th>Total</th>
                        </tr>
                      </thead>
                      <tbody>
                        {inquiry.quote_details.lines.map((line, i) => {
                          const total =
                            Number(line.qty || 0) *
                            Number(line.unit_price || 0);
                          return (
                            <tr key={i}>
                              <td>{line.description}</td>
                              <td>{line.qty}</td>
                              <td>
                                {Number(
                                  line.unit_price || 0
                                ).toLocaleString(undefined, {
                                  minimumFractionDigits: 2,
                                })}
                              </td>
                              <td>
                                <strong>
                                  {total.toLocaleString(undefined, {
                                    minimumFractionDigits: 2,
                                  })}
                                </strong>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                )}
            </DetailCard>
          )}

          {documents.length > 0 && (
            <DetailCard title="Documents" icon={<FileText />}>
              <div className="inquiry-doc-list">
                {documents.map(doc => (
                  <div className="inquiry-doc-row" key={doc.id}>
                    <FileText size={16} />
                    <div>
                      <strong>{doc.file_name}</strong>
                      <small>
                        {doc.uploaded_by_party} · {doc.document_type}
                      </small>
                    </div>
                    <a
                      href={doc.file_url}
                      target="_blank"
                      rel="noreferrer"
                    >
                      Download
                    </a>
                  </div>
                ))}
              </div>
            </DetailCard>
          )}
        </div>

        {/* ── RIGHT: sidebar ── */}
        <div className="inquiry-side">
          <DetailCard title="Counterparty" icon={<MessageSquare />}>
            <InfoList
              rows={[
                ["Name", inquiry.recipient_name],
                ["Email", inquiry.recipient_email],
                ["Phone", inquiry.recipient_phone],
              ]}
            />
          </DetailCard>

          <DetailCard title="Portal link" icon={<ExternalLink />}>
            <p className="inquiry-side-hint">
              Share this link with the counterparty to respond to the
              inquiry.
            </p>
            <code className="inquiry-portal-code">
              {window.location.origin}/vendor-portal/inquiry/{inquiryId}
            </code>
            <button
              type="button"
              className="ghost-btn inquiry-copy-btn"
              onClick={copyPortalLink}
            >
              <Copy size={14} /> {copied ? "Copied!" : "Copy link"}
            </button>
          </DetailCard>

          {inquiry.converted_case_id && (
            <DetailCard
              title="Converted to procurement"
              icon={<CheckCircle2 />}
            >
              <p className="inquiry-side-hint">
                This inquiry was converted into a procurement case with an
                imported quote and a draft award. Continue with submit,
                approval and the purchase order on the case.
              </p>
              <button
                type="button"
                className="primary-btn inquiry-copy-btn"
                onClick={() => nav(`/procurement/${inquiry.converted_case_id}`)}
              >
                <ExternalLink size={15} /> Open procurement case
              </button>
            </DetailCard>
          )}

          <DetailCard title="Status flow" icon={<MessageSquare />}>
            <div className="inquiry-flow">
              {STATUS_FLOW.map((s, stepIdx) => {
                const isCurrent = inquiry.status === s;
                const isPast =
                  currentIdx > stepIdx &&
                  currentIdx !== -1;
                return (
                  <div
                    key={s}
                    className={`inquiry-flow-row ${
                      isCurrent ? "current" : isPast ? "past" : ""
                    }`}
                  >
                    <span className="inquiry-flow-dot" />
                    {STATUS_LABELS[s]}
                    {isCurrent && <em>current</em>}
                  </div>
                );
              })}
              {isClosed && (
                <div className="inquiry-flow-row current">
                  <span className="inquiry-flow-dot" />
                  {STATUS_LABELS[inquiry.status] || inquiry.status}
                  <em>closed</em>
                </div>
              )}
            </div>
          </DetailCard>
        </div>
      </div>

      {modal === "request_quote" && (
        <RequestQuoteDrawer
          inquiry={inquiry}
          onClose={() => setModal(null)}
          onDone={() => {
            setModal(null);
            load();
          }}
        />
      )}
      {modal === "close" && (
        <CloseInquiryDrawer
          inquiry={inquiry}
          onClose={() => setModal(null)}
          onDone={() => {
            setModal(null);
            load();
          }}
        />
      )}
    </Shell>
  );
}
