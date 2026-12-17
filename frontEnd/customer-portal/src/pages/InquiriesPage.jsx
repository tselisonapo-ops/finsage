
import React, { useEffect, useState } from "react";
import axios from "axios";

export default function InquiriesPage() {
  const companyId = localStorage.getItem("customer_company_id");
  const token = localStorage.getItem("customer_token");

  const [inquiries, setInquiries] = useState([]);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");

  const [form, setForm] = useState({
    subject: "",
    message: "",
    category: "general",
    priority: "normal",
  });

  const api = `/api/companies/${companyId}/customer-portal/inquiries`;

  const loadInquiries = async () => {
    try {
      setError("");

      const response = await axios.get(api, {
        headers: { Authorization: `Bearer ${token}` },
      });

      setInquiries(response.data.inquiries || []);
    } catch (err) {
      setError(
        err.response?.data?.error || "Unable to load your inquiries."
      );
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadInquiries();
  }, []);

  const handleChange = (event) => {
    const { name, value } = event.target;

    setForm((previous) => ({
      ...previous,
      [name]: value,
    }));
  };

  const handleSubmit = async (event) => {
    event.preventDefault();

    setSubmitting(true);
    setError("");
    setSuccess("");

    try {
      await axios.post(api, form, {
        headers: {
          Authorization: `Bearer ${token}`,
          "Content-Type": "application/json",
        },
      });

      setSuccess("Your inquiry has been submitted successfully.");

      setForm({
        subject: "",
        message: "",
        category: "general",
        priority: "normal",
      });

      await loadInquiries();
    } catch (err) {
      setError(
        err.response?.data?.error || "Unable to submit your inquiry."
      );
    } finally {
      setSubmitting(false);
    }
  };

  const formatDate = (value) => {
    if (!value) return "-";

    const date = new Date(value);

    return Number.isNaN(date.getTime())
      ? value
      : date.toLocaleDateString();
  };

  return (
    <div className="inquiries-page">
      <div className="page-header">
        <h2>My Inquiries</h2>
        <p>Contact the company and track your submitted inquiries.</p>
      </div>

      {error && <p className="error">{error}</p>}
      {success && <p className="success">{success}</p>}

      <section className="inquiry-form-section">
        <h3>Submit a New Inquiry</h3>

        <form onSubmit={handleSubmit}>
          <div>
            <label>Subject</label>
            <input
              type="text"
              name="subject"
              value={form.subject}
              onChange={handleChange}
              placeholder="Enter inquiry subject"
              required
            />
          </div>

          <div>
            <label>Category</label>
            <select
              name="category"
              value={form.category}
              onChange={handleChange}
            >
              <option value="general">General</option>
              <option value="billing">Billing</option>
              <option value="payment">Payment</option>
              <option value="quotation">Quotation</option>
              <option value="purchase_order">Purchase Order</option>
              <option value="delivery">Delivery</option>
              <option value="complaint">Complaint</option>
              <option value="support">Support</option>
            </select>
          </div>

          <div>
            <label>Priority</label>
            <select
              name="priority"
              value={form.priority}
              onChange={handleChange}
            >
              <option value="low">Low</option>
              <option value="normal">Normal</option>
              <option value="high">High</option>
            </select>
          </div>

          <div>
            <label>Message</label>
            <textarea
              name="message"
              value={form.message}
              onChange={handleChange}
              placeholder="Describe your inquiry..."
              rows={5}
              required
            />
          </div>

          <button type="submit" disabled={submitting}>
            {submitting ? "Submitting..." : "Submit Inquiry"}
          </button>
        </form>
      </section>

      <section className="inquiry-list-section">
        <h3>Inquiry History</h3>

        {loading ? (
          <p>Loading inquiries...</p>
        ) : inquiries.length === 0 ? (
          <p>You have not submitted any inquiries yet.</p>
        ) : (
          <div className="table-responsive">
            <table>
              <thead>
                <tr>
                  <th>Reference</th>
                  <th>Subject</th>
                  <th>Category</th>
                  <th>Priority</th>
                  <th>Status</th>
                  <th>Date Submitted</th>
                </tr>
              </thead>

              <tbody>
                {inquiries.map((inquiry) => (
                  <tr key={inquiry.id}>
                    <td>#{inquiry.id}</td>
                    <td>{inquiry.subject}</td>
                    <td>{inquiry.category || "-"}</td>
                    <td>{inquiry.priority || "-"}</td>
                    <td>{inquiry.status || "-"}</td>
                    <td>{formatDate(inquiry.created_at)}</td>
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
