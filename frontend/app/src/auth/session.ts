import { ApiError } from '../api/client.ts';
import type { RequestOptions } from '../api/client.ts';
import { AuthApi } from '../api/auth.ts';
import type { ApiResponse, LoginRequest, ProfileResponse, TokenResponse } from '../api/types.ts';
import { AccountApi } from '../api/account.ts';
import type { ProfileUpdate } from '../api/account.ts';

export interface TokenStore {
  get(): Promise<string | null>;
  set(token: string): Promise<void>;
  remove(): Promise<void>;
}

export interface SessionSnapshot {
  status: 'restoring' | 'anonymous' | 'authenticated';
  user: ProfileResponse | null;
  recoveryError: string | null;
}

function rejected(error: unknown) {
  return error instanceof ApiError && ((error.status === 401 && error.code === 607)
    || (error.status === 403 && error.code === 617) || (error.status === 423 && error.code === 606));
}

/** Tokens stay in memory; the injected store receives only an opted-in refresh token. */
export class SessionManager {
  private accessToken: string | null = null;
  private refreshToken: string | null = null;
  private remember = false;
  private generation = 0;
  private profileRevision = 0;
  private closing = false;
  private refreshFlight: Promise<void> | null = null;
  private restoreFlight: Promise<void> | null = null;
  private writes: Promise<void> = Promise.resolve();
  private snapshot: SessionSnapshot = { status: 'restoring', user: null, recoveryError: null };
  private listeners = new Set<() => void>();

  constructor(readonly api: AuthApi, private readonly store: TokenStore) {}

  getSnapshot = () => this.snapshot;
  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };

  private publish(snapshot: SessionSnapshot) {
    this.snapshot = snapshot;
    this.listeners.forEach(listener => listener());
  }

  private persist(token: string | null, generation = this.generation) {
    const operation = this.writes.catch(() => {}).then(async () => {
      if (generation !== this.generation) return;
      try {
        if (token === null) await this.store.remove();
        else await this.store.set(token);
      } catch {
        throw new ApiError('기기 보안 저장소를 사용할 수 없습니다. 다시 시도해 주세요.', 'storage');
      }
    });
    this.writes = operation;
    return operation;
  }

  private async clear() {
    ++this.generation;
    this.accessToken = null;
    this.refreshToken = null;
    this.remember = false;
    this.publish({ status: 'anonymous', user: null, recoveryError: null });
    await this.persist(null);
  }

  private async adopt(pair: TokenResponse, generation: number) {
    if (generation !== this.generation) throw new ApiError('인증 상태가 변경되었습니다. 다시 로그인해 주세요.', 'cancelled');
    if (typeof pair.access_token !== 'string' || !pair.access_token || typeof pair.refresh_token !== 'string' || !pair.refresh_token) {
      throw new ApiError('서버 인증 응답을 확인할 수 없습니다.', 'protocol');
    }
    // Memory is replaced as one synchronous step. Never reuse the old refresh token.
    this.accessToken = pair.access_token;
    this.refreshToken = pair.refresh_token;
    try {
      await this.persist(this.remember ? pair.refresh_token : null, generation);
    } catch (error) {
      // A failed keychain write must not leave an apparently successful persistent login.
      await this.api.logout(pair.access_token).catch(() => {});
      await this.clear().catch(() => {});
      throw error;
    }
    if (generation !== this.generation) throw new ApiError('인증 상태가 변경되었습니다.', 'cancelled');
  }

  async login(request: LoginRequest, remember: boolean) {
    if (this.closing) throw new ApiError('로그아웃 처리 중입니다. 잠시 후 다시 시도해 주세요.', 'cancelled');
    const generation = ++this.generation;
    this.accessToken = null;
    this.refreshToken = null;
    this.remember = remember;
    // Remove any previous account's persistent token even for a nonpersistent login.
    await this.persist(null, generation);
    const pair = await this.api.login(request);
    await this.adopt(pair, generation);
    try {
      const user = await this.request<ProfileResponse>('/api/users/me');
      if (generation === this.generation) this.publish({ status: 'authenticated', user, recoveryError: null });
    } catch (error) {
      await this.api.logout(this.accessToken ?? '').catch(() => {});
      await this.clear().catch(() => {});
      throw error;
    }
  }

  restore(): Promise<void> {
    if (this.restoreFlight) return this.restoreFlight;
    this.restoreFlight = this.restoreSession().finally(() => { this.restoreFlight = null; });
    return this.restoreFlight;
  }

  private async restoreSession() {
    if (this.snapshot.status === 'authenticated' || this.closing) return;
    const generation = this.generation;
    this.publish({ status: 'restoring', user: null, recoveryError: null });
    try {
      const saved = await this.store.get();
      if (generation !== this.generation) return;
      if (!saved) {
        this.publish({ status: 'anonymous', user: null, recoveryError: null });
        return;
      }
      this.remember = true;
      this.refreshToken = saved;
      await this.rotate();
      const user = await this.request<ProfileResponse>('/api/users/me');
      if (generation === this.generation) this.publish({ status: 'authenticated', user, recoveryError: null });
    } catch (error) {
      if (generation !== this.generation) return;
      if (rejected(error)) {
        await this.clear().catch(() => {});
      } else {
        // Keep the saved refresh token on a transient connection failure; never silently drop it.
        this.publish({ status: 'anonymous', user: null, recoveryError: '저장된 로그인을 복구하지 못했습니다. 연결 확인 후 다시 시도하거나 로그인해 주세요.' });
      }
    }
  }

  private rotate(): Promise<void> {
    if (this.refreshFlight) return this.refreshFlight;
    const generation = this.generation;
    const token = this.refreshToken;
    if (!token) return Promise.reject(new ApiError('다시 로그인해 주세요.', 'server', 401, 607));
    this.refreshFlight = (async () => {
      try {
        const pair = await this.api.refresh(token);
        await this.adopt(pair, generation);
      } catch (error) {
        if (generation === this.generation && rejected(error)) await this.clear();
        throw error;
      }
    })().finally(() => { this.refreshFlight = null; });
    return this.refreshFlight;
  }

  async request<T extends ApiResponse>(path: string, options: Omit<RequestOptions, 'accessToken'> = {}): Promise<T> {
    if (!this.accessToken || this.closing) throw new ApiError('다시 로그인해 주세요.', 'server', 401, 607);
    const used = this.accessToken;
    const generation = this.generation;
    try {
      return await this.api.client.request<T>(path, { ...options, accessToken: used });
    } catch (error) {
      if (!(error instanceof ApiError) || error.status !== 401 || error.code !== 607) {
        if (rejected(error) && generation === this.generation) await this.clear();
        throw error;
      }
      if (generation !== this.generation || this.closing) throw error;
      // A late 401 for a token already rotated by another request needs no second refresh.
      if (this.accessToken === used) await this.rotate();
      if (!this.accessToken || generation !== this.generation || this.closing) throw error;
      try {
        return await this.api.client.request<T>(path, { ...options, accessToken: this.accessToken });
      } catch (retryError) {
        if (rejected(retryError) && generation === this.generation) await this.clear();
        throw retryError;
      }
    }
  }

  async refreshProfile(signal?: AbortSignal) {
    const generation = this.generation;
    const revision = this.profileRevision;
    const user = await new AccountApi(this).profile(signal);
    if (generation === this.generation && revision === this.profileRevision && this.snapshot.status === 'authenticated') {
      this.publish({ ...this.snapshot, user });
    }
    return user;
  }

  async updateProfile(patch: ProfileUpdate) {
    const generation = this.generation;
    const response = await new AccountApi(this).update(patch);
    if (generation === this.generation && this.snapshot.status === 'authenticated' && this.snapshot.user) {
      ++this.profileRevision;
      this.publish({ ...this.snapshot, user: { ...this.snapshot.user, ...patch } });
    }
    return response;
  }

  // Password changes and withdrawal already revoke the server session. Do not attempt refresh/logout afterward.
  clearLocalSession() { return this.clear(); }

  async logout() {
    if (this.closing) return;
    this.closing = true;
    try {
      // Finish a rotation already in flight before revoking its replacement token.
      await this.refreshFlight?.catch(() => {});
      if (this.accessToken) {
        try {
          await this.api.logout(this.accessToken);
        } catch (error) {
          if (!(error instanceof ApiError) || error.status !== 401 || error.code !== 607 || !this.refreshToken) throw error;
          await this.rotate();
          if (this.accessToken) await this.api.logout(this.accessToken);
        }
      }
    } finally {
      try { await this.clear(); } finally { this.closing = false; }
    }
  }
}
