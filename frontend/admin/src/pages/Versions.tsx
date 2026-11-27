import { useEffect, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { adminApi } from "../api/admin";
import { KEY_METRICS, METRICS, MODEL_LABEL, fmt, versionName } from "../api/metrics";
import type { ModelName, ModelVersion } from "../api/types";
import { ErrorBox, VersionBadge, dateTime, jobName } from "../components/ui";

const MODELS: ModelName[] = ["M1", "M2", "IDX"];

// A03 AI 버전 목록: 모델마다 버전·상태·핵심 지표(승격 검증셋). 탈락 버전은 교체할 수 없다
export default function Versions() {
  const [params, setParams] = useSearchParams();
  const model = (MODELS.includes(params.get("model") as ModelName) ? params.get("model") : "M2") as ModelName;
  const [rows, setRows] = useState<ModelVersion[] | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const nav = useNavigate();

  useEffect(() => {
    setRows(null);
    setErr(null);
    adminApi.listVersions(model).then(setRows, setErr);
  }, [model]);

  const keys = KEY_METRICS[model].map(k => METRICS[model].find(d => d.key === k)!);
  return (
    <>
      <h1>AI 버전</h1>
      <div className="tabs" role="tablist">
        {MODELS.map(m => (
          <button key={m} role="tab" aria-selected={m === model} className={m === model ? "on" : ""}
            onClick={() => setParams({ model: m })}>{MODEL_LABEL[m]}</button>
        ))}
      </div>
      <ErrorBox error={err} />
      <div className="card">
        {!rows ? <div className="empty">불러오는 중…</div> : rows.length === 0 ? <div className="empty">등록된 버전이 없습니다</div> : (
          <table>
            <thead><tr>
              <th>버전</th><th>상태</th><th>데이터셋</th>
              {keys.map(k => <th key={k.key}>{k.label}</th>)}
              <th>만든 날</th><th>작업</th>
            </tr></thead>
            <tbody>
              {rows.map(r => (
                <tr key={r.version_id} className="click" onClick={() => nav(`/versions/${r.version_id}`)}>
                  <td><b>{versionName(r)}</b></td>
                  <td><VersionBadge status={r.status} /></td>
                  <td className="muted">{r.dataset ?? "-"}</td>
                  {keys.map(k => <td key={k.key} className="num">{fmt(k, r.metrics[k.key])}</td>)}
                  <td className="num">{dateTime(r.created_at)}</td>
                  <td className="muted">{r.job_id ? jobName(r.job_id) : "-"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <p className="note">지표는 모두 승격 검증셋(학습에 쓰지 않은 고정 셋) 기준입니다. 탈락: 시험 통과 규칙(응급 재현율이 운영보다 낮음 등)에
          걸린 버전으로, 운영으로 교체할 수 없습니다. 최종 시험셋은 보고할 때 한 번만 씁니다.</p>
      </div>
    </>
  );
}
