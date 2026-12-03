import { useState, type FormEvent } from "react";
import { Navigate, useLocation } from "react-router-dom";
import { useAuth } from "../auth";
import { ErrorBox } from "../components/ui";
import { USE_MOCK } from "../api/admin";

// A01 관리자 로그인 (이형진 회원 API: POST /api/auth/tokens, ADMIN 역할만 통과)
export default function Login() {
  const { session, login } = useAuth();
  const loc = useLocation() as { state?: { from?: string } };
  const [id, setId] = useState("");
  const [pw, setPw] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<unknown>(null);

  if (session) return <Navigate to={loc.state?.from ?? "/dashboard"} replace />;

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setErr(null);
    try {
      await login(id.trim(), pw);
    } catch (x) {
      setErr(x);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="login-wrap">
      <form className="card login" onSubmit={submit}>
        <span className="brand">의료 답변 가드레일<small>관리자</small></span>
        <ErrorBox error={err} />
        <label className="field"><span>아이디</span>
          <input value={id} onChange={e => setId(e.target.value)} autoComplete="username" required /></label>
        <label className="field"><span>비밀번호</span>
          <input type="password" value={pw} onChange={e => setPw(e.target.value)} autoComplete="current-password" required /></label>
        <button className="btn primary" style={{ width: "100%" }} disabled={busy}>{busy ? "확인 중…" : "로그인"}</button>
        <p className="note">관리자 계정만 들어올 수 있습니다. 5번 틀리면 10분 동안 잠깁니다.
          {USE_MOCK && " (지금은 가짜 데이터: 아무 아이디·4자 이상 비밀번호)"}</p>
      </form>
    </div>
  );
}
