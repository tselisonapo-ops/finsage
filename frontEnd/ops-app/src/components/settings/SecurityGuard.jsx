
import {useEffect,useState,useRef} from "react";
import {LockKeyhole,ShieldCheck} from "lucide-react";
import {
  getCompanyId,
  opsApi,
  startIdleLockWatch,
  stopIdleLockWatch,
  isSessionLocked,
  markSessionUnlocked,
} from "../../api/api";

// SecurityGuard (FinSage Nexus)
//
// Mounts the idle session-lock engine for the signed-in user, but ONLY
// when they ticked "Lock my session when I'm idle" in Settings >
// My account > Security (per-user flag, DEFAULT OFF — nothing locks
// unless the user opted in). While locked, a full-screen overlay asks
// for a session_unlock verification code emailed to the user.
export default function SecurityGuard(){
  const [checking,setChecking]=useState(true);
  const [lockEnabled,setEnabled]=useState(false);
  const [locked,setLocked]=useState(()=>isSessionLocked());
  const [minutes,setMinutes]=useState(10);
  const [companyId,setCompanyId]=useState(getCompanyId());

  useEffect(()=>{
    let alive=true;

    async function load(){
      const cid=getCompanyId();
      setCompanyId(cid);
      if(!cid){
        setChecking(false);
        return;
      }
      try{
        const prefs=await opsApi.securityPreferences(cid);
        if(!alive) return;
        setEnabled(!!prefs.session_lock_enabled);
        setMinutes(prefs.idle_lock_minutes||10);
        setLocked(isSessionLocked());
      }catch{
        // Prefs unavailable -> behave exactly like "feature off".
        if(alive) setEnabled(false);
      }finally{
        if(alive) setChecking(false);
      }
    }

    load();
    return ()=>{alive=false;};
  },[]);

  // Re-check prefs whenever the user navigates back to the app after
  // changing settings (settings save writes through opsApi in the same
  // tab, so a light poll keeps this simple).
  useEffect(()=>{
    if(!lockEnabled) return;
    const t=setInterval(()=>{
      const cid=getCompanyId();
      if(!cid) return;
      opsApi.securityPreferences(cid)
        .then(p=>{
          setEnabled(!!p.session_lock_enabled);
          setMinutes(p.idle_lock_minutes||10);
        })
        .catch(()=>{});
    },60000);
    return ()=>clearInterval(t);
  },[lockEnabled]);

  useEffect(()=>{
    if(!lockEnabled){
      stopIdleLockWatch();
      return;
    }
    startIdleLockWatch({
      minutes,
      onLock:()=>setLocked(true),
    });
    return ()=>stopIdleLockWatch();
  },[lockEnabled,minutes]);

  if(!lockEnabled) return null;
  if(!locked) return null;

  return (
    <SessionLockOverlay
      companyId={companyId}
      onUnlocked={()=>{
        markSessionUnlocked();
        setLocked(false);
      }}
    />
  );
}

function SessionLockOverlay({companyId,onUnlocked}){
  const [challenge,setChallenge]=useState(null);
  const [code,setCode]=useState("");
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [sent,setSent]=useState(false);
  const [resendIn,setResendIn]=useState(0);
  const inputRef=useRef(null);

  useEffect(()=>{
    if(resendIn<=0) return;
    const t=setTimeout(()=>setResendIn(v=>v-1),1000);
    return ()=>clearTimeout(t);
  },[resendIn]);

  async function sendCode(){
    setBusy(true);
    setError("");
    try{
      const data=await opsApi.requestSecurityOtp(companyId,"session_unlock");
      setChallenge(data.challenge_id);
      setSent(true);
      setResendIn(data.resend_after||60);
      setTimeout(()=>inputRef.current?.focus(),0);
    }catch(err){
      setError(err.message||"Could not send the verification code.");
    }finally{
      setBusy(false);
    }
  }

  async function unlock(e){
    e.preventDefault();
    if(!challenge||!code.trim()) return;
    setBusy(true);
    setError("");
    try{
      await opsApi.verifySecurityOtp(companyId,challenge,code.trim());
      onUnlocked();
    }catch(err){
      setError(err.message||"Invalid or expired verification code.");
    }finally{
      setBusy(false);
    }
  }

  return (
    <div style={{
      position:"fixed",
      inset:0,
      zIndex:9999,
      background:"rgba(15,23,42,0.94)",
      color:"#f8fafc",
      display:"flex",
      alignItems:"center",
      justifyContent:"center",
      padding:24,
    }}>
      <div style={{
        maxWidth:420,
        width:"100%",
        background:"#ffffff",
        color:"#0f172a",
        borderRadius:14,
        padding:28,
        boxShadow:"0 24px 60px rgba(2,6,23,0.45)",
      }}>
        <div style={{display:"flex",alignItems:"center",gap:10,marginBottom:14}}>
          <LockKeyhole size={22}/>
          <h2 style={{margin:0,fontSize:20}}>Session locked</h2>
        </div>

        {!sent?(
          <>
            <p style={{marginTop:0,color:"#475569"}}>
              Your session was locked after {""}
              being idle. Verify it's you to unlock — we'll email you a
              6-digit code.
            </p>
            {error&&<div className="alert error">{error}</div>}
            <button
              className="primary-btn wide"
              style={{width:"100%",marginTop:10}}
              onClick={sendCode}
              disabled={busy}
            >
              {busy?"Sending...":"Email me a verification code"}
            </button>
          </>
        ):(
          <form onSubmit={unlock}>
            <p style={{marginTop:0,color:"#475569"}}>
              Enter the 6-digit code we just emailed you to unlock the
              session.
            </p>
            <input
              ref={inputRef}
              type="text"
              inputMode="numeric"
              autoComplete="one-time-code"
              value={code}
              onChange={e=>setCode(e.target.value.replace(/\D/g,"").slice(0,6))}
              placeholder="••••••"
              maxLength={6}
              required
              style={{width:"100%",marginBottom:10}}
            />
            {error&&<div className="alert error">{error}</div>}
            <button
              className="primary-btn wide"
              style={{width:"100%"}}
              disabled={busy||code.length<6}
            >
              {busy?"Verifying...":"Unlock session"}
            </button>
            <button
              type="button"
              className="center-link"
              style={{display:"block",margin:"10px auto 0",background:"none",border:"none",cursor:"pointer"}}
              onClick={sendCode}
              disabled={busy||resendIn>0}
            >
              {resendIn>0?`Resend code in ${resendIn}s`:"Resend code"}
            </button>
          </form>
        )}

        <p style={{marginTop:16,marginBottom:0,fontSize:12,color:"#94a3b8",display:"flex",gap:6,alignItems:"center"}}>
          <ShieldCheck size={13}/>
          FinSage Nexus session lock — you can turn this off in Settings
          after unlocking.
        </p>
      </div>
    </div>
  );
}
