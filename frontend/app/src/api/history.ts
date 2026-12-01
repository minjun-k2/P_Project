import { ApiError } from './client.ts';
import type { AuthenticatedRequester } from './consultations.ts';
import type { ApiResponse } from './types.ts';

export interface SavedSession {
  session_id: number;
  title: string;
  pinned: boolean;
  updated_at: string;
}
export interface SavedMessage {
  message_id: number;
  sender: 'USER' | 'AI' | 'SYSTEM';
  content: string;
  check_id: string | null;
  created_at: string;
}
export interface HistoryPage extends ApiResponse { sessions: SavedSession[]; page: number; size: number }
export interface HistoryDetail extends ApiResponse {
  session_id: number; title: string; pinned: boolean; messages: SavedMessage[];
}

function invalid() { return new ApiError('상담 기록 응답을 확인할 수 없습니다.', 'protocol'); }
function id(value: unknown): value is number { return typeof value === 'number' && Number.isSafeInteger(value) && value > 0; }
function sessionPath(value: number) {
  if (!id(value)) throw invalid();
  return `/api/consultations/${value}`;
}
export function titleError(title: string): string | null {
  return !title.trim() || Array.from(title).length > 40 ? '상담 제목은 1~40자로 입력해 주세요.' : null;
}

export class HistoryApi {
  constructor(private readonly authenticated: AuthenticatedRequester) {}

  async list(page = 0, size = 20, signal?: AbortSignal): Promise<HistoryPage> {
    if (!Number.isInteger(page) || page < 0 || !Number.isInteger(size) || size < 1 || size > 100) throw invalid();
    const data = await this.authenticated.request<HistoryPage>(`/api/consultations?page=${page}&size=${size}`, { signal });
    if (!Array.isArray(data.sessions) || data.page !== page || data.size !== size) throw invalid();
    const sessions = data.sessions.map(row => {
      if (!row || !id(row.session_id) || typeof row.title !== 'string' || typeof row.pinned !== 'boolean'
        || typeof row.updated_at !== 'string' || !Number.isFinite(Date.parse(row.updated_at))) throw invalid();
      // Never carry last_grade into the UI: it is a legacy summary grade, not a check status.
      return { session_id: row.session_id, title: row.title, pinned: row.pinned, updated_at: row.updated_at };
    });
    return { result_code: data.result_code, result_msg: data.result_msg, sessions, page, size };
  }

  async detail(sessionId: number, signal?: AbortSignal): Promise<HistoryDetail> {
    const data = await this.authenticated.request<HistoryDetail>(sessionPath(sessionId), { signal });
    if (data.session_id !== sessionId || typeof data.title !== 'string' || typeof data.pinned !== 'boolean' || !Array.isArray(data.messages)) throw invalid();
    const messages = data.messages.map(row => {
      if (!row || !id(row.message_id) || !['USER', 'AI', 'SYSTEM'].includes(row.sender) || typeof row.content !== 'string'
        || !(row.check_id === null || typeof row.check_id === 'string' && /^[A-Za-z0-9_-]{1,20}$/.test(row.check_id))
        || typeof row.created_at !== 'string') throw invalid();
      return { message_id: row.message_id, sender: row.sender, content: row.content, check_id: row.check_id, created_at: row.created_at };
    });
    return { result_code: data.result_code, result_msg: data.result_msg, session_id: sessionId, title: data.title, pinned: data.pinned, messages };
  }

  update(sessionId: number, patch: { title?: string; pinned?: boolean }) {
    if (patch.title === undefined && patch.pinned === undefined) throw invalid();
    if (patch.title !== undefined && titleError(patch.title)) throw new ApiError(titleError(patch.title)!, 'server', 400, 601);
    return this.authenticated.request<ApiResponse>(sessionPath(sessionId), { method: 'PUT', body: patch });
  }

  remove(sessionId: number) { return this.authenticated.request<ApiResponse>(sessionPath(sessionId), { method: 'DELETE' }); }

  removeAll(confirmed: boolean) {
    if (confirmed !== true) throw new ApiError('전체 기록 삭제 확인이 필요합니다.', 'server', 400, 601);
    return this.authenticated.request<ApiResponse & { deleted: number }>('/api/consultations?confirm=true', { method: 'DELETE' });
  }
}
