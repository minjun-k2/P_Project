package kr.gachon.guardrail.report;

import com.fasterxml.jackson.databind.JsonNode;
import java.util.Set;
import kr.gachon.guardrail.common.ApiError;
import kr.gachon.guardrail.common.ApiException;

/** Public report contract. Never accept client-supplied owner, status, model or review fields. */
public record ReportInput(String checkId, Integer sentenceIndex, String type, String content) {
    public static final Set<String> TYPES = Set.of("FALSE_ALARM", "MISSED_RISK", "EVIDENCE_ERROR", "EMERGENCY_MISS");

    public static ReportInput parse(JsonNode body) {
        require(body != null && body.isObject());
        body.fieldNames().forEachRemaining(k -> require(Set.of("check_id", "sentence_index", "type", "content").contains(k)));
        require(body.path("check_id").isTextual() && body.path("check_id").asText().matches("[A-Za-z0-9_-]{1,20}"));
        require(body.path("type").isTextual() && TYPES.contains(body.path("type").asText()));
        JsonNode index = body.path("sentence_index");
        require(index.isMissingNode() || index.isNull() || index.isIntegralNumber() && index.canConvertToInt()
                && index.intValue() >= 0 && index.intValue() <= 32767);
        JsonNode content = body.path("content");
        require(content.isMissingNode() || content.isNull() || content.isTextual());
        String text = content.isTextual() ? content.asText() : null;
        require(text == null || text.codePointCount(0, text.length()) <= 500);
        return new ReportInput(body.path("check_id").asText(), index.isIntegralNumber() ? index.intValue() : null,
                body.path("type").asText(), text);
    }

    static void require(boolean valid) { if (!valid) throw new ApiException(ApiError.INPUT); }
    @Override public String toString() { return "ReportInput[redacted]"; }
}
