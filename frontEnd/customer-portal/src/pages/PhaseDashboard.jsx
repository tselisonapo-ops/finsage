import React, { useEffect, useState } from "react";
import axios from "axios";

function PhaseDashboard() {
  const [phases, setPhases] = useState([
    { name: "Phase 0: Architecture", status: "pending", description: "Assess existing permissions, approval stages, audit events" },
    { name: "Phase 1: Controls", status: "pending", description: "Build control checks, SOD validation, exception monitoring" },
    { name: "Phase 2: HR", status: "pending", description: "Employee records, leave policies, self-service" },
    { name: "Phase 3: Attendance", status: "pending", description: "Clock-in/out, attendance validation, payroll integration" },
    { name: "Phase 4: Portal MVP", status: "active", description: "Inquiries, quotations, POs, invoices, statements" },
    { name: "Phase 4.5: Fulfilment", status: "pending", description: "Sales order confirmation, dispatch, delivery, invoices" },
    { name: "Phase 5: Automation", status: "pending", description: "Automated alerts, advanced reporting, payment integration" },
  ]);
  const { customer_id, company_id } = window.cowork || {};
  
  useEffect(() => {
    const loadData = async () => {
      try {
        // Could fetch phase status from backend
        setPhases(prev => prev.map(p => ({
          ...p, status: p.name.includes("Phase 4") && !p.name.includes("Phase 4.5") && !p.name.includes("Phase 5") ? "active" : p.status
        })));
      } catch (error) {
        console.error("Failed to load phase status:", error);
      }
    };
    loadData();
  }, [company_id]);
  
  return (
    <div className="phase-dashboard">
      <h2>Implementation Phases</h2>
      <p>Current: {phases.find(p => p.status === "active")?.name || "None"}</p>
      <div className="phases-list">
        {phases.map((phase, i) => (
          <div key={i} className={`phase-item ${phase.status}`}>
            <span className="phase-number">{i + 1}</span>
            <div className="phase-info">
              <h3>{phase.name}</h3>
              <p>{phase.description}</p>
            </div>
            <span className="phase-status {phase.status}">{phase.status}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

export default PhaseDashboard;
