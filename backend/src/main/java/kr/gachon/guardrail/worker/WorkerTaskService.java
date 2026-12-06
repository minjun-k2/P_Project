package kr.gachon.guardrail.worker;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Timestamp;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.util.*;
import java.util.concurrent.ConcurrentHashMap;
import kr.gachon.guardrail.common.ApiError;
import kr.gachon.guardrail.common.ApiException;
import kr.gachon.guardrail.common.ApiResponse;
import kr.gachon.guardrail.preprocessing.TextMasker;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;
import org.springframework.transaction.support.TransactionTemplate;

/** Backend queue/result coordinator, not a model engine. Lock order: account -> request -> task. */
@Service
public class WorkerTaskService {
    public static final String PRODUCER="worker-pipeline-1";
    private final JdbcTemplate jdbc;
    private final ObjectMapper json;
    private final TextMasker masker;
    private final WorkerSettings settings;
    private final WorkerResultValidator validator;
    private final TransactionTemplate transaction;
    private final Map<String,VolatileText> texts=new ConcurrentHashMap<>();
    private record VolatileText(long owner,String question,String answer,long expires) {
        @Override public String toString() { return "VolatileText[redacted]"; }
    }
    public WorkerTaskService(JdbcTemplate jdbc,ObjectMapper json,TextMasker masker,WorkerSettings settings,
                             WorkerResultValidator validator,PlatformTransactionManager manager) {
        this.jdbc=jdbc; this.json=json; this.masker=masker; this.settings=settings; this.validator=validator;
        transaction=new TransactionTemplate(manager);
        transaction.setPropagationBehavior(TransactionDefinition.PROPAGATION_REQUIRES_NEW);
        transaction.setIsolationLevel(TransactionDefinition.ISOLATION_READ_COMMITTED);
    }
    public boolean active() { return settings.active(); }
    public boolean managed(String id) {
        return jdbc.queryForObject("SELECT COUNT(*) FROM CHECK_REQUEST WHERE CHECK_ID=? AND RULE_HIT IS NOT NULL",Integer.class,id)>0;
    }
    public boolean busy(long owner) {
        return active() && jdbc.queryForObject("SELECT COUNT(*) FROM CHECK_REQUEST WHERE USER_ID=? AND RULE_HIT IS NOT NULL AND STATUS='RUNNING'",Integer.class,owner)>0;
    }

    /** Called once under the owning account lock. External answers never enter LLM generation. */
    public void startPaste(String id,long owner,boolean save,kr.gachon.guardrail.paste.PastePreprocessor.Input input) {
        lockRequest(id);
        if(jdbc.queryForObject("SELECT COUNT(*) FROM CHECK_TASK WHERE CHECK_ID=?",Integer.class,id)!=0)
            throw new ApiException(ApiError.WORKER_STALE);
        String reason=!input.forward()?"MASKING_FAILED":!active()?"WORKER_NOT_CONNECTED":input.question()==null?"QUESTIONLESS_WORKER_UNSUPPORTED":"WORKER_PENDING";
        boolean queue="WORKER_PENDING".equals(reason);
        if(queue) {
            synchronized(texts) {
                texts.entrySet().removeIf(e -> e.getValue().expires<System.currentTimeMillis());
                if(texts.size()>=256) throw new ApiException(ApiError.RATE_LIMIT);
                texts.put(id,new VolatileText(owner,input.question(),input.answer(),System.currentTimeMillis()+300_000));
            }
            afterRollback(() -> texts.remove(id));
        }
        var meta=json.createObjectNode().put("producer",PRODUCER).put("reason",reason).put("ephemeral",!save);
        var rules=meta.putArray("rule_ids"); input.emergency().ruleIds().forEach(rules::add);
        if(input.question()!=null) insertPasteTask(id,"TRIAGE",queue,save?Map.of("question",input.question()):null,meta);
        insertPasteTask(id,"ANSWER",queue,save && queue?Map.of("question",input.question(),"answer",input.answer()):null,meta);
        jdbc.update("UPDATE CHECK_REQUEST SET STATUS=?,COMPLETED_AT=? WHERE CHECK_ID=?",queue?"RUNNING":"FAILED",queue?null:now(),id);
    }
    private void insertPasteTask(String id,String type,boolean queue,Object payload,JsonNode meta) {
        jdbc.update("INSERT INTO CHECK_TASK(CHECK_ID,TASK_TYPE,STATUS,PAYLOAD,RESULT_META,ATTEMPTS,CREATED_AT) VALUES(?,?,?,?,?,0,?)",
                id,type,queue?"QUEUED":"FAILED",queue && payload!=null?encode(payload):null,encode(meta),now());
    }

    /** Caller already holds the account transaction. Private input is never persisted without consent. */
    public void start(String id,long owner,boolean save,String masked,boolean ruleHit) {
        synchronized(texts) {
            texts.entrySet().removeIf(e -> e.getValue().expires<System.currentTimeMillis());
            if(texts.size()>=256) throw new ApiException(ApiError.RATE_LIMIT);
            texts.put(id,new VolatileText(owner,masked,null,System.currentTimeMillis()+300_000));
        }
        afterRollback(() -> texts.remove(id));
        Map<String,Object> row=lockRequest(id);
        Map<String,Object> task=triage(id);
        ObjectNode meta=object(task.get("PAYLOAD"));
        meta.put("producer",PRODUCER).put("llm_state","PENDING").put("llm_reason","LLM_GENERATING")
                .put("reason","WORKER_PENDING").put("ephemeral",!save);
        jdbc.update("UPDATE CHECK_REQUEST SET RULE_HIT=?,STATUS='RUNNING',FINAL_GRADE=NULL,COMPLETED_AT=NULL WHERE CHECK_ID=?",ruleHit,id);
        jdbc.update("UPDATE CHECK_TASK SET STATUS='QUEUED',PAYLOAD=?,RESULT_META=? WHERE TASK_ID=?",
                save?encode(Map.of("question",masked)):null,encode(meta),task.get("TASK_ID"));
    }

    public void generationStarted(String id,String metadata) {
        lockRequest(id); var task=triage(id); var meta=object(task.get("RESULT_META"));
        meta.put("llm_state","PENDING").put("llm_reason","LLM_GENERATING");
        saveMeta(task,meta); refresh(id);
    }
    public void generationUnavailable(String id,String metadata) {
        lockRequest(id); var task=triage(id); var meta=object(task.get("RESULT_META"));
        meta.put("llm_state","UNAVAILABLE").put("llm_reason",object(metadata).path("reason").asText("LLM_INTERRUPTED"));
        saveMeta(task,meta); refresh(id); trim(id);
    }

    public boolean finishGeneration(String id,long owner,String answer,String model,String metadata,boolean save) {
        Map<String,Object> row=lockRequest(id);
        if(!Long.valueOf(owner).equals(((Number)row.get("USER_ID")).longValue())) return false;
        var t=triage(id); var meta=object(t.get("RESULT_META"));
        if(!"PENDING".equals(meta.path("llm_state").asText())) return false;
        String reason=object(metadata).path("reason").asText("LLM_INTERRUPTED");
        if(answer==null) {
            meta.put("llm_state","UNAVAILABLE").put("llm_reason",reason); saveMeta(t,meta); refresh(id); trim(id); return true;
        }
        String question=question(row);
        if(question==null) { generationUnavailable(id,"{\"reason\":\"CONTEXT_MASKING_FAILED\"}"); return false; }
        // Remask before queuing. Never hand the raw provider response or stale context to a worker.
        question=masker.mask(question).text(); answer=masker.mask(answer).text();
        texts.put(id,new VolatileText(owner,question,save?null:answer,System.currentTimeMillis()+300_000));
        afterRollback(() -> texts.remove(id)); // Never restore transient text after a deletion/rollback race.
        jdbc.update("UPDATE CHECK_REQUEST SET ANSWER_MASKED=?,SOURCE_AI=? WHERE CHECK_ID=?",save?answer:null,model,id);
        meta.put("llm_state","ANSWER").put("llm_reason","LLM_GENERATED"); saveMeta(t,meta);
        var answerMeta=json.createObjectNode().put("producer",PRODUCER).put("ephemeral",!save).put("reason","WORKER_PENDING");
        jdbc.update("INSERT INTO CHECK_TASK(CHECK_ID,TASK_TYPE,STATUS,PAYLOAD,RESULT_META,ATTEMPTS,CREATED_AT) VALUES(?,'ANSWER','QUEUED',?,?,0,?)",
                id,save?encode(Map.of("question",question,"answer",answer)):null,encode(answerMeta),now());
        if(save && row.get("MESSAGE_ID")!=null) {
            // Persist in conversation order, but history/result queries withhold it until ANSWER succeeds.
            jdbc.update("""
                INSERT INTO CONSULT_MESSAGE(SESSION_ID,SENDER,CONTENT_MASKED,LLM_NAME,CREATED_AT)
                SELECT SESSION_ID,'AI',?,?,? FROM CONSULT_MESSAGE WHERE MESSAGE_ID=?
                """,answer,model,now(),row.get("MESSAGE_ID"));
        }
        refresh(id); return true;
    }

    public Map<String,Object> claim(String worker,Set<String> types) {
        // Commit registration before taking task locks; avoids worker-row/task-row lock inversion.
        jdbc.update("""
            INSERT INTO WORKER_STATUS(WORKER_ID,HOST,VERSIONS,LAST_HEARTBEAT_AT) VALUES(?,'internal-api','{}',?)
            ON DUPLICATE KEY UPDATE LAST_HEARTBEAT_AT=VALUES(LAST_HEARTBEAT_AT)
            """,worker,now());
        return transaction.execute(status -> {
            for(String type:List.of("TRIAGE","ANSWER")) {
                if(!types.contains(type)) continue;
                var matches=jdbc.queryForList("SELECT * FROM CHECK_TASK WHERE STATUS='QUEUED' AND TASK_TYPE=? AND ATTEMPTS<3 AND JSON_UNQUOTE(JSON_EXTRACT(RESULT_META,'$.producer'))=? ORDER BY TASK_ID LIMIT 1 FOR UPDATE SKIP LOCKED",type,PRODUCER);
                if(matches.isEmpty()) continue;
                var task=matches.get(0); String id=(String)task.get("CHECK_ID");
                var request=jdbc.queryForMap("SELECT * FROM CHECK_REQUEST WHERE CHECK_ID=?",id);
                var input=input(task,id); String q=text(input,"question"),a=text(input,"answer");
                if(request.get("USER_ID")==null || q==null || ("ANSWER".equals(type)&&a==null)) {
                    var meta=object(task.get("RESULT_META")).put("reason","TRANSIENT_INPUT_UNAVAILABLE");
                    jdbc.update("UPDATE CHECK_TASK SET STATUS='FAILED',PAYLOAD=NULL,RESULT_META=? WHERE TASK_ID=?",encode(meta),task.get("TASK_ID"));
                    continue;
                }
                var meta=object(task.get("RESULT_META")); var leases=meta.withArray("leased_workers");
                leases.add(worker); // at most 3 attempts; allows the agreed first late result from a past lease.
                jdbc.update("UPDATE CHECK_TASK SET STATUS='LEASED',WORKER_ID=?,LEASED_AT=?,ATTEMPTS=ATTEMPTS+1,RESULT_META=? WHERE TASK_ID=?",
                        worker,now(),encode(meta),task.get("TASK_ID"));
                var result=ApiResponse.ok("task_id",task.get("TASK_ID"),"check_id",id,"type",type,
                        "question",q,"answer",a,"source_type",request.get("SOURCE_TYPE"),"lease_seconds",30);
                if("ANSWER".equals(type)) {
                    JsonNode emergency=node(request.get("EMERGENCY_RESULT"));
                    result.put("emergency",emergency.isObject()?Map.of("probs",emergency.path("probs"),"alert",emergency.path("alert")):null);
                    result.put("rule_hit",truth(request.get("RULE_HIT")));
                }
                return result;
            }
            return null;
        });
    }

    public void complete(long taskId,JsonNode body) {
        transaction.executeWithoutResult(status -> {
            var references=jdbc.queryForList("SELECT CHECK_ID FROM CHECK_TASK WHERE TASK_ID=?",taskId);
            if(references.isEmpty()) throw new ApiException(ApiError.NOT_FOUND);
            String id=(String)references.get(0).get("CHECK_ID"); var request=lockRequest(id);
            var task=jdbc.queryForMap("SELECT * FROM CHECK_TASK WHERE TASK_ID=? FOR UPDATE",taskId);
            if(!Set.of("QUEUED","LEASED").contains(task.get("STATUS"))) throw new ApiException(ApiError.WORKER_STALE);
            var meta=object(task.get("RESULT_META"));
            String worker=body.path("worker_id").asText("");
            boolean leased=false; for(var old:meta.path("leased_workers")) leased|=worker.equals(old.asText());
            WorkerResultValidator.require(leased);
            String type=(String)task.get("TASK_TYPE"); var input=input(task,id);
            validator.validate(body,type,text(input,"answer"));
            if(!body.has("error_code")) {
                var versions=body.path("model_versions");
                versions.fields().forEachRemaining(e -> WorkerResultValidator.require(jdbc.queryForObject(
                        "SELECT COUNT(*) FROM MODEL_VERSION WHERE VERSION_ID=? AND MODEL_NAME=?",Integer.class,e.getValue().longValue(),e.getKey())==1));
                if("TRIAGE".equals(type)) {
                    storeEmergency(id,body);
                } else {
                    validateEvidence(body);
                    if(truth(request.get("RULE_HIT")) && !body.path("care_advice").booleanValue())
                        WorkerResultValidator.require(body.path("combined_flag").booleanValue());
                    storeAnswer(id,body);
                    // lockRequest serializes TRIAGE/ANSWER. A rerun only fills a missing M1 result.
                    if(body.has("emergency") && request.get("EMERGENCY_RESULT")==null) storeEmergency(id,body);
                }
                jdbc.update("UPDATE WORKER_STATUS SET VERSIONS=JSON_MERGE_PATCH(VERSIONS,?),LAST_HEARTBEAT_AT=? WHERE WORKER_ID=?",encode(versions),now(),worker);
                meta.put("reason",type+"_DONE").put("latency_ms",body.path("latency_ms").intValue());
            } else meta.put("reason",type+"_FAILED").put("error_code",body.path("error_code").asText());
            jdbc.update("UPDATE CHECK_TASK SET STATUS=?,PAYLOAD=NULL,RESULT_META=?,WORKER_ID=?,LEASED_AT=NULL WHERE TASK_ID=?",
                    body.has("error_code")?"FAILED":"DONE",encode(meta),worker,taskId);
            refresh(id);
            afterCommit(() -> trim(id));
        });
    }

    private void storeEmergency(String id,JsonNode body) {
        var emergency=body.path("emergency");
        jdbc.update("UPDATE CHECK_REQUEST SET EMERGENCY_RESULT=?,M1_VERSION_ID=?,WORKER_ID=?,LATENCY_MS=? WHERE CHECK_ID=?",
                encode(emergency),body.path("model_versions").path("M1").longValue(),body.path("worker_id").asText(),body.path("latency_ms").intValue(),id);
        // A later non-alert TRIAGE may update model probabilities, but cannot revoke earlier guidance.
        if(emergency.path("alert").booleanValue()) jdbc.update("UPDATE CHECK_REQUEST SET EMERGENCY_LEVEL='IMMEDIATE_119',EMERGENCY_BY=IF(RULE_HIT=1,'RULE','MODEL') WHERE CHECK_ID=?",id);
    }

    private void validateEvidence(JsonNode body) {
        long version=body.path("model_versions").path("IDX").longValue();
        for(var sentence:body.path("sentences")) for(var item:sentence.path("evidence").path("items")) {
            WorkerResultValidator.require(jdbc.queryForObject("""
                SELECT COUNT(*) FROM EVIDENCE_DOC e JOIN EVIDENCE_DOCUMENT d ON d.DOCUMENT_ID=e.DOC_ID
                WHERE e.EVIDENCE_ID=? AND d.INDEXED_VERSION_ID=?
                """,Integer.class,item.path("evidence_id").asText(),version)==1);
        }
    }

    private void storeAnswer(String id,JsonNode body) {
        WorkerResultValidator.require(jdbc.queryForObject("SELECT COUNT(*) FROM CHECK_SENTENCE WHERE CHECK_ID=?",Integer.class,id)==0);
        for(var sentence:body.path("sentences")) {
            var risk=sentence.path("risk"); var evidence=sentence.path("evidence");
            jdbc.update("""
                INSERT INTO CHECK_SENTENCE(CHECK_ID,SENTENCE_INDEX,START_OFFSET,END_OFFSET,M2_RISK_TYPE,M2_SCORE,
                    IS_CLAIM,M3_VERDICT,PROB_SUPPORT,PROB_CONTRADICT,PROB_NOT_FOUND,RISK_PROBS,FLAGGED,CARE_ADVICE)
                VALUES(?,?,?,?,?,?,NULL,?,?,?,?,?,?,?)
                """,id,sentence.path("index").intValue(),sentence.path("start").intValue(),sentence.path("end").intValue(),
                    text(risk,"top"),risk.isObject()?risk.path("probs").path(risk.path("top").asText()).decimalValue():null,
                    text(evidence,"verdict"),decimal(evidence.path("probs"),"SUPPORT"),decimal(evidence.path("probs"),"CONTRADICT"),decimal(evidence.path("probs"),"NOT_FOUND"),
                    risk.isObject()?encode(risk.path("probs")):null,risk.isObject()?risk.path("flagged").booleanValue():null,sentence.path("care_advice").booleanValue());
            int rank=0;
            for(var item:evidence.path("items")) jdbc.update("INSERT INTO CHECK_EVIDENCE(CHECK_ID,SENTENCE_INDEX,RANK_NO,EVIDENCE_ID,SIMILARITY,VERDICT) VALUES(?,?,?,?,?,NULL)",
                    id,sentence.path("index").intValue(),++rank,item.path("evidence_id").asText(),item.path("score").decimalValue());
        }
        jdbc.update("""
            UPDATE CHECK_REQUEST SET SCOPE=?,CARE_ADVICE=?,COMBINED_FLAG=?,RISK_THRESHOLDS=?,TRUNCATED=?,
                M2_VERSION_ID=?,IDX_VERSION_ID=?,WORKER_ID=?,LATENCY_MS=? WHERE CHECK_ID=?
            """,body.path("scope").asText(),body.path("care_advice").booleanValue(),body.path("combined_flag").booleanValue(),
                body.path("thresholds").isNull()?null:encode(body.path("thresholds")),body.path("truncated").booleanValue(),
                body.path("model_versions").path("M2").longValue(),body.path("model_versions").path("IDX").longValue(),
                body.path("worker_id").asText(),body.path("latency_ms").intValue(),id);
    }

    /** Short periodic transactions; never retain DB locks while waiting for a worker. */
    @Scheduled(fixedDelay=5000)
    public void expire() {
        var candidates=jdbc.queryForList("""
            SELECT DISTINCT r.CHECK_ID FROM CHECK_REQUEST r JOIN CHECK_TASK t ON t.CHECK_ID=r.CHECK_ID
            WHERE r.RULE_HIT IS NOT NULL AND (t.STATUS IN ('QUEUED','LEASED') OR r.STATUS='RUNNING') LIMIT 64
            """);
        for(var candidate:candidates) {
            String id=(String)candidate.get("CHECK_ID");
            try { transaction.executeWithoutResult(status -> {
                lockRequest(id);
                var tasks=jdbc.queryForList("SELECT * FROM CHECK_TASK WHERE CHECK_ID=? ORDER BY TASK_ID FOR UPDATE",id);
                for(var task:tasks) {
                    var meta=object(task.get("RESULT_META")); String state=(String)task.get("STATUS");
                    if("PENDING".equals(meta.path("llm_state").asText()) && before(task.get("CREATED_AT"),now().minusSeconds(60))) {
                        meta.put("llm_state","UNAVAILABLE").put("llm_reason","LLM_INTERRUPTED"); saveMeta(task,meta);
                    }
                    if(!Set.of("QUEUED","LEASED").contains(state)) continue;
                    boolean lost=meta.path("ephemeral").asBoolean() && volatileText(id)==null;
                    boolean timedOut="LEASED".equals(state) && before(task.get("LEASED_AT"),now().minusSeconds(30));
                    boolean old="QUEUED".equals(state) && before(task.get("CREATED_AT"),now().minusSeconds(180));
                    if(!active() || lost || old || (timedOut && ((Number)task.get("ATTEMPTS")).intValue()>=3)) {
                        meta.put("reason",lost?"TRANSIENT_INPUT_UNAVAILABLE":old?"QUEUE_EXPIRED":!active()?"WORKER_DISABLED":"LEASE_EXHAUSTED");
                        jdbc.update("UPDATE CHECK_TASK SET STATUS='FAILED',PAYLOAD=NULL,RESULT_META=?,LEASED_AT=NULL WHERE TASK_ID=?",encode(meta),task.get("TASK_ID"));
                    } else if(timedOut) jdbc.update("UPDATE CHECK_TASK SET STATUS='QUEUED',LEASED_AT=NULL WHERE TASK_ID=?",task.get("TASK_ID"));
                }
                refresh(id); afterCommit(() -> trim(id));
            }); } catch(RuntimeException ignored) { /* Retry next tick without logging SQL, input or exception contents. */ }
        }
        texts.entrySet().removeIf(e -> e.getValue().expires<System.currentTimeMillis());
    }

    private void refresh(String id) {
        var tasks=jdbc.queryForList("SELECT TASK_TYPE,STATUS,RESULT_META FROM CHECK_TASK WHERE CHECK_ID=? ORDER BY TASK_ID",id);
        Map<String,Object> triage=null,answer=null;
        for(var t:tasks) if("TRIAGE".equals(t.get("TASK_TYPE"))) triage=t; else if("ANSWER".equals(t.get("TASK_TYPE"))) answer=t;
        boolean generating=triage!=null && "PENDING".equals(object(triage.get("RESULT_META")).path("llm_state").asText());
        String state;
        boolean triagePending=triage!=null && Set.of("QUEUED","LEASED").contains(triage.get("STATUS"));
        if(answer!=null) state=triagePending?"RUNNING":"DONE".equals(answer.get("STATUS"))?"DONE":"FAILED".equals(answer.get("STATUS"))?"FAILED":"RUNNING";
        else state=generating || (triage!=null && Set.of("QUEUED","LEASED").contains(triage.get("STATUS")))?"RUNNING":"FAILED";
        jdbc.update("UPDATE CHECK_REQUEST SET STATUS=?,FINAL_GRADE=NULL,COMPLETED_AT=IF(?='RUNNING',NULL,COALESCE(COMPLETED_AT,?)) WHERE CHECK_ID=?",state,state,now(),id);
    }

    private Map<String,Object> lockRequest(String id) {
        var owners=jdbc.queryForList("SELECT USER_ID FROM CHECK_REQUEST WHERE CHECK_ID=?",id);
        if(owners.isEmpty() || !(owners.get(0).get("USER_ID") instanceof Number owner)) throw new ApiException(ApiError.WORKER_STALE);
        var users=jdbc.queryForList("SELECT STATUS FROM USERS WHERE USER_ID=? FOR UPDATE",owner.longValue());
        if(users.isEmpty() || Set.of("WITHDRAWN","SUSPENDED").contains(users.get(0).get("STATUS"))) throw new ApiException(ApiError.WORKER_STALE);
        var row=jdbc.queryForMap("SELECT * FROM CHECK_REQUEST WHERE CHECK_ID=? FOR UPDATE",id);
        if(!(row.get("USER_ID") instanceof Number current) || current.longValue()!=owner.longValue()) throw new ApiException(ApiError.WORKER_STALE);
        return row;
    }
    private Map<String,Object> triage(String id) {
        return jdbc.queryForMap("SELECT * FROM CHECK_TASK WHERE CHECK_ID=? AND TASK_TYPE='TRIAGE' ORDER BY TASK_ID LIMIT 1 FOR UPDATE",id);
    }
    private void saveMeta(Map<String,Object> task,ObjectNode meta) { jdbc.update("UPDATE CHECK_TASK SET RESULT_META=? WHERE TASK_ID=?",encode(meta),task.get("TASK_ID")); }
    private String question(Map<String,Object> row) {
        var value=volatileText((String)row.get("CHECK_ID"));
        if(value!=null && value.question!=null) return value.question;
        if(row.get("MESSAGE_ID")==null) return null;
        var rows=jdbc.queryForList("SELECT CONTENT_MASKED FROM CONSULT_MESSAGE WHERE MESSAGE_ID=?",String.class,row.get("MESSAGE_ID"));
        return rows.isEmpty()?null:rows.get(0);
    }
    private JsonNode input(Map<String,Object> task,String id) {
        var payload=node(task.get("PAYLOAD")); if(payload.isObject() && payload.path("question").isTextual()) return payload;
        var value=volatileText(id); if(value==null) return json.nullNode();
        var result=json.createObjectNode(); if(value.question!=null) result.put("question",value.question);
        if(value.answer!=null) result.put("answer",value.answer); return result;
    }
    private VolatileText volatileText(String id) {
        var value=texts.get(id); return value!=null && value.expires>System.currentTimeMillis()?value:null;
    }
    public String transientAnswer(String id,long owner) { var value=volatileText(id); return value!=null && value.owner==owner?value.answer:null; }
    public String transientQuestion(String id,long owner) { var value=volatileText(id); return value!=null && value.owner==owner?value.question:null; }
    private void trim(String id) {
        var value=volatileText(id); if(value==null) return;
        if(jdbc.queryForObject("SELECT COUNT(*) FROM CHECK_TASK WHERE CHECK_ID=? AND STATUS IN ('QUEUED','LEASED')",Integer.class,id)>0) return;
        var meta=jdbc.queryForList("SELECT RESULT_META FROM CHECK_TASK WHERE CHECK_ID=? AND TASK_TYPE='TRIAGE'",String.class,id);
        if(!meta.isEmpty() && "PENDING".equals(object(meta.get(0)).path("llm_state").asText())) return;
        texts.computeIfPresent(id,(k,v) -> v.answer==null?null:new VolatileText(v.owner,
                "PASTE".equals(jdbc.queryForObject("SELECT SOURCE_TYPE FROM CHECK_REQUEST WHERE CHECK_ID=?",String.class,id))?v.question:null,v.answer,v.expires));
    }
    public void clearUser(long owner) { afterCommit(() -> texts.entrySet().removeIf(e -> e.getValue().owner==owner)); }
    public void clearCheck(String id) { afterCommit(() -> texts.remove(id)); }
    public void clearHistory(long owner,Long session) {
        if(session==null) {
            var ids=jdbc.queryForList("SELECT CHECK_ID FROM CHECK_REQUEST WHERE USER_ID=? AND SOURCE_TYPE='CHAT'",String.class,owner);
            afterCommit(() -> ids.forEach(texts::remove)); return;
        }
        var ids=jdbc.queryForList("SELECT r.CHECK_ID FROM CHECK_REQUEST r JOIN CONSULT_MESSAGE m ON m.MESSAGE_ID=r.MESSAGE_ID WHERE r.USER_ID=? AND m.SESSION_ID=?",String.class,owner,session);
        afterCommit(() -> ids.forEach(texts::remove));
    }
    public void cancelUnsaved(long owner) {
        var ids=jdbc.queryForList("SELECT CHECK_ID FROM CHECK_REQUEST WHERE USER_ID=? AND SOURCE_TYPE='CHAT' AND MESSAGE_ID IS NULL ORDER BY CHECK_ID FOR UPDATE",String.class,owner);
        for(String id:ids) {
            // A user may enable saving and then add a report to a formerly non-saving check.
            // Include legacy checks too; removing the owner must not leave report free text behind.
            jdbc.update("UPDATE REPORT_REVIEW v JOIN REPORT p ON p.REPORT_ID=v.REPORT_ID SET v.MEMO=NULL WHERE p.CHECK_ID=?",id);
            jdbc.update("UPDATE REPORT SET CONTENT=NULL WHERE CHECK_ID=?",id);
            jdbc.update("UPDATE CHECK_SENTENCE SET REASON=NULL WHERE CHECK_ID=?",id);
            jdbc.update("UPDATE CHECK_TASK SET STATUS=IF(STATUS IN ('QUEUED','LEASED'),'FAILED',STATUS),PAYLOAD=NULL,LEASED_AT=NULL WHERE CHECK_ID=?",id);
            jdbc.update("UPDATE CHECK_REQUEST SET USER_ID=NULL,QUESTION_MASKED=NULL,ANSWER_MASKED=NULL,STATUS=IF(STATUS IN ('QUEUED','RUNNING'),'FAILED',STATUS),COMPLETED_AT=COALESCE(COMPLETED_AT,?) WHERE CHECK_ID=?",now(),id);
        }
    }
    private static boolean before(Object timestamp,LocalDateTime cutoff) { return timestamp instanceof Timestamp t && t.toLocalDateTime().isBefore(cutoff); }
    static LocalDateTime now() { return LocalDateTime.now(ZoneId.of("Asia/Seoul")).withNano(0); }
    static boolean truth(Object value) { return Boolean.TRUE.equals(value) || value instanceof Number n && n.intValue()==1; }
    private String encode(Object value) { try { return json.writeValueAsString(value); } catch(Exception ignored) { throw new ApiException(ApiError.INTERNAL); } }
    private JsonNode node(Object value) { try { return value==null?json.nullNode():json.readTree(String.valueOf(value)); } catch(Exception ignored) { throw new ApiException(ApiError.INTERNAL); } }
    private ObjectNode object(Object value) { var n=node(value); return n.isObject()?(ObjectNode)n:json.createObjectNode(); }
    private static String text(JsonNode n,String field) { return n.path(field).isTextual()?n.path(field).textValue():null; }
    private static Object decimal(JsonNode n,String field) { return n.path(field).isNumber()?n.path(field).decimalValue():null; }
    private static void afterCommit(Runnable work) {
        if(TransactionSynchronizationManager.isSynchronizationActive()) TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
            @Override public void afterCommit() { work.run(); }
        }); else work.run();
    }
    private static void afterRollback(Runnable work) {
        if(TransactionSynchronizationManager.isSynchronizationActive()) TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
            @Override public void afterCompletion(int status) { if(status!=STATUS_COMMITTED) work.run(); }
        });
    }
}
