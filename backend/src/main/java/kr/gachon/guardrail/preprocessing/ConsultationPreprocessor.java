package kr.gachon.guardrail.preprocessing;

import kr.gachon.guardrail.common.ApiError;
import kr.gachon.guardrail.common.ApiException;
import org.springframework.stereotype.Service;

@Service
public class ConsultationPreprocessor {
    public static final int MAX_QUESTION_LENGTH = 1_000;
    private final TextMasker masker;
    private final EmergencyRuleDetector emergencies;

    public ConsultationPreprocessor(TextMasker masker, EmergencyRuleDetector emergencies) {
        this.masker = masker;
        this.emergencies = emergencies;
    }

    public PreprocessingResult preprocess(String question) {
        if (question == null || question.codePointCount(0, question.length()) > MAX_QUESTION_LENGTH
                || question.codePoints().allMatch(c -> Character.isWhitespace(c) || Character.isSpaceChar(c)
                        || Character.getType(c) == Character.FORMAT)) {
            throw new ApiException(ApiError.INPUT);
        }
        MaskedText masked = null;
        try {
            masked = masker.mask(question);
        } catch (RuntimeException exception) {
            // No raw fallback, original exception/cause or input logging.
        }
        EmergencyAssessment assessment;
        try {
            // Evaluate raw input transiently even after success: overmasking must not hide an emergency.
            assessment = emergencies.detect(question);
            if (masked != null) assessment = assessment.merge(emergencies.detect(masked.text()));
        } catch (RuntimeException exception) {
            assessment = EmergencyAssessment.unavailable();
        }
        return new PreprocessingResult(masked, assessment);
    }
}
