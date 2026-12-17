
import React, { useEffect, useState } from "react";
import axios from "axios";

export default function StatementPage() {
  const companyId = localStorage.getItem("customer_company_id");
  const token = localStorage.getItem("customer_token");

  const today = new Date();
  const defaultTo = today.toISOString().slice(0, 10);
  const start = new Date(today);
  start.setDate(start.getDate() - 365);
  const defaultFrom = start.toISOString().slice(0, 10);

  const [from, setFrom] = useState(defaultFrom);
  const [to, setTo] = useState(defaultTo);
  const [statement, setStatement] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const formatAmount = (amount) =>
    new Intl.NumberFormat("en", {
      style: "currency",
      currency: "LSL",
    }).format(Number(amount || 0));

  const loadStatement = async () => {
    setLoading(true);
    setError("");

    try {
      const response = await axios.get(
        `/api/companies/${companyId}/customer-portal/statement`,
        {
          headers: { Authorization: `Bearer ${token}` },
          params: { from, to },
        }
      );

      setStatement(response.data);
    } catch (err) {
      setError(
        err.response?.data?.error || "Unable to load your statement."
      );
      setStatement(null);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadStatement();
  }, []);

  const handleSubmit = (event) => {
    event.preventDefault();

    if (from > to) {
      setError("The start date cannot be after the end date.");
      return;
    }

    loadStatement();
  };

  return (
    <div className="statement-page">
      <div className="page-header">
        <h2>Account Statement</h2>
        <p>Review your account activity and outstanding balance.</p>
      </div>

      <form onSubmit={handleSubmit} className="statement-filters">
        <label>
          From
          <input
            type="date"
            value={from}
            onChange={(e) => setFrom(e.target.value)}
            required
          />
        </label>

        <label>
          To
          <input
            type="date"
            value={to}
            onChange={(e) => setTo(e.target.value)}
            required
          />
        </label>

        <button type="submit" disabled={loading}>
          {loading ? "Loading..." : "Generate Statement"}
        </button>
      </form>

      {error && <p className="error">{error}</p>}

      {loading && <p>Loading account statement...</p>}

      {!loading && statement && (
        <>
          <div className="statement-summary">
            <div>
              <span>Opening Balance</span>
              <strong>{formatAmount(statement.opening_balance)}</strong>
            </div>

            <div>
              <span>Total Invoices</span>
              <strong>{formatAmount(statement.total_invoices)}</strong>
            </div>

            <div>
              <span>Total Payments</span>
              <strong>{formatAmount(statement.total_paid)}</strong>
            </div>

            <div>
              <span>Closing Balance</span>
              <strong>{formatAmount(statement.closing_balance)}</strong>
            </div>
          </div>

          <div className="statement-period">
            <strong>Statement Period:</strong>{" "}
            {statement.period_from || from} to {statement.period_to || to}
          </div>

          <h3>Invoice Activity</h3>

          {(statement.invoices || []).length === 0 ? (
            <p>No invoice activity found for this period.</p>
          ) : (
            <div className="table-responsive">
              <table>
                <thead>
                  <tr>
                    <th>Invoice Number</th>
                    <th>Date</th>
                    <th>Due Date</th>
                    <th>Status</th>
                    <th>Total</th>
                    <th>Paid</th>
                    <th>Outstanding</th>
                  </tr>
                </thead>

                <tbody>
                  {statement.invoices.map((invoice, index) => (
                    <tr key={invoice.id || index}>
                      <td>{invoice.number || invoice.id}</td>
                      <td>{invoice.invoice_date || "-"}</td>
                      <td>{invoice.due_date || "-"}</td>
                      <td>{invoice.status || "-"}</td>
                      <td>{formatAmount(invoice.total_amount)}</td>
                      <td>{formatAmount(invoice.paid_amount)}</td>
                      <td>
                        {formatAmount(invoice.outstanding_amount)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <button type="button" onClick={() => window.print()}>
            Print Statement
          </button>
        </>
      )}
    </div>
  );
}
