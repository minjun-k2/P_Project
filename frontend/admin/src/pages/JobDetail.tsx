import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { adminApi } from "../api/admin";
import { MODEL_LABEL } from "../api/metrics";
import type { JobDetail as Detail, JobStatus } from "../api/types";
import { ErrorBox, JobBadge, dateTime, jobName } from "../components/ui";

const STEPS: [JobStatus, string][] = [["QUEUED", "대기"], ["RUNNING", "실행 중"], ["EVALUATED", "평가 완료"], ["PASSED", "판정 완료"]];

// A08 재학습 작업 상세: 단계, 작업 정보, 실행 기록(JOB_EVENT)
export default function JobDetail() {
  const id = Number(useParams().id);
  const [d, setD] = useState<Detail | null>(null);
  const [err, setErr] = useState<unknown>(null);
  useEffect(() => { setErr(null); adminApi.getJob(id).then(setD, setErr); }, [id]);

  if (!d) return <><ErrorBox error={err} />{!err && <div className="empty">불러오는 중…</div>}</>;
  const j = d.job;
  const reached = new Set(d.events.map(e => e.status));
  return (
    <>
      <p className="muted"><Link to="/jobs">← 재학습 작업</Link></p>
      <h1>작업 상세 {jobName(j.job_id)} <JobBadge status={j.status} /></h1>
      <div className="steps">
        {STEPS.map(([s, t]) => <div key={s} className={reached.has(s) ? "done" : ""}>{t}</div>)}
        {j.status === "FAILED" && <div className="fail">실패</div>}
        {j.status === "PASSED" && j.result_version_no && (
          <Link className="btn small primary" to={`/versions?model=${j.model_name}`}>→ v{j.result_version_no} 운영 교체 검토</Link>
        )}
      </div>
      <div className="row">
        <div className="card" style={{ width: 380, flex: "none", maxWidth: "100%" }}>
          <h2>작업 정보</h2>
          <dl className="kv">
            <dt>모델</dt><dd>{MODEL_LABEL[j.model_name]}</dd>
            <dt>종류</dt><dd>{j.job_type === "RETRAIN" ? "재학습" : "근거 재색인"}</dd>
            <dt>데이터셋</dt><dd>{j.dataset ?? "-"}</dd>
            <dt>기준 모델</dt><dd>{j.base_version_no ? `v${j.base_version_no}` : "-"}</dd>
            <dt>실행 환경</dt><dd>{j.runner ?? "아직 실행 전"}</dd>
            <dt>결과 버전</dt><dd>{j.result_version_no ? `v${j.result_version_no}` : "-"}</dd>
            <dt>사유</dt><dd>{j.reason}</dd>
            <dt>등록</dt><dd>{dateTime(j.created_at)} · {j.created_by ?? "자동"}</dd>
          </dl>
        </div>
        <div className="card grow">
          <h2>실행 기록</h2>
          <div className="log">
            {d.events.map((e, i) => <div key={i}>{dateTime(e.created_at)}  [{e.status}]  {e.message}</div>)}
          </div>
        </div>
      </div>
    </>
  );
}
