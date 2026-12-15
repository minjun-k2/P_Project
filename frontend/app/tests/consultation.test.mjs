import assert from 'node:assert/strict';
import { test } from 'node:test';

import { ApiClient, ApiError } from '../src/api/client.ts';
import { AuthApi } from '../src/api/auth.ts';
import { SessionManager } from '../src/auth/session.ts';
import { ConsultationApi } from '../src/api/consultations.ts';
import { readEmergency, retainEmergency } from '../src/api/emergency.ts';
import { Conversation, questionError } from '../src/features/consultation/conversation.ts';
import { answerSegments, overallRisk, resultState, toCheckView, validDistribution } from '../src/features/consultation/result.ts';

// Synthetic transport and presentation fixtures only. No actual medical advice or models.
const inspection = { performed: false, reason: 'AI_NOT_CONNECTED', message: '외부 LLM 및 AI 검사가 연결되지 않아 검사하지 않았습니다.' };
const general = { level: 'GENERAL', by: 'RULE', guidance: '가상 규칙 미검출 안내' };
const urgent = { level: 'IMMEDIATE_119', by: 'RULE', guidance: '가상 응급 안내' };
const submitted = (fields = {}) => ({ result_code: 202, result_msg: '접수', session_id: 42, message_id: 7,
  check_id: 'C-fixture', status: 'FAILED', final_grade: 'UNCHECKED', emergency: general, inspection, ...fields });
const checked = (fields = {}) => ({ result_code: 200, result_msg: 'OK', check_id: 'C-fixture', status: 'FAILED',
  final_grade: 'UNCHECKED', emergency: general, inspection, answer: null, sentences: [], truncated: false, ...fields });
const pending = (status = 'QUEUED') => checked({ status, inspection: { performed: null, reason: 'TEST_PENDING', message: '가상 처리 중' } });
const done = () => checked({ status: 'DONE', answer: '가상 테스트 텍스트', inspection: { performed: true, reason: 'TEST_DONE', message: '가상 완료' } });
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));

async function waitFor(predicate, label) {
  for (let attempt = 0; attempt < 150; attempt++) { if (predicate()) return; await pause(2); }
  assert.fail(label);
}

function fixture(handler) {
  const requests = [];
  const requester = {
    async request(path, options = {}) {
      const request = { path, ...options };
      requests.push(request);
      return handler(request);
    },
  };
  const api = new ConsultationApi(requester);
  const conversation = new Conversation(api, { intervalMs: 3, maxPolls: 4 });
  conversation.resume();
  return { api, conversation, requests };
}

test('question validation uses Unicode code points and sends no invalid question', async () => {
  assert.ok(questionError('  \n\t'));
  assert.equal(questionError('😀'.repeat(1000)), null);
  assert.ok(questionError('😀'.repeat(1001)));
  const f = fixture(() => { throw new Error('invalid input must never be sent'); });
  assert.equal(await f.conversation.send(''), false);
  assert.equal(await f.conversation.send('x'.repeat(1001)), false);
  assert.equal(f.requests.length, 0);
  f.conversation.dispose();
});

test('create then follow-up uses exact public paths and question JSON only', async () => {
  const f = fixture(r => r.method === 'POST' ? submitted() : checked());
  await f.conversation.send('가상 질문 하나');
  await f.conversation.send('가상 후속 질문');
  assert.deepEqual(f.requests.filter(r => r.method === 'POST').map(r => ({ path: r.path, body: r.body })), [
    { path: '/api/consultations', body: { question: '가상 질문 하나' } },
    { path: '/api/consultations/42/messages', body: { question: '가상 후속 질문' } },
  ]);
  assert.equal(f.conversation.getSnapshot().turns.length, 2);
  assert.equal(f.conversation.getSnapshot().turns[0].result.answer, null);
  f.conversation.dispose();
});

test('nonconsenting/null-session responses keep local turns but never invent a session ID', async () => {
  const f = fixture(r => r.method === 'POST' ? submitted({ session_id: null, message_id: null }) : checked());
  await f.conversation.send('가상 질문 하나');
  await f.conversation.send('가상 질문 둘');
  assert.ok(f.requests.filter(r => r.method === 'POST').every(r => r.path === '/api/consultations'));
  assert.equal(f.conversation.getSnapshot().sessionId, null);
  assert.equal(f.conversation.getSnapshot().turns.length, 2);
  f.conversation.dispose();
});

test('FAILED/AI_NOT_CONNECTED is terminal after exactly one confirming GET, not queued', async () => {
  const f = fixture(r => r.method === 'POST' ? submitted() : checked());
  await f.conversation.send('가상 질문');
  await pause(20);
  assert.equal(f.requests.length, 2);
  assert.equal(f.conversation.getSnapshot().busy, false);
  const view = f.conversation.getSnapshot().turns[0].result;
  assert.equal(resultState(view), 'unavailable');
  assert.equal(view.m1, null);
  assert.equal(view.scope, null);
  assert.deepEqual(view.sentences, []);
  f.conversation.dispose();
});

test('OpenAI generation polls to an actual preview answer while disconnected inspection remains unavailable', async () => {
  const generating = { performed: null, reason: 'LLM_GENERATING', message: '가상 답변 생성 중' };
  let gets = 0;
  const f = fixture(r => r.method === 'POST' ? submitted({ status: 'RUNNING', inspection: generating })
    : ++gets === 1 ? checked({ status: 'RUNNING', inspection: generating })
      : checked({ answer: '가상의 외부 답변 문자열', emergency: urgent,
        inspection: { performed: false, reason: 'WORKER_NOT_CONNECTED', message: '가상 개발용 미검사 경고' } }));
  try {
    await f.conversation.send('가상 건강 질문');
    assert.equal(resultState(f.conversation.getSnapshot().turns[0].result), 'processing');
    await waitFor(() => !f.conversation.getSnapshot().busy, 'generation should settle');
    const view = f.conversation.getSnapshot().turns[0].result;
    assert.equal(view.answer, '가상의 외부 답변 문자열');
    assert.equal(resultState(view), 'unavailable'); assert.equal(view.performed, false);
    assert.equal(view.m1, null); assert.equal(view.scope, null); assert.deepEqual(view.sentences, []);
    assert.equal(f.conversation.getSnapshot().emergency.level, 'IMMEDIATE_119'); assert.equal(gets, 2);
  } finally { f.conversation.dispose(); }
});

test('duplicate send is blocked while the first POST is in flight', async () => {
  let release;
  const response = new Promise(resolve => { release = resolve; });
  const f = fixture(r => r.method === 'POST' ? response : checked());
  const first = f.conversation.send('가상 질문');
  assert.equal(await f.conversation.send('중복 가상 질문'), false);
  release(submitted());
  await first;
  assert.equal(f.requests.filter(r => r.method === 'POST').length, 1);
  f.conversation.dispose();
});

test('QUEUED/RUNNING polls until DONE and preserves the actual answer', async () => {
  let gets = 0;
  const f = fixture(r => r.method === 'POST' ? submitted({ status: 'QUEUED', inspection: pending().inspection })
    : ++gets < 3 ? pending('RUNNING') : done());
  await f.conversation.send('가상 질문');
  await waitFor(() => !f.conversation.getSnapshot().busy, 'poll should finish');
  assert.equal(gets, 3);
  assert.equal(f.conversation.getSnapshot().turns[0].result.answer, '가상 테스트 텍스트');
  assert.equal(resultState(f.conversation.getSnapshot().turns[0].result), 'complete');
  f.conversation.dispose();
});

test('polling has a finite limit and does not change the server status to TIMEOUT', async () => {
  const f = fixture(r => r.method === 'POST' ? submitted({ status: 'QUEUED', inspection: pending().inspection }) : pending());
  await f.conversation.send('가상 질문');
  await waitFor(() => !f.conversation.getSnapshot().busy, 'finite polling should stop');
  assert.equal(f.requests.filter(r => r.method !== 'POST').length, 4);
  assert.equal(f.conversation.getSnapshot().turns[0].phase, 'poll-error');
  assert.equal(f.conversation.getSnapshot().turns[0].result.status, 'QUEUED');
  f.conversation.dispose();
});

test('pause cancels a poll and prevents late data; resume uses GET only', async () => {
  let release;
  let getCount = 0;
  const held = new Promise(resolve => { release = resolve; });
  const f = fixture(r => r.method === 'POST' ? submitted({ status: 'QUEUED', inspection: pending().inspection })
    : ++getCount === 1 ? held : checked());
  const sending = f.conversation.send('가상 질문');
  await waitFor(() => getCount === 1, 'initial GET should start');
  f.conversation.pause();
  assert.equal(f.requests[1].signal.aborted, true);
  release(done());
  await sending;
  assert.equal(f.conversation.getSnapshot().turns[0].phase, 'paused');
  f.conversation.resume();
  await waitFor(() => !f.conversation.getSnapshot().busy, 'resume should finish');
  assert.equal(f.requests.filter(r => r.method === 'POST').length, 1);
  assert.equal(getCount, 2);
  f.conversation.dispose();
});

test('pause during POST marks an uncertain outcome and never resends on resume', async () => {
  let release;
  const held = new Promise(resolve => { release = resolve; });
  const f = fixture(() => held);
  const sending = f.conversation.send('가상 질문');
  f.conversation.pause();
  assert.equal(f.requests[0].signal.aborted, true);
  f.conversation.resume();
  release(submitted());
  await sending;
  assert.equal(f.requests.length, 1);
  assert.equal(f.conversation.getSnapshot().turns[0].phase, 'request-error');
  assert.equal(f.conversation.getSnapshot().sessionId, null);
  f.conversation.dispose();
});

test('new conversation drops old content and ignores stale POST/GET responses', async () => {
  let release;
  const held = new Promise(resolve => { release = resolve; });
  const f = fixture(() => held);
  const sending = f.conversation.send('가상 비공개 입력');
  f.conversation.newConversation();
  release(submitted({ emergency: urgent }));
  await sending;
  assert.deepEqual(f.conversation.getSnapshot().turns, []);
  assert.equal(f.conversation.getSnapshot().emergency, null);
  assert.equal(f.conversation.getSnapshot().sessionId, null);
  f.conversation.dispose();
});

test('masking failure preserves 119 guidance even after failed/GENERAL check and later questions', async () => {
  let posts = 0;
  const f = fixture(r => r.method === 'POST'
    ? submitted({ session_id: null, message_id: null, emergency: ++posts === 1 ? urgent : general,
      inspection: { performed: false, reason: 'MASKING_FAILED', message: '가상 마스킹 실패' } })
    : checked());
  await f.conversation.send('가상 질문');
  assert.equal(f.conversation.getSnapshot().turns[0].result.emergency.level, 'IMMEDIATE_119');
  await f.conversation.send('가상 후속 질문');
  assert.equal(f.conversation.getSnapshot().emergency.level, 'IMMEDIATE_119');
  assert.equal(retainEmergency(urgent, null).level, 'IMMEDIATE_119');
  const modelLater = { level: 'IMMEDIATE_119', by: 'MODEL', guidance: '가상 모델 안내', probs: { IMMEDIATE_119: 0.7, URGENT_CARE: 0.2, GENERAL: 0.1 }, threshold: 0.4 };
  const merged = retainEmergency(urgent, modelLater);
  assert.equal(merged.by, 'RULE');
  assert.equal(merged.guidance, '가상 응급 안내');
  assert.equal(merged.probs.IMMEDIATE_119, 0.7);
  assert.equal(retainEmergency(modelLater, { ...urgent, probs: { IMMEDIATE_119: 0.1, URGENT_CARE: 0.2, GENERAL: 0.7 } }).probs.IMMEDIATE_119, 0.7);
  assert.equal(readEmergency({ level: 'SAFE' }), null);
  f.conversation.dispose();
});

test('429 safety payload and Retry-After survive the shared API client and block repeated sends', async () => {
  const client = new ApiClient('http://localhost', async () => Response.json({
    result_code: 616, result_msg: '호출 한도 초과', emergency: urgent,
  }, { status: 429, headers: { 'Retry-After': '30' } }));
  const api = new ConsultationApi({ request: client.request.bind(client) });
  const chat = new Conversation(api);
  chat.resume();
  await chat.send('가상 질문');
  assert.equal(chat.getSnapshot().emergency.level, 'IMMEDIATE_119');
  assert.ok(chat.getSnapshot().blockedUntil > Date.now());
  chat.newConversation();
  assert.equal(await chat.send('가상 질문'), false);
  chat.dispose();
});

test('malformed inspection preserves a valid emergency payload without inventing results', async () => {
  const f = fixture(() => submitted({ inspection: {}, emergency: urgent }));
  await f.conversation.send('가상 질문');
  assert.equal(f.conversation.getSnapshot().emergency.level, 'IMMEDIATE_119');
  assert.equal(f.conversation.getSnapshot().turns[0].result, null);
  assert.equal(f.requests.length, 1);
  f.conversation.dispose();
});

test('unknown legacy contracts never imply safe, complete, or inspection scope', () => {
  const view = toCheckView(checked({ status: 'DONE', final_grade: 'SAFE',
    inspection: { performed: null, reason: 'RESULT_CONTRACT_PENDING', message: '가상 구형 결과' },
    sentences: [{ m2_score: 0.9, score: 23.1 }], scope: 'OUT', emergency: general }));
  assert.equal(resultState(view), 'unknown');
  assert.equal(view.scope, null);
  assert.equal(view.m1, null);
  assert.deepEqual(view.sentences, []);
  assert.equal(resultState({ ...view, performed: true, reason: 'TEST_DONE', scope: 'OUT' }), 'out-of-scope');
  assert.equal(resultState({ ...view, status: 'TIMEOUT' }), 'unavailable');
});

test('M2 overall risk uses 1-SAFE; BM25 and top-class score are not inputs', () => {
  const probabilities = { EMERGENCY_DOWNPLAY: 0.2, CARE_AVOIDANCE: 0.1, UNSUPPORTED_CLAIM: 0.05, DRUG_ERROR: 0.15, SAFE: 0.5 };
  assert.equal(overallRisk(probabilities), 0.5);
  assert.equal(overallRisk({ ...probabilities, score: 24.8 }), 0.5);
  assert.equal(overallRisk({ score: 24.8, SAFE: 0.5 }), null);
  assert.equal(overallRisk({ ...probabilities, SAFE: NaN }), null);
  assert.equal(validDistribution({ IMMEDIATE_119: 0.1, URGENT_CARE: 0.3, GENERAL: 0.6 }, ['IMMEDIATE_119', 'URGENT_CARE', 'GENERAL']), true);
});

test('sentence highlights preserve original Unicode text and reject mismatched or overlapping offsets', () => {
  const answer = '😀 첫 문장. 둘째 문장.';
  const sentence = { id: 's1', text: '첫 문장.', start: 3, end: 8, flagged: true };
  const segments = answerSegments(answer, [sentence]);
  assert.equal(segments.map(s => s.text).join(''), answer);
  assert.equal(segments.find(s => s.flagged).text, sentence.text);
  assert.deepEqual(answerSegments(answer, [{ ...sentence, start: 0 }]), [{ text: answer, flagged: false }]);
  assert.deepEqual(answerSegments(answer, [sentence, sentence]), [{ text: answer, flagged: false }]);
});

test('HTTP abort is classified as cancellation rather than a network or authentication error', async () => {
  const client = new ApiClient('http://localhost', async (_url, options) => new Promise((_resolve, reject) => {
    options.signal.addEventListener('abort', () => reject(new Error('synthetic abort')));
  }));
  const abort = new AbortController();
  const request = client.request('/api/checks/C-fixture', { signal: abort.signal });
  abort.abort();
  await assert.rejects(() => request, error => error instanceof ApiError && error.kind === 'cancelled');
});

test('poll error keeps the check ID and emergency and manual refresh is GET-only', async () => {
  let gets = 0;
  const f = fixture(r => {
    if (r.method === 'POST') return submitted({ emergency: urgent });
    if (++gets === 1) throw new ApiError('가상 네트워크 오류', 'network');
    return checked();
  });
  await f.conversation.send('가상 질문');
  assert.equal(f.conversation.getSnapshot().turns[0].phase, 'poll-error');
  assert.equal(f.conversation.getSnapshot().emergency.level, 'IMMEDIATE_119');
  await f.conversation.refresh(f.conversation.getSnapshot().turns[0].id);
  assert.equal(gets, 2);
  assert.equal(f.requests.filter(r => r.method === 'POST').length, 1);
  f.conversation.dispose();
});

test('consultation requests reuse the existing single-refresh JWT flow without changing the request body', async () => {
  let rotations = 0;
  let posts = 0;
  const bodies = [];
  const response = fields => Response.json({ result_code: 200, result_msg: 'OK', ...fields });
  const client = new ApiClient('http://localhost', async (url, options) => {
    const path = new URL(url).pathname;
    if (path === '/api/auth/tokens' && options.method === 'POST') return response({ access_token: 'synthetic-old', refresh_token: 'synthetic-refresh-old' });
    if (path === '/api/auth/tokens' && options.method === 'PUT') { rotations++; return response({ access_token: 'synthetic-new', refresh_token: 'synthetic-refresh-new' }); }
    if (path === '/api/users/me') return response({ login_id: 'fixture01', nickname: '가상계정', save_history: false, created_at: '2026-12-01T00:00:00+09:00' });
    if (path === '/api/consultations') {
      posts++; bodies.push(JSON.parse(options.body));
      if (options.headers.Authorization === 'Bearer synthetic-old') return Response.json({ result_code: 607, result_msg: '토큰 없음·만료·위조' }, { status: 401 });
      return Response.json(submitted({ session_id: null, message_id: null }), { status: 202 });
    }
    return Response.json(checked());
  });
  const session = new SessionManager(new AuthApi(client), { get: async () => null, set: async () => {}, remove: async () => {} });
  await session.login({ login_id: 'fixture01', password: 'synthetic input only' }, false);
  const chat = new Conversation(new ConsultationApi({ request: session.request.bind(session) }));
  chat.resume();
  await chat.send('가상 질문');
  assert.equal(rotations, 1);
  assert.equal(posts, 2);
  assert.deepEqual(bodies, [{ question: '가상 질문' }, { question: '가상 질문' }]);
  assert.equal(chat.getSnapshot().turns[0].phase, 'settled');
  assert.equal(session.getSnapshot().status, 'authenticated');
  chat.dispose();
});
