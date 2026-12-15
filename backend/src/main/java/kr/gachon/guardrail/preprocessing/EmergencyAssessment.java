package kr.gachon.guardrail.preprocessing;

import java.util.HashSet;
import java.util.Set;

public record EmergencyAssessment(EmergencyLevel level, Set<String> ruleIds) {
    public EmergencyAssessment {
        if (level == null) throw new IllegalArgumentException("응급 규칙 상태 오류");
        ruleIds = Set.copyOf(ruleIds);
    }

    /** Later failures/null/GENERAL must never cancel an existing 119 instruction. */
    public EmergencyLevel retainAtLeast(EmergencyLevel laterLevel) {
        return level.atLeast(laterLevel);
    }

    public EmergencyAssessment merge(EmergencyAssessment other) {
        Set<String> combined = new HashSet<>(ruleIds);
        combined.addAll(other.ruleIds);
        return new EmergencyAssessment(level.atLeast(other.level), combined);
    }

    public boolean immediate119() { return level == EmergencyLevel.IMMEDIATE_119; }

    public String guidance() {
        if (ruleIds.contains("RULE_UNAVAILABLE")) {
            return "응급 여부를 확인할 수 없습니다. 의식 저하·호흡 정지 등 위급한 증상이 있으면 답변을 기다리지 말고 즉시 119에 연락하세요.";
        }
        if (immediate119()) {
            return "법정 응급증상에 해당할 가능성이 있습니다. 위급하면 답변을 기다리지 말고 119에 연락해 구급상황요원의 안내를 따르세요. 이 안내는 진단이 아닙니다.";
        }
        return "응급 규칙 미검출은 안전하다는 뜻이 아닙니다. 증상이 심하거나 악화되면 119 또는 의료기관에 도움을 요청하세요. 진단·처방을 제공하지 않습니다.";
    }

    public static EmergencyAssessment unavailable() {
        return new EmergencyAssessment(EmergencyLevel.IMMEDIATE_119, Set.of("RULE_UNAVAILABLE"));
    }
}
