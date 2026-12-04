// GET /api/checks/{checkId}: WorkerResultReader's PUBLIC response, not worker uploads.
export const emergencyTypes = ['IMMEDIATE_119', 'URGENT_CARE', 'GENERAL'] as const;
export const riskTypes = ['EMERGENCY_DOWNPLAY', 'CARE_AVOIDANCE', 'UNSUPPORTED_CLAIM', 'DRUG_ERROR', 'SAFE'] as const;
export const evidenceTypes = ['SUPPORT', 'CONTRADICT', 'NOT_FOUND'] as const;
export type EmergencyProbabilities = Record<typeof emergencyTypes[number], number>;
export type RiskProbabilities = Record<typeof riskTypes[number], number>;
export type RiskThresholds = Record<Exclude<typeof riskTypes[number], 'SAFE'>, number>;
export type EvidenceProbabilities = Record<typeof evidenceTypes[number], number>;

export interface PublicSentence {
  index: number;
  start: number;
  end: number;
  text: string | null;
  care_advice: boolean;
  risk: { probs: RiskProbabilities | null; top: typeof riskTypes[number]; flagged: boolean } | null;
  evidence: {
    verdict: typeof evidenceTypes[number] | null;
    probs: EvidenceProbabilities | null;
    items: { evidence_id: string; score: number; source: string | null; show_text: boolean; text: string | null }[];
  } | null;
}

export interface CheckResultFields {
  source_type?: 'CHAT' | 'PASTE';
  source_ai?: string | null;
  question?: string | null;
  // Optional for legacy checks and the worker-disabled submission response.
  answer?: string | null;
  scope?: 'IN' | 'OUT' | null;
  care_advice?: boolean | null;
  combined_flag?: boolean | null;
  thresholds?: RiskThresholds | null;
  offset_unit?: 'UTF16';
  sentences?: PublicSentence[];
  truncated?: boolean;
  processing?: { triage: string | null; answer: string | null; generation: string };
  model_versions?: { M1?: number; M2?: number; IDX?: number };
  latency_ms?: number | null;
  error?: { code: number; message: string };
}

export function probability(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 && value <= 1;
}

export function validDistribution<T extends string>(value: unknown, keys: readonly T[]): value is Record<T, number> {
  if (!value || typeof value !== 'object') return false;
  const item = value as Record<string, unknown>;
  const numbers = keys.map(key => item[key]);
  return numbers.every(probability)
    && Math.abs((numbers as number[]).reduce((sum, number) => sum + number, 0) - 1) <= 0.001;
}
