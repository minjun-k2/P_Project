package kr.gachon.guardrail.report;

import kr.gachon.guardrail.common.ApiException;
import kr.gachon.guardrail.preprocessing.RegexPiiMasker;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class ReportContentTest {
    @Test void masksSyntheticPersonalInformation() {
        String value = new ReportContent(new RegexPiiMasker(new com.fasterxml.jackson.databind.ObjectMapper())).prepare("제 이름은 김가온입니다. test@example.invalid 010-0000-0000", true);
        assertFalse(value.contains("김가온")); assertFalse(value.contains("test@example.invalid")); assertFalse(value.contains("010-0000-0000"));
    }
    @Test void nonSavingUserCanSubmitOnlyMetadata() {
        var content = new ReportContent(new RegexPiiMasker(new com.fasterxml.jackson.databind.ObjectMapper()));
        assertNull(content.prepare(null, false)); assertNull(content.prepare("  ", false));
        assertThrows(ApiException.class, () -> content.prepare("Synthetic reason", false));
    }
    @Test void failsClosedWithoutLeakingOrTruncatingInput() {
        var content = new ReportContent(text -> { throw new IllegalStateException("SYNTHETIC_PRIVATE"); });
        var e = assertThrows(ApiException.class, () -> content.prepare("Synthetic reason", true));
        assertNull(e.getCause()); assertFalse(e.toString().contains("PRIVATE"));
        assertThrows(ApiException.class, () -> new ReportContent(new RegexPiiMasker(new com.fasterxml.jackson.databind.ObjectMapper())).prepare("가".repeat(501), true));
    }
}
