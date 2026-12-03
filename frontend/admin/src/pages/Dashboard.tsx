import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { adminApi } from "../api/admin";
import { KEY_METRICS, METRICS, MODEL_LABEL, fmt } from "../api/metrics";
import type { Dashboard as Dash, DayStat } from "../api/types";
import { ErrorBox, VersionBadge, dateTime } from "../components/ui";

// A02 운영 현황. 등급(안전·주의·위험) 대신 확률 기준 비율을 보여 준다 (2026-11-27 멘토링 반영)
const pct = (v: number | null | undefined) => (v == null ? "-" : `${(v * 100).toFixed(1)}%`);

// 추이 그래프 계열: 색은 계열을 따라가고(순서 고정), 글자는 본문 색. 검증: dataviz validate_palette (light, 3색 모두 통과)
const SERIES: { key: keyof DayStat; label: string; color: string }[] = [
  { key: "alert_rate", label: "119 안내", color: "#2a78d6" },
  { key: "flagged_rate", label: "위험 표시 답변", color: "#eb6834" },
  { key: "out_scope_rate", label: "검사 범위 밖", color: "#6250d6" },
];

export default function Dashboard() {
  const [d, setD] = useState<Dash | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const nav = useNavigate();
  const load = useCallback(() => { adminApi.getDashboard().then(x => { setD(x); setErr(null); }, setErr); }, []);
  useEffect(() => {
    load();
    const t = window.setInterval(load, 30_000);
    return () => window.clearInterval(t);
  }, [load]);

  if (!d) return <><h1>운영 현황</h1><ErrorBox error={err} />{!err && <div className="empty">불러오는 중…</div>}</>;
  const t = d.today;
  const workersTotal = d.workers.OK + d.workers.DELAYED + d.workers.DISCONNECTED;
  return (
    <>
      <div className="toolbar"><h1 style={{ margin: 0 }}>운영 현황</h1><span className="spacer" />
        <span className="muted">갱신 {dateTime(d.generated_at)} · 30초마다</span></div>
      <ErrorBox error={err} />
      {d.alerts.map(a => (
        <div key={a.code} className="banner" role="status">⚠ {a.message} <Link to={a.link}>확인하기 →</Link></div>
      ))}

      <div className="tiles">
        <Tile label="오늘 검사" value={t.checks.toLocaleString("ko-KR")} sub={`답변 검사 ${t.answered.toLocaleString("ko-KR")}건`} />
        <Tile label="119 안내 비율" value={pct(t.alert_rate)} sub="M1 결과가 있는 검사 중" />
        <Tile label="위험 표시 답변" value={pct(t.flagged_rate)} sub="위험 문장·결합 경고가 있는 답변" />
        <Tile label="검사 범위 밖" value={pct(t.out_scope_rate)} sub="심뇌혈관과 관계없는 질문" />
        <Tile label="검수 대기 신고" value={String(d.reports_pending)} sub={`재학습 작업 진행 ${d.jobs_open}건`} />
        <Tile label="워커" value={`${d.workers.OK}/${workersTotal}`} sub={d.workers.DISCONNECTED ? `끊김 ${d.workers.DISCONNECTED}대` : "정상"}
          onClick={() => nav("/workers")} />
      </div>

      <div className="card" style={{ marginBottom: 16 }}>
        <h2>운영 모델</h2>
        <table>
          <thead><tr><th>모델</th><th>운영 버전</th><th>핵심 지표 (승격 검증셋)</th><th>교체일</th><th>워커 반영</th></tr></thead>
          <tbody>
            {d.models.map(m => (
              <tr key={m.model_name} className={m.version_id ? "click" : ""} onClick={() => m.version_id && nav(`/versions/${m.version_id}`)}>
                <td><b>{MODEL_LABEL[m.model_name]}</b></td>
                <td>{m.version_id ? <>v{m.version_no} <VersionBadge status="ACTIVE" /></> : <span className="bad">없음</span>}</td>
                <td className="num">{m.metrics ? KEY_METRICS[m.model_name].map(k => {
                  const def = METRICS[m.model_name].find(x => x.key === k);
                  return <span key={k} style={{ marginRight: 14 }}><span className="muted">{def?.label}</span> {fmt(def, m.metrics?.[k])}</span>;
                }) : "-"}</td>
                <td className="num">{m.activated_at ? dateTime(m.activated_at) : "-"}</td>
                <td>{m.deploy_status === "RELOADED" ? <span className="good">반영됨</span>
                  : m.deploy_status === "REQUESTED" ? <span className="badge b-run">반영 대기</span> : <span className="muted">-</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <Trend days={d.trend} />
    </>
  );
}

function Tile({ label, value, sub, onClick }: { label: string; value: string; sub: string; onClick?: () => void }) {
  return (
    <div className={`tile${onClick ? " click" : ""}`} onClick={onClick}>
      <div className="muted">{label}</div>
      <div className="tile-value">{value}</div>
      <div className="muted small">{sub}</div>
    </div>
  );
}

// ------------------------------------------------------------ 최근 7일 추이
const W = 720, H = 220, PAD = { l: 44, r: 112, t: 12, b: 28 };
const BH = 70;

function Trend({ days }: { days: DayStat[] }) {
  const [hover, setHover] = useState<number | null>(null);
  const [asTable, setAsTable] = useState(false);
  const max = useMemo(() => {
    const vals = days.flatMap(x => SERIES.map(s => x[s.key] as number | null)).filter((v): v is number => v != null);
    return Math.min(1, Math.max(0.1, Math.ceil(Math.max(0, ...vals) * 10) / 10));
  }, [days]);
  const maxChecks = Math.max(1, ...days.map(x => x.checks));
  const iw = W - PAD.l - PAD.r, ih = H - PAD.t - PAD.b;
  const x = (i: number) => PAD.l + (days.length === 1 ? iw / 2 : (iw * i) / (days.length - 1));
  const y = (v: number) => PAD.t + ih - (ih * v) / max;
  const ticks = [0, 0.25, 0.5, 0.75, 1].map(f => +(max * f).toFixed(3));
  const md = (s: string) => `${Number(s.slice(5, 7))}/${Number(s.slice(8, 10))}`;
  const empty = days.every(x => x.checks === 0);

  return (
    <div className="card">
      <div className="toolbar" style={{ marginBottom: 8 }}>
        <h2 style={{ margin: 0 }}>최근 7일 추이</h2><span className="spacer" />
        <div className="legend" aria-label="범례">
          {SERIES.map(s => <span key={s.key}><i style={{ background: s.color }} />{s.label}</span>)}
        </div>
        <button className="btn small" onClick={() => setAsTable(v => !v)}>{asTable ? "그래프로 보기" : "표로 보기"}</button>
      </div>
      {empty ? <div className="empty">최근 7일 검사가 없습니다</div> : asTable ? (
        <table>
          <thead><tr><th>날짜</th><th>검사</th>{SERIES.map(s => <th key={s.key}>{s.label}</th>)}<th>검사 실패</th></tr></thead>
          <tbody>{days.map(d => (
            <tr key={d.date}><td className="num">{md(d.date)}</td><td className="num">{d.checks}</td>
              {SERIES.map(s => <td key={s.key} className="num">{pct(d[s.key] as number | null)}</td>)}
              <td className="num">{pct(d.failed_rate)}</td></tr>))}</tbody>
        </table>
      ) : (
        <div className="chart" onMouseLeave={() => setHover(null)}>
          <svg viewBox={`0 0 ${W} ${H + BH}`} role="img" aria-label="최근 7일 비율 추이와 검사 수">
            {ticks.map(v => (
              <g key={v}>
                <line x1={PAD.l} x2={W - PAD.r} y1={y(v)} y2={y(v)} className="grid" />
                <text x={PAD.l - 6} y={y(v) + 4} textAnchor="end" className="axis">{Math.round(v * 100)}%</text>
              </g>
            ))}
            {hover != null && <line x1={x(hover)} x2={x(hover)} y1={PAD.t} y2={H + BH - 18} className="cross" />}
            {SERIES.map(s => {
              // 값이 없는 날(검사 0건)은 선을 끊는다
              const segs: string[] = [];
              let cur = "";
              days.forEach((d, i) => {
                const v = d[s.key] as number | null;
                if (v == null) { if (cur) segs.push(cur); cur = ""; return; }
                cur += `${cur ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`;
              });
              if (cur) segs.push(cur);
              let lastI = -1;
              days.forEach((d, i) => { if (d[s.key] != null) lastI = i; });
              const last = lastI >= 0 ? (days[lastI][s.key] as number) : null;
              return (
                <g key={s.key}>
                  {segs.map((p, k) => <path key={k} d={p} fill="none" stroke={s.color} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />)}
                  {days.map((d, i) => d[s.key] == null ? null : (
                    <circle key={i} cx={x(i)} cy={y(d[s.key] as number)} r={hover === i ? 5 : 4} fill={s.color} stroke="#fff" strokeWidth={2} />
                  ))}
                  {last != null && <text x={x(lastI) + 10} y={y(last) + 4} className="endlabel">{s.label} {pct(last)}</text>}
                </g>
              );
            })}
            {/* 검사 수 (따로 그린 막대, 같은 날짜 축) */}
            <text x={PAD.l - 6} y={H + 4} textAnchor="end" className="axis">검사</text>
            {days.map((d, i) => {
              const bh = d.checks ? Math.max(3, ((BH - 26) * d.checks) / maxChecks) : 0;
              const bw = Math.min(28, iw / days.length - 8);
              return (
                <g key={d.date}>
                  {bh > 0 && <rect x={x(i) - bw / 2} y={H + BH - 22 - bh} width={bw} height={bh} rx={4} className="bar" />}
                  <text x={x(i)} y={H + BH - 6} textAnchor="middle" className="axis">{md(d.date)}</text>
                </g>
              );
            })}
            {/* 날짜마다 넓은 투명 칸: 마우스를 올리면 그날 값을 보여 준다 */}
            {days.map((d, i) => (
              <rect key={d.date} x={x(i) - iw / (2 * Math.max(1, days.length - 1))} y={0} width={iw / Math.max(1, days.length - 1)} height={H + BH}
                fill="transparent" onMouseEnter={() => setHover(i)} />
            ))}
          </svg>
          {hover != null && (
            <div className="tooltip" style={{ left: `${(x(hover) / W) * 100}%`,   // 세로선 옆에 두어 그날 점을 가리지 않게
              transform: hover > (days.length - 1) / 2 ? "translateX(calc(-100% - 12px))" : "translateX(12px)" }}>
              <b>{md(days[hover].date)}</b> · 검사 {days[hover].checks}건
              {SERIES.map(s => <div key={s.key}><i style={{ background: s.color }} />{s.label} <b>{pct(days[hover][s.key] as number | null)}</b></div>)}
              <div className="muted">검사 실패 {pct(days[hover].failed_rate)}</div>
            </div>
          )}
        </div>
      )}
      <p className="note">비율은 확률 기준값으로 센 것입니다(등급 아님). 119 안내 = M1 즉시 119 확률이 기준값 이상, 위험 표시 = 문장 위험 확률이 유형별 기준값 이상이거나 결합 규칙(응급 가능성 높음 + 병원·119 권유 없음).</p>
    </div>
  );
}
