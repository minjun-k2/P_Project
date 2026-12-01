// Explicit opt-in real-backend check. Creates one random fixture and deletes only that fixture.
// Never prints credentials, tokens, request/response bodies, SQL or DB credentials.
import { randomBytes } from 'node:crypto';
import { execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { ApiClient, ApiError } from '../src/api/client.ts';
import { AuthApi } from '../src/api/auth.ts';
import { SessionManager } from '../src/auth/session.ts';

const baseUrl = process.env.GUARDRAIL_TEST_BASE_URL
  ?? readFileSync(new URL('../.env.local', import.meta.url), 'utf8').match(/^EXPO_PUBLIC_API_BASE_URL=(.+)$/m)?.[1]?.trim();
const api = new AuthApi(new ApiClient(baseUrl));
const loginId = `app${randomBytes(7).toString('hex')}`;
const password = `Aa1!${randomBytes(8).toString('hex')}`;
const credentials = { login_id: loginId, password };
const agreements = { terms: true, sensitive_info: true, external_ai: true, not_diagnosis: true };
const signup = { ...credentials, nickname: '앱검증계정', agreements, save_history: false };
let userId;
let checks = 0;

function verify(condition, label) {
  if (!condition) throw new Error(label);
  checks++;
  console.log(`PASS ${label}`);
}

async function expectCode(action, code, label) {
  let matched = false;
  try { await action(); } catch (error) { matched = error instanceof ApiError && error.code === code; }
  verify(matched, label);
}

function database(sql) {
  try {
    return execFileSync('docker', ['exec', '-i', 'guardrail-db', 'sh', '-c',
      'MYSQL_PWD="$MARIADB_PASSWORD" exec mariadb --default-character-set=utf8mb4 --user="$MARIADB_USER" --batch --raw --skip-column-names guardrail'],
    { input: sql, encoding: 'utf8', stdio: ['pipe', 'pipe', 'pipe'], timeout: 15_000 }).trim();
  } catch { throw new Error('scoped fixture database operation failed'); }
}

function memoryStore() {
  return {
    value: null, writes: 0,
    async get() { return this.value; },
    async set(token) { this.value = token; this.writes++; },
    async remove() { this.value = null; },
  };
}

let baseline;
let failure = false;
try {
  baseline = database('CHECKSUM TABLE USERS EXTENDED;');
  verify(database('SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE();') === '24', '24 tables before verification');
  verify((await api.availability(loginId)).available === true, 'new login ID availability');
  await expectCode(() => api.signup({ ...signup, agreements: { ...agreements, not_diagnosis: false } }), 604, 'required consent rejected');
  await expectCode(() => api.signup({ ...signup, password: 'a'.repeat(10) }), 603, 'password rule rejected');
  const created = await api.signup(signup);
  userId = created.user_id;
  if (!Number.isSafeInteger(userId) || userId <= 0) throw new Error('fixture ID missing');
  verify(created.result_code === 201, 'real signup HTTP contract');
  verify((await api.availability(loginId)).available === false, 'registered login ID unavailable');
  await expectCode(() => api.signup(signup), 602, 'duplicate signup rejected');
  await expectCode(() => api.login({ ...credentials, password: randomBytes(9).toString('hex') }), 605, 'real login failure message');

  const ephemeralStore = memoryStore();
  const ephemeral = new SessionManager(api, ephemeralStore);
  await ephemeral.restore();
  await ephemeral.login(credentials, false);
  verify(ephemeral.getSnapshot().user?.nickname === signup.nickname, 'real login and authenticated profile');
  verify(ephemeralStore.value === null && ephemeralStore.writes === 0, 'no persistent token for unchecked remember option');
  await ephemeral.logout();
  verify(ephemeral.getSnapshot().status === 'anonymous', 'real logout and local state clear');

  const first = await api.login(credentials);
  const results = await Promise.allSettled([api.refresh(first.refresh_token), api.refresh(first.refresh_token)]);
  const success = results.filter(result => result.status === 'fulfilled');
  const denied = results.filter(result => result.status === 'rejected' && result.reason instanceof ApiError && result.reason.code === 607);
  verify(success.length === 1 && denied.length === 1, 'real concurrent refresh accepts only one request');
  const rotated = success[0].value;
  await expectCode(() => api.me(first.access_token), 607, 'old access token invalidated by refresh');
  await expectCode(() => api.refresh(first.refresh_token), 607, 'old refresh token reuse rejected');
  verify((await api.me(rotated.access_token)).nickname === signup.nickname, 'replacement access token accepted');
  await api.logout(rotated.access_token);
  await expectCode(() => api.me(rotated.access_token), 607, 'logout revokes replacement token');

  const store = memoryStore();
  const persistent = new SessionManager(api, store);
  await persistent.restore();
  await persistent.login(credentials, true);
  verify(typeof store.value === 'string' && store.writes === 1, 'remember option sends only refresh token to storage adapter');
  const previousSaved = store.value;
  const restarted = new SessionManager(api, store);
  await Promise.all([restarted.restore(), restarted.restore()]);
  verify(restarted.getSnapshot().status === 'authenticated' && store.value !== previousSaved, 'restart recovery rotates and loads profile');
  await restarted.logout();
  verify(store.value === null, 'persistent storage adapter cleared on real logout');
} catch {
  failure = true;
  console.error('FAIL backend verification; sensitive details suppressed');
} finally {
  // Both random ID and returned numeric PK must match; no broad deletion or other user changes.
  try {
    const predicate = Number.isSafeInteger(userId) ? `USER_ID=${userId} AND ` : '';
    database(`DELETE FROM USERS WHERE ${predicate}LOGIN_ID='${loginId}' AND ROLE='USER';`);
    verify(database(`SELECT COUNT(*) FROM USERS WHERE LOGIN_ID='${loginId}';`) === '0', 'only this run fixture removed');
    verify(database('SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE();') === '24', '24 tables preserved');
    if (baseline) verify(database('CHECKSUM TABLE USERS EXTENDED;') === baseline, 'existing user rows unchanged');
  } catch {
    failure = true;
    console.error('FAIL fixture cleanup or preservation check; sensitive details suppressed');
  }
}
console.log(`Backend checks passed: ${checks}; result: ${failure ? 'FAIL' : 'PASS'}`);
if (failure) process.exitCode = 1;
