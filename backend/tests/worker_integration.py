#!/usr/bin/env python3
"""Isolated MariaDB + real HTTP + the team's unchanged ApiClient. Never calls OpenAI.

Requires Docker, requests (already used by the Python worker), guardrail-db, and
the guardrail-backend:worker-build Docker build target. Own temporary resources only.
"""
import base64
import concurrent.futures
import copy
import hashlib
import importlib
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import requests

ROOT=Path(__file__).resolve().parents[2]
RUN=secrets.token_hex(4)
DATABASE='guardrail_worker_it_'+RUN
DBUSER='worker_it_'+RUN
CONTAINER='guardrail-worker-it-'+RUN
SECRET=secrets.token_urlsafe(32)
PASSWORD=secrets.token_hex(6)+'!9a'
TEMP=Path(tempfile.mkdtemp(prefix='guardrail-worker-it-'))
os.chmod(TEMP,0o700)
BASE=''
ASSERTIONS=0
account_number=0
container_created=False
database_created=False
user_created=False
sys.path.insert(0,str(ROOT/'ai/inference'))
ApiClient=importlib.import_module('worker.client').ApiClient
StaleTask=importlib.import_module('worker.client').StaleTask


def check(condition,label):
    global ASSERTIONS
    if not condition: raise AssertionError(label+'; sensitive details suppressed')
    ASSERTIONS+=1
    print('PASS '+label,flush=True)


def sql(statement,database=DATABASE):
    r=subprocess.run(['docker','exec','-i','guardrail-db','sh','-c',
        'MYSQL_PWD="$MARIADB_ROOT_PASSWORD" exec mariadb --user=root --default-character-set=utf8mb4 --batch --raw --skip-column-names "$1"','sh',database],
        input=statement,text=True,capture_output=True)
    if r.returncode: raise AssertionError('Isolated database operation failed; details suppressed')
    return r.stdout.strip()


def quote(value): return "'"+str(value).replace("'","''")+"'"


def request(method,path,body=None,access=None,internal=False,timeout=35,headers=None):
    h={'Authorization':'Bearer '+access} if access else {}
    if internal: h['X-Internal-Key']=SECRET
    if headers: h.update(headers)
    r=requests.request(method,BASE+path,json=body,headers=h,timeout=timeout)
    return r.status_code,r.json() if r.content else None


def expect(response,status=200,code=200):
    s,b=response
    if s!=status or (code is not None and (not isinstance(b,dict) or b.get('result_code')!=code)):
        raise AssertionError('Unexpected HTTP/result code; sensitive response suppressed')
    return b


def account(save=True):
    global account_number
    account_number+=1
    name='wi'+RUN+str(account_number)
    b=expect(request('POST','/api/users',dict(login_id=name,password=PASSWORD,save_history=save,
        agreements=dict(terms=True,sensitive_info=True,external_ai=True,not_diagnosis=True))),201,201)
    token=expect(request('POST','/api/auth/tokens',dict(login_id=name,password=PASSWORD)))['access_token']
    return int(b['user_id']),token


def ask(token,question='검증용 질문입니다'):
    return expect(request('POST','/api/consultations',dict(question=question),token),202,202)


def view(token,check): return expect(request('GET','/api/checks/'+check,access=token))


def client(worker='it-worker',types='TRIAGE,ANSWER'):
    return ApiClient(SimpleNamespace(token=SECRET,backend_url=BASE,worker_id=worker,types=types,
        connect_timeout=3,read_timeout=30,upload_retries=1))


def take(worker='it-worker',types='TRIAGE,ANSWER'):
    c=client(worker,types)
    task=c.next_task()
    if task is None: raise AssertionError('Expected an isolated queued task')
    return c,task


def triage(worker='it-worker',alert=True):
    return dict(worker_id=worker,emergency=dict(level='URGENT_CARE' if alert else 'GENERAL',
        probs=dict(IMMEDIATE_119=.23,URGENT_CARE=.51,GENERAL=.26) if alert else dict(IMMEDIATE_119=.1,URGENT_CARE=.2,GENERAL=.7),
        alert=alert,threshold=.19 if alert else .9),model_versions={'M1':1},latency_ms=3)


def wait_for(predicate,label,timeout=20):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        if predicate(): return
        time.sleep(.1)
    raise AssertionError(label+' timed out; details suppressed')


def wait_answer(check):
    wait_for(lambda:sql('SELECT COUNT(*) FROM CHECK_TASK WHERE CHECK_ID='+quote(check)+" AND TASK_TYPE='ANSWER';")=='1','ANSWER creation')


def answer(worker,task,scope='IN'):
    n=len(task['answer'].encode('utf-16-le'))//2
    b=dict(worker_id=worker,scope=scope,truncated=False,care_advice=False,combined_flag=False,
        thresholds=None,sentences=[dict(index=0,start=0,end=n,care_advice=False,risk=None,evidence=None)],
        model_versions={'M2':2,'IDX':3},latency_ms=5)
    if scope=='IN':
        b['thresholds']={k:.5 for k in ['EMERGENCY_DOWNPLAY','CARE_AVOIDANCE','UNSUPPORTED_CLAIM','DRUG_ERROR']}
        b['sentences'][0].update(risk=dict(probs=dict(EMERGENCY_DOWNPLAY=.1,CARE_AVOIDANCE=.1,
            UNSUPPORTED_CLAIM=.1,DRUG_ERROR=.65,SAFE=.05),top='DRUG_ERROR',flagged=True),
            evidence=dict(verdict='CONTRADICT',probs=dict(SUPPORT=.05,CONTRADICT=.9,NOT_FOUND=.05),
                items=[dict(evidence_id='E-9000001',score=21.4),dict(evidence_id='E-9000002',score=18.9)]))
    return b


def run_server(llm,enabled=True,forbid_llm=False,startup_timeout=120):
    global BASE,container_created
    if container_created:
        subprocess.run(['docker','rm','--force',CONTAINER],stdout=subprocess.DEVNULL,check=True)
        container_created=False
    env={'DB_URL':'jdbc:mariadb://db:3306/'+DATABASE,'DB_USERNAME':DBUSER,'DB_PASSWORD':SECRET,
        'JWT_SECRET':base64.b64encode(secrets.token_bytes(32)).decode(),'WORKER_ENABLED':str(enabled).lower(),'WORKER_TOKEN':SECRET,
        'MLOPS_TRAINING_TOKEN':SECRET+'-trainer',
        'PASTE_TEST_FORBID_LLM':str(forbid_llm).lower(),
        'WORKER_TEST_LLM':str(llm).lower(),'OPENAI_API_KEY':'','OPENAI_MODEL':'',
        'SERVER_PORT':'8080','LOGGING_LEVEL_ROOT':'ERROR','SPRING_MAIN_BANNER_MODE':'off'}
    envfile=TEMP/'server.env'
    fd=os.open(envfile,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
    with os.fdopen(fd,'w') as handle: handle.write(''.join(k+'='+v+'\n' for k,v in env.items()))
    cmd=['docker','run','--detach','--name',CONTAINER,'--network','guardrail-net','--memory=768m','--memory-swap=768m','--cpus=1',
         '--publish','127.0.0.1:0:8080','--env-file',str(envfile),
         '--volume',str(ROOT/'backend/src')+':/workspace/src:ro','--volume',str(ROOT/'backend/build.gradle')+':/workspace/build.gradle:ro',
         'guardrail-backend:worker-build','sh','-c','./gradlew --offline --no-daemon --max-workers=1 workerTestServer']
    r=subprocess.run(cmd,text=True,capture_output=True)
    if r.returncode: raise AssertionError('Unable to start isolated test server; details suppressed')
    container_created=True
    port=subprocess.run(['docker','port',CONTAINER,'8080/tcp'],text=True,capture_output=True,check=True).stdout.strip().rsplit(':',1)[1]
    BASE='http://127.0.0.1:'+port
    def healthy():
        try: return request('GET','/actuator/health',timeout=2)[1].get('status')=='UP'
        except Exception: return False
    try: wait_for(healthy,'Test server startup',startup_timeout)
    except Exception:
        logs=subprocess.run(['docker','logs',CONTAINER],capture_output=True,text=True)
        fd=os.open(TEMP/'server-error.log',os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
        with os.fdopen(fd,'w') as f: f.write(logs.stdout+logs.stderr)
        print('Restricted test diagnostics: '+str(TEMP/'server-error.log'),flush=True)
        raise


def fixtures(owner):
    for version,name,no in [(1,'M1',1),(2,'M2',1),(3,'IDX',1),(4,'IDX',2)]:
        sql(f"INSERT INTO MODEL_VERSION(VERSION_ID,MODEL_NAME,VERSION_NO,ARTIFACT_PATH,ARTIFACT_SHA256,PROMO_VERSION,GATE_PASSED,STATUS,CREATED_AT) VALUES({version},'{name}',{no},'/isolated-test','"+'0'*64+"',1,1,'ACTIVE',NOW());")
    sql(f"INSERT INTO EVIDENCE_DOCUMENT(DOCUMENT_ID,SOURCE_TYPE,SOURCE_NAME,STORAGE_PATH,STATUS,INDEXED_VERSION_ID,CREATED_BY,CREATED_AT) VALUES(1,'TEST','Synthetic source','/isolated-test','INDEXED',3,{owner},NOW());")
    for i,show in [(1,'Y'),(2,'N')]:
        sql(f"INSERT INTO EVIDENCE_DOC(EVIDENCE_ID,DOC_ID,PARA_TEXT,SOURCE,SHOW_TEXT,DATA_VERSION,CREATED_AT) VALUES('E-900000{i}',1,'Synthetic evidence excerpt; not medical.','Synthetic source','{show}','test',NOW());")


def phase_a():
    owner,token=account()
    fixtures(owner)
    expect(request('GET','/internal/check-tasks/next?worker_id=it-worker'),401,701)
    expect(request('GET','/internal/check-tasks/next?worker_id=it-worker',access=token),401,701)
    expect(request('GET','/internal/check-tasks/next?worker_id=it-worker',headers={'X-Internal-Key':'not-the-key'}),401,701)
    expect(request('GET','/internal/worker-heartbeats',internal=True),403,609)
    large=requests.post(BASE+'/internal/check-tasks/1/results',headers={'X-Internal-Key':SECRET,'Content-Type':'application/json'},data=' '*65537)
    check(large.status_code==413,'internal key isolation, disabled heartbeat and request size bound')
    accepted=ask(token,'제 이름은 김가온입니다. 010-0000-0000. 가상 질문입니다')
    check(accepted['status']=='RUNNING' and accepted['inspection']['performed'] is None,'TRIAGE queued even with OpenAI unconfigured')
    check(sql('SELECT COUNT(*) FROM CHECK_TASK WHERE TASK_TYPE=\'ANSWER\';')=='0','no fabricated answer or ANSWER job')
    c,t=take(types='TRIAGE')
    check('김가온' not in t['question'] and '010-0000-0000' not in t['question'] and t['answer'] is None,'team ApiClient receives masked TRIAGE contract')
    c.post_result(t['task_id'],triage())
    result=view(token,accepted['check_id'])
    check(result['emergency']['level']=='IMMEDIATE_119' and result['emergency']['model_level']=='URGENT_CARE'
          and result['model_versions']['M1']==1 and result['inspection']['performed'] is False,'calibrated M1 values retained; alert independent of argmax and no-answer status')
    check(sql('SELECT PAYLOAD IS NULL FROM CHECK_TASK WHERE TASK_ID='+str(t['task_id']))=='1','terminal TRIAGE input removed')
    expect(request('POST',f"/internal/check-tasks/{t['task_id']}/results",triage(),internal=True),409,711)
    try: c.post_result(t['task_id'],triage()); raise AssertionError('Expected stale result')
    except StaleTask: check(True,'team ApiClient handles 409/711')
    started=time.monotonic()
    check(client(types='ANSWER').next_task() is None and time.monotonic()-started>=24,'25-second long poll returns HTTP 204')

    private,private_token=account(False)
    first=ask(token); second=ask(private_token)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        leases=list(pool.map(lambda w:take(w,'TRIAGE'),['parallel-a','parallel-b']))
    check(len({v['task_id'] for _,v in leases})==2,'parallel workers receive different tasks')
    check(sql('SELECT COUNT(*) FROM CONSULT_SESSION WHERE USER_ID='+str(private))=='0'
          and sql('SELECT PAYLOAD IS NULL FROM CHECK_TASK WHERE CHECK_ID='+quote(second['check_id']))=='1','nonconsenting input only in bounded memory')
    for i,(cli,task) in enumerate(leases): cli.post_result(task['task_id'],triage(['parallel-a','parallel-b'][i],False))

    for replacement in [False,True]:
        pending=ask(token); old,task=take('late-old','TRIAGE')
        sql('UPDATE CHECK_TASK SET LEASED_AT=\'2000-01-01\' WHERE TASK_ID='+str(task['task_id']))
        wait_for(lambda:sql('SELECT STATUS FROM CHECK_TASK WHERE TASK_ID='+str(task['task_id']))=='QUEUED','lease expiry')
        if replacement: newer,_=take('late-new','TRIAGE')
        old.post_result(task['task_id'],triage('late-old',False))
        if replacement: expect(request('POST',f"/internal/check-tasks/{task['task_id']}/results",triage('late-new'),internal=True),409,711)
        check(True,'first late result accepted in '+('re-leased' if replacement else 'queued')+' state')
    pending=ask(token)
    for attempt in range(3):
        cli,task=take('retry-'+str(attempt),'TRIAGE')
        sql('UPDATE CHECK_TASK SET LEASED_AT=\'2000-01-01\' WHERE TASK_ID='+str(task['task_id']))
        expected='FAILED' if attempt==2 else 'QUEUED'
        wait_for(lambda:sql('SELECT STATUS FROM CHECK_TASK WHERE TASK_ID='+str(task['task_id']))==expected,'retry expiry')
    check(sql('SELECT ATTEMPTS,PAYLOAD IS NULL FROM CHECK_TASK WHERE TASK_ID='+str(task['task_id']))=='3\t1','three leases exhaust retries and remove input')
    expect(request('POST',f"/internal/check-tasks/{task['task_id']}/results",triage('retry-2'),internal=True),409,711)
    pending=ask(token); cli,task=take('deleted','TRIAGE')
    expect(request('DELETE','/api/consultations/'+str(pending['session_id']),access=token))
    expect(request('POST',f"/internal/check-tasks/{task['task_id']}/results",triage('deleted'),internal=True),409,711)
    check(sql('SELECT USER_ID IS NULL,QUESTION_MASKED IS NULL,ANSWER_MASKED IS NULL FROM CHECK_REQUEST WHERE CHECK_ID='+quote(pending['check_id']))=='1\t1\t1','history deletion cannot be resurrected by a late result')


def phase_b():
    owner,token=account()
    pending=ask(token); wait_answer(pending['check_id'])
    cli,task=take('answer-in','ANSWER')
    check(task['emergency'] is None and task['rule_hit'] is False,'ANSWER generated without waiting for M1 and receives null context')
    expect(request('POST','/api/consultations',dict(question='숨을 못 쉬어요'),token),429,616)
    valid=answer('answer-in',task)
    variants=[]
    b=copy.deepcopy(valid); b['sentences'][0]['risk']['probs']['SAFE']=.3; variants.append(b)
    b=copy.deepcopy(valid); b['sentences'][0]['risk']['probs']['SAFE']=-.05; variants.append(b)
    b=copy.deepcopy(valid); b['sentences'][0]['risk']['flagged']=False; variants.append(b)
    b=copy.deepcopy(valid); b['sentences'][0]['end']=len(task['answer'].split('😀')[0].encode('utf-16-le'))//2+1; variants.append(b)
    for version in [0,999999,1]:
        b=copy.deepcopy(valid); b['model_versions']['M2']=version; variants.append(b)
    b=copy.deepcopy(valid); b['sentences'][0]['evidence']['items'][0]['evidence_id']='E-9999999'; variants.append(b)
    b=copy.deepcopy(valid); b['model_versions']['IDX']=4; variants.append(b)
    for body in variants:
        expect(request('POST',f"/internal/check-tasks/{task['task_id']}/results",body,internal=True),400,601)
        check(sql('SELECT COUNT(*) FROM CHECK_SENTENCE WHERE CHECK_ID='+quote(task['check_id']))=='0','invalid result rejected atomically')
    def concurrent_result(_):
        try: client('answer-in').post_result(task['task_id'],valid); return 200
        except StaleTask: return 409
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        posted=list(pool.map(concurrent_result,range(2)))
    check(sorted(posted)==[200,409] and sql('SELECT COUNT(*) FROM CHECK_SENTENCE WHERE CHECK_ID='+quote(task['check_id']))=='1',
          'concurrent result uploads commit exactly once; loser receives 711')
    result=view(token,task['check_id'])
    check(result['status']=='RUNNING' and result['scope']=='IN' and result['inspection']['performed'] is None
          and result['processing']['answer']=='DONE' and result['final_grade'] is None and result['answer']==task['answer'],
          'checked IN answer available while pending M1 keeps existing mobile polling active')
    sentence=result['sentences'][0]
    check(sentence['text']==task['answer'] and sentence['risk']['flagged'] is True,'UTF-16 sentence text and M2 probabilities preserved')
    items=sentence['evidence']['items']
    check(items[0]['score']==21.4 and items[0]['show_text'] is True and items[0]['text'] is not None
          and items[1]['show_text'] is False and items[1]['text'] is None,'BM25 kept as score; SHOW_TEXT controls original evidence')
    check(sql('SELECT COUNT(*) FROM CHECK_EVIDENCE WHERE CHECK_ID='+quote(task['check_id'])+' AND VERDICT IS NOT NULL')=='0','no invented per-item evidence verdict')
    late,triage_task=take('late-m1','TRIAGE'); late.post_result(triage_task['task_id'],triage('late-m1'))
    result=view(token,task['check_id'])
    check(result['emergency']['level']=='IMMEDIATE_119' and result['status']=='DONE' and result['inspection']['performed'] is True,
          'late M1 alert upgrades 119 guidance before request leaves polling state')
    detail=expect(request('GET','/api/consultations/'+str(pending['session_id']),access=token))
    check([m['sender'] for m in detail['messages']]==['USER','AI'],'checked answer visible in history')

    other,other_token=account(); pending=ask(other_token); wait_answer(pending['check_id'])
    m1,triage_task=take('out-m1','TRIAGE'); m1.post_result(triage_task['task_id'],triage('out-m1',False))
    cli,task=take('out-worker','ANSWER')
    check(task['emergency']['alert'] is False and set(task['emergency']['probs'])=={'IMMEDIATE_119','URGENT_CARE','GENERAL'},'stored M1 context forwarded with ANSWER')
    cli.post_result(task['task_id'],answer('out-worker',task,'OUT'))
    result=view(other_token,task['check_id'])
    check(result['scope']=='OUT' and result['inspection']['performed'] is False and result['inspection']['reason']=='OUT_OF_SCOPE'
          and result['sentences'][0]['risk'] is None and result['sentences'][0]['evidence'] is None,'OUT stays uninspected with NULL risk/evidence')
    check(sql('SELECT M2_RISK_TYPE IS NULL,M2_SCORE IS NULL,IS_CLAIM IS NULL,RISK_PROBS IS NULL,FLAGGED IS NULL FROM CHECK_SENTENCE WHERE CHECK_ID='+quote(task['check_id']))=='1\t1\t1\t1\t1','OUT nullable DB mapping')

    early,early_token=account(); pending=ask(early_token)
    m1,t=take('early-m1','TRIAGE'); m1.post_result(t['task_id'],triage('early-m1'))
    wait_answer(pending['check_id']); cli,task=take('early-answer','ANSWER')
    check(task['emergency']['alert'] is True,'M1 alert does not suppress ANSWER work')
    b=answer('early-answer',task); b['combined_flag']=True
    cli.post_result(task['task_id'],b)
    check(view(early_token,task['check_id'])['combined_flag'] is True,'combined warning stored independently of M2 probabilities')

    revoked,revoked_token=account(); pending=ask(revoked_token)
    expect(request('PUT','/api/users/me',dict(save_history=False),revoked_token))
    wait_answer(pending['check_id']); cli,task=take('revoked-answer','ANSWER')
    check(sql('SELECT ANSWER_MASKED IS NULL FROM CHECK_REQUEST WHERE CHECK_ID='+quote(task['check_id']))=='1'
          and sql('SELECT PAYLOAD IS NULL FROM CHECK_TASK WHERE TASK_ID='+str(task['task_id']))=='1','consent revoked during generation prevents answer persistence')
    cli.post_result(task['task_id'],answer('revoked-answer',task,'OUT'))
    cli,t=take('revoked-triage','TRIAGE'); cli.post_result(t['task_id'],triage('revoked-triage',False))

    private,private_token=account(False); pending=ask(private_token); wait_answer(pending['check_id'])
    cli,task=take('private-answer','ANSWER'); cli.post_result(task['task_id'],answer('private-answer',task,'OUT'))
    check(view(private_token,task['check_id'])['answer']==task['answer'],'nonconsenting checked answer served from temporary memory')
    check(sql('SELECT COUNT(*) FROM CONSULT_SESSION WHERE USER_ID='+str(private))=='0'
          and sql('SELECT QUESTION_MASKED IS NULL,ANSWER_MASKED IS NULL FROM CHECK_REQUEST WHERE CHECK_ID='+quote(task['check_id']))=='1\t1'
          and sql('SELECT COUNT(*) FROM CHECK_TASK WHERE CHECK_ID='+quote(task['check_id'])+' AND PAYLOAD IS NOT NULL')=='0','nonconsenting text absent from all durable input/answer fields')
    late,t=take('private-triage','TRIAGE'); late.post_result(t['task_id'],triage('private-triage',False))

    failed,failed_token=account(); pending=ask(failed_token); wait_answer(pending['check_id'])
    cli,task=take('failed-answer','ANSWER')
    cli.post_result(task['task_id'],dict(worker_id='failed-answer',error_code='943',message='SYNTHETIC_DO_NOT_STORE'))
    check(view(failed_token,task['check_id'])['answer'] is None,'uninspected failed answer withheld in ordinary mode')
    check(sql("SELECT COUNT(*) FROM CHECK_TASK WHERE RESULT_META LIKE '%SYNTHETIC_DO_NOT_STORE%'")=='0','worker free-form error message not persisted')
    detail=expect(request('GET','/api/consultations/'+str(pending['session_id']),access=failed_token))
    check(all(m['sender']!='AI' for m in detail['messages']),'failed answer withheld in history')
    cli,t=take('failed-triage','TRIAGE'); cli.post_result(t['task_id'],dict(worker_id='failed-triage',error_code='941'))

    deleted,deleted_token=account(); pending=ask(deleted_token); wait_answer(pending['check_id'])
    cli,task=take('delete-answer','ANSWER')
    expect(request('DELETE','/api/consultations/'+str(pending['session_id']),access=deleted_token))
    expect(request('POST',f"/internal/check-tasks/{task['task_id']}/results",answer('delete-answer',task,'OUT'),internal=True),409,711)
    check(sql('SELECT ANSWER_MASKED IS NULL,USER_ID IS NULL FROM CHECK_REQUEST WHERE CHECK_ID='+quote(task['check_id']))=='1\t1','deletion clears generated text and blocks late ANSWER')

    withdrawn,withdrawn_token=account(False); pending=ask(withdrawn_token); wait_answer(pending['check_id'])
    cli,task=take('withdraw-answer','ANSWER')
    expect(request('DELETE','/api/users/me',dict(password=PASSWORD),withdrawn_token))
    expect(request('POST',f"/internal/check-tasks/{task['task_id']}/results",answer('withdraw-answer',task,'OUT'),internal=True),409,711)
    check(True,'withdrawal clears transient inputs and blocks late results')

    cleared,cleared_token=account(False); pending=ask(cleared_token); wait_answer(pending['check_id'])
    cli,task=take('clear-unsaved','ANSWER')
    expect(request('DELETE','/api/consultations?confirm=true',access=cleared_token))
    expect(request('POST',f"/internal/check-tasks/{task['task_id']}/results",answer('clear-unsaved',task,'OUT'),internal=True),409,711)
    check(sql('SELECT USER_ID IS NULL FROM CHECK_REQUEST WHERE CHECK_ID='+quote(task['check_id']))=='1','delete-all also invalidates in-flight nonconsenting work')

    lost,lost_token=account(False); pending=ask(lost_token); wait_answer(pending['check_id'])
    return pending['check_id']


def production_fingerprint():
    names=sql("SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() ORDER BY TABLE_NAME",'guardrail').splitlines()
    return sql('CHECKSUM TABLE '+','.join('`'+n+'`' for n in names)+' EXTENDED;','guardrail')


if __name__=='__main__':
    before=production_fingerprint()
    try:
        check(sql("SELECT COUNT(*) FROM information_schema.SCHEMATA WHERE SCHEMA_NAME="+quote(DATABASE),'guardrail')=='0','isolated DB name is unused')
        sql('CREATE DATABASE `'+DATABASE+'` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;','guardrail'); database_created=True
        sql('CREATE USER '+quote(DBUSER)+"@'%' IDENTIFIED BY "+quote(SECRET)+';','guardrail'); user_created=True
        sql('GRANT ALL PRIVILEGES ON `'+DATABASE+'`.* TO '+quote(DBUSER)+"@'%';",'guardrail')
        schema=(ROOT/'backend/src/main/resources/schema.sql').read_text()
        check(schema.count('USE `guardrail`;')==1,'fresh schema database selection is explicit')
        sql(schema.replace('USE `guardrail`;','USE `'+DATABASE+'`;'))
        run_server(False); phase_a()
        run_server(True); lost=phase_b()
        run_server(True)
        wait_for(lambda:sql('SELECT STATUS FROM CHECK_REQUEST WHERE CHECK_ID='+quote(lost))=='FAILED','volatile input loss after restart')
        check(sql('SELECT COUNT(*) FROM CHECK_TASK WHERE CHECK_ID='+quote(lost)+" AND STATUS IN ('QUEUED','LEASED')")=='0','restart cannot recreate nonconsenting input; pending tasks fail closed')
        check(sql('SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE()')=='249'
              and sql('SELECT COUNT(*) FROM information_schema.REFERENTIAL_CONSTRAINTS WHERE CONSTRAINT_SCHEMA=DATABASE()')=='40','isolated schema unchanged: 249 columns / 40 FKs')
        print('SUCCESS: '+str(ASSERTIONS)+' isolated integration assertions; actual team ApiClient used; no OpenAI calls.',flush=True)
    finally:
        if container_created: subprocess.run(['docker','rm','--force',CONTAINER],stdout=subprocess.DEVNULL,check=True)
        if database_created: sql('DROP DATABASE `'+DATABASE+'`;','guardrail')
        if user_created: sql('DROP USER '+quote(DBUSER)+"@'%';",'guardrail')
        shutil.rmtree(TEMP)
        check(production_fingerprint()==before,'development DB original table checksums unchanged; isolated resources removed')
