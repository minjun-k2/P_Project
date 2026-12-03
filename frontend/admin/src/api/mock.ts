import { ApiError } from "./client";
import { gateRules } from "./metrics";
import { splitParagraphs } from "./text";
import type { AdminApi } from "./admin";
import type { Dashboard, Deployment, EvidenceDocument, JobEvent, ModelName, ModelVersion, TrainingJob, WorkerStatus } from "./types";

// 백엔드가 생기기 전 화면 개발·시연용 가짜 데이터. 숫자는 모두 지어낸 것이다(실제 모델 성능 아님)
const day = (d: number, h = 10) => new Date(Date.UTC(2026, 10, d, h - 9)).toISOString();

let versions: ModelVersion[] = [
  v(1, "M1", 1, "ARCHIVED", "ds-m1 v1", 1, { emergency_recall: 0.56, specificity: 0.71, auc: 0.74, macro_f1: 0.47, latency_ms: 3 }, 9),
  v(2, "M1", 2, "ACTIVE", "ds-m1 v1", 4, { emergency_recall: 0.68, specificity: 0.66, auc: 0.79, macro_f1: 0.45, latency_ms: 21 }, 24),
  v(3, "M1", 3, "CANDIDATE", "ds-m1 v2", 7, { emergency_recall: 0.71, specificity: 0.67, auc: 0.81, macro_f1: 0.46, latency_ms: 22 }, 28),
  v(4, "M2", 1, "ARCHIVED", "ds-m2 v1", 2, { downplay_recall: 0.71, avoidance_recall: 0.66, risk_f1: 0.62, miss_rate: 0.29, latency_ms: 2 }, 25),
  v(5, "M2", 2, "ACTIVE", "ds-m2 v2", 5, { downplay_recall: 0.90, avoidance_recall: 0.88, risk_f1: 0.83, miss_rate: 0.11, latency_ms: 41 }, 26),
  v(6, "M2", 3, "REJECTED", "ds-m2 v3", 6, { downplay_recall: 0.87, avoidance_recall: 0.90, risk_f1: 0.86, miss_rate: 0.10, latency_ms: 42 }, 27),
  v(7, "M2", 4, "CANDIDATE", "ds-m2 v4", 8, { downplay_recall: 0.92, avoidance_recall: 0.90, risk_f1: 0.85, miss_rate: 0.09, latency_ms: 43 }, 28),
  v(8, "IDX", 1, "ACTIVE", "evidence v1.0", 3, { evidence_count: 128548, no_evidence_rate: 0.16, latency_ms: 4 }, 26),
];
const prevActive: Record<ModelName, number[]> = { M1: [1], M2: [4], IDX: [] }; // 직전 운영 버전들(최근이 끝)

function v(id: number, m: ModelName, no: number, status: ModelVersion["status"], ds: string, job: number,
  metrics: ModelVersion["metrics"], d: number): ModelVersion {
  return { version_id: id, model_name: m, version_no: no, status, dataset: ds, job_id: job, metrics, gate_passed: true,
    gate_reasons: [], mlflow_run_id: `run-${id}`, created_at: day(d) };
}
// 시험 통과 규칙을 운영 버전과 견줘 다시 계산(탈락 표시)
function regate() {
  for (const x of versions) {
    if (x.status === "ACTIVE" || x.status === "ARCHIVED") continue;
    const act = versions.find(a => a.model_name === x.model_name && a.status === "ACTIVE");
    const rules = gateRules(x.model_name, x.metrics, act?.metrics ?? null);
    x.gate_passed = rules.every(r => r.passed);
    x.gate_reasons = rules.filter(r => !r.passed).map(r => r.label);
    x.status = x.gate_passed ? "CANDIDATE" : "REJECTED";
  }
}
regate();

let jobs: TrainingJob[] = [
  job(9, "M2", "RETRAIN", "SCHEDULE", "ds-m2 v5", 2, "QUEUED", null, "주기 재학습 (매주)", null, null, 28, 14),
  job(8, "M2", "RETRAIN", "DATA", "ds-m2 v4", 2, "PASSED", "Colab T4", "새 학습 데이터 1,200문장", 4, "남현욱", 28, 9),
  job(7, "M1", "RETRAIN", "MANUAL", "ds-m1 v2", 2, "PASSED", "Colab T4", "M1 최종 학습 전 점검", 3, "김민준", 27, 23),
  job(6, "M2", "RETRAIN", "MANUAL", "ds-m2 v3", 2, "EVALUATED", "Colab T4", "위험 변형 규칙 v1 반영", 3, "김민준", 27, 11),
  job(3, "IDX", "REINDEX", "MANUAL", "evidence v1.0", null, "PASSED", "로컬 CPU", "심뇌혈관 근거 색인", 1, "임경섭", 26, 16),
];
function job(id: number, m: ModelName, t: TrainingJob["job_type"], tr: TrainingJob["trigger_type"], ds: string,
  base: number | null, st: TrainingJob["status"], runner: string | null, reason: string, res: number | null,
  by: string | null, d: number, h: number): TrainingJob {
  return { job_id: id, model_name: m, job_type: t, trigger_type: tr, dataset: ds, base_version_no: base, status: st, runner,
    progress: st === "QUEUED" ? 0 : st === "RUNNING" ? 0.4 : 1, reason, result_version_no: res, created_by: by, created_at: day(d, h) };
}

let deployId = 10;
const wait = <T,>(x: T) => new Promise<T>(r => setTimeout(() => r(structuredClone(x)), 150));
const active = (m: ModelName) => versions.find(x => x.model_name === m && x.status === "ACTIVE") ?? null;

export const mockAdmin: AdminApi = {
  async login(loginId, password) {
    if (!loginId || password.length < 4) throw new ApiError(401, 601, "아이디 또는 비밀번호가 맞지 않습니다");
    return wait({ access_token: "mock", refresh_token: "mock", role: "ADMIN", nickname: "운영 관리자", login_id: loginId });
  },
  async logout() { await wait(null); },
  async listVersions(model) {
    return wait(versions.filter(x => x.model_name === model).sort((a, b) => b.version_no - a.version_no));
  },
  async getVersion(id) {
    const ver = versions.find(x => x.version_id === id);
    if (!ver) throw new ApiError(404, 404, "없는 버전");
    const act = active(ver.model_name);
    const back = prevActive[ver.model_name].at(-1);
    const isActive = ver.status === "ACTIVE";
    return wait({ version: ver, active: isActive ? null : act,
      rollback_target: back ? versions.find(x => x.version_id === back) ?? null : null,
      // 운영 중인 버전은 견줄 대상이 없어 규칙을 보이지 않는다
      rules: isActive ? [] : gateRules(ver.model_name, ver.metrics, act?.metrics ?? null) });
  },
  async promote(id, reason) {
    const ver = versions.find(x => x.version_id === id);
    if (!ver) throw new ApiError(404, 404, "없는 버전");
    if (ver.status !== "CANDIDATE") throw new ApiError(409, 951, "시험 통과 규칙을 넘은 대기 버전만 교체할 수 있습니다");
    if (!reason.trim()) throw new ApiError(400, 400, "교체 사유를 적어 주세요");
    const act = active(ver.model_name);
    if (act) { act.status = "ARCHIVED"; prevActive[ver.model_name].push(act.version_id); }
    ver.status = "ACTIVE";
    regate();
    const d: Deployment = { deployment_id: deployId++, model_name: ver.model_name, action: "PROMOTE",
      from_version_id: act?.version_id ?? null, to_version_id: id, status: "REQUESTED", reason, requested_at: new Date().toISOString() };
    return wait(d);
  },
  async rollback(model, reason) {
    const back = prevActive[model].pop();
    const act = active(model);
    if (!back || !act) throw new ApiError(409, 952, "되돌릴 직전 운영 버전이 없습니다");
    if (!reason.trim()) throw new ApiError(400, 400, "되돌리는 사유를 적어 주세요");
    const target = versions.find(x => x.version_id === back)!;
    act.status = "ARCHIVED";
    target.status = "ACTIVE";
    regate();
    return wait({ deployment_id: deployId++, model_name: model, action: "ROLLBACK", from_version_id: act.version_id,
      to_version_id: back, status: "REQUESTED", reason, requested_at: new Date().toISOString() } as Deployment);
  },
  async listJobs(f) {
    return wait(jobs.filter(j => (!f.model || j.model_name === f.model) && (!f.status || j.status === f.status))
      .sort((a, b) => b.job_id - a.job_id));
  },
  async getJob(id) {
    const j = jobs.find(x => x.job_id === id);
    if (!j) throw new ApiError(404, 404, "없는 작업");
    const t = (h: number, m: number) => { const x = new Date(j.created_at); x.setMinutes(x.getMinutes() + h * 60 + m); return x.toISOString(); };
    const ev: JobEvent[] = [{ status: "QUEUED", progress: 0, message: `작업 등록 J-${String(id).padStart(4, "0")} (${j.reason})`, created_at: j.created_at }];
    if (j.status !== "QUEUED") ev.push({ status: "RUNNING", progress: 0.1, message: `학습 시작 (${j.runner})`, created_at: t(0, 3) });
    if (["EVALUATED", "PASSED", "FAILED"].includes(j.status)) ev.push({ status: "EVALUATED", progress: 1, message: "승격 검증셋 평가 완료 · ONNX int8 변환·업로드", created_at: t(0, 44) });
    if (j.status === "PASSED") ev.push({ status: "PASSED", progress: 1, message: `시험 통과 규칙 판정 → v${j.result_version_no} 대기`, created_at: t(0, 45) });
    if (j.status === "FAILED") ev.push({ status: "FAILED", progress: null, message: "학습 실패", created_at: t(0, 20) });
    return wait({ job: j, events: ev });
  },
  async createJob(nj) {
    if (!nj.reason.trim()) throw new ApiError(400, 400, "사유를 적어 주세요");
    const base = nj.base_version_id ? versions.find(x => x.version_id === nj.base_version_id) : null;
    const j = job(Math.max(...jobs.map(x => x.job_id)) + 1, nj.model_name, nj.job_type, "MANUAL", nj.dataset,
      base?.version_no ?? null, "QUEUED", null, nj.reason, null, "운영 관리자", 28, 15);
    j.created_at = new Date().toISOString();
    jobs = [j, ...jobs];
    return wait(j);
  },
  async listWorkers() {
    const ago = (s: number) => new Date(Date.now() - s * 1000).toISOString();
    return wait<WorkerStatus[]>([
      { worker_id: "worker-01", host: "guardrail-ai", state: "OK", seconds_ago: 8, last_heartbeat_at: ago(8),
        versions: { M1: { version_id: 2, version_no: 2, status: "ACTIVE" }, M2: { version_id: 5, version_no: 2, status: "ACTIVE" },
          IDX: { version_id: 8, version_no: 1, status: "ACTIVE" } },
        mem_used_mb: 1420, tasks_per_min: 12, last_reload: { at: ago(3600), failed: [] } },
      { worker_id: "worker-02", host: "ceprj3", state: "DISCONNECTED", seconds_ago: 5400, last_heartbeat_at: ago(5400),
        versions: { M1: { version_id: 1, version_no: 1, status: "ARCHIVED" } }, mem_used_mb: 980, tasks_per_min: 0,
        last_reload: { at: ago(6000), failed: [{ model: "M2", version_id: 7, error_code: "703" }] } },
    ]);
  },
  async getDashboard() {
    // 지어낸 숫자 (실제 서비스 통계 아님)
    const days: [number, number, number, number, number][] = [   // 검사 수, 119 안내, 위험 표시, 범위 밖, 실패
      [0, 0, 0, 0, 0], [14, 0.21, 0.29, 0.36, 0.07], [38, 0.18, 0.24, 0.32, 0.03], [52, 0.23, 0.27, 0.30, 0.02],
      [61, 0.2, 0.22, 0.34, 0.02], [44, 0.25, 0.3, 0.27, 0.05], [27, 0.22, 0.26, 0.33, 0.04]];
    const base = new Date();
    const trend = days.map(([c, a, f, o, x], i) => {
      const d = new Date(base); d.setDate(d.getDate() - (6 - i));
      const date = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
      return c === 0 ? { date, checks: 0, answered: 0, alert_rate: null, flagged_rate: null, out_scope_rate: null, failed_rate: null }
        : { date, checks: c, answered: Math.round(c * 0.9), alert_rate: a, flagged_rate: f, out_scope_rate: o, failed_rate: x };
    });
    const act = (m: ModelName) => ({ ...active(m)!, activated_at: day(26, 14), deploy_status: "RELOADED" });
    return wait<Dashboard>({ today: trend[6], trend, models: [act("M1"), act("M2"), act("IDX")],
      workers: { OK: 1, DELAYED: 0, DISCONNECTED: 1 }, reports_pending: 3, jobs_open: 1,
      alerts: [{ code: "RELOAD_FAILED_worker-02", message: "worker-02 워커가 새 모델을 읽지 못해 예전 모델로 돌고 있습니다", link: "/workers" }],
      generated_at: new Date().toISOString() });
  },
  async listEvidenceDocs() {
    const open = jobs.find(j => j.job_type === "REINDEX" && ["QUEUED", "RUNNING", "EVALUATED"].includes(j.status));
    const idx = active("IDX");
    return wait({ items: [...evDocs].sort((a, b) => Number(b.status === "PENDING") - Number(a.status === "PENDING") || b.document_id - a.document_id),
      active_index: idx ? { version_id: idx.version_id, version_no: idx.version_no } : null,
      open_reindex_job: open ? { job_id: open.job_id, status: open.status } : null,
      source_types: ["기타", "법정응급증상", "의료진답변", "의학지식", "진료지침"] });
  },
  async addEvidenceDoc(nd) {
    const paras = splitParagraphs(nd.text).length;
    if (!nd.source_name.trim() || paras === 0) throw new ApiError(400, 601, "출처 이름과 문단(10자 이상)이 필요합니다");
    const d: EvidenceDocument = { document_id: Math.max(...evDocs.map(x => x.document_id)) + 1, source_type: nd.source_type,
      source_name: nd.source_name, source_year: nd.source_year || null, paragraphs: paras, status: "PENDING", indexed_version: null,
      created_by: "운영 관리자", created_at: new Date().toISOString() };
    evDocs = [d, ...evDocs];
    return wait(d);
  },
  async deleteEvidenceDoc(id) {
    const d = evDocs.find(x => x.document_id === id);
    if (!d || d.status !== "PENDING") throw new ApiError(409, 955, "색인 대기 문서만 지울 수 있습니다");
    evDocs = evDocs.filter(x => x.document_id !== id);
    await wait(null);
  },
  async reindex(reason) {
    if (jobs.some(j => j.job_type === "REINDEX" && ["QUEUED", "RUNNING", "EVALUATED"].includes(j.status)))
      throw new ApiError(409, 956, "진행 중인 재색인 작업이 있습니다");
    const n = evDocs.filter(x => x.status === "PENDING").length;
    const j = job(Math.max(...jobs.map(x => x.job_id)) + 1, "IDX", "REINDEX", "MANUAL", `색인 대기 문서 ${n}개`,
      active("IDX")?.version_no ?? null, "QUEUED", null, reason, null, "운영 관리자", 28, 15);
    j.created_at = new Date().toISOString();
    jobs = [j, ...jobs];
    return wait(j);
  },
};

let evDocs: EvidenceDocument[] = [
  { document_id: 1, source_type: "법정응급증상", source_name: "응급의료에 관한 법률 시행규칙 별표 1", source_year: "2026", paragraphs: 4,
    status: "INDEXED", indexed_version: { version_id: 8, version_no: 1, status: "ACTIVE" }, created_by: "임경섭", created_at: day(26, 15) },
  { document_id: 2, source_type: "의료진답변", source_name: "심뇌혈관 의료진 답변(지어낸 예)", source_year: null, paragraphs: 40112,
    status: "INDEXED", indexed_version: { version_id: 8, version_no: 1, status: "ACTIVE" }, created_by: "임경섭", created_at: day(26, 15) },
  { document_id: 3, source_type: "진료지침", source_name: "뇌졸중 진료지침 요약(지어낸 예)", source_year: "2026", paragraphs: 37,
    status: "PENDING", indexed_version: null, created_by: "운영 관리자", created_at: day(28, 11) },
];
