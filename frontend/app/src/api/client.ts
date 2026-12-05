import type { ApiResponse } from './types.ts';
import { readEmergency } from './emergency.ts';
import type { EmergencyInfo } from './emergency.ts';

type ErrorKind = 'server' | 'network' | 'timeout' | 'configuration' | 'protocol' | 'storage' | 'cancelled';

export class ApiError extends Error {
  constructor(
    message: string,
    public readonly kind: ErrorKind,
    public readonly status?: number,
    public readonly code?: number,
    public readonly emergency?: EmergencyInfo | null,
    public readonly retryAfter?: number,
  ) {
    super(message);
    this.name = 'ApiError';
  }
}

export function errorMessage(error: unknown): string {
  return error instanceof ApiError ? error.message : '처리하지 못했습니다. 잠시 후 다시 시도해 주세요.';
}

export interface RequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'DELETE';
  body?: unknown;
  accessToken?: string;
  signal?: AbortSignal;
}

const PUBLIC_ERROR_CODES = new Set([601, 602, 603, 604, 605, 606, 607, 608, 609, 610, 616, 617, 618]);

export class ApiClient {
  constructor(
    private readonly baseUrl: string | undefined,
    private readonly fetcher: typeof fetch = fetch,
    private readonly timeoutMs = 15_000,
  ) {}

  async request<T extends ApiResponse>(path: string, options: RequestOptions = {}): Promise<T> {
    let base: URL;
    try {
      base = new URL(this.baseUrl ?? '');
      if (!['http:', 'https:'].includes(base.protocol) || base.username || base.password || base.search || base.hash) {
        throw new Error();
      }
    } catch {
      throw new ApiError('개발용 API 주소를 확인해 주세요. EXPO_PUBLIC_API_BASE_URL 설정이 필요합니다.', 'configuration');
    }
    if (options.signal?.aborted) throw new ApiError('요청을 중단했습니다.', 'cancelled');
    const controller = new AbortController();
    const cancel = () => controller.abort();
    options.signal?.addEventListener('abort', cancel, { once: true });
    const timer = setTimeout(() => controller.abort(), this.timeoutMs);
    try {
      const response = await this.fetcher(`${base.toString().replace(/\/+$/, '')}${path}`, {
        method: options.method ?? 'GET',
        headers: {
          Accept: 'application/json',
          ...(options.body !== undefined ? { 'Content-Type': 'application/json' } : {}),
          ...(options.accessToken ? { Authorization: `Bearer ${options.accessToken}` } : {}),
        },
        body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
        signal: controller.signal,
        credentials: 'omit',
        cache: 'no-store',
      });
      let data: unknown;
      try {
        data = await response.json();
      } catch {
        if (options.signal?.aborted) throw new ApiError('요청을 중단했습니다.', 'cancelled');
        if (controller.signal.aborted) throw new ApiError('서버 응답 시간이 초과되었습니다. 다시 시도해 주세요.', 'timeout');
        throw new ApiError('서버 응답을 확인할 수 없습니다. 잠시 후 다시 시도해 주세요.', 'protocol', response.status);
      }
      if (!data || typeof data !== 'object' || !('result_code' in data) || typeof data.result_code !== 'number'
        || !('result_msg' in data) || typeof data.result_msg !== 'string') {
        throw new ApiError('서버 응답 형식이 올바르지 않습니다.', 'protocol', response.status);
      }
      if (!response.ok || data.result_code >= 400) {
        const message = PUBLIC_ERROR_CODES.has(data.result_code) && data.result_msg.length <= 200
          ? data.result_msg : '서버에서 처리하지 못했습니다. 잠시 후 다시 시도해 주세요.';
        const retry = Number(response.headers.get('Retry-After'));
        throw new ApiError(message, 'server', response.status, data.result_code,
          readEmergency('emergency' in data ? data.emergency : null),
          Number.isFinite(retry) && retry > 0 ? Math.min(Math.ceil(retry), 300) : undefined);
      }
      return data as T;
    } catch (error) {
      if (error instanceof ApiError) throw error;
      if (options.signal?.aborted) throw new ApiError('요청을 중단했습니다.', 'cancelled');
      if (controller.signal.aborted) throw new ApiError('서버 응답 시간이 초과되었습니다. 다시 시도해 주세요.', 'timeout');
      throw new ApiError('서버에 연결할 수 없습니다. Wi-Fi와 개발용 연결 상태를 확인해 주세요.', 'network');
    } finally {
      clearTimeout(timer);
      options.signal?.removeEventListener('abort', cancel);
    }
  }
}
