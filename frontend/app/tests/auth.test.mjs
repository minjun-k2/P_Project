import assert from 'node:assert/strict';
import { test } from 'node:test';

import { ApiClient, ApiError } from '../src/api/client.ts';
import { AuthApi } from '../src/api/auth.ts';
import { SessionManager } from '../src/auth/session.ts';
import { emptyAgreements, validLoginId, validPassword, validateSignup } from '../src/auth/validation.ts';

// Synthetic transport fixtures only. Real-backend verification is separate.
const ok = fields => Response.json({ result_code: 200, result_msg: 'OK', ...fields });
const invalid = () => Response.json({ result_code: 607, result_msg: '토큰 없음·만료·위조' }, { status: 401 });
const profile = { login_id: 'sample01', nickname: '시연계정', save_history: false, created_at: '2026-11-29T10:00:00+09:00' };
const credentials = { login_id: 'sample01', password: 'fictional input only' };
const pair = version => ({ access_token: `synthetic-access-${version}`, refresh_token: `synthetic-refresh-${version}` });
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));

function fixture(handler, saved = null) {
  const store = {
    saved, sets: 0,
    async get() { return this.saved; },
    async set(value) { this.saved = value; this.sets++; },
    async remove() { this.saved = null; },
  };
  const requests = [];
  const client = new ApiClient('http://localhost:12345', async (url, options) => {
    const request = { path: new URL(url).pathname, ...options };
    requests.push(request);
    return handler(request);
  });
  return { session: new SessionManager(new AuthApi(client), store), store, requests };
}

test('signup validation matches public backend rules and requires all four agreements', () => {
  assert.equal(validLoginId('sample01'), true);
  assert.equal(validLoginId('user_01'), false);
  assert.equal(validPassword('a1'.repeat(4)), true);
  assert.equal(validPassword('abcdefgh'), false);
  assert.equal(validPassword('한글123456!'), false);
  assert.equal(validPassword('Abcd 1234'), false);
  assert.equal(validPassword('A1'.repeat(11)), false);
  const fields = { loginId: 'sample01', password: 'Abcd1234', confirmation: 'Abcd1234', nickname: '', agreements: emptyAgreements() };
  assert.ok(validateSignup(fields).agreements);
  fields.agreements = { terms: true, sensitive_info: true, external_ai: true, not_diagnosis: true };
  assert.deepEqual(validateSignup(fields), {});
  assert.ok(validateSignup({ ...fields, confirmation: 'different' }).confirmation);
  assert.ok(validateSignup({ ...fields, nickname: '가' }).nickname);
  assert.equal(validateSignup({ ...fields, nickname: '😀'.repeat(12) }).nickname, undefined);
});

test('only opted-in refresh token is persisted; ordinary login erases prior persisted token', async () => {
  const f = fixture(r => r.method === 'POST' ? ok({ ...pair(1), nickname: profile.nickname, role: 'USER' }) : ok(profile), 'prior-fixture');
  await f.session.login(credentials, false);
  assert.equal(f.store.saved, null);
  assert.equal(f.store.sets, 0);
  assert.equal(f.session.getSnapshot().status, 'authenticated');
  await f.session.login(credentials, true);
  assert.equal(f.store.saved, pair(1).refresh_token);
  assert.equal(f.store.sets, 1);
  assert.equal(JSON.stringify(f.session.getSnapshot()).includes('synthetic-'), false);
});

test('restart recovery rotates the saved refresh token once and loads actual profile', async () => {
  let rotations = 0;
  const f = fixture(r => {
    if (r.method === 'PUT') { rotations++; return ok(pair(2)); }
    return ok(profile);
  }, pair(1).refresh_token);
  await Promise.all([f.session.restore(), f.session.restore()]);
  assert.equal(rotations, 1);
  assert.equal(f.store.saved, pair(2).refresh_token);
  assert.equal(f.session.getSnapshot().user.nickname, profile.nickname);
});

test('concurrent 401/607 responses share a single rotation, including late old-token failures', async () => {
  let rotations = 0;
  let oldRequests = 0;
  const f = fixture(async r => {
    if (r.method === 'POST') return ok(pair(1));
    if (r.method === 'PUT') { rotations++; await pause(10); return ok(pair(2)); }
    if (r.path === '/api/users/me') return ok(profile);
    if (r.headers.Authorization === `Bearer ${pair(1).access_token}`) {
      oldRequests++;
      await pause(oldRequests === 3 ? 40 : 0);
      return invalid();
    }
    return ok({ verified: true });
  });
  await f.session.login(credentials, true);
  const responses = await Promise.all([1, 2, 3].map(() => f.session.request('/api/protected-fixture')));
  assert.equal(rotations, 1);
  assert.ok(responses.every(r => r.verified));
  assert.equal(f.store.saved, pair(2).refresh_token);
});

test('retry is bounded to one; a rejected replacement clears local credentials', async () => {
  let protectedCalls = 0;
  let rotations = 0;
  const f = fixture(r => {
    if (r.method === 'POST') return ok(pair(1));
    if (r.method === 'PUT') { rotations++; return ok(pair(2)); }
    if (r.path === '/api/users/me') return ok(profile);
    protectedCalls++;
    return invalid();
  });
  await f.session.login(credentials, true);
  await assert.rejects(() => f.session.request('/api/protected-fixture'), e => e.code === 607);
  assert.equal(rotations, 1);
  assert.equal(protectedCalls, 2);
  assert.equal(f.store.saved, null);
  assert.equal(f.session.getSnapshot().status, 'anonymous');
});

test('login failure 605 and forbidden 609 do not trigger a refresh loop', async () => {
  let rotations = 0;
  const f = fixture(r => {
    if (r.method === 'POST') return ok(pair(1));
    if (r.method === 'PUT') { rotations++; return ok(pair(2)); }
    if (r.path === '/api/users/me') return ok(profile);
    return Response.json({ result_code: 609, result_msg: '다른 사람(다른 업체)의 자료 접근' }, { status: 403 });
  });
  await f.session.login(credentials, false);
  await assert.rejects(() => f.session.request('/api/admin/fixture'), e => e.code === 609);
  assert.equal(rotations, 0);
  const denied = fixture(() => Response.json({ result_code: 605, result_msg: '아이디 또는 비밀번호 불일치' }, { status: 401 }));
  await assert.rejects(() => denied.session.login(credentials, true), e => e.code === 605);
  assert.equal(denied.requests.length, 1);
});

test('logout waits for in-flight rotation, revokes the new access token and erases persistence', async () => {
  let rotationStarted;
  const started = new Promise(resolve => { rotationStarted = resolve; });
  let revoked = '';
  const f = fixture(async r => {
    if (r.method === 'POST') return ok(pair(1));
    if (r.method === 'PUT') { rotationStarted(); await pause(20); return ok(pair(2)); }
    if (r.method === 'DELETE') { revoked = r.headers.Authorization; return ok({}); }
    if (r.path === '/api/users/me') return ok(profile);
    return invalid();
  });
  await f.session.login(credentials, true);
  const inFlight = f.session.request('/api/protected-fixture').catch(() => {});
  await started;
  await f.session.logout();
  await inFlight;
  assert.equal(revoked, `Bearer ${pair(2).access_token}`);
  assert.equal(f.store.saved, null);
  assert.equal(f.session.getSnapshot().status, 'anonymous');
});

test('offline logout still removes local tokens and reports server failure', async () => {
  const f = fixture(r => {
    if (r.method === 'POST') return ok(pair(1));
    if (r.method === 'DELETE') throw new TypeError('synthetic network failure');
    return ok(profile);
  });
  await f.session.login(credentials, true);
  await assert.rejects(() => f.session.logout(), e => e.kind === 'network');
  assert.equal(f.store.saved, null);
  assert.equal(f.session.getSnapshot().status, 'anonymous');
});

test('expired restore token is removed; a transient restore failure retains it for an explicit retry', async () => {
  const expired = fixture(() => invalid(), pair(1).refresh_token);
  await expired.session.restore();
  assert.equal(expired.store.saved, null);
  assert.equal(expired.session.getSnapshot().status, 'anonymous');
  const offline = fixture(() => { throw new TypeError('offline fixture'); }, pair(1).refresh_token);
  await offline.session.restore();
  assert.equal(offline.store.saved, pair(1).refresh_token);
  assert.ok(offline.session.getSnapshot().recoveryError);
});

test('failed SecureStore write revokes the new server session and denies local login', async () => {
  let revoked = false;
  const f = fixture(r => {
    if (r.method === 'DELETE') revoked = true;
    return ok(pair(1));
  });
  f.store.set = async () => { throw new Error('fixture storage unavailable'); };
  await assert.rejects(() => f.session.login(credentials, true), e => e.kind === 'storage');
  assert.equal(revoked, true);
  assert.equal(f.store.saved, null);
  assert.equal(f.session.getSnapshot().status, 'anonymous');
});

test('network, timeout, malformed JSON and internal error responses are sanitized', async () => {
  const offline = new ApiClient('http://localhost', async () => { throw new TypeError('private fixture details'); });
  await assert.rejects(() => offline.request('/api/users'), e => e.kind === 'network' && !e.message.includes('private'));
  const timeout = new ApiClient('http://localhost', async (_url, options) => new Promise((_resolve, reject) => {
    options.signal.addEventListener('abort', () => reject(new Error('aborted fixture')));
  }), 5);
  await assert.rejects(() => timeout.request('/api/users'), e => e.kind === 'timeout');
  const html = new ApiClient('http://localhost', async () => new Response('<html>proxy fixture</html>'));
  await assert.rejects(() => html.request('/api/users'), e => e.kind === 'protocol');
  const internal = new ApiClient('http://localhost', async () => Response.json({ result_code: 500, result_msg: 'private SQL fixture' }, { status: 500 }));
  await assert.rejects(() => internal.request('/api/users'), e => e instanceof ApiError && !e.message.includes('SQL'));
  const missing = new ApiClient(undefined);
  await assert.rejects(() => missing.request('/api/users'), e => e.kind === 'configuration');
});
