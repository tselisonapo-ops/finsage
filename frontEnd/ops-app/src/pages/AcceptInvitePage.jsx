import { useEffect, useState } from "react";
import { CheckCircle2, Sparkles, TriangleAlert, Mail, ShieldAlert } from "lucide-react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { authApi } from "../api/api";

// ============================================================
// ACCEPT INVITE  (FinSage Nexus / OPS)
// ------------------------------------------------------------
// The invitation email links here with ?token=... . The token is
// resolved against /api/auth/invite-info so the invitee sees WHO
// they are (email), for WHICH company and WHAT role before they
// create their credentials. Invalid / expired / already-used
// tokens get an explicit error state (with a precise message per
// backend error code) instead of a generic "token is incorrect"
// style failure after submit.
//
// NOTE: we deliberately do NOT auto-authenticate with the token
// returned by accept-invite. The accept response JWT may carry a
// different company context (primary employer) than the invited
// company, so the invitee must sign in normally to get a session
// bound to the right company — same behaviour as the standalone
// accept-invite.html page.
// ============================================================

const INVITE_ERROR_HINTS = {
  INVITE_TOKEN_MISSING:
    "This invite link is missing its token. Open the link exactly as it appears in your invitation email, or ask your administrator to resend the invitation.",
  INVITE_NOT_FOUND:
    "We could not find this invitation. The link may have been truncated by your email client, or the invite was created for a different app. Please ask your administrator to resend it.",
  INVITE_REVOKED:
    "This invitation was revoked by your organisation. Please ask your administrator to send a new invitation.",
  INVITE_USED:
    "This invitation has already been accepted. If that was you, simply sign in to continue — otherwise contact your administrator.",
  INVITE_EXPIRED:
    "This invitation has expired. Please ask your administrator to send a new invitation.",
};

function inviteErrorHint(error, fallback) {
  if (!error) return fallback || "Something went wrong. Please try again.";
  return (
    INVITE_ERROR_HINTS[error.code] ||
    error.message ||
    fallback ||
    "Something went wrong. Please try again."
  );
}

function formatDate(iso) {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleString(undefined, {
      year: "numeric",
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch (_) {
    return iso;
  }
}

export default function AcceptInvitePage() {
  const [params] = useSearchParams();
  const nav = useNavigate();
  const token = params.get("token") || "";

  const [invite, setInvite] = useState(null);
  const [lookup, setLookup] = useState(
    token ? "loading" : "missing" // loading | missing | invalid | ready
  );
  const [lookupError, setLookupError] = useState("");

  const [form, setForm] = useState({
    firstName: "",
    lastName: "",
    password: "",
    confirmPassword: ""
  });

  const [error, setError] = useState("");
  const [done, setDone] = useState(false);
  const [existingUser, setExistingUser] = useState(false);
  const [busy, setBusy] = useState(false);

  const set = (k, v) => setForm(x => ({ ...x, [k]: v }));

  // ── Resolve the invitation behind the email-link token ──
  useEffect(() => {
    if (!token) return;

    let cancelled = false;

    (async () => {
      try {
        const info = await authApi.inviteInfo(token);
        if (cancelled) return;
        setInvite(info);
        setLookup("ready");
      } catch (err) {
        if (cancelled) return;
        setLookupError(inviteErrorHint(err.data || err, "This invitation is not valid."));
        setLookup("invalid");
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [token]);

  async function submit(e) {
    e.preventDefault();

    if (form.password.length < 8) {
      setError("Password must be at least 8 characters.");
      return;
    }
    if (form.password !== form.confirmPassword) {
      setError("Passwords do not match.");
      return;
    }

    setBusy(true);
    setError("");

    try {
      const data = await authApi.acceptInvite({
        token,
        firstName: form.firstName.trim(),
        lastName: form.lastName.trim(),
        password: form.password,
        confirmPassword: form.confirmPassword
      });

      setExistingUser(Boolean(data?.existingUser));
      setDone(true);
    } catch (err) {
      setError(
        inviteErrorHint(err.data || err, "Could not accept invitation.")
      );
    } finally {
      setBusy(false);
    }
  }

  // ── Success screen: send the invitee to sign in ──
  if (done) {
    return (
      <main className="auth-page">
        <section className="auth-brand">
          <div className="brand-mark"><Sparkles /></div>
          <div>
            <span className="eyebrow">FinSage Nexus</span>
            <h1>{existingUser ? "Workspace linked." : "Welcome aboard."}</h1>
            <p>
              {existingUser
                ? "This company is now linked to your existing account."
                : "Your account is ready. Sign in to open your workspace."}
            </p>
          </div>
        </section>

        <section className="auth-panel">
          <div className="auth-form">
            <div className="form-heading">
              <h2>{existingUser ? "Invite accepted" : "Account created"}</h2>
              <p>One last step — sign in to continue.</p>
            </div>

            <div className="alert ok invite-success-note">
              <CheckCircle2 size={16} />
              <span>
                {invite?.email
                  ? <><strong>{invite.email}</strong> can now sign in to {invite.companyName || "your workspace"}.</>
                  : "You can now sign in to your workspace."}
              </span>
            </div>

            <button
              className="primary-btn wide"
              onClick={() => nav("/signin", { replace: true })}
            >
              Continue to sign in
            </button>
          </div>
        </section>
      </main>
    );
  }

  // ── No token in the link ──
  if (lookup === "missing") {
    return (
      <main className="auth-page">
        <section className="auth-brand">
          <div className="brand-mark"><Sparkles /></div>
          <div>
            <span className="eyebrow">FinSage Nexus</span>
            <h1>Invitation link incomplete.</h1>
            <p>This page needs the invitation link from your email.</p>
          </div>
        </section>

        <section className="auth-panel">
          <div className="auth-form">
            <div className="form-heading">
              <h2>Accept invitation</h2>
              <p>We could not find an invitation token in this link.</p>
            </div>

            <div className="alert error">
              <TriangleAlert size={16} />
              <span>
                Open the invitation email and click the “Accept invite”
                button, or ask your administrator to resend the invitation.
              </span>
            </div>

            <button
              className="primary-btn wide"
              onClick={() => nav("/signin", { replace: true })}
            >
              Go to sign in
            </button>
          </div>
        </section>
      </main>
    );
  }

  // ── Token invalid / used / expired / revoked ──
  if (lookup === "invalid") {
    return (
      <main className="auth-page">
        <section className="auth-brand">
          <div className="brand-mark"><Sparkles /></div>
          <div>
            <span className="eyebrow">FinSage Nexus</span>
            <h1>This invitation<br />can't be used.</h1>
            <p>The link may have expired or already been accepted.</p>
          </div>
        </section>

        <section className="auth-panel">
          <div className="auth-form">
            <div className="form-heading">
              <h2>Invitation problem</h2>
              <p>This invite link cannot be used right now.</p>
            </div>

            <div className="alert error">
              <TriangleAlert size={16} />
              <span>{lookupError || "This invitation link is not valid."}</span>
            </div>

            <button
              className="primary-btn wide"
              onClick={() => nav("/signin", { replace: true })}
            >
              Go to sign in
            </button>
          </div>
        </section>
      </main>
    );
  }

  // ── Ready (or still resolving) → the acceptance form ──
  return (
    <main className="auth-page">
      <section className="auth-brand">
        <div className="brand-mark"><Sparkles /></div>
        <div>
          <span className="eyebrow">FinSage Nexus</span>
          <h1>Your workspace<br />is ready for you.</h1>
          <p>Accept your invitation and join your organisation.</p>
        </div>

        <div className="auth-feature-card">
          <CheckCircle2 />
          <div>
            <strong>Secure invitation</strong>
            <small>Your access was assigned by your organisation.</small>
          </div>
        </div>
      </section>

      <section className="auth-panel">
        {lookup === "loading" ? (
          <div className="auth-form">
            <div className="form-heading">
              <h2>Checking your invitation…</h2>
              <p>Hold on while we verify your invitation link.</p>
            </div>
          </div>
        ) : (
          <form className="auth-form" onSubmit={submit}>
            <div className="form-heading">
              <h2>Accept invitation</h2>
              <p>Create your account details to continue.</p>
            </div>

            <div className="invite-meta">
              <div className="invite-meta-row">
                <Mail size={15} />
                <span>{invite?.email || "—"}</span>
              </div>
              <div className="invite-meta-row">
                <ShieldAlert size={15} />
                <strong>
                  {invite?.opsRoleCode
                    ? `${invite.opsRoleCode} · ${invite?.roleLabel || invite?.role || "Member"}`
                    : invite?.roleLabel || invite?.role || "Member"}
                </strong>
                {invite?.companyName && (
                  <span className="muted">at {invite.companyName}</span>
                )}
              </div>
              <div className="invite-meta-row">
                <span className="muted">
                  {invite?.product === "ops"
                    ? "FinSage Nexus (operations)"
                    : "FinSage"}
                  {" · "}expires {formatDate(invite?.expiresAt)}
                </span>
              </div>
            </div>

            <div className="two-col">
              <div>
                <label>First name</label>
                <input value={form.firstName}
                  required
                  onChange={e => set("firstName", e.target.value)} />
              </div>

              <div>
                <label>Last name</label>
                <input value={form.lastName}
                  required
                  onChange={e => set("lastName", e.target.value)} />
              </div>
            </div>

            <label>Password</label>
            <input type="password"
              value={form.password}
              required
              minLength={8}
              onChange={e => set("password", e.target.value)}
              placeholder="At least 8 characters" />

            <label>Confirm password</label>
            <input type="password"
              value={form.confirmPassword}
              required
              minLength={8}
              onChange={e => set("confirmPassword", e.target.value)} />

            {error && <div className="alert error">{error}</div>}

            <button className="primary-btn wide" disabled={busy}>
              {busy ? "Joining workspace..." : "Accept invitation"}
            </button>

            <small className="invite-footnote">
              Already have a FinSage account? Accepting simply links this
              company to your existing sign-in.
            </small>
          </form>
        )}
      </section>
    </main>
  );
}
