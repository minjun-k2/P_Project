import assert from 'node:assert/strict';
import { test } from 'node:test';

import { ApiClient, ApiError } from '../src/api/client.ts';
import { ConsultationApi } from '../src/api/consultations.ts';
import { emergencyHeadline, readEmergency } from '../src/api/emergency.ts';
import { Conversation } from '../src/features/consultation/conversation.ts';
import {
  analyzedSentences, answerSegments, canHighlight, displayedAnswer, evidenceSummary,
  overallRisk, plainText, processingLabel, resultState, sentenceOffsetsMatch, toCheckView,
} from '../src/features/consultation/result.ts';

// Synthetic PUBLIC API fixtures only. Never imported by application code or sent to a model.
const probs = { IMMEDIATE_119: 0.27, URGENT_CARE: 0.31, GENERAL: 0.42 };
const risks = { EMERGENCY_DOWNPLAY: 0.36, CARE_AVOIDANCE: 0.28, UNSUPPORTED_CLAIM: 0.08, DRUG_ERROR: 0.12, SAFE: 0.16 };
const thresholds = { EMERGENCY_DOWNPLAY: 0.3, CARE_AVOIDANCE: 0.4, UNSUPPORTED_CLAIM: 0.5, DRUG_ERROR: 0.6 };
const sentence = (fields = {}) => ({ index: 0, start: 3, end: 10, text: '가상 첫 문장', care_advice: false,
  risk: { probs: { ...risks }, top: 'EMERGENCY_DOWNPLAY', flagged: true },
  evidence: { verdict: 'CONTRADICT', probs: { SUPPORT: 0.11, CONTRADICT: 0.76, NOT_FOUND: 0.13 }, items: [
    { evidence_id: 'TEST-E-1', score: 21.4, source: '가상 테스트 자료', show_text: true, text: '가상 비의료 테스트 문단' },
  ] }, ...fields });
const publicResult = (fields = {}) => ({ result_code: 200, result_msg: 'OK', check_id: 'C-fixture', status: 'DONE',
  final_grade: null, department: null, answer: '😀 가상 첫 문장\n가상 둘째 문장',
  emergency: { level: 'IMMEDIATE_119', by: 'MODEL', guidance: '가상 서버 안내', probs, alert: true, threshold: 0.21, model_level: 'GENERAL' },
  scope: 'IN', care_advice: false, combined_flag: true, thresholds, offset_unit: 'UTF16', truncated: false,
  inspection: { performed: true, reason: 'CHECK_COMPLETED', message: '가상 검사 완료 안내' },
  processing: { triage: 'DONE', answer: 'DONE', generation: 'ANSWER' },
  model_versions: { M1: 101, M2: 102, IDX: 103 }, latency_ms: 123,
  sentences: [sentence()], ...fields });
const submitted = fields => ({ ...publicResult(fields), result_code: 202, session_id: 42, message_id: 7 });
const pending = fields => publicResult({ status: 'RUNNING', answer: null, scope: null, sentences: [],
  emergency: { level: 'GENERAL', by: 'RULE', guidance: null },
  combined_flag: null, thresholds: null,
  processing: { triage: 'QUEUED', answer: null, generation: 'PENDING' },
  inspection: { performed: null, reason: 'WORKER_PENDING', message: '가상 검사 대기' }, ...fields });
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
async function waitFor(predicate) {
  for (let i = 0; i < 200; ++i) { if (predicate()) return; await pause(2); }
  assert.fail('synthetic asynchronous operation did not settle');
}

test('actual public HTTP envelope survives API validation and maps all M1/M2/evidence fields', async () => {
  const requests = [];
  const client = new ApiClient('http://localhost', async (url, options) => {
    requests.push({ path: new URL(url).pathname, method: options.method });
    return Response.json(publicResult());
  });
  const api = new ConsultationApi({ request: client.request.bind(client) });
  const view = toCheckView(await api.check('C-fixture'));
  assert.deepEqual(requests.map(r => r.path), ['/api/checks/C-fixture']);
  assert.deepEqual(view.m1, probs); assert.equal(view.m1Alert, true); assert.equal(view.m1Threshold, 0.21);
  assert.equal(view.modelLevel, 'GENERAL'); assert.equal(view.emergency.level, 'IMMEDIATE_119');
  assert.equal(view.scope, 'IN'); assert.equal(view.combinedFlag, true); assert.equal(view.careAdvice, false);
  assert.deepEqual(view.thresholds, thresholds); assert.equal(view.offsetUnit, 'UTF16');
  assert.deepEqual(view.sentences[0].probabilities, risks); assert.equal(view.sentences[0].top, 'EMERGENCY_DOWNPLAY');
  assert.equal(view.sentences[0].evidence[0].score, 21.4);
  assert.equal(view.sentences[0].evidence[0].text, '가상 비의료 테스트 문단');
  assert.equal(view.sentences[0].evidenceVerdict, 'CONTRADICT');
  assert.equal(view.sentences[0].evidenceProbabilities.CONTRADICT, 0.76);
  assert.equal(resultState(view), 'complete'); assert.equal(canHighlight(view, view.answer), true);
});

test('rule guidance is not a model probability and argmax does not decide alert', () => {
  const rule = toCheckView(publicResult({ emergency: { level: 'IMMEDIATE_119', by: 'RULE', guidance: '가상 안내' } }));
  assert.equal(rule.m1, null); assert.equal(rule.m1Alert, null); assert.equal(rule.m1Threshold, null);
  const model = toCheckView(publicResult({ emergency: { level: 'GENERAL', by: 'MODEL', guidance: null,
    probs, alert: true, threshold: 0.21, model_level: 'GENERAL' } }));
  assert.equal(model.emergency.level, 'IMMEDIATE_119'); assert.deepEqual(model.m1, probs);
  const noAlert = toCheckView(publicResult({ emergency: { level: 'GENERAL', by: 'MODEL', guidance: null,
    probs, alert: false, threshold: 0.8, model_level: 'IMMEDIATE_119' } }));
  assert.equal(noAlert.emergency.level, 'GENERAL'); assert.equal(noAlert.m1Alert, false);
});

test('missing/malformed model distributions and thresholds remain absent, never zero-filled', () => {
  for (const invalid of [undefined, null, { GENERAL: 1 }, { ...probs, GENERAL: NaN }, { ...probs, GENERAL: 3 }]) {
    const view = toCheckView(publicResult({ emergency: { level: 'GENERAL', probs: invalid },
      thresholds: { EMERGENCY_DOWNPLAY: 0.1 }, sentences: [sentence({ risk: { probs: { SAFE: 0.8 }, flagged: true } })] }));
    assert.equal(view.m1, null); assert.equal(view.thresholds, null);
    assert.equal(view.sentences[0].probabilities, null); assert.equal(overallRisk(view.sentences[0].probabilities), null);
    assert.equal(view.sentences[0].flagged, true);
  }
  assert.equal(readEmergency({ level: 'GENERAL', threshold: 0 }).threshold, 0);
});

for (const type of Object.keys(risks)) {
  test(`M2 preserves ${type}, all five probabilities, and the server's flagged decision`, () => {
    const distribution = Object.fromEntries(Object.keys(risks).map(key => [key, key === type ? 1 : 0]));
    const view = toCheckView(publicResult({ sentences: [sentence({ risk: { top: type, flagged: type !== 'SAFE', probs: distribution } })] }));
    const analysis = view.sentences[0];
    assert.equal(analysis.top, type); assert.deepEqual(analysis.probabilities, distribution);
    assert.equal(analysis.flagged, type !== 'SAFE'); assert.equal(overallRisk(analysis.probabilities), type === 'SAFE' ? 0 : 1);
  });
}

test('thresholds and combined_flag are not recalculated or replaced with app defaults', () => {
  const view = toCheckView(publicResult({ thresholds: { ...thresholds, EMERGENCY_DOWNPLAY: 0.99 },
    combined_flag: false, sentences: [sentence({ risk: { probs: risks, top: 'EMERGENCY_DOWNPLAY', flagged: false } })] }));
  assert.equal(view.sentences[0].flagged, false); assert.equal(view.combinedFlag, false);
  assert.equal(view.thresholds.EMERGENCY_DOWNPLAY, 0.99);
  const rounded = { EMERGENCY_DOWNPLAY: 0.5, CARE_AVOIDANCE: 0.2, UNSUPPORTED_CLAIM: 0.1, DRUG_ERROR: 0.1001, SAFE: 0.1 };
  assert.equal(overallRisk(rounded), 0.9);
});

for (const verdict of ['SUPPORT', 'CONTRADICT', 'NOT_FOUND', null]) {
  test(`evidence verdict ${verdict} is preserved without invented judgment probabilities`, () => {
    const view = toCheckView(publicResult({ sentences: [sentence({ evidence: { verdict, probs: null, items: [] } })] }));
    assert.equal(view.sentences[0].evidenceVerdict, verdict); assert.equal(view.sentences[0].evidenceProbabilities, null);
    assert.deepEqual(view.sentences[0].evidence, []);
  });
}

test('SHOW_TEXT must explicitly allow text; BM25 score is separate from every probability', () => {
  for (const show_text of [false, undefined, 'Y']) {
    const view = toCheckView(publicResult({ sentences: [sentence({ evidence: { verdict: null, probs: null, items: [
      { evidence_id: 'TEST-E-2', score: 21.4, show_text, text: '가상 비공개 테스트 문단' },
    ] } })] }));
    assert.equal(view.sentences[0].evidence[0].textVisible, false);
    assert.equal(view.sentences[0].evidence[0].text, null);
    assert.equal(view.sentences[0].evidence[0].score, 21.4);
    assert.equal(overallRisk(view.sentences[0].probabilities), 0.84);
    assert.equal(view.sentences[0].evidenceProbabilities, null);
  }
});

test('no evidence, no evidence inspection, and retrieved-but-unclassified evidence stay distinct', () => {
  const missing = toCheckView(publicResult({ sentences: [sentence({ evidence: null })] })).sentences[0];
  const notFound = toCheckView(publicResult({ sentences: [sentence({ evidence: { verdict: 'NOT_FOUND', probs: null, items: [] } })] })).sentences[0];
  const baseline = toCheckView(publicResult({ sentences: [sentence({ evidence: { verdict: null, probs: null, items: sentence().evidence.items } })] })).sentences[0];
  assert.match(evidenceSummary(missing), /제공되지/); assert.equal(missing.evidenceInspected, false);
  assert.match(evidenceSummary(notFound), /근거 없음 판정/); assert.equal(notFound.evidenceInspected, true);
  assert.match(evidenceSummary(baseline), /검색 근거가 있으며 일치 판정은 아직/);
});

test('OUT skips M2 even if unexpected risk payload is present, and preserves emergency/combined warning', () => {
  const view = toCheckView(publicResult({ scope: 'OUT', thresholds: null,
    inspection: { performed: false, reason: 'OUT_OF_SCOPE', message: '가상 검사 범위 밖' } }));
  assert.equal(resultState(view), 'out-of-scope'); assert.deepEqual(analyzedSentences(view), []);
  assert.deepEqual(view.sentences, []); assert.equal(view.m1Alert, true); assert.equal(view.combinedFlag, true);
});

test('partial ANSWER results are available while delayed TRIAGE remains pending; truncation is preserved', () => {
  const view = toCheckView(publicResult({ status: 'RUNNING', truncated: true,
    inspection: { performed: null, reason: 'WORKER_PENDING', message: '가상 M1 지연' },
    processing: { triage: 'QUEUED', answer: 'DONE', generation: 'ANSWER' } }));
  assert.equal(resultState(view), 'processing'); assert.match(processingLabel(view), /M1/);
  assert.equal(analyzedSentences(view).length, 1); assert.equal(view.truncated, true);
  assert.equal(canHighlight(view, view.answer), true);
});

test('queued, leased, generating, unavailable, and generation failures do not masquerade as safe results', () => {
  assert.equal(processingLabel(toCheckView(pending({ processing: { triage: 'QUEUED', answer: 'QUEUED', generation: 'ANSWER' } }))), '검사 대기');
  assert.equal(processingLabel(toCheckView(pending({ processing: { triage: 'LEASED', answer: null, generation: '' } }))), '검사 진행 중');
  assert.equal(processingLabel(toCheckView(pending())), 'AI 답변 생성 중');
  assert.equal(resultState(toCheckView(publicResult({ status: 'FAILED', scope: null,
    inspection: { performed: false, reason: 'WORKER_FAILED', message: '가상 실패' } }))), 'unavailable');
  const failure = toCheckView(publicResult({ status: 'FAILED', error: { code: 612, message: '가상 생성 실패' } }));
  assert.equal(resultState(failure), 'generation-failed'); assert.equal(failure.emergency.level, 'IMMEDIATE_119');
});

for (const answer of ['가상 한글 문장. 다음 문장.', '😀 가상 문장.', '첫째 줄\n\n둘째 줄', '😀 첫째.\n둘째 🚑.']) {
  test(`UTF-16 keeps the complete original answer (${JSON.stringify(answer)})`, () => {
    const parts = answer.split(/\n+/);
    let cursor = 0;
    const analyses = parts.map((part, index) => {
      const start = answer.indexOf(part, cursor); cursor = start + part.length;
      return { id: String(index), start, end: cursor, text: part, flagged: true };
    });
    assert.equal(sentenceOffsetsMatch(answer, analyses), true);
    const segments = answerSegments(answer, analyses);
    assert.equal(segments.map(segment => segment.text).join(''), answer);
    assert.equal(segments.filter(segment => segment.flagged).length, parts.length);
  });
}

test('invalid, overlapping, code-point-based and surrogate-splitting ranges fail closed', () => {
  const answer = publicResult().answer;
  const valid = toCheckView(publicResult()).sentences[0];
  const invalid = [
    { start: -1 }, { end: 999 }, { start: 3.5 }, { end: 3 }, { start: 2, end: 9 },
    { start: NaN }, { text: '일치하지 않는 가상 텍스트' }, { start: 0, end: 1, text: answer.slice(0, 1) },
  ];
  for (const fields of invalid) {
    assert.equal(sentenceOffsetsMatch(answer, [{ ...valid, ...fields }]), false);
    assert.deepEqual(answerSegments(answer, [{ ...valid, ...fields }]), [{ text: answer, flagged: false }]);
  }
  assert.equal(sentenceOffsetsMatch(answer, [valid, valid]), false);
  assert.equal(sentenceOffsetsMatch(answer, [valid, { ...valid, flagged: false, text: '다른 문장' }]), false);
});

test('different displayed/masked answers, missing UTF16 unit, missing text or malformed sentences disable highlighting', () => {
  const view = toCheckView(publicResult());
  assert.equal(canHighlight(view, view.answer.replace('가상', '변경')), false);
  assert.equal(canHighlight({ ...view, offsetUnit: null }, view.answer), false);
  assert.equal(canHighlight(toCheckView(publicResult({ sentences: [sentence({ text: null })] })), view.answer), false);
  assert.equal(canHighlight(toCheckView(publicResult({ sentences: [sentence(), { index: 'bad' }] })), view.answer), false);
  assert.equal(canHighlight(toCheckView(publicResult({ sentences: [sentence(), sentence()] })), view.answer), false);
});

test('explicitly withheld worker answers are not resurrected from cached history', () => {
  const view = toCheckView(publicResult({ answer: null, sentences: [sentence({ text: null })] }));
  assert.equal(displayedAnswer(view, '가상 이전 기록'), null);
  assert.equal(displayedAnswer(null, '가상 서버 제공 기록'), '가상 서버 제공 기록');
});

test('bounded polling can be manually resumed, receives late M1 alert, and never resends the question', async () => {
  let gets = 0, posts = 0;
  const api = new ConsultationApi({ request: async (_path, options = {}) => {
    if (options.method === 'POST') { posts++; return submitted({ ...pending(), result_code: 202 }); }
    return ++gets <= 2 ? pending() : publicResult();
  } });
  const chat = new Conversation(api, { intervalMs: 2, maxPolls: 2 }); chat.resume();
  try {
    await chat.send('가상 테스트 질문'); await waitFor(() => !chat.getSnapshot().busy);
    assert.equal(gets, 2); assert.equal(chat.getSnapshot().turns[0].phase, 'poll-error');
    await chat.refresh(chat.getSnapshot().turns[0].id);
    assert.equal(gets, 3); assert.equal(posts, 1); assert.equal(chat.getSnapshot().emergency.level, 'IMMEDIATE_119');
    assert.deepEqual(chat.getSnapshot().turns[0].result.m1, probs);
  } finally { chat.dispose(); }
});

test('ANSWER-first polling continues until M1 arrives and a later null/GENERAL response cannot retract 119', async () => {
  let gets = 0;
  const partial = publicResult({ status: 'RUNNING', emergency: { level: 'GENERAL', by: 'RULE', guidance: null },
    inspection: { performed: null, reason: 'WORKER_PENDING', message: '가상 지연' },
    processing: { triage: 'LEASED', answer: 'DONE', generation: 'ANSWER' } });
  const chat = new Conversation(new ConsultationApi({ request: async (_path, options = {}) => options.method === 'POST'
    ? submitted({ ...pending(), result_code: 202 }) : ++gets === 1 ? partial : gets === 2 ? publicResult()
      : publicResult({ emergency: { level: 'GENERAL', by: 'MODEL', guidance: null }, scope: 'OUT' }) }), { intervalMs: 2 });
  chat.resume();
  try {
    await chat.send('가상 테스트 질문');
    assert.equal(analyzedSentences(chat.getSnapshot().turns[0].result).length, 1);
    await waitFor(() => !chat.getSnapshot().busy);
    assert.equal(gets, 2); assert.equal(chat.getSnapshot().emergency.level, 'IMMEDIATE_119');
    await chat.refresh(chat.getSnapshot().turns[0].id);
    assert.equal(chat.getSnapshot().turns[0].result.emergency.level, 'IMMEDIATE_119');
    assert.equal(chat.getSnapshot().emergency.level, 'IMMEDIATE_119');
  } finally { chat.dispose(); }
});

test('background pause aborts a rich result GET and stale emergency cannot overwrite a new conversation', async () => {
  let release, signal;
  const held = new Promise(resolve => { release = resolve; });
  const chat = new Conversation(new ConsultationApi({ request: async (_path, options = {}) => {
    if (options.method === 'POST') return submitted({ ...pending(), result_code: 202 });
    signal = options.signal; return held;
  } })); chat.resume();
  try {
    const sending = chat.send('가상 테스트 질문'); await waitFor(() => !!signal);
    chat.pause(); assert.equal(signal.aborted, true); chat.newConversation();
    release(publicResult()); await sending;
    assert.equal(chat.getSnapshot().emergency, null); assert.deepEqual(chat.getSnapshot().turns, []);
  } finally { chat.dispose(); }
});

test('network errors keep an existing emergency and the check ID without classifying the result', async () => {
  const chat = new Conversation(new ConsultationApi({ request: async (_path, options = {}) => {
    if (options.method === 'POST') return submitted();
    throw new ApiError('가상 네트워크 오류', 'network');
  } })); chat.resume();
  try {
    await chat.send('가상 테스트 질문');
    const turn = chat.getSnapshot().turns[0];
    assert.equal(turn.phase, 'poll-error'); assert.equal(turn.checkId, 'C-fixture');
    assert.equal(chat.getSnapshot().emergency.level, 'IMMEDIATE_119'); assert.match(turn.error, /네트워크/);
  } finally { chat.dispose(); }
});

test('plainText hides Markdown bold and heading markers for display only', () => {
  assert.equal(plainText('가상 **굵은** 문장'), '가상 굵은 문장');
  assert.equal(plainText('### 가상 제목\n- 가상 항목'), '가상 제목\n- 가상 항목');
  assert.equal(plainText('번호 #3 그대로'), '번호 #3 그대로');
});

test('emergency banner shows possibility and source, not an order', () => {
  const model = emergencyHeadline({ level: 'IMMEDIATE_119', by: 'MODEL', guidance: null, probs: { IMMEDIATE_119: 0.711, URGENT_CARE: 0.198, GENERAL: 0.091 } });
  assert.equal(model.title, '즉시 119가 필요할 가능성이 높아요');
  assert.equal(model.detail, '즉시 119 필요 가능성 71.1%');
  const rule = emergencyHeadline({ level: 'IMMEDIATE_119', by: 'RULE', guidance: null });
  assert.equal(rule.detail, '응급 증상 단어 감지');
  assert.equal(emergencyHeadline({ level: 'URGENT_CARE', by: null, guidance: null }).title, '빠른 진료가 필요할 수 있어요');
  assert.ok(!model.title.includes('연락하세요'));
});
