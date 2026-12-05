#!/usr/bin/env python3
"""User reports via real JWT/HTTP in an isolated MariaDB schema; synthetic results only."""
import concurrent.futures
import shutil
import subprocess
from datetime import datetime
from zoneinfo import ZoneInfo
import worker_integration as w


def send(token, cid, kind='EMERGENCY_MISS', index=None, content=None, status=201, code=201):
    body = dict(check_id=cid, type=kind)
    if index is not None: body['sentence_index'] = index
    if content is not None: body['content'] = content
    return w.expect(w.request('POST', '/api/reports', body, token), status, code)


def targets(token, cid):
    return w.expect(w.request('GET', '/api/checks/' + cid + '/report-targets', access=token))


def detail(token, rid):
    return w.expect(w.request('GET', '/api/users/me/reports/' + rid, access=token))['report']


def paste(token):
    return w.expect(w.request('POST', '/api/paste-checks', dict(question='가상 검증 질문', answer='Synthetic answer. 😀'), token), 202, 202)


def completed(token, source='CHAT', scope='IN'):
    accepted = w.ask(token) if source == 'CHAT' else paste(token)
    cid = accepted['check_id']
    if source == 'CHAT': w.wait_answer(cid)
    c, task = w.take('report-triage', 'TRIAGE'); c.post_result(task['task_id'], w.triage('report-triage', False))
    c, task = w.take('report-answer', 'ANSWER'); c.post_result(task['task_id'], w.answer('report-answer', task, scope))
    w.check(w.view(token, cid)['status'] == 'DONE', 'synthetic ' + source + '/' + scope + ' check completed')
    return accepted


def disabled():
    w.run_server(False, enabled=False, forbid_llm=True)
    owner, token = w.account(); other, other_token = w.account(); private, private_token = w.account(False)
    p = paste(token); cid = p['check_id']
    for method, path, body in [('POST', '/api/reports', dict(check_id=cid, type='EMERGENCY_MISS')),
                              ('GET', '/api/users/me/reports', None), ('GET', '/api/users/me/reports/R-1', None),
                              ('GET', '/api/checks/' + cid + '/report-targets', None)]:
        w.expect(w.request(method, path, body), 401, 607)
    w.check(True, 'all four report routes require JWT')
    options = targets(token, cid)
    w.check(options['targets'] == [dict(sentence_index=None, label='답변 전체 · 응급 안내', types=['EMERGENCY_MISS'], evidence_ids=[])],
            'unchecked worker-disabled check allows only whole-check emergency-guidance feedback')
    original = w.sql('SELECT STATUS,RULE_HIT,EMERGENCY_LEVEL,FINAL_GRADE FROM CHECK_REQUEST WHERE CHECK_ID=' + w.quote(cid))
    rid = send(token, cid, content='제 이름은 김가온입니다. test@example.invalid 010-0000-0000')['report_id']
    value = detail(token, rid)
    w.check(value['status'] == 'PENDING' and value['review'] is None and value['source_type'] == 'PASTE', 'report creation is pending without fabricated review')
    w.check(not any(x in value['content'] for x in ['김가온', 'test@example.invalid', '010-0000-0000']), 'synthetic report explanation masked before storage and response')
    w.check(w.sql('SELECT STATUS,RULE_HIT,EMERGENCY_LEVEL,FINAL_GRADE FROM CHECK_REQUEST WHERE CHECK_ID=' + w.quote(cid)) == original,
            'report does not modify check result or emergency guidance')
    w.check(w.sql('SELECT COUNT(*) FROM REPORT_REVIEW') == '0', 'no automatic admin review/dataset entry')
    send(token, cid, content='Different synthetic reason', status=409, code=618)
    w.check(w.sql('SELECT COUNT(*) FROM REPORT WHERE CHECK_ID=' + w.quote(cid)) == '1', 'duplicate whole-check type rejected with 618')
    for path in ['/api/checks/' + cid + '/report-targets', '/api/users/me/reports/' + rid]:
        w.expect(w.request('GET', path, access=other_token), 403, 609)
    send(other_token, cid, status=403, code=609)
    send(token, 'C-no-such-check', status=404, code=610)
    w.expect(w.request('GET', '/api/users/me/reports/R-999999999', access=token), 404, 610)
    for raw in ['1', 'R-0', 'R-9223372036854775808']:
        w.expect(w.request('GET', '/api/users/me/reports/' + raw, access=token), 400, 601)
    invalid = [dict(check_id=cid, type='OTHER'), dict(check_id=1, type='EMERGENCY_MISS'),
               dict(check_id=cid, type='EMERGENCY_MISS', sentence_index=-1), dict(check_id=cid, type='EMERGENCY_MISS', sentence_index=.5),
               dict(check_id=cid, type='EMERGENCY_MISS', content=123), dict(check_id=cid, type='EMERGENCY_MISS', content='가' * 501),
               dict(check_id=cid, type='EMERGENCY_MISS', user_id=owner), dict(check_id=cid, type='EMERGENCY_MISS', status='ACCEPTED'),
               dict(check_id=cid, type='EVIDENCE_ERROR', evidence_id='E-9000001')]
    for body in invalid: w.expect(w.request('POST', '/api/reports', body, token), 400, 601)
    for kind in ['FALSE_ALARM', 'MISSED_RISK', 'EVIDENCE_ERROR']: send(token, cid, kind, status=400, code=601)
    send(token, cid, index=12, status=400, code=601)
    w.check(True, 'wrong type/shape/length/owner/status/evidence selector and nonexistent sentence rejected')
    for suffix in ['?page=-1', '?size=0', '?size=101']:
        w.expect(w.request('GET', '/api/users/me/reports' + suffix, access=token), 400, 601)
    page = w.expect(w.request('GET', '/api/users/me/reports', access=token))
    w.check(page['total'] == 1 and page['page'] == 0 and page['size'] == 20 and page['reports'][0]['report_id'] == rid, 'own report pagination and total')
    w.check(w.expect(w.request('GET', '/api/users/me/reports', access=other_token))['total'] == 0, 'other user report list remains empty')
    for method, path in [('DELETE', '/api/reports/' + rid), ('PUT', '/api/reports/' + rid)]:
        w.expect(w.request(method, path, {}, token), 403, 609)
    w.check(True, 'unspecified report cancellation/modification/deletion endpoints stay blocked')

    private_check = paste(private_token)['check_id']
    w.check(targets(private_token, private_check)['content_allowed'] is False, 'non-saving target explicitly disables report explanation')
    send(private_token, private_check, content='Synthetic reason', status=400, code=601)
    private_report = send(private_token, private_check)['report_id']
    w.check(detail(private_token, private_report)['content'] is None and w.sql('SELECT QUESTION_MASKED IS NULL,ANSWER_MASKED IS NULL FROM CHECK_REQUEST WHERE CHECK_ID=' + w.quote(private_check)) == '1\t1',
            'non-saving report is metadata-only; original question/answer never copied')
    w.check(w.sql('SELECT COUNT(*) FROM CONSULT_SESSION WHERE USER_ID=' + str(private)) == '0', 'report creates no private consultation history')
    w.expect(w.request('PUT', '/api/users/me', dict(save_history=False), token))
    w.check(detail(token, rid)['content'] is not None, 'switching off future saving preserves prior consented report explanation')
    w.expect(w.request('DELETE', '/api/paste-checks/' + cid, access=token))
    deleted = detail(token, rid)
    w.check(deleted['target_deleted'] and deleted['content'] is None and deleted['session_title'] == '삭제된 검사 기록', 'paste deletion preserves report status but scrubs reason and check text')
    send(token, cid, status=403, code=609)
    w.expect(w.request('DELETE', '/api/users/me', dict(password=w.PASSWORD), private_token))
    private_id = private_report[2:]
    w.check(w.sql('SELECT USER_ID IS NULL,CONTENT IS NULL FROM REPORT WHERE REPORT_ID=' + private_id) == '1\t1', 'withdrawal anonymizes metadata-only reporter')
    legacy_owner, legacy_token = w.account(False)
    legacy = w.ask(legacy_token)['check_id']
    w.check(w.sql('SELECT MESSAGE_ID IS NULL,RULE_HIT IS NULL FROM CHECK_REQUEST WHERE CHECK_ID=' + w.quote(legacy)) == '1\t1', 'legacy non-saving chat has no session or worker metadata')
    w.expect(w.request('PUT', '/api/users/me', dict(save_history=True), legacy_token))
    legacy_report = send(legacy_token, legacy, content='Synthetic later-consented reason')['report_id']
    w.expect(w.request('DELETE', '/api/consultations?confirm=true', access=legacy_token))
    w.check(detail(legacy_token, legacy_report)['target_deleted'] and w.sql('SELECT CONTENT IS NULL FROM REPORT WHERE REPORT_ID=' + legacy_report[2:]) == '1',
            'delete-all scrubs later-consented report on legacy sessionless chat')
    w.check(subprocess.run(['docker', 'exec', w.CONTAINER, 'test', '!', '-e', '/tmp/guardrail-llm-called'], capture_output=True).returncode == 0,
            'disabled report operations never call instrumented LLM client')


def enabled():
    w.run_server(True)
    owner, token = w.account(); w.fixtures(owner)
    admin_id, _ = w.account()
    w.sql("UPDATE USERS SET ROLE='ADMIN' WHERE USER_ID=" + str(admin_id))
    login = w.sql('SELECT LOGIN_ID FROM USERS WHERE USER_ID=' + str(admin_id))
    admin = w.expect(w.request('POST', '/api/auth/tokens', dict(login_id=login, password=w.PASSWORD)))['access_token']
    w.expect(w.request('GET', '/api/admin/reports', access=admin), 403, 609)
    send(admin, 'C-no-such-check', status=403, code=609)
    w.check(True, 'admin review API remains unimplemented/blocked; public reporter role is USER only')
    chat = completed(token); cid = chat['check_id']
    options = targets(token, cid)
    w.check(len(options['targets']) == 2 and options['targets'][1]['evidence_ids'] == ['E-9000001', 'E-9000002'], 'actual sentence and evidence identifiers read from check rows')
    before = w.sql('CHECKSUM TABLE CHECK_SENTENCE,CHECK_EVIDENCE,CHECK_REQUEST EXTENDED;')
    reports = {}
    for index in [None, 0]:
        for kind in ['FALSE_ALARM', 'MISSED_RISK', 'EVIDENCE_ERROR', 'EMERGENCY_MISS']:
            reports[index, kind] = send(token, cid, kind, index, 'Synthetic explanation')['report_id']
    w.check(w.sql('CHECKSUM TABLE CHECK_SENTENCE,CHECK_EVIDENCE,CHECK_REQUEST EXTENDED;') == before, 'all report types leave original model probabilities/evidence/results unchanged')
    send(token, cid, 'FALSE_ALARM', 20, status=400, code=601)
    w.check(detail(token, reports[0, 'EVIDENCE_ERROR'])['target_model'] == 'M2' and detail(token, reports[0, 'EVIDENCE_ERROR'])['original_label'] == 'CONTRADICT', 'evidence classification snapshot maps to integrated M2, not legacy M3')
    w.check(detail(token, reports[None, 'FALSE_ALARM'])['target_model'] is None and detail(token, reports[None, 'EMERGENCY_MISS'])['target_model'] == 'M1', 'whole mixed-model complaint does not invent a target model or label')

    parallel_check = completed(token, 'PASTE')['check_id']
    body = dict(check_id=parallel_check, type='FALSE_ALARM', sentence_index=0)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: w.request('POST', '/api/reports', body, token), range(4)))
    w.check(sum(s == 201 for s, _ in results) == 1 and sum(s == 409 and b.get('result_code') == 618 for s, b in results) == 3,
            'account/check locks prevent duplicate concurrent reports without schema changes')
    paste_report = send(token, parallel_check, 'EVIDENCE_ERROR', 0)['report_id']
    w.check(detail(token, paste_report)['source_type'] == 'PASTE', 'paste and consultation share user reporting contract')
    out = completed(token, 'PASTE', 'OUT')['check_id']
    w.check(all(t['sentence_index'] is None for t in targets(token, out)['targets']), 'OUT has no fabricated M2/evidence report target')
    send(token, out, 'EVIDENCE_ERROR', 0, status=400, code=601)

    # Simulate the future administrator transaction ONLY in the disposable DB.
    rid = reports[0, 'EVIDENCE_ERROR']; number = rid[2:]
    at = datetime.now(ZoneInfo('Asia/Seoul')).strftime('%Y-%m-%d %H:%M:%S')
    w.sql("INSERT INTO REPORT_REVIEW(REPORT_ID,DECISION,FINAL_LABEL,MEMO,REVIEWED_BY,REVIEWED_AT) VALUES(" + number + ",'ACCEPT','DRUG_ERROR','Synthetic admin-only memo'," + str(admin_id) + ',' + w.quote(at) + "); UPDATE REPORT SET STATUS='ACCEPTED' WHERE REPORT_ID=" + number)
    accepted = detail(token, rid)
    w.check(accepted['status'] == 'ACCEPTED' and accepted['review']['decision'] == 'ACCEPT' and
            not any(k in accepted['review'] for k in ['memo', 'final_label', 'reviewed_by', 'merged_dataset_id']), 'user sees actual review status/date without admin notes or training labels')
    pending = w.expect(w.request('GET', '/api/admin/dashboard', access=admin))['reports_pending']
    w.check(pending == int(w.sql('SELECT COUNT(*) FROM REPORT p LEFT JOIN REPORT_REVIEW v ON v.REPORT_ID=p.REPORT_ID WHERE v.REPORT_ID IS NULL')), 'MLOps dashboard pending report count stays compatible')
    w.check(w.sql('SELECT COUNT(*) FROM DATASET_VERSION') == '0' and w.sql('SELECT COUNT(*) FROM TRAINING_JOB') == '0', 'report/review viewing never creates datasets or training jobs')

    w.expect(w.request('DELETE', '/api/consultations/' + str(chat['session_id']), access=token))
    after = detail(token, rid)
    w.check(after['target_deleted'] and after['content'] is None and after['status'] == 'ACCEPTED' and after['review']['decision'] == 'ACCEPT', 'chat deletion keeps report/review FK and status while removing private content')
    w.check(w.sql('SELECT MEMO IS NULL FROM REPORT_REVIEW WHERE REPORT_ID=' + number) == '1', 'chat deletion also scrubs admin free text')
    w.expect(w.request('DELETE', '/api/paste-checks/' + parallel_check, access=token))
    w.check(detail(token, paste_report)['target_deleted'], 'paste deletion leaves report/review foreign keys valid')

    unsaved, unsaved_token = w.account(False)
    private = completed(unsaved_token, 'PASTE')['check_id']
    private_report = send(unsaved_token, private, 'MISSED_RISK', 0)['report_id']
    w.check(w.sql('SELECT QUESTION_MASKED IS NULL,ANSWER_MASKED IS NULL FROM CHECK_REQUEST WHERE CHECK_ID=' + w.quote(private)) == '1\t1'
            and detail(unsaved_token, private_report)['content'] is None, 'non-saving completed sentence report does not persist transient text')
    w.expect(w.request('DELETE', '/api/users/me', dict(password=w.PASSWORD), unsaved_token))
    w.check(w.sql('SELECT USER_ID IS NULL FROM REPORT WHERE REPORT_ID=' + private_report[2:]) == '1', 'non-saving withdrawal removes reporter link')
    changed_owner, changed_token = w.account(False)
    changed = completed(changed_token, 'CHAT')['check_id']
    w.expect(w.request('PUT', '/api/users/me', dict(save_history=True), changed_token))
    changed_report = send(changed_token, changed, 'EVIDENCE_ERROR', 0, 'Synthetic later-consented reason')['report_id']
    changed_id = changed_report[2:]
    w.sql("INSERT INTO REPORT_REVIEW(REPORT_ID,DECISION,MEMO,REVIEWED_BY,REVIEWED_AT) VALUES(" + changed_id + ",'REJECT','Synthetic admin memo'," + str(admin_id) + ',' + w.quote(at) + "); UPDATE REPORT SET STATUS='REJECTED' WHERE REPORT_ID=" + changed_id)
    w.expect(w.request('DELETE', '/api/consultations?confirm=true', access=changed_token))
    w.check(detail(changed_token, changed_report)['target_deleted'] and w.sql('SELECT CONTENT IS NULL FROM REPORT WHERE REPORT_ID=' + changed_id) == '1'
            and w.sql('SELECT MEMO IS NULL FROM REPORT_REVIEW WHERE REPORT_ID=' + changed_id) == '1',
            'delete-all scrubs report and review text on later-consented worker sessionless chat')
    w.expect(w.request('DELETE', '/api/users/me', dict(password=w.PASSWORD), token))
    w.check(w.sql('SELECT COUNT(*) FROM REPORT WHERE USER_ID=' + str(owner)) == '0'
            and w.sql('SELECT CONTENT IS NULL FROM REPORT WHERE REPORT_ID=' + number) == '1', 'withdrawal anonymizes saved and already-deleted target reports')
    w.expect(w.request('GET', '/api/users/me/reports', access=token), 403, 617)
    w.check(w.sql('SELECT COUNT(*) FROM REPORT_REVIEW') == '2', 'only explicitly simulated administrator reviews exist')


if __name__ == '__main__':
    before = w.production_fingerprint()
    try:
        w.check(w.sql('SELECT COUNT(*) FROM information_schema.SCHEMATA WHERE SCHEMA_NAME=' + w.quote(w.DATABASE), 'guardrail') == '0', 'isolated report DB name unused')
        w.sql('CREATE DATABASE `' + w.DATABASE + '` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;', 'guardrail'); w.database_created = True
        w.sql('CREATE USER ' + w.quote(w.DBUSER) + "@'%' IDENTIFIED BY " + w.quote(w.SECRET) + ';', 'guardrail'); w.user_created = True
        w.sql('GRANT ALL PRIVILEGES ON `' + w.DATABASE + '`.* TO ' + w.quote(w.DBUSER) + "@'%';", 'guardrail')
        w.sql((w.ROOT / 'backend/src/main/resources/schema.sql').read_text().replace('USE `guardrail`;', 'USE `' + w.DATABASE + '`;'))
        disabled(); enabled()
        w.check(w.sql('SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE()') == '249'
                and w.sql('SELECT COUNT(*) FROM information_schema.REFERENTIAL_CONSTRAINTS WHERE CONSTRAINT_SCHEMA=DATABASE()') == '40', 'schema unchanged: 249 columns / 40 FKs')
        print('SUCCESS: ' + str(w.ASSERTIONS) + ' report integration checks; no real models or OpenAI.', flush=True)
    finally:
        if w.container_created: subprocess.run(['docker', 'rm', '--force', w.CONTAINER], stdout=subprocess.DEVNULL, check=True)
        if w.database_created: w.sql('DROP DATABASE `' + w.DATABASE + '`;', 'guardrail')
        if w.user_created: w.sql('DROP USER ' + w.quote(w.DBUSER) + "@'%';", 'guardrail')
        shutil.rmtree(w.TEMP)
        w.check(w.production_fingerprint() == before, 'development checksums unchanged; report test resources removed')
