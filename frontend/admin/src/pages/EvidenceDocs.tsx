import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { adminApi } from "../api/admin";
import { splitParagraphs } from "../api/text";
import type { EvidenceDocList, EvidenceDocument, NewEvidenceDoc } from "../api/types";
import { ErrorBox, JobBadge, Modal, dateTime, jobName } from "../components/ui";

// A15 근거 문서 등록·재색인. 원문은 화면에 보이지 않는다(AI Hub 원문 표시 여부는 아직 안 정함). 새 색인은 AI 버전 화면의 교체 절차로 운영에 쓴다
const MAX_BYTES = 1_000_000;

export default function EvidenceDocs() {
  const [d, setD] = useState<EvidenceDocList | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const [adding, setAdding] = useState(false);
  const [reindexing, setReindexing] = useState(false);
  const nav = useNavigate();
  const load = useCallback(() => { adminApi.listEvidenceDocs().then(x => { setD(x); setErr(null); }, setErr); }, []);
  useEffect(load, [load]);

  async function remove(doc: EvidenceDocument) {
    if (!window.confirm(`'${doc.source_name}'을(를) 지울까요? 색인 대기 문서만 지울 수 있고 되돌릴 수 없습니다.`)) return;
    try { await adminApi.deleteEvidenceDoc(doc.document_id); load(); } catch (x) { setErr(x); }
  }

  const pending = d?.items.filter(x => x.status === "PENDING") ?? [];
  return (
    <>
      <h1>근거 문서</h1>
      <div className="toolbar">
        <span className="muted">운영 색인: {d?.active_index ? <Link to={`/versions/${d.active_index.version_id}`}>v{d.active_index.version_no}</Link> : "없음"}
          {" · "}색인 대기 {pending.length}개</span>
        <span className="spacer" />
        <button className="btn" onClick={() => setAdding(true)}>문서 등록</button>
        <button className="btn primary" disabled={!d || !!d.open_reindex_job} onClick={() => setReindexing(true)}>재색인 요청</button>
      </div>
      {d?.open_reindex_job && (
        <div className="banner">재색인 작업 <Link to={`/jobs/${d.open_reindex_job.job_id}`}>{jobName(d.open_reindex_job.job_id)}</Link>이(가) 진행 중입니다
          {" "}<JobBadge status={d.open_reindex_job.status} />. 끝나면 새 색인이 AI 버전 → IDX에 '대기'로 올라옵니다.</div>
      )}
      <ErrorBox error={err} />
      <div className="card">
        {!d ? <div className="empty">불러오는 중…</div> : d.items.length === 0 ? <div className="empty">등록된 근거 문서가 없습니다</div> : (
          <table>
            <thead><tr><th>문서</th><th>유형</th><th>연도</th><th>문단</th><th>색인 상태</th><th>등록</th><th /></tr></thead>
            <tbody>
              {d.items.map(x => (
                <tr key={x.document_id}>
                  <td><b>{x.source_name}</b></td>
                  <td>{x.source_type}</td>
                  <td className="num">{x.source_year ?? "-"}</td>
                  <td className="num">{x.paragraphs != null ? x.paragraphs.toLocaleString("ko-KR") : "-"}</td>
                  <td>{x.status === "PENDING" ? <span className="badge b-run">색인 대기</span>
                    : x.indexed_version ? <span className={`badge ${x.indexed_version.status === "ACTIVE" ? "b-active" : "b-archived"}`}
                      onClick={() => nav(`/versions/${x.indexed_version!.version_id}`)} style={{ cursor: "pointer" }}>
                      색인됨 · v{x.indexed_version.version_no}{x.indexed_version.status === "ACTIVE" ? " (운영)"
                        : x.indexed_version.status === "CANDIDATE" ? " (교체 대기)" : ""}</span>
                    : <span className="badge b-candidate">{x.status}</span>}</td>
                  <td className="num">{dateTime(x.created_at)}<div className="muted">{x.created_by ?? "-"}</div></td>
                  <td>{x.status === "PENDING" && <button className="btn small danger" onClick={() => void remove(x)}>지우기</button>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <p className="note">문서를 등록하면 빈 줄 기준으로 문단을 나눠 '색인 대기'로 둡니다. '재색인 요청'은 색인 대기 문서를 넣어 근거 색인(BM25)을 새로 만드는
          작업을 재학습 작업에 등록합니다. 새 색인은 시험 통과 규칙을 거쳐 AI 버전 → IDX에서 운영으로 교체합니다. 원문은 이 화면에 보이지 않습니다.</p>
      </div>
      {adding && d && <AddDialog types={d.source_types} onClose={() => setAdding(false)} onDone={() => { setAdding(false); load(); }} />}
      {reindexing && <ReindexDialog pending={pending.length} onClose={() => setReindexing(false)} onDone={j => { setReindexing(false); nav(`/jobs/${j}`); }} />}
    </>
  );
}

function AddDialog({ types, onClose, onDone }: { types: string[]; onClose(): void; onDone(): void }) {
  const [f, setF] = useState<NewEvidenceDoc>({ source_type: types.includes("진료지침") ? "진료지침" : types[0], source_name: "", source_year: "", text: "" });
  const [fileName, setFileName] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const paras = useMemo(() => splitParagraphs(f.text), [f.text]);
  const tooBig = new Blob([f.text]).size > MAX_BYTES;

  function pick(file: File | undefined) {
    if (!file) return;
    if (file.size > MAX_BYTES) { setErr(new Error("1MB가 넘는 파일은 올릴 수 없습니다")); return; }
    file.text().then(t => {
      setFileName(file.name);
      setF(x => ({ ...x, text: t, source_name: x.source_name || file.name.replace(/\.(txt|md)$/i, "") }));
      setErr(null);
    }, setErr);
  }
  async function go() {
    setBusy(true);
    setErr(null);
    try { await adminApi.addEvidenceDoc(f); onDone(); } catch (x) { setErr(x); setBusy(false); }
  }
  const ok = f.source_name.trim() && paras.length > 0 && paras.length <= 2000 && !tooBig && (!f.source_year || /^(19|20)\d{2}$/.test(f.source_year));
  return (
    <Modal title="근거 문서 등록" onClose={onClose}>
      <ErrorBox error={err} />
      <label className="field"><span>문서 파일 (.txt · .md, 1MB까지)</span>
        <input type="file" accept=".txt,.md,text/plain,text/markdown" onChange={e => pick(e.target.files?.[0])} /></label>
      <label className="field"><span>유형</span>
        <select value={f.source_type} onChange={e => setF({ ...f, source_type: e.target.value })}>
          {types.map(t => <option key={t} value={t}>{t}</option>)}
        </select></label>
      <label className="field"><span>출처 이름 (필수)</span>
        <input value={f.source_name} maxLength={100} onChange={e => setF({ ...f, source_name: e.target.value })} placeholder="예: 대한뇌졸중학회 진료지침 요약" /></label>
      <label className="field"><span>연도</span>
        <input value={f.source_year} maxLength={4} onChange={e => setF({ ...f, source_year: e.target.value.replace(/\D/g, "") })} placeholder="예: 2026" /></label>
      <p className="note">{fileName ? `${fileName} · ` : ""}{f.text ? `문단 ${paras.length.toLocaleString("ko-KR")}개로 나뉩니다 (빈 줄 기준, 10자 미만 제외)` : "파일을 고르면 문단 수를 미리 보여 줍니다"}
        {paras.length > 2000 && <span className="bad"> · 2,000문단까지만 올릴 수 있습니다</span>}
        {tooBig && <span className="bad"> · 1MB가 넘습니다</span>}</p>
      <p className="note">개인정보나 저작권 때문에 공개하면 안 되는 글은 올리지 마세요. 원문은 근거 검색에만 쓰고 화면 표시는 기본으로 꺼 둡니다.</p>
      <div className="actions">
        <button className="btn" onClick={onClose}>취소</button>
        <button className="btn primary" disabled={busy || !ok} onClick={() => void go()}>등록 (색인 대기)</button>
      </div>
    </Modal>
  );
}

function ReindexDialog({ pending, onClose, onDone }: { pending: number; onClose(): void; onDone(jobId: number): void }) {
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  async function go() {
    setBusy(true);
    setErr(null);
    try { onDone((await adminApi.reindex(reason)).job_id); } catch (x) { setErr(x); setBusy(false); }
  }
  return (
    <Modal title="근거 색인 다시 만들기" onClose={onClose}>
      <ErrorBox error={err} />
      <div className="compare">색인 대기 문서 <b>{pending}개</b>를 넣어 근거 색인(BM25)을 새로 만드는 작업을 등록합니다.</div>
      <label className="field"><span>사유 (필수)</span>
        <input value={reason} maxLength={300} onChange={e => setReason(e.target.value)} placeholder="예: 뇌졸중 진료지침 요약 추가" /></label>
      <p className="note">담당자가 학습 환경에서 <code>mlops_cli.py docs pending --job &lt;작업&gt;</code>으로 문서를 받아 색인을 만들고 등록하면,
        새 색인이 AI 버전 → IDX에 '대기'로 올라오고 이 문서들은 '색인됨'으로 바뀝니다. 운영 교체는 그다음 관리자가 합니다.</p>
      <div className="actions">
        <button className="btn" onClick={onClose}>취소</button>
        <button className="btn primary" disabled={busy || !reason.trim()} onClick={() => void go()}>재색인 작업 등록</button>
      </div>
    </Modal>
  );
}
