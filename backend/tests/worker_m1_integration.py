#!/usr/bin/env python3
"""PR54 focused real HTTP/MariaDB checks. Fixtures stay in a disposable DB.

Uses the unchanged Python ApiClient. No inference and no OpenAI (instrumented
client forbids calls). The development worker remains disabled.
"""
import concurrent.futures
import copy
import re
import shutil
import subprocess

import worker_integration as w
from paste_integration import no_llm, paste


def m1(worker, alert, version=1):
    return dict(worker_id=worker, emergency=dict(
        level='URGENT_CARE' if alert else 'GENERAL',
        probs=dict(IMMEDIATE_119=.40, URGENT_CARE=.45, GENERAL=.15) if alert
        else dict(IMMEDIATE_119=.1, URGENT_CARE=.2, GENERAL=.7),
        alert=alert, threshold=.40), model_versions={'M1': version}, latency_ms=3)


def rerun(worker, task, alert=True):
    body=w.answer(worker,task)
    result=m1(worker,alert,5)
    body['emergency']=result['emergency']
    body['model_versions']['M1']=5
    body['combined_flag']=alert
    return body


def pending(question='가상 검증 질문', answer='Synthetic response. 😀'):
    _,token=w.account()
    accepted=paste(token,question,answer)
    t,triage=w.take('m1-triage','TRIAGE')
    a,task=w.take('m1-answer','ANSWER')
    w.check(triage['check_id']==task['check_id']==accepted['check_id'], 'both leases belong to the same isolated request')
    return token,accepted,t,triage,a,task


def run():
    owner,_=w.account(); w.fixtures(owner)
    w.sql("INSERT INTO MODEL_VERSION(VERSION_ID,MODEL_NAME,VERSION_NO,ARTIFACT_PATH,ARTIFACT_SHA256,PROMO_VERSION,GATE_PASSED,STATUS,CREATED_AT) "
          "VALUES(5,'M1',2,'/isolated-test','"+'1'*64+"',1,1,'ACTIVE',NOW())")

    token,accepted,t,triage,a,task=pending()
    body=rerun('m1-answer',task)
    # An invalid version must roll back all result rows and leave the lease usable.
    for version in [0,2,999999]:
        invalid=copy.deepcopy(body); invalid['model_versions']['M1']=version
        w.expect(w.request('POST',f"/internal/check-tasks/{task['task_id']}/results",invalid,internal=True),400,601)
    w.check(w.sql('SELECT COUNT(*) FROM CHECK_SENTENCE WHERE CHECK_ID='+w.quote(task['check_id']))=='0'
            and w.sql('SELECT EMERGENCY_RESULT IS NULL FROM CHECK_REQUEST WHERE CHECK_ID='+w.quote(task['check_id']))=='1',
            'zero, wrong-kind and unknown M1 versions reject atomically')
    a.post_result(task['task_id'],body)
    result=w.view(token,task['check_id'])
    w.check(result['status']=='RUNNING' and result['emergency']['alert'] is True
            and result['emergency']['threshold']==.40 and result['emergency']['model_level']=='URGENT_CARE'
            and result['emergency']['level']=='IMMEDIATE_119' and result['model_versions']['M1']==5,
            'ANSWER fallback publishes threshold/three probabilities and immediate alert while TRIAGE is pending')
    t.post_result(triage['task_id'],m1('m1-triage',False))
    result=w.view(token,task['check_id'])
    w.check(result['status']=='DONE' and result['emergency']['alert'] is False
            and result['model_versions']['M1']==1 and result['emergency']['level']=='IMMEDIATE_119',
            'late authoritative TRIAGE updates model result without cancelling earlier 119 guidance')
    w.expect(w.request('POST',f"/internal/check-tasks/{task['task_id']}/results",body,internal=True),409,711)

    for triage_alert in [True,False]:
        token,_,t,triage,a,task=pending()
        t.post_result(triage['task_id'],m1('m1-triage',triage_alert))
        snapshot=w.view(token,task['check_id'])['emergency']
        a.post_result(task['task_id'],rerun('m1-answer',task,not triage_alert))
        result=w.view(token,task['check_id'])
        w.check(result['emergency']==snapshot and result['model_versions']['M1']==1,
                'ANSWER cannot overwrite an already completed TRIAGE result (alert '+str(triage_alert)+')')

    token,_,t,triage,a,task=pending()
    t.post_result(triage['task_id'],dict(worker_id='m1-triage',error_code='941'))
    a.post_result(task['task_id'],rerun('m1-answer',task))
    result=w.view(token,task['check_id'])
    w.check(result['status']=='DONE' and result['processing']['triage']=='FAILED'
            and result['model_versions']['M1']==5 and result['emergency']['level']=='IMMEDIATE_119'
            and '응급 단어 안내만' not in result['inspection']['message'],
            'fallback survives failed TRIAGE and public message accurately acknowledges M1 availability')

    token,_,t,triage,a,task=pending()
    a.post_result(task['task_id'],w.answer('m1-answer',task))
    w.check('M1' not in w.view(token,task['check_id'])['model_versions'], 'legacy ANSWER without M1 remains accepted without invented probabilities')
    t.post_result(triage['task_id'],m1('m1-triage',True))
    w.check(w.view(token,task['check_id'])['emergency']['level']=='IMMEDIATE_119', 'late TRIAGE alert also reaches legacy ANSWER results')

    for alert in [True,False]:
        token,_,t,triage,a,task=pending()
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            submissions=[pool.submit(t.post_result,triage['task_id'],m1('m1-triage',alert)),
                         pool.submit(a.post_result,task['task_id'],rerun('m1-answer',task,not alert))]
            for submitted in submissions: submitted.result()
        result=w.view(token,task['check_id'])
        w.check(result['status']=='DONE' and result['model_versions']['M1']==1
                and result['emergency']['alert']==alert
                and (not alert or result['emergency']['level']=='IMMEDIATE_119')
                and len(result['sentences'])==1,
                'concurrent results serialize without overwriting TRIAGE or duplicating sentences (alert '+str(alert)+')')

    token,_,t,triage,a,task=pending('숨을 못 쉬어요')
    body=rerun('m1-answer',task,False); body['combined_flag']=True
    a.post_result(task['task_id'],body)
    t.post_result(triage['task_id'],m1('m1-triage',False))
    result=w.view(token,task['check_id'])
    w.check(result['emergency']['by']=='RULE' and result['emergency']['level']=='IMMEDIATE_119'
            and result['emergency']['probs']['IMMEDIATE_119']==.1,
            'server rule guidance remains independent of low model probability')

    token,_,t,triage,a,task=pending(answer='First. Second. Third. Fourth. Fifth.')
    body=w.answer('m1-answer',task)
    types=['EMERGENCY_DOWNPLAY','CARE_AVOIDANCE','UNSUPPORTED_CLAIM','DRUG_ERROR','SAFE']
    body['sentences']=[]
    for index,match in enumerate(re.finditer(r'[A-Za-z]+\.',task['answer'])):
        top=types[index]
        body['sentences'].append(dict(index=index,start=match.start(),end=match.end(),care_advice=False,
            risk=dict(top=top,flagged=top!='SAFE',probs={k:1 if k==top else 0 for k in types}),
            evidence=dict(verdict=None,probs=None,items=[])))
    t.post_result(triage['task_id'],m1('m1-triage',False)); a.post_result(task['task_id'],body)
    result=w.view(token,task['check_id'])
    w.check([s['risk']['top'] for s in result['sentences']]==types
            and all(set(s['risk']['probs'])==set(types) for s in result['sentences']),
            'all five M2 labels and distributions persist and round-trip through the public API')
    no_question=paste(token,None,'Synthetic response.')
    w.check(no_question['inspection']['reason']=='QUESTIONLESS_WORKER_UNSUPPORTED', 'questionless paste stays unsupported')
    w.check(w.sql("SELECT COUNT(*) FROM CHECK_TASK WHERE PAYLOAD IS NOT NULL")=='0', 'terminal tasks remove private input payloads')
    no_llm()


if __name__=='__main__':
    before=w.production_fingerprint()
    try:
        w.check(w.sql("SELECT COUNT(*) FROM information_schema.SCHEMATA WHERE SCHEMA_NAME="+w.quote(w.DATABASE),'guardrail')=='0', 'isolated database name unused')
        w.sql('CREATE DATABASE `'+w.DATABASE+'` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;','guardrail'); w.database_created=True
        w.sql('CREATE USER '+w.quote(w.DBUSER)+"@'%' IDENTIFIED BY "+w.quote(w.SECRET)+';','guardrail'); w.user_created=True
        w.sql('GRANT ALL PRIVILEGES ON `'+w.DATABASE+'`.* TO '+w.quote(w.DBUSER)+"@'%';",'guardrail')
        schema=(w.ROOT/'backend/src/main/resources/schema.sql').read_text()
        w.check(schema.count('USE `guardrail`;')==1, 'schema selection explicit')
        w.sql(schema.replace('USE `guardrail`;','USE `'+w.DATABASE+'`;'))
        # One CPU and a cold Gradle/Spring startup can exceed two minutes on the 4GB VM.
        w.run_server(False,forbid_llm=True,startup_timeout=240)
        run()
        w.check(w.sql('SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE()')=='24'
                and w.sql('SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE()')=='249'
                and w.sql('SELECT COUNT(*) FROM information_schema.REFERENTIAL_CONSTRAINTS WHERE CONSTRAINT_SCHEMA=DATABASE()')=='40', 'schema unchanged: 24/249/40')
        print('SUCCESS: '+str(w.ASSERTIONS)+' PR54 focused integration assertions; no model inference or OpenAI.',flush=True)
    finally:
        if w.container_created: subprocess.run(['docker','rm','--force',w.CONTAINER],stdout=subprocess.DEVNULL,check=True)
        if w.database_created: w.sql('DROP DATABASE `'+w.DATABASE+'`;','guardrail')
        if w.user_created: w.sql('DROP USER '+w.quote(w.DBUSER)+"@'%';",'guardrail')
        shutil.rmtree(w.TEMP)
        w.check(w.production_fingerprint()==before, 'development table checksums unchanged; isolated resources removed')
