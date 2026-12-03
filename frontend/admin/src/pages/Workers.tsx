import { useCallback, useEffect, useState } from "react";
import { adminApi } from "../api/admin";
import type { ModelName, WorkerState, WorkerStatus } from "../api/types";
import { ErrorBox, dateTime } from "../components/ui";

// 워커 상태 (설계서 〈표 2.2〉 워커 상태 보고). 워커가 15초마다 신호를 보내고, 마지막 신호로부터 지난 시간으로 상태를 정한다
const STATE: Record<WorkerState, [string, string]> = {
  OK: ["정상", "b-pass"],
  DELAYED: ["지연", "b-run"],
  DISCONNECTED: ["끊김", "b-rejected"],
};
const MODELS: ModelName[] = ["M1", "M2", "IDX"];

const since = (s: number) => (s < 60 ? `${s}초 전` : s < 3600 ? `${Math.floor(s / 60)}분 전` : `${Math.floor(s / 3600)}시간 전`);

export default function Workers() {
  const [rows, setRows] = useState<WorkerStatus[] | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const load = useCallback(() => { adminApi.listWorkers().then(r => { setRows(r); setErr(null); }, setErr); }, []);
  useEffect(() => {
    load();
    const t = window.setInterval(load, 10_000);   // 10초마다 새로 고침
    return () => window.clearInterval(t);
  }, [load]);

  const down = rows?.filter(w => w.state === "DISCONNECTED").length ?? 0;
  return (
    <>
      <h1>워커 상태</h1>
      {rows && rows.length > 0 && rows.every(w => w.state === "DISCONNECTED") && (
        <div className="banner">연결된 워커가 없습니다. 지금은 응급 단어 규칙만으로 119 안내를 하고, 답변 검사는 '검사 대기'로 남습니다.</div>
      )}
      <ErrorBox error={err} />
      <div className="card">
        {!rows ? <div className="empty">불러오는 중…</div> : rows.length === 0 ? <div className="empty">신호를 보낸 워커가 없습니다</div> : (
          <table>
            <thead><tr><th>워커</th><th>상태</th><th>마지막 신호</th>{MODELS.map(m => <th key={m}>{m}</th>)}<th>메모리</th><th>1분 처리</th><th>마지막 재로드</th></tr></thead>
            <tbody>
              {rows.map(w => (
                <tr key={w.worker_id}>
                  <td><b>{w.worker_id}</b><div className="muted">{w.host}</div></td>
                  <td><span className={`badge ${STATE[w.state][1]}`}>{STATE[w.state][0]}</span></td>
                  <td className="num">{since(w.seconds_ago)}<div className="muted">{dateTime(w.last_heartbeat_at)}</div></td>
                  {MODELS.map(m => {
                    const v = w.versions[m];
                    return <td key={m} className="num">{!v || !v.version_id ? <span className="muted">-</span>
                      : <>v{v.version_no ?? "?"}{v.status && v.status !== "ACTIVE" && <div className="bad">운영 아님</div>}</>}</td>;
                  })}
                  <td className="num">{w.mem_used_mb != null ? `${w.mem_used_mb.toLocaleString("ko-KR")}MB` : "-"}</td>
                  <td className="num">{w.tasks_per_min != null ? `${w.tasks_per_min}건` : "-"}</td>
                  <td className="num">{!w.last_reload ? "-" : w.last_reload.failed.length === 0
                    ? <span className="good">성공 · {dateTime(w.last_reload.at)}</span>
                    : <span className="bad">실패 {w.last_reload.failed.map(f => `${f.model}(${f.error_code})`).join(", ")}</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <p className="note">정상: 마지막 신호 45초 이내 · 지연: 45~120초 · 끊김: 120초 넘음. 10초마다 새로 고칩니다.
          '운영 아님'은 워커가 운영 버전이 아닌 모델을 쓰고 있다는 뜻입니다(재로드 실패 등). {down > 0 && `끊긴 워커 ${down}대.`}</p>
      </div>
    </>
  );
}
