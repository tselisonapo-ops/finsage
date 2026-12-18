import {useEffect,useState} from "react";
import {getCompanyId,getToken} from "../../api/api";

/**
 * General Operations settings.
 *
 * Backed by:
 *   GET   /api/companies/{id}/ops/settings   (permission: setup.view)
 *   PATCH /api/companies/{id}/ops/settings   (permission: setup.manage)
 *
 * Updatable fields (db_service.update_ops_settings allow-list):
 *   ops_enabled, governance_mode, allow_owner_override,
 *   require_override_reason (+ read-only setup status display).
 */

const GOVERNANCE_MODES=[
  {
    value:"flexible",
    title:"Flexible",
    description:
      "Light-touch controls. Requests move quickly with minimal "+
      "enforced approvals — suitable for small teams.",
  },
  {
    value:"structured",
    title:"Structured",
    description:
      "Balanced default. Approval steps, budget validation and "+
      "finance review follow the configured workflow.",
  },
  {
    value:"controlled",
    title:"Controlled",
    description:
      "Strict mode. Self-approval is blocked, approvals are "+
      "invalidated when requests change, and finance review is enforced.",
  },
];

const emptyForm={
  ops_enabled:true,
  governance_mode:"structured",
  allow_owner_override:false,
  require_override_reason:false,
};

export default function OperationsSettings(){
  const companyId=getCompanyId();
  const token=getToken();
  const apiBase=import.meta.env.VITE_API_BASE_URL || "";

  const [form,setForm]=useState(emptyForm);
  const [status,setStatus]=useState({
    setup_completed:false,
    setup_step:0,
    updated_at:null,
  });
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
        `${apiBase}/api/companies/${companyId}/ops/settings`,
        {headers:headers()}
      );

      const data=await res.json();

      if(!res.ok){
        throw new Error(
          data.error || "Unable to load operations settings."
        );
      }

      setForm({
        ops_enabled:data.ops_enabled!==false,
        governance_mode:data.governance_mode || "structured",
        allow_owner_override:!!data.allow_owner_override,
        require_override_reason:!!data.require_override_reason,
      });
      setStatus({
        setup_completed:!!data.setup_completed,
        setup_step:Number(data.setup_step || 0),
        updated_at:data.updated_at || null,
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
      const res=await fetch(
        `${apiBase}/api/companies/${companyId}/ops/settings`,
        {
          method:"PATCH",
          headers:headers(),
          body:JSON.stringify({
            ops_enabled:form.ops_enabled,
            governance_mode:form.governance_mode,
            allow_owner_override:form.allow_owner_override,
            require_override_reason:form.require_override_reason,
          }),
        }
      );

      const data=await res.json();

      if(!res.ok){
        throw new Error(
          data.error || "Unable to update operations settings."
        );
      }

      setStatus(prev=>({
        ...prev,
        updated_at:data.updated_at || prev.updated_at,
      }));
      setMessage("Operations settings updated successfully.");

    }catch(e){
      setError(e.message);
    }finally{
      setSaving(false);
    }
  }

  if(loading){
    return (
      <div className="settings-card settings-loading">
        Loading operations settings…
      </div>
    );
  }

  return (
    <div className="ops-settings">

      {error&&(
        <div className="settings-alert settings-alert-error">
          <strong>Operations settings error</strong>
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
            <h3>Operations module</h3>

            <p>
              Controls whether FinSage Nexus operations are active
              for this company.
            </p>
          </div>
        </div>

        <label className="settings-toggle-row">
          <input
            type="checkbox"
            name="ops_enabled"
            checked={form.ops_enabled}
            onChange={change}
          />

          <span className="settings-toggle-text">
            <strong>Enable operations module</strong>
            <small>
              Requests, approvals, procurement, inventory and HR
              features require this to be on.
            </small>
          </span>

          <span
            className={`settings-chip ${
              form.ops_enabled?"chip-on":"chip-off"
            }`}
          >
            {form.ops_enabled?"Active":"Disabled"}
          </span>
        </label>

      </section>


      <section className="settings-card">

        <div className="settings-card-header">
          <div>
            <h3>Governance mode</h3>

            <p>
              Sets the default control strength for operational
              requests. Fine-grained approval steps are configured
              under Workflows &amp; Approvals.
            </p>
          </div>
        </div>

        <div className="settings-mode-grid">

          {GOVERNANCE_MODES.map(mode=>(
            <label
              key={mode.value}
              className={`settings-mode-card ${
                form.governance_mode===mode.value?"selected":""
              }`}
            >
              <input
                type="radio"
                name="governance_mode"
                value={mode.value}
                checked={form.governance_mode===mode.value}
                onChange={change}
              />

              <strong>{mode.title}</strong>
              <small>{mode.description}</small>
            </label>
          ))}

        </div>

        <div className="settings-toggle-stack">

          <label className="settings-toggle-row">
            <input
              type="checkbox"
              name="allow_owner_override"
              checked={form.allow_owner_override}
              onChange={change}
            />

            <span className="settings-toggle-text">
              <strong>Allow owner override</strong>
              <small>
                Company owner can bypass governance controls when
                needed.
              </small>
            </span>
          </label>

          <label className="settings-toggle-row">
            <input
              type="checkbox"
              name="require_override_reason"
              checked={form.require_override_reason}
              onChange={change}
            />

            <span className="settings-toggle-text">
              <strong>Require override reason</strong>
              <small>
                Overrides must include a written reason for the
                audit trail.
              </small>
            </span>
          </label>

        </div>

      </section>


      <section className="settings-card">

        <div className="settings-card-header">
          <div>
            <h3>Setup status</h3>

            <p>
              Read-only progress of the FinSage Nexus organisation
              setup wizard.
            </p>
          </div>
        </div>

        <div className="settings-status-grid">

          <div className="settings-status-item">
            <span>Setup wizard</span>

            <span
              className={`settings-chip ${
                status.setup_completed?"chip-on":"chip-pending"
              }`}
            >
              {status.setup_completed?"Completed":"In progress"}
            </span>
          </div>

          <div className="settings-status-item">
            <span>Current step</span>
            <strong>Step {status.setup_step || 0}</strong>
          </div>

          <div className="settings-status-item">
            <span>Last updated</span>
            <strong>
              {status.updated_at
                ?new Date(status.updated_at).toLocaleString()
                :"—"}
            </strong>
          </div>

        </div>

        <p className="inline-help">
          Organisation setup is managed from
          <strong> Settings → Organisation Setup</strong>.
        </p>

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
          {saving?"Saving…":"Save operations settings"}
        </button>

      </div>

    </div>
  );
}
