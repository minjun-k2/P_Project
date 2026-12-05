package kr.gachon.guardrail.report;

import kr.gachon.guardrail.common.ApiError;
import kr.gachon.guardrail.common.ApiException;
import kr.gachon.guardrail.preprocessing.TextMasker;
import org.springframework.stereotype.Component;

@Component
public class ReportContent {
    private final TextMasker masker;
    public ReportContent(TextMasker masker) { this.masker = masker; }

    public String prepare(String content, boolean saveHistory) {
        if (content == null || content.isBlank()) return null;
        // Separate consent/retention for non-saving users' free text is not specified yet.
        ReportInput.require(saveHistory && content.codePointCount(0, content.length()) <= 500);
        try {
            String masked = masker.mask(content.strip()).text();
            ReportInput.require(masked.codePointCount(0, masked.length()) <= 500);
            return masked;
        } catch (RuntimeException ignored) {
            // No original input, masking exception cause, truncation or unmasked fallback.
            throw new ApiException(ApiError.INPUT);
        }
    }
}
