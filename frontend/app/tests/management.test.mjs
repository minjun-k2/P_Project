import assert from 'node:assert/strict';
import { test } from 'node:test';

import { AccountApi, nicknameError, passwordChangeError } from '../src/api/account.ts';
import { AuthApi } from '../src/api/auth.ts';
import { ApiClient, ApiError } from '../src/api/client.ts';
import { ConsultationApi } from '../src/api/consultations.ts';
import { HistoryApi, titleError } from '../src/api/history.ts';
import { SessionManager } from '../src/auth/session.ts';
import { AccountActions } from '../src/features/account/actions.ts';
import { Conversation } from '../src/features/consultation/conversation.ts';
import { HistoryStore, historySection, searchLoaded, sortedSessions } from '../src/features/history/history-store.ts';
import { onHistoryDeleted, onHistoryUpdated } from '../src/features/history/events.ts';

// Entirely synthetic, injected transports. No server, real account or medical advice is used.
const ok = fields => ({ result_code: 200, result_msg: 'OK', ...fields });
const row = (id, fields = {}) => ({ session_id: id, title: `가상 기록 ${id}`, pinned: false, updated_at: '2026-12-01T10:00:00+09:00', ...fields });
const page = (rows, index = 0) => ok({ sessions: rows, page: index, size: 20 });
const message = (id, sender, content, checkId = null) => ({ message_id: id, sender, content, check_id: checkId, created_at: '2026-12-01T10:00:00+09:00' });
const detail = (id, messages = []) => ok({ session_id: id, title: `가상 기록 ${id}`, pinned: false, messages });
const emergency = { level: 'IMMEDIATE_119', by: 'RULE', guidance: '가상의 응급 안내' };
const check = fields => ok({ check_id: 'C-fixture', status: 'FAILED', answer: null, sentences: [], truncated: false,
  inspection: { performed: false, reason: 'AI_NOT_CONNECTED', message: '가상 미연동 상태' }, emergency, ...fields });
const deferred = () => { let resolve; const promise = new Promise(r => { resolve = r; }); return { promise, resolve }; };
const tick = () => new Promise(resolve => setTimeout(resolve, 0));
async function until(predicate) { for (let i = 0; i < 100; i++) { if (predicate()) return; await tick(); } assert.fail('operation did not settle'); }
function requester(handler) {
  const requests = [];
  return { requests, async request(path, options = {}) { const request = { path, ...options }; requests.push(request); return handler(request); } };
}

test('history list/detail use actual pagination paths and exclude legacy summary grades', async () => {
  const transport = requester(r => r.path.includes('?') ? page([row(42, { last_grade: 'SAFE' })])
    : detail(42, [{ ...message(1, 'USER', '[이름] 가상 질문', 'C-fixture'), final_grade: 'DANGER' }]));
  const api = new HistoryApi(transport);
  const listed = await api.list();
  const loaded = await api.detail(42);
  assert.equal(transport.requests[0].path, '/api/consultations?page=0&size=20');
  assert.equal(transport.requests[1].path, '/api/consultations/42');
  assert.equal('last_grade' in listed.sessions[0], false);
  assert.equal('final_grade' in loaded.messages[0], false);
  assert.equal(loaded.messages[0].content, '[이름] 가상 질문');
  assert.equal(listed.sessions[0].pinned, false);
});

test('rename, pin, single delete and confirmed bulk delete send exact JSON and methods', async () => {
  const transport = requester(() => ok({ deleted: 2 })); const api = new HistoryApi(transport);
  await api.update(42, { title: '가상 제목' }); await api.update(42, { pinned: true });
  await api.update(42, { pinned: false }); await api.remove(42);
  assert.throws(() => api.removeAll(false), e => e.code === 601);
  await api.removeAll(true);
  assert.deepEqual(transport.requests.map(({ path, method, body }) => ({ path, method, body })), [
    { path: '/api/consultations/42', method: 'PUT', body: { title: '가상 제목' } },
    { path: '/api/consultations/42', method: 'PUT', body: { pinned: true } },
    { path: '/api/consultations/42', method: 'PUT', body: { pinned: false } },
    { path: '/api/consultations/42', method: 'DELETE', body: undefined },
    { path: '/api/consultations?confirm=true', method: 'DELETE', body: undefined },
  ]);
});

test('invalid IDs, malformed history responses and invalid title lengths fail closed', async () => {
  const transport = requester(() => page([row(1, { pinned: 'Y' })])); const api = new HistoryApi(transport);
  await assert.rejects(() => api.detail(-1), e => e.kind === 'protocol');
  await assert.rejects(() => api.list(), e => e.kind === 'protocol');
  assert.throws(() => api.update(1, { title: ' ' }), e => e.code === 601);
  assert.equal(titleError('😀'.repeat(40)), null); assert.ok(titleError('😀'.repeat(41)));
  const bad = new HistoryApi(requester(() => detail(1, [message(1, 'UNKNOWN', '가상 텍스트')])));
  await assert.rejects(() => bad.detail(1), e => e.kind === 'protocol');
});

test('loaded-title search has no server query and ordering is pinned then modified date', () => {
  const rows = [row(1), row(2, { pinned: true, title: 'ABC 가상' }), row(3, { updated_at: '2026-12-01T11:00:00+09:00' })];
  assert.deepEqual(sortedSessions([...rows, row(1)]).map(row => row.session_id), [2, 3, 1]);
  assert.deepEqual(searchLoaded(rows, 'ａｂｃ').map(row => row.session_id), [2]);
  assert.deepEqual(searchLoaded(rows, '없는 제목'), []);
  const now = Date.parse('2026-12-01T01:00:00+09:00');
  assert.equal(historySection(row(1, { updated_at: '2026-11-30T23:50:00+09:00' }), now), '어제');
  assert.equal(historySection(row(2, { pinned: true }), now), '고정');
});

test('history pagination deduplicates rows and closing cancels reads and erases cached text', async () => {
  const second = deferred(); const transport = requester(r => r.path.includes('page=0') ? page(Array.from({ length: 20 }, (_, i) => row(i + 1))) : second.promise);
  const store = new HistoryStore(new HistoryApi(transport)); store.open();
  await until(() => !store.getSnapshot().loading); assert.equal(store.getSnapshot().hasMore, true);
  const more = store.loadMore(); assert.equal(await store.loadMore(), false);
  second.resolve(page([row(20), row(21)], 1)); await more;
  assert.equal(store.getSnapshot().rows.length, 21); assert.equal(store.getSnapshot().hasMore, false);
  store.close(); assert.deepEqual(store.getSnapshot().rows, []);
  assert.equal(transport.requests.every(r => !r.path.includes('search=')), true);
});

test('late list data cannot repopulate a closed panel', async () => {
  const waiting = deferred(); const transport = requester(() => waiting.promise);
  const store = new HistoryStore(new HistoryApi(transport)); store.open();
  store.close(); assert.equal(transport.requests[0].signal.aborted, true);
  waiting.resolve(page([row(1)])); await tick(); assert.deepEqual(store.getSnapshot().rows, []);
});

test('rename reloads server-masked title; delete invalidates only acknowledged records', async () => {
  let renamed = false; const deleted = []; const updated = [];
  const unbind = onHistoryDeleted(id => deleted.push(id)); const unbindUpdate = onHistoryUpdated(row => updated.push(row.title));
  const store = new HistoryStore(new HistoryApi(requester(r => {
    if (r.method === 'PUT') { renamed = true; return ok(); }
    if (r.method === 'DELETE') return ok({ deleted: 1 });
    return page([row(1, { title: renamed ? '[이름] 가상 제목' : '이전 제목' })]);
  })));
  try {
    store.open(); await until(() => !store.getSnapshot().loading);
    assert.equal(await store.rename(1, '가상 원문 제목'), true);
    assert.equal(store.getSnapshot().rows[0].title, '[이름] 가상 제목');
    assert.deepEqual(updated, ['[이름] 가상 제목']);
    await store.remove(1); await store.removeAll(true); assert.deepEqual(deleted, [1, null]);
  } finally { unbind(); unbindUpdate(); store.close(); }
});

test('failed and concurrent mutations do not report successful deletion', async () => {
  const waiting = deferred(); let writes = 0; const deletes = [];
  const unsubscribe = onHistoryDeleted(id => deletes.push(id));
  const store = new HistoryStore({ list: async () => page([row(1)]), update: async () => {}, removeAll: async () => {},
    remove: async () => { writes++; await waiting.promise; throw new ApiError('다른 사용자 자료', 'server', 403, 609); } });
  try {
    store.open(); await until(() => !store.getSnapshot().loading);
    const first = store.remove(1); assert.equal(await store.remove(1), false); waiting.resolve();
    assert.equal(await first, false); assert.equal(writes, 1); assert.deepEqual(deletes, []);
    assert.equal(store.getSnapshot().rows.length, 1); assert.match(store.getSnapshot().error, /다른 사용자/);
  } finally { unsubscribe(); store.close(); }
});

function historyConversation(handler) {
  const transport = requester(handler);
  const conversation = new Conversation(new ConsultationApi(transport), { intervalMs: 3, maxPolls: 2 }, new HistoryApi(transport));
  conversation.resume(); return { conversation, transport };
}
test('saved USER/AI/SYSTEM text restores without invented replies and follow-up uses selected session', async () => {
  const f = historyConversation(r => r.path === '/api/consultations/42'
    ? detail(42, [message(1, 'USER', '[이름] 가상 질문', 'C-fixture'), message(2, 'AI', '가상의 저장된 텍스트'), message(3, 'SYSTEM', '가상 시스템 안내')])
    : r.method === 'POST' ? { ...check(), result_code: 202, session_id: 42, message_id: 4 } : check());
  try {
    assert.equal(await f.conversation.openHistory(42), true);
    const turn = f.conversation.getSnapshot().turns[0];
    assert.equal(turn.question, '[이름] 가상 질문'); assert.equal(turn.storedAnswer, '가상의 저장된 텍스트');
    assert.deepEqual(turn.systemMessages, ['가상 시스템 안내']); assert.equal(turn.result.answer, null);
    assert.equal(f.conversation.getSnapshot().emergency.level, 'IMMEDIATE_119');
    await f.conversation.send('가상 후속 질문');
    assert.equal(f.transport.requests.find(r => r.method === 'POST').path, '/api/consultations/42/messages');
  } finally { f.conversation.dispose(); }
});

test('nonconsenting follow-up never creates a local persisted record and null check stays unknown', async () => {
  const f = historyConversation(r => r.method === 'POST' ? { ...check(), result_code: 202, session_id: null, message_id: null }
    : r.path === '/api/consultations/42' ? detail(42, [message(1, 'USER', '가상 이전 질문')]) : check());
  try {
    await f.conversation.openHistory(42);
    assert.equal(f.conversation.getSnapshot().turns[0].result, null);
    await f.conversation.send('가상 저장 미동의 질문');
    assert.equal(f.conversation.getSnapshot().sessionId, null);
    await f.conversation.send('가상 다음 질문');
    assert.equal(f.transport.requests.filter(r => r.method === 'POST')[1].path, '/api/consultations');
    f.conversation.forgetHistory(42); // The current session is null, but this view still contains saved turns from 42.
    assert.deepEqual(f.conversation.getSnapshot().turns, []);
  } finally { f.conversation.dispose(); }
});

test('deletion wipes active conversation but retains emergency and ignores unrelated deletion', async () => {
  const f = historyConversation(r => r.path === '/api/consultations/42' ? detail(42, [message(1, 'USER', '가상 질문', 'C-fixture')]) : check());
  try {
    await f.conversation.openHistory(42); f.conversation.forgetHistory(77);
    assert.equal(f.conversation.getSnapshot().turns.length, 1);
    f.conversation.forgetHistory(42);
    assert.equal(f.conversation.getSnapshot().sessionId, null); assert.deepEqual(f.conversation.getSnapshot().turns, []);
    assert.equal(f.conversation.getSnapshot().emergency.level, 'IMMEDIATE_119');
  } finally { f.conversation.dispose(); }
});

test('deleted or superseded in-flight history cannot restore erased text', async () => {
  const waiting = deferred(); const f = historyConversation(() => waiting.promise);
  try {
    const opened = f.conversation.openHistory(42); f.conversation.forgetHistory(null);
    assert.equal(f.transport.requests[0].signal.aborted, true);
    waiting.resolve(detail(42, [message(1, 'USER', '가상 늦은 응답')]));
    assert.equal(await opened, false); assert.deepEqual(f.conversation.getSnapshot().turns, []);
  } finally { f.conversation.dispose(); }
});

test('history ownership error preserves current emergency and never sends a follow-up to denied session', async () => {
  const f = historyConversation(r => r.path === '/api/consultations/42' ? detail(42, [message(1, 'USER', '가상 질문', 'C-fixture')])
    : r.path === '/api/consultations/77' ? Promise.reject(new ApiError('접근 금지', 'server', 403, 609)) : check());
  try {
    await f.conversation.openHistory(42); assert.equal(await f.conversation.openHistory(77), false);
    assert.equal(f.conversation.getSnapshot().sessionId, 42); assert.equal(f.conversation.getSnapshot().emergency.level, 'IMMEDIATE_119');
    assert.equal(f.conversation.getSnapshot().loadingHistory, false); assert.equal(f.conversation.getSnapshot().busy, false);
  } finally { f.conversation.dispose(); }
});

const profile = { login_id: 'fixture01', nickname: '가상닉네임', save_history: true, created_at: '2026-12-01T01:00:00+09:00' };
function accountFixture(handler) {
  const requests = []; const store = { saved: null, async get() { return this.saved; }, async set(value) { this.saved = value; }, async remove() { this.saved = null; } };
  const client = new ApiClient('http://localhost:12345', async (url, options) => {
    const r = { path: new URL(url).pathname, method: options.method, body: options.body ? JSON.parse(options.body) : undefined };
    requests.push(r);
    if (r.path === '/api/auth/tokens' && r.method === 'POST') return Response.json(ok({ access_token: 'synthetic-access', refresh_token: 'synthetic-refresh' }));
    if (r.path === '/api/users/me' && r.method === 'GET' && !handler) return Response.json(ok(profile));
    return handler(r);
  });
  const session = new SessionManager(new AuthApi(client), store);
  return { session, store, requests, login: () => session.login({ login_id: 'fixture01', password: 'synthetic input only' }, true) };
}
test('profile updates exact snake_case fields and save consent changes without deleting history', async () => {
  const f = accountFixture(r => Response.json(r.method === 'GET' ? ok(profile) : ok())); await f.login();
  await f.session.updateProfile({ nickname: '변경닉네임', save_history: false });
  assert.deepEqual(f.requests.at(-1), { path: '/api/users/me', method: 'PUT', body: { nickname: '변경닉네임', save_history: false } });
  assert.equal(f.session.getSnapshot().user.save_history, false); assert.equal(f.session.getSnapshot().user.nickname, '변경닉네임');
  assert.equal(f.requests.some(r => r.method === 'DELETE'), false);
  assert.equal(nicknameError('😀'.repeat(12)), null); assert.ok(nicknameError('가'));
});

test('late profile read cannot revert a successfully changed save consent', async () => {
  let getCount = 0; const late = deferred();
  const f = accountFixture(r => r.method === 'GET' ? ++getCount === 1 ? Response.json(ok(profile)) : late.promise : Response.json(ok()));
  await f.login(); const pending = f.session.refreshProfile();
  await f.session.updateProfile({ save_history: false }); late.resolve(Response.json(ok(profile))); await pending;
  assert.equal(f.session.getSnapshot().user.save_history, false);
});

test('password validation rejects missing current password, weak or mismatched replacement', () => {
  assert.ok(passwordChangeError('', 'Abcd1234', 'Abcd1234')); assert.ok(passwordChangeError('가상', 'abcdefgh', 'abcdefgh'));
  assert.ok(passwordChangeError('가상', 'Abcd1234', 'mismatch')); assert.ok(passwordChangeError('가상', 'Abcd 1234', 'Abcd 1234'));
  assert.equal(passwordChangeError('synthetic old', 'Abcd1234', 'Abcd1234'), null);
});

test('successful password change and withdrawal clear both memory and secure refresh storage without reauthentication', async () => {
  for (const action of ['changePassword', 'withdraw']) {
    const f = accountFixture(r => Response.json(r.method === 'GET' ? ok(profile) : ok())); await f.login();
    const before = f.requests.length;
    await new AccountActions(f.session)[action]('synthetic current', 'synthetic replacement');
    assert.equal(f.session.getSnapshot().status, 'anonymous'); assert.equal(f.store.saved, null);
    assert.equal(f.requests.length - before, 1);
    assert.deepEqual(f.requests.at(-1), action === 'changePassword'
      ? { path: '/api/users/me/password', method: 'PUT', body: { current_password: 'synthetic current', new_password: 'synthetic replacement' } }
      : { path: '/api/users/me', method: 'DELETE', body: { password: 'synthetic current' } });
    await assert.rejects(() => f.session.request('/api/users/me'), e => e.code === 607);
  }
});

test('wrong current password or unsupported withdrawal role leaves the authenticated session intact', async () => {
  for (const [code, status] of [[608, 400], [609, 403]]) {
    const f = accountFixture(r => Response.json(r.method === 'GET' ? ok(profile) : { result_code: code, result_msg: '가상 거절 응답' }, { status: r.method === 'GET' ? 200 : status }));
    await f.login(); await assert.rejects(() => new AccountActions(f.session).withdraw('synthetic current'), e => e.code === code);
    assert.equal(f.session.getSnapshot().status, 'authenticated'); assert.notEqual(f.store.saved, null);
  }
});

test('uncertain password/withdrawal network outcome clears local login and never retries destructive requests', async () => {
  for (const action of ['changePassword', 'withdraw']) {
    const f = accountFixture(r => { if (r.method === 'GET') return Response.json(ok(profile)); throw new Error('synthetic transport failure'); });
    await f.login(); const before = f.requests.length;
    await assert.rejects(() => new AccountActions(f.session)[action]('synthetic current', 'synthetic replacement'), e => e.kind === 'network' && e.message.includes('자동 재요청하지 않습니다'));
    assert.equal(f.requests.length - before, 1); assert.equal(f.session.getSnapshot().status, 'anonymous'); assert.equal(f.store.saved, null);
  }
});

test('invalid account profile response fails closed instead of inventing user information', async () => {
  const api = new AccountApi(requester(() => ok({ ...profile, save_history: 'N' })));
  await assert.rejects(() => api.profile(), e => e.kind === 'protocol');
});
