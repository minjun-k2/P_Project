import test from 'node:test';
import assert from 'node:assert/strict';
import { ApiClient, ApiError } from '../src/api/client.ts';
import { ReportsApi, reportInputError, reportStatusLabels } from '../src/api/reports.ts';
import { ReportComposer, ReportsStore } from '../src/features/reports/report-store.ts';

const options = (patch = {}) => ({ result_code: 200, result_msg: 'OK', check_id: 'C-report-fixture', source_type: 'CHAT',
  session_title: '가상 상담', content_allowed: true, targets: [
    { sentence_index: null, label: '답변 전체', types: ['FALSE_ALARM', 'MISSED_RISK', 'EVIDENCE_ERROR', 'EMERGENCY_MISS'], evidence_ids: ['E-9000001'] },
    { sentence_index: 0, label: '문장 1', types: ['FALSE_ALARM', 'MISSED_RISK', 'EVIDENCE_ERROR', 'EMERGENCY_MISS'], evidence_ids: ['E-9000001'] },
  ], ...patch });
const row = (patch = {}) => ({ report_id: 'R-12', check_id: 'C-report-fixture', sentence_index: 0, type: 'EVIDENCE_ERROR',
  content: '가상 신고 설명', status: 'PENDING', session_title: '가상 상담', source_type: 'CHAT', target_deleted: false,
  target_model: 'M2', original_label: 'CONTRADICT', created_at: '2026-12-04T12:00:00+09:00', review: null, ...patch });
const page = (rows = [row()], patch = {}) => ({ result_code: 200, result_msg: 'OK', reports: rows, page: 0, size: 20, total: rows.length, ...patch });
function fixture(handler) {
  const calls = [];
  const api = new ReportsApi({ async request(path, request = {}) { calls.push({ path, ...request }); return handler(path, request); } });
  return { api, calls, flow: new ReportComposer(api), history: new ReportsStore(api) };
}
const deferred = () => { let resolve; const promise = new Promise(r => { resolve = r; }); return { resolve, promise }; };

test('report input enforces server target/type choices, code-point length and non-saving policy', () => {
  assert.equal(reportInputError({ check_id: 'C-report-fixture', type: 'EMERGENCY_MISS' }, options()), null);
  assert.ok(reportInputError({ check_id: 'C-other', type: 'EMERGENCY_MISS' }, options()));
  assert.equal(reportInputError({ check_id: 'C-report-fixture', type: 'EVIDENCE_ERROR' }, options()), null);
  assert.ok(reportInputError({ check_id: 'C-report-fixture', type: 'EMERGENCY_MISS', sentence_index: 9 }, options()));
  assert.equal(reportInputError({ check_id: 'C-report-fixture', type: 'FALSE_ALARM', content: '😀'.repeat(500) }, options()), null);
  assert.ok(reportInputError({ check_id: 'C-report-fixture', type: 'FALSE_ALARM', content: '😀'.repeat(501) }, options()));
  assert.ok(reportInputError({ check_id: 'C-report-fixture', type: 'FALSE_ALARM', content: '가상 설명' }, options({ content_allowed: false })));
});

test('targets read real check child endpoint and expose only validated sentence/evidence metadata', async () => {
  const f = fixture(() => options());
  assert.deepEqual(await f.api.targets('C-report-fixture'), options());
  assert.equal(f.calls[0].path, '/api/checks/C-report-fixture/report-targets');
  for (const bad of [options({ check_id: 'C-other' }), options({ content_allowed: 'Y' }),
    options({ targets: [...options().targets, options().targets[0]] }), options({ targets: [{ ...options().targets[0], types: ['OTHER'] }] })]) {
    await assert.rejects(new ReportsApi({ request: async () => bad }).targets('C-report-fixture'), e => e.kind === 'protocol');
  }
});

test('submission sends exact public fields; never copies model output, owner, status or admin fields', async () => {
  const f = fixture(() => ({ result_code: 201, result_msg: '접수', report_id: 'R-12' }));
  assert.equal(await f.api.create({ check_id: 'C-report-fixture', sentence_index: 0, type: 'EVIDENCE_ERROR', content: '가상 설명',
    answer: 'Do not send', question: 'Do not send', user_id: 5, status: 'ACCEPTED' }, options()), 'R-12');
  assert.deepEqual(f.calls[0], { path: '/api/reports', method: 'POST', body: { check_id: 'C-report-fixture', type: 'EVIDENCE_ERROR', sentence_index: 0, content: '가상 설명' } });
});

test('metadata-only reporting omits NULL sentence and blank content and blocks non-saving free text', async () => {
  const f = fixture(() => ({ result_code: 201, result_msg: '접수', report_id: 'R-13' }));
  await f.api.create({ check_id: 'C-report-fixture', type: 'EMERGENCY_MISS' }, options({ content_allowed: false }));
  assert.deepEqual(f.calls[0].body, { check_id: 'C-report-fixture', type: 'EMERGENCY_MISS' });
  await assert.rejects(f.api.create({ check_id: 'C-report-fixture', type: 'EMERGENCY_MISS', content: '가상 설명' }, options({ content_allowed: false })));
  assert.equal(f.calls.length, 1);
});

test('composer submits once, clears explanation after success and never invents accepted review', async () => {
  const held = deferred();
  const f = fixture((_path, request) => request.method === 'POST' ? held.promise : options());
  await f.flow.open('C-report-fixture'); f.flow.select(0); f.flow.choose('EVIDENCE_ERROR'); f.flow.edit('가상 설명');
  const first = f.flow.submit(); assert.equal(await f.flow.submit(), false);
  held.resolve({ result_code: 201, result_msg: '접수', report_id: 'R-12' });
  assert.equal(await first, true); assert.equal(f.flow.getSnapshot().reportId, 'R-12');
  assert.equal(f.flow.getSnapshot().content, ''); assert.equal(await f.flow.submit(), false);
  assert.equal(f.calls.filter(c => c.method === 'POST').length, 1);
  assert.equal('review' in f.flow.getSnapshot(), false);
});

test('composer cannot choose unavailable report types or persist non-saving explanation', async () => {
  const f = fixture(() => options({ content_allowed: false, targets: [{ ...options().targets[0], types: ['EMERGENCY_MISS'] }] }));
  await f.flow.open('C-report-fixture'); f.flow.choose('FALSE_ALARM'); f.flow.select(9); f.flow.edit('Do not retain');
  assert.equal(f.flow.getSnapshot().type, 'EMERGENCY_MISS'); assert.equal(f.flow.getSnapshot().index, null);
  assert.equal(f.flow.getSnapshot().content, '');
});

test('network-uncertain POST is not retried and directs users to real report history', async () => {
  const f = fixture((_path, request) => { if (request.method === 'POST') throw new ApiError('network', 'network'); return options(); });
  await f.flow.open('C-report-fixture'); assert.equal(await f.flow.submit(), false);
  assert.equal(f.flow.getSnapshot().uncertain, true); assert.match(f.flow.getSnapshot().error, /내 신고 내역/);
  assert.equal(await f.flow.submit(), false); assert.equal(f.calls.filter(c => c.method === 'POST').length, 1);
});

test('duplicate 618 stops submission and offers report history without a fake success ID', async () => {
  const f = fixture((_path, request) => { if (request.method === 'POST') throw new ApiError('duplicate', 'server', 409, 618); return options(); });
  await f.flow.open('C-report-fixture'); await f.flow.submit();
  assert.equal(f.flow.getSnapshot().duplicate, true); assert.equal(f.flow.getSnapshot().reportId, null);
  assert.equal(await f.flow.submit(), false);
});

test('public API client preserves the real 618 error and rejects invented submission success', async () => {
  const api = new ApiClient('http://127.0.0.1', async () => new Response(JSON.stringify({ result_code: 618, result_msg: '같은 문장에 같은 유형으로 이미 신고함' }), { status: 409 }));
  await assert.rejects(api.request('/api/reports'), e => e.code === 618 && e.message.includes('같은 문장'));
  await assert.rejects(new ReportsApi({ request: async () => ({ result_code: 200, result_msg: 'OK', report_id: 'R-1' }) })
    .create({ check_id: 'C-report-fixture', type: 'FALSE_ALARM' }, options()), e => e.kind === 'protocol');
});

test('closing composer aborts metadata reads, discards private draft and ignores stale responses', async () => {
  const held = deferred(); const f = fixture(() => held.promise);
  const open = f.flow.open('C-report-fixture'); f.flow.close();
  assert.equal(f.calls[0].signal.aborted, true);
  held.resolve(options()); await open;
  assert.equal(f.flow.getSnapshot().options, null); assert.equal(f.flow.getSnapshot().content, '');
});

test('report list/detail use own routes and actual PENDING/ACCEPTED/REJECTED status', async () => {
  const f = fixture(path => path.includes('R-12') ? { result_code: 200, result_msg: 'OK', report: row({ status: 'ACCEPTED', review: { decision: 'ACCEPT', reviewed_at: '2026-12-04T13:00:00+09:00', memo: 'Do not expose' } }) } : page());
  assert.equal((await f.api.list()).reports[0].status, 'PENDING');
  const r = await f.api.detail('R-12'); assert.equal(r.status, 'ACCEPTED'); assert.equal('memo' in r.review, false);
  assert.equal(f.calls[0].path, '/api/users/me/reports?page=0&size=20'); assert.equal(f.calls[1].path, '/api/users/me/reports/R-12');
  assert.equal(reportStatusLabels.REJECTED, '처리 완료 · 기각');
});

test('unknown statuses, malformed IDs and absent review are not fabricated into processed reports', async () => {
  for (const bad of [row({ status: 'REFLECTED' }), row({ report_id: 12 }), row({ review: undefined })]) {
    await assert.rejects(new ReportsApi({ request: async () => page([bad]) }).list(), e => e.kind === 'protocol');
  }
  const f = fixture(() => page()); await assert.rejects(f.api.detail('../admin')); assert.equal(f.calls.length, 0);
});

test('deleted target explanation stays hidden even if stale server data includes a reason', async () => {
  const f = fixture(() => ({ result_code: 200, result_msg: 'OK', report: row({ target_deleted: true, content: 'Do not display', status: 'REJECTED' }) }));
  const r = await f.api.detail('R-12'); assert.equal(r.content, null); assert.equal(r.status, 'REJECTED');
});

test('history pagination deduplicates rows and refreshes actual detail state', async () => {
  const f = fixture(path => path.includes('R-12') ? { result_code: 200, result_msg: 'OK', report: row({ status: 'REJECTED' }) }
    : path.includes('page=1') ? page([row(), row({ report_id: 'R-13' })], { page: 1, total: 2 }) : page([row()], { total: 2 }));
  await f.history.load(); await f.history.load(1);
  assert.equal(f.history.getSnapshot().rows.length, 2); await f.history.detail('R-12');
  assert.equal(f.history.getSnapshot().selected.status, 'REJECTED'); f.history.back(); assert.equal(f.history.getSnapshot().selected, null);
});

test('history close aborts in-flight reads and never replaces errors with empty fake success', async () => {
  const held = deferred(); const f = fixture(() => held.promise);
  const loading = f.history.load(); f.history.close(); assert.equal(f.calls[0].signal.aborted, true);
  held.resolve(page()); await loading; assert.equal(f.history.getSnapshot().rows.length, 0); assert.equal(f.history.getSnapshot().page, -1);
  const failed = fixture(() => { throw new ApiError('가상 오류', 'network'); });
  await failed.history.load(); assert.equal(failed.history.getSnapshot().page, -1); assert.equal(failed.history.getSnapshot().error, '가상 오류');
});
