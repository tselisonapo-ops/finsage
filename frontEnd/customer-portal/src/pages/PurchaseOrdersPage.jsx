
import React, { useEffect, useState } from "react";
import axios from "axios";

const API = (companyId) =>
  `/api/companies/${companyId}/customer-portal`;

export default function PurchaseOrdersPage() {
  const companyId = localStorage.getItem("customer_company_id");
  const token = localStorage.getItem("customer_token");

  const [purchaseOrders, setPurchaseOrders] = useState([]);
  const [quotations, setQuotations] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [success, setSuccess] = useState("");

  const [quoteId, setQuoteId] = useState("");
  const [poNo, setPoNo] = useState("");
  const [notes, setNotes] = useState("");

  const headers = {
    Authorization: `Bearer ${token}`,
  };

  const loadData = async () => {
    setLoading(true);
    setError("");

    try {
      const [poResponse, quoteResponse] = await Promise.all([
        axios.get(`${API(companyId)}/purchase-orders`, { headers }),
        axios.get(`${API(companyId)}/quotations`, { headers }),
      ]);

      setPurchaseOrders(
        poResponse.data.purchase_orders || []
      );

      setQuotations(
        quoteResponse.data.quotations || []
      );
    } catch (err) {
      setError(
        err.response?.data?.error ||
          "Unable to load purchase order information."
      );
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadData();
  }, [companyId, token]);

  const formatAmount = (amount, currency = "LSL") =>
    new Intl.NumberFormat("en", {
      style: "currency",
      currency: currency || "LSL",
    }).format(Number(amount || 0));

  const submitPurchaseOrder = async (event) => {
    event.preventDefault();

    setError("");
    setSuccess("");

    if (!quoteId || !poNo.trim()) {
      setError("Please select a quotation and enter your PO number.");
      return;
    }

    setSubmitting(true);

    try {
      const response = await axios.post(
        `${API(companyId)}/purchase-orders`,
        {
          quote_id: Number(quoteId),
          po_no: poNo.trim(),
          notes: notes.trim(),
        },
        { headers }
      );

      setSuccess(
        `Purchase order submitted successfully. Reference: ${response.data.purchase_order_id}. It is awaiting internal acceptance.`
      );

      setQuoteId("");
      setPoNo("");
      setNotes("");

      await loadData();
    } catch (err) {
      setError(
        err.response?.data?.error ||
          "Unable to submit purchase order."
      );
    } finally {
      setSubmitting(false);
    }
  };

  if (loading) {
    return <p>Loading purchase orders...</p>;
  }

  return (
    <div className="customer-purchase-orders">
      <div className="page-header">
        <div>
          <h2>Purchase Orders</h2>
          <p>
            Submit purchase orders against quotations and track
            the quotations available to you.
          </p>
        </div>

        <button onClick={loadData}>
          Refresh
        </button>
      </div>

      {error && (
        <div className="error" role="alert">
          {error}
        </div>
      )}

      {success && (
        <div className="success" role="status">
          {success}
        </div>
      )}

      <section className="po-submission">
        <h3>Submit a Purchase Order</h3>

        <p>
          Select an existing quotation and provide your purchase
          order reference. Submission is subject to internal
          confirmation by the supplier.
        </p>

        <form onSubmit={submitPurchaseOrder}>
          <div>
            <label htmlFor="quoteId">Quotation</label>

            <select
              id="quoteId"
              value={quoteId}
              onChange={(event) => setQuoteId(event.target.value)}
              required
            >
              <option value="">Select quotation</option>

              {quotations
                .filter((quote) =>
                  ["draft", "issued"].includes(
                    String(quote.status || "").toLowerCase()
                  )
                )
                .map((quote) => (
                  <option key={quote.id} value={quote.id}>
                    {quote.number || `Quote #${quote.id}`} —{" "}
                    {formatAmount(quote.total, quote.currency)}
                  </option>
                ))}
            </select>
          </div>

          <div>
            <label htmlFor="poNo">Your PO Number</label>

            <input
              id="poNo"
              type="text"
              value={poNo}
              onChange={(event) => setPoNo(event.target.value)}
              placeholder="e.g. PO-2026-001"
              required
            />
          </div>

          <div>
            <label htmlFor="poNotes">Notes (optional)</label>

            <textarea
              id="poNotes"
              value={notes}
              onChange={(event) => setNotes(event.target.value)}
              rows={3}
              placeholder="Additional instructions..."
            />
          </div>

          <button type="submit" disabled={submitting}>
            {submitting ? "Submitting..." : "Submit Purchase Order"}
          </button>
        </form>
      </section>

      <section className="po-list">
        <h3>Available Purchase Order References</h3>

        <p>
          These records currently represent quotations eligible
          for customer-side PO processing. They are not yet a
          dedicated purchase-order register.
        </p>

        {purchaseOrders.length === 0 ? (
          <p>No eligible quotations found.</p>
        ) : (
          <div className="table-responsive">
            <table>
              <thead>
                <tr>
                  <th>Reference</th>
                  <th>Date</th>
                  <th>Status</th>
                  <th>Total</th>
                </tr>
              </thead>

              <tbody>
                {purchaseOrders.map((po) => (
                  <tr key={po.id}>
                    <td>{po.number || `#${po.id}`}</td>
                    <td>{po.po_date || "N/A"}</td>
                    <td>{po.status || "N/A"}</td>
                    <td>
                      {formatAmount(po.total, po.currency)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
