import {useEffect,useState} from "react";
import {getCompanyId,getToken} from "../../api/api";

/**
 * Procurement settings.
 *
 * Backed by:
 *   GET   /api/companies/{id}/ops/procurement/settings            (procurement.settings.view)
 *   PATCH /api/companies/{id}/ops/procurement/settings            (procurement.settings.manage)
 *   POST  /api/companies/{id}/ops/procurement/settings/test-email (procurement.email.test)
 *
 * The SMTP password is write-only: the backend stores it encrypted
 * and only reports `smtp_password_configured`. Sending a blank
 * password keeps the stored one.
 */

const SECURITY_OPTIONS=[
  {value:"ssl",label:"SSL/TLS (recommended, port 465)"},
  {value:"starttls",label:"STARTTLS (port 587)"},
  {value:"none",label:"None (not recommended)"},
];

const emptyForm={
  default_currency:"",
  minimum_quotes_enabled:false,
  default_quote_requirement:3,
  allow_single_source:false,
  require_single_source_reason:false,
  allow_emergency_procurement:false,
  require_emergency_reason:false,
  require_vendor_qualification:false,
  require_vendor_compliance:false,
  allow_restricted_vendor:false,
  require_quote_comparison:false,
  require_selection_reason:false,
  po_required:false,
  allow_po_bypass:false,
  require_po_bypass_reason:false,
  procurement_email_enabled:false,
  sender_name:"",
  sender_email:"",
  reply_to_email:"",
  smtp_host:"",
  smtp_port:587,
  smtp_username:"",
  smtp_password:"",
  smtp_security:"starttls",
  smtp_timeout_seconds:30,
  rfq_subject_template:"",
  rfq_body_template:"",
};

export default function ProcurementSettings(){
  const companyId=getCompanyId();
  const token=getToken();
  const apiBase=import.meta.env.VITE_API_BASE_URL || "";

  const [form,setForm]=useState(emptyForm);
  const [passwordConfigured,setPasswordConfigured]=useState(false);
  const [initialised,setInitialised]=useState(true);
  const [testRecipient,setTestRecipient]=useState("");
  const [testing,setTesting]=useState(false);

  const [loading,setLoading]=useState(true);
  const [saving,setSaving]=useState(false);
  const [message,setMessage]=useState("");
  const [error,setError]=useState("");

  function headers(){
    return {
      "Content-Type":"application/json",
      Authorization:`Bearer ${token}`,
    };
  }

  useEffect(()=>{
    loadSettings();
  },[]);

  async function loadSettings(){
    setLoading(true);
    setError("");
    setMessage("");

    try{
      const res=await fetch(
        `${apiBase}/api/companies/${companyId}/ops/procurement/settings`,
        {headers:headers()}
      );

      const data=await res.json();

      if(res.status===404){
        // Backend raises ValueError when the row has not been
        // initialised yet (usually before setup completed).
        setInitialised(false);
        setLoading(false);
        return;
      }

      if(!res.ok){
        throw new Error(
          data.error || "Unable to load procurement settings."
        );
      }

      setInitialised(true);
      setPasswordConfigured(!!data.smtp_password_configured);
      setForm({
        default_currency:data.default_currency || "",
        minimum_quotes_enabled:!!data.minimum_quotes_enabled,
        default_quote_requirement:
          data.default_quote_requirement ?? 3,
        allow_single_source:!!data.allow_single_source,
        require_single_source_reason:
          !!data.require_single_source_reason,
        allow_emergency_procurement:
          !!data.allow_emergency_procurement,
        require_emergency_reason:
          !!data.require_emergency_reason,
        require_vendor_qualification:
          !!data.require_vendor_qualification,
        require_vendor_compliance:
          !!data.require_vendor_compliance,
        allow_restricted_vendor:!!data.allow_restricted_vendor,
        require_quote_comparison:!!data.require_quote_comparison,
        require_selection_reason:!!data.require_selection_reason,
        po_required:!!data.po_required,
        allow_po_bypass:!!data.allow_po_bypass,
        require_po_bypass_reason:!!data.require_po_bypass_reason,
        procurement_email_enabled:!!data.procurement_email_enabled,
        sender_name:data.sender_name || "",
        sender_email:data.sender_email || "",
        reply_to_email:data.reply_to_email || "",
        smtp_host:data.smtp_host || "",
        smtp_port:data.smtp_port || 587,
        smtp_username:data.smtp_username || "",
        smtp_password:"",
        smtp_security:data.smtp_security || "starttls",
        smtp_timeout_seconds:data.smtp_timeout_seconds || 30,
        rfq_subject_template:data.rfq_subject_template || "",
        rfq_body_template:data.rfq_body_template || "",
      });

    }catch(e){
      setError(e.message);
    }finally{
      setLoading(false);
    }
  }

  function change(e){
    const {name,type,value,checked}=e.target;

    setForm(prev=>({
      ...prev,
      [name]:type==="checkbox"?checked:value,
    }));
  }

  async function save(){
    setSaving(true);
    setMessage("");
    setError("");

    try{
      const payload={...form};

      // The password field is write-only: only send it when the
      // user actually typed one, otherwise keep the stored value.
      if(!payload.smtp_password){
        delete payload.smtp_password;
      }

      payload.default_quote_requirement=Number(
        payload.default_quote_requirement || 0
      );
      payload.smtp_port=Number(payload.smtp_port || 587);
      payload.smtp_timeout_seconds=Number(
        payload.smtp_timeout_seconds || 30
      );

      const res=await fetch(
        `${apiBase}/api/companies/${companyId}/ops/procurement/settings`,
        {
          method:"PATCH",
          headers:headers(),
          body:JSON.stringify(payload),
        }
      );

      const data=await res.json();

      if(!res.ok){
        throw new Error(
          data.error || "Unable to save procurement settings."
        );
      }

      setPasswordConfigured(!!data.smtp_password_configured);
      setForm(prev=>({...prev,smtp_password:""}));
      setMessage("Procurement settings saved successfully.");

    }catch(e){
      setError(e.message);
    }finally{
      setSaving(false);
    }
  }

  async function sendTestEmail(){
    const recipient=(testRecipient || "").trim();

    if(!recipient){
      setError(
        "Enter a recipient email address to send the test to."
      );
      return;
    }

    setTesting(true);
    setError("");
    setMessage("");

    try{
      const res=await fetch(
        `${apiBase}/api/companies/${companyId}/ops/procurement/settings/test-email`,
        {
          method:"POST",
          headers:headers(),
          body:JSON.stringify({recipient_email:recipient}),
        }
      );

      const data=await res.json();

      if(!res.ok){
        throw new Error(
          data.error || "Test email could not be sent."
        );
      }

      setMessage(
        data.message ||
          data.detail ||
          `Test email sent to ${recipient}.`
      );

    }catch(e){
      setError(e.message);
    }finally{
      setTesting(false);
    }
  }

  if(loading){
    return (
      <div className="settings-card settings-loading">
        Loading procurement settings…
      </div>
    );
  }

  if(!initialised){
    return (
      <div className="settings-card settings-empty">
        <strong>Procurement settings are not initialised yet.</strong>
        <span>
          Complete the organisation setup wizard first
          (Settings → Organisation Setup), then reopen this page —
          the procurement defaults are created with the company
          workspace.
        </span>
      </div>
    );
  }

  return (
    <div className="ops-settings">


      {error&&(
        <div className="settings-alert settings-alert-error">
          <strong>Procurement settings error</strong>
          <span>{error}</span>
        </div>
      )}

      {message&&(
        <div className="settings-alert settings-alert-success">
          <strong>Success</strong>
          <span>{message}</span>
        </div>
      )}


      <section className="settings-card">

        <div className="settings-card-header">
          <div>
            <h3>Quotes &amp; sourcing</h3>

            <p>
              Controls applied when sourcing events and RFQs are
              prepared.
            </p>
          </div>
        </div>

        <div className="settings-form-grid">

          <label className="settings-field">
            <span>Default currency</span>
            <input
              name="default_currency"
              value={form.default_currency}
              onChange={change}
              placeholder="LSL"
              maxLength={3}
            />
          </label>

          <label className="settings-field">
            <span>Minimum quotes required</span>
            <input
              type="number"
              min="0"
              name="default_quote_requirement"
              value={form.default_quote_requirement}
              onChange={change}
            />
          </label>

        </div>

        <div className="settings-toggle-stack">

          <label className="settings-toggle-row">
            <input
              type="checkbox"
              name="minimum_quotes_enabled"
              checked={form.minimum_quotes_enabled}
              onChange={change}
            />

            <span className="settings-toggle-text">
              <strong>Enforce minimum quotes</strong>
              <small>
                Sourcing events must collect at least the minimum
                number of quotes before awarding.
              </small>
            </span>
          </label>

          <label className="settings-toggle-row">
            <input
              type="checkbox"
              name="require_quote_comparison"
              checked={form.require_quote_comparison}
              onChange={change}
            />

            <span className="settings-toggle-text">
              <strong>Require quote comparison</strong>
              <small>
                Quotes must be compared side by side before a
                vendor is recommended.
              </small>
            </span>
          </label>

          <label className="settings-toggle-row">
            <input
              type="checkbox"
              name="require_selection_reason"
              checked={form.require_selection_reason}
              onChange={change}
            />

            <span className="settings-toggle-text">
              <strong>Require selection reason</strong>
              <small>
                The chosen vendor must be justified when an award
                is raised.
              </small>
            </span>
          </label>

          <label className="settings-toggle-row">
            <input
              type="checkbox"
              name="allow_single_source"
              checked={form.allow_single_source}
              onChange={change}
            />

            <span className="settings-toggle-text">
              <strong>Allow single-source awards</strong>
              <small>
                Permit awarding without competitive quotes.
              </small>
            </span>
          </label>

          {form.allow_single_source&&(
            <label className="settings-toggle-row settings-toggle-nested">
              <input
                type="checkbox"
                name="require_single_source_reason"
                checked={form.require_single_source_reason}
                onChange={change}
              />

              <span className="settings-toggle-text">
                <strong>Require single-source reason</strong>
                <small>
                  Single-source awards must include a written
                  justification.
                </small>
              </span>
            </label>
          )}

          <label className="settings-toggle-row">
            <input
              type="checkbox"
              name="allow_emergency_procurement"
              checked={form.allow_emergency_procurement}
              onChange={change}
            />

            <span className="settings-toggle-text">
              <strong>Allow emergency procurement</strong>
              <small>
                Fast-track sourcing outside the normal workflow.
              </small>
            </span>
          </label>

          {form.allow_emergency_procurement&&(
            <label className="settings-toggle-row settings-toggle-nested">
              <input
                type="checkbox"
                name="require_emergency_reason"
                checked={form.require_emergency_reason}
                onChange={change}
              />

              <span className="settings-toggle-text">
                <strong>Require emergency reason</strong>
                <small>
                  Emergency purchases must record why the normal
                  process was skipped.
                </small>
              </span>
            </label>
          )}

        </div>

      </section>


      <section className="settings-card">

        <div className="settings-card-header">
          <div>
            <h3>Vendor requirements</h3>

            <p>
              Vendor eligibility checks applied before a vendor can
              be invited or awarded.
            </p>
          </div>
        </div>

        <div className="settings-toggle-stack">

          <label className="settings-toggle-row">
            <input
              type="checkbox"
              name="require_vendor_qualification"
              checked={form.require_vendor_qualification}
              onChange={change}
            />

            <span className="settings-toggle-text">
              <strong>Require vendor qualification</strong>
              <small>
                Vendors must pass qualification before awarding.
              </small>
            </span>
          </label>

          <label className="settings-toggle-row">
            <input
              type="checkbox"
              name="require_vendor_compliance"
              checked={form.require_vendor_compliance}
              onChange={change}
            />

            <span className="settings-toggle-text">
              <strong>Require compliance documents</strong>
              <small>
                Tax clearance and other compliance documents must
                be on file.
              </small>
            </span>
          </label>

          <label className="settings-toggle-row">
            <input
              type="checkbox"
              name="allow_restricted_vendor"
              checked={form.allow_restricted_vendor}
              onChange={change}
            />

            <span className="settings-toggle-text">
              <strong>Allow restricted vendors</strong>
              <small>
                Vendors on the restricted list can still be
                selected (not recommended).
              </small>
            </span>
          </label>

        </div>

      </section>


      <section className="settings-card">

        <div className="settings-card-header">
          <div>
            <h3>Purchase orders</h3>

            <p>
              Controls whether approved awards must go through a
              purchase order.
            </p>
          </div>
        </div>

        <div className="settings-toggle-stack">

          <label className="settings-toggle-row">
            <input
              type="checkbox"
              name="po_required"
              checked={form.po_required}
              onChange={change}
            />

            <span className="settings-toggle-text">
              <strong>Purchase order required</strong>
              <small>
                Awards must be converted to a purchase order
                before goods or services are received.
              </small>
            </span>
          </label>

          <label className="settings-toggle-row">
            <input
              type="checkbox"
              name="allow_po_bypass"
              checked={form.allow_po_bypass}
              onChange={change}
            />

            <span className="settings-toggle-text">
              <strong>Allow PO bypass</strong>
              <small>
                Permitted users may skip the purchase order step.
              </small>
            </span>
          </label>

          {form.allow_po_bypass&&(
            <label className="settings-toggle-row settings-toggle-nested">
              <input
                type="checkbox"
                name="require_po_bypass_reason"
                checked={form.require_po_bypass_reason}
                onChange={change}
              />

              <span className="settings-toggle-text">
                <strong>Require bypass reason</strong>
                <small>
                  Skipping the PO step requires a recorded reason.
                </small>
              </span>
            </label>
          )}

        </div>

      </section>


      <section className="settings-card">

        <div className="settings-card-header">
          <div>
            <h3>Email notifications</h3>

            <p>
              Outbound email used for RFQs, purchase orders and
              vendor communications.
            </p>
          </div>
        </div>

        <div className="settings-toggle-stack">

          <label className="settings-toggle-row">
            <input
              type="checkbox"
              name="procurement_email_enabled"
              checked={form.procurement_email_enabled}
              onChange={change}
            />

            <span className="settings-toggle-text">
              <strong>Enable procurement email</strong>
              <small>
                Send RFQ and purchase order notifications to
                vendors from this company.
              </small>
            </span>
          </label>

        </div>

        <div className="settings-form-grid">

          <label className="settings-field">
            <span>Sender name</span>
            <input
              name="sender_name"
              value={form.sender_name}
              onChange={change}
              placeholder="ABC Consulting Procurement"
            />
          </label>

          <label className="settings-field">
            <span>Sender email</span>
            <input
              type="email"
              name="sender_email"
              value={form.sender_email}
              onChange={change}
              placeholder="procurement@company.com"
            />
          </label>

          <label className="settings-field settings-field-full">
            <span>Reply-to email</span>
            <input
              type="email"
              name="reply_to_email"
              value={form.reply_to_email}
              onChange={change}
              placeholder="accounts@company.com"
            />
          </label>

        </div>

        <div className="settings-subcard">

          <h4>SMTP server</h4>

          <div className="settings-form-grid">

            <label className="settings-field settings-field-full">
              <span>SMTP host</span>
              <input
                name="smtp_host"
                value={form.smtp_host}
                onChange={change}
                placeholder="mail.company.com"
              />
            </label>

            <label className="settings-field">
              <span>Port</span>
              <input
                type="number"
                min="1"
                max="65535"
                name="smtp_port"
                value={form.smtp_port}
                onChange={change}
              />
            </label>

            <label className="settings-field">
              <span>Connection security</span>
              <select
                name="smtp_security"
                value={form.smtp_security}
                onChange={change}
              >
                {SECURITY_OPTIONS.map(opt=>(
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </label>

            <label className="settings-field">
              <span>Username</span>
              <input
                name="smtp_username"
                value={form.smtp_username}
                onChange={change}
                autoComplete="off"
              />
            </label>

            <label className="settings-field">
              <span>
                Password{" "}
                <span
                  className={`settings-chip ${
                    passwordConfigured?"chip-on":"chip-pending"
                  }`}
                >
                  {passwordConfigured
                    ?"Configured"
                    :"Not configured"}
                </span>
              </span>
              <input
                type="password"
                name="smtp_password"
                value={form.smtp_password}
                onChange={change}
                placeholder={
                  passwordConfigured
                    ?"Leave blank to keep current password"
                    :"SMTP password"
                }
                autoComplete="new-password"
              />
            </label>

            <label className="settings-field">
              <span>Timeout (seconds)</span>
              <input
                type="number"
                min="5"
                max="120"
                name="smtp_timeout_seconds"
                value={form.smtp_timeout_seconds}
                onChange={change}
              />
            </label>

          </div>

        </div>

        <div className="settings-subcard">

          <h4>RFQ email template</h4>

          <div className="settings-form-grid">

            <label className="settings-field settings-field-full">
              <span>Subject template</span>
              <input
                name="rfq_subject_template"
                value={form.rfq_subject_template}
                onChange={change}
                placeholder="Request for quotation: {event_name}"
              />
            </label>

            <label className="settings-field settings-field-full">
              <span>Body template</span>
              <textarea
                name="rfq_body_template"
                value={form.rfq_body_template}
                onChange={change}
                rows={5}
                placeholder="Dear vendor, please submit your quotation by {due_date}…"
              />
            </label>

          </div>

        </div>

        <div className="settings-subcard">

          <h4>Send test email</h4>

          <div className="settings-test-row">
            <input
              type="email"
              value={testRecipient}
              onChange={e=>setTestRecipient(e.target.value)}
              placeholder="you@company.com"
            />

            <button
              type="button"
              className="settings-btn settings-btn-secondary"
              onClick={sendTestEmail}
              disabled={testing}
            >
              {testing?"Sending…":"Send test"}
            </button>
          </div>

          <p className="inline-help">
            Uses the saved SMTP configuration above. Save your
            changes first if you have just edited them.
          </p>

        </div>

      </section>


      <div className="settings-actions">

        <button
          type="button"
          className="settings-btn settings-btn-secondary"
          onClick={loadSettings}
          disabled={saving}
        >
          Reset changes
        </button>

        <button
          type="button"
          className="settings-btn settings-btn-primary"
          onClick={save}
          disabled={saving}
        >
          {saving?"Saving…":"Save procurement settings"}
        </button>

      </div>

    </div>
  );
}
