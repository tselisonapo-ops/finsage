import { useEffect, useMemo, useState } from "react";
import {
  Search,
  TriangleAlert,
  Users,
  ChevronRight,
  UserPlus,
  Pencil,
  Archive,
  ArchiveRestore,
  WalletCards,
  CheckCircle2,
} from "lucide-react";
import { useNavigate } from "react-router-dom";

import { getCompanyId, opsApi, hrApi, hasPermission } from "../api/api";
import Shell from "../components/Shell";

// Form fields mirror the payroll_employees table exactly: first_name,
// last_name and start_date are NOT NULL (the backend enforces this and
// generates employee_no); everything else is optional.
const EMPTY_EMPLOYEE_FORM = {
  first_name: "",
  last_name: "",
  email: "",
  phone: "",
  id_number: "",
  passport_number: "",
  tax_number: "",
  department_id: "",
  position_id: "",
  start_date: "",
  employment_status: "active",
};

const EMPTY_PAY_SETUP = {
  pay_basis: "monthly",
  effective_from: "",
  fixed_basic_amount: "",
  rate: "",
  tax_treatment: "standard",
};

const EMPTY_TAX_PROFILE = {
  tax_number: "",
  effective_from: "",
  residency_status: "resident",
  date_of_birth: "",
  medical_scheme_members: "0",
};

const EMPTY_BANK_ACCOUNT = {
  bank_name: "",
  account_name: "",
  account_number: "",
  branch_code: "",
  account_type: "",
};

// Date inputs need YYYY-MM-DD regardless of how the API serialises
// DATE columns.
function toInputDate(value) {
  if (!value) return "";
  const s = String(value);
  if (/^\d{4}-\d{2}-\d{2}/.test(s)) return s.slice(0, 10);
  const d = new Date(s);
  return isNaN(d) ? "" : d.toISOString().slice(0, 10);
}

export default function HRDirectoryPage() {
  const companyId = getCompanyId();
  const navigate = useNavigate();

  const [session, setSession] = useState(null);
  const [employees, setEmployees] = useState([]);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [selected, setSelected] = useState(null);

  // Duty split: HR Office maintains employee records, the Payroll
  // Administrator maintains employee pay setup.
  const canManageEmployees = hasPermission(session, "hr.employees.manage");
  const canManagePayroll = hasPermission(session, "payroll.setup.manage");

  // Setup options (departments / positions / statuses)
  const [options, setOptions] = useState(null);

  // Add / edit employee drawer
  const [formMode, setFormMode] = useState(null); // null | "add" | "edit"
  const [editing, setEditing] = useState(null);
  const [form, setForm] = useState(EMPTY_EMPLOYEE_FORM);
  const [formError, setFormError] = useState("");
  const [saving, setSaving] = useState(false);

  // Payroll setup forms (inside the employee detail drawer)
  const [paySetup, setPaySetup] = useState(EMPTY_PAY_SETUP);
  const [taxProfile, setTaxProfile] = useState(EMPTY_TAX_PROFILE);
  const [bankAccount, setBankAccount] = useState(EMPTY_BANK_ACCOUNT);
  const [payrollMsg, setPayrollMsg] = useState("");
  const [payrollError, setPayrollError] = useState("");
  const [payrollSaving, setPayrollSaving] = useState("");

  async function load() {
    setLoading(true);
    setError("");
    try {
      const ctx = await opsApi.session(companyId);
      setSession(ctx);

      const data = await hrApi.listEmployees(companyId, {
        q: search || undefined,
        status: statusFilter || undefined,
        limit: 200,
      });
      setEmployees(data?.employees || []);
    } catch (err) {
      setError(err.message || "Could not load employees.");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    load();
    // eslint-disable-next-line
  }, [search, statusFilter]);

  async function loadSetupOptions() {
    try {
      const data = await hrApi.setupOptions(companyId);
      setOptions(data);
    } catch (err) {
      // Non-blocking: the form can still be used with free text ids.
      setOptions(null);
    }
  }

  async function selectEmployee(empId) {
    setError("");
    try {
      const data = await hrApi.getEmployee(companyId, empId);
      const emp = data?.employee || {};

      // Prefill the Payroll Administrator forms from what already
      // exists on the employee (latest contract / tax profile /
      // primary bank account). Effective dates stay empty: the
      // payroll administrator chooses when the setup applies from.
      const contract = (emp.contracts || [])[0];
      setPaySetup(prev => ({
        ...prev,
        pay_basis: contract?.salary_type || prev.pay_basis,
        fixed_basic_amount:
          contract?.basic_salary != null ? String(contract.basic_salary) : prev.fixed_basic_amount,
      }));

      const tax = (emp.tax_profiles || [])[0];
      setTaxProfile(prev => ({
        ...prev,
        tax_number: tax?.tax_number || emp.tax_number || prev.tax_number,
        residency_status: tax?.residency_status || prev.residency_status,
        date_of_birth: toInputDate(tax?.date_of_birth) || prev.date_of_birth,
        medical_scheme_members:
          tax?.medical_scheme_members != null
            ? String(tax.medical_scheme_members)
            : prev.medical_scheme_members,
      }));

      const bank =
        (emp.bank_accounts || []).find(b => b.is_primary) ||
        (emp.bank_accounts || [])[0];
      if (bank) {
        setBankAccount(prev => ({
          ...prev,
          bank_name: bank.bank_name || "",
          account_name: bank.account_name || "",
          account_number: bank.account_number || "",
          branch_code: bank.branch_code || "",
          account_type: bank.account_type || "",
        }));
      }

      setSelected(data);
      setPayrollMsg("");
      setPayrollError("");
      setPayrollSaving("");
    } catch (err) {
      setError(err.message || "Could not load employee.");
    }
  }

  async function openEdit(empId) {
    setFormError("");
    try {
      const data = await hrApi.getEmployee(companyId, empId);
      const emp = data?.employee;
      if (!emp) throw new Error("Employee not found.");

      setEditing(emp);
      setForm({
        first_name: emp.first_name || "",
        last_name: emp.last_name || "",
        email: emp.email || "",
        phone: emp.phone || "",
        id_number: emp.id_number || "",
        passport_number: emp.passport_number || "",
        tax_number: emp.tax_number || "",
        department_id: emp.department_id ? String(emp.department_id) : "",
        position_id: emp.position_id ? String(emp.position_id) : "",
        start_date: toInputDate(emp.start_date),
        employment_status: emp.employment_status || "active",
      });
      setFormMode("edit");
      loadSetupOptions();
    } catch (err) {
      setError(err.message || "Could not load employee for editing.");
    }
  }

  function openAdd() {
    setEditing(null);
    setForm(EMPTY_EMPLOYEE_FORM);
    setFormError("");
    setFormMode("add");
    loadSetupOptions();
  }

  function closeForm() {
    setFormMode(null);
    setEditing(null);
    setForm(EMPTY_EMPLOYEE_FORM);
    setFormError("");
  }

  async function saveEmployee(e) {
    e && e.preventDefault && e.preventDefault();
    if (saving) return;

    if (!form.first_name.trim() || !form.last_name.trim() || !form.start_date) {
      setFormError(
        "First name, last name and start date are required by the employee table."
      );
      return;
    }

    setSaving(true);
    setFormError("");

    const payload = {
      first_name: form.first_name.trim(),
      last_name: form.last_name.trim(),
      email: form.email.trim() || null,
      phone: form.phone.trim() || null,
      id_number: form.id_number.trim() || null,
      passport_number: form.passport_number.trim() || null,
      tax_number: form.tax_number.trim() || null,
      department_id: form.department_id ? Number(form.department_id) : null,
      position_id: form.position_id ? Number(form.position_id) : null,
      start_date: form.start_date,
      employment_status: form.employment_status,
    };

    try {
      if (formMode === "add") {
        await hrApi.createEmployee(companyId, payload);
      } else if (formMode === "edit" && editing) {
        await hrApi.updateEmployee(companyId, editing.id, payload);
      }

      closeForm();
      await load();
    } catch (err) {
      setFormError(err.message || "Could not save the employee.");
    } finally {
      setSaving(false);
    }
  }

  async function toggleArchive(emp) {
    setError("");
    try {
      if (emp.is_archived) {
        await hrApi.restoreEmployee(companyId, emp.id);
      } else {
        await hrApi.archiveEmployee(companyId, emp.id);
      }
      if (selected?.employee?.id === emp.id) {
        setSelected(null);
      }
      await load();
    } catch (err) {
      setError(err.message || "Could not update the employee.");
    }
  }

  // ── Payroll Administrator: employee pay setup ────────────────────

  async function savePaySetupSection(section) {
    if (payrollSaving) return;
    setPayrollMsg("");
    setPayrollError("");
    setPayrollSaving(section);

    const empId = selected?.employee?.id;

    try {
      if (section === "pay") {
        await hrApi.savePaySetup(companyId, empId, {
          pay_basis: paySetup.pay_basis,
          effective_from: paySetup.effective_from,
          fixed_basic_amount: paySetup.fixed_basic_amount || null,
          rate: paySetup.rate || null,
          tax_treatment: paySetup.tax_treatment,
        });
        setPayrollMsg("Pay setup saved.");
      } else if (section === "tax") {
        await hrApi.saveTaxProfile(companyId, empId, {
          tax_number: taxProfile.tax_number.trim() || null,
          effective_from: taxProfile.effective_from,
          residency_status: taxProfile.residency_status,
          date_of_birth: taxProfile.date_of_birth || null,
          medical_scheme_members: taxProfile.medical_scheme_members || 0,
        });
        setPayrollMsg("Tax profile saved.");
      } else if (section === "bank") {
        await hrApi.saveBankAccount(companyId, empId, {
          bank_name: bankAccount.bank_name.trim(),
          account_name: bankAccount.account_name.trim(),
          account_number: bankAccount.account_number.trim(),
          branch_code: bankAccount.branch_code.trim() || null,
          account_type: bankAccount.account_type || null,
          is_primary: true,
        });
        setPayrollMsg("Bank account saved.");
      }
    } catch (err) {
      setPayrollError(err.message || "Could not save payroll setup.");
    } finally {
      setPayrollSaving("");
    }
  }

  const counts = useMemo(() => {
    const active = employees.filter(e => e.employment_status === "active").length;
    const onLeave = employees.filter(e => e.employment_status === "on_leave").length;
    const inactive = employees.filter(e => e.employment_status === "inactive").length;
    return { active, onLeave, inactive, total: employees.length };
  }, [employees]);

  const positionsForForm = useMemo(() => {
    if (!options) return [];
    if (!form.department_id) return options.positions || [];
    return (options.positions || []).filter(
      p => String(p.department_id || "") === String(form.department_id)
    );
  }, [options, form.department_id]);

  return (
    <Shell session={session} active="hr-directory">
      <div className="page-head">
        <div>
          <h1>Employees</h1>
          <p className="muted">
            {counts.total} total · {counts.active} active · {counts.onLeave} on leave
            {" "}· HR Office duty
          </p>
        </div>

        {canManageEmployees && (
          <button className="btn btn-primary" onClick={openAdd}>
            <UserPlus size={16} /> Add Employee
          </button>
        )}
      </div>

      {error && (
        <div className="alert alert-error">
          <TriangleAlert size={16} />
          <span>{error}</span>
        </div>
      )}

      <div className="hr-filter-row">
        <div className="search-input">
          <Search size={16} />
          <input
            type="text"
            placeholder="Search by name, employee no, ID number, email…"
            value={search}
            onChange={e => setSearch(e.target.value)}
          />
        </div>
        <select
          value={statusFilter}
          onChange={e => setStatusFilter(e.target.value)}
        >
          <option value="">All statuses</option>
          <option value="active">Active</option>
          <option value="on_leave">On leave</option>
          <option value="inactive">Inactive</option>
        </select>
      </div>

      <div className="hr-card">
        <div className="hr-card-body">
          {loading ? (
            <p className="muted">Loading employees…</p>
          ) : employees.length === 0 ? (
            <div className="empty-state">
              <Users size={32} />
              <p>No employees match your filters.</p>
            </div>
          ) : (
            <table className="hr-table">
              <thead>
                <tr>
                  <th>Employee</th>
                  <th>Employee No</th>
                  <th>Department</th>
                  <th>Position</th>
                  <th>Status</th>
                  <th>Start Date</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {employees.map(e => (
                  <tr key={e.id}>
                    <td>
                      <strong>{e.first_name} {e.last_name}</strong>
                      <div className="muted">{e.email}</div>
                    </td>
                    <td>{e.employee_no}</td>
                    <td>{e.department_name || "—"}</td>
                    <td>{e.position_title || "—"}</td>
                    <td>
                      <span className={`hr-chip chip-status-${(e.employment_status || "").toLowerCase()}`}>
                        {e.employment_status}
                      </span>
                    </td>
                    <td>{e.start_date || "—"}</td>
                    <td>
                      <div className="btn-row">
                        <button
                          className="btn btn-ghost hr-btn-sm"
                          onClick={() => selectEmployee(e.id)}
                        >
                          View <ChevronRight size={14} />
                        </button>

                        {canManageEmployees && (
                          <>
                            <button
                              className="btn btn-ghost hr-btn-sm"
                              onClick={() => openEdit(e.id)}
                              title="Edit employee record (HR Office)"
                            >
                              <Pencil size={14} /> Edit
                            </button>

                            <button
                              className="btn btn-ghost hr-btn-sm"
                              onClick={() => toggleArchive(e)}
                              title={
                                e.is_archived
                                  ? "Restore employee"
                                  : "Archive employee"
                              }
                            >
                              {e.is_archived ? (
                                <>
                                  <ArchiveRestore size={14} /> Restore
                                </>
                              ) : (
                                <>
                                  <Archive size={14} /> Archive
                                </>
                              )}
                            </button>
                          </>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>

      {/* ── Add / Edit employee (HR Office) ─────────────────────── */}
      {formMode && (
        <div className="drawer-backdrop" onClick={closeForm}>
          <div className="hr-drawer" onClick={e => e.stopPropagation()}>
            <div className="hr-drawer-head">
              <h3>
                {formMode === "add"
                  ? "Add Employee"
                  : `Edit — ${editing?.first_name} ${editing?.last_name}`}
              </h3>
              <button
                className="btn btn-ghost hr-btn-sm"
                onClick={closeForm}
              >
                Close
              </button>
            </div>
            <div className="hr-drawer-body">
              <p className="muted">
                Fields follow the employee table: first name, last name and
                start date are required; the employee number is generated
                automatically.
              </p>

              {formError && (
                <div className="alert alert-error">
                  <TriangleAlert size={16} />
                  <span>{formError}</span>
                </div>
              )}

              <form onSubmit={saveEmployee}>
                <div className="hr-form-row">
                  <div>
                    <label className="form-label">First Name *</label>
                    <input
                      type="text"
                      value={form.first_name}
                      onChange={e =>
                        setForm({ ...form, first_name: e.target.value })
                      }
                    />
                  </div>
                  <div>
                    <label className="form-label">Last Name *</label>
                    <input
                      type="text"
                      value={form.last_name}
                      onChange={e =>
                        setForm({ ...form, last_name: e.target.value })
                      }
                    />
                  </div>
                </div>

                <div className="hr-form-row">
                  <div>
                    <label className="form-label">Email</label>
                    <input
                      type="email"
                      value={form.email}
                      onChange={e => setForm({ ...form, email: e.target.value })}
                    />
                  </div>
                  <div>
                    <label className="form-label">Phone</label>
                    <input
                      type="text"
                      value={form.phone}
                      onChange={e => setForm({ ...form, phone: e.target.value })}
                    />
                  </div>
                </div>

                <div className="hr-form-row">
                  <div>
                    <label className="form-label">ID Number</label>
                    <input
                      type="text"
                      value={form.id_number}
                      onChange={e =>
                        setForm({ ...form, id_number: e.target.value })
                      }
                    />
                  </div>
                  <div>
                    <label className="form-label">Passport Number</label>
                    <input
                      type="text"
                      value={form.passport_number}
                      onChange={e =>
                        setForm({ ...form, passport_number: e.target.value })
                      }
                    />
                  </div>
                </div>

                <div className="hr-form-row">
                  <div>
                    <label className="form-label">Tax Number</label>
                    <input
                      type="text"
                      value={form.tax_number}
                      onChange={e =>
                        setForm({ ...form, tax_number: e.target.value })
                      }
                    />
                  </div>
                  <div>
                    <label className="form-label">Start Date *</label>
                    <input
                      type="date"
                      value={form.start_date}
                      onChange={e =>
                        setForm({ ...form, start_date: e.target.value })
                      }
                    />
                  </div>
                </div>

                <div className="hr-form-row">
                  <div>
                    <label className="form-label">Department</label>
                    <select
                      value={form.department_id}
                      onChange={e =>
                        setForm({
                          ...form,
                          department_id: e.target.value,
                          position_id: "",
                        })
                      }
                    >
                      <option value="">No department</option>
                      {(options?.departments || []).map(d => (
                        <option key={d.id} value={d.id}>
                          {d.name}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label className="form-label">Position</label>
                    <select
                      value={form.position_id}
                      onChange={e =>
                        setForm({ ...form, position_id: e.target.value })
                      }
                    >
                      <option value="">No position</option>
                      {positionsForForm.map(p => (
                        <option key={p.id} value={p.id}>
                          {p.title}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>

                <label className="form-label">Employment Status</label>
                <select
                  value={form.employment_status}
                  onChange={e =>
                    setForm({ ...form, employment_status: e.target.value })
                  }
                >
                  {(options?.employment_statuses || [
                    "active",
                    "inactive",
                    "terminated",
                    "suspended",
                  ]).map(s => (
                    <option key={s} value={s}>
                      {s.replaceAll("_", " ")}
                    </option>
                  ))}
                </select>

                <button
                  type="submit"
                  className="btn btn-primary"
                  disabled={saving}
                >
                  {saving
                    ? "Saving…"
                    : formMode === "add"
                      ? "Add Employee"
                      : "Save Changes"}
                </button>
              </form>
            </div>
          </div>
        </div>
      )}

      {/* ── Employee detail (with Payroll Administrator section) ── */}
      {selected && (
        <div className="drawer-backdrop" onClick={() => setSelected(null)}>
          <div className="hr-drawer" onClick={e => e.stopPropagation()}>
            <div className="hr-drawer-head">
              <h3>
                {selected.employee?.first_name} {selected.employee?.last_name}
              </h3>
              <button
                className="btn btn-ghost hr-btn-sm"
                onClick={() => setSelected(null)}
              >
                Close
              </button>
            </div>
            <div className="hr-drawer-body">
              <dl className="detail-list">
                <dt>Employee No</dt>
                <dd>{selected.employee?.employee_no}</dd>

                <dt>Email</dt>
                <dd>{selected.employee?.email}</dd>

                <dt>Phone</dt>
                <dd>{selected.employee?.phone || "—"}</dd>

                <dt>Department</dt>
                <dd>{selected.employee?.department_name || "—"}</dd>

                <dt>Position</dt>
                <dd>{selected.employee?.position_title || "—"}</dd>

                <dt>Employment Type</dt>
                <dd>{selected.employee?.employment_type || "—"}</dd>

                <dt>Status</dt>
                <dd>{selected.employee?.employment_status}</dd>

                <dt>Start Date</dt>
                <dd>{selected.employee?.start_date || "—"}</dd>

                <dt>Manager</dt>
                <dd>
                  {selected.employee?.manager_first_name
                    ? `${selected.employee.manager_first_name} ${selected.employee.manager_last_name}`
                    : "—"}
                </dd>
              </dl>

              <h4>Leave Entitlement</h4>
              {(selected.leave_entitlement?.entitlements || []).length === 0 ? (
                <p className="muted">No leave entitlement configured.</p>
              ) : (
                <table className="hr-table">
                  <thead>
                    <tr>
                      <th>Type</th>
                      <th>Opening</th>
                      <th>Taken</th>
                      <th>Pending</th>
                      <th>Closing</th>
                    </tr>
                  </thead>
                  <tbody>
                    {selected.leave_entitlement.entitlements.map(en => (
                      <tr key={en.leave_type_id}>
                        <td>{en.name}</td>
                        <td>{en.opening_balance}</td>
                        <td>{en.taken_days}</td>
                        <td>{en.pending_days}</td>
                        <td><strong>{en.closing_balance}</strong></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}

              <button
                className="btn btn-secondary"
                onClick={() => {
                  setSelected(null);
                  navigate("/hr/leave");
                }}
              >
                View leave requests →
              </button>

              {/* Payroll Administrator duty: pay setup on the employee
                  created by the HR Office. */}
              {canManagePayroll && (
                <>
                  <h4>
                    <WalletCards size={15} /> Payroll Setup
                    <span className="muted"> · Payroll Administrator</span>
                  </h4>

                  {payrollMsg && (
                    <div className="alert alert-success">
                      <CheckCircle2 size={16} />
                      <span>{payrollMsg}</span>
                    </div>
                  )}
                  {payrollError && (
                    <div className="alert alert-error">
                      <TriangleAlert size={16} />
                      <span>{payrollError}</span>
                    </div>
                  )}

                  <h5>Pay Setup</h5>
                  <div className="hr-form-row">
                    <div>
                      <label className="form-label">Pay Basis</label>
                      <select
                        value={paySetup.pay_basis}
                        onChange={e =>
                          setPaySetup({ ...paySetup, pay_basis: e.target.value })
                        }
                      >
                        {["monthly", "hourly", "daily", "quantity", "commission_only"].map(b => (
                          <option key={b} value={b}>
                            {b.replaceAll("_", " ")}
                          </option>
                        ))}
                      </select>
                    </div>
                    <div>
                      <label className="form-label">Effective From *</label>
                      <input
                        type="date"
                        value={paySetup.effective_from}
                        onChange={e =>
                          setPaySetup({
                            ...paySetup,
                            effective_from: e.target.value,
                          })
                        }
                      />
                    </div>
                  </div>
                  <div className="hr-form-row">
                    <div>
                      <label className="form-label">Fixed Basic Amount</label>
                      <input
                        type="number"
                        step="0.01"
                        value={paySetup.fixed_basic_amount}
                        onChange={e =>
                          setPaySetup({
                            ...paySetup,
                            fixed_basic_amount: e.target.value,
                          })
                        }
                      />
                    </div>
                    <div>
                      <label className="form-label">Rate</label>
                      <input
                        type="number"
                        step="0.01"
                        value={paySetup.rate}
                        onChange={e =>
                          setPaySetup({ ...paySetup, rate: e.target.value })
                        }
                      />
                    </div>
                  </div>
                  <label className="form-label">Tax Treatment</label>
                  <select
                    value={paySetup.tax_treatment}
                    onChange={e =>
                      setPaySetup({ ...paySetup, tax_treatment: e.target.value })
                    }
                  >
                    {["standard", "manual", "exempt"].map(t => (
                      <option key={t} value={t}>
                        {t}
                      </option>
                    ))}
                  </select>
                  <button
                    className="btn btn-primary"
                    disabled={payrollSaving === "pay"}
                    onClick={() => savePaySetupSection("pay")}
                  >
                    {payrollSaving === "pay" ? "Saving…" : "Save Pay Setup"}
                  </button>

                  <h5>Tax Profile</h5>
                  <div className="hr-form-row">
                    <div>
                      <label className="form-label">Tax Number</label>
                      <input
                        type="text"
                        value={taxProfile.tax_number}
                        onChange={e =>
                          setTaxProfile({
                            ...taxProfile,
                            tax_number: e.target.value,
                          })
                        }
                      />
                    </div>
                    <div>
                      <label className="form-label">Effective From *</label>
                      <input
                        type="date"
                        value={taxProfile.effective_from}
                        onChange={e =>
                          setTaxProfile({
                            ...taxProfile,
                            effective_from: e.target.value,
                          })
                        }
                      />
                    </div>
                  </div>
                  <div className="hr-form-row">
                    <div>
                      <label className="form-label">Residency</label>
                      <select
                        value={taxProfile.residency_status}
                        onChange={e =>
                          setTaxProfile({
                            ...taxProfile,
                            residency_status: e.target.value,
                          })
                        }
                      >
                        <option value="resident">Resident</option>
                        <option value="non_resident">Non-resident</option>
                      </select>
                    </div>
                    <div>
                      <label className="form-label">Date of Birth</label>
                      <input
                        type="date"
                        value={taxProfile.date_of_birth}
                        onChange={e =>
                          setTaxProfile({
                            ...taxProfile,
                            date_of_birth: e.target.value,
                          })
                        }
                      />
                    </div>
                  </div>
                  <button
                    className="btn btn-primary"
                    disabled={payrollSaving === "tax"}
                    onClick={() => savePaySetupSection("tax")}
                  >
                    {payrollSaving === "tax" ? "Saving…" : "Save Tax Profile"}
                  </button>

                  <h5>Bank Account</h5>
                  <div className="hr-form-row">
                    <div>
                      <label className="form-label">Bank Name *</label>
                      <input
                        type="text"
                        value={bankAccount.bank_name}
                        onChange={e =>
                          setBankAccount({
                            ...bankAccount,
                            bank_name: e.target.value,
                          })
                        }
                      />
                    </div>
                    <div>
                      <label className="form-label">Account Name *</label>
                      <input
                        type="text"
                        value={bankAccount.account_name}
                        onChange={e =>
                          setBankAccount({
                            ...bankAccount,
                            account_name: e.target.value,
                          })
                        }
                      />
                    </div>
                  </div>
                  <div className="hr-form-row">
                    <div>
                      <label className="form-label">Account Number *</label>
                      <input
                        type="text"
                        value={bankAccount.account_number}
                        onChange={e =>
                          setBankAccount({
                            ...bankAccount,
                            account_number: e.target.value,
                          })
                        }
                      />
                    </div>
                    <div>
                      <label className="form-label">Branch Code</label>
                      <input
                        type="text"
                        value={bankAccount.branch_code}
                        onChange={e =>
                          setBankAccount({
                            ...bankAccount,
                            branch_code: e.target.value,
                          })
                        }
                      />
                    </div>
                  </div>
                  <label className="form-label">Account Type</label>
                  <select
                    value={bankAccount.account_type}
                    onChange={e =>
                      setBankAccount({
                        ...bankAccount,
                        account_type: e.target.value,
                      })
                    }
                  >
                    <option value="">Not specified</option>
                    {["current", "savings", "transmission", "business"].map(t => (
                      <option key={t} value={t}>
                        {t}
                      </option>
                    ))}
                  </select>
                  <button
                    className="btn btn-primary"
                    disabled={payrollSaving === "bank"}
                    onClick={() => savePaySetupSection("bank")}
                  >
                    {payrollSaving === "bank" ? "Saving…" : "Save Bank Account"}
                  </button>
                </>
              )}
            </div>
          </div>
        </div>
      )}
    </Shell>
  );
}
