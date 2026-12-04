#!/usr/bin/env python3
"""PASTE/auth/chat regression in an isolated DB, using the existing HTTP harness and team ApiClient.
No real models/medical evidence or OpenAI calls. Never writes fixtures to the development DB.
"""
import os
import shutil
import subprocess
from datetime import datetime, timezone, timedelta
import worker_integration as w


def paste(token,question='가상 검증 질문',answer='검증용 답변입니다. 😀',source='가상 AI'):
    body=dict(answer=answer,source_ai=source)
    if question is not None: body['question']=question
    return w.expect(w.request('POST','/api/paste-checks',body,token),202,202)


def no_llm():
    r=subprocess.run(['docker','exec',w.CONTAINER,'test','!','-e','/tmp/guardrail-llm-called'],capture_output=True)
    w.check(r.returncode==0,'paste route never called the instrumented LLM client')


def disabled_and_regression():
    w.run_server(False,enabled=False,forbid_llm=True)
    for method,path,body in [('POST','/api/paste-checks',dict(answer='검증용 답변')),('GET','/api/paste-checks',None),
                             ('DELETE','/api/paste-checks?confirm=true',None)]:
        w.expect(w.request(method,path,body),401,607)
    owner,token=w.account(); other,other_token=w.account(); private,private_token=w.account(False)
    for index,body in enumerate([{},{'answer':''},{'answer':' \n'},{'answer':'가'*5001},{'answer':'답변','question':'가'*1001},
                 {'answer':'답변','source_ai':'x'*51},{'answer':123},{'answer':'답변','unexpected':True}]):
        response=w.request('POST','/api/paste-checks',body,token)
        w.check(response[0]==400 and response[1].get('result_code')==601,
                'invalid input case '+str(index)+' HTTP '+str(response[0])+' code '+str(response[1].get('result_code')))
    accepted=paste(token,'제 이름은 김가온입니다. 숨을 못 쉬어요','가상 답변 test@example.invalid 010-0000-0000')
    check=accepted['check_id']; quoted=w.quote(check)
    result=w.view(token,check)
    w.check(result['status']=='FAILED' and result['inspection']['reason']=='WORKER_NOT_CONNECTED'
            and result['answer'] is None and result['emergency']['level']=='IMMEDIATE_119','worker-disabled result is unchecked with independent 119 guidance')
    stored=w.sql('SELECT QUESTION_MASKED,ANSWER_MASKED FROM CHECK_REQUEST WHERE CHECK_ID='+quoted)
    w.check('김가온' not in stored and '010-0000-0000' not in stored and 'test@example.invalid' not in stored,'both persisted inputs are masked')
    w.check(w.sql('SELECT COUNT(*) FROM CONSULT_SESSION')=='0' and w.sql('SELECT COUNT(*) FROM CONSULT_MESSAGE')=='0','paste never creates consultation sessions or messages')
    w.expect(w.request('GET','/api/checks/'+check,access=other_token),403,609)
    w.expect(w.request('DELETE','/api/paste-checks/'+check,access=other_token),403,609)
    w.expect(w.request('GET','/api/paste-checks?page=-1',access=token),400,601)
    w.expect(w.request('DELETE','/api/paste-checks',access=token),400,601)
    records=w.expect(w.request('GET','/api/paste-checks',access=token))['checks']
    w.check(len(records)==1,'saved paste history is separate and paginated')
    w.check(abs((datetime.now(timezone(timedelta(hours=9)))-datetime.fromisoformat(records[0]['requested_at'])).total_seconds())<30,'paste timestamps use the same Asia/Seoul convention as consultations')
    p=paste(private_token,None,'가상 답변','가상 AI')
    w.check(w.sql('SELECT QUESTION_MASKED IS NULL,ANSWER_MASKED IS NULL,SOURCE_AI IS NULL FROM CHECK_REQUEST WHERE CHECK_ID='+w.quote(p['check_id']))=='1\t1\t1','nonconsenting input/source are never permanently stored')
    w.check(not w.expect(w.request('GET','/api/paste-checks',access=private_token))['checks'],'nonconsenting requests do not become saved history')
    w.check(w.sql("SELECT COUNT(*) FROM CHECK_TASK WHERE STATUS IN ('QUEUED','LEASED') OR PAYLOAD IS NOT NULL")=='0','disabled worker creates no queued work or retained payload')
    w.expect(w.request('PUT','/api/users/me',dict(save_history=False),token))
    w.check(len(w.expect(w.request('GET','/api/paste-checks',access=token))['checks'])==1,'consent revocation preserves previously consented paste records')
    w.expect(w.request('DELETE','/api/consultations?confirm=true',access=token))
    w.check(w.sql('SELECT USER_ID FROM CHECK_REQUEST WHERE CHECK_ID='+quoted)==str(owner),'chat delete-all does not delete paste history')
    w.expect(w.request('DELETE','/api/paste-checks/'+check,access=token))
    w.check(w.sql('SELECT USER_ID IS NULL,QUESTION_MASKED IS NULL,ANSWER_MASKED IS NULL,SOURCE_AI IS NULL FROM CHECK_REQUEST WHERE CHECK_ID='+quoted)=='1\t1\t1\t1','paste deletion anonymizes text and owner but retains statistics rows')
    no_llm()

    # Existing auth/chat suites run against THIS isolated DB/server; no production fixture writes.
    import auth_integration as auth
    import consultation_integration as chat
    auth.BASE=w.BASE
    auth.db=lambda statement: w.sql(statement).splitlines()
    try: auth.run()
    finally: auth.cleanup()
    print('AUTH_REGRESSION_ASSERTIONS='+str(auth.COUNT),flush=True)
    try: chat.run()
    finally: chat.own_cleanup()
    print('CHAT_REGRESSION_ASSERTIONS='+str(chat.COUNT),flush=True)
    no_llm()


def enabled():
    # Enable only the isolated test server. Real development WORKER_ENABLED remains false.
    w.run_server(True,forbid_llm=True)
    owner,token=w.account(); w.fixtures(owner)
    absent=paste(token,None,'숨을 못 쉬어요')
    w.check(absent['inspection']['reason']=='QUESTIONLESS_WORKER_UNSUPPORTED' and absent['emergency']['level']=='IMMEDIATE_119',
            'questionless input retains rules and explicitly reports current worker incompatibility')
    w.check(w.sql('SELECT COUNT(*) FROM CHECK_TASK WHERE CHECK_ID='+w.quote(absent['check_id'])+" AND TASK_TYPE='TRIAGE'")=='0','no invented question or TRIAGE for answer-only input')
    accepted=paste(token,'가상 질문 010-0000-0000','검증용 답변입니다. 😀 test@example.invalid')
    cid=accepted['check_id']
    w.check(accepted['status']=='RUNNING','paste accepted asynchronously')
    w.check(w.sql('SELECT COUNT(DISTINCT TASK_TYPE),COUNT(*) FROM CHECK_TASK WHERE CHECK_ID='+w.quote(cid))=='2\t2','one TRIAGE and one ANSWER only')
    a,task=w.take('paste-answer','ANSWER')
    w.check(task['source_type']=='PASTE' and '010-0000-0000' not in task['question'] and 'test@example.invalid' not in task['answer'],'unchanged ApiClient receives PASTE with masked inputs')
    a.post_result(task['task_id'],w.answer('paste-answer',task))
    w.expect(w.request('POST',f"/internal/check-tasks/{task['task_id']}/results",w.answer('paste-answer',task),internal=True),409,711)
    partial=w.view(token,cid)
    w.check(partial['status']=='RUNNING' and partial['processing']['answer']=='DONE','ANSWER-first result still polls for late M1')
    t,triage=w.take('paste-triage','TRIAGE'); t.post_result(triage['task_id'],w.triage('paste-triage'))
    result=w.view(token,cid)
    w.check(result['status']=='DONE' and result['emergency']['alert'] and result['source_type']=='PASTE'
            and result['sentences'][0]['evidence']['items'][0]['score']==21.4,'late M1 and M2/BM25 saved and read through existing public API')
    w.check(result['answer']==task['answer'] and result['sentences'][0]['end']==len(result['answer'].encode('utf-16-le'))//2,'public answer and UTF16 offsets use the same masked text')
    w.check(w.sql('SELECT COUNT(*) FROM CHECK_TASK WHERE CHECK_ID='+w.quote(cid)+' AND PAYLOAD IS NOT NULL')=='0','completed tasks remove input PAYLOAD')
    out=paste(token)
    t,task=w.take('out-triage','TRIAGE'); t.post_result(task['task_id'],w.triage('out-triage',False))
    a,task=w.take('out-answer','ANSWER'); a.post_result(task['task_id'],w.answer('out-answer',task,'OUT'))
    result=w.view(token,out['check_id'])
    w.check(result['scope']=='OUT' and result['inspection']['performed'] is False and result['sentences'][0]['risk'] is None,'TRIAGE-first OUT has no M2 probabilities and is not safe')

    unsaved,ut=w.account(False)
    private=paste(ut); private_id=private['check_id']
    w.check(w.sql('SELECT QUESTION_MASKED IS NULL,ANSWER_MASKED IS NULL FROM CHECK_REQUEST WHERE CHECK_ID='+w.quote(private_id))=='1\t1'
            and w.sql('SELECT COUNT(*) FROM CHECK_TASK WHERE CHECK_ID='+w.quote(private_id)+' AND PAYLOAD IS NOT NULL')=='0','active nonconsenting work stays in bounded memory only')
    t,task=w.take('private-triage','TRIAGE'); t.post_result(task['task_id'],w.triage('private-triage',False))
    a,task=w.take('private-answer','ANSWER'); a.post_result(task['task_id'],w.answer('private-answer',task,'OUT'))
    w.check(w.view(ut,private_id)['answer']==task['answer'],'nonconsenting completed answer can be read temporarily without DB text')
    failed=paste(token)
    t,task=w.take('fail-triage','TRIAGE'); t.post_result(task['task_id'],w.triage('fail-triage',False))
    a,task=w.take('fail-answer','ANSWER'); a.post_result(task['task_id'],dict(worker_id='fail-answer',error_code='707'))
    w.check(w.view(token,failed['check_id'])['inspection']['reason']=='WORKER_FAILED','worker failure is distinct from OUT')

    for operation in ['delete','withdraw','delete-chat-only']:
        _,access=w.account(False)
        p=paste(access); t,task=w.take('cancel-'+operation,'TRIAGE')
        if operation=='delete': w.expect(w.request('DELETE','/api/paste-checks/'+p['check_id'],access=access))
        elif operation=='withdraw': w.expect(w.request('DELETE','/api/users/me',dict(password=w.PASSWORD),access))
        else:
            w.expect(w.request('DELETE','/api/consultations?confirm=true',access=access))
            t.post_result(task['task_id'],w.triage('cancel-'+operation,False))
            a,task=w.take('surviving-paste','ANSWER'); a.post_result(task['task_id'],w.answer('surviving-paste',task,'OUT'))
            w.check(w.view(access,p['check_id'])['status']=='DONE','chat cleanup preserves even transient paste work')
            continue
        w.expect(w.request('POST',f"/internal/check-tasks/{task['task_id']}/results",w.triage('cancel-'+operation),internal=True),409,711)
        w.check(w.sql('SELECT COUNT(*) FROM CHECK_TASK WHERE CHECK_ID='+w.quote(p['check_id'])+' AND PAYLOAD IS NOT NULL')=='0','deleted/withdrawn checks cannot restore input on late results')
    w.expect(w.request('DELETE','/api/paste-checks?confirm=true',access=token))
    w.check(not w.expect(w.request('GET','/api/paste-checks',access=token))['checks'],'confirmed bulk paste deletion works')
    no_llm()


if __name__=='__main__':
    before=w.production_fingerprint()
    try:
        w.sql('CREATE DATABASE `'+w.DATABASE+'` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;','guardrail'); w.database_created=True
        w.sql('CREATE USER '+w.quote(w.DBUSER)+"@'%' IDENTIFIED BY "+w.quote(w.SECRET)+';','guardrail'); w.user_created=True
        w.sql('GRANT ALL PRIVILEGES ON `'+w.DATABASE+'`.* TO '+w.quote(w.DBUSER)+"@'%';",'guardrail')
        w.sql((w.ROOT/'backend/src/main/resources/schema.sql').read_text().replace('USE `guardrail`;','USE `'+w.DATABASE+'`;'))
        disabled_and_regression(); enabled()
        w.check(w.sql('SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE()')=='249'
                and w.sql('SELECT COUNT(*) FROM information_schema.REFERENTIAL_CONSTRAINTS WHERE CONSTRAINT_SCHEMA=DATABASE()')=='40','249 columns and 40 FKs unchanged')
        print('SUCCESS: '+str(w.ASSERTIONS)+' paste integration assertions plus auth/chat regression; no OpenAI.',flush=True)
    finally:
        if w.container_created: subprocess.run(['docker','rm','--force',w.CONTAINER],stdout=subprocess.DEVNULL,check=True)
        if w.database_created: w.sql('DROP DATABASE `'+w.DATABASE+'`;','guardrail')
        if w.user_created: w.sql('DROP USER '+w.quote(w.DBUSER)+"@'%';",'guardrail')
        shutil.rmtree(w.TEMP)
        w.check(w.production_fingerprint()==before,'development DB checksums unchanged; isolated resources removed')
