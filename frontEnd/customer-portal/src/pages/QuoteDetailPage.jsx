
import React, { useEffect, useState } from "react";
import axios from "axios";
import { Link, useParams } from "react-router-dom";

export default function QuoteDetailPage() {
  const { quoteId } = useParams();
  const companyId = localStorage.getItem("customer_company_id");
  const token = localStorage.getItem("customer_token");

  const [quote, setQuote] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [accepting, setAccepting] = useState(false);

  const apiUrl =
    `/api/companies/${companyId}/customer-portal/quotations/${quoteId}`;

  const headers = { Authorization: `Bearer ${token}` };

  const loadQuote = async () => {
    try {
      setLoading(true);
      const response = await axios.get(apiUrl, { headers });
      setQuote(response.data);
    } catch (err) {
      setError(err.response?.data?.error || "Unable to load quotation.");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadQuote();
  }, [quoteId, companyId]);

  const acceptQuote = async () => {
    if (!window.confirm("Are you sure you want to accept this quotation?")) {
      return;
    }

    try {
      setAccepting(true);
      setError("");

      await axios.post(`${apiUrl}/accept`, {}, { headers });

      await loadQuote();
      window.alert("Your quotation acceptance has been submitted.");
    } catch (err) {
      setError(
        err.response?.data?.error || "Unable to accept this quotation."
      );
    } finally {
      setAccepting(false);
    }
  };

  if (loading) return <p>Loading quotation...</p>;
  if (error && !quote) return <p>{error}</p>;
  if (!quote) return <p>Quotation not found.</p>;

  return (
    <div className="quote-detail">
      <h2>Quotation #{quote.number || quote.id}</h2>

      {error && <p className="error">{error}</p>}

      <p>Status: {quote.status}</p>
      <p>
        Date: {quote.quotation_date
          ? new Date(quote.quotation_date).toLocaleDateString()
          : "N/A"}
      </p>
      <p>
        Valid Until: {quote.valid_until
          ? new Date(quote.valid_until).toLocaleDateString()
          : "N/A"}
      </p>
      <p>
        Total: {Number(quote.total_amount || 0).toFixed(2)}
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
          {(quote.lines || []).map((line) => (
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
        <Link to="/quotations">Back to Quotations</Link>

        {["issued", "draft"].includes(String(quote.status).toLowerCase()) && (
          <button onClick={acceptQuote} disabled={accepting}>
            {accepting ? "Submitting..." : "Accept Quotation"}
          </button>
        )}
      </div>
    </div>
  );
}
