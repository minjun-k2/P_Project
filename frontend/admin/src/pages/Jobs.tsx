import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { adminApi } from "../api/admin";
import { MODEL_LABEL, versionName } from "../api/metrics";
import type { JobStatus, ModelName, ModelVersion, NewJob, TrainingJob } from "../api/types";
import { ErrorBox, JOB_STATUS, JobBadge, Modal, dateTime, jobName } from "../components/ui";

const TRIGGER: Record<TrainingJob["trigger_type"], string> = { MANUAL: "수동", SCHEDULE: "주기", DATA: "새 데이터" };
const TYPE: Record<TrainingJob["job_type"], string> = { RETRAIN: "재학습", REINDEX: "근거 재색인" };

// A06 재학습 작업 목록 + A07 등록 팝업. 학습 실행은 담당자가 Colab에서(학과 서버가 생기면 학습 워커가 자동)
export default function Jobs() {
  const [model, setModel] = useState<"" | ModelName>("");
  const [status, setStatus] = useState<"" | JobStatus>("");
  const [rows, setRows] = useState<TrainingJob[] | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const [open, setOpen] = useState(false);
  const nav = useNavigate();

  const load = useCallback(() => {
    setErr(null);
    adminApi.listJobs({ model: model || undefined, status: status || undefined }).then(setRows, setErr);
  }, [model, status]);
  useEffect(load, [load]);

  return (
    <>
      <h1>재학습 작업</h1>
      <div className="toolbar">
        <select value={model} onChange={e => setModel(e.target.value as "" | ModelName)} aria-label="모델">
          <option value="">모델: 전체</option>
          {(["M1", "M2", "IDX"] as ModelName[]).map(m => <option key={m} value={m}>{MODEL_LABEL[m]}</option>)}
        </select>
        <select value={status} onChange={e => setStatus(e.target.value as "" | JobStatus)} aria-label="상태">
          <option value="">상태: 전체</option>
          {(Object.keys(JOB_STATUS) as JobStatus[]).map(s => <option key={s} value={s}>{JOB_STATUS[s][0]}</option>)}
        </select>
        <span className="spacer" />
        <button className="btn primary" onClick={() => setOpen(true)}>재학습 등록</button>
      </div>
      <ErrorBox error={err} />
      <div className="card">
        {!rows ? <div className="empty">불러오는 중…</div> : rows.length === 0 ? <div className="empty">작업이 없습니다</div> : (
          <table>
            <thead><tr><th>작업</th><th>모델</th><th>종류</th><th>등록</th><th>상태</th><th>결과</th><th>등록일</th><th>등록자</th></tr></thead>
            <tbody>
              {rows.map(j => (
                <tr key={j.job_id} className="click" onClick={() => nav(`/jobs/${j.job_id}`)}>
                  <td><b>{jobName(j.job_id)}</b></td>
                  <td>{j.model_name}</td>
                  <td>{TYPE[j.job_type]}</td>
                  <td>{TRIGGER[j.trigger_type]}</td>
                  <td><JobBadge status={j.status} /></td>
                  <td className="muted">{j.result_version_no ? `v${j.result_version_no}` : "-"}</td>
                  <td className="num">{dateTime(j.created_at)}</td>
                  <td className="muted">{j.created_by ?? "자동"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <p className="note">주기(매주 월요일)·새 학습 데이터(1,000문장 이상)마다 작업이 자동으로 등록됩니다. 신고율·PSI로 자동 등록은 확장 기능입니다.</p>
      </div>
      {open && <NewJobDialog onClose={() => setOpen(false)} onDone={j => { setOpen(false); nav(`/jobs/${j.job_id}`); }} />}
    </>
  );
}

function NewJobDialog({ onClose, onDone }: { onClose(): void; onDone(j: TrainingJob): void }) {
  const [f, setF] = useState<NewJob>({ model_name: "M2", job_type: "RETRAIN", dataset: "", base_version_id: null, reason: "" });
  const [versions, setVersions] = useState<ModelVersion[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  useEffect(() => {
    adminApi.listVersions(f.model_name).then(vs => {
      setVersions(vs);
      const act = vs.find(v => v.status === "ACTIVE");
      setF(x => ({ ...x, base_version_id: act?.version_id ?? null, job_type: x.model_name === "IDX" ? "REINDEX" : "RETRAIN" }));
    }, setErr);
  }, [f.model_name]);
  async function go() {
    setBusy(true);
    setErr(null);
    try { onDone(await adminApi.createJob(f)); } catch (x) { setErr(x); setBusy(false); }
  }
  return (
    <Modal title="재학습 작업 등록" onClose={onClose}>
      <ErrorBox error={err} />
      <label className="field"><span>모델</span>
        <select value={f.model_name} onChange={e => setF({ ...f, model_name: e.target.value as ModelName })}>
          {(["M1", "M2", "IDX"] as ModelName[]).map(m => <option key={m} value={m}>{MODEL_LABEL[m]}</option>)}
        </select></label>
      <label className="field"><span>데이터셋 버전</span>
        <input value={f.dataset} onChange={e => setF({ ...f, dataset: e.target.value })} placeholder={f.model_name === "IDX" ? "예: evidence v1.1" : "예: ds-m2 v5"} /></label>
      {f.model_name !== "IDX" && (
        <label className="field"><span>기준 모델 (이어서 학습)</span>
          <select value={f.base_version_id ?? ""} onChange={e => setF({ ...f, base_version_id: e.target.value ? Number(e.target.value) : null })}>
            <option value="">처음부터 학습</option>
            {versions.filter(v => v.status !== "REJECTED").map(v => (
              <option key={v.version_id} value={v.version_id}>{versionName(v)}{v.status === "ACTIVE" ? " (운영)" : ""}</option>
            ))}
          </select></label>
      )}
      <label className="field"><span>사유 (필수)</span>
        <input value={f.reason} onChange={e => setF({ ...f, reason: e.target.value })} maxLength={300} placeholder="예: 새 위험 변형 1,200문장 반영" /></label>
      <p className="note">등록하면 대기 상태가 되고, 담당자가 Colab에서 학습 스크립트를 실행하면 진행 상황이 여기 올라옵니다.
        평가는 승격 검증셋으로 하고, 시험 통과 규칙을 넘은 버전만 '대기'로 등록됩니다.</p>
      <div className="actions">
        <button className="btn" onClick={onClose}>취소</button>
        <button className="btn primary" disabled={busy || !f.dataset.trim() || !f.reason.trim()} onClick={() => void go()}>등록</button>
      </div>
    </Modal>
  );
}
