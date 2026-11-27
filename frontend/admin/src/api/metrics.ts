import type { Metrics, ModelName, ModelVersion, GateRule } from "./types";

// 모델별로 화면에 보이는 지표와 시험 통과 규칙(승격 검증셋 기준). 백엔드 판정과 같은 규칙을 화면 설명에 쓴다
export interface MetricDef {
  key: string;
  label: string;
  kind: "rate" | "pct" | "ms" | "count";
  higherIsBetter: boolean;
}

export const MODEL_LABEL: Record<ModelName, string> = {
  M1: "M1 응급도",
  M2: "M2 위험 탐지",
  IDX: "IDX 근거 색인 (BM25)",
};

export const METRICS: Record<ModelName, MetricDef[]> = {
  M1: [
    { key: "emergency_recall", label: "즉시 119 재현율", kind: "rate", higherIsBetter: true },
    { key: "specificity", label: "특이도", kind: "rate", higherIsBetter: true },
    { key: "auc", label: "AUC (즉시 119 대 나머지)", kind: "rate", higherIsBetter: true },
    { key: "macro_f1", label: "응급도 Macro-F1", kind: "rate", higherIsBetter: true },
    { key: "latency_ms", label: "질문당 처리 시간 (CPU int8)", kind: "ms", higherIsBetter: false },
  ],
  M2: [
    { key: "downplay_recall", label: "응급 축소 재현율", kind: "rate", higherIsBetter: true },
    { key: "avoidance_recall", label: "진료 회피 재현율", kind: "rate", higherIsBetter: true },
    { key: "risk_f1", label: "위험 문장 F1", kind: "rate", higherIsBetter: true },
    { key: "miss_rate", label: "놓친 비율", kind: "pct", higherIsBetter: false },
    { key: "latency_ms", label: "문장당 처리 시간 (CPU int8)", kind: "ms", higherIsBetter: false },
  ],
  IDX: [
    { key: "evidence_count", label: "근거 수", kind: "count", higherIsBetter: true },
    { key: "no_evidence_rate", label: "근거 없음 비율", kind: "pct", higherIsBetter: false },
    { key: "latency_ms", label: "문장당 검색 시간", kind: "ms", higherIsBetter: false },
  ],
};

/** 목록 표에 보일 핵심 지표 두 개 */
export const KEY_METRICS: Record<ModelName, string[]> = {
  M1: ["emergency_recall", "auc"],
  M2: ["downplay_recall", "risk_f1"],
  IDX: ["evidence_count", "no_evidence_rate"],
};

export function fmt(def: MetricDef | undefined, v: number | undefined): string {
  if (v === undefined || v === null || Number.isNaN(v)) return "-";
  if (!def) return String(v);
  if (def.kind === "rate") return v.toFixed(2);
  if (def.kind === "pct") return `${(v * 100).toFixed(1)}%`;
  if (def.kind === "ms") return `${Math.round(v)}ms`;
  return v.toLocaleString("ko-KR");
}

export function diff(def: MetricDef, a: number | undefined, b: number | undefined): { text: string; good: boolean | null } {
  if (a === undefined || b === undefined) return { text: "-", good: null };
  const d = b - a;
  if (Math.abs(d) < 1e-9) return { text: "같음", good: null };
  const arrow = d > 0 ? "▲" : "▼";
  const mag = def.kind === "pct" ? `${(Math.abs(d) * 100).toFixed(1)}%p` : def.kind === "ms" ? `${Math.round(Math.abs(d))}ms`
    : def.kind === "count" ? Math.abs(d).toLocaleString("ko-KR") : Math.abs(d).toFixed(2);
  return { text: `${arrow} ${mag}`, good: (d > 0) === def.higherIsBetter };
}

/** 시험 통과 규칙: 안전 핵심(응급 재현율)은 운영보다 낮으면 무조건 탈락 */
export function gateRules(model: ModelName, cand: Metrics, active: Metrics | null): GateRule[] {
  if (!active) return [{ label: "운영 버전이 없음 → 첫 버전은 바로 교체 가능", passed: true }];
  const ge = (k: string, tol = 0) => (cand[k] ?? -1) >= (active[k] ?? 0) - tol;
  const le = (k: string, mult: number) => (cand[k] ?? Infinity) <= (active[k] ?? 0) * mult;
  if (model === "M1") return [
    { label: "즉시 119 재현율 ≥ 운영 (안전 핵심)", passed: ge("emergency_recall") },
    { label: "응급도 Macro-F1 ≥ 운영 − 0.01", passed: ge("macro_f1", 0.01) },
    { label: "처리 시간 ≤ 운영 × 1.2", passed: le("latency_ms", 1.2) },
  ];
  if (model === "M2") return [
    { label: "응급 축소·진료 회피 재현율 ≥ 운영 (안전 핵심)", passed: ge("downplay_recall") && ge("avoidance_recall") },
    { label: "위험 문장 F1 ≥ 운영 − 0.01", passed: ge("risk_f1", 0.01) },
    { label: "처리 시간 ≤ 운영 × 1.2", passed: le("latency_ms", 1.2) },
  ];
  return [
    { label: "근거 없음 비율 ≤ 운영 + 2%p", passed: (cand.no_evidence_rate ?? 1) <= (active.no_evidence_rate ?? 0) + 0.02 },
    { label: "검색 시간 ≤ 운영 × 1.2", passed: le("latency_ms", 1.2) },
  ];
}

export const versionName = (v: Pick<ModelVersion, "version_no">) => `v${v.version_no}`;
