
import React, { useEffect, useMemo, useState } from "react";
import axios from "axios";
import { Link } from "react-router-dom";

const formatAmount = (amount, currency = "LSL") => {
  const value = Number(amount || 0);

  return new Intl.NumberFormat("en", {
    style: "currency",
    currency: currency || "LSL",
    minimumFractionDigits: 2,
  }).format(value);
};

const formatDate = (value) => {
  if (!value) return "—";

  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;

  return date.toLocaleDateString();
};

const getStatusClass = (status) => {
  const value = (status || "").toLowerCase();

  if (["paid", "settled"].includes(value)) return "paid";
  if (["overdue"].includes(value)) return "overdue";
  if (["draft"].includes(value)) return "draft";
  if (["cancelled", "void"].includes(value)) return "cancelled";

  return "pending";
};

export default function InvoicesPage() {
  const companyId = localStorage.getItem("customer_company_id");
  const token = localStorage.getItem("customer_token");

  const [invoices, setInvoices] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [filter, setFilter] = useState("all");
  const [search, setSearch] = useState("");

  useEffect(() => {
    let active = true;

    const loadInvoices = async () => {
      if (!companyId || !token) {
        setError("Your customer session is missing. Please sign in again.");
        setLoading(false);
        return;
      }

      try {
        setLoading(true);
        setError("");

        const response = await axios.get(
          `/api/companies/${companyId}/customer-portal/invoices`,
          {
            headers: {
              Authorization: `Bearer ${token}`,
            },
          }
        );

        if (active) {
          setInvoices(response.data.invoices || []);
        }
      } catch (err) {
        if (active) {
          setError(
            err.response?.data?.error ||
            "Unable to load your invoices. Please try again."
          );
        }
      } finally {
        if (active) setLoading(false);
      }
    };

    loadInvoices();

    return () => {
      active = false;
    };
  }, [companyId, token]);

  const filteredInvoices = useMemo(() => {
    return invoices.filter((invoice) => {
      const status = (invoice.status || "").toLowerCase();

      const matchesFilter =
        filter === "all" ||
        (filter === "outstanding" &&
          Number(invoice.outstanding_amount || 0) > 0) ||
        (filter === "paid" &&
          ["paid", "settled"].includes(status));

      const query = search.trim().toLowerCase();

      const matchesSearch =
        !query ||
        String(invoice.number || "").toLowerCase().includes(query) ||
        String(invoice.id).includes(query);

      return matchesFilter && matchesSearch;
    });
  }, [invoices, filter, search]);

  const totals = useMemo(() => {
    return invoices.reduce(
      (result, invoice) => {
        result.total += Number(invoice.total || 0);
        result.paid += Number(invoice.paid_amount || 0);
        result.outstanding += Number(invoice.outstanding_amount || 0);
        return result;
      },
      { total: 0, paid: 0, outstanding: 0 }
    );
  }, [invoices]);

  const currency = invoices[0]?.currency || "LSL";

  if (loading) {
    return <div className="invoices-loading">Loading your invoices...</div>;
  }

  return (
    <main className="customer-invoices">
      <header className="invoices-header">
        <div>
          <p className="invoices-eyebrow">ACCOUNT MANAGEMENT</p>
          <h1>Invoices</h1>
          <p>View your invoices, payment history and outstanding balances.</p>
        </div>
      </header>

      {error && (
        <div className="invoices-error" role="alert">
          {error}
        </div>
      )}

      {!error && (
        <>
          <section className="invoice-summary">
            <div className="invoice-summary-card">
              <span>Total invoiced</span>
              <strong>{formatAmount(totals.total, currency)}</strong>
            </div>

            <div className="invoice-summary-card">
              <span>Total paid</span>
              <strong>{formatAmount(totals.paid, currency)}</strong>
            </div>

            <div className="invoice-summary-card">
              <span>Outstanding</span>
              <strong>{formatAmount(totals.outstanding, currency)}</strong>
            </div>

            <div className="invoice-summary-card">
              <span>Invoices</span>
              <strong>{invoices.length}</strong>
            </div>
          </section>

          <section className="invoice-list-section">
            <div className="invoice-list-heading">
              <div>
                <h2>Invoice history</h2>
                <p>{filteredInvoices.length} invoice(s) found</p>
              </div>

              <input
                type="search"
                placeholder="Search invoice number..."
                value={search}
                onChange={(event) => setSearch(event.target.value)}
                aria-label="Search invoices"
              />
            </div>

            <nav className="invoice-filters" aria-label="Invoice filters">
              {[
                ["all", "All invoices"],
                ["outstanding", "Outstanding"],
                ["paid", "Paid"],
              ].map(([value, label]) => (
                <button
                  key={value}
                  type="button"
                  className={filter === value ? "active" : ""}
                  onClick={() => setFilter(value)}
                >
                  {label}
                </button>
              ))}
            </nav>

            {filteredInvoices.length === 0 ? (
              <div className="invoice-empty">
                <h3>No invoices found</h3>
                <p>
                  {invoices.length === 0
                    ? "Your invoices will appear here when they are issued."
                    : "Try changing your search or filter."}
                </p>
              </div>
            ) : (
              <div className="invoice-table-wrapper">
                <table className="invoice-table">
                  <thead>
                    <tr>
                      <th>Invoice</th>
                      <th>Invoice date</th>
                      <th>Due date</th>
                      <th>Status</th>
                      <th>Total</th>
                      <th>Paid</th>
                      <th>Outstanding</th>
                      <th></th>
                    </tr>
                  </thead>

                  <tbody>
                    {filteredInvoices.map((invoice) => (
                      <tr key={invoice.id}>
                        <td>
                          <strong>
                            {invoice.number || `INV-${invoice.id}`}
                          </strong>
                        </td>

                        <td>{formatDate(invoice.invoice_date)}</td>
                        <td>{formatDate(invoice.due_date)}</td>

                        <td>
                          <span
                            className={`invoice-status ${getStatusClass(
                              invoice.status
                            )}`}
                          >
                            {invoice.status || "Unknown"}
                          </span>
                        </td>

                        <td>
                          {formatAmount(invoice.total, invoice.currency)}
                        </td>

                        <td>
                          {formatAmount(
                            invoice.paid_amount,
                            invoice.currency
                          )}
                        </td>

                        <td>
                          <strong>
                            {formatAmount(
                              invoice.outstanding_amount,
                              invoice.currency
                            )}
                          </strong>
                        </td>

                        <td>
                          <Link
                            to={`/invoices/${invoice.id}`}
                            className="invoice-view-link"
                          >
                            View invoice →
                          </Link>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </>
      )}
    </main>
  );
}
