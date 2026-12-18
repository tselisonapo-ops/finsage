// ============================================================
// FinSage Nexus - Warehouses Management Screen
// ============================================================
// Dedicated screen for the /warehouses backend flow:
//   GET/POST       /ops/warehouses
//   GET/PUT        /ops/warehouses/:id
//   GET/POST       /ops/warehouses/:id/zones      PUT /ops/zones/:id
//   GET/POST       /ops/locations                 PUT /ops/locations/:id
//   POST           /ops/locations/bulk-create
//
// Wrapped in <Shell> so the FinSage Nexus sidenav is preserved,
// exactly like every other module screen (HR, Procurement, ...).

import { useState, useEffect, useCallback } from "react";
import {
  Plus,
  RefreshCw,
  Search,
  Pencil,
  X,
  Layers,
  Boxes,
  Warehouse as WarehouseIcon,
  Thermometer,
  TriangleAlert,
  MapPin,
  Copy,
} from "lucide-react";
import { getCompanyId, opsApi } from "../api/api";
import Shell from "../components/Shell";
import "./Warehouses.css";

// ------------------------------------------------------------
// Constants (mirror db_service payloads exactly)
// ------------------------------------------------------------

const WAREHOUSE_TYPES = [
  { value: "main", label: "Main warehouse" },
  { value: "branch", label: "Branch warehouse" },
  { value: "transit", label: "Transit warehouse" },
  { value: "returns", label: "Returns warehouse" },
  { value: "quarantine", label: "Quarantine warehouse" },
];

const ZONE_TYPES = [
  { value: "storage", label: "Storage" },
  { value: "receiving", label: "Receiving" },
  { value: "shipping", label: "Shipping" },
  { value: "picking", label: "Picking" },
  { value: "quarantine", label: "Quarantine" },
  { value: "cold", label: "Cold storage" },
];

const LOCATION_TYPES = [
  { value: "bin", label: "Bin" },
  { value: "aisle", label: "Aisle" },
  { value: "rack", label: "Rack" },
  { value: "floor", label: "Floor" },
  { value: "dock", label: "Dock" },
  { value: "receiving", label: "Receiving" },
  { value: "shipping", label: "Shipping" },
];

const labelOf = (list, value) => {
  const hit = (list || []).find((x) => x.value === (value || "").toLowerCase());
  return hit ? hit.label : value || "-";
};

const fmtNum = (v) => {
  const n = Number(v);
  return Number.isFinite(n) ? n.toLocaleString() : "0";
};

// Parse "A, B" and "1-3" style inputs into token lists.
function parseTokens(raw) {
  const out = [];
  String(raw || "")
    .split(",")
    .map((t) => t.trim())
    .filter(Boolean)
    .forEach((t) => {
      const m = t.match(/^([A-Za-z0-9]+)\s*-\s*([A-Za-z0-9]+)$/);
      if (m) {
        const [a, b] = [m[1], m[2]];
        if (/^\d+$/.test(a) && /^\d+$/.test(b)) {
          const lo = Math.min(Number(a), Number(b));
          const hi = Math.max(Number(a), Number(b));
          if (hi - lo <= 1000) {
            for (let i = lo; i <= hi; i += 1) out.push(String(i));
            return;
          }
        }
        if (a.length === 1 && b.length === 1) {
          const lo = a.toUpperCase().charCodeAt(0);
          const hi = b.toUpperCase().charCodeAt(0);
          if (hi - lo >= 0 && hi - lo <= 60) {
            for (let c = lo; c <= hi; c += 1) out.push(String.fromCharCode(c));
            return;
          }
        }
      }
      out.push(t);
    });
  return out;
}

// ------------------------------------------------------------
// Modal shell
// ------------------------------------------------------------

function ModalShell({ title, onClose, children, wide }) {
  return (
    <div className="whs-modal-overlay" onClick={onClose}>
      <div
        className={`whs-modal${wide ? " whs-modal-wide" : ""}`}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="whs-modal-head">
          <h3>{title}</h3>
          <button type="button" className="whs-modal-x" onClick={onClose} title="Close">
            <X size={16} />
          </button>
        </div>
        <div className="whs-modal-body">{children}</div>
      </div>
    </div>
  );
}

function Field({ label, required, children, span }) {
  return (
    <label className={`whs-field${span ? " whs-span-2" : ""}`}>
      <span>
        {label}
        {required && <em>*</em>}
      </span>
      {children}
    </label>
  );
}

function NumInput({ value, onChange, placeholder, step = "any" }) {
  return (
    <input
      type="number"
      step={step}
      value={value ?? ""}
      placeholder={placeholder}
      onChange={(e) => onChange(e.target.value === "" ? "" : Number(e.target.value))}
    />
  );
}

// ------------------------------------------------------------
// Warehouse create / edit modal
// ------------------------------------------------------------

function WarehouseModal({ initial, onClose, onSave }) {
  const editing = Boolean(initial?.id);
  const [form, setForm] = useState({
    warehouse_code: initial?.warehouse_code || "",
    name: initial?.name || "",
    warehouse_type: initial?.warehouse_type || "main",
    address1: initial?.address1 || "",
    address2: initial?.address2 || "",
    city: initial?.city || "",
    state: initial?.state || "",
    postal_code: initial?.postal_code || "",
    country: initial?.country || "",
    contact_name: initial?.contact_name || "",
    contact_email: initial?.contact_email || "",
    contact_phone: initial?.contact_phone || "",
    is_temperature_controlled: Boolean(initial?.is_temperature_controlled),
    // NOTE: the backend column is literally named `is_haUSDdous_materials`
    // (see db_service.create_warehouse / update_warehouse). The payload key
    // must match it exactly.
    is_haUSDdous_materials: Boolean(initial?.is_haUSDdous_materials),
    notes: initial?.notes || "",
    is_active: initial?.is_active === undefined ? true : Boolean(initial.is_active),
  });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  const set = (k) => (v) => setForm((f) => ({ ...f, [k]: v }));

  const submit = async (e) => {
    e.preventDefault();
    if (!form.warehouse_code.trim()) return setErr("Warehouse code is required.");
    if (!form.name.trim()) return setErr("Warehouse name is required.");
    setBusy(true);
    setErr("");
    try {
      await onSave(form);
    } catch (ex) {
      setErr(ex.message || "Save failed.");
      setBusy(false);
    }
  };

  return (
    <ModalShell title={editing ? "Edit Warehouse" : "New Warehouse"} onClose={onClose} wide>
      <form onSubmit={submit}>
        {err && <div className="whs-alert whs-alert-error">{err}</div>}

        <div className="whs-form-grid">
          <Field label="Warehouse code" required>
            <input
              value={form.warehouse_code}
              onChange={(e) => set("warehouse_code")(e.target.value.toUpperCase())}
              placeholder="WH-KLA-01"
              disabled={editing}
            />
          </Field>
          <Field label="Name" required>
            <input
              value={form.name}
              onChange={(e) => set("name")(e.target.value)}
              placeholder="Kampala Central Warehouse"
            />
          </Field>
          <Field label="Type">
            <select value={form.warehouse_type} onChange={(e) => set("warehouse_type")(e.target.value)}>
              {WAREHOUSE_TYPES.map((t) => (
                <option key={t.value} value={t.value}>
                  {t.label}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Country">
            <input value={form.country} onChange={(e) => set("country")(e.target.value)} />
          </Field>
          <Field label="Address line 1">
            <input value={form.address1} onChange={(e) => set("address1")(e.target.value)} />
          </Field>
          <Field label="Address line 2">
            <input value={form.address2} onChange={(e) => set("address2")(e.target.value)} />
          </Field>
          <Field label="City">
            <input value={form.city} onChange={(e) => set("city")(e.target.value)} />
          </Field>
          <Field label="State / Region">
            <input value={form.state} onChange={(e) => set("state")(e.target.value)} />
          </Field>
          <Field label="Postal code">
            <input value={form.postal_code} onChange={(e) => set("postal_code")(e.target.value)} />
          </Field>
          <Field label="Contact name">
            <input value={form.contact_name} onChange={(e) => set("contact_name")(e.target.value)} />
          </Field>
          <Field label="Contact email">
            <input type="email" value={form.contact_email} onChange={(e) => set("contact_email")(e.target.value)} />
          </Field>
          <Field label="Contact phone">
            <input value={form.contact_phone} onChange={(e) => set("contact_phone")(e.target.value)} />
          </Field>
          <div className="whs-checks whs-span-2">
            <label className="whs-check">
              <input
                type="checkbox"
                checked={form.is_temperature_controlled}
                onChange={(e) => set("is_temperature_controlled")(e.target.checked)}
              />
              <Thermometer size={14} />
              Temperature controlled
            </label>
            <label className="whs-check">
              <input
                type="checkbox"
                checked={form.is_haUSDdous_materials}
                onChange={(e) => set("is_haUSDdous_materials")(e.target.checked)}
              />
              <TriangleAlert size={14} />
              Hazardous materials storage
            </label>
            {editing && (
              <label className="whs-check">
                <input
                  type="checkbox"
                  checked={form.is_active}
                  onChange={(e) => set("is_active")(e.target.checked)}
                />
                Active
              </label>
            )}
          </div>
          <Field label="Notes" span>
            <textarea rows={3} value={form.notes} onChange={(e) => set("notes")(e.target.value)} />
          </Field>
        </div>

        <div className="whs-modal-foot">
          <button type="button" className="whs-btn whs-btn-ghost" onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className="whs-btn whs-btn-primary" disabled={busy}>
            {busy ? "Saving…" : editing ? "Save changes" : "Create warehouse"}
          </button>
        </div>
      </form>
    </ModalShell>
  );
}

// ------------------------------------------------------------
// Zone create / edit modal
// ------------------------------------------------------------

function ZoneModal({ warehouseId, initial, onClose, onSave }) {
  const editing = Boolean(initial?.id);
  const [form, setForm] = useState({
    code: initial?.code || "",
    name: initial?.name || "",
    type: initial?.type || "storage",
    description: initial?.description || "",
    temperature_min: initial?.temperature_min ?? "",
    temperature_max: initial?.temperature_max ?? "",
    humidity_min: initial?.humidity_min ?? "",
    humidity_max: initial?.humidity_max ?? "",
    is_active: initial?.is_active === undefined ? true : Boolean(initial.is_active),
  });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  const set = (k) => (v) => setForm((f) => ({ ...f, [k]: v }));

  const submit = async (e) => {
    e.preventDefault();
    if (!form.code.trim() && !editing) return setErr("Zone code is required.");
    if (!form.name.trim()) return setErr("Zone name is required.");
    setBusy(true);
    setErr("");
    try {
      await onSave(form);
    } catch (ex) {
      setErr(ex.message || "Save failed.");
      setBusy(false);
    }
  };

  return (
    <ModalShell title={editing ? "Edit Zone" : "New Zone"} onClose={onClose}>
      <form onSubmit={submit}>
        {err && <div className="whs-alert whs-alert-error">{err}</div>}
        <div className="whs-form-grid">
          <Field label="Zone code" required={!editing}>
            <input
              value={form.code}
              onChange={(e) => set("code")(e.target.value.toUpperCase())}
              placeholder="STOR-A"
              disabled={editing}
            />
          </Field>
          <Field label="Name" required>
            <input value={form.name} onChange={(e) => set("name")(e.target.value)} placeholder="Bulk storage A" />
          </Field>
          <Field label="Type">
            <select value={form.type} onChange={(e) => set("type")(e.target.value)}>
              {ZONE_TYPES.map((t) => (
                <option key={t.value} value={t.value}>
                  {t.label}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Description">
            <input value={form.description} onChange={(e) => set("description")(e.target.value)} />
          </Field>
          <Field label="Temp min (°C)">
            <NumInput value={form.temperature_min} onChange={(v) => set("temperature_min")(v)} />
          </Field>
          <Field label="Temp max (°C)">
            <NumInput value={form.temperature_max} onChange={(v) => set("temperature_max")(v)} />
          </Field>
          <Field label="Humidity min (%)">
            <NumInput value={form.humidity_min} onChange={(v) => set("humidity_min")(v)} />
          </Field>
          <Field label="Humidity max (%)">
            <NumInput value={form.humidity_max} onChange={(v) => set("humidity_max")(v)} />
          </Field>
          {editing && (
            <div className="whs-checks whs-span-2">
              <label className="whs-check">
                <input
                  type="checkbox"
                  checked={form.is_active}
                  onChange={(e) => set("is_active")(e.target.checked)}
                />
                Active
              </label>
            </div>
          )}
        </div>
        <div className="whs-modal-foot">
          <button type="button" className="whs-btn whs-btn-ghost" onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className="whs-btn whs-btn-primary" disabled={busy}>
            {busy ? "Saving…" : editing ? "Save changes" : "Create zone"}
          </button>
        </div>
      </form>
    </ModalShell>
  );
}

// ------------------------------------------------------------
// Location create / edit modal
// ------------------------------------------------------------

function LocationModal({ warehouse, zones, initial, onClose, onSave }) {
  const editing = Boolean(initial?.id);
  const [form, setForm] = useState({
    location_code: initial?.location_code || "",
    name: initial?.name || "",
    location_type: initial?.location_type || "rack",
    zone: initial?.zone || "",
    aisle: initial?.aisle || "",
    rack: initial?.rack || "",
    shelf: initial?.shelf || "",
    bin_level: initial?.bin_level || "",
    capacity_qty: initial?.capacity_qty ?? "",
    capacity_volume: initial?.capacity_volume ?? "",
    is_receiving_dock: Boolean(initial?.is_receiving_dock),
    is_shipping_dock: Boolean(initial?.is_shipping_dock),
    requires_ppe: Boolean(initial?.requires_ppe),
    temperature_min: initial?.temperature_min ?? "",
    temperature_max: initial?.temperature_max ?? "",
    notes: initial?.notes || "",
    is_active: initial?.is_active === undefined ? true : Boolean(initial.is_active),
  });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  const set = (k) => (v) => setForm((f) => ({ ...f, [k]: v }));

  const submit = async (e) => {
    e.preventDefault();
    if (!form.location_code.trim()) return setErr("Location code is required.");
    setBusy(true);
    setErr("");
    try {
      await onSave(form);
    } catch (ex) {
      setErr(ex.message || "Save failed.");
      setBusy(false);
    }
  };

  return (
    <ModalShell title={editing ? "Edit Location" : "New Location"} onClose={onClose} wide>
      <form onSubmit={submit}>
        {err && <div className="whs-alert whs-alert-error">{err}</div>}
        <div className="whs-form-grid">
          <Field label="Location code" required>
            <input
              value={form.location_code}
              onChange={(e) => set("location_code")(e.target.value.toUpperCase())}
              placeholder="A-01-03"
            />
          </Field>
          <Field label="Display name">
            <input value={form.name} onChange={(e) => set("name")(e.target.value)} />
          </Field>
          <Field label="Type">
            <select value={form.location_type} onChange={(e) => set("location_type")(e.target.value)}>
              {LOCATION_TYPES.map((t) => (
                <option key={t.value} value={t.value}>
                  {t.label}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Zone">
            <select value={form.zone} onChange={(e) => set("zone")(e.target.value)}>
              <option value="">— None —</option>
              {zones.map((z) => (
                <option key={z.id} value={z.code}>
                  {z.code} · {z.name}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Aisle">
            <input value={form.aisle} onChange={(e) => set("aisle")(e.target.value)} />
          </Field>
          <Field label="Rack">
            <input value={form.rack} onChange={(e) => set("rack")(e.target.value)} />
          </Field>
          <Field label="Shelf">
            <input value={form.shelf} onChange={(e) => set("shelf")(e.target.value)} />
          </Field>
          <Field label="Bin level">
            <input value={form.bin_level} onChange={(e) => set("bin_level")(e.target.value)} />
          </Field>
          <Field label="Capacity qty">
            <NumInput value={form.capacity_qty} onChange={(v) => set("capacity_qty")(v)} />
          </Field>
          <Field label="Capacity volume">
            <NumInput value={form.capacity_volume} onChange={(v) => set("capacity_volume")(v)} />
          </Field>
          <Field label="Temp min (°C)">
            <NumInput value={form.temperature_min} onChange={(v) => set("temperature_min")(v)} />
          </Field>
          <Field label="Temp max (°C)">
            <NumInput value={form.temperature_max} onChange={(v) => set("temperature_max")(v)} />
          </Field>
          <div className="whs-checks whs-span-2">
            <label className="whs-check">
              <input
                type="checkbox"
                checked={form.is_receiving_dock}
                onChange={(e) => set("is_receiving_dock")(e.target.checked)}
              />
              Receiving dock
            </label>
            <label className="whs-check">
              <input
                type="checkbox"
                checked={form.is_shipping_dock}
                onChange={(e) => set("is_shipping_dock")(e.target.checked)}
              />
              Shipping dock
            </label>
            <label className="whs-check">
              <input
                type="checkbox"
                checked={form.requires_ppe}
                onChange={(e) => set("requires_ppe")(e.target.checked)}
              />
              Requires PPE
            </label>
            {editing && (
              <label className="whs-check">
                <input
                  type="checkbox"
                  checked={form.is_active}
                  onChange={(e) => set("is_active")(e.target.checked)}
                />
                Active
              </label>
            )}
          </div>
          <Field label="Notes" span>
            <textarea rows={2} value={form.notes} onChange={(e) => set("notes")(e.target.value)} />
          </Field>
        </div>
        <div className="whs-modal-foot">
          <button type="button" className="whs-btn whs-btn-ghost" onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className="whs-btn whs-btn-primary" disabled={busy}>
            {busy ? "Saving…" : editing ? "Save changes" : "Create location"}
          </button>
        </div>
      </form>
    </ModalShell>
  );
}

// ------------------------------------------------------------
// Bulk-create locations modal (rack pattern)
// ------------------------------------------------------------

function BulkModal({ warehouse, zones, onClose, onSave }) {
  const [template, setTemplate] = useState({ type: "rack", zone_id: "" });
  const [aisles, setAisles] = useState("A");
  const [levels, setLevels] = useState("1-3");
  const [positions, setPositions] = useState("1-10");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  const a = parseTokens(aisles);
  const l = parseTokens(levels).map(Number).filter(Number.isFinite);
  const p = parseTokens(positions).map(Number).filter(Number.isFinite);
  const preview = a.length * l.length * p.length;

  const submit = async (e) => {
    e.preventDefault();
    if (!a.length) return setErr("At least one aisle is required.");
    if (!l.length) return setErr("At least one level is required.");
    if (!p.length) return setErr("At least one position is required.");
    if (preview > 2000) return setErr(`Pattern would create ${preview} locations; limit is 2000 per batch.`);
    setBusy(true);
    setErr("");
    try {
      await onSave({
        warehouse_id: warehouse.id,
        template: {
          type: template.type,
          zone_id: template.zone_id ? Number(template.zone_id) : undefined,
        },
        pattern: { aisles: a, levels: l, positions: p },
      });
    } catch (ex) {
      setErr(ex.message || "Bulk create failed.");
      setBusy(false);
    }
  };

  return (
    <ModalShell title="Bulk Create Locations" onClose={onClose} wide>
      <form onSubmit={submit}>
        {err && <div className="whs-alert whs-alert-error">{err}</div>}
        <p className="whs-hint">
          Generates codes as <code>AISLE-LEVEL-POSITION</code> (e.g. <code>A-01-03</code>) inside{" "}
          <strong>{warehouse.name}</strong>. Existing codes are skipped, not failed.
        </p>
        <div className="whs-form-grid">
          <Field label="Location type">
            <select
              value={template.type}
              onChange={(e) => setTemplate((t) => ({ ...t, type: e.target.value }))}
            >
              <option value="rack">Rack</option>
              <option value="bin">Bin</option>
              <option value="floor">Floor</option>
            </select>
          </Field>
          <Field label="Zone">
            <select
              value={template.zone_id}
              onChange={(e) => setTemplate((t) => ({ ...t, zone_id: e.target.value }))}
            >
              <option value="">— None —</option>
              {zones.map((z) => (
                <option key={z.id} value={z.id}>
                  {z.code} · {z.name}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Aisles" required>
            <input value={aisles} onChange={(e) => setAisles(e.target.value)} placeholder="A, B" />
          </Field>
          <Field label="Levels" required>
            <input value={levels} onChange={(e) => setLevels(e.target.value)} placeholder="1-3" />
          </Field>
          <Field label="Positions" required>
            <input value={positions} onChange={(e) => setPositions(e.target.value)} placeholder="1-10" />
          </Field>
        </div>
        <div className="whs-preview">
          <Copy size={16} />
          <span>
            Will create <strong>{fmtNum(preview)}</strong> locations
            {template.zone_id ? " in the selected zone" : ""}.
          </span>
        </div>
        <div className="whs-modal-foot">
          <button type="button" className="whs-btn whs-btn-ghost" onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className="whs-btn whs-btn-primary" disabled={busy || preview < 1}>
            {busy ? "Creating…" : "Create locations"}
          </button>
        </div>
      </form>
    </ModalShell>
  );
}

// ------------------------------------------------------------
// Main page
// ------------------------------------------------------------

export default function WarehousesPage() {
  const companyId = getCompanyId();

  const [session, setSession] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const [warehouses, setWarehouses] = useState([]);
  const [search, setSearch] = useState("");
  const [includeInactive, setIncludeInactive] = useState(false);

  const [openId, setOpenId] = useState(null);
  const [detail, setDetail] = useState(null);
  const [tab, setTab] = useState("zones");

  const [zones, setZones] = useState([]);
  const [zonesLoading, setZonesLoading] = useState(false);
  const [locations, setLocations] = useState([]);
  const [locationsLoading, setLocationsLoading] = useState(false);
  const [locType, setLocType] = useState("");

  const [whModal, setWhModal] = useState(null); // {mode, warehouse}
  const [zoneModal, setZoneModal] = useState(null); // {mode, zone}
  const [locModal, setLocModal] = useState(null); // {mode, location}
  const [bulkModal, setBulkModal] = useState(false);

  useEffect(() => {
    let alive = true;
    opsApi
      .session(companyId)
      .then((ctx) => alive && setSession(ctx))
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [companyId]);

  const loadWarehouses = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const rows = await opsApi.warehouses(companyId, includeInactive);
      setWarehouses(Array.isArray(rows) ? rows : rows?.data || []);
    } catch (err) {
      setError(err.message || "Could not load warehouses.");
    } finally {
      setLoading(false);
    }
  }, [companyId, includeInactive]);

  useEffect(() => {
    loadWarehouses();
  }, [loadWarehouses]);

  const flash = (msg) => {
    setNotice(msg);
    window.clearTimeout(flash._t);
    flash._t = window.setTimeout(() => setNotice(""), 4000);
  };

  // Open a warehouse: fetch detail + zones + locations
  const openWarehouse = async (wh) => {
    const id = wh.id;
    if (openId === id) {
      setOpenId(null);
      setDetail(null);
      return;
    }
    setOpenId(id);
    setDetail(wh);
    setTab("zones");
    setZonesLoading(true);
    setLocationsLoading(true);
    try {
      const [z, loc] = await Promise.all([
        opsApi.zones(companyId, id).catch(() => []),
        opsApi.locations(companyId, { warehouse_id: id, include_inactive: "true" }).catch(() => []),
      ]);
      setZones(Array.isArray(z) ? z : []);
      setLocations(Array.isArray(loc) ? loc : []);
    } finally {
      setZonesLoading(false);
      setLocationsLoading(false);
    }
  };

  const refreshDetail = async () => {
    if (!openId) return;
    try {
      const [d, z, loc] = await Promise.all([
        opsApi.warehouse(companyId, openId).catch(() => null),
        opsApi.zones(companyId, openId).catch(() => []),
        opsApi.locations(companyId, { warehouse_id: openId, include_inactive: "true" }).catch(() => []),
      ]);
      if (d) setDetail(d);
      setZones(Array.isArray(z) ? z : []);
      setLocations(Array.isArray(loc) ? loc : []);
      loadWarehouses();
    } catch (err) {
      setError(err.message || "Refresh failed.");
    }
  };

  // ---------- save handlers ----------

  const saveWarehouse = async (form) => {
    if (whModal?.mode === "edit") {
      const payload = { ...form };
      delete payload.warehouse_code; // backend does not allow code changes
      await opsApi.updateWarehouse(companyId, whModal.warehouse.id, payload);
      flash("Warehouse updated.");
    } else {
      await opsApi.createWarehouse(companyId, form);
      flash("Warehouse created.");
    }
    setWhModal(null);
    loadWarehouses();
  };

  const saveZone = async (form) => {
    if (zoneModal?.mode === "edit") {
      await opsApi.updateZone(companyId, zoneModal.zone.id, form);
      flash("Zone updated.");
    } else {
      await opsApi.createZone(companyId, openId, form);
      flash("Zone created.");
    }
    setZoneModal(null);
    refreshDetail();
  };

  const saveLocation = async (form) => {
    if (locModal?.mode === "edit") {
      await opsApi.updateLocation(companyId, locModal.location.id, form);
      flash("Location updated.");
    } else {
      await opsApi.createLocation(companyId, { ...form, warehouse_id: openId });
      flash("Location created.");
    }
    setLocModal(null);
    refreshDetail();
  };

  const saveBulk = async (payload) => {
    const res = await opsApi.bulkCreateLocations(companyId, payload);
    setBulkModal(false);
    flash(
      `Created ${res?.total_created ?? 0} locations` +
        (res?.total_skipped ? `, skipped ${res.total_skipped} existing.` : ".")
    );
    refreshDetail();
  };

  // ---------- derived ----------

  const term = search.trim().toLowerCase();
  const visible = warehouses.filter((w) => {
    if (!term) return true;
    return [w.name, w.warehouse_code || w.code, w.city, w.country]
      .filter(Boolean)
      .some((v) => String(v).toLowerCase().includes(term));
  });

  const totalLocations = warehouses.reduce(
    (n, w) => n + (Number(w.active_location_count) || 0),
    0
  );
  const totalItems = warehouses.reduce((n, w) => n + (Number(w.items_stored_count) || 0), 0);
  const activeWh = warehouses.filter((w) => w.is_active !== false).length;

  const kpis = [
    { label: "Warehouses", value: warehouses.length, hint: `${activeWh} active` },
    { label: "Active locations", value: totalLocations, hint: "bins, racks, docks" },
    { label: "Items stored", value: totalItems, hint: "by default location" },
  ];

  const openWarehouseRow = warehouses.find((w) => w.id === openId) || detail;
  const visibleLocations = locType
    ? locations.filter((l) => (l.location_type || l.type || "").toLowerCase() === locType)
    : locations;

  // ---------- render ----------

  return (
    <Shell session={session} active="warehouses">
      <div className="whs-page">
        <div className="whs-head">
          <div>
            <span className="whs-eyebrow">FINSAGE NEXUS</span>
            <h1>Warehouses</h1>
            <p className="whs-muted">
              Sites, zones and storage locations used by inventory across the company.
            </p>
          </div>
          <div className="whs-head-actions">
            <label className="whs-toggle">
              <input
                type="checkbox"
                checked={includeInactive}
                onChange={(e) => setIncludeInactive(e.target.checked)}
              />
              Include inactive
            </label>
            <button
              type="button"
              className="whs-btn whs-btn-ghost"
              onClick={loadWarehouses}
              title="Refresh"
            >
              <RefreshCw size={15} />
              Refresh
            </button>
            <button
              type="button"
              className="whs-btn whs-btn-primary"
              onClick={() => setWhModal({ mode: "create" })}
            >
              <Plus size={15} />
              New Warehouse
            </button>
          </div>
        </div>

        {error && (
          <div className="whs-alert whs-alert-error">
            <TriangleAlert size={15} />
            <span>{error}</span>
            <button type="button" onClick={loadWarehouses}>
              Retry
            </button>
          </div>
        )}
        {notice && <div className="whs-alert whs-alert-ok">{notice}</div>}

        <div className="whs-kpis">
          {kpis.map((k) => (
            <div className="whs-kpi" key={k.label}>
              <span className="whs-kpi-value">{fmtNum(k.value)}</span>
              <span className="whs-kpi-label">{k.label}</span>
              <span className="whs-kpi-hint">{k.hint}</span>
            </div>
          ))}
        </div>

        <div className="whs-toolbar">
          <div className="whs-search">
            <Search size={15} />
            <input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search by code, name, city…"
            />
          </div>
        </div>

        {loading ? (
          <div className="whs-empty">Loading warehouses…</div>
        ) : visible.length === 0 ? (
          <div className="whs-empty">
            <WarehouseIcon size={28} />
            <strong>No warehouses found</strong>
            <span>Create your first warehouse to start mapping storage locations.</span>
            <button
              type="button"
              className="whs-btn whs-btn-primary"
              onClick={() => setWhModal({ mode: "create" })}
            >
              <Plus size={15} />
              New Warehouse
            </button>
          </div>
        ) : (
          <div className="whs-card">
            <table className="whs-table">
              <thead>
                <tr>
                  <th>Warehouse</th>
                  <th>Type</th>
                  <th>Location</th>
                  <th>Contact</th>
                  <th className="num">Locations</th>
                  <th className="num">Items</th>
                  <th>Status</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {visible.map((w) => {
                  const isOpen = w.id === openId;
                  return (
                    <tr
                      key={w.id}
                      className={`whs-row${isOpen ? " whs-row-open" : ""}`}
                      onClick={() => openWarehouse(w)}
                    >
                      <td>
                        <div className="whs-whcell">
                          <span className="whs-whicon">
                            <WarehouseIcon size={16} />
                          </span>
                          <div>
                            <strong>{w.name}</strong>
                            <code>{w.warehouse_code || w.code}</code>
                          </div>
                        </div>
                      </td>
                      <td>{labelOf(WAREHOUSE_TYPES, w.warehouse_type)}</td>
                      <td>
                        <span className="whs-loc">
                          <MapPin size={13} />
                          {[w.city, w.country].filter(Boolean).join(", ") || "—"}
                        </span>
                      </td>
                      <td>{w.contact_name || "—"}</td>
                      <td className="num">{fmtNum(w.active_location_count)}</td>
                      <td className="num">{fmtNum(w.items_stored_count)}</td>
                      <td>
                        <span className={`whs-chip ${w.is_active === false ? "whs-chip-off" : "whs-chip-on"}`}>
                          {w.is_active === false ? "Inactive" : "Active"}
                        </span>
                      </td>
                      <td className="actions" onClick={(e) => e.stopPropagation()}>
                        <button
                          type="button"
                          className="whs-btn whs-btn-ghost whs-btn-sm"
                          title="Edit"
                          onClick={() => setWhModal({ mode: "edit", warehouse: w })}
                        >
                          <Pencil size={14} />
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}

        {/* ---------------- detail panel ---------------- */}
        {openWarehouseRow && (
          <div className="whs-card whs-detail">
            <div className="whs-detail-head">
              <div>
                <h2>{openWarehouseRow.name}</h2>
                <span className="whs-muted">
                  <code>{openWarehouseRow.warehouse_code || openWarehouseRow.code}</code>
                  {" · "}
                  {fmtNum(detail?.active_location_count ?? openWarehouseRow.active_location_count)} active
                  locations · {fmtNum(detail?.total_location_count)} total
                </span>
              </div>
              <div className="whs-detail-actions">
                <button
                  type="button"
                  className="whs-btn whs-btn-ghost"
                  onClick={() => setBulkModal(true)}
                >
                  <Layers size={15} />
                  Bulk Create
                </button>
                <button
                  type="button"
                  className="whs-btn whs-btn-ghost"
                  onClick={() => setLocModal({ mode: "create" })}
                >
                  <Plus size={15} />
                  Location
                </button>
                <button
                  type="button"
                  className="whs-btn whs-btn-ghost whs-x"
                  title="Close panel"
                  onClick={() => {
                    setOpenId(null);
                    setDetail(null);
                  }}
                >
                  <X size={15} />
                </button>
              </div>
            </div>

            <div className="whs-tabs">
              <button
                type="button"
                className={tab === "zones" ? "active" : ""}
                onClick={() => setTab("zones")}
              >
                Zones ({zones.length})
              </button>
              <button
                type="button"
                className={tab === "locations" ? "active" : ""}
                onClick={() => setTab("locations")}
              >
                Locations ({locations.length})
              </button>
            </div>

            {tab === "zones" && (
              <div className="whs-tab-body">
                <div className="whs-tab-toolbar">
                  <span className="whs-muted">Storage zones inside this warehouse.</span>
                  <button
                    type="button"
                    className="whs-btn whs-btn-primary whs-btn-sm"
                    onClick={() => setZoneModal({ mode: "create" })}
                  >
                    <Plus size={14} />
                    New Zone
                  </button>
                </div>
                {zonesLoading ? (
                  <div className="whs-empty">Loading zones…</div>
                ) : zones.length === 0 ? (
                  <div className="whs-empty">
                    <Layers size={24} />
                    <strong>No zones yet</strong>
                    <span>Split the warehouse into receiving, storage, picking zones.</span>
                  </div>
                ) : (
                  <table className="whs-table">
                    <thead>
                      <tr>
                        <th>Code</th>
                        <th>Name</th>
                        <th>Type</th>
                        <th>Climate</th>
                        <th className="num">Locations</th>
                        <th>Status</th>
                        <th />
                      </tr>
                    </thead>
                    <tbody>
                      {zones.map((z) => (
                        <tr key={z.id}>
                          <td>
                            <code>{z.code}</code>
                          </td>
                          <td>{z.name}</td>
                          <td>
                            <span className={`whs-chip whs-chip-zone-${(z.type || "storage").toLowerCase()}`}>
                              {labelOf(ZONE_TYPES, z.type)}
                            </span>
                          </td>
                          <td>
                            {z.temperature_min != null || z.temperature_max != null
                              ? `${z.temperature_min ?? "?"}–${z.temperature_max ?? "?"} °C`
                              : "—"}
                          </td>
                          <td className="num">{fmtNum(z.location_count)}</td>
                          <td>
                            <span className={`whs-chip ${z.is_active === false ? "whs-chip-off" : "whs-chip-on"}`}>
                              {z.is_active === false ? "Inactive" : "Active"}
                            </span>
                          </td>
                          <td className="actions">
                            <button
                              type="button"
                              className="whs-btn whs-btn-ghost whs-btn-sm"
                              title="Edit zone"
                              onClick={() => setZoneModal({ mode: "edit", zone: z })}
                            >
                              <Pencil size={14} />
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
            )}

            {tab === "locations" && (
              <div className="whs-tab-body">
                <div className="whs-tab-toolbar">
                  <select
                    className="whs-select"
                    value={locType}
                    onChange={(e) => setLocType(e.target.value)}
                  >
                    <option value="">All types</option>
                    {LOCATION_TYPES.map((t) => (
                      <option key={t.value} value={t.value}>
                        {t.label}
                      </option>
                    ))}
                  </select>
                  <span className="whs-muted">
                    {fmtNum(visibleLocations.length)} of {fmtNum(locations.length)} locations
                  </span>
                </div>
                {locationsLoading ? (
                  <div className="whs-empty">Loading locations…</div>
                ) : visibleLocations.length === 0 ? (
                  <div className="whs-empty">
                    <Boxes size={24} />
                    <strong>No locations match</strong>
                    <span>Add single locations or use Bulk Create for rack patterns.</span>
                  </div>
                ) : (
                  <div className="whs-scroll">
                    <table className="whs-table">
                      <thead>
                        <tr>
                          <th>Code</th>
                          <th>Type</th>
                          <th>Zone</th>
                          <th>Aisle / Shelf / Level</th>
                          <th className="num">Items</th>
                          <th>Status</th>
                          <th />
                        </tr>
                      </thead>
                      <tbody>
                        {visibleLocations.map((l) => (
                          <tr key={l.id}>
                            <td>
                              <code>{l.location_code || l.code}</code>
                            </td>
                            <td>{labelOf(LOCATION_TYPES, l.location_type || l.type)}</td>
                            <td>{l.zone_name || l.zone || "—"}</td>
                            <td>
                              {[l.aisle, l.shelf_level || l.shelf, l.bin_level]
                                .filter((v) => v !== undefined && v !== null && v !== "")
                                .join(" / ") || "—"}
                            </td>
                            <td className="num">{fmtNum(l.item_count ?? l.items_stored ?? 0)}</td>
                            <td>
                              <span className={`whs-chip ${l.is_active === false ? "whs-chip-off" : "whs-chip-on"}`}>
                                {l.is_active === false ? "Inactive" : "Active"}
                              </span>
                            </td>
                            <td className="actions">
                              <button
                                type="button"
                                className="whs-btn whs-btn-ghost whs-btn-sm"
                                title="Edit location"
                                onClick={() => setLocModal({ mode: "edit", location: l })}
                              >
                                <Pencil size={14} />
                              </button>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            )}
          </div>
        )}

        {/* ---------------- modals ---------------- */}
        {whModal && (
          <WarehouseModal
            initial={whModal.mode === "edit" ? whModal.warehouse : null}
            onClose={() => setWhModal(null)}
            onSave={saveWarehouse}
          />
        )}
        {zoneModal && openId && (
          <ZoneModal
            warehouseId={openId}
            initial={zoneModal.mode === "edit" ? zoneModal.zone : null}
            onClose={() => setZoneModal(null)}
            onSave={saveZone}
          />
        )}
        {locModal && openId && (
          <LocationModal
            warehouse={openWarehouseRow}
            zones={zones}
            initial={locModal.mode === "edit" ? locModal.location : null}
            onClose={() => setLocModal(null)}
            onSave={saveLocation}
          />
        )}
        {bulkModal && openId && (
          <BulkModal
            warehouse={openWarehouseRow}
            zones={zones}
            onClose={() => setBulkModal(false)}
            onSave={saveBulk}
          />
        )}
      </div>
    </Shell>
  );
}
