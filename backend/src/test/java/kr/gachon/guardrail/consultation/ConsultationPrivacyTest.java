package kr.gachon.guardrail.consultation;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.time.LocalDateTime;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;
import kr.gachon.guardrail.auth.AccountService;
import kr.gachon.guardrail.auth.AuthenticatedUser;
import kr.gachon.guardrail.preprocessing.ConsultationPreprocessor;
import kr.gachon.guardrail.preprocessing.EmergencyRuleDetector;
import kr.gachon.guardrail.preprocessing.RegexPiiMasker;
import kr.gachon.guardrail.preprocessing.TextMasker;
import org.junit.jupiter.api.Test;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;
import static org.junit.jupiter.api.Assertions.*;

class ConsultationPrivacyTest {
    private final AuthenticatedUser principal = new AuthenticatedUser(1, "USER", "test-only-session");

    @Test
    void maskingFailureCannotPersistContentEvenWithConsentAndRetains119() {
        TextMasker broken = text -> { throw new IllegalArgumentException(text); };
        MetadataOnlyRepository repository = new MetadataOnlyRepository();
        var result = service(true, broken, repository).question(principal, null,
                new ConsultationRequests.Question("제 이름은 김가온입니다. 숨을 못 쉬어요"));
        assertTrue(result.get("session_id") == null && result.get("message_id") == null);
        assertTrue(((Map<?, ?>) result.get("emergency")).get("level").equals("IMMEDIATE_119"));
        assertTrue(repository.metadata.contains("MASKING_FAILED") && !repository.metadata.contains("김가온")
                && !repository.metadata.contains("숨을"));
    }

    @Test
    void noConsentPersistsOnlyMetadataAndRetriesCollidingIds() {
        MetadataOnlyRepository repository = new MetadataOnlyRepository();
        repository.collisions.set(2);
        var result = service(false, new RegexPiiMasker(new ObjectMapper()), repository).question(principal, null,
                new ConsultationRequests.Question("제 이름은 김가온입니다. 010-0000-0000"));
        assertTrue(result.get("session_id") == null && result.get("message_id") == null);
        assertTrue(repository.inserts.get() == 3 && repository.lastId.length() == 20);
        assertTrue(repository.metadata.contains("AI_NOT_CONNECTED") && !repository.metadata.contains("김가온")
                && !repository.metadata.contains("010-0000-0000"));
    }

    private ConsultationService service(boolean consent, TextMasker masker, ConsultationRepository repository) {
        AccountService accounts = new AccountService(null, null, new BCryptPasswordEncoder(4), null) {
            @Override public CurrentAccount lockCurrentAccount(AuthenticatedUser user) { return new CurrentAccount(1, consent); }
        };
        return new ConsultationService(accounts, repository,
                new ConsultationPreprocessor(masker, new EmergencyRuleDetector()), masker,
                new QuestionRateLimiter(), new CheckProcessingService(), null, new ObjectMapper(),
                new ConsultationLlmService(new kr.gachon.guardrail.llm.OpenAiClient(
                        new kr.gachon.guardrail.llm.OpenAiSettings("", "", 8192, 1024, 3, 25, false,
                                new org.springframework.core.env.StandardEnvironment()), new ObjectMapper()),
                        repository, accounts, masker, new ObjectMapper(), new org.springframework.jdbc.datasource.DataSourceTransactionManager()));
    }

    private static class MetadataOnlyRepository extends ConsultationRepository {
        String metadata;
        String lastId;
        AtomicInteger inserts = new AtomicInteger();
        AtomicInteger collisions = new AtomicInteger();
        MetadataOnlyRepository() { super(null); }
        @Override public long createSession(long userId, String title, LocalDateTime now) {
            fail("Session must not be persisted"); return -1;
        }
        @Override public long createMessage(long id, String text, LocalDateTime now) {
            fail("Message must not be persisted"); return -1;
        }
        @Override public boolean createUnchecked(String id, long userId, Long messageId, String level,
                                                 String metadata, LocalDateTime now) {
            assertNull(messageId);
            this.metadata = metadata;
            lastId = id;
            inserts.incrementAndGet();
            return collisions.getAndDecrement() <= 0;
        }
    }
}
