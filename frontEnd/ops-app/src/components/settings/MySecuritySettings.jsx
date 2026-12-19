
import {useEffect,useState} from "react";
import {getCompanyId,opsApi} from "../../api/api";

// My Security (FinSage Nexus) — per-user, DEFAULT OFF.
//
// Mirrors the FinSage Accounting security preferences but with its own
// Nexus-only flags (ops_* columns on public.users), so ticking a box
// here never changes what the accounting app does at its signin. Both
// toggles start unticked: the backend returns otp_enabled=false and
// session_lock_enabled=false until the user opts in.
export default function MySecuritySettings(){
  const companyId=getCompanyId();

  const [prefs,setPrefs]=useState(null);
  const [draft,setDraft]=useState(null);
  const [loading,setLoading]=useState(true);
  const [saving,setSaving]=useState(false);
  const [message,setMessage]=useState("");
  const [error,setError]=useState("");

  // "Send a test verification code" mini-flow: proves email delivery
  // and the verification pipeline before the user relies on it at
  // sign-in or on the idle lock screen.
  const [testChallenge,setTestChallenge]=useState(null);
  const [testCode,setTestCode]=useState("");
  const [testState,setState]=useState(""); // "", "sent", "verified", "failed"
  const [testBusy,setTestBusy]=useState(false);
  const [testError,setTestError]=useState("");
  const [testResendIn,setTestResendIn]=useState(0);

  useEffect(()=>{loadPrefs();},[]);

  useEffect(()=>{
    if(testResendIn<=0) return;
    const t=setTimeout(()=>setTestResendIn(v=>v-1),1000);
    return ()=>clearTimeout(t);
  },[testResendIn]);

  async function loadPrefs(){
    setLoading(true);
    setError("");
    try{
      const data=await opsApi.securityPreferences(companyId);
      setPrefs(data);
      setDraft({
        otp_enabled:!!data.otp_enabled,
        session_lock_enabled:!!data.session_lock_enabled,
        idle_lock_minutes:data.idle_lock_minutes||10,
      });
    }catch(err){
      setError(err.message||"Could not load security preferences.");
    }finally{
      setLoading(false);
    }
  }

  async function save(e){
    e.preventDefault();
    if(!draft) return;
    setSaving(true);
    setMessage("");
    setError("");

    try{
      const data=await opsApi.updateSecurityPreferences(companyId,{
        otp_enabled:draft.otp_enabled,
        session_lock_enabled:draft.session_lock_enabled,
        idle_lock_minutes:Number(draft.idle_lock_minutes)||10,
      });
      setPrefs(data);
      setDraft({
        otp_enabled:!!data.otp_enabled,
        session_lock_enabled:!!data.session_lock_enabled,
        idle_lock_minutes:data.idle_lock_minutes||10,
      });
      setMessage("Security preferences saved.");
    }catch(err){
      setError(err.message||"Could not save security preferences.");
    }finally{
      setSaving(false);
    }
  }

  async function sendTestCode(){
    setTestBusy(true);
    setTestError("");
    try{
      const data=await opsApi.requestSecurityOtp(companyId,"signin");
      setTestChallenge(data.challenge_id);
      setState("sent");
      setTestResendIn(data.resend_after||60);
    }catch(err){
      setTestError(err.message||"Could not send the verification code.");
    }finally{
      setTestBusy(false);
    }
  }

  async function verifyTestCode(e){
    e.preventDefault();
    if(!testChallenge||!testCode.trim()) return;
    setTestBusy(true);
    setTestError("");
    try{
      await opsApi.verifySecurityOtp(companyId,testChallenge,testCode.trim());
      setState("verified");
      setTestChallenge(null);
      setTestCode("");
    }catch(err){
      setTestError(err.message||"Invalid or expired verification code.");
    }finally{
      setTestBusy(false);
    }
  }

  if(loading){
    return <div className="settings-card">Loading security preferences...</div>;
  }

  if(!draft){
    return (
      <div className="settings-card">
        <div className="alert error">{error||"Security preferences unavailable."}</div>
      </div>
    );
  }

  return (
    <div className="company-profile-settings">

      <form className="settings-card" onSubmit={save}>
        <div className="settings-card-header">
          <div>
            <h3>Sign-in verification code (OTP)</h3>
            <p>
              When on, signing in to FinSage Nexus asks for a 6-digit code
              we email to your account's address before the session opens.
              Off by default.
            </p>
          </div>
        </div>

        <label className="settings-field" style={{display:"flex",gap:10,alignItems:"center"}}>
          <input
            type="checkbox"
            checked={draft.otp_enabled}
            onChange={e=>setDraft({...draft,otp_enabled:e.target.checked})}
          />
          <span>
            Require a sign-in verification code (OTP)
          </span>
        </label>

        <div className="settings-card-header" style={{marginTop:18}}>
          <div>
            <h3>Session lock (idle timeout)</h3>
            <p>
              When on, FinSage Nexus locks itself after the idle window and
              asks for a verification code to unlock. Off by default — your
              session stays open until you sign out or the server session
              expires.
            </p>
          </div>
        </div>

        <label className="settings-field" style={{display:"flex",gap:10,alignItems:"center"}}>
          <input
            type="checkbox"
            checked={draft.session_lock_enabled}
            onChange={e=>setDraft({...draft,session_lock_enabled:e.target.checked})}
          />
          <span>
            Lock my session when I'm idle
          </span>
        </label>

        {draft.session_lock_enabled&&(
          <label className="settings-field">
            <span>Idle window before the session locks</span>
            <select
              value={draft.idle_lock_minutes}
              onChange={e=>setDraft({...draft,idle_lock_minutes:e.target.value})}
            >
              {[5,10,15,20,30,60].map(m=>(
                <option key={m} value={m}>{m} minutes</option>
              ))}
            </select>
          </label>
        )}

        {message&&<div className="alert success">{message}</div>}
        {error&&<div className="alert error">{error}</div>}

        <div className="settings-actions">
          <button
            className="primary-btn"
            disabled={saving}
          >
            {saving?"Saving...":"Save security preferences"}
          </button>
        </div>
      </form>

      <div className="settings-card">
        <div className="settings-card-header">
          <div>
            <h3>Test your verification codes</h3>
            <p>
              Sends a real 6-digit code to your email and verifies it, so
              you can confirm delivery before relying on it at sign-in or
              on the lock screen.
            </p>
          </div>
        </div>

        {testState==="verified"&&(
          <div className="alert success">Code verified — email delivery works.</div>
        )}

        {testState!=="sent"&&testState!=="verified"&&(
          <div className="settings-actions">
            <button
              type="button"
              className="primary-btn"
              onClick={sendTestCode}
              disabled={testBusy||testResendIn>0}
            >
              {testBusy
                ?"Sending..."
                :testResendIn>0
                  ?`Resend available in ${testResendIn}s`
                  :"Send a test verification code"}
            </button>
          </div>
        )}

        {testState==="sent"&&(
          <form onSubmit={verifyTestCode}>
            <label className="settings-field">
              <span>Enter the code we emailed you</span>
              <input
                type="text"
                inputMode="numeric"
                autoComplete="one-time-code"
                value={testCode}
                onChange={e=>setTestCode(e.target.value.replace(/\D/g,"").slice(0,6))}
                placeholder="••••••"
                maxLength={6}
                required
              />
            </label>
            {testError&&<div className="alert error">{testError}</div>}
            <div className="settings-actions">
              <button className="primary-btn" disabled={testBusy||testCode.length<6}>
                {testBusy?"Verifying...":"Verify code"}
              </button>
              <button
                type="button"
                onClick={sendTestCode}
                disabled={testBusy||testResendIn>0}
              >
                {testResendIn>0?`Resend in ${testResendIn}s`:"Resend"}
              </button>
            </div>
          </form>
        )}
      </div>

    </div>
  );
}
