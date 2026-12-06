#!/usr/bin/env python3
"""Focused bootstrap/JWT/internal-key checks; disposable DB, no real model or LLM.

Only the isolated HTTP test server enables worker authentication. No worker is
started, and the development backend keeps WORKER_ENABLED=false.
"""
import importlib.util
import shutil
import subprocess

import worker_integration as w

spec=importlib.util.spec_from_file_location('admin_bootstrap',w.ROOT/'backend/scripts/create-admin.py')
bootstrap=importlib.util.module_from_spec(spec)
spec.loader.exec_module(bootstrap)


def run():
    admin_login='ad'+w.RUN
    for invalid in ['Short1!', 'a'*12, 'letters12345', 'White space12!', '비밀번호12!aa', 'a'*71+'1!']:
        try:
            bootstrap.password_hash(invalid)
            raise AssertionError('Invalid administrator password unexpectedly accepted')
        except bootstrap.ProvisionError:
            pass
    w.check(True,'administrator password rule rejects length, missing classes, whitespace and non-ASCII')
    bootstrap.create_admin(admin_login,w.PASSWORD,'검증관리자',database=w.DATABASE)
    w.check(w.sql("SELECT ROLE,PRIVACY_AGREED,REFRESH_TOKEN_HASH IS NULL FROM USERS")=='ADMIN\tN\t1',
            'operator bootstrap inserts ADMIN directly with no history consent or initial token')
    before=w.sql('CHECKSUM TABLE USERS EXTENDED')
    for login in [admin_login,'other'+w.RUN]:
        try:
            bootstrap.create_admin(login,w.PASSWORD,'검증관리자',database=w.DATABASE)
            raise AssertionError('Bootstrap must not overwrite or create additional administrator')
        except bootstrap.ProvisionError:
            pass
    w.check(w.sql('CHECKSUM TABLE USERS EXTENDED')==before,'repeated bootstrap neither promotes nor modifies existing accounts')
    bootstrap.verify_admin(w.BASE,admin_login,w.PASSWORD)
    w.check(w.sql('SELECT REFRESH_TOKEN_HASH IS NULL,LAST_LOGIN_AT IS NOT NULL FROM USERS')=='1\t1',
            'system BCrypt works with Spring login, four admin read APIs, logout and JWT revocation')
    _,user=w.account()
    admin=w.expect(w.request('POST','/api/auth/tokens',dict(login_id=admin_login,password=w.PASSWORD)))['access_token']
    w.expect(w.request('GET','/api/admin/dashboard'),401,607)
    w.expect(w.request('GET','/api/admin/dashboard',access=user),403,609)
    w.expect(w.request('GET','/api/admin/dashboard',access=admin))
    w.expect(w.request('GET','/api/admin/unsupported',access=admin),403,609)
    w.expect(w.request('POST','/api/users',dict(login_id='in'+w.RUN,password=w.PASSWORD,role='ADMIN',
        agreements=dict(terms=True,sensitive_info=True,external_ai=True,not_diagnosis=True))),400,601)
    w.check(w.sql("SELECT COUNT(*) FROM USERS WHERE ROLE='ADMIN'")=='1',
            'JWT admin/user boundaries and public signup role-injection rejection')

    worker=w.SECRET; trainer=w.SECRET+'-trainer'
    for path in ['/internal/mlops/active-versions','/internal/mlops/evidence-documents/pending']:
        w.expect(w.request('GET',path),401,701)
        for key in ['incorrect-key',worker+'-incorrect',trainer+'-incorrect']:
            w.expect(w.request('GET',path,headers={'X-Internal-Key':key}),401,701)
        for token in [user,admin]:
            w.expect(w.request('GET',path,access=token),401,701)
    w.check(True,'missing/wrong/prefix-modified internal tokens and user/admin JWT substitution rejected')
    w.expect(w.request('GET','/internal/mlops/active-versions',internal=True))
    w.expect(w.request('GET','/internal/mlops/evidence-documents/pending',headers={'X-Internal-Key':trainer}))
    w.expect(w.request('GET','/internal/mlops/active-versions',headers={'X-Internal-Key':trainer}),403,609)
    w.expect(w.request('GET','/internal/mlops/evidence-documents/pending',internal=True),403,609)
    w.expect(w.request('POST','/internal/mlops/model-versions',{},internal=True),403,609)
    w.expect(w.request('GET','/internal/check-tasks/next?worker_id=auth-test',headers={'X-Internal-Key':trainer}),401,701)
    for key in [worker,trainer]:
        w.expect(w.request('GET','/api/admin/dashboard',headers={'X-Internal-Key':key}),401,607)
    w.check(True,'positive WORKER/TRAINER scopes and cross-role/internal-key-to-admin denials')
    w.expect(w.request('DELETE','/api/auth/tokens',access=admin))
    w.check(all(w.sql('SELECT COUNT(*) FROM '+table)=='0' for table in
                ['MODEL_VERSION','CHECK_TASK','CHECK_REQUEST','TRAINING_JOB','EVIDENCE_DOC','WORKER_STATUS']),
            'authentication verification creates no model, task, evidence or worker records')


if __name__=='__main__':
    before=w.production_fingerprint()
    try:
        w.check(w.sql("SELECT COUNT(*) FROM information_schema.SCHEMATA WHERE SCHEMA_NAME="+w.quote(w.DATABASE),'guardrail')=='0', 'isolated database name unused')
        w.sql('CREATE DATABASE `'+w.DATABASE+'` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;','guardrail'); w.database_created=True
        w.sql('CREATE USER '+w.quote(w.DBUSER)+"@'%' IDENTIFIED BY "+w.quote(w.SECRET)+';','guardrail'); w.user_created=True
        w.sql('GRANT ALL PRIVILEGES ON `'+w.DATABASE+'`.* TO '+w.quote(w.DBUSER)+"@'%';",'guardrail')
        schema=(w.ROOT/'backend/src/main/resources/schema.sql').read_text()
        w.check(schema.count('USE `guardrail`;')==1,'schema selection explicit')
        w.sql(schema.replace('USE `guardrail`;','USE `'+w.DATABASE+'`;'))
        w.run_server(False,forbid_llm=True,startup_timeout=240)
        run()
        print('SUCCESS: '+str(w.ASSERTIONS)+' focused admin/internal-auth checks; no OpenAI or inference.',flush=True)
    finally:
        if w.container_created: subprocess.run(['docker','rm','--force',w.CONTAINER],stdout=subprocess.DEVNULL,check=True)
        if w.database_created: w.sql('DROP DATABASE `'+w.DATABASE+'`;','guardrail')
        if w.user_created: w.sql('DROP USER '+w.quote(w.DBUSER)+"@'%';",'guardrail')
        shutil.rmtree(w.TEMP)
        w.check(w.production_fingerprint()==before,'all original development table checksums unchanged; isolated resources removed')
