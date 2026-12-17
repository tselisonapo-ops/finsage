import React, { useState, useEffect } from "react";
import axios from "axios";

function SignInPage() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const { company_id } = window.cowork || {};
  
  const handleSignIn = async () => {
    setLoading(true);
    setError("");
    try {
      const resp = await axios.post("/api/companies/" + company_id + "/customer-portal/signin", {
        email,
        password
      }, {
        headers: { "Content-Type": "application/json" }
      });
      localStorage.setItem("customer_token", resp.data.token);
      localStorage.setItem("customer_company_id", company_id);
      window.location.href = "/";
    } catch (err) {
      setError("Invalid email or password. Please try again.");
      console.error("Sign in error:", err);
    } finally {
      setLoading(false);
    }
  };
  
  return (
    <div className="signin-page">
      <h2>Customer Portal Sign In</h2>
      {error && <p className="error">{error}</p>}
      <form onSubmit={e => { e.preventDefault(); handleSignIn(); }}>
        <div className="form-group">
          <label>Email</label>
          <input 
            type="email" 
            value={email} 
            onChange={e => setEmail(e.target.value)} 
            required 
          />
        </div>
        <div className="form-group">
          <label>Password</label>
          <input 
            type="password" 
            value={password} 
            onChange={e => setPassword(e.target.value)} 
            required 
          />
        </div>
        <button type="submit" disabled={loading}>Sign In</button>
        {loading && <p>Signing in...</p>}
      </form>
      <p>Don't have an account? Contact your company administrator.</p>
    </div>
  );
}

export default SignInPage;
