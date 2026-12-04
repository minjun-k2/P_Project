import { ApiError } from './client.ts';
import { ConsultationApi } from './consultations.ts';
import type { AuthenticatedRequester, CheckResponse, SubmissionResponse } from './consultations.ts';
import { readEmergency } from './emergency.ts';
import type { ApiResponse } from './types.ts';

export interface PasteInput { question?: string; answer: string; source_ai?: string }
export interface PasteRecord { check_id: string; question: string | null; source_ai: string | null; status: string; requested_at: string }
export interface PastePage extends ApiResponse { checks: PasteRecord[]; page: number; size: number }
const validId = (id: unknown): id is string => typeof id === 'string' && /^[A-Za-z0-9_-]{1,20}$/.test(id);
const invalid = () => new ApiError('붙여넣기 검사 응답 형식을 확인할 수 없습니다.', 'protocol');
export function pasteInputError(input: PasteInput): string | null {
  if (!input.answer.trim()) return '검사할 외부 AI 답변을 입력해 주세요.';
  if (Array.from(input.answer).length > 5000) return '답변은 5,000자 이내로 입력해 주세요.';
  if (input.question && Array.from(input.question).length > 1000) return '질문은 1,000자 이내로 입력해 주세요.';
  if (input.source_ai && Array.from(input.source_ai).length > 50) return 'AI 이름은 50자 이내로 입력해 주세요.';
  return null;
}

export class PasteApi {
  private readonly results: ConsultationApi;
  constructor(private readonly authenticated: AuthenticatedRequester) { this.results = new ConsultationApi(authenticated); }
  async create(input: PasteInput, signal?: AbortSignal): Promise<SubmissionResponse> {
    const error = pasteInputError(input);
    if (error) throw new ApiError(error, 'server', 400, 601);
    const body = { answer: input.answer,
      ...(input.question?.trim() ? { question: input.question } : {}),
      ...(input.source_ai?.trim() ? { source_ai: input.source_ai } : {}) };
    const data = await this.authenticated.request<CheckResponse>('/api/paste-checks', { method: 'POST', body, signal });
    const emergency = readEmergency(data.emergency);
    if (!validId(data.check_id) || typeof data.status !== 'string' || data.source_type !== 'PASTE'
      || !data.inspection || ![true, false, null].includes(data.inspection.performed)
      || typeof data.inspection.reason !== 'string' || typeof data.inspection.message !== 'string')
      throw new ApiError('붙여넣기 검사 응답을 확인할 수 없습니다.', 'protocol', undefined, undefined, emergency);
    // Presentation adapter for the shared polling controller: PASTE never has a chat session/message.
    return { ...data, emergency, session_id: null, message_id: null };
  }
  async check(id: string, signal?: AbortSignal) {
    const data = await this.results.check(id, signal);
    if (data.source_type !== 'PASTE') throw invalid();
    return data;
  }
  async list(page = 0, size = 20, signal?: AbortSignal): Promise<PastePage> {
    if (!Number.isInteger(page) || page < 0 || !Number.isInteger(size) || size < 1 || size > 100) throw invalid();
    const data = await this.authenticated.request<PastePage>(`/api/paste-checks?page=${page}&size=${size}`, { signal });
    if (!Array.isArray(data.checks) || data.page !== page || data.size !== size || data.checks.some(row => !row
      || !validId(row.check_id) || !(row.question === null || typeof row.question === 'string')
      || !(row.source_ai === null || typeof row.source_ai === 'string') || typeof row.status !== 'string'
      || typeof row.requested_at !== 'string' || !Number.isFinite(Date.parse(row.requested_at)))) throw invalid();
    return data;
  }
  remove(id: string) {
    if (!validId(id)) throw invalid();
    return this.authenticated.request<ApiResponse>(`/api/paste-checks/${encodeURIComponent(id)}`, { method: 'DELETE' });
  }
  removeAll(confirm: boolean) {
    if (confirm !== true) throw new ApiError('전체 검사 기록 삭제 확인이 필요합니다.', 'server', 400, 601);
    return this.authenticated.request<ApiResponse & { deleted: number }>('/api/paste-checks?confirm=true', { method: 'DELETE' });
  }
}
