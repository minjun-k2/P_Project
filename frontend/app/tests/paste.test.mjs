import assert from 'node:assert/strict';
import { test } from 'node:test';
import { PasteApi, pasteInputError } from '../src/api/paste.ts';
import { ApiError } from '../src/api/client.ts';
import { PasteFlow } from '../src/features/consultation/paste-flow.ts';
import { canHighlight, overallRisk, resultState, toCheckView } from '../src/features/consultation/result.ts';

// Synthetic public responses only; no production fixture import or clipboard access.
const data = fields => ({ result_code: 200, result_msg: 'OK', check_id: 'C-paste-fixture', source_type: 'PASTE',
  source_ai: null, question: null, status: 'FAILED', final_grade: null, answer: null, sentences: [], truncated: false,
  emergency: { level: 'GENERAL', by: 'RULE', guidance: null }, offset_unit: 'UTF16', scope: null,
  inspection: { performed: false, reason: 'WORKER_NOT_CONNECTED', message: '가상 워커 미연동 안내' }, ...fields });
const pending = () => data({ status: 'RUNNING', processing: { answer: 'QUEUED', triage: 'QUEUED', generation: '' },
  inspection: { performed: null, reason: 'WORKER_PENDING', message: '가상 검사 대기' } });
const completed = () => data({ status: 'DONE', answer: '😀 [이름] 가상 답변', question: '가상 질문', scope: 'IN',
  inspection: { performed: true, reason: 'CHECK_COMPLETED', message: '가상 검사 완료' },
  sentences: [{ index: 0, start: 3, end: 13, text: '[이름] 가상 답변', care_advice: false,
    risk: { probs: { SAFE: 0.1, DRUG_ERROR: 0.6, EMERGENCY_DOWNPLAY: 0.1, CARE_AVOIDANCE: 0.1, UNSUPPORTED_CLAIM: 0.1 }, top: 'DRUG_ERROR', flagged: true },
    evidence: { verdict: null, probs: null, items: [] } }] });
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
async function until(predicate) { for (let i = 0; i < 150; i++) { if (predicate()) return; await sleep(2); } assert.fail('synthetic operation did not settle'); }
function fixture(handler, policy = {}) {
  const calls = [];
  const api = new PasteApi({ async request(path, options = {}) { calls.push({ path, ...options }); return handler(path, options); } });
  const flow = new PasteFlow(api, { intervalMs: 2, maxPolls: 3, ...policy }); flow.conversation.resume();
  return { api, flow, calls, chat: flow.conversation };
}

test('paste lengths use code points, optional question stays optional, and blank answers are blocked', () => {
  assert.ok(pasteInputError({ answer: '  ' })); assert.ok(pasteInputError({ answer: '가'.repeat(5001) }));
  assert.ok(pasteInputError({ answer: '가상 답변', question: '가'.repeat(1001) }));
  assert.ok(pasteInputError({ answer: '가상 답변', source_ai: 'x'.repeat(51) }));
  assert.equal(pasteInputError({ answer: '😀'.repeat(5000) }), null);
});

test('submission sends exact design fields to /api/paste-checks; no OpenAI or chat endpoint', async () => {
  const f = fixture(() => data());
  try {
    await f.flow.submit({ question: '가상 질문', answer: '가상 답변', source_ai: '가상 AI' });
    assert.deepEqual(f.calls.map(c => c.path), ['/api/paste-checks', '/api/checks/C-paste-fixture']);
    assert.deepEqual(f.calls[0].body, { question: '가상 질문', answer: '가상 답변', source_ai: '가상 AI' });
    assert.equal(f.chat.getSnapshot().sessionId, null); assert.equal(f.chat.getSnapshot().turns[0].result.sourceType, 'PASTE');
  } finally { f.chat.dispose(); }
});

test('answer-only input does not invent a question and displays worker incompatibility as unavailable', async () => {
  const f = fixture(() => data({ inspection: { performed: false, reason: 'QUESTIONLESS_WORKER_UNSUPPORTED', message: '가상 질문 없는 검사 미지원' } }));
  try {
    await f.flow.submit({ answer: '가상 외부 답변' });
    assert.deepEqual(f.calls[0].body, { answer: '가상 외부 답변' });
    assert.equal(f.chat.getSnapshot().turns[0].question, '');
    assert.equal(resultState(f.chat.getSnapshot().turns[0].result), 'unavailable');
  } finally { f.chat.dispose(); }
});

test('there is no clipboard read or request until explicit valid submit, and duplicate submissions are blocked', async () => {
  let release;
  const held = new Promise(resolve => { release = resolve; });
  const f = fixture((_path, options) => options.method === 'POST' ? held : data());
  try {
    assert.equal(f.calls.length, 0); assert.equal(await f.flow.submit({ answer: '' }), false); assert.equal(f.calls.length, 0);
    const first = f.flow.submit({ answer: '가상 답변' });
    assert.equal(await f.flow.submit({ answer: '가상 중복 답변' }), false);
    release(data()); await first;
    assert.equal(f.calls.filter(c => c.method === 'POST').length, 1);
  } finally { f.chat.dispose(); }
});

test('paste result reuses M2 1-SAFE and matches UTF16 against masked server answer only', () => {
  const view = toCheckView(completed());
  assert.equal(view.sourceType, 'PASTE'); assert.equal(overallRisk(view.sentences[0].probabilities), 0.9);
  assert.equal(canHighlight(view, view.answer), true);
  assert.equal(canHighlight(view, '😀 가상 원래 이름 가상 답변'), false);
});

test('shared finite polling receives delayed M1 and can manually resume after the limit', async () => {
  let gets = 0;
  const f = fixture((_path, options) => options.method === 'POST' ? pending() : ++gets <= 3 ? pending()
    : data({ ...completed(), emergency: { level: 'IMMEDIATE_119', by: 'MODEL', alert: true,
      probs: { IMMEDIATE_119: 0.2, URGENT_CARE: 0.3, GENERAL: 0.5 }, threshold: 0.15, model_level: 'GENERAL' } }));
  try {
    await f.flow.submit({ question: '가상 질문', answer: '가상 답변' }); await until(() => !f.chat.getSnapshot().busy);
    assert.equal(f.chat.getSnapshot().turns[0].phase, 'poll-error'); assert.equal(gets, 3);
    await f.chat.refresh(f.chat.getSnapshot().turns[0].id);
    assert.equal(resultState(f.chat.getSnapshot().turns[0].result), 'complete');
    assert.equal(f.chat.getSnapshot().emergency.level, 'IMMEDIATE_119'); assert.equal(f.calls.filter(c => c.method === 'POST').length, 1);
  } finally { f.chat.dispose(); }
});

test('OUT never becomes safe and no result probabilities are generated when the worker is disabled', async () => {
  const out = toCheckView(data({ status: 'DONE', scope: 'OUT', inspection: { performed: false, reason: 'OUT_OF_SCOPE', message: '가상 범위 밖' } }));
  assert.equal(resultState(out), 'out-of-scope'); assert.deepEqual(out.sentences, []);
  const view = toCheckView(data()); assert.equal(resultState(view), 'unavailable'); assert.equal(view.m1, null); assert.deepEqual(view.sentences, []);
});

test('GET history open uses shared result reader and never creates another inspection', async () => {
  const f = fixture(() => completed());
  try {
    await f.chat.openCheck('C-paste-fixture');
    assert.equal(f.calls.length, 1); assert.equal(f.calls[0].path, '/api/checks/C-paste-fixture');
    assert.equal(f.chat.getSnapshot().turns[0].result.answer, completed().answer);
  } finally { f.chat.dispose(); }
});

test('history pagination and explicit deletion use paste paths, never delete consultation sessions', async () => {
  const f = fixture((path, options) => options.method === 'DELETE' ? { result_code: 200, result_msg: 'OK', deleted: 1 }
    : { result_code: 200, result_msg: 'OK', page: 1, size: 20, checks: [{ check_id: 'C-paste-fixture', question: null, source_ai: null, status: 'FAILED', requested_at: '2026-12-03T12:00:00+09:00' }] });
  try {
    assert.equal((await f.api.list(1)).checks.length, 1);
    await f.api.remove('C-paste-fixture'); await f.api.removeAll(true);
    assert.throws(() => f.api.removeAll(false)); assert.throws(() => f.api.remove('../bad'));
    assert.deepEqual(f.calls.map(c => c.path), ['/api/paste-checks?page=1&size=20', '/api/paste-checks/C-paste-fixture', '/api/paste-checks?confirm=true']);
  } finally { f.chat.dispose(); }
});

test('network-uncertain submission never retries automatically and preserves emergency errors', async () => {
  const f = fixture(() => { throw new ApiError('가상 네트워크 오류', 'network', undefined, undefined,
    { level: 'IMMEDIATE_119', by: 'RULE', guidance: '가상 안내' }); });
  try {
    await f.flow.submit({ answer: '가상 답변' });
    assert.equal(f.calls.length, 1); assert.equal(f.chat.getSnapshot().turns[0].phase, 'request-error');
    assert.equal(f.chat.getSnapshot().emergency.level, 'IMMEDIATE_119');
  } finally { f.chat.dispose(); }
});

test('background pause aborts paste polling and ignores a late model result after reset', async () => {
  let release, signal;
  const held = new Promise(resolve => { release = resolve; });
  const f = fixture((_path, options) => { if (options.method === 'POST') return pending(); signal = options.signal; return held; });
  try {
    const sending = f.flow.submit({ answer: '가상 답변' }); await until(() => !!signal);
    f.chat.pause(); assert.equal(signal.aborted, true); f.chat.newConversation(); release(completed()); await sending;
    assert.deepEqual(f.chat.getSnapshot().turns, []);
  } finally { f.chat.dispose(); }
});

test('another paste submission and record clearing do not retract an earlier 119 instruction', async () => {
  let posts = 0;
  const f = fixture((_path, options) => options.method === 'POST' && ++posts === 1
    ? data({ emergency: { level: 'IMMEDIATE_119', by: 'RULE', guidance: '가상 안내' } }) : data());
  try {
    await f.flow.submit({ answer: '가상 첫 답변' });
    await f.flow.submit({ answer: '가상 다음 답변' });
    assert.equal(f.chat.getSnapshot().emergency.level, 'IMMEDIATE_119');
    f.chat.newConversation(true);
    assert.equal(f.chat.getSnapshot().emergency.level, 'IMMEDIATE_119');
  } finally { f.chat.dispose(); }
});
