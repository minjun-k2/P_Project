// 관리자 API 응답 모양 (관리자API_초안.md, DB: MODEL_VERSION·VERSION_METRIC·DEPLOYMENT·TRAINING_JOB·JOB_EVENT)

export type ModelName = "M1" | "M2" | "IDX";
export type VersionStatus = "CANDIDATE" | "ACTIVE" | "REJECTED" | "ARCHIVED";
export type JobStatus = "QUEUED" | "RUNNING" | "EVALUATED" | "PASSED" | "FAILED";
export type JobType = "RETRAIN" | "REINDEX";
export type TriggerType = "MANUAL" | "SCHEDULE" | "DATA";

/** 지표 이름 → 값 (승격 검증셋 split=promo) */
export type Metrics = Record<string, number>;

export interface ModelVersion {
  version_id: number;
  model_name: ModelName;
  version_no: number;
  status: VersionStatus;
  dataset: string | null; // 예: "ds-m2 v4"
  job_id: number | null;
  metrics: Metrics;
  gate_passed: boolean;
  gate_reasons: string[]; // 통과하지 못한 규칙 (탈락 이유)
  mlflow_run_id: string | null;
  created_at: string; // ISO
}

export interface GateRule {
  label: string;
  passed: boolean;
}

export interface VersionDetail {
  version: ModelVersion;
  active: ModelVersion | null;          // 지금 운영 버전 (비교 대상)
  rollback_target: ModelVersion | null; // 되돌리면 돌아갈 직전 운영 버전
  rules: GateRule[];
}

export interface Deployment {
  deployment_id: number;
  model_name: ModelName;
  action: "PROMOTE" | "ROLLBACK";
  from_version_id: number | null;
  to_version_id: number;
  status: "REQUESTED" | "RELOADED" | "FAILED";
  reason: string;
  requested_at: string;
}

export interface TrainingJob {
  job_id: number;
  model_name: ModelName;
  job_type: JobType;
  trigger_type: TriggerType;
  dataset: string | null;
  base_version_no: number | null;
  status: JobStatus;
  runner: string | null;
  progress: number | null;
  reason: string;
  result_version_no: number | null;
  created_by: string | null;
  created_at: string;
}

export interface JobEvent {
  status: JobStatus;
  progress: number | null;
  message: string;
  created_at: string;
}

export interface JobDetail {
  job: TrainingJob;
  events: JobEvent[];
}

export interface NewJob {
  model_name: ModelName;
  job_type: JobType;
  dataset: string;
  base_version_id: number | null;
  reason: string;
}

/** 워커 상태 (WORKER_STATUS). 마지막 신호로부터 45초 이내 정상, 120초 이내 지연, 넘으면 끊김 */
export type WorkerState = "OK" | "DELAYED" | "DISCONNECTED";

export interface WorkerStatus {
  worker_id: string;
  host: string;
  state: WorkerState;
  seconds_ago: number;
  last_heartbeat_at: string;
  versions: Partial<Record<ModelName, { version_id: number; version_no?: number; status?: VersionStatus }>>;
  mem_used_mb: number | null;
  tasks_per_min: number | null;
  last_reload: { at: string; failed: { model: ModelName; version_id: number; error_code: string }[] } | null;
}

export interface Session {
  access_token: string;
  refresh_token: string;
  role: string;
  nickname: string | null;
  login_id: string;
}
