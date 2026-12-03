import { ApiError } from './client.ts';
import type { RequestOptions } from './client.ts';
import type { ApiResponse } from './types.ts';
import { readEmergency } from './emergency.ts';
import type { EmergencyInfo } from './emergency.ts';
import type { CheckResultFields, PublicSentence } from './check-result.ts';

export interface InspectionInfo {
  performed: boolean | null;
  reason: string;
  message: string;
}

// Public REST contract: ConsultationController / ConsultationService, not the worker JSON.
export interface SubmissionResponse extends ApiResponse, CheckResultFields {
  session_id: number | null;
  message_id: number | null;
  check_id: string;
  status: string;
  final_grade: string | null; // Compatibility field only. Never displayed as a summary grade.
  emergency: EmergencyInfo | null;
  inspection: InspectionInfo;
}

export interface CheckResponse extends ApiResponse, CheckResultFields {
  check_id: string;
  status: string;
  final_grade: string | null;
  emergency: EmergencyInfo | null;
  answer: string | null;
  sentences: PublicSentence[];
  truncated: boolean;
  inspection: InspectionInfo;
}

export interface AuthenticatedRequester {
  request<T extends ApiResponse>(path: string, options?: Omit<RequestOptions, 'accessToken'>): Promise<T>;
}

function protocolError(emergency: EmergencyInfo | null = null) {
  return new ApiError('상담 응답 형식을 확인할 수 없습니다. 결과를 안전한 답변으로 판단할 수 없습니다.', 'protocol', undefined, undefined, emergency);
}

function inspection(value: unknown, emergency: EmergencyInfo | null): InspectionInfo {
  if (!value || typeof value !== 'object') throw protocolError(emergency);
  const item = value as Record<string, unknown>;
  if (![true, false, null].includes(item.performed as boolean | null)
    || typeof item.reason !== 'string' || typeof item.message !== 'string') throw protocolError(emergency);
  return { performed: item.performed as boolean | null, reason: item.reason, message: item.message };
}

function validCheckId(id: unknown): id is string {
  return typeof id === 'string' && /^[A-Za-z0-9_-]{1,20}$/.test(id);
}

function nullableId(id: unknown) {
  return id === null || (typeof id === 'number' && Number.isSafeInteger(id) && id > 0);
}

export class ConsultationApi {
  constructor(private readonly authenticated: AuthenticatedRequester) {}

  async send(question: string, sessionId: number | null, signal?: AbortSignal): Promise<SubmissionResponse> {
    if (sessionId !== null && !nullableId(sessionId)) throw protocolError();
    const path = sessionId === null ? '/api/consultations' : `/api/consultations/${sessionId}/messages`;
    const data = await this.authenticated.request<SubmissionResponse>(path, { method: 'POST', body: { question }, signal });
    const emergency = readEmergency(data.emergency);
    if (!validCheckId(data.check_id) || typeof data.status !== 'string' || !nullableId(data.session_id) || !nullableId(data.message_id)) throw protocolError(emergency);
    return { ...data, emergency, inspection: inspection(data.inspection, emergency) };
  }

  async check(checkId: string, signal?: AbortSignal): Promise<CheckResponse> {
    if (!validCheckId(checkId)) throw protocolError();
    const data = await this.authenticated.request<CheckResponse>(`/api/checks/${encodeURIComponent(checkId)}`, { signal });
    const emergency = readEmergency(data.emergency);
    if (data.check_id !== checkId || typeof data.status !== 'string'
      || !(data.answer === null || typeof data.answer === 'string') || !Array.isArray(data.sentences)) throw protocolError(emergency);
    return { ...data, emergency, inspection: inspection(data.inspection, emergency), truncated: data.truncated === true };
  }
}
