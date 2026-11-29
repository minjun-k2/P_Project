package kr.gachon.guardrail.preprocessing;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.concurrent.atomic.AtomicBoolean;
import kr.gachon.guardrail.common.ApiError;
import kr.gachon.guardrail.common.ApiException;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class ConsultationPreprocessorTest {
    private final EmergencyRuleDetector detector = new EmergencyRuleDetector();
    private final RegexPiiMasker masker = new RegexPiiMasker(new ObjectMapper());

    @Test
    void successfulPreprocessingExposesOnlyMaskedText() {
        PreprocessingResult result = new ConsultationPreprocessor(masker, detector)
                .preprocess("제 이름은 김가온입니다. 010-0000-0000. 갑자기 가슴이 아파요");
        assertTrue(result.canForward() && result.maskedText().isPresent() && result.emergency().immediate119());
        assertTrue(!result.requireMaskedText().contains("김가온") && !result.requireMaskedText().contains("010-0000-0000"));
        assertTrue(!result.toString().contains("김가온") && !result.toString().contains("가슴이"));
    }

    @Test
    void maskingFailureBlocksForwardingWhileKeepingEmergencyRulesOnRawInput() {
        TextMasker failed = text -> { throw new IllegalStateException(text); };
        PreprocessingResult result = new ConsultationPreprocessor(failed, detector)
                .preprocess("제 이름은 김가온입니다. 숨을 못 쉬어요");
        AtomicBoolean externalWasCalled = new AtomicBoolean();
        java.util.function.Consumer<String> external = text -> externalWasCalled.set(true);
        MaskingException error = assertThrows(MaskingException.class,
                () -> external.accept(result.requireMaskedText()));
        assertTrue(!externalWasCalled.get() && !result.canForward());
        assertTrue(result.maskedText().isEmpty() && result.emergency().immediate119());
        assertTrue(error.getCause() == null && !error.getMessage().contains("김가온"));
        assertFalse(result.toString().contains("김가온"));
        PreprocessingResult nullResult = new ConsultationPreprocessor(text -> null, detector).preprocess("기침이 나요");
        assertFalse(nullResult.canForward());
    }

    @Test
    void overmaskingAndLaterRuleFailuresCannotHideEmergencyGuidance() {
        TextMasker overmasking = text -> new MaskedText("[주소]", java.util.Map.of("ADDRESS", 1));
        PreprocessingResult result = new ConsultationPreprocessor(overmasking, detector).preprocess("숨을 못 쉬어요");
        assertTrue(result.emergency().immediate119());
        EmergencyRuleDetector broken = new EmergencyRuleDetector() {
            @Override public EmergencyAssessment detect(String text) { throw new IllegalStateException(text); }
        };
        PreprocessingResult fallback = new ConsultationPreprocessor(masker, broken).preprocess("숨을 못 쉬어요");
        assertTrue(fallback.emergency().immediate119() && fallback.emergency().ruleIds().contains("RULE_UNAVAILABLE"));
        assertTrue(fallback.emergency().guidance().contains("119"));
    }

    @Test
    void validatesBeforeMaskingAndUsesExisting601Error() {
        TextMasker mustNotRun = text -> { fail("validation must run before masking"); return null; };
        ConsultationPreprocessor service = new ConsultationPreprocessor(mustNotRun, detector);
        for (String text : new String[]{null, "", " \n\t", "\u00a0\u200b", "가".repeat(1_001)}) {
            ApiException error = assertThrows(ApiException.class, () -> service.preprocess(text));
            assertTrue(error.error == ApiError.INPUT && error.error.code == 601 && error.error.status == 400);
        }
        ConsultationPreprocessor valid = new ConsultationPreprocessor(masker, detector);
        assertTrue(valid.preprocess("가".repeat(1_000)).canForward());
        assertTrue(valid.preprocess("\ud83d\ude42".repeat(1_000)).canForward(), "count Unicode code points, not UTF-16 units");
    }
}
