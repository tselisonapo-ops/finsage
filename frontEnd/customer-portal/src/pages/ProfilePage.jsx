
import React, { useEffect, useState } from "react";
import axios from "axios";

export default function ProfilePage() {
  const companyId = localStorage.getItem("customer_company_id");
  const token = localStorage.getItem("customer_token");

  const [profile, setProfile] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    const loadProfile = async () => {
      try {
        const response = await axios.get(
          `/api/companies/${companyId}/customer-portal/profile`,
          {
            headers: {
              Authorization: `Bearer ${token}`,
            },
          }
        );

        setProfile(response.data);
      } catch (err) {
        setError(
          err.response?.data?.error || "Unable to load customer profile."
        );
      } finally {
        setLoading(false);
      }
    };

    loadProfile();
  }, [companyId, token]);

  if (loading) return <p>Loading customer profile...</p>;
  if (error) return <p className="error">{error}</p>;
  if (!profile) return <p>Customer profile not found.</p>;

  const customer = profile.customer || {};
  const company = profile.company || {};
  const contacts = profile.contacts || customer.contacts || [];

  const Detail = ({ label, value }) => (
    <div className="profile-detail">
      <span>{label}</span>
      <strong>{value || "Not provided"}</strong>
    </div>
  );

  return (
    <div className="profile-page">
      <div className="page-header">
        <h2>My Profile</h2>
        <p>View your registered customer and company information.</p>
      </div>

      <section className="profile-section">
        <h3>Customer Information</h3>

        <div className="profile-grid">
          <Detail label="Customer Name" value={customer.name} />
          <Detail label="Email" value={customer.email} />
          <Detail label="Phone" value={customer.phone} />
          <Detail label="Country" value={customer.country} />
          <Detail label="Billing Address" value={customer.billing_address} />
          <Detail label="Shipping Address" value={customer.shipping_address} />
          <Detail label="Currency" value={customer.currency} />
          <Detail label="Payment Terms" value={customer.payment_terms} />
          <Detail label="Credit Limit" value={customer.credit_limit != null ? customer.credit_limit : "Not provided"} />
          <Detail label="Credit Status" value={customer.credit_status} />
        </div>
      </section>

      <section className="profile-section">
        <h3>Company Information</h3>

        <div className="profile-grid">
          <Detail label="Company Name" value={company.name} />
          <Detail label="Company Email" value={company.company_email} />
          <Detail label="Company Phone" value={company.company_phone} />
          <Detail label="Company Currency" value={company.currency} />
        </div>
      </section>

      <section className="profile-section">
        <h3>Contact Persons</h3>

        {contacts.length === 0 ? (
          <p>No additional contact persons have been registered.</p>
        ) : (
          <div className="table-responsive">
            <table>
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Email</th>
                  <th>Phone</th>
                  <th>Role</th>
                </tr>
              </thead>
              <tbody>
                {contacts.map((contact, index) => (
                  <tr key={contact.id || index}>
                    <td>{contact.name || contact.full_name || "-"}</td>
                    <td>{contact.email || "-"}</td>
                    <td>{contact.phone || "-"}</td>
                    <td>{contact.role || contact.position || "-"}</td>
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
