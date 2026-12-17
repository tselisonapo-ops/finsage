
import React, { useEffect, useState } from "react";
import axios from "axios";
import { Link, useParams } from "react-router-dom";

export default function InvoiceDetailPage() {
  const { invoiceId } = useParams();
  const companyId = localStorage.getItem("customer_company_id");
  const token = localStorage.getItem("customer_token");

  const [invoice, setInvoice] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    const loadInvoice = async () => {
      try {
        const response = await axios.get(
          `/api/companies/${companyId}/customer-portal/invoices/${invoiceId}`,
          {
            headers: { Authorization: `Bearer ${token}` }
          }
        );

        setInvoice(response.data);
      } catch (err) {
        setError(
          err.response?.data?.error || "Unable to load invoice."
        );
      } finally {
        setLoading(false);
      }
    };

    loadInvoice();
  }, [invoiceId, companyId, token]);

  if (loading) return <p>Loading invoice...</p>;
  if (error) return <p className="error">{error}</p>;
  if (!invoice) return <p>Invoice not found.</p>;

  return (
    <div className="invoice-detail">
      <h2>Invoice #{invoice.number || invoice.id}</h2>

      <p>Date: {invoice.invoice_date || "N/A"}</p>
      <p>Due Date: {invoice.due_date || "N/A"}</p>
      <p>Status: {invoice.status}</p>

      <p>Total: {Number(invoice.total_amount || 0).toFixed(2)}</p>
      <p>Paid: {Number(invoice.paid_amount || 0).toFixed(2)}</p>
      <p>
        Outstanding:{" "}
        {Number(invoice.outstanding_amount || 0).toFixed(2)}
      </p>

      <h3>Line Items</h3>

      <table>
        <thead>
          <tr>
            <th>Description</th>
            <th>Quantity</th>
            <th>Unit Price</th>
            <th>Total</th>
          </tr>
        </thead>
        <tbody>
          {(invoice.lines || []).map((line) => (
            <tr key={line.id}>
              <td>{line.description}</td>
              <td>{line.quantity}</td>
              <td>{Number(line.unit_price || 0).toFixed(2)}</td>
              <td>
                {(
                  Number(line.quantity || 0) *
                  Number(line.unit_price || 0)
                ).toFixed(2)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      <div>
        <Link to="/invoices">Back to Invoices</Link>
        <button onClick={() => window.print()}>Print Invoice</button>
      </div>
    </div>
  );
}
