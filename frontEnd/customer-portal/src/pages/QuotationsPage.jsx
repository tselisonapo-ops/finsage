import React, { useEffect, useState } from "react";
import axios from "axios";

function QuotationsPage() {
  const [quotations, setQuotations] = useState([]);
  const { customer_id, company_id } = window.cowork || {};
  
  useEffect(() => {
    const loadData = async () => {
      try {
        const resp = await axios.get(`/api/companies/${company_id}/customer-portal/quotations`, {
          headers: { Authorization: `Bearer ${localStorage.getItem("customer_token")}` }
        });
        setQuotations(resp.data.quotations || []);
      } catch (error) {
        console.error("Failed to load quotations:", error);
      }
    };
    
    loadData();
  }, [company_id]);
  
  return (
    <div className="quotations-page">
      <h2>Quotations</h2>
      <div className="quotations-list">
        {quotations.map((q) => (
          <div key={q.id} className="quotation-card">
            <h3>{q.number || `Quote #${q.id}`}</h3>
            <p>Status: {q.status}</p>
            <p>Date: {q.quotation_date}</p>
            <p>Total: ${q.total?.toFixed(2) || "0.00"}</p>
            <a href={`/quotations/${q.id}`}>View Details</a>
          </div>
        ))}
      </div>
    </div>
  );
}

export default QuotationsPage;
