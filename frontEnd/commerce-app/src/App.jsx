/** App.jsx — FinSage Commerce root.
 *
 *  Renders the workspace only after the access pipeline completes:
 *    booting → (handshake / refresh-cookie bootstrap) → retail gate →
 *    commerce authorization → Shell + routes.
 */

import { Routes, Route, Navigate } from "react-router-dom";
import { useCommerce } from "./auth/CommerceAccessProvider.jsx";
import { Shell } from "./components/shell.jsx";
import { ShieldAlert, Store, LogIn, Building2 } from "lucide-react";

import { Overview } from "./pages/Overview.jsx";
import { Orders } from "./pages/Orders.jsx";
import { Catalogue } from "./pages/Catalogue.jsx";
import { Inventory } from "./pages/Inventory.jsx";
import { StockItems } from "./pages/inventory/Items.jsx";
import { Movements } from "./pages/inventory/Movements.jsx";
import { Stocktake } from "./pages/inventory/Stocktake.jsx";
import { Channels } from "./pages/Channels.jsx";
import { SyncMonitor } from "./pages/SyncMonitor.jsx";
import { WebhookEvents } from "./pages/WebhookEvents.jsx";
import { Fulfilment } from "./pages/Fulfilment.jsx";
import { Returns } from "./pages/Returns.jsx";
import { Settlements } from "./pages/Settlements.jsx";
import { Fees } from "./pages/Fees.jsx";
import { Reconciliation } from "./pages/Reconciliation.jsx";
import { Profitability } from "./pages/Profitability.jsx";
import { Pricing } from "./pages/Pricing.jsx";
import { Analytics } from "./pages/Analytics.jsx";
import { Automation } from "./pages/Automation.jsx";
import { Access } from "./pages/Access.jsx";
import { Settings } from "./pages/Settings.jsx";

// Where users recover their FinSage session. Production: the FinSage
// sign-in page. Override with VITE_FINSAGE_SIGNIN_URL when deploying a
// standalone/demo build (e.g. a simulated launcher page).
const SIGNIN_URL = import.meta.env.VITE_FINSAGE_SIGNIN_URL || "/signin.html";
const SIGNIN_LABEL = import.meta.env.VITE_FINSAGE_SIGNIN_LABEL || "FinSage sign in";

function GateCard({ icon, title, body, actions }) {
  return (
    <div className="gate-screen">
      <div className="gate-card">
        <div className="gate-icon">{icon}</div>
        <h1>{title}</h1>
        <p>{body}</p>
        <div className="gate-actions">{actions}</div>
      </div>
    </div>
  );
}

function Booting() {
  return (
    <div className="gate-screen">
      <div className="gate-card" style={{ textAlign: "center" }}>
        <div className="gate-icon">
          <span
            style={{
              width: 22, height: 22, borderRadius: "50%",
              border: "3px solid rgba(117,199,255,.25)",
              borderTopColor: "#22d3ee",
              display: "inline-block",
              animation: "spin 0.9s linear infinite",
            }}
          />
        </div>
        <h1>Opening FinSage Commerce…</h1>
        <p>
          Verifying your FinSage session, company workspace and Commerce
          authorization.
        </p>
      </div>
    </div>
  );
}

function GateActions({ onSignIn = true, retry }) {
  return (
    <>
      {retry && (
        <button className="btn" onClick={() => window.location.reload()}>
          Try again
        </button>
      )}
      {onSignIn && (
        <a className="btn primary" href={SIGNIN_URL} style={{ textDecoration: "none" }}>
          <LogIn size={15} /> {SIGNIN_LABEL}
        </a>
      )}
    </>
  );
}

export default function App() {
  const { status, company, companyId, deniedReason } = useCommerce();

  if (status === "booting") {
    return <Booting />;
  }

  if (status === "error") {
    return (
      <GateCard
        icon={<ShieldAlert size={26} />}
        title="Commerce service unreachable"
        body={
          deniedReason ||
          "The Commerce backend could not be reached. Verify the API server is running and reload."
        }
        actions={<GateActions retry onSignIn={false} />}
      />
    );
  }

  if (status === "unauthenticated") {
    return (
      <GateCard
        icon={<LogIn size={26} />}
        title="FinSage sign-in required"
        body={
          <>
            We could not verify your FinSage session. Open Commerce from the
            FinSage launcher, or sign in to FinSage first and try again.
          </>
        }
        actions={<GateActions />}
      />
    );
  }

  if (status === "not_retail") {
    return (
      <GateCard
        icon={<Store size={26} />}
        title="Commerce is for retail companies"
        body={
          <>
            FinSage Commerce is available to retail companies only — Brick &amp;
            Mortar Retail, E-commerce Retail and Retail &amp; Wholesale
            businesses.{" "}
            {company?.industry
              ? `“${company.name || "This company"}” is registered as ${company.industry}`
              : "This company is not registered as a retail business"}
            , so the Commerce workspace stays locked. Other FinSage applications
            remain available as usual.
          </>
        }
        actions={
          <a className="btn primary" href="/" style={{ textDecoration: "none" }}>
            Back to FinSage
          </a>
        }
      />
    );
  }

  if (status === "company_unavailable") {
    return (
      <GateCard
        icon={<Building2 size={26} />}
        title="Company workspace unavailable"
        body={
          <>
            {(deniedReason ||
              "This company was not found or is inactive in FinSage.").replace(
              /\s*[.!?]*\s*$/,
              ".",
            )}{" "}
            {companyId ? (
              <>
                Your FinSage session resolves to company{" "}
                <b style={{ color: "var(--text)" }}>#{companyId}</b>, but the
                Commerce authorization check found no active company record
                for it on the server. The session itself is valid — this is a
                company setup issue, not a sign-in problem.
              </>
            ) : (
              "The Commerce authorization check found no active company record for your session."
            )}{" "}
            Ask a FinSage administrator to verify the company record
            (Companies → activate) or switch your active company, then try
            again.
          </>
        }
        actions={<GateActions retry onSignIn={false} />}
      />
    );
  }

  if (status === "denied") {
    return (
      <GateCard
        icon={<ShieldAlert size={26} />}
        title="Not authorised for Commerce"
        body={
          deniedReason ||
          "Your FinSage account does not have a Commerce role for this company. Ask a company administrator to grant you access under Commerce → Users & Access."
        }
        actions={<GateActions retry />}
      />
    );
  }

  return (
    <Shell>
      <Routes>
        <Route path="/" element={<Overview />} />
        <Route path="/orders" element={<Orders />} />
        <Route path="/catalogue" element={<Catalogue />} />
        <Route path="/inventory" element={<Inventory />} />
        <Route path="/inventory/items" element={<StockItems />} />
        <Route path="/inventory/movements" element={<Movements />} />
        <Route path="/inventory/stocktake" element={<Stocktake />} />
        <Route path="/channels" element={<Channels />} />
        <Route path="/channels/sync-monitor" element={<SyncMonitor />} />
        <Route path="/channels/webhooks" element={<WebhookEvents />} />
        <Route path="/fulfilment" element={<Fulfilment />} />
        <Route path="/fulfilment/returns" element={<Returns />} />
        <Route path="/pricing" element={<Pricing />} />
        <Route path="/settlements" element={<Settlements />} />
        <Route path="/finance/fees" element={<Fees />} />
        <Route path="/finance/reconciliation" element={<Reconciliation />} />
        <Route path="/finance/profitability" element={<Profitability />} />
        <Route path="/analytics" element={<Analytics />} />
        <Route path="/automation" element={<Automation />} />
        <Route path="/access" element={<Access />} />
        <Route path="/settings" element={<Settings />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </Shell>
  );
}
