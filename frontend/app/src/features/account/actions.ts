import { AccountApi } from '../../api/account.ts';
import { ApiError } from '../../api/client.ts';
import type { SessionManager } from '../../auth/session.ts';

export class AccountActions {
  private api: AccountApi;
  constructor(private readonly session: Pick<SessionManager, 'request' | 'clearLocalSession'>) { this.api = new AccountApi(session); }

  private async revokeAfter(operation: () => Promise<unknown>) {
    try { await operation(); }
    catch (error) {
      if (error instanceof ApiError && ['network', 'timeout', 'protocol'].includes(error.kind)) {
        await this.session.clearLocalSession();
        throw new ApiError('서버의 처리 완료 여부를 확인하지 못해 기기 로그인을 해제했습니다. 자동 재요청하지 않습니다. 계정 상태를 확인한 뒤 다시 로그인해 주세요.', error.kind);
      }
      throw error;
    }
    await this.session.clearLocalSession();
  }
  changePassword(current: string, next: string) { return this.revokeAfter(() => this.api.password(current, next)); }
  withdraw(password: string) { return this.revokeAfter(() => this.api.withdraw(password)); }
}
