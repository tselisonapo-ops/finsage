import React, { useEffect, useState } from "react";
import axios from "axios";

function PhaseHR() {
  const [hrFeatures, setHrFeatures] = useState([
    { name: "Employee Self-Service", status: "active", description: "View personal details, submit leave requests, clock in/out" },
    { name: "Leave Management", status: "active", description: "Submit and track leave requests, view entitlements" },
    { name: "Attendance Tracking", status: "active", description: "Clock-in/out, attendance records, corrections" },
    { name: "Payslip Viewing", status: "pending", description: "View payslips (when payroll access enabled)" },
    { name: "Contact Updates", status: "active", description: "Update permitted contact details" },
    { name: "Manager Scoping", status: "pending", description: "Managers see only their reporting scope employees" },
  ]);
  const { customer_id, company_id } = window.cowork || {};
  
  useEffect(() => {
    // Could fetch HR status from backend
    const activeCount = hrFeatures.filter(f => f.status === "active").length;
    console.log(`HR Features: ${activeCount}/${hrFeatures.length} active`);
  }, [company_id]);
  
  return (
    <div className="phase-hr">
      <h2>HR Implementation (Phase 2)</h2>
      <div className="hr-features">
        {hrFeatures.map((feature, i) => (
          <div key={i} className={`hr-feature ${feature.status}`}>
            <span className="feature-name">{feature.name}</span>
            <span className="feature-desc">{feature.description}</span>
            <span className="feature-status {feature.status}">{feature.status}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

export default PhaseHR;
