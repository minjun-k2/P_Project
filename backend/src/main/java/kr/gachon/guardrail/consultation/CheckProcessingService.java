package kr.gachon.guardrail.consultation;

import java.util.Map;
import kr.gachon.guardrail.preprocessing.EmergencyAssessment;
import kr.gachon.guardrail.preprocessing.PreprocessingResult;
import org.springframework.stereotype.Service;

/** Rule guidance and legacy unconfigured response. Model inspection is still disconnected. */
@Service
public class CheckProcessingService {
    static final String PRODUCER = "consultation-prototype-1";
    public static final String AI_NOT_CONNECTED = "AI_NOT_CONNECTED";
    public static final String MASKING_FAILED = "MASKING_FAILED";

    public String unavailableReason(PreprocessingResult result) {
        return result.canForward() ? AI_NOT_CONNECTED : MASKING_FAILED;
    }

    public Map<String, Object> inspection(String reason) {
        return Map.of("performed", false, "reason", reason, "message", MASKING_FAILED.equals(reason)
                ? "개인정보 가림에 실패하여 저장·외부 전달을 차단했습니다."
                : "외부 LLM 키 또는 모델이 설정되지 않아 답변 생성과 자체 검사를 수행하지 않았습니다.");
    }

    public static Map<String, Object> emergency(EmergencyAssessment result) {
        return Map.of("level", result.level().name(), "by", "RULE", "guidance", result.guidance());
    }
}
