
import React, { useEffect, useState } from "react";
import axios from "axios";
import { useSearchParams, useNavigate } from "react-router-dom";

export default function AcceptInvitePage() {
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();

  const token = searchParams.get("token");

  const [invite, setInvite] = useState(null);
  const [firstName, setFirstName] = useState("");
  const [lastName, setLastName] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    const loadInvite = async () => {
      if (!token) {
        setError("Invitation token is missing.");
        setLoading(false);
        return;
      }

      try {
        const response = await axios.get(
          `/api/customer-portal/invite/${encodeURIComponent(token)}`
        );

        setInvite(response.data.invite || response.data);
      } catch (err) {
        setError(
          err.response?.data?.error || "This invitation is invalid or expired."
        );
      } finally {
        setLoading(false);
      }
    };

    loadInvite();
  }, [token]);

  const handleSubmit = async (event) => {
    event.preventDefault();
    setError("");

    if (password.length < 8) {
      setError("Password must contain at least 8 characters.");
      return;
    }

    if (password !== confirmPassword) {
      setError("Passwords do not match.");
      return;
    }

    try {
      setSubmitting(true);

      const response = await axios.post(
        `/api/customer-portal/invite/${encodeURIComponent(token)}/accept`,
        {
          first_name: firstName,
          last_name: lastName,
          password
        }
      );

      if (response.data.token && response.data.company_id) {
        localStorage.setItem("customer_token", response.data.token);
        localStorage.setItem(
          "customer_company_id",
          response.data.company_id
        );

        navigate("/", { replace: true });
      } else {
        setError("Account created, but the sign-in session was not returned.");
      }
    } catch (err) {
      setError(
        err.response?.data?.error || "Unable to accept invitation."
      );
    } finally {
      setSubmitting(false);
    }
  };

  if (loading) return <p>Validating invitation...</p>;

  if (error && !invite) {
    return (
      <div className="invite-page">
        <h2>Invitation unavailable</h2>
        <p className="error">{error}</p>
        <button onClick={() => navigate("/signin")}>Go to Sign In</button>
      </div>
    );
  }

  return (
    <div className="invite-page">
      <h2>Complete Your Customer Portal Registration</h2>

      {error && <p className="error">{error}</p>}

      {invite && (
        <>
          <p>Email: {invite.email}</p>
          <p>Company: {invite.company_name || "Customer Portal"}</p>

          <form onSubmit={handleSubmit}>
            <label>First Name</label>
            <input
              value={firstName}
              onChange={(e) => setFirstName(e.target.value)}
              required
            />

            <label>Last Name</label>
            <input
              value={lastName}
              onChange={(e) => setLastName(e.target.value)}
              required
            />

            <label>Password</label>
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              minLength={8}
              required
            />

            <label>Confirm Password</label>
            <input
              type="password"
              value={confirmPassword}
              onChange={(e) => setConfirmPassword(e.target.value)}
              minLength={8}
              required
            />

            <button type="submit" disabled={submitting}>
              {submitting ? "Creating Account..." : "Accept Invitation"}
            </button>
          </form>
        </>
      )}
    </div>
  );
}
