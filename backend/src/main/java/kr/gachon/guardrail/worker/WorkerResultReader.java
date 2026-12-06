package kr.gachon.guardrail.worker;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.*;
import kr.gachon.guardrail.common.ApiError;
import kr.gachon.guardrail.common.ApiException;
import kr.gachon.guardrail.consultation.CheckProcessingService;
import kr.gachon.guardrail.preprocessing.EmergencyAssessment;
import kr.gachon.guardrail.preprocessing.EmergencyLevel;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

/** Public adapter: preserves the existing response envelope; never exposes task inputs or internal keys. */
@Component
public class WorkerResultReader {
    private final JdbcTemplate jdbc;
    private final ObjectMapper json;
    private final WorkerTaskService tasks;
    public WorkerResultReader(JdbcTemplate jdbc,ObjectMapper json,WorkerTaskService tasks) { this.jdbc=jdbc; this.json=json; this.tasks=tasks; }

    public Map<String,Object> result(Map<String,Object> row,long owner,boolean preview) {
        String id=(String)row.get("CHECK_ID");
        var stages=jdbc.queryForList("SELECT TASK_TYPE,STATUS,RESULT_META FROM CHECK_TASK WHERE CHECK_ID=? ORDER BY TASK_ID",id);
        Map<String,Object> triage=null,answerTask=null;
        for(var stage:stages) if("TRIAGE".equals(stage.get("TASK_TYPE"))) triage=stage; else if("ANSWER".equals(stage.get("TASK_TYPE"))) answerTask=stage;
        boolean paste="PASTE".equals(row.get("SOURCE_TYPE"));
        JsonNode meta=triage!=null?node(triage.get("RESULT_META")):answerTask!=null?node(answerTask.get("RESULT_META")):json.nullNode();
        var rules=new HashSet<String>(); meta.path("rule_ids").forEach(rule -> rules.add(rule.asText()));
        var emergency=new LinkedHashMap<>(CheckProcessingService.emergency(new EmergencyAssessment(
                EmergencyLevel.valueOf((String)row.get("EMERGENCY_LEVEL")),rules)));
        emergency.put("by",row.get("EMERGENCY_BY"));
        JsonNode m1=node(row.get("EMERGENCY_RESULT"));
        if(m1.isObject()) {
            emergency.put("probs",m1.path("probs")); emergency.put("alert",m1.path("alert"));
            emergency.put("threshold",m1.path("threshold")); emergency.put("model_level",m1.path("level"));
        }
        String state=(String)row.get("STATUS"); String scope=(String)row.get("SCOPE");
        boolean done=answerTask!=null && "DONE".equals(answerTask.get("STATUS"));
        String answer=null;
        if(done || (preview && "FAILED".equals(state))) {
            answer=row.get("ANSWER_MASKED") instanceof String s?s:tasks.transientAnswer(id,owner);
        }
        String reason,message; Boolean performed;
        if("RUNNING".equals(state)) {
            reason="WORKER_PENDING"; message="답변 생성 또는 자체 검사가 진행 중입니다. 응급 안내를 먼저 확인하세요."; performed=null;
        } else if(done && "OUT".equals(scope)) {
            reason="OUT_OF_SCOPE"; message="심뇌혈관 집중 검사 범위 밖으로 M2 검사를 수행하지 않았습니다. 안전 판정이 아닙니다."; performed=false;
        } else if(done) {
            reason="CHECK_COMPLETED"; message="자체 검사가 완료되었습니다. 검사 결과는 의료진의 진단을 대체하지 않습니다."; performed=true;
            if(WorkerTaskService.truth(row.get("TRUNCATED")))
                message="앞부분 최대 20문장만 검사했습니다. 이후 내용은 검사하지 않았으며 안전을 보장하지 않습니다.";
            if(triage!=null && "FAILED".equals(triage.get("STATUS")) && !m1.isObject())
                message+=" 응급 모델 검사는 완료하지 못했으므로 응급 단어 안내만 제공할 수 있습니다.";
        } else {
            reason=paste?meta.path("reason").asText("WORKER_FAILED"):answerTask==null && (triage==null || !"FAILED".equals(triage.get("STATUS")))
                    ?meta.path("llm_reason").asText("ANSWER_UNAVAILABLE"):"WORKER_FAILED";
            if(paste && !Set.of("MASKING_FAILED","WORKER_NOT_CONNECTED","QUESTIONLESS_WORKER_UNSUPPORTED").contains(reason)) reason="WORKER_FAILED";
            message="WORKER_FAILED".equals(reason)?"자체 검사를 완료하지 못했습니다. 안전한 답변을 의미하지 않습니다.":"답변이 없어 문장 검사를 수행하지 못했습니다. 도착한 M1 결과와 응급 안내는 유지됩니다.";
            if(paste) message=switch(reason) {
                case "MASKING_FAILED" -> "개인정보 가림에 실패하여 입력 저장과 워커 전달을 차단했습니다.";
                case "WORKER_NOT_CONNECTED" -> "AI 검사 워커가 비활성화되어 붙여넣은 답변을 검사하지 않았습니다.";
                case "QUESTIONLESS_WORKER_UNSUPPORTED" -> "현재 워커는 질문 없는 검사를 지원하지 않습니다. 응급 단어 안내만 제공하며, 모델 검사를 받으려면 원래 질문도 입력해 주세요.";
                default -> "붙여넣은 답변의 검사를 완료하지 못했습니다. 안전 판정이 아니며 응급 안내는 계속 유효합니다.";
            };
            performed=false;
        }
        if(!done && answer!=null) message="개발용 미검사 답변입니다. "+message;
        var response=new LinkedHashMap<String,Object>();
        response.put("status",state); response.put("final_grade",null); response.put("department",null);
        response.put("answer",answer); response.put("emergency",emergency); response.put("scope",scope);
        if(paste) {
            response.put("source_type","PASTE"); response.put("source_ai",row.get("SOURCE_AI"));
            response.put("question",row.get("QUESTION_MASKED") instanceof String q?q:tasks.transientQuestion(id,owner));
        }
        response.put("care_advice",row.get("CARE_ADVICE")==null?null:WorkerTaskService.truth(row.get("CARE_ADVICE")));
        response.put("combined_flag",row.get("COMBINED_FLAG")==null?null:WorkerTaskService.truth(row.get("COMBINED_FLAG")));
        response.put("thresholds",node(row.get("RISK_THRESHOLDS")));
        response.put("offset_unit","UTF16");
        response.put("truncated",WorkerTaskService.truth(row.get("TRUNCATED")));
        response.put("inspection",Map.of("performed",performed==null?json.nullNode():performed,"reason",reason,"message",message));
        String llmReason=meta.path("llm_reason").asText();
        if(llmReason.startsWith("LLM_") && !Set.of("LLM_GENERATING","LLM_GENERATED","LLM_BUSY").contains(llmReason))
            response.put("error",Map.of("code",612,"message","외부 답변 생성에 실패했습니다. 응급 안내는 계속 유효합니다."));
        response.put("latency_ms",row.get("LATENCY_MS"));
        var versions=new LinkedHashMap<String,Object>();
        for(String name:List.of("M1","M2","IDX")) if(row.get(name+"_VERSION_ID")!=null) versions.put(name,row.get(name+"_VERSION_ID"));
        response.put("model_versions",versions);
        var processing=new LinkedHashMap<String,Object>();
        processing.put("triage",triage==null?null:triage.get("STATUS")); processing.put("answer",answerTask==null?null:answerTask.get("STATUS"));
        processing.put("generation",meta.path("llm_state").asText()); response.put("processing",processing);
        response.put("sentences",done?sentences(id,answer,"OUT".equals(scope)):List.of());
        return response;
    }

    private List<Map<String,Object>> sentences(String id,String answer,boolean out) {
        var result=new ArrayList<Map<String,Object>>();
        for(var row:jdbc.queryForList("SELECT * FROM CHECK_SENTENCE WHERE CHECK_ID=? ORDER BY SENTENCE_INDEX",id)) {
            int start=((Number)row.get("START_OFFSET")).intValue(),end=((Number)row.get("END_OFFSET")).intValue();
            var sentence=new LinkedHashMap<String,Object>();
            sentence.put("index",row.get("SENTENCE_INDEX")); sentence.put("start",start); sentence.put("end",end);
            sentence.put("text",answer!=null && end<=answer.length()?answer.substring(start,end):null);
            sentence.put("care_advice",WorkerTaskService.truth(row.get("CARE_ADVICE")));
            sentence.put("risk",out?null:Map.of("probs",node(row.get("RISK_PROBS")),"top",row.get("M2_RISK_TYPE"),"flagged",WorkerTaskService.truth(row.get("FLAGGED"))));
            var evidence=new LinkedHashMap<String,Object>(); evidence.put("verdict",row.get("M3_VERDICT"));
            evidence.put("probs",row.get("PROB_SUPPORT")==null?null:Map.of("SUPPORT",row.get("PROB_SUPPORT"),"CONTRADICT",row.get("PROB_CONTRADICT"),"NOT_FOUND",row.get("PROB_NOT_FOUND")));
            var items=new ArrayList<Map<String,Object>>();
            if(!out) for(var e:jdbc.queryForList("""
                SELECT ce.EVIDENCE_ID,ce.SIMILARITY,d.SOURCE,d.SHOW_TEXT,
                    CASE WHEN d.SHOW_TEXT='Y' THEN d.PARA_TEXT ELSE NULL END AS PERMITTED_TEXT
                FROM CHECK_EVIDENCE ce JOIN EVIDENCE_DOC d ON d.EVIDENCE_ID=ce.EVIDENCE_ID
                WHERE ce.CHECK_ID=? AND ce.SENTENCE_INDEX=? ORDER BY ce.RANK_NO
                """,id,row.get("SENTENCE_INDEX"))) {
                var item=new LinkedHashMap<String,Object>(); item.put("evidence_id",e.get("EVIDENCE_ID"));
                item.put("score",e.get("SIMILARITY")); item.put("source",e.get("SOURCE"));
                item.put("show_text","Y".equals(e.get("SHOW_TEXT"))); item.put("text",e.get("PERMITTED_TEXT")); items.add(item);
            }
            evidence.put("items",items); sentence.put("evidence",out?null:evidence); result.add(sentence);
        }
        return result;
    }
    private JsonNode node(Object value) {
        try { return value==null?json.nullNode():json.readTree(String.valueOf(value)); }
        catch(Exception ignored) { throw new ApiException(ApiError.INTERNAL); }
    }
}
