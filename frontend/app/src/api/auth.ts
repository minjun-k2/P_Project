import { ApiClient } from './client.ts';
import type {
  ApiResponse, AvailabilityResponse, LoginRequest, LoginResponse,
  ProfileResponse, SignupRequest, SignupResponse, TokenResponse,
} from './types.ts';

export class AuthApi {
  constructor(readonly client: ApiClient) {}

  availability(loginId: string) {
    return this.client.request<AvailabilityResponse>(`/api/users/login-id-availability?login_id=${encodeURIComponent(loginId)}`);
  }

  signup(request: SignupRequest) {
    return this.client.request<SignupResponse>('/api/users', { method: 'POST', body: request });
  }

  login(request: LoginRequest) {
    return this.client.request<LoginResponse>('/api/auth/tokens', { method: 'POST', body: request });
  }

  refresh(refreshToken: string) {
    return this.client.request<TokenResponse>('/api/auth/tokens', { method: 'PUT', body: { refresh_token: refreshToken } });
  }

  me(accessToken: string) {
    return this.client.request<ProfileResponse>('/api/users/me', { accessToken });
  }

  logout(accessToken: string) {
    return this.client.request<ApiResponse>('/api/auth/tokens', { method: 'DELETE', accessToken });
  }
}
