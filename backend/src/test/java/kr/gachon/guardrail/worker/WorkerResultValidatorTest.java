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
