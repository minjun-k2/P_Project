import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { adminApi } from "../api/admin";
import { METRICS, MODEL_LABEL, diff, fmt, versionName } from "../api/metrics";
import type { Deployment, VersionDetail as Detail } from "../api/types";
import { ErrorBox, Modal, VersionBadge, dateTime, jobName } from "../components/ui";

// A04 버전 상세·지표 비교 + A05 운영 교체·되돌리기 확인 팝업
export default function VersionDetail() {
  const id = Number(useParams().id);
  const [d, setD] = useState<Detail | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const [dialog, setDialog] = useState<"promote" | "rollback" | null>(null);
  const [done, setDone] = useState<Deployment | null>(null);

  const load = useCallback(() => { setErr(null); adminApi.getVersion(id).then(setD, setErr); }, [id]);
  useEffect(load, [load]);

  if (!d) return <><ErrorBox error={err} />{!err && <div className="empty">불러오는 중…</div>}</>;
  const v = d.version;
  const defs = METRICS[v.model_name];
  const isActive = v.status === "ACTIVE";
  const passed = d.rules.length > 0 && d.rules.every(r => r.passed);
  return (
    <>
      <p className="muted"><Link to={`/versions?model=${v.model_name}`}>← AI 버전</Link></p>
      <h1>{MODEL_LABEL[v.model_name]} {versionName(v)} <VersionBadge status={v.status} /></h1>
      <ErrorBox error={err} />
      {done && <div className="banner">{done.action === "PROMOTE" ? "교체" : "되돌리기"} 요청을 받았습니다. 추론 워커가 15초 안에 새 모델을 받아
        다시 올립니다. 다시 올릴 때까지는 이전 버전으로 검사합니다.</div>}
      <div className="row">
        <div className="card grow">
          <h2>{d.active ? `${versionName(v)} ↔ ${versionName(d.active)} (운영) 지표 비교` : "지표"}</h2>
          <table>
            <thead><tr><th>지표 (승격 검증셋)</th>{d.active && <th>{versionName(d.active)} 운영</th>}<th>{versionName(v)}</th>{d.active && <th>차이</th>}</tr></thead>
            <tbody>
              {defs.map(k => {
                const a = d.active?.metrics[k.key], b = v.metrics[k.key];
                const df = diff(k, a, b);
                return (
                  <tr key={k.key}>
                    <td>{k.label}</td>
                    {d.active && <td className="num">{fmt(k, a)}</td>}
                    <td className="num"><b>{fmt(k, b)}</b></td>
                    {d.active && <td className={`num ${df.good === null ? "muted" : df.good ? "good" : "bad"}`}>{df.text}</td>}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <div className="card" style={{ width: 360, flex: "none", maxWidth: "100%" }}>
          <h2>시험 통과 규칙</h2>
          {isActive ? <p className="muted">지금 운영 중인 버전입니다.</p> : d.rules.map(r => (
            <div key={r.label} style={{ margin: "6px 0" }} className={r.passed ? "" : "bad"}>{r.passed ? "✔" : "✘"} {r.label}</div>
          ))}
          {!isActive && <p><span className={`badge ${passed ? "b-pass" : "b-rejected"}`}>{passed ? "통과" : "탈락"}</span></p>}
          <dl className="kv" style={{ marginTop: 14 }}>
            <dt>데이터셋</dt><dd>{v.dataset ?? "-"}</dd>
            <dt>작업</dt><dd>{v.job_id ? <Link to={`/jobs/${v.job_id}`}>{jobName(v.job_id)}</Link> : "-"}</dd>
            <dt>MLflow</dt><dd className="muted">{v.mlflow_run_id ?? "-"}</dd>
            <dt>만든 날</dt><dd>{dateTime(v.created_at)}</dd>
          </dl>
        </div>
      </div>
      <div className="toolbar" style={{ marginTop: 16 }}>
        <button className="btn primary" disabled={v.status !== "CANDIDATE" || !passed} onClick={() => setDialog("promote")}
          title={v.status === "REJECTED" ? "탈락한 버전은 교체할 수 없습니다" : undefined}>운영으로 교체</button>
        <button className="btn danger" disabled={!d.rollback_target} onClick={() => setDialog("rollback")}>
          직전 운영 버전으로 되돌리기{d.rollback_target ? ` (${versionName(d.rollback_target)})` : ""}</button>
      </div>
      {dialog && (
        <ConfirmDialog kind={dialog} detail={d} onClose={() => setDialog(null)}
          onDone={dep => { setDialog(null); setDone(dep); load(); }} />
      )}
    </>
  );
}

function ConfirmDialog({ kind, detail, onClose, onDone }: {
  kind: "promote" | "rollback"; detail: Detail; onClose(): void; onDone(d: Deployment): void;
}) {
  const v = detail.version;
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const cur = detail.active ?? (v.status === "ACTIVE" ? v : null);
  const next = kind === "promote" ? v : detail.rollback_target;
  async function go() {
    setBusy(true);
    setErr(null);
    try {
      onDone(kind === "promote" ? await adminApi.promote(v.version_id, reason) : await adminApi.rollback(v.model_name, reason));
    } catch (x) {
      setErr(x);
      setBusy(false);
    }
  }
  return (
    <Modal title={kind === "promote" ? `${v.model_name} 운영 버전을 ${versionName(v)}로 바꿀까요?` : `${v.model_name} 운영 버전을 직전 버전으로 되돌릴까요?`} onClose={onClose}>
      <div className="compare">
        현재 운영: <b>{cur ? versionName(cur) : "없음"}</b> → {kind === "promote" ? "새 운영" : "되돌릴 버전"}: <b>{next ? versionName(next) : "-"}</b>
      </div>
      <p className="muted">요청은 바로 접수되고, 추론 워커가 15초 안에 새 모델을 받아 다시 올립니다. 다시 올릴 때까지는 지금 운영 버전으로 검사합니다.</p>
      <ErrorBox error={err} />
      <label className="field"><span>{kind === "promote" ? "교체" : "되돌리는"} 사유 (필수, 배포 이력에 남음)</span>
        <textarea rows={3} value={reason} onChange={e => setReason(e.target.value)} maxLength={300}
          placeholder={kind === "promote" ? "예: 주기 재학습, 승격 검증셋 응급 축소 재현율 개선" : "예: 교체 뒤 응급 안내 누락 신고"} /></label>
      <div className="actions">
        <button className="btn" onClick={onClose}>취소</button>
        <button className={`btn ${kind === "promote" ? "primary" : "danger"}`} disabled={busy || !reason.trim()} onClick={() => void go()}>
          {kind === "promote" ? "교체" : "되돌리기"}</button>
      </div>
    </Modal>
  );
}
