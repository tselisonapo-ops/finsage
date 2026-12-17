import React, { useEffect, useState } from "react";
import axios from "axios";

function PhaseControls() {
  const [controlFeatures, setControlFeatures] = useState([
    { name: "Transaction-Level Checks", status: "active", description: "Budget, authority, duplicate request validation" },
    { name: "Segregation of Duties", status: "active", description: "Action-level permissions, conflict prevention" },
    { name: "Exception Management", status: "active", description: "Override recording, audit trails, resolution tracking" },
    { name: "Automated Monitoring", status: "pending", description: "Exception alerts: split POs, duplicate invoices, etc." },
    { name: "Delegated Authority", status: "pending", description: "Configurable approval limits by dept, amount, currency" },
    { name: "Conflict Declarations", status: "pending", description: "COI declarations for procurement and customer transactions" },
  ]);
  const { customer_id, company_id } = window.cowork || {};
  
  useEffect(() => {
    console.log(`Control Features: ${controlFeatures.length} features configured`);
  }, [company_id]);
  
  return (
    <div className="phase-controls">
      <h2>Internal Controls (Phase 1)</h2>
      <div className="controls-features">
        {controlFeatures.map((feature, i) => (
          <div key={i} className={`control-feature ${feature.status}`}>
            <span className="control-name">{feature.name}</span>
            <span className="control-desc">{feature.description}</span>
            <span className="control-status {feature.status}">{feature.status}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

export default PhaseControls;
