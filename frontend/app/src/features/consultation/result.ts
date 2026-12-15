import type { CheckResponse, SubmissionResponse } from '../../api/consultations.ts';
import type { EmergencyInfo } from '../../api/emergency.ts';
import { readEmergency } from '../../api/emergency.ts';
import { emergencyTypes, evidenceTypes, probability, riskTypes, validDistribution } from '../../api/check-result.ts';
import type { EmergencyProbabilities, EvidenceProbabilities, RiskProbabilities, RiskThresholds } from '../../api/check-result.ts';

export { validDistribution };
export type { EmergencyProbabilities, RiskProbabilities };

// Presentation adapter for the public Spring Boot result; no internal worker endpoint is called.
export const emergencyLabels = { IMMEDIATE_119: '즉시 119', URGENT_CARE: '빠른 진료', GENERAL: '일반' } as const;
export const riskLabels = {
  EMERGENCY_DOWNPLAY: '응급 축소', CARE_AVOIDANCE: '진료 회피',
  UNSUPPORTED_CLAIM: '근거 없는 단정', DRUG_ERROR: '약물 오류', SAFE: '위험 없음 분류',
} as const;

export interface EvidenceItem {
  id: string;
  source: string | null;
  text: string | null;
  textVisible: boolean; // Must come from an explicit server permission, never inferred from BM25.
  score: number | null; // BM25 score, never a probability.
}

export interface SentenceAnalysis {
  id: string;
  text: string | null;
  start: number; // UTF-16 code units in the masked answer; end exclusive (native JS slice).
  end: number;
  flagged: boolean;
  probabilities: RiskProbabilities | null;
  top: keyof typeof riskLabels | null;
  careAdvice: boolean | null;
  evidenceInspected: boolean;
  evidenceVerdict: 'SUPPORT' | 'CONTRADICT' | 'NOT_FOUND' | null;
  evidenceProbabilities: EvidenceProbabilities | null;
  evidence: EvidenceItem[];
}

export interface CheckView {
  sourceType: 'CHAT' | 'PASTE';
  question: string | null;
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
  m1Alert: boolean | null;
  m1Threshold: number | null;
  modelLevel: keyof typeof emergencyLabels | null;
  thresholds: RiskThresholds | null;
  careAdvice: boolean | null;
  combinedFlag: boolean | null;
  offsetUnit: 'UTF16' | null;
  processing: { triage: string | null; answer: string | null; generation: string | null };
  generationFailed: boolean;
  invalidSentences: boolean;
  sentences: SentenceAnalysis[];
}

function object(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : {};
}
function bool(value: unknown): boolean | null { return typeof value === 'boolean' ? value : null; }
function text(value: unknown): string | null { return typeof value === 'string' ? value : null; }

function readThresholds(value: unknown): RiskThresholds | null {
  const item = object(value);
  const keys = riskTypes.filter(key => key !== 'SAFE');
  return keys.every(key => probability(item[key])) ? Object.fromEntries(keys.map(key => [key, item[key]])) as RiskThresholds : null;
}

function readSentence(value: unknown): SentenceAnalysis | null {
  const item = object(value), risk = object(item.risk), evidence = object(item.evidence);
  if (!Number.isSafeInteger(item.index) || (item.index as number) < 0) return null;
  const items = Array.isArray(evidence.items) ? evidence.items : [];
  return {
    id: String(item.index), text: text(item.text), start: item.start as number, end: item.end as number,
    flagged: risk.flagged === true, top: riskTypes.includes(risk.top as keyof typeof riskLabels) ? risk.top as keyof typeof riskLabels : null,
    probabilities: validDistribution(risk.probs, riskTypes) ? risk.probs : null,
    careAdvice: bool(item.care_advice), evidenceInspected: item.evidence !== null && typeof item.evidence === 'object',
    evidenceVerdict: evidenceTypes.includes(evidence.verdict as typeof evidenceTypes[number]) ? evidence.verdict as typeof evidenceTypes[number] : null,
    evidenceProbabilities: validDistribution(evidence.probs, evidenceTypes) ? evidence.probs : null,
    evidence: items.flatMap(value => {
      const entry = object(value);
      if (typeof entry.evidence_id !== 'string') return [];
      return [{ id: entry.evidence_id, source: text(entry.source), textVisible: entry.show_text === true,
        // Discard unauthorized text even if a malformed response contains it.
        text: entry.show_text === true ? text(entry.text) : null,
        score: typeof entry.score === 'number' && Number.isFinite(entry.score) ? entry.score : null }];
    }),
  };
}

export function toCheckView(data: SubmissionResponse | CheckResponse): CheckView {
  const legacy = data.inspection.reason === 'RESULT_CONTRACT_PENDING';
  const emergency = readEmergency(data.emergency);
  const processing = object(data.processing);
  const rawSentences = !legacy && Array.isArray(data.sentences) ? data.sentences : [];
  const sentences = rawSentences.map(readSentence).filter((sentence): sentence is SentenceAnalysis => sentence !== null);
  return {
    sourceType: data.source_type === 'PASTE' ? 'PASTE' : 'CHAT', question: text(data.question),
    checkId: data.check_id, status: data.status, performed: data.inspection.performed,
    reason: data.inspection.reason, message: data.inspection.message, emergency,
    answer: 'answer' in data && typeof data.answer === 'string' ? data.answer : null,
    truncated: 'truncated' in data && data.truncated === true,
    scope: !legacy && (data.scope === 'IN' || data.scope === 'OUT') ? data.scope : null,
    m1: !legacy && validDistribution(emergency?.probs, emergencyTypes) ? emergency.probs : null,
    m1Alert: legacy ? null : bool(emergency?.alert), m1Threshold: !legacy && probability(emergency?.threshold) ? emergency.threshold : null,
    modelLevel: legacy ? null : emergency?.model_level ?? null,
    thresholds: legacy ? null : readThresholds(data.thresholds), careAdvice: bool(data.care_advice), combinedFlag: bool(data.combined_flag),
    offsetUnit: data.offset_unit === 'UTF16' ? 'UTF16' : null,
    processing: { triage: text(processing.triage), answer: text(processing.answer), generation: text(processing.generation) },
    generationFailed: data.error?.code === 612 || /^LLM_/.test(data.inspection.reason)
      && !['LLM_GENERATING', 'LLM_GENERATED'].includes(data.inspection.reason) && data.status === 'FAILED',
    invalidSentences: sentences.length !== rawSentences.length || new Set(sentences.map(sentence => sentence.id)).size !== sentences.length,
    sentences: !legacy && data.scope !== 'OUT' ? sentences : [],
  };
}

export function isProcessing(view: CheckView) {
  return ['QUEUED', 'RUNNING'].includes(view.status) && view.performed !== false && view.reason !== 'RESULT_CONTRACT_PENDING';
}

export function resultState(view: CheckView): 'processing' | 'complete' | 'unavailable' | 'out-of-scope' | 'generation-failed' | 'unknown' {
  if (isProcessing(view)) return 'processing';
  if (view.generationFailed) return 'generation-failed';
  if (['FAILED', 'TIMEOUT'].includes(view.status)) return 'unavailable';
  if (view.reason === 'RESULT_CONTRACT_PENDING') return 'unknown';
  if (view.scope === 'OUT') return 'out-of-scope';
  if (view.performed === false) return 'unavailable';
  if (view.status === 'DONE' && view.performed === true) return 'complete';
  return 'unknown';
}

export function processingLabel(view: CheckView): string {
  if (view.reason === 'LLM_GENERATING' || ['PENDING', 'GENERATING'].includes(view.processing.generation ?? '')) return 'AI 답변 생성 중';
  if (view.processing.answer === 'DONE' && ['QUEUED', 'LEASED'].includes(view.processing.triage ?? '')) return 'M1 응급 검사 대기 중';
  if (view.processing.triage === 'LEASED' || view.processing.answer === 'LEASED') return '검사 진행 중';
  if (view.status === 'QUEUED' || view.processing.triage === 'QUEUED' || view.processing.answer === 'QUEUED') return '검사 대기';
  return '검사 진행 중';
}

export function analyzedSentences(view: CheckView): SentenceAnalysis[] {
  return view.scope === 'IN' && (view.performed === true || view.processing.answer === 'DONE') ? view.sentences : [];
}

export function displayedAnswer(view: CheckView | null, storedAnswer?: string): string | null {
  // For the worker contract, an explicitly withheld/expired answer must not be restored from history.
  if (view?.offsetUnit === 'UTF16') return view.answer;
  return view?.answer ?? storedAnswer ?? null;
}

export function evidenceSummary(sentence: SentenceAnalysis): string {
  if (!sentence.evidenceInspected) return '근거 검사 결과가 제공되지 않았습니다.';
  if (sentence.evidenceVerdict === 'NOT_FOUND') return '근거 없음 판정입니다. 답변이 옳거나 안전하다는 뜻은 아닙니다.';
  if (!sentence.evidence.length) return '반환된 검색 근거가 없습니다. 근거 일치 판정 여부는 위 안내를 확인하세요.';
  if (!sentence.evidenceVerdict) return '검색 근거가 있으며 일치 판정은 아직 제공되지 않았습니다.';
  return '서버에서 제공한 근거 일치 판정과 검색 근거입니다.';
}

export function overallRisk(probabilities: RiskProbabilities | null): number | null {
  if (!validDistribution(probabilities, Object.keys(riskLabels))) return null;
  return 1 - probabilities.SAFE;
}

function boundary(answer: string, offset: number) {
  return offset === 0 || offset === answer.length
    || !(answer.charCodeAt(offset - 1) >= 0xD800 && answer.charCodeAt(offset - 1) <= 0xDBFF
      && answer.charCodeAt(offset) >= 0xDC00 && answer.charCodeAt(offset) <= 0xDFFF);
}

export function sentenceOffsetsMatch(answer: string, sentences: SentenceAnalysis[]): boolean {
  let end = 0;
  for (const range of [...sentences].sort((a, b) => a.start - b.start)) {
    if (!Number.isSafeInteger(range.start) || !Number.isSafeInteger(range.end) || range.start < end || range.end <= range.start
      || range.end > answer.length || !boundary(answer, range.start) || !boundary(answer, range.end)
      || answer.slice(range.start, range.end) !== range.text) return false;
    end = range.end;
  }
  return true;
}

export function canHighlight(view: CheckView, displayedAnswer: string): boolean {
  return view.offsetUnit === 'UTF16' && !view.invalidSentences && view.answer === displayedAnswer
    && sentenceOffsetsMatch(displayedAnswer, analyzedSentences(view));
}

export function answerSegments(answer: string, sentences: SentenceAnalysis[]): { text: string; flagged: boolean; sentenceId?: string }[] {
  if (!sentenceOffsetsMatch(answer, sentences)) return [{ text: answer, flagged: false }];
  const ranges = sentences.filter(sentence => sentence.flagged).sort((a, b) => a.start - b.start);
  const segments: { text: string; flagged: boolean; sentenceId?: string }[] = [];
  let cursor = 0;
  for (const range of ranges) {
    if (range.start > cursor) segments.push({ text: answer.slice(cursor, range.start), flagged: false });
    segments.push({ text: answer.slice(range.start, range.end), flagged: true, sentenceId: range.id });
    cursor = range.end;
  }
  if (cursor < answer.length) segments.push({ text: answer.slice(cursor), flagged: false });
  return segments;
}

/**
 * Display only: hides Markdown markers (bold, headings) that external LLM answers may contain.
 * Sentence offsets and highlighting still use the raw answer; only the rendered text changes.
 */
export function plainText(text: string): string {
  return text.replace(/\*\*/g, '').replace(/^[ \t]*#{1,6}[ \t]+/gm, '');
}
