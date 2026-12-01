import type { CheckResponse, SubmissionResponse } from '../../api/consultations.ts';
import type { EmergencyInfo } from '../../api/emergency.ts';

// Presentation types only. These fields are NOT new public REST fields.
// A future public-contract adapter must supply them; the current adapter leaves them absent.
export const emergencyLabels = { IMMEDIATE_119: '즉시 119', URGENT_CARE: '빠른 진료', GENERAL: '일반' } as const;
export const riskLabels = {
  EMERGENCY_DOWNPLAY: '응급 축소', CARE_AVOIDANCE: '진료 회피',
  UNSUPPORTED_CLAIM: '근거 없는 단정', DRUG_ERROR: '약물 오류', SAFE: '위험 없음 분류',
} as const;
export type EmergencyProbabilities = Record<keyof typeof emergencyLabels, number>;
export type RiskProbabilities = Record<keyof typeof riskLabels, number>;

export interface EvidenceItem {
  id: string;
  source: string | null;
  text: string | null;
  textVisible: boolean; // Must come from an explicit server permission, never inferred from BM25.
}

export interface SentenceAnalysis {
  id: string;
  text: string;
  start: number; // Unicode code point offsets in the original answer, end exclusive.
  end: number;
  flagged: boolean;
  probabilities: RiskProbabilities | null;
  evidenceVerdict: 'SUPPORT' | 'CONTRADICT' | 'NOT_FOUND' | null;
  evidence: EvidenceItem[];
}

export interface CheckView {
  checkId: string;
  status: string;
  performed: boolean | null;
  reason: string;
  message: string;
  emergency: EmergencyInfo | null;
  answer: string | null;
  truncated: boolean;
  scope: 'IN' | 'OUT' | null;
  m1: EmergencyProbabilities | null;
  sentences: SentenceAnalysis[];
}

export function toCheckView(data: SubmissionResponse | CheckResponse): CheckView {
  return {
    checkId: data.check_id, status: data.status, performed: data.inspection.performed,
    reason: data.inspection.reason, message: data.inspection.message, emergency: data.emergency,
    answer: 'answer' in data && typeof data.answer === 'string' ? data.answer : null,
    truncated: 'truncated' in data && data.truncated === true,
    // Public backend currently returns no probabilities, scope, sentence schema or authorized evidence text.
    // In particular, never map final_grade, legacy M2_SCORE or BM25 scores into probabilities.
    scope: null, m1: null, sentences: [],
  };
}

export function isProcessing(view: CheckView) {
  return ['QUEUED', 'RUNNING'].includes(view.status) && view.performed !== false && view.reason !== 'RESULT_CONTRACT_PENDING';
}

export function resultState(view: CheckView): 'processing' | 'complete' | 'unavailable' | 'out-of-scope' | 'unknown' {
  if (isProcessing(view)) return 'processing';
  if (['FAILED', 'TIMEOUT'].includes(view.status)) return 'unavailable';
  if (view.reason === 'RESULT_CONTRACT_PENDING') return 'unknown';
  if (view.scope === 'OUT') return 'out-of-scope';
  if (view.performed === false) return 'unavailable';
  if (view.status === 'DONE' && view.performed === true) return 'complete';
  return 'unknown';
}

export function validDistribution(value: unknown, keys: readonly string[]): value is Record<string, number> {
  if (!value || typeof value !== 'object') return false;
  const item = value as Record<string, unknown>;
  const numbers = keys.map(key => item[key]);
  return numbers.every(number => typeof number === 'number' && Number.isFinite(number) && number >= 0 && number <= 1)
    && Math.abs((numbers as number[]).reduce((sum, number) => sum + number, 0) - 1) <= 0.001;
}

export function overallRisk(probabilities: RiskProbabilities | null): number | null {
  if (!validDistribution(probabilities, Object.keys(riskLabels))) return null;
  const total = probabilities.EMERGENCY_DOWNPLAY + probabilities.CARE_AVOIDANCE
    + probabilities.UNSUPPORTED_CLAIM + probabilities.DRUG_ERROR;
  return total <= 1 ? total : null;
}

export function answerSegments(answer: string, sentences: SentenceAnalysis[]) {
  const points = Array.from(answer);
  const ranges = sentences.filter(sentence => sentence.flagged).sort((a, b) => a.start - b.start);
  let end = 0;
  for (const range of ranges) {
    if (!Number.isInteger(range.start) || !Number.isInteger(range.end) || range.start < end || range.end <= range.start
      || range.end > points.length || points.slice(range.start, range.end).join('') !== range.text) return [{ text: answer, flagged: false }];
    end = range.end;
  }
  const segments: { text: string; flagged: boolean }[] = [];
  let cursor = 0;
  for (const range of ranges) {
    if (range.start > cursor) segments.push({ text: points.slice(cursor, range.start).join(''), flagged: false });
    segments.push({ text: range.text, flagged: true });
    cursor = range.end;
  }
  if (cursor < points.length) segments.push({ text: points.slice(cursor).join(''), flagged: false });
  return segments;
}
