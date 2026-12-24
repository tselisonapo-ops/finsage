/** Settings.jsx — Commerce workspace configuration. */

import { useState } from "react";
import { Save, Landmark, BellRing, Timer } from "lucide-react";
import { commerceApi } from "../services/commerceApi.js";
import { useCommerce } from "../auth/CommerceAccessProvider.jsx";
import { PageHead, Card, toast, useAsync } from "../components/ui.jsx";

export function Settings() {
  const { company } = useCommerce();
  const { loading, data } = useAsync(() => commerceApi.settings(), []);
  const [name, setName] = useState("");
  const [timezone, setTimezone] = useState("");
  const [currency, setCurrency] = useState("ZAR");
  const [loadedOnce, setLoadedOnce] = useState(false);

  if (data && !loadedOnce) {
    setName(data.workspace_name || company?.name || "");
    setTimezone(data.timezone || "Africa/Maseru");
    setCurrency(data.currency || "ZAR");
    setLoadedOnce(true);
  }

  async function save() {
    try {
      await commerceApi.saveSettings({
        workspace_name: name,
        timezone,
        currency,
      });
      toast("Settings saved", "ok");
    } catch (err) {
      if (err.status === 404) toast("Backend not deployed yet — nothing saved", "warn");
      else toast(err.message || "Save failed", "error");
    }
  }

  const syncPolicy = data?.sync_policy || [];

  return (
    <>
      <PageHead
        kicker="Workspace configuration"
        title="Commerce Settings"
        desc="Configure the operating rules behind your commerce workspace."
        actions={
          <>
            <button className="btn" onClick={() => { setName(data?.workspace_name || ""); toast("Changes discarded", "info"); }}>
              Discard changes
            </button>
            <button className="btn primary" onClick={save}>
              <Save size={15} /> Save settings
            </button>
          </>
        }
      />

      {loading ? (
        <div className="grid cols-2">
          {[0, 1, 2, 3].map((i) => <div key={i} className="card" style={{ minHeight: 170 }} />)}
        </div>
      ) : (
        <div className="grid cols-2">
          <Card title="General workspace" className="rise" style={{ "--i": 0 }}>
            <label className="form-label">Workspace name</label>
            <input className="field" style={{ width: "100%" }} value={name} onChange={(e) => setName(e.target.value)} />
            <label className="form-label">Default currency</label>
            <select className="field" style={{ width: "100%" }} value={currency} onChange={(e) => setCurrency(e.target.value)}>
              <option value="ZAR">ZAR — South African Rand</option>
              <option value="LSL">LSL — Lesotho Loti</option>
              <option value="NAD">NAD — Namibian Dollar</option>
              <option value="USD">USD — US Dollar</option>
            </select>
            <label className="form-label">Timezone</label>
            <input className="field" style={{ width: "100%" }} value={timezone} onChange={(e) => setTimezone(e.target.value)} />
          </Card>

          <Card title="Synchronisation policy" sub="Safe defaults for importing and publishing data" className="rise" style={{ "--i": 1 }}>
            {syncPolicy.map((s, i) => (
              <div
                key={s.key}
                className="channel-row"
                style={{ padding: "11px 0", borderBottom: i < syncPolicy.length - 1 ? "1px solid var(--line-soft)" : "none" }}
              >
                <span className="stat-icon" style={{ width: 28, height: 28 }}>
                  <Timer size={13} />
                </span>
                <div className="channel-info">
                  <b style={{ fontSize: 12.5 }}>{s.key}</b>
                </div>
                <span className="pill">{s.value}</span>
              </div>
            ))}
          </Card>

          <Card title="Accounting mappings" className="rise" style={{ "--i": 2 }}>
            <p style={{ color: "var(--muted)", fontSize: 12.5, lineHeight: 1.7, marginTop: 0 }}>
              Map sales, fees, refunds, taxes, marketplace receivables and
              clearing accounts to the company's chart of accounts.
            </p>
            <button className="btn" onClick={() => toast("Mapping configuration opened", "info")}>
              <Landmark size={15} /> Open mapping configuration
            </button>
          </Card>

          <Card title="Notifications" className="rise" style={{ "--i": 3 }}>
            <p style={{ color: "var(--muted)", fontSize: 12.5, lineHeight: 1.7, marginTop: 0 }}>
              Choose alerts for failed connections, stock conflicts, order
              exceptions and settlement variances.
            </p>
            <button className="btn" onClick={() => toast("Notification preferences opened", "info")}>
              <BellRing size={15} /> Configure notifications
            </button>
          </Card>
        </div>
      )}
    </>
  );
}
