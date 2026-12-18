import {useEffect,useState} from "react";
import {getCompanyId,getToken} from "../../api/api";

/**
 * Budget Controls settings.
 *
 * Backed by:
 *   GET    /api/companies/{id}/ops/budget-rules          (budget.view)
 *   POST   /api/companies/{id}/ops/budget-rules          (budget.rules.manage)
 *   PATCH  /api/companies/{id}/ops/budget-rules/{ruleId} (budget.rules.manage)  <- new
 *   DELETE /api/companies/{id}/ops/budget-rules/{ruleId} (budget.rules.manage)  <- new
 *
 * Dropdown data comes from GET /ops/setup (departments, branches,
 * request_types) — the same endpoint the setup wizard uses.
 *
 * control_mode CHECK: ('none','warn','block','escalate')
 * budget_basis  CHECK: ('month','ytd','full_period')
 */

const CONTROL_MODES=[
  {value:"none",label:"None — record only"},
  {value:"warn",label:"Warn — allow with warning"},
  {value:"block",label:"Block — stop submission"},
  {value:"escalate",label:"Escalate — route for override"},
];

const BUDGET_BASES=[
  {value:"month",label:"Monthly budget"},
  {value:"ytd",label:"Year to date"},
  {value:"full_period",label:"Full period"},
];

const emptyRule={
  name:"",
  request_type_id:"",
  department_id:"",
  branch_id:"",
  account_code:"",
  require_budget_check:true,
  control_mode:"warn",
  budget_basis:"ytd",
  tolerance_amount:"",
  tolerance_percent:"",
  require_finance_review:false,
  finance_role_code:"FINANCE_REVIEWER",
  priority:100,
  is_active:true,
};

export default function BudgetControlsSettings(){
  const companyId=getCompanyId();
  const token=getToken();
  const apiBase=import.meta.env.VITE_API_BASE_URL || "";

  const [rules,setRules]=useState([]);
  const [requestTypes,setRequestTypes]=useState([]);
  const [departments,setDepartments]=useState([]);
  const [branches,setBranches]=useState([]);

  const [loading,setLoading]=useState(true);
  const [saving,setSaving]=useState(false);
  const [message,setMessage]=useState("");
  const [error,setError]=useState("");

  const [editor,setEditor]=useState(null); // null | {mode:"add"|"edit", id, form}

  function headers(){
    return {
      "Content-Type":"application/json",
      Authorization:`Bearer ${token}`,
    };
  }

  useEffect(()=>{
    loadRules();
  },[]);

  async function loadRules(){
    setLoading(true);
    setError("");
    setMessage("");

    try{
      const [rulesRes,setupRes]=await Promise.all([
        fetch(
          `${apiBase}/api/companies/${companyId}/ops/budget-rules`,
          {headers:headers()}
        ),
        fetch(
          `${apiBase}/api/companies/${companyId}/ops/setup`,
          {headers:headers()}
        ),
      ]);

      const rulesData=await rulesRes.json();

      if(rulesRes.ok){
        setRules(rulesData.rows || []);
      }else{
        throw new Error(
          rulesData.error || "Unable to load budget rules."
        );
      }

      if(setupRes.ok){
        const setup=await setupRes.json();
        setRequestTypes(setup.request_types || []);
        setDepartments(setup.departments || []);
        setBranches(setup.branches || []);
      }

    }catch(e){
      setError(e.message);
    }finally{
      setLoading(false);
    }
  }

  function openAdd(){
    setEditor({mode:"add",id:null,form:{...emptyRule}});
    setMessage("");
    setError("");
  }

  function openEdit(rule){
    setEditor({
      mode:"edit",
      id:rule.id,
      form:{
        name:rule.name || "",
        request_type_id:rule.request_type_id || "",
        department_id:rule.department_id || "",
        branch_id:rule.branch_id || "",
        account_code:rule.account_code || "",
        require_budget_check:rule.require_budget_check!==false,
        control_mode:rule.control_mode || "warn",
        budget_basis:rule.budget_basis || "ytd",
        tolerance_amount:rule.tolerance_amount ?? "",
        tolerance_percent:rule.tolerance_percent ?? "",
        require_finance_review:!!rule.require_finance_review,
        finance_role_code:rule.finance_role_code || "FINANCE_REVIEWER",
        priority:rule.priority ?? 100,
        is_active:rule.is_active!==false,
      },
    });
    setMessage("");
    setError("");
  }

  function closeEditor(){
    setEditor(null);
  }

  function changeForm(e){
    const {name,type,value,checked}=e.target;

    setEditor(prev=>({
      ...prev,
      form:{
        ...prev.form,
        [name]:type==="checkbox"?checked:value,
      },
    }));
  }

  function buildPayload(form){
    return {
      name:form.name,
      request_type_id:form.request_type_id || null,
      department_id:form.department_id || null,
      branch_id:form.branch_id || null,
      account_code:form.account_code,
      require_budget_check:!!form.require_budget_check,
      control_mode:form.control_mode,
      budget_basis:form.budget_basis,
      tolerance_amount:Number(form.tolerance_amount || 0),
      tolerance_percent:Number(form.tolerance_percent || 0),
      require_finance_review:!!form.require_finance_review,
      finance_role_code:form.finance_role_code || "FINANCE_REVIEWER",
      priority:Number(form.priority || 100),
      ...(editor.mode==="edit"
        ?{is_active:!!form.is_active}
        :{}),
    };
  }

  async function saveRule(){
    if(!editor) return;

    const name=(editor.form.name || "").trim();
    if(!name){
      setError("Rule name is required.");
      return;
    }

    setSaving(true);
    setError("");
    setMessage("");

    try{
      const url=
        editor.mode==="add"
          ?`${apiBase}/api/companies/${companyId}/ops/budget-rules`
          :`${apiBase}/api/companies/${companyId}/ops/budget-rules/${editor.id}`;

      const res=await fetch(url,{
        method:editor.mode==="add"?"POST":"PATCH",
        headers:headers(),
        body:JSON.stringify(buildPayload(editor.form)),
      });

      const data=await res.json();

      if(!res.ok){
        throw new Error(
          data.error || "Unable to save the budget rule."
        );
      }

      setMessage(
        editor.mode==="add"
          ?"Budget rule created."
          :"Budget rule updated."
      );
      setEditor(null);
      await loadRules();

    }catch(e){
      setError(e.message);
    }finally{
      setSaving(false);
    }
  }

  async function toggleRule(rule){
    setSaving(true);
    setError("");
    setMessage("");

    try{
      const res=await fetch(
        `${apiBase}/api/companies/${companyId}/ops/budget-rules/${rule.id}`,
        {
          method:"PATCH",
          headers:headers(),
          body:JSON.stringify({is_active:!(rule.is_active!==false)}),
        }
      );

      const data=await res.json();

      if(!res.ok){
        throw new Error(
          data.error || "Unable to update the budget rule."
        );
      }

      setMessage(
        rule.is_active!==false
          ?`Rule "${rule.name}" disabled.`
          :`Rule "${rule.name}" enabled.`
      );
      await loadRules();

    }catch(e){
      setError(e.message);
    }finally{
      setSaving(false);
    }
  }

  async function deleteRule(rule){
    if(
      !window.confirm(
        `Delete budget rule "${rule.name}"? This cannot be undone.`
      )
    ){
      return;
    }

    setSaving(true);
    setError("");
    setMessage("");

    try{
      const res=await fetch(
        `${apiBase}/api/companies/${companyId}/ops/budget-rules/${rule.id}`,
        {
          method:"DELETE",
          headers:headers(),
        }
      );

      const data=await res.json().catch(()=>({}));

      if(!res.ok){
        throw new Error(
          data.error || "Unable to delete the budget rule."
        );
      }

      setMessage(`Rule "${rule.name}" deleted.`);
      await loadRules();

    }catch(e){
      setError(e.message);
    }finally{
      setSaving(false);
    }
  }

  function describeScope(rule){
    const parts=[];
    if(rule.request_type_name) parts.push(rule.request_type_name);
    if(rule.department_name) parts.push(`Dept: ${rule.department_name}`);
    if(rule.branch_name) parts.push(`Branch: ${rule.branch_name}`);
    if(rule.account_code) parts.push(`GL: ${rule.account_code}`);
    return parts.length?parts.join(" · "):"All requests";
  }

  if(loading){
    return (
      <div className="settings-card settings-loading">
        Loading budget controls…
      </div>
    );
  }

  const form=editor?.form;

  return (
    <div className="ops-settings">


      {error&&(
        <div className="settings-alert settings-alert-error">
          <strong>Budget controls error</strong>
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
            <h3>Budget control rules</h3>

            <p>
              Rules decide how requests are checked against the
              budget: which requests are validated, which basis is
              used and whether overruns warn, block or escalate.
              Rules are applied in priority order.
            </p>
          </div>

          {!editor&&(
            <button
              type="button"
              className="settings-btn settings-btn-primary"
              onClick={openAdd}
            >
              New rule
            </button>
          )}
        </div>

        {rules.length===0?(
          <div className="settings-empty">
            <strong>No budget rules configured.</strong>
            <span>
              Requests will only be budget-checked when at least one
              rule applies. Create your first rule to enable budget
              control.
            </span>
          </div>
        ):(
          <div className="settings-table-wrap">
            <table className="settings-table">
              <thead>
                <tr>
                  <th>Rule</th>
                  <th>Applies to</th>
                  <th>Control</th>
                  <th>Basis</th>
                  <th>Tolerance</th>
                  <th>Priority</th>
                  <th>Status</th>
                  <th></th>
                </tr>
              </thead>

              <tbody>
                {rules.map(rule=>(
                  <tr
                    key={rule.id}
                    className={rule.is_active===false?"row-muted":""}
                  >
                    <td>
                      <strong>{rule.name}</strong>
                      {rule.require_finance_review&&(
                        <small className="settings-table-sub">
                          Finance review required
                        </small>
                      )}
                    </td>

                    <td>{describeScope(rule)}</td>

                    <td>
                      <span
                        className={`settings-chip chip-mode-${rule.control_mode}`}
                      >
                        {rule.control_mode}
                      </span>
                    </td>

                    <td>{rule.budget_basis}</td>

                    <td>
                      {(Number(rule.tolerance_amount) || 0) > 0
                        ?`Amount ${Number(rule.tolerance_amount).toLocaleString()}`
                        :null}
                      {(Number(rule.tolerance_percent) || 0) > 0
                        ?`${Number(rule.tolerance_percent)}%`
                        :null}
                      {(Number(rule.tolerance_amount) || 0) <= 0 &&
                       (Number(rule.tolerance_percent) || 0) <= 0
                        ?"—"
                        :""}
                    </td>

                    <td>{rule.priority}</td>

                    <td>
                      <span
                        className={`settings-chip ${
                          rule.is_active!==false?"chip-on":"chip-off"
                        }`}
                      >
                        {rule.is_active!==false?"Active":"Disabled"}
                      </span>
                    </td>

                    <td className="settings-table-actions">
                      <button
                        type="button"
                        onClick={()=>openEdit(rule)}
                        disabled={saving}
                      >
                        Edit
                      </button>

                      <button
                        type="button"
                        onClick={()=>toggleRule(rule)}
                        disabled={saving}
                      >
                        {rule.is_active!==false?"Disable":"Enable"}
                      </button>

                      <button
                        type="button"
                        className="danger"
                        onClick={()=>deleteRule(rule)}
                        disabled={saving}
                      >
                        Delete
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

      </section>


      {editor&&form&&(
        <section className="settings-card settings-editor">

          <div className="settings-card-header">
            <div>
              <h3>
                {editor.mode==="add"
                  ?"New budget rule"
                  :"Edit budget rule"}
              </h3>

              <p>
                Scope fields are optional — a rule with no scope
                applies to every request.
              </p>
            </div>
          </div>

          <div className="settings-form-grid">

            <label className="settings-field settings-field-full">
              <span>Rule name *</span>
              <input
                name="name"
                value={form.name}
                onChange={changeForm}
                placeholder="e.g. Capex requires budget check"
              />
            </label>

            <label className="settings-field">
              <span>Request type</span>
              <select
                name="request_type_id"
                value={form.request_type_id}
                onChange={changeForm}
              >
                <option value="">All request types</option>
                {requestTypes.map(rt=>(
                  <option key={rt.id} value={rt.id}>
                    {rt.name}
                  </option>
                ))}
              </select>
            </label>

            <label className="settings-field">
              <span>GL account code</span>
              <input
                name="account_code"
                value={form.account_code}
                onChange={changeForm}
                placeholder="e.g. 5100"
              />
            </label>

            <label className="settings-field">
              <span>Department</span>
              <select
                name="department_id"
                value={form.department_id}
                onChange={changeForm}
              >
                <option value="">All departments</option>
                {departments.map(d=>(
                  <option key={d.id} value={d.id}>
                    {d.name}
                  </option>
                ))}
              </select>
            </label>

            <label className="settings-field">
              <span>Branch</span>
              <select
                name="branch_id"
                value={form.branch_id}
                onChange={changeForm}
              >
                <option value="">All branches</option>
                {branches.map(b=>(
                  <option key={b.id} value={b.id}>
                    {b.name}
                  </option>
                ))}
              </select>
            </label>

            <label className="settings-field">
              <span>Control mode</span>
              <select
                name="control_mode"
                value={form.control_mode}
                onChange={changeForm}
              >
                {CONTROL_MODES.map(m=>(
                  <option key={m.value} value={m.value}>
                    {m.label}
                  </option>
                ))}
              </select>
            </label>

            <label className="settings-field">
              <span>Budget basis</span>
              <select
                name="budget_basis"
                value={form.budget_basis}
                onChange={changeForm}
              >
                {BUDGET_BASES.map(b=>(
                  <option key={b.value} value={b.value}>
                    {b.label}
                  </option>
                ))}
              </select>
            </label>

            <label className="settings-field">
              <span>Tolerance amount</span>
              <input
                type="number"
                min="0"
                step="0.01"
                name="tolerance_amount"
                value={form.tolerance_amount}
                onChange={changeForm}
                placeholder="0.00"
              />
            </label>

            <label className="settings-field">
              <span>Tolerance percent</span>
              <input
                type="number"
                min="0"
                step="0.01"
                name="tolerance_percent"
                value={form.tolerance_percent}
                onChange={changeForm}
                placeholder="0.00"
              />
            </label>

            <label className="settings-field">
              <span>Priority</span>
              <input
                type="number"
                name="priority"
                value={form.priority}
                onChange={changeForm}
                placeholder="100"
              />
            </label>

            <label className="settings-field">
              <span>Finance review role</span>
              <input
                name="finance_role_code"
                value={form.finance_role_code}
                onChange={changeForm}
                placeholder="FINANCE_REVIEWER"
              />
            </label>

          </div>

          <div className="settings-toggle-stack">

            <label className="settings-toggle-row">
              <input
                type="checkbox"
                name="require_budget_check"
                checked={form.require_budget_check}
                onChange={changeForm}
              />

              <span className="settings-toggle-text">
                <strong>Require budget check</strong>
                <small>
                  Matching requests must pass a budget validation
                  before approval.
                </small>
              </span>
            </label>

            <label className="settings-toggle-row">
              <input
                type="checkbox"
                name="require_finance_review"
                checked={form.require_finance_review}
                onChange={changeForm}
              />

              <span className="settings-toggle-text">
                <strong>Require finance review</strong>
                <small>
                  Matching requests also need a finance reviewer
                  sign-off.
                </small>
              </span>
            </label>

            {editor.mode==="edit"&&(
              <label className="settings-toggle-row">
                <input
                  type="checkbox"
                  name="is_active"
                  checked={form.is_active}
                  onChange={changeForm}
                />

                <span className="settings-toggle-text">
                  <strong>Rule active</strong>
                  <small>
                    Inactive rules are kept but no longer applied.
                  </small>
                </span>
              </label>
            )}

          </div>

          <div className="settings-actions">

            <button
              type="button"
              className="settings-btn settings-btn-secondary"
              onClick={closeEditor}
              disabled={saving}
            >
              Cancel
            </button>

            <button
              type="button"
              className="settings-btn settings-btn-primary"
              onClick={saveRule}
              disabled={saving}
            >
              {saving
                ?"Saving…"
                :editor.mode==="add"
                  ?"Create rule"
                  :"Save rule"}
            </button>

          </div>

        </section>
      )}


      <p className="inline-help">
        Budget checks run when requests are submitted or approved.
        Available balance is evaluated per rule using the selected
        basis (monthly, year to date or full period) and tolerance
        settings.
      </p>

    </div>
  );
}
