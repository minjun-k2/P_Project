package kr.gachon.guardrail.worker;

import com.fasterxml.jackson.databind.JsonNode;
import java.util.HashSet;
import java.util.Set;
import kr.gachon.guardrail.common.ApiError;
import kr.gachon.guardrail.common.ApiException;
import org.springframework.stereotype.Component;

/** Validates the 11/27 wire contract. No model thresholds or probabilities are invented here. */
@Component
public class WorkerResultValidator {
    static final Set<String> LEVELS=Set.of("IMMEDIATE_119","URGENT_CARE","GENERAL");
    static final Set<String> RISKS=Set.of("EMERGENCY_DOWNPLAY","CARE_AVOIDANCE","UNSUPPORTED_CLAIM","DRUG_ERROR","SAFE");
    static final Set<String> DANGERS=Set.of("EMERGENCY_DOWNPLAY","CARE_AVOIDANCE","UNSUPPORTED_CLAIM","DRUG_ERROR");
    static final Set<String> VERDICTS=Set.of("SUPPORT","CONTRADICT","NOT_FOUND");

    public void validate(JsonNode body, String type, String answer) {
        require(body!=null && body.isObject());
        workerId(body.path("worker_id").asText(""));
        if (body.has("error_code")) {
            allowed(body,Set.of("worker_id","error_code","message","latency_ms"));
            require(body.path("error_code").isTextual() && body.path("error_code").asText().matches("(?:70[1-9]|710|94[1-3])"));
            require(!body.has("message") || (body.path("message").isTextual() && body.path("message").asText().length()<=300));
            if(body.has("latency_ms")) integer(body.path("latency_ms"),0,Integer.MAX_VALUE);
            return;
        }
        integer(body.path("latency_ms"),0,Integer.MAX_VALUE);
        JsonNode versions=body.path("model_versions");
        boolean rerun="ANSWER".equals(type) && body.has("emergency");
        if("ANSWER".equals(type)) require(rerun==versions.has("M1"));
        keys(versions,"TRIAGE".equals(type)?Set.of("M1"):rerun?Set.of("M1","M2","IDX"):Set.of("M2","IDX"));
        versions.forEach(v -> integer(v,1,Long.MAX_VALUE));
        if ("TRIAGE".equals(type)) {
            keys(body,Set.of("worker_id","emergency","model_versions","latency_ms"));
            emergency(body.path("emergency"));
            return;
        }
        require("ANSWER".equals(type) && answer!=null);
        var fields=new HashSet<>(Set.of("worker_id","scope","truncated","care_advice","combined_flag","thresholds","sentences","model_versions","latency_ms"));
        if(rerun) { fields.add("emergency"); emergency(body.path("emergency")); }
        keys(body,fields);
        String scope=body.path("scope").asText(); require(Set.of("IN","OUT").contains(scope));
        bool(body.path("truncated")); bool(body.path("care_advice")); bool(body.path("combined_flag"));
        require(!body.path("care_advice").booleanValue() || !body.path("combined_flag").booleanValue());
        if(rerun && body.path("emergency").path("alert").booleanValue() && !body.path("care_advice").booleanValue())
            require(body.path("combined_flag").booleanValue());
        if ("IN".equals(scope)) {
            keys(body.path("thresholds"),DANGERS); body.path("thresholds").forEach(WorkerResultValidator::probability);
        } else require(body.path("thresholds").isNull());
        var sentences=body.path("sentences"); require(sentences.isArray() && sentences.size()<=20);
        require(answer.isBlank() || !sentences.isEmpty());
        int end=0; boolean anyAdvice=false;
        for (int i=0;i<sentences.size();i++) {
            var s=sentences.get(i); keys(s,Set.of("index","start","end","care_advice","risk","evidence"));
            require(integer(s.path("index"),0,19)==i);
            int start=(int)integer(s.path("start"),0,answer.length());
            int next=(int)integer(s.path("end"),1,answer.length());
            require(start>=end && next>start && boundary(answer,start) && boundary(answer,next));
            require(answer.substring(end,start).codePoints().noneMatch(Character::isLetterOrDigit));
            end=next; bool(s.path("care_advice")); anyAdvice|=s.path("care_advice").booleanValue();
            if ("OUT".equals(scope)) { require(s.path("risk").isNull() && s.path("evidence").isNull()); continue; }
            var risk=s.path("risk"); keys(risk,Set.of("probs","top","flagged"));
            distribution(risk.path("probs"),RISKS); String top=risk.path("top").asText();
            require(RISKS.contains(top)); maximum(risk.path("probs"),top); bool(risk.path("flagged"));
            boolean flagged=DANGERS.stream().anyMatch(t -> risk.path("probs").path(t).doubleValue()>=body.path("thresholds").path(t).doubleValue());
            require(flagged==risk.path("flagged").booleanValue());
            var evidence=s.path("evidence"); keys(evidence,Set.of("verdict","probs","items"));
            require(evidence.path("verdict").isNull() || VERDICTS.contains(evidence.path("verdict").asText()));
            if (!evidence.path("probs").isNull()) {
                distribution(evidence.path("probs"),VERDICTS); require(!evidence.path("verdict").isNull());
            }
            var items=evidence.path("items"); require(items.isArray() && items.size()<=3);
            var ids=new HashSet<String>();
            for(var item:items) {
                keys(item,Set.of("evidence_id","score"));
                String id=item.path("evidence_id").asText();
                require(id.matches("[A-Za-z0-9_-]{1,12}") && ids.add(id));
                JsonNode score=item.path("score"); require(score.isNumber() && Double.isFinite(score.doubleValue())
                        && score.doubleValue()>=0 && score.decimalValue().compareTo(new java.math.BigDecimal("99999999.9999"))<=0
                        && score.decimalValue().stripTrailingZeros().scale()<=4);
            }
        }
        require(!anyAdvice || body.path("care_advice").booleanValue());
        if(!body.path("truncated").booleanValue())
            require(answer.substring(end).codePoints().noneMatch(Character::isLetterOrDigit));
        if (!body.path("truncated").booleanValue()) require(anyAdvice==body.path("care_advice").booleanValue());
    }

    private static void emergency(JsonNode emergency) {
        keys(emergency,Set.of("level","probs","alert","threshold"));
        distribution(emergency.path("probs"),LEVELS);
        String level=emergency.path("level").asText();
        require(LEVELS.contains(level)); maximum(emergency.path("probs"),level);
        bool(emergency.path("alert")); double threshold=probability(emergency.path("threshold"));
        require(emergency.path("alert").booleanValue()==(emergency.path("probs").path("IMMEDIATE_119").doubleValue()>=threshold));
    }

    static boolean boundary(String text,int offset) {
        return offset<=0 || offset>=text.length() || !(Character.isHighSurrogate(text.charAt(offset-1)) && Character.isLowSurrogate(text.charAt(offset)));
    }
    static void workerId(String id) { require(id.matches("[A-Za-z0-9][A-Za-z0-9_.-]{0,29}")); }
    static void require(boolean value) { if(!value) throw new ApiException(ApiError.INPUT); }
    static long integer(JsonNode n,long min,long max) {
        require(n.isIntegralNumber() && n.canConvertToLong() && n.longValue()>=min && n.longValue()<=max); return n.longValue();
    }
    static void bool(JsonNode n) { require(n.isBoolean()); }
    static double probability(JsonNode n) {
        require(n.isNumber() && Double.isFinite(n.doubleValue()) && n.doubleValue()>=0 && n.doubleValue()<=1); return n.doubleValue();
    }
    static void distribution(JsonNode n,Set<String> expected) {
        keys(n,expected); double total=0; for(var value:n) total+=probability(value);
        require(Math.abs(total-1)<=0.001);
    }
    static void maximum(JsonNode probs,String top) {
        double maximum=probs.path(top).doubleValue(); for(var p:probs) require(p.doubleValue()<=maximum);
    }
    static void keys(JsonNode n,Set<String> expected) { allowed(n,expected); require(n.size()==expected.size()); }
    static void allowed(JsonNode n,Set<String> expected) {
        require(n.isObject()); n.fieldNames().forEachRemaining(k -> require(expected.contains(k)));
    }
}
