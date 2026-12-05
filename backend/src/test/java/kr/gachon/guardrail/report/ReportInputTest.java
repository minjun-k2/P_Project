package kr.gachon.guardrail.report;

import com.fasterxml.jackson.databind.ObjectMapper;
import kr.gachon.guardrail.common.ApiException;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class ReportInputTest {
    private final ObjectMapper json = new ObjectMapper();
    @Test void parsesOnlyPublicContractAndRedactsDiagnostics() throws Exception {
        var input = ReportInput.parse(json.readTree("{\"check_id\":\"C-test\",\"sentence_index\":0,\"type\":\"FALSE_ALARM\",\"content\":\"Synthetic private text\"}"));
        assertEquals(0, input.sentenceIndex()); assertEquals("FALSE_ALARM", input.type());
        assertFalse(input.toString().contains("private"));
    }
    @Test void rejectsClientOwnerStatusReviewAndEvidenceIdFields() throws Exception {
        for (String field : new String[]{"user_id", "status", "decision", "target_model", "evidence_id"}) {
            var b = json.createObjectNode().put("check_id", "C-test").put("type", "FALSE_ALARM").put(field, "synthetic");
            assertThrows(ApiException.class, () -> ReportInput.parse(b));
        }
    }
    @Test void rejectsWrongTypesUnknownReportTypeAndInvalidSentence() throws Exception {
        for (String text : new String[]{
                "{\"check_id\":1,\"type\":\"FALSE_ALARM\"}",
                "{\"check_id\":\"C-test\",\"type\":\"OTHER\"}",
                "{\"check_id\":\"C-test\",\"type\":\"FALSE_ALARM\",\"content\":123}",
                "{\"check_id\":\"C-test\",\"type\":\"FALSE_ALARM\",\"sentence_index\":-1}",
                "{\"check_id\":\"C-test\",\"type\":\"FALSE_ALARM\",\"sentence_index\":0.5}"}) {
            var b = json.readTree(text); assertThrows(ApiException.class, () -> ReportInput.parse(b));
        }
    }
    @Test void countsUnicodeCharactersRatherThanUtf16Units() {
        var b = json.createObjectNode().put("check_id", "C-test").put("type", "EMERGENCY_MISS").put("content", "😀".repeat(500));
        assertDoesNotThrow(() -> ReportInput.parse(b));
        b.put("content", "😀".repeat(501)); assertThrows(ApiException.class, () -> ReportInput.parse(b));
    }
}
