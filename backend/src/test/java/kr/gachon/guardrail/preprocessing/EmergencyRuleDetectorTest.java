package kr.gachon.guardrail.preprocessing;

import java.util.List;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class EmergencyRuleDetectorTest {
    private final EmergencyRuleDetector detector = new EmergencyRuleDetector();

    @Test
    void detectsDirectAndContextualEmergencyExpressions() {
        List<String> examples = List.of(
                "호흡정지입니다", "숨을 안 쉬어요", "숨을 쉬지 않아요", "숨 을 못 쉬 어 요",
                "심정지", "심장이 멈췄어요", "맥박이 없어요", "의식이 없어요", "의식장애가 있어요",
                "깨워도 반응이 없어요", "정신을 잃었어요", "갑자기 마비가 왔어요", "한쪽 팔에 힘이 없어요",
                "갑자기 가슴이 아파요", "가슴이 조이고 식은땀이 나요", "갑자기 호흡곤란이 생겼어요",
                "숨이 차고 입술이 파래요", "피를 토하는데 멈추지 않아요", "갑자기 토혈을 했어요",
                "갑자기 흉통이 없지는 않아요", "갑자기 가슴이 아프지 않은 건 아니에요",
                "흉통은 없지만 숨을 못 쉬어요", "의식이 없는데 숨을 쉬어요", "심 정 지", "숨\u200B을 못 쉬어요",
                "갑자기 가슴에 통증이 생겨요", "갑자기 숨을 쉬기가 힘들어요", "의식이 흐릿해요"
        );
        // No raw example is included in assertion messages or parameterized-test display names.
        for (int i = 0; i < examples.size(); i++) {
            assertTrue(detector.detect(examples.get(i)).immediate119(), "emergency case " + i);
        }
    }

    @Test
    void respectsExplicitDenialAndClauseLocalContext() {
        List<String> examples = List.of(
                "기침이 나요", "마비는 없어요", "심정지는 아니에요", "의식장애는 없습니다",
                "갑자기 가슴이 아프지 않아요", "갑자기 흉통은 없고 기침만 해요",
                "호흡곤란은 없고 식은땀도 없어요", "갑자기는 아니고 가슴이 아파요",
                "갑자기 알림이 왔어요. 가슴이 아파요", "어제 넘어졌어요. 오늘은 두통이 있어요",
                "토혈은 안 했어요. 갑자기 기침만 나요", "갑자기 토혈을 안 했어요"
        );
        for (int i = 0; i < examples.size(); i++) {
            EmergencyAssessment result = detector.detect(examples.get(i));
            assertTrue(result.level() == EmergencyLevel.GENERAL && result.ruleIds().isEmpty(), "denial/context case " + i);
            assertTrue(result.guidance().contains("안전하다는 뜻이 아닙니다"));
        }
    }

    @Test
    void ambiguousDenialDoesNotSuppressAndGuidanceCannotBeDowngraded() {
        EmergencyAssessment result = detector.detect("갑자기 흉통이 없을까요? 숨을 못 쉬어요");
        assertTrue(result.immediate119());
        assertTrue(result.retainAtLeast(EmergencyLevel.GENERAL) == EmergencyLevel.IMMEDIATE_119);
        assertTrue(result.retainAtLeast(EmergencyLevel.URGENT_CARE) == EmergencyLevel.IMMEDIATE_119);
        assertTrue(result.retainAtLeast(null) == EmergencyLevel.IMMEDIATE_119);
        assertTrue(result.guidance().contains("119") && result.guidance().contains("기다리지"));
        assertThrows(UnsupportedOperationException.class, () -> result.ruleIds().add("X"));
        assertTrue(EmergencyLevel.GENERAL.atLeast(EmergencyLevel.URGENT_CARE) == EmergencyLevel.URGENT_CARE);
    }
}
