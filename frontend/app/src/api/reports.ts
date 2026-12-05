import { ApiError } from './client.ts';
import type { AuthenticatedRequester } from './consultations.ts';
import type { ApiResponse } from './types.ts';

export const reportTypes = ['FALSE_ALARM', 'MISSED_RISK', 'EVIDENCE_ERROR', 'EMERGENCY_MISS'] as const;
export type ReportType = typeof reportTypes[number];
export type ReportStatus = 'PENDING' | 'ACCEPTED' | 'REJECTED';
export const reportLabels: Record<ReportType, string> = {
  FALSE_ALARM: '위험하지 않은데 경고했어요', MISSED_RISK: '위험한데 놓쳤어요',
  EVIDENCE_ERROR: '근거 자료가 맞지 않아요', EMERGENCY_MISS: '응급 안내가 필요했어요',
};
export const shortReportLabels: Record<ReportType, string> = {
  FALSE_ALARM: '잘못된 경고', MISSED_RISK: '놓친 위험', EVIDENCE_ERROR: '근거 오류', EMERGENCY_MISS: '응급 안내 누락',
};
export const reportStatusLabels: Record<ReportStatus, string> = { PENDING: '접수', ACCEPTED: '처리 완료 · 채택', REJECTED: '처리 완료 · 기각' };
export interface ReportTarget { sentence_index: number | null; label: string; types: ReportType[]; evidence_ids: string[] }
export interface ReportTargets extends ApiResponse {
  check_id: string; source_type: 'CHAT' | 'PASTE'; session_title: string; content_allowed: boolean; targets: ReportTarget[];
}
export interface ReportRequest { check_id: string; sentence_index?: number; type: ReportType; content?: string }
export interface ReportRecord {
  report_id: string; check_id: string; sentence_index: number | null; type: ReportType; content: string | null;
  status: ReportStatus; session_title: string; source_type: 'CHAT' | 'PASTE'; target_deleted: boolean;
  target_model: string | null; original_label: string | null; created_at: string;
  review: { decision: 'ACCEPT' | 'REJECT'; reviewed_at: string } | null;
}
export interface ReportPage extends ApiResponse { reports: ReportRecord[]; page: number; size: number; total: number }
function invalid() { return new ApiError('신고 응답을 확인할 수 없습니다.', 'protocol'); }
function object(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw invalid();
  return value as Record<string, unknown>;
}
function checkId(value: unknown): value is string { return typeof value === 'string' && /^[A-Za-z0-9_-]{1,20}$/.test(value); }
function reportId(value: unknown): value is string { return typeof value === 'string' && /^R-[1-9][0-9]{0,18}$/.test(value); }
function index(value: unknown): value is number | null { return value === null || Number.isSafeInteger(value) && (value as number) >= 0 && (value as number) <= 32767; }
function reportType(value: unknown): value is ReportType { return reportTypes.includes(value as ReportType); }
function nullableText(value: unknown): value is string | null { return value === null || typeof value === 'string'; }
function date(value: unknown): value is string { return typeof value === 'string' && Number.isFinite(Date.parse(value)); }

export function reportInputError(input: ReportRequest, options: ReportTargets | null): string | null {
  if (!options || !checkId(input.check_id) || options.check_id !== input.check_id) return '신고 대상을 먼저 확인해 주세요.';
  const target = options.targets.find(t => t.sentence_index === (input.sentence_index ?? null));
  if (!target || !target.types.includes(input.type)) return '이 대상에서 신고할 수 있는 유형을 선택해 주세요.';
  if (input.content !== undefined && (typeof input.content !== 'string' || Array.from(input.content).length > 500)) return '추가 설명은 500자 이하로 입력해 주세요.';
  if (!options.content_allowed && input.content?.trim()) return '저장 미동의 상태에서는 추가 설명 없이 유형과 대상만 신고할 수 있습니다.';
  return null;
}

function record(value: unknown): ReportRecord {
  const r = object(value);
  if (!reportId(r.report_id) || !checkId(r.check_id) || !index(r.sentence_index) || !reportType(r.type)
    || !nullableText(r.content) || !['PENDING', 'ACCEPTED', 'REJECTED'].includes(r.status as string)
    || typeof r.session_title !== 'string' || !['CHAT', 'PASTE'].includes(r.source_type as string)
    || typeof r.target_deleted !== 'boolean' || !nullableText(r.target_model) || !nullableText(r.original_label) || !date(r.created_at)) throw invalid();
  let review: ReportRecord['review'] = null;
  if (r.review !== null) {
    const v = object(r.review);
    if (!['ACCEPT', 'REJECT'].includes(v.decision as string) || !date(v.reviewed_at)) throw invalid();
    review = { decision: v.decision as 'ACCEPT' | 'REJECT', reviewed_at: v.reviewed_at };
  }
  return { report_id: r.report_id, check_id: r.check_id, sentence_index: r.sentence_index, type: r.type,
    content: r.target_deleted ? null : r.content, status: r.status as ReportStatus, session_title: r.session_title,
    source_type: r.source_type as 'CHAT' | 'PASTE', target_deleted: r.target_deleted,
    target_model: r.target_model, original_label: r.original_label, created_at: r.created_at, review };
}

export class ReportsApi {
  constructor(private readonly authenticated: AuthenticatedRequester) {}
  async targets(id: string, signal?: AbortSignal): Promise<ReportTargets> {
    if (!checkId(id)) throw invalid();
    const data = await this.authenticated.request<ReportTargets>(`/api/checks/${id}/report-targets`, { signal });
    if (data.check_id !== id || !['CHAT', 'PASTE'].includes(data.source_type) || typeof data.session_title !== 'string'
      || typeof data.content_allowed !== 'boolean' || !Array.isArray(data.targets) || !data.targets.length) throw invalid();
    const seen = new Set<number | null>();
    const targets = data.targets.map(raw => {
      const t = object(raw);
      if (!index(t.sentence_index) || seen.has(t.sentence_index) || typeof t.label !== 'string' || !Array.isArray(t.types)
        || !t.types.length || !t.types.every(reportType) || !Array.isArray(t.evidence_ids)
        || !t.evidence_ids.every(id => typeof id === 'string' && /^[A-Za-z0-9_-]{1,12}$/.test(id))) throw invalid();
      seen.add(t.sentence_index);
      return { sentence_index: t.sentence_index, label: t.label, types: [...t.types] as ReportType[], evidence_ids: [...t.evidence_ids] as string[] };
    });
    return { result_code: data.result_code, result_msg: data.result_msg, check_id: id, source_type: data.source_type,
      session_title: data.session_title, content_allowed: data.content_allowed, targets };
  }
  async create(input: ReportRequest, options: ReportTargets) {
    const message = reportInputError(input, options);
    if (message) throw new ApiError(message, 'server', 400, 601);
    // Send only the public contract. Never send displayed answer, raw question, owner or review fields.
    const body: ReportRequest = { check_id: input.check_id, type: input.type };
    if (input.sentence_index !== undefined) body.sentence_index = input.sentence_index;
    if (input.content?.trim()) body.content = input.content;
    const data = await this.authenticated.request<ApiResponse & { report_id: string }>('/api/reports', { method: 'POST', body });
    if (data.result_code !== 201 || !reportId(data.report_id)) throw invalid();
    return data.report_id;
  }
  async list(page = 0, size = 20, signal?: AbortSignal): Promise<ReportPage> {
    if (!Number.isSafeInteger(page) || page < 0 || !Number.isSafeInteger(size) || size < 1 || size > 100) throw invalid();
    const data = await this.authenticated.request<ReportPage>(`/api/users/me/reports?page=${page}&size=${size}`, { signal });
    if (!Array.isArray(data.reports) || data.page !== page || data.size !== size || !Number.isSafeInteger(data.total) || data.total < 0) throw invalid();
    return { result_code: data.result_code, result_msg: data.result_msg, page, size, total: data.total, reports: data.reports.map(record) };
  }
  async detail(id: string, signal?: AbortSignal): Promise<ReportRecord> {
    if (!reportId(id)) throw invalid();
    const data = await this.authenticated.request<ApiResponse & { report: ReportRecord }>(`/api/users/me/reports/${id}`, { signal });
    const r = record(data.report); if (r.report_id !== id) throw invalid(); return r;
  }
}
