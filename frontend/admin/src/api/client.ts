import type { Session } from "./types";

// 백엔드 공통 응답: {result_code, result_msg, ...필드}. 오류면 HTTP 4xx/5xx + 같은 모양
export class ApiError extends Error {
  constructor(public status: number, public code: number | string, message: string) {
    super(message);
  }
}

const KEY = "guardrail-admin-session";

export function loadSession(): Session | null {
  try {
    const raw = sessionStorage.getItem(KEY); // 탭을 닫으면 지워진다(관리자 콘솔이라 오래 남기지 않음)
    return raw ? (JSON.parse(raw) as Session) : null;
  } catch {
    return null;
  }
}

export function saveSession(s: Session | null) {
  try {
    if (s) sessionStorage.setItem(KEY, JSON.stringify(s));
    else sessionStorage.removeItem(KEY);
  } catch {
    /* 저장 못 해도 메모리 세션으로 계속 */
  }
}

let onExpired: () => void = () => {};
export const setOnExpired = (fn: () => void) => { onExpired = fn; };

async function raw(method: string, path: string, body?: unknown, token?: string): Promise<Response> {
  return fetch(path, {
    method,
    headers: { "Content-Type": "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}) },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

async function parse<T>(res: Response): Promise<T> {
  let data: any = null;
  try { data = await res.json(); } catch { /* 빈 응답 */ }
  if (!res.ok) throw new ApiError(res.status, data?.result_code ?? res.status, data?.result_msg ?? `요청 실패 (${res.status})`);
  return data as T;
}

/** 토큰을 붙여 부르고, 401이면 refresh 토큰으로 한 번 다시 받아 재시도한다 */
export async function api<T>(method: string, path: string, body?: unknown): Promise<T> {
  const s = loadSession();
  let res = await raw(method, path, body, s?.access_token);
  if (res.status === 401 && s?.refresh_token) {
    const r = await raw("PUT", "/api/auth/tokens", { refresh_token: s.refresh_token });   // 백엔드 JSON은 snake_case
    if (r.ok) {
      const t = await r.json();
      saveSession({ ...s, access_token: t.access_token, refresh_token: t.refresh_token });
      res = await raw(method, path, body, t.access_token);
    }
  }
  if (res.status === 401) { saveSession(null); onExpired(); }
  return parse<T>(res);
}

export async function login(loginId: string, password: string): Promise<Session> {
  const res = await raw("POST", "/api/auth/tokens", { login_id: loginId, password });
  const d = await parse<any>(res);
  return { access_token: d.access_token, refresh_token: d.refresh_token, role: d.role, nickname: d.nickname ?? null, login_id: loginId };
}

export async function logout(): Promise<void> {
  try { await api("DELETE", "/api/auth/tokens"); } catch { /* 이미 만료돼도 로그아웃은 진행 */ }
  saveSession(null);
}
