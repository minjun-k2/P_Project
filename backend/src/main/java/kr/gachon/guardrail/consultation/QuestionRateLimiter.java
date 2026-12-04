package kr.gachon.guardrail.consultation;

import java.time.Clock;
import java.util.ArrayDeque;
import java.util.HashMap;
import java.util.Map;
import kr.gachon.guardrail.preprocessing.EmergencyAssessment;
import org.springframework.stereotype.Component;

/** Per-account rolling minute, shared by both question endpoints in this single backend instance. */
@Component
public class QuestionRateLimiter {
    private final Clock clock;
    private final Map<Long, ArrayDeque<Long>> windows = new HashMap<>();

    public QuestionRateLimiter() { this(Clock.systemUTC()); }
    QuestionRateLimiter(Clock clock) { this.clock = clock; }

    public synchronized void acquire(long userId, EmergencyAssessment emergency) {
        long now = clock.millis();
        windows.entrySet().removeIf(e -> e.getValue().isEmpty() || e.getValue().getLast() <= now - 60_000);
        if (!windows.containsKey(userId) && windows.size() >= 10_000) throw new LimitExceeded(60, emergency);
        ArrayDeque<Long> window = windows.computeIfAbsent(userId, ignored -> new ArrayDeque<>());
        while (!window.isEmpty() && window.getFirst() <= now - 60_000) window.removeFirst();
        if (window.size() >= 10) {
            throw new LimitExceeded((int) Math.max(1, (window.getFirst() + 60_000 - now + 999) / 1_000), emergency);
        }
        window.addLast(now);
    }

    public static final class LimitExceeded extends RuntimeException {
        public final int retryAfter;
        public final EmergencyAssessment emergency;
        public LimitExceeded(int retryAfter, EmergencyAssessment emergency) {
            super("호출 한도 초과");
            this.retryAfter = retryAfter;
            this.emergency = emergency;
        }
    }
}
