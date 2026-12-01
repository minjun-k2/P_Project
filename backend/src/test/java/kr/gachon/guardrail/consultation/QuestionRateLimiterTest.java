package kr.gachon.guardrail.consultation;

import java.time.Clock;
import java.time.Instant;
import java.time.ZoneId;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import kr.gachon.guardrail.preprocessing.EmergencyRuleDetector;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class QuestionRateLimiterTest {
    @Test
    void rollingLimitIsPerAccountAndExpiresAfterOneMinute() {
        MutableClock clock = new MutableClock();
        QuestionRateLimiter limiter = new QuestionRateLimiter(clock);
        var emergency = new EmergencyRuleDetector().detect("숨을 못 쉬어요");
        for (int i = 0; i < 10; i++) limiter.acquire(1, emergency);
        var error = assertThrows(QuestionRateLimiter.LimitExceeded.class, () -> limiter.acquire(1, emergency));
        assertTrue(error.retryAfter == 60 && error.emergency.immediate119());
        limiter.acquire(2, emergency);
        clock.millis = 59_999;
        assertThrows(QuestionRateLimiter.LimitExceeded.class, () -> limiter.acquire(1, emergency));
        clock.millis = 60_000;
        limiter.acquire(1, emergency);
    }

    @Test
    void concurrentRequestsCannotExceedTen() throws Exception {
        QuestionRateLimiter limiter = new QuestionRateLimiter(new MutableClock());
        var emergency = new EmergencyRuleDetector().detect("기침이 나요");
        var pool = Executors.newFixedThreadPool(4);
        try {
            List<Future<Boolean>> results = new ArrayList<>();
            for (int i = 0; i < 20; i++) results.add(pool.submit(() -> {
                try { limiter.acquire(1, emergency); return true; }
                catch (QuestionRateLimiter.LimitExceeded exception) { return false; }
            }));
            int admitted = 0;
            for (Future<Boolean> result : results) if (result.get()) admitted++;
            assertEquals(10, admitted);
        } finally { pool.shutdownNow(); }
    }

    private static class MutableClock extends Clock {
        long millis;
        @Override public ZoneId getZone() { return ZoneId.of("UTC"); }
        @Override public Clock withZone(ZoneId zone) { return this; }
        @Override public Instant instant() { return Instant.ofEpochMilli(millis); }
        @Override public long millis() { return millis; }
    }
}
