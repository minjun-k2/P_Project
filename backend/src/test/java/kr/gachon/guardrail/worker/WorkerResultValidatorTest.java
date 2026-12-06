package kr.gachon.guardrail.worker;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import kr.gachon.guardrail.common.ApiException;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class WorkerResultValidatorTest {
    private final ObjectMapper json=new ObjectMapper();
    private final WorkerResultValidator validator=new WorkerResultValidator();
    private ObjectNode triage() throws Exception { return (ObjectNode)json.readTree("""
        {"worker_id":"test-worker","emergency":{"level":"URGENT_CARE",
         "probs":{"IMMEDIATE_119":0.23,"URGENT_CARE":0.51,"GENERAL":0.26},"alert":true,"threshold":0.19},
         "model_versions":{"M1":1},"latency_ms":1}
        """); }
    @Test void acceptsArgmaxDifferentFrom119Alert() throws Exception { validator.validate(triage(),"TRIAGE",null); }
    private ObjectNode answer(boolean rerun) throws Exception {
        var b=(ObjectNode)json.readTree("""
            {"worker_id":"test-worker","scope":"OUT","truncated":false,"care_advice":false,"combined_flag":false,
             "thresholds":null,"sentences":[{"index":0,"start":0,"end":2,"care_advice":false,"risk":null,"evidence":null}],
             "model_versions":{"M2":2,"IDX":3},"latency_ms":1}
            """);
        if(rerun) {
            b.set("emergency",triage().path("emergency"));
            ((ObjectNode)b.path("model_versions")).put("M1",1);
            b.put("combined_flag",true);
        }
        return b;
    }
    @Test void acceptsLegacyAndOptionalAnswerM1Together() throws Exception {
        validator.validate(answer(false),"ANSWER","😀");
        validator.validate(answer(true),"ANSWER","😀");
    }
    @Test void rejectsUnpairedNullAndInvalidAnswerM1Version() throws Exception {
        var missingVersion=answer(true); ((ObjectNode)missingVersion.path("model_versions")).remove("M1");
        var missingEmergency=answer(true); missingEmergency.remove("emergency");
        var nullEmergency=answer(true); nullEmergency.putNull("emergency");
        var zero=answer(true); ((ObjectNode)zero.path("model_versions")).put("M1",0);
        var fraction=answer(true); ((ObjectNode)fraction.path("model_versions")).put("M1",1.5);
        for(var invalid:java.util.List.of(missingVersion,missingEmergency,nullEmergency,zero,fraction))
            assertThrows(ApiException.class,() -> validator.validate(invalid,"ANSWER","😀"));
    }
    @Test void answerM1UsesSameDistributionLevelAlertAndThresholdValidation() throws Exception {
        for(int i=0;i<6;i++) {
            var b=answer(true); var emergency=(ObjectNode)b.path("emergency");
            switch(i) {
                case 0 -> ((ObjectNode)emergency.path("probs")).put("GENERAL",-0.26);
                case 1 -> ((ObjectNode)emergency.path("probs")).put("GENERAL",0.3);
                case 2 -> emergency.put("level","GENERAL");
                case 3 -> emergency.put("alert",false);
                case 4 -> emergency.put("threshold",1.01);
                case 5 -> emergency.put("threshold",Double.NaN);
            }
            assertThrows(ApiException.class,() -> validator.validate(b,"ANSWER","😀"));
        }
        var missingWarning=answer(true); missingWarning.put("combined_flag",false);
        assertThrows(ApiException.class,() -> validator.validate(missingWarning,"ANSWER","😀"));
    }
    @Test void workerThresholdIsNotHardcodedAndIncludesBoundary() throws Exception {
        var b=answer(true); var e=(ObjectNode)b.path("emergency");
        e.put("threshold",0.40).put("alert",false); b.put("combined_flag",false);
        validator.validate(b,"ANSWER","😀");
        ((ObjectNode)e.path("probs")).put("IMMEDIATE_119",0.40).put("URGENT_CARE",0.45).put("GENERAL",0.15);
        e.put("threshold",0.40).put("alert",true); b.put("combined_flag",true);
        validator.validate(b,"ANSWER","😀");
        e.put("threshold",0.60).put("alert",false); b.put("combined_flag",false);
        validator.validate(b,"ANSWER","😀");
    }
    @Test void acceptsEveryM2TypeWithAllFiveProbabilities() throws Exception {
        for(String top:WorkerResultValidator.RISKS) {
            var b=answer(false); b.put("scope","IN");
            var thresholds=b.putObject("thresholds"); WorkerResultValidator.DANGERS.forEach(k -> thresholds.put(k,0.5));
            var sentence=(ObjectNode)b.path("sentences").path(0);
            var risk=sentence.putObject("risk").put("top",top).put("flagged",!"SAFE".equals(top));
            var probs=risk.putObject("probs"); WorkerResultValidator.RISKS.forEach(k -> probs.put(k,k.equals(top)?1:0));
            var evidence=sentence.putObject("evidence"); evidence.putNull("verdict").putNull("probs").putArray("items");
            validator.validate(b,"ANSWER","😀");
        }
    }
    @Test void rejectsWrongProbabilityBoundsSumAndNaN() throws Exception {
        var b=triage(); ((ObjectNode)b.path("emergency").path("probs")).put("GENERAL",-0.26);
        assertThrows(ApiException.class,() -> validator.validate(b,"TRIAGE",null));
        var c=triage(); ((ObjectNode)c.path("emergency").path("probs")).put("GENERAL",0.3);
        assertThrows(ApiException.class,() -> validator.validate(c,"TRIAGE",null));
        var d=triage(); ((ObjectNode)d.path("emergency").path("probs")).put("GENERAL",Double.NaN);
        assertThrows(ApiException.class,() -> validator.validate(d,"TRIAGE",null));
    }
    @Test void rejectsFakeZeroAndWrongAlert() throws Exception {
        var b=triage(); ((ObjectNode)b.path("model_versions")).put("M1",0);
        assertThrows(ApiException.class,() -> validator.validate(b,"TRIAGE",null));
        var c=triage(); ((ObjectNode)c.path("emergency")).put("alert",false);
        assertThrows(ApiException.class,() -> validator.validate(c,"TRIAGE",null));
    }
    @Test void outRequiresNullRiskAndUsesUtf16Boundaries() throws Exception {
        var b=(ObjectNode)json.readTree("""
            {"worker_id":"test-worker","scope":"OUT","truncated":false,"care_advice":false,"combined_flag":false,
             "thresholds":null,"sentences":[{"index":0,"start":0,"end":2,"care_advice":false,"risk":null,"evidence":null}],
             "model_versions":{"M2":2,"IDX":3},"latency_ms":1}
            """);
        validator.validate(b,"ANSWER","😀");
        ((ObjectNode)b.path("sentences").path(0)).put("end",1);
        assertThrows(ApiException.class,() -> validator.validate(b,"ANSWER","😀"));
        ((ObjectNode)b.path("sentences").path(0)).put("end",2).set("risk",json.createObjectNode());
        assertThrows(ApiException.class,() -> validator.validate(b,"ANSWER","😀"));
    }
    @Test void acceptsFailureWithoutVersionsAndNeverRequiresMessageStorage() throws Exception {
        validator.validate(json.readTree("{\"worker_id\":\"test-worker\",\"error_code\":\"943\",\"message\":\"synthetic failure\"}"),"ANSWER",null);
    }
    @Test void missingKeyCannotEnableWorkerAuthentication() {
        var settings=new WorkerSettings(true,"");
        assertFalse(settings.active()); assertFalse(settings.accepts(""));
        assertFalse(new WorkerSettings(true," ").active());
        assertFalse(new WorkerSettings(false,"test-only").accepts("test-only"));
    }
}
