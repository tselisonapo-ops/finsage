import React, { useEffect, useState } from "react";
import axios from "axios";

function DashboardPage() {
  const [quotations, setQuotations] = useState([]);
  const [purchaseOrders, setPurchaseOrders] = useState([]);
  const [invoices, setInvoices] = useState([]);
  const [statement, setStatement] = useState(null);
  const [loading, setLoading] = useState(true);
  const { customer_id, company_id } = window.cowork || {};
  
  useEffect(() => {
    const loadData = async () => {
      setLoading(true);
      try {
        // Fetch quotations
        const quotesResp = await axios.get(`/api/companies/${company_id}/customer-portal/quotations`, {
          headers: { Authorization: `Bearer ${localStorage.getItem("customer_token")}` }
        });
        setQuotations(quotesResp.data.quotations || []);
        
        // Fetch purchase orders
        const posResp = await axios.get(`/api/companies/${company_id}/customer-portal/purchase-orders`, {
          headers: { Authorization: `Bearer ${localStorage.getItem("customer_token")}` }
        });
        setPurchaseOrders(posResp.data.purchase_orders || []);
        
        // Fetch invoices
        const invoicesResp = await axios.get(`/api/companies/${company_id}/customer-portal/invoices`, {
          headers: { Authorization: `Bearer ${localStorage.getItem("customer_token")}` }
        });
        setInvoices(invoicesResp.data.invoices || []);
        
        // Fetch statement
        const stmtResp = await axios.get(`/api/companies/${company_id}/customer-portal/statement`, {
          headers: { Authorization: `Bearer ${localStorage.getItem("customer_token")}` },
          params: { from: new Date().setMonth(new Date().getMonth() - 12), to: new Date().toISOString().split('T')[0] }
        });
        setStatement(stmtResp.data.statement || null);
      } catch (error) {
        console.error("Failed to load dashboard data:", error);
      } finally {
        setLoading(false);
      }
    };
    
    loadData();
  }, [company_id]);
  
  if (loading) {
    return <div>Loading...</div>;
  }
  
  return (
    <div className="dashboard">
      <h2>Customer Dashboard</h2>
      <div className="grid">
        <div className="card">
          <h3>Quotations</h3>
          <p>{quotations.length} active</p>
        </div>
        <div className="card">
          <h3>Purchase Orders</h3>
          <p>{purchaseOrders.length} active</p>
        </div>
        <div className="card">
          <h3>Invoices</h3>
          <p>{invoices.length} total</p>
        </div>
        <div className="card">
          <h3>Account Balance</h3>
          {statement ? (
            <p>Closing Balance: ${statement.closing_balance.toFixed(2)}</p>
          ) : (
            <p>No statement data available</p>
          )}
        </div>
      </div>
    </div>
  );
}

export default DashboardPage;
