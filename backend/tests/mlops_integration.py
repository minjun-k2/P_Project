#!/usr/bin/env python3
"""Merged MLOps/worker compatibility over real HTTP, in a disposable DB only.

No model loading, external LLM, admin UI or development data mutations.
Uses the team's unchanged ApiClient/heartbeat/reload helpers.
"""
import copy
import importlib
import re
import shutil
import subprocess
import requests
import worker_integration as w

client_module = importlib.import_module('worker.client')
TRAINER = w.SECRET + '-trainer'


def trainer(method, path, body=None, status=200, code=200):
    return w.expect(w.request(method, '/internal/mlops' + path, body,
                             headers={'X-Internal-Key': TRAINER}), status, code)


def admin(method, path, access, body=None, status=200, code=200):
    return w.expect(w.request(method, '/api/admin' + path, body, access), status, code)


def register(model, job=None):
    body = dict(model_name=model, artifact_path='isolated/' + model.lower(),
                artifact_sha256='0' * 64, metrics=metrics(model), promo_version=1)
    if job is not None:
        body['job_id'] = job
    return trainer('POST', '/model-versions', body)['version']['version_id']


def metrics(model):
    return {'M1': dict(emergency_recall=.9, macro_f1=.9, latency_ms=10),
            'M2': dict(downplay_recall=.9, avoidance_recall=.9, risk_f1=.9, latency_ms=10),
            'IDX': dict(no_evidence_rate=.1, latency_ms=10)}[model]


def upload(version, operator, eid='E-9900001', text='Synthetic evidence; not medical.'):
    body = dict(operator=operator, data_version='test', items=[dict(evidence_id=eid,
                source_type='기타', source='Synthetic source', text=text,
                disease=None, show_text=True)])
    return body, trainer('POST', f'/model-versions/{version}/evidence', body)


def verify_schema():
    names = w.sql('SHOW TABLES').splitlines()
    normalize = lambda s: re.sub(r' AUTO_INCREMENT=\d+', '', s)
    w.check(len(names) == 24 and all(normalize(w.sql('SHOW CREATE TABLE `' + t + '`')) ==
            normalize(w.sql('SHOW CREATE TABLE `' + t + '`', 'guardrail')) for t in names),
            'all 24 live table definitions match schema.sql including keys and constraints')


def run():
    w.run_server(False, enabled=False, forbid_llm=True)
    w.expect(w.request('GET', '/internal/mlops/active-versions', internal=True), 401, 701)
    w.check(trainer('GET', '/evidence-documents/pending')['documents'] == [],
            'worker disabled blocks worker-key MLOps; distinct trainer chain remains usable')
    w.run_server(False, forbid_llm=True)
    owner, user = w.account()
    admin_id, old_admin = w.account()
    login = w.sql('SELECT LOGIN_ID FROM USERS WHERE USER_ID=' + str(admin_id))
    w.sql("UPDATE USERS SET ROLE='ADMIN' WHERE USER_ID=" + str(admin_id))
    root = w.expect(w.request('POST', '/api/auth/tokens', dict(login_id=login, password=w.PASSWORD)))['access_token']

    # User JWT, worker key and trainer key are three independent authentication boundaries.
    w.expect(w.request('GET', '/internal/mlops/active-versions'), 401, 701)
    w.expect(w.request('GET', '/internal/mlops/active-versions', access=user), 401, 701)
    w.expect(w.request('GET', '/internal/mlops/active-versions', access=root), 401, 701)
    trainer('GET', '/active-versions', status=403, code=609)
    w.expect(w.request('GET', '/internal/check-tasks/next?worker_id=mlops-test',
                      headers={'X-Internal-Key': TRAINER}), 401, 701)
    w.expect(w.request('POST', '/internal/mlops/model-versions', {}, internal=True), 403, 609)
    w.expect(w.request('PUT', '/internal/mlops/heartbeat', {}, internal=True), 403, 609)
    w.expect(w.request('GET', '/internal/mlops/unknown', internal=True), 403, 609)
    w.expect(w.request('GET', '/api/admin/workers', internal=True), 401, 607)
    for role in ['USER', 'COMPANY', 'REVIEWER']:
        rid, access = (owner, user) if role == 'USER' else w.account()
        if role != 'USER':
            w.sql("UPDATE USERS SET ROLE=" + w.quote(role) + ' WHERE USER_ID=' + str(rid))
            name = w.sql('SELECT LOGIN_ID FROM USERS WHERE USER_ID=' + str(rid))
            access = w.expect(w.request('POST', '/api/auth/tokens', dict(login_id=name, password=w.PASSWORD)))['access_token']
        admin('GET', '/workers', access, status=403, code=609)
        admin('POST', '/training-jobs', access, {}, status=403, code=609)
    w.expect(w.request('POST', '/api/paste-checks', dict(answer='Synthetic answer.'), root), 403, 609)
    admin('GET', '/unknown', root, status=403, code=609)
    w.check(True, 'exact method/path role boundaries: USER/COMPANY/REVIEWER/ADMIN/WORKER/TRAINER')

    duplicate = requests.get(w.BASE + '/internal/mlops/active-versions',
                             headers={'X-Internal-Key': w.SECRET + ',' + w.SECRET}, timeout=10)
    w.check(duplicate.status_code == 401, 'combined duplicate internal keys rejected')
    for chunked in [False, True]:
        data = (b' ' * 65536 for _ in range(65)) if chunked else b' ' * (4 * 1024 * 1024 + 1)
        response = requests.post(w.BASE + '/internal/mlops/model-versions',
                                 headers={'X-Internal-Key': TRAINER, 'Content-Type': 'application/json'},
                                 data=data, timeout=20)
        w.check(response.status_code == 413 and response.json()['result_code'] == 601,
                'MLOps body bound with ' + ('chunked transfer' if chunked else 'Content-Length'))

    for path in ['/dashboard', '/workers', '/evidence-documents', '/training-jobs', '/model-versions?model=M1']:
        admin('GET', path, root)
    w.check(True, 'admin read SQL supports empty migrated database')
    versions = {m: register(m) for m in ['M1', 'M2', 'IDX']}
    w.check(versions == dict(M1=1, M2=2, IDX=3), 'registered model version IDs are positive DB foreign keys')
    for v in versions.values():
        admin('GET', f'/model-versions/{v}', root)
        admin('POST', f'/model-versions/{v}/promotion', root, dict(reason='Isolated integration verification'))
    c = w.client('mlops-test')
    active = client_module.active_versions(c)
    w.check(all(active[m]['version_id'] == v for m, v in versions.items()),
            'unchanged Python active_versions helper reads Spring response')
    client_module.post_reload(c, dict(worker_id='mlops-test', loaded=versions, failed=[]))
    client_module.post_heartbeat(c, dict(worker_id='mlops-test', host='isolated-test-host',
                                        versions=versions, mem_used_mb=123, tasks_per_min=2))
    w.check(w.sql("SELECT COUNT(*) FROM DEPLOYMENT WHERE STATUS='RELOADED'") == '3',
            'Python reload helper completes deployment status')
    row = admin('GET', '/workers', root)['items'][0]
    w.check(row['state'] == 'OK' and row['host'] == 'isolated-test-host' and row['mem_used_mb'] == 123,
            'Python heartbeat and admin worker status agree')

    body, res = upload(3, login)
    w.check(res['result']['inserted'] == 1, 'IDX evidence upload uses existing DB schema')
    retry = trainer('POST', '/model-versions/3/evidence', body)
    w.check(retry['result']['updated'] == 1, 'identical evidence upload retry is idempotent')
    changed = copy.deepcopy(body)
    changed['items'][0]['text'] = 'Changed synthetic evidence.'
    trainer('POST', '/model-versions/3/evidence', changed, 409, 953)
    changed = copy.deepcopy(body)
    changed['items'][0]['show_text'] = False
    trainer('POST', '/model-versions/3/evidence', changed, 409, 953)
    w.check(w.sql("SELECT PARA_TEXT,SHOW_TEXT FROM EVIDENCE_DOC WHERE EVIDENCE_ID='E-9900001'") ==
            'Synthetic evidence; not medical.\tY', 'same-index updates cannot rewrite historical evidence or display permissions')

    accepted = w.expect(w.request('POST', '/api/paste-checks',
        dict(question='가상 검증 질문', answer='Synthetic answer. 😀'), user), 202, 202)
    tc, task = w.take('mlops-test', 'TRIAGE')
    tc.post_result(task['task_id'], w.triage('mlops-test', False))
    ac, task = w.take('mlops-test', 'ANSWER')
    result = w.answer('mlops-test', task)
    result['thresholds'] = dict(EMERGENCY_DOWNPLAY=.12, CARE_AVOIDANCE=.3, UNSUPPORTED_CLAIM=.42, DRUG_ERROR=.6)
    result['sentences'][0]['evidence']['items'] = [dict(evidence_id='E-9900001', score=21.4)]
    ac.post_result(task['task_id'], result)
    original = w.view(user, accepted['check_id'])
    w.check(original['status'] == 'DONE' and original['model_versions']['M2'] == 2
            and original['thresholds'] == result['thresholds']
            and original['sentences'][0]['evidence']['items'][0]['score'] == 21.4,
            'registered M2/IDX versions, five-class result, per-type thresholds and BM25 stored without inference')
    w.check(w.sql("SELECT HOST,MEM_USED_MB,LAST_RELOAD IS NOT NULL FROM WORKER_STATUS WHERE WORKER_ID='mlops-test'") ==
            'isolated-test-host\t123\t1', 'task registration preserves heartbeat host/resources/reload metadata')

    doc = admin('POST', '/evidence-documents', root, dict(source_type='기타', source_name='Synthetic document',
                source_year='2026', text='Synthetic document paragraph; not medical.'))['document']
    job = admin('POST', '/evidence-documents/reindex', root, dict(reason='Isolated reindex verification'))['job']
    pending = trainer('GET', '/evidence-documents/pending?job=' + str(job['job_id']))['documents']
    w.check(len(pending) == 1 and pending[0]['document_id'] == doc['document_id'], 'reindex job snapshots pending document IDs')
    admin('DELETE', '/evidence-documents/' + str(doc['document_id']), root, status=409, code=956)
    claimed = trainer('GET', '/training-jobs/next?model=IDX&runner=isolated')['job']
    trainer('POST', f"/training-jobs/{claimed['job_id']}/events", dict(status='EVALUATED', progress=1, message='Synthetic completion'))
    idx2 = register('IDX', claimed['job_id'])
    trainer('POST', f'/model-versions/{idx2}/evidence', body, 409, 953)
    upload(idx2, login, eid='E-9900002', text='New synthetic index evidence.')
    admin('POST', f'/model-versions/{idx2}/promotion', root, dict(reason='Isolated index promotion'))
    client_module.post_reload(c, dict(worker_id='mlops-test', loaded={**versions, 'IDX': idx2}, failed=[]))
    w.check(w.view(user, accepted['check_id'])['sentences'] == original['sentences'],
            'new index promotion leaves previous check evidence/IDs unchanged')
    admin('POST', '/models/IDX/rollback', root, dict(reason='Isolated rollback'))
    w.check(client_module.active_versions(c)['IDX']['version_id'] == 3, 'manual rollback returns previous registered index')

    m1b = register('M1')
    admin('POST', f'/model-versions/{m1b}/promotion', root, dict(reason='Isolated reload failure'))
    client_module.post_reload(c, dict(worker_id='mlops-test', loaded={'M1': 1, 'M2': 2, 'IDX': 3},
                                    failed=[dict(model='M1', version_id=m1b, error_code='702')]))
    w.check(client_module.active_versions(c)['M1']['version_id'] == 1 and
            w.sql("SELECT STATUS FROM DEPLOYMENT WHERE TO_VERSION_ID=" + str(m1b)) == 'FAILED',
            'reload failure restores prior active DB version')
    for path in ['/dashboard', '/workers', '/evidence-documents', '/training-jobs', '/model-versions?model=IDX']:
        admin('GET', path, root)
    trainer('GET', '/training-jobs/next?model=IDX', status=204, code=None)
    w.check(True, 'MLOps dashboard/version/job/document SQL works with registered synthetic data')
    sentinel = subprocess.run(['docker', 'exec', w.CONTAINER, 'test', '!', '-e', '/tmp/guardrail-llm-called'], capture_output=True)
    w.check(sentinel.returncode == 0, 'no OpenAI client call during MLOps or paste verification')


if __name__ == '__main__':
    before = w.production_fingerprint()
    try:
        w.check(w.sql('SELECT COUNT(*) FROM information_schema.SCHEMATA WHERE SCHEMA_NAME=' + w.quote(w.DATABASE), 'guardrail') == '0',
                'isolated DB name unused')
        w.sql('CREATE DATABASE `' + w.DATABASE + '` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;', 'guardrail'); w.database_created = True
        w.sql('CREATE USER ' + w.quote(w.DBUSER) + "@'%' IDENTIFIED BY " + w.quote(w.SECRET) + ';', 'guardrail'); w.user_created = True
        w.sql('GRANT ALL PRIVILEGES ON `' + w.DATABASE + '`.* TO ' + w.quote(w.DBUSER) + "@'%';", 'guardrail')
        w.sql((w.ROOT / 'backend/src/main/resources/schema.sql').read_text().replace('USE `guardrail`;', 'USE `' + w.DATABASE + '`;'))
        verify_schema()
        run()
        verify_schema()
        print('SUCCESS: ' + str(w.ASSERTIONS) + ' MLOps integration assertions; no model inference or OpenAI.', flush=True)
    finally:
        if w.container_created:
            subprocess.run(['docker', 'rm', '--force', w.CONTAINER], stdout=subprocess.DEVNULL, check=True)
        if w.database_created:
            w.sql('DROP DATABASE `' + w.DATABASE + '`;', 'guardrail')
        if w.user_created:
            w.sql('DROP USER ' + w.quote(w.DBUSER) + "@'%';", 'guardrail')
        shutil.rmtree(w.TEMP)
        w.check(w.production_fingerprint() == before, 'development DB checksums unchanged; own isolated resources removed')
