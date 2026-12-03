import { api, login as realLogin, logout as realLogout } from "./client";
import { mockAdmin } from "./mock";
import type { Dashboard, Deployment, EvidenceDocList, EvidenceDocument, NewEvidenceDoc, JobDetail, ModelName, ModelVersion, NewJob, Session, TrainingJob, VersionDetail, WorkerStatus } from "./types";

// 화면이 부르는 함수 모음. VITE_USE_MOCK=1이면 백엔드 없이 가짜 데이터로 돈다(같은 함수·같은 모양)
export interface AdminApi {
  login(loginId: string, password: string): Promise<Session>;
  logout(): Promise<void>;
  listVersions(model: ModelName): Promise<ModelVersion[]>;
  getVersion(versionId: number): Promise<VersionDetail>;
  promote(versionId: number, reason: string): Promise<Deployment>;
  rollback(model: ModelName, reason: string): Promise<Deployment>;
  listJobs(filter: { model?: ModelName; status?: string }): Promise<TrainingJob[]>;
  getJob(jobId: number): Promise<JobDetail>;
  createJob(job: NewJob): Promise<TrainingJob>;
  listWorkers(): Promise<WorkerStatus[]>;
  getDashboard(): Promise<Dashboard>;
  listEvidenceDocs(): Promise<EvidenceDocList>;
  addEvidenceDoc(doc: NewEvidenceDoc): Promise<EvidenceDocument>;
  deleteEvidenceDoc(documentId: number): Promise<void>;
  reindex(reason: string): Promise<TrainingJob>;
}

const q = (o: Record<string, string | undefined>) => {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(o)) if (v) p.set(k, v);
  const s = p.toString();
  return s ? `?${s}` : "";
};

export const realAdmin: AdminApi = {
  login: realLogin,
  logout: realLogout,
  listVersions: async (model) => (await api<{ items: ModelVersion[] }>("GET", `/api/admin/model-versions${q({ model })}`)).items,
  getVersion: (id) => api<VersionDetail>("GET", `/api/admin/model-versions/${id}`),
  promote: async (id, reason) => (await api<{ deployment: Deployment }>("POST", `/api/admin/model-versions/${id}/promotion`, { reason })).deployment,
  rollback: async (model, reason) => (await api<{ deployment: Deployment }>("POST", `/api/admin/models/${model}/rollback`, { reason })).deployment,
  listJobs: async (f) => (await api<{ items: TrainingJob[] }>("GET", `/api/admin/training-jobs${q({ model: f.model, status: f.status })}`)).items,
  getJob: (id) => api<JobDetail>("GET", `/api/admin/training-jobs/${id}`),
  createJob: async (job) => (await api<{ job: TrainingJob }>("POST", "/api/admin/training-jobs", job)).job,
  listWorkers: async () => (await api<{ items: WorkerStatus[] }>("GET", "/api/admin/workers")).items,
  getDashboard: () => api<Dashboard>("GET", "/api/admin/dashboard"),
  listEvidenceDocs: () => api<EvidenceDocList>("GET", "/api/admin/evidence-documents"),
  addEvidenceDoc: async (doc) => (await api<{ document: EvidenceDocument }>("POST", "/api/admin/evidence-documents", doc)).document,
  deleteEvidenceDoc: async (id) => { await api("DELETE", `/api/admin/evidence-documents/${id}`); },
  reindex: async (reason) => (await api<{ job: TrainingJob }>("POST", "/api/admin/evidence-documents/reindex", { reason })).job,
};

export const USE_MOCK = import.meta.env.VITE_USE_MOCK === "1";
export const adminApi: AdminApi = USE_MOCK ? mockAdmin : realAdmin;
