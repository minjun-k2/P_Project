import { NavLink, Outlet } from "react-router-dom";
import { USE_MOCK } from "../api/admin";
import { useAuth } from "../auth";

// 메뉴 구성은 Figma 와이어프레임 그대로. 12/4 필수가 아닌 메뉴는 '준비 중'으로 둔다
const MENU: { group: string; items: { to?: string; label: string; later?: string }[] }[] = [
  { group: "운영", items: [{ to: "/dashboard", label: "운영 현황" }] },
  { group: "AI 모델", items: [{ to: "/versions", label: "AI 버전" }, { to: "/jobs", label: "재학습 작업" }] },
  { group: "데이터", items: [{ label: "라벨 검수", later: "남으면" }, { label: "정답 표시 확인", later: "확장1" }, { to: "/evidence", label: "근거 문서" }] },
  { group: "모니터링", items: [{ label: "품질 지표", later: "확장" }, { to: "/workers", label: "워커 상태" }] },
  { group: "계정", items: [{ label: "사용자·API 키", later: "확장1" }] },
];

export default function Layout() {
  const { session, logout } = useAuth();
  return (
    <>
      <header className="topbar">
        <div className="brand">의료 답변 가드레일<small>관리자</small></div>
        <div className="who">
          {USE_MOCK && <span className="badge b-run" style={{ marginRight: 10 }}>가짜 데이터</span>}
          관리자 {session?.login_id} · <button onClick={() => void logout()}>로그아웃</button>
        </div>
      </header>
      <div className="shell">
        <nav className="side" aria-label="관리 메뉴">
          {MENU.map(g => (
            <div key={g.group}>
              <h6>{g.group}</h6>
              {g.items.map(it => it.to
                ? <NavLink key={it.label} to={it.to} className={({ isActive }) => (isActive ? "active" : "")}>{it.label}</NavLink>
                : <span key={it.label} title="12/4 필수 범위 밖">{it.label}<em>{it.later}</em></span>)}
            </div>
          ))}
        </nav>
        <main><Outlet /></main>
      </div>
    </>
  );
}
