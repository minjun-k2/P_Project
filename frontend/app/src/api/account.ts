import { ApiError } from './client.ts';
import type { AuthenticatedRequester } from './consultations.ts';
import type { ApiResponse, ProfileResponse } from './types.ts';

export interface ProfileUpdate { nickname?: string; save_history?: boolean }

export function nicknameError(value: string): string | null {
  const length = Array.from(value).length;
  return !value.trim() || length < 2 || length > 12 ? '닉네임은 2~12자로 입력해 주세요.' : null;
}

export function passwordChangeError(current: string, next: string, confirmation: string): string | null {
  if (!current.trim() || current.length > 72) return '현재 비밀번호를 입력해 주세요.';
  const classes = Number(/[A-Za-z]/.test(next)) + Number(/[0-9]/.test(next)) + Number(/[^A-Za-z0-9]/.test(next));
  // /me does not expose role. Let the server enforce the account's exact upper bound/admin rule.
  if (next.length < 8 || next.length > 72 || !/^[\x21-\x7e]+$/.test(next) || classes < 2) return '새 비밀번호는 영문·숫자·특수문자 중 2종 이상, 공백 없이 입력해 주세요.';
  if (!confirmation || next !== confirmation) return '새 비밀번호가 일치하지 않습니다.';
  return null;
}

export class AccountApi {
  constructor(private readonly authenticated: AuthenticatedRequester) {}

  async profile(signal?: AbortSignal): Promise<ProfileResponse> {
    const data = await this.authenticated.request<ProfileResponse>('/api/users/me', { signal });
    if (typeof data.login_id !== 'string' || typeof data.nickname !== 'string' || typeof data.save_history !== 'boolean' || typeof data.created_at !== 'string') {
      throw new ApiError('회원 정보 응답을 확인할 수 없습니다.', 'protocol');
    }
    return data;
  }

  update(patch: ProfileUpdate) {
    if (patch.nickname !== undefined && nicknameError(patch.nickname)) throw new ApiError(nicknameError(patch.nickname)!, 'server', 400, 601);
    if (patch.nickname === undefined && patch.save_history === undefined) throw new ApiError('변경할 회원 정보를 입력해 주세요.', 'server', 400, 601);
    return this.authenticated.request<ApiResponse>('/api/users/me', { method: 'PUT', body: patch });
  }

  password(currentPassword: string, newPassword: string) {
    return this.authenticated.request<ApiResponse>('/api/users/me/password', { method: 'PUT', body: { current_password: currentPassword, new_password: newPassword } });
  }

  withdraw(password: string) {
    return this.authenticated.request<ApiResponse>('/api/users/me', { method: 'DELETE', body: { password } });
  }
}
