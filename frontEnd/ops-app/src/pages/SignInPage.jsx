
import {useState, useEffect, useRef} from "react";
import {ArrowLeft,Eye,EyeOff,LockKeyhole,Sparkles,ShieldCheck} from "lucide-react";
import {useNavigate, useLocation} from "react-router-dom";
import {
  authApi,opsApi,setSession,setAccessLevel,toRouterPath,
  hasPageAccess,firstAccessiblePath,updateAccessCache,
} from "../api/api";

export default function SignInPage(){
  const nav=useNavigate();
  const location = useLocation();
  const [email,setEmail]=useState("");
  const [password,setPassword]=useState("");
  const [show,setShow]=useState(false);
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);

  // Sign-in verification code (OTP) step. Only shown when the backend
  // answers the Nexus signin with {otp_required:true,challenge_id} —
  // i.e. the user enabled it in Settings > My account > Security
  // (default OFF, FinSage Nexus ships unticked).
  const [challenge,setChallenge]=useState(null);
  const [code,setCode]=useState("");
  const [otpError,setOtpError]=useState("");
  const [verifying,setVerifying]=useState(false);
  const [resending,setResending]=useState(false);
  const [resendIn,setResendIn]=useState(0);
  const otpInputRef=useRef(null);

  // TEMPORARY PASSWORD (first sign-in) FLOW
  //
  // Batch-onboarded employees receive a temporary password. The
  // backend flags their account force_password_change, so their
  // signin answer carries password_expired:true — after the email
  // verification code they MUST set their own password here, and the
  // same call finalizes their session.
  const [passwordExpired,setPasswordExpired]=useState(false);
  const [newPassword,setNewPassword]=useState("");
  const [confirmNewPassword,setConfirmNewPassword]=useState("");
  const [showNew,setShowNew]=useState(false);

  // Check for next parameter in URL (from token expiration redirect)
  useEffect(() => {
    const params = new URLSearchParams(location.search);
    const nextParam = params.get("next");
    if (nextParam) {
      // Store the intended destination for redirect after signin.
      // toRouterPath strips a stale "/ops"/"/app" mount prefix (older
      // builds stored the full pathname), keeping the value relative
      // to the router basename.
      localStorage.setItem("ops:intended_destination", toRouterPath(nextParam));
    }
  }, [location.search]);

  // Resend countdown for the verification code.
  useEffect(() => {
    if(!challenge||resendIn<=0) return;
    const t=setTimeout(()=>setResendIn(v=>v-1),1000);
    return ()=>clearTimeout(t);
  },[challenge,resendIn]);

  useEffect(() => {
    if(challenge&&otpInputRef.current) otpInputRef.current.focus();
  },[challenge]);

  async function completeSignin(data){
    const token=data.token;
    const companyId=
      data.user?.primary_company_id ||
      data.user?.company_id;

    if(!token)
      throw new Error("No authentication token returned.");

    if(!companyId)
      throw new Error("No primary company is linked to this account.");

    setSession(token,companyId);

    const ctx=await opsApi.session(companyId);

    // Persist the access level resolved by the backend ("full" or
    // "self_service") so route guards and the sidenav can filter what
    // this user may see.
    setAccessLevel(ctx?.ops_access_level || "full");

    // Persist the page-access map (nav + permissions) resolved by the
    // backend, so the sidebar hides every page this member cannot
    // open and the landing lands on a page they CAN open.
    updateAccessCache(ctx);

    // Check for intended destination from token expiration
    const intendedDest = localStorage.getItem("ops:intended_destination");
    if (intendedDest) {
      localStorage.removeItem("ops:intended_destination");
      // Only honour the intended destination when this member may
      // actually open it.
      const destPath=toRouterPath(intendedDest);
      const destPage=pageKeyForPath(destPath);
      if(!destPage||hasPageAccess(ctx,destPage)){
        nav(destPath,{replace:true});
        return;
      }
    }

    // Self-service members only see HR self-service, Requests and My
    // Account — land them on their Requests page instead of the
    // full-access overview dashboard or the setup wizard.
    if(ctx?.ops_access_level==="self_service"){
      nav("/requests",{replace:true});
      return;
    }

    // Setup incomplete AND this profile may open the setup wizard ->
    // finish setup first. A profile WITHOUT setup access (e.g. an
    // admin/super user whose configuration excludes it) is never sent
    // to a page that would 403 them — that was the stuck-on-loading
    // bug right after sign-in.
    if(ctx?.settings?.setup_completed===false && hasPageAccess(ctx,"setup")){
      nav("/setup",{replace:true});
      return;
    }

    nav(firstAccessiblePath(ctx),{replace:true});
  }

  // Minimal URL -> page key mapping for the intended-destination
  // permission check (matches the App.jsx route gates).
  function pageKeyForPath(path){
    const p=(path||"").split("?")[0];
    if(p==="/") return "dashboard";
    if(p.startsWith("/setup")) return "setup";
    if(p.startsWith("/people")||p.startsWith("/settings/users")) return "people";
    if(p.startsWith("/requests")) return "requests";
    if(p.startsWith("/approvals")) return "approvals";
    if(p.startsWith("/budget")) return "budget";
    if(p.startsWith("/procurement")||p.startsWith("/sourcing")||p.startsWith("/inquiries")) return "procurement";
    if(p.startsWith("/finance/payables/payment-vouchers")) return "finance_payment_vouchers";
    if(p.startsWith("/finance/payables")) return "finance_payables";
    if(p.startsWith("/finance/my-work")) return "finance_my_work";
    if(p.startsWith("/finance")) return "finance";
    if(p.startsWith("/inventory/warehouses")) return "warehouses";
    if(p.startsWith("/inventory/movements")) return "stock_movements";
    if(p.startsWith("/inventory/stocktake")) return "stocktake";
    if(p.startsWith("/inventory")) return "inventory";
    if(p.startsWith("/hr/directory")) return "hr_directory";
    if(p.startsWith("/hr/leave")) return "hr_leave";
    if(p.startsWith("/hr/attendance")) return "hr_attendance";
    if(p.startsWith("/hr/payroll")) return "hr_payroll";
    if(p.startsWith("/hr/self-service")) return "hr_self_service";
    if(p.startsWith("/hr")) return "hr";
    if(p.startsWith("/organisation")) return "organisation";
    if(p.startsWith("/governance")) return "governance";
    if(p.startsWith("/settings")) return "settings";
    return null;
  }

  async function submit(e){
    e.preventDefault();
    setError("");
    setBusy(true);

    try{
      const data=await authApi.signin(email,password);

      if(data.otp_required&&data.challenge_id){
        setChallenge(data.challenge_id);
        setPasswordExpired(data.password_expired===true);
        setCode("");
        setNewPassword("");
        setConfirmNewPassword("");
        setOtpError("");
        setResendIn(data.resend_after||60);
        return;
      }

      await completeSignin(data);

    }catch(err){
      if(err.status===403)
        setError("Your account does not currently have access to FinSage Nexus.");
      else
        setError(err.message||"Unable to sign in.");
    }finally{
      setBusy(false);
    }
  }

  async function verifyOtp(e){
    e.preventDefault();
    if(!challenge||!code.trim()) return;
    setOtpError("");
    setVerifying(true);

    try{
      if(passwordExpired){
        // First sign-in with a temporary password: verify the emailed
        // code and set the user's own password in one call.
        if(!newPassword||newPassword.length<8){
          setOtpError("Your new password must be at least 8 characters.");
          return;
        }
        if(newPassword!==confirmNewPassword){
          setOtpError("The two passwords do not match.");
          return;
        }

        const data=await authApi.forceChangePassword({
          challenge_id:challenge,
          code:code.trim(),
          newPassword,
        });

        setPasswordExpired(false);
        await completeSignin(data);
        return;
      }

      const data=await authApi.verifySigninOtp(challenge,code.trim());
      await completeSignin(data);
    }catch(err){
      setOtpError(err.message||"Could not verify the code.");
    }finally{
      setVerifying(false);
    }
  }

  async function resendOtp(){
    if(resendIn>0||resending) return;
    setResending(true);
    setOtpError("");

    try{
      // The backend has no separate resend endpoint; requesting a new
      // challenge re-runs the signin check. The 60-second limiter is
      // enforced server-side ("Please wait before requesting another
      // verification code.").
      const data=await authApi.signin(email,password);
      if(data.otp_required&&data.challenge_id){
        setChallenge(data.challenge_id);
        setPasswordExpired(data.password_expired===true);
        setResendIn(data.resend_after||60);
      }else if(data.token){
        // OTP flag was turned off between steps.
        setChallenge(null);
        await completeSignin(data);
      }
    }catch(err){
      setOtpError(err.message||"Could not resend the code.");
    }finally{
      setResending(false);
    }
  }

  if(challenge){
    return (
      <main className="auth-page">
        <section className="auth-brand">
          <div className="brand-mark"><Sparkles size={26}/></div>
          <div>
            <span className="eyebrow">FINSPHERE</span>
            <h1>Work flows better<br/>when everyone is aligned.</h1>
            <p>
              Requests, approvals, procurement and internal operations —
              connected to your financial system.
            </p>
          </div>

          <div className="auth-feature-card">
            <span className="status-dot"/>
            <div>
              <strong>FinSage Nexus</strong>
              <small>Internal Operations Workspace</small>
            </div>
          </div>
        </section>

        <section className="auth-panel">
          <a className="back-link" href="https://finspheresolutions.com">
            <ArrowLeft size={16}/> Home
          </a>

          <form className="auth-form" onSubmit={verifyOtp}>
            <div className="form-heading">
              <div className="mini-icon"><ShieldCheck size={20}/></div>
              <h2>
                {passwordExpired
                  ?"Set your new password"
                  :"Verify it's you"}
              </h2>
              <p>
                {passwordExpired
                  ?"Your account uses a temporary password. We emailed a 6-digit verification code to "
                  :"We emailed a 6-digit verification code to "}
                {" "}<strong>{email}</strong>
                {passwordExpired
                  ?". Enter the code and choose your own password to continue."
                  :". Enter it to continue."}
              </p>
            </div>

            <label>Verification code</label>
            <input
              ref={otpInputRef}
              type="text"
              inputMode="numeric"
              autoComplete="one-time-code"
              value={code}
              onChange={e=>setCode(e.target.value.replace(/\D/g,"").slice(0,6))}
              placeholder="••••••"
              required
            />

            {passwordExpired&&(
              <>
                <label>New password</label>
                <div className="password-field">
                  <input
                    type={showNew?"text":"password"}
                    value={newPassword}
                    onChange={e=>setNewPassword(e.target.value)}
                    autoComplete="new-password"
                    placeholder="At least 8 characters"
                    minLength={8}
                    required
                  />
                  <button type="button" onClick={()=>setShowNew(v=>!v)}>
                    {showNew?<EyeOff size={18}/>:<Eye size={18}/>}
                  </button>
                </div>

                <label>Confirm new password</label>
                <input
                  type="password"
                  value={confirmNewPassword}
                  onChange={e=>setConfirmNewPassword(e.target.value)}
                  autoComplete="new-password"
                  placeholder="Repeat your new password"
                  minLength={8}
                  required
                />
              </>
            )}

            {otpError&&<div className="alert error">{otpError}</div>}

            <button
              className="primary-btn wide"
              disabled={
                verifying||
                code.length<6||
                (passwordExpired&&
                  (!newPassword||newPassword.length<8))
              }
            >
              {verifying
                ?"Verifying..."
                :passwordExpired
                  ?"Verify and set password"
                  :"Verify and sign in"}
            </button>

            <button
              type="button"
              className="center-link"
              style={{background:"none",border:"none",cursor:"pointer"}}
              onClick={resendOtp}
              disabled={resendIn>0||resending}
            >
              {resending
                ?"Sending..."
                :resendIn>0
                  ?`Resend code in ${resendIn}s`
                  :"Resend code"}
            </button>

            <button
              type="button"
              className="center-link"
              style={{background:"none",border:"none",cursor:"pointer"}}
              onClick={()=>{setChallenge(null);setCode("");setOtpError("");setPasswordExpired(false);}}
            >
              Back to sign in
            </button>
          </form>
        </section>
      </main>
    );
  }

  return (
    <main className="auth-page">
      <section className="auth-brand">
        <div className="brand-mark"><Sparkles size={26}/></div>
        <div>
          <span className="eyebrow">FINSPHERE</span>
          <h1>Work flows better<br/>when everyone is aligned.</h1>
          <p>
            Requests, approvals, procurement and internal operations —
            connected to your financial system.
          </p>
        </div>

        <div className="auth-feature-card">
          <span className="status-dot"/>
          <div>
            <strong>FinSage Nexus</strong>
            <small>Internal Operations Workspace</small>
          </div>
        </div>
      </section>

      <section className="auth-panel">
        <a className="back-link" href="https://finspheresolutions.com">
          <ArrowLeft size={16}/> Home
        </a>

        <form className="auth-form" onSubmit={submit}>
          <div className="form-heading">
            <div className="mini-icon"><LockKeyhole size={20}/></div>
            <h2>Welcome back</h2>
            <p>Sign in to your FinSphere workspace.</p>
          </div>

          <label>Email address</label>
          <input
            type="email"
            value={email}
            onChange={e=>setEmail(e.target.value)}
            autoComplete="email"
            placeholder="you@company.com"
            required
          />

          <label>Password</label>
          <div className="password-field">
            <input
              type={show?"text":"password"}
              value={password}
              onChange={e=>setPassword(e.target.value)}
              autoComplete="current-password"
              placeholder="••••••••"
              required
            />
            <button type="button" onClick={()=>setShow(v=>!v)}>
              {show?<EyeOff size={18}/>:<Eye size={18}/>}
            </button>
          </div>

          {error&&<div className="alert error">{error}</div>}

          <button className="primary-btn wide" disabled={busy}>
            {busy?"Signing in...":"Sign in"}
          </button>

          <a className="center-link" href="/reset-request.html">
            Forgot password?
          </a>
        </form>
      </section>
    </main>
  );
}
