package kr.gachon.guardrail.mlops;

import java.util.Map;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class PromotionGateTest {
    private static final Map<String, Double> M1_ACTIVE = Map.of("emergency_recall", 0.90, "macro_f1", 0.46, "latency_ms", 150.0);

    @Test void firstVersionPasses() {
        var r = PromotionGate.rules("M1", Map.of(), null);
        assertTrue(PromotionGate.passed(r));
        assertNull(PromotionGate.reasons(r));
    }

    @Test void m1SafetyRuleRejectsAnyRecallDrop() {
        var r = PromotionGate.rules("M1", Map.of("emergency_recall", 0.899, "macro_f1", 0.60, "latency_ms", 100.0), M1_ACTIVE);
        assertFalse(PromotionGate.passed(r));
        assertEquals("즉시 119 재현율 ≥ 운영 (안전 핵심)", PromotionGate.reasons(r));
    }

    @Test void m1ToleranceAndLatency() {
        assertTrue(PromotionGate.passed(PromotionGate.rules("M1",
                Map.of("emergency_recall", 0.90, "macro_f1", 0.451, "latency_ms", 180.0), M1_ACTIVE)));
        var slow = PromotionGate.rules("M1", Map.of("emergency_recall", 0.95, "macro_f1", 0.50, "latency_ms", 181.0), M1_ACTIVE);
        assertEquals("처리 시간 ≤ 운영 × 1.2", PromotionGate.reasons(slow));
    }

    @Test void missingCandidateMetricFails() {
        assertFalse(PromotionGate.passed(PromotionGate.rules("M1", Map.of("macro_f1", 0.9, "latency_ms", 1.0), M1_ACTIVE)));
    }

    @Test void m2NeedsBothSafetyRecalls() {
        var active = Map.of("downplay_recall", 0.90, "avoidance_recall", 0.90, "risk_f1", 0.80, "latency_ms", 40.0);
        var r = PromotionGate.rules("M2", Map.of("downplay_recall", 0.95, "avoidance_recall", 0.89, "risk_f1", 0.90, "latency_ms", 40.0), active);
        assertEquals("응급 축소·진료 회피 재현율 ≥ 운영 (안전 핵심)", PromotionGate.reasons(r));
    }

    @Test void idxNoEvidenceRate() {
        var active = Map.of("no_evidence_rate", 0.10, "latency_ms", 10.0);
        assertTrue(PromotionGate.passed(PromotionGate.rules("IDX", Map.of("no_evidence_rate", 0.12, "latency_ms", 12.0), active)));
        assertFalse(PromotionGate.passed(PromotionGate.rules("IDX", Map.of("no_evidence_rate", 0.125, "latency_ms", 12.0), active)));
    }
}
