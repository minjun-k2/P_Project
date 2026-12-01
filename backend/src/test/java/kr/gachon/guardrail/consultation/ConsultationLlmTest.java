package kr.gachon.guardrail.consultation;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.sql.Timestamp;
import java.time.LocalDateTime;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import kr.gachon.guardrail.auth.AccountService;
import kr.gachon.guardrail.auth.AuthenticatedUser;
import kr.gachon.guardrail.common.ApiError;
import kr.gachon.guardrail.common.ApiException;
import kr.gachon.guardrail.llm.OpenAiClient;
import kr.gachon.guardrail.llm.OpenAiSettings;
import kr.gachon.guardrail.preprocessing.ConsultationPreprocessor;
import kr.gachon.guardrail.preprocessing.EmergencyRuleDetector;
import kr.gachon.guardrail.preprocessing.RegexPiiMasker;
import kr.gachon.guardrail.preprocessing.TextMasker;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.core.env.StandardEnvironment;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.support.AbstractPlatformTransactionManager;
import org.springframework.transaction.support.DefaultTransactionStatus;
import org.springframework.transaction.support.TransactionTemplate;
import static org.junit.jupiter.api.Assertions.*;

/** In-memory repository and synthetic client: never uses real SQL, accounts, OpenAI or medical results. */
class ConsultationLlmTest {
    private final ObjectMapper json = new ObjectMapper();
    private final AuthenticatedUser principal = new AuthenticatedUser(1, "USER", "synthetic-session");
    private final Repo repository = new Repo();
    private final LocalTransactions manager = new LocalTransactions();
    private final TransactionTemplate tx = new TransactionTemplate(manager);
    private final AtomicInteger calls = new AtomicInteger();
    private final CountDownLatch gate = new CountDownLatch(1);
    private volatile boolean consent = true;
    private volatile boolean validSession = true;
    private volatile String failureReason;
    private volatile List<OpenAiClient.Message> sent = List.of();
    private ConsultationLlmService llm;

    private ConsultationService service(boolean preview, TextMasker masker) {
        var environment = new StandardEnvironment(); environment.setActiveProfiles("dev");
        var settings = new OpenAiSettings("synthetic-key", "fixture-model", 8192, 1024, 1, 3, preview, environment);
        AccountService accounts = new AccountService(null, null, new BCryptPasswordEncoder(4), null) {
            @Override public CurrentAccount lockCurrentAccount(AuthenticatedUser user) {
                if (!validSession) throw new ApiException(ApiError.TOKEN);
                return new CurrentAccount(user.userId(), consent);
            }
        };
        var client = new OpenAiClient(settings, json) {
            @Override public Reply generate(List<Message> messages) {
                assertFalse(org.springframework.transaction.support.TransactionSynchronizationManager.isActualTransactionActive());
                calls.incrementAndGet(); sent = List.copyOf(messages);
                try { assertTrue(gate.await(3, TimeUnit.SECONDS)); } catch (InterruptedException ignored) { throw new Failure("LLM_INTERRUPTED"); }
                if (failureReason != null) throw new Failure(failureReason);
                return new Reply("가상 답변 문구. 제 이름은 김가온입니다. fixture@example.com", 12, 15);
            }
        };
        llm = new ConsultationLlmService(client, repository, accounts, masker, json, manager);
        return new ConsultationService(accounts, repository, new ConsultationPreprocessor(masker, new EmergencyRuleDetector()), masker,
                new QuestionRateLimiter(), new CheckProcessingService(), null, json, llm);
    }
    private TextMasker masker() { return new RegexPiiMasker(json); }
    private Map<String, Object> ask(ConsultationService service, Long session, String question) {
        return tx.execute(status -> service.question(principal, session, new ConsultationRequests.Question(question)));
    }
    private Map<String, Object> read(ConsultationService service, String id) { return tx.execute(status -> service.check(principal, id)); }
    private void waitFor(java.util.function.BooleanSupplier condition) throws Exception {
        for (int i = 0; i < 200; i++) { if (condition.getAsBoolean()) return; Thread.sleep(5); }
        fail("Synthetic operation did not settle");
    }
    @AfterEach void stop() { gate.countDown(); if (llm != null) llm.shutdown(); }

    @Test void returns202AndEmergencyBeforeExternalAnswerAndNeverClaimsModelInspection() throws Exception {
        var service = service(true, masker());
        var response = ask(service, null, "제 이름은 김가온입니다. 숨을 못 쉬어요");
        assertEquals("RUNNING", response.get("status"));
        assertEquals("IMMEDIATE_119", ((Map<?, ?>) response.get("emergency")).get("level"));
        String id = (String) response.get("check_id");
        assertNull(read(service, id).get("answer"));
        gate.countDown(); waitFor(() -> "FAILED".equals(repository.rows.get(id).get("STATUS")));
        var result = read(service, id);
        assertEquals("UNCHECKED", result.get("final_grade"));
        assertEquals(false, ((Map<?, ?>) result.get("inspection")).get("performed"));
        assertEquals(List.of(), result.get("sentences"));
        assertEquals("IMMEDIATE_119", ((Map<?, ?>) result.get("emergency")).get("level"));
        assertFalse(((String) result.get("answer")).contains("김가온"));
        assertFalse(((String) result.get("answer")).contains("fixture@example.com"));
        assertEquals(1, repository.answerTasks.get());
    }

    @Test void missingConsentKeepsTextOutOfDatabaseAndPreviewIsTemporaryOnly() throws Exception {
        consent = false; var service = service(true, masker());
        var response = ask(service, null, "제 이름은 김가온입니다. 가상 질문");
        assertNull(response.get("session_id")); assertNull(response.get("message_id")); assertEquals(0, repository.messages.get());
        String id = (String) response.get("check_id"); gate.countDown();
        waitFor(() -> "FAILED".equals(repository.rows.get(id).get("STATUS")));
        waitFor(() -> read(service, id).get("answer") != null);
        assertNull(repository.rows.get(id).get("ANSWER_MASKED"));
        assertFalse(repository.rows.get(id).get("PROCESSING_METADATA").toString().contains("가상 답변"));
        assertFalse(sent.get(0).content.contains("김가온"));
        llm.clearPreviews(1); assertNull(read(service, id).get("answer"));
    }

    @Test void ordinaryModeWithholdsGeneratedAnswersInBothResultAndHistory() throws Exception {
        var service = service(false, masker()); var response = ask(service, null, "가상 질문");
        String id = (String) response.get("check_id"); gate.countDown();
        waitFor(() -> "FAILED".equals(repository.rows.get(id).get("STATUS")));
        assertNull(read(service, id).get("answer"));
        tx.execute(status -> service.detail(principal, 42));
        assertFalse(repository.historyPreview);
        assertNotNull(repository.rows.get(id).get("ANSWER_MASKED")); assertEquals(0, repository.aiMessages.get());
    }

    @Test void remasksRecentContextAndDoesNotExposeAnotherUsersSession() throws Exception {
        repository.context = List.of(new OpenAiClient.Message("user", "제 이름은 김가온입니다. 가상 이전 질문"),
                new OpenAiClient.Message("assistant", "fixture@example.com 가상 이전 답변"));
        var service = service(true, masker()); var response = ask(service, 42L, "가상 후속 질문");
        waitFor(() -> calls.get() == 1); assertEquals(3, sent.size());
        assertFalse(sent.stream().anyMatch(message -> message.content.contains("김가온") || message.content.contains("fixture@example.com")));
        assertThrows(ApiException.class, () -> ask(service, 77L, "다른 사용자 가상 질문"));
        gate.countDown(); waitFor(() -> "FAILED".equals(repository.rows.get(response.get("check_id")).get("STATUS")));
    }

    @Test void maskingFailureNeverCallsExternalServiceButKeepsEmergency() throws Exception {
        var service = service(true, text -> { throw new IllegalArgumentException("synthetic exception only"); });
        var response = ask(service, null, "숨을 못 쉬어요");
        assertEquals("FAILED", response.get("status")); assertEquals(0, calls.get());
        assertEquals("IMMEDIATE_119", ((Map<?, ?>) response.get("emergency")).get("level"));
    }

    @Test void contextMaskingFailureStopsBeforeSendingAndIsTerminal() throws Exception {
        repository.context = List.of(new OpenAiClient.Message("user", "synthetic-blocked-context"));
        var delegate = masker(); var service = service(true, text -> {
            if (text.equals("synthetic-blocked-context")) throw new IllegalArgumentException(); return delegate.mask(text);
        });
        var response = ask(service, 42L, "가상 새 질문");
        assertEquals("FAILED", response.get("status")); assertEquals(0, calls.get());
        assertEquals("CONTEXT_MASKING_FAILED", ((Map<?, ?>) response.get("inspection")).get("reason"));
    }

    @Test void consentRevocationDuringGenerationPreventsAnswerPersistence() throws Exception {
        var service = service(true, masker()); var response = ask(service, null, "가상 질문");
        waitFor(() -> calls.get() == 1); consent = false; gate.countDown();
        String id = (String) response.get("check_id"); waitFor(() -> "FAILED".equals(repository.rows.get(id).get("STATUS")));
        assertNull(repository.rows.get(id).get("ANSWER_MASKED")); assertEquals(0, repository.aiMessages.get());
    }

    @Test void deletionAndLogoutDuringGenerationCannotResurrectAnswer() throws Exception {
        var service = service(true, masker()); var response = ask(service, null, "가상 질문");
        waitFor(() -> calls.get() == 1);
        String id = (String) response.get("check_id");
        repository.rows.get(id).remove("USER_ID"); validSession = false; gate.countDown(); Thread.sleep(30);
        assertNull(repository.rows.get(id).get("ANSWER_MASKED")); assertEquals(0, repository.aiMessages.get());
    }

    @Test void concurrentQuestionForSameAccountIsRejectedBeforeSavingAndKeepsEmergency() throws Exception {
        var service = service(true, masker()); ask(service, null, "가상 첫 질문"); waitFor(() -> calls.get() == 1);
        var failure = assertThrows(QuestionRateLimiter.LimitExceeded.class, () -> ask(service, null, "숨을 못 쉬어요"));
        assertEquals(2, failure.retryAfter); assertEquals("IMMEDIATE_119", failure.emergency.level().name());
        assertEquals(1, calls.get()); assertEquals(1, repository.messages.get());
    }

    @Test void rollbackDoesNotCallOpenAiAndReleasesCapacity() throws Exception {
        var service = service(true, masker());
        tx.executeWithoutResult(status -> { service.question(principal, null, new ConsultationRequests.Question("가상 롤백 질문")); status.setRollbackOnly(); });
        assertEquals(0, calls.get());
        var next = ask(service, null, "가상 정상 질문"); assertEquals("RUNNING", next.get("status"));
    }

    @Test void providerFailureReports612AndRetainsEmergencyWithoutAnAnswer() throws Exception {
        failureReason = "LLM_AUTH_FAILED";
        var service = service(true, masker()); var response = ask(service, null, "숨을 못 쉬어요");
        String id = (String) response.get("check_id"); gate.countDown();
        waitFor(() -> "FAILED".equals(repository.rows.get(id).get("STATUS")));
        var result = read(service, id);
        assertNull(result.get("answer")); assertEquals(612, ((Map<?, ?>) result.get("error")).get("code"));
        assertEquals("IMMEDIATE_119", ((Map<?, ?>) result.get("emergency")).get("level")); assertEquals(1, calls.get());
    }

    @Test void answerMaskingFailureDiscardsGeneratedTextInsteadOfPublishingOriginal() throws Exception {
        var delegate = masker(); var service = service(true, text -> {
            if (text.contains("가상 답변 문구")) throw new IllegalArgumentException("synthetic mask failure"); return delegate.mask(text);
        });
        var response = ask(service, null, "가상 질문"); String id = (String) response.get("check_id"); gate.countDown();
        waitFor(() -> "FAILED".equals(repository.rows.get(id).get("STATUS")));
        assertEquals("ANSWER_MASKING_FAILED", ((Map<?, ?>) read(service, id).get("inspection")).get("reason"));
        assertNull(repository.rows.get(id).get("ANSWER_MASKED")); assertEquals(0, repository.answerTasks.get());
    }

    @Test void abandonedGenerationExpiresAndLateCompletionCannotRepublish() throws Exception {
        var service = service(true, masker()); var response = ask(service, null, "가상 질문"); String id = (String) response.get("check_id");
        waitFor(() -> calls.get() == 1);
        repository.rows.get(id).put("REQUESTED_AT", Timestamp.valueOf(LocalDateTime.now(java.time.ZoneId.of("Asia/Seoul")).minusSeconds(70)));
        assertEquals("FAILED", read(service, id).get("status"));
        gate.countDown(); Thread.sleep(30);
        assertNull(repository.rows.get(id).get("ANSWER_MASKED")); assertEquals(0, repository.aiMessages.get());
    }

    @Test void transientPreviewIsPublishedBeforeTerminalStateCommit() throws Exception {
        consent = false; var service = service(true, masker());
        var visibleAtCommit = new AtomicInteger(-1);
        repository.beforeCommit = () -> {
            var row = repository.rows.values().iterator().next();
            visibleAtCommit.set(llm.result(row, 1).get("answer") == null ? 0 : 1);
        };
        ask(service, null, "가상 저장 미동의 질문"); gate.countDown();
        waitFor(() -> visibleAtCommit.get() >= 0);
        assertEquals(1, visibleAtCommit.get());
    }

    private static class LocalTransactions extends AbstractPlatformTransactionManager {
        @Override protected Object doGetTransaction() { return new Object(); }
        @Override protected void doBegin(Object transaction, TransactionDefinition definition) {}
        @Override protected void doCommit(DefaultTransactionStatus status) {}
        @Override protected void doRollback(DefaultTransactionStatus status) {}
    }
    private static class Repo extends ConsultationRepository {
        final Map<String, Map<String, Object>> rows = new ConcurrentHashMap<>();
        final AtomicInteger messages = new AtomicInteger(); final AtomicInteger answerTasks = new AtomicInteger(); final AtomicInteger aiMessages = new AtomicInteger();
        volatile List<OpenAiClient.Message> context = List.of(); volatile boolean historyPreview;
        volatile Runnable beforeCommit;
        Repo() { super(null); }
        @Override public void requireOwner(long session, long user) { if (session != 42) throw new ApiException(ApiError.FORBIDDEN); }
        @Override public long createSession(long user, String title, LocalDateTime now) { return 42; }
        @Override public long createMessage(long session, String text, LocalDateTime now) { return messages.incrementAndGet(); }
        @Override public boolean createUnchecked(String id, long user, Long message, String level, String metadata, LocalDateTime now) {
            var row = new ConcurrentHashMap<String, Object>(); row.put("CHECK_ID", id); row.put("USER_ID", user);
            if (message != null) row.put("MESSAGE_ID", message);
            row.put("STATUS", "FAILED"); row.put("EMERGENCY_LEVEL", level); row.put("PROCESSING_METADATA", metadata);
            row.put("REQUESTED_AT", Timestamp.valueOf(now)); rows.put(id, row); return true;
        }
        @Override public void beginGeneration(String id, String metadata) { rows.get(id).put("PROCESSING_METADATA", metadata); rows.get(id).put("STATUS", "RUNNING"); }
        @Override public void generationUnavailable(String id, String metadata, LocalDateTime now) { rows.get(id).put("PROCESSING_METADATA", metadata); rows.get(id).put("STATUS", "FAILED"); }
        @Override public Map<String, Object> check(String id, long user) {
            var row = rows.get(id); if (row == null || !Long.valueOf(user).equals(row.get("USER_ID"))) throw new ApiException(ApiError.FORBIDDEN); return row;
        }
        @Override public List<OpenAiClient.Message> recentContext(long session, long before) { return context; }
        @Override public boolean finishGeneration(String id, long user, String answer, String model, String metadata, boolean save, boolean preview, LocalDateTime now) {
            var row = rows.get(id);
            if (!Long.valueOf(user).equals(row.get("USER_ID")) || !"RUNNING".equals(row.get("STATUS"))) return false;
            if (save && answer != null) row.put("ANSWER_MASKED", answer);
            if (answer != null) { answerTasks.incrementAndGet(); if (save && preview) aiMessages.incrementAndGet(); }
            row.put("PROCESSING_METADATA", metadata); row.put("STATUS", "FAILED");
            if (beforeCommit != null) org.springframework.transaction.support.TransactionSynchronizationManager.registerSynchronization(
                    new org.springframework.transaction.support.TransactionSynchronization() {
                        @Override public void beforeCommit(boolean readOnly) { beforeCommit.run(); }
                    });
            return true;
        }
        @Override public Map<String, Object> session(long id) { return Map.of("TITLE", "가상 제목", "PINNED", "N"); }
        @Override public List<Map<String, Object>> messages(long id, long user, boolean preview) { historyPreview = preview; return List.of(); }
    }
}
