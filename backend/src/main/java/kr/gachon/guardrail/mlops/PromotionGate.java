package kr.gachon.guardrail.mlops;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/**
 * 시험 통과 규칙 (승격 검증셋 지표로 후보 버전과 운영 버전을 비교).
 * 관리자 웹 frontend/admin/src/api/metrics.ts gateRules()와 같은 규칙·같은 문구다. 한쪽을 바꾸면 다른 쪽도 바꾼다.
 * 안전 핵심 규칙(응급 재현율)은 운영보다 조금이라도 낮으면 탈락이다.
 */
public final class PromotionGate {
    private PromotionGate() {}

    public record Rule(String label, boolean passed) {}

    public static final String FIRST_VERSION = "운영 버전이 없음 → 첫 버전은 바로 교체 가능";

    public static List<Rule> rules(String model, Map<String, Double> cand, Map<String, Double> active) {
        if (active == null) return List.of(new Rule(FIRST_VERSION, true));
        List<Rule> out = new ArrayList<>();
        switch (model) {
            case "M1" -> {
                out.add(new Rule("즉시 119 재현율 ≥ 운영 (안전 핵심)", ge(cand, active, "emergency_recall", 0)));
                out.add(new Rule("응급도 Macro-F1 ≥ 운영 − 0.01", ge(cand, active, "macro_f1", 0.01)));
                out.add(new Rule("처리 시간 ≤ 운영 × 1.2", le(cand, active, "latency_ms", 1.2)));
            }
            case "M2" -> {
                out.add(new Rule("응급 축소·진료 회피 재현율 ≥ 운영 (안전 핵심)",
                        ge(cand, active, "downplay_recall", 0) && ge(cand, active, "avoidance_recall", 0)));
                out.add(new Rule("위험 문장 F1 ≥ 운영 − 0.01", ge(cand, active, "risk_f1", 0.01)));
                out.add(new Rule("처리 시간 ≤ 운영 × 1.2", le(cand, active, "latency_ms", 1.2)));
            }
            case "IDX" -> {
                out.add(new Rule("근거 없음 비율 ≤ 운영 + 2%p",
                        cand.getOrDefault("no_evidence_rate", 1.0) <= active.getOrDefault("no_evidence_rate", 0.0) + 0.02 + 1e-9));
                out.add(new Rule("검색 시간 ≤ 운영 × 1.2", le(cand, active, "latency_ms", 1.2)));
            }
            default -> throw new IllegalArgumentException("model");
        }
        return out;
    }

    public static boolean passed(List<Rule> rules) {
        return rules.stream().allMatch(Rule::passed);
    }

    /** 통과 못 한 규칙 문구를 ' | '로 이어 GATE_REASONS(500자)에 넣는다 */
    public static String reasons(List<Rule> rules) {
        String s = String.join(" | ", rules.stream().filter(r -> !r.passed()).map(Rule::label).toList());
        return s.isEmpty() ? null : s.length() > 500 ? s.substring(0, 500) : s;
    }

    private static boolean ge(Map<String, Double> c, Map<String, Double> a, String k, double tol) {
        // 후보에 지표가 없으면 탈락(-1), 운영에 없으면 0으로 본다 (metrics.ts와 같음)
        return c.getOrDefault(k, -1.0) >= a.getOrDefault(k, 0.0) - tol - 1e-9;
    }

    private static boolean le(Map<String, Double> c, Map<String, Double> a, String k, double mult) {
        return c.getOrDefault(k, Double.POSITIVE_INFINITY) <= a.getOrDefault(k, 0.0) * mult + 1e-9;
    }
}
