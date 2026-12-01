package kr.gachon.guardrail.consultation;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.annotation.PreDestroy;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.Executors;
import java.util.concurrent.Semaphore;
import kr.gachon.guardrail.auth.AccountService;
import kr.gachon.guardrail.auth.AuthenticatedUser;
import kr.gachon.guardrail.llm.OpenAiClient;
import kr.gachon.guardrail.preprocessing.PreprocessingResult;
import kr.gachon.guardrail.preprocessing.TextMasker;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;
import org.springframework.transaction.support.TransactionTemplate;

/** Bounded transient processing, outside request transactions. Does not implement a model worker. */
@Service
public class ConsultationLlmService {
    static final String PRODUCER = "consultation-openai-1";
    private static final long PREVIEW_TTL_MS = 300_000;
    private final OpenAiClient client;
    private final ConsultationRepository repository;
    private final AccountService accounts;
    private final TextMasker masker;
    private final ObjectMapper json;
    private final TransactionTemplate transaction;
    private final java.util.concurrent.ExecutorService executor = Executors.newFixedThreadPool(2, runnable -> {
        Thread thread = new Thread(runnable, "consultation-llm"); thread.setDaemon(true); return thread;
    });
    private final Semaphore capacity = new Semaphore(2);
    private final Set<Long> activeUsers = ConcurrentHashMap.newKeySet();
    private final Map<String, Preview> previews = new ConcurrentHashMap<>();
    private record Preview(long owner, String text, long expires) {
        @Override public String toString() { return "Preview[redacted]"; }
    }

    public ConsultationLlmService(OpenAiClient client, ConsultationRepository repository, AccountService accounts,
                                  TextMasker masker, ObjectMapper json, PlatformTransactionManager manager) {
        this.client = client; this.repository = repository; this.accounts = accounts; this.masker = masker; this.json = json;
        transaction = new TransactionTemplate(manager);
        transaction.setPropagationBehavior(TransactionDefinition.PROPAGATION_REQUIRES_NEW);
    }

    public boolean previewAllowed() { return client.settings().preview; }
    public boolean configured() { return client.settings().configured(); }
    public boolean accountBusy(long userId) { return activeUsers.contains(userId); }

    public String begin(AuthenticatedUser principal, String checkId, Long sessionId, Long messageId, PreprocessingResult result) {
        if (!result.canForward() || !configured()) return result.canForward() ? CheckProcessingService.AI_NOT_CONNECTED : CheckProcessingService.MASKING_FAILED;
        if (!activeUsers.add(principal.userId())) return failBeforeStart(checkId, "LLM_BUSY", result);
        if (!capacity.tryAcquire()) { activeUsers.remove(principal.userId()); return failBeforeStart(checkId, "LLM_BUSY", result); }
        try {
            // Remask both roles, including old persisted assistant messages. No raw fallback on any error.
            var context = new ArrayList<OpenAiClient.Message>();
            if (sessionId != null && messageId != null) {
                for (var message : repository.recentContext(sessionId, messageId)) {
                    context.add(new OpenAiClient.Message(message.role, masker.mask(message.content).text()));
                }
            }
            context.add(new OpenAiClient.Message("user", result.requireMaskedText()));
            var rules = result.emergency().ruleIds();
            repository.beginGeneration(checkId, metadata("LLM_GENERATING", rules, 0, 0));
            if (!TransactionSynchronizationManager.isSynchronizationActive()) throw new IllegalStateException("Transaction required");
            TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
                @Override public void afterCommit() {
                    try { executor.execute(() -> run(principal, checkId, context, rules)); }
                    catch (RuntimeException ignored) {
                        release(principal.userId()); failSafely(principal, checkId, "LLM_INTERRUPTED", rules);
                    }
                }
                @Override public void afterCompletion(int status) { if (status != STATUS_COMMITTED) release(principal.userId()); }
            });
            return "LLM_GENERATING";
        } catch (RuntimeException ignored) {
            release(principal.userId());
            return failBeforeStart(checkId, "CONTEXT_MASKING_FAILED", result);
        }
    }

    private String failBeforeStart(String checkId, String reason, PreprocessingResult result) {
        // createUnchecked already created a terminal request. Only update PHI-free metadata.
        repository.generationUnavailable(checkId, metadata(reason, result.emergency().ruleIds(), 0, 0), now());
        return reason;
    }

    private void run(AuthenticatedUser principal, String checkId, List<OpenAiClient.Message> context, Set<String> rules) {
        try {
            Boolean allowed = transaction.execute(status -> {
                accounts.lockCurrentAccount(principal);
                return "RUNNING".equals(repository.check(checkId, principal.userId()).get("STATUS"));
            });
            if (!Boolean.TRUE.equals(allowed)) return;
            var reply = client.generate(context);
            String maskedAnswer;
            try { maskedAnswer = masker.mask(reply.text()).text(); }
            catch (RuntimeException ignored) { throw new OpenAiClient.Failure("ANSWER_MASKING_FAILED"); }
            if (maskedAnswer.codePointCount(0, maskedAnswer.length()) > 10000
                    || maskedAnswer.getBytes(java.nio.charset.StandardCharsets.UTF_8).length > 60000) {
                throw new OpenAiClient.Failure("LLM_OUTPUT_LIMIT");
            }
            transaction.executeWithoutResult(status -> {
                var account = accounts.lockCurrentAccount(principal);
                var row = repository.check(checkId, principal.userId());
                boolean save = account.saveHistory() && row.get("MESSAGE_ID") != null;
                boolean completed = repository.finishGeneration(checkId, principal.userId(), maskedAnswer, client.settings().model,
                        metadata("WORKER_NOT_CONNECTED", rules, reply.inputTokens(), reply.outputTokens()), save, previewAllowed(), now());
                if (completed && previewAllowed() && !save) {
                    // Publish under the account lock, before commit makes FAILED visible to a polling GET.
                    // Otherwise a nonconsenting user's first terminal GET could miss the transient answer.
                    synchronized (previews) {
                        purgePreviews();
                        if (previews.size() >= 128) previews.entrySet().stream()
                                .min(java.util.Comparator.comparingLong(entry -> entry.getValue().expires))
                                .ifPresent(entry -> previews.remove(entry.getKey()));
                        previews.put(checkId, new Preview(principal.userId(), maskedAnswer, System.currentTimeMillis() + PREVIEW_TTL_MS));
                    }
                    TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
                        @Override public void afterCompletion(int completion) { if (completion != STATUS_COMMITTED) previews.remove(checkId); }
                    });
                }
            });
        } catch (OpenAiClient.Failure failure) { failSafely(principal, checkId, failure.reason, rules); }
        catch (RuntimeException ignored) { failSafely(principal, checkId, "LLM_INTERRUPTED", rules); }
        finally { context.clear(); release(principal.userId()); }
    }

    private void release(long userId) { activeUsers.remove(userId); capacity.release(); }

    private void failSafely(AuthenticatedUser principal, String checkId, String reason, Set<String> rules) {
        try {
            transaction.executeWithoutResult(status -> repository.finishGeneration(checkId, principal.userId(), null, null,
                    metadata(reason, rules, 0, 0), false, false, now()));
        } catch (RuntimeException ignored) { /* GET handles abandoned RUNNING rows; never log prompt/exception/cause. */ }
    }

    public Map<String, Object> result(Map<String, Object> row, long userId) {
        JsonNode metadata;
        try { metadata = json.readTree(String.valueOf(row.get("PROCESSING_METADATA"))); }
        catch (Exception ignored) { return null; }
        if (!PRODUCER.equals(metadata.path("producer").asText())) return null;
        String reason = metadata.path("reason").asText();
        String id = (String) row.get("CHECK_ID");
        String state = (String) row.get("STATUS");
        if ("RUNNING".equals(state) && row.get("REQUESTED_AT") instanceof java.sql.Timestamp timestamp
                && timestamp.toLocalDateTime().isBefore(now().minusSeconds(60))) {
            repository.finishGeneration(id, userId, null, null, metadata("LLM_INTERRUPTED", rules(metadata), 0, 0), false, false, now());
            reason = "LLM_INTERRUPTED"; state = "FAILED";
        }
        String answer = null;
        if (previewAllowed() && "WORKER_NOT_CONNECTED".equals(reason) && "FAILED".equals(state)) {
            if (row.get("ANSWER_MASKED") instanceof String text) answer = text;
            else {
                var preview = previews.get(id);
                if (preview != null && preview.owner == userId && preview.expires > System.currentTimeMillis()) answer = preview.text;
                else previews.remove(id);
            }
        }
        var result = new java.util.LinkedHashMap<String, Object>();
        result.put("status", state); result.put("final_grade", "RUNNING".equals(state) ? "PENDING" : "UNCHECKED");
        var inspection = inspection(reason);
        if (previewAllowed() && "WORKER_NOT_CONNECTED".equals(reason) && answer == null) {
            inspection.put("message", "저장되지 않은 임시 답변을 더 이상 불러올 수 없습니다. 보관 기한·서버 재시작·기록 정리에 따라 삭제됩니다. 자체 검사는 수행되지 않았습니다.");
        }
        result.put("answer", answer); result.put("inspection", inspection);
        if (reason.startsWith("LLM_") && !Set.of("LLM_GENERATING", "LLM_BUSY").contains(reason)) {
            result.put("error", Map.of("code", 612, "message", inspection(reason).get("message")));
        }
        result.put("emergency", CheckProcessingService.emergency(new kr.gachon.guardrail.preprocessing.EmergencyAssessment(
                kr.gachon.guardrail.preprocessing.EmergencyLevel.valueOf((String) row.get("EMERGENCY_LEVEL")), rules(metadata))));
        return result;
    }

    public Map<String, Object> inspection(String reason) {
        var result = new java.util.LinkedHashMap<String, Object>();
        result.put("performed", "LLM_GENERATING".equals(reason) ? null : false);
        result.put("reason", reason);
        result.put("message", switch (reason) {
            case "LLM_GENERATING" -> "건강 상담 답변을 생성 중입니다. 자체 모델 검사는 아직 수행되지 않았습니다.";
            case "WORKER_NOT_CONNECTED" -> previewAllowed()
                    ? "개발용 미검사 답변입니다. M1·M2 검사를 수행하지 않았으며 안전을 보장하지 않습니다."
                    : "답변은 생성되었지만 M1·M2 미연결로 검사하지 못해 공개하지 않습니다.";
            case "LLM_BUSY" -> "다른 답변을 생성 중입니다. 완료 후 다시 질문해 주세요.";
            case "CONTEXT_MASKING_FAILED", "ANSWER_MASKING_FAILED" -> "개인정보 가림에 실패하여 외부 전달 또는 답변 공개를 차단했습니다.";
            case "LLM_AUTH_FAILED" -> "외부 답변 서비스 인증에 실패했습니다. 관리자에게 설정 확인을 요청해 주세요.";
            case "LLM_RATE_LIMITED" -> "외부 답변 서비스의 요청 한도에 도달했습니다. 잠시 후 다시 시도해 주세요.";
            case "LLM_TIMEOUT", "LLM_INTERRUPTED" -> "답변 생성 시간이 초과되었거나 처리가 중단되었습니다. 응급 안내는 계속 유효합니다.";
            case "LLM_MODEL_UNAVAILABLE" -> "설정한 외부 답변 모델을 사용할 수 없습니다.";
            case "LLM_INPUT_LIMIT", "LLM_OUTPUT_LIMIT" -> "답변 생성의 입력 또는 출력 한도에 도달했습니다. 질문을 간결하게 입력해 주세요.";
            case "LLM_EMPTY_RESPONSE", "LLM_REFUSED" -> "외부 답변 서비스에서 표시할 답변을 받지 못했습니다.";
            default -> "현재 외부 답변을 생성할 수 없습니다. 응급 안내는 계속 유효합니다.";
        });
        return result;
    }

    private String metadata(String reason, Set<String> rules, int input, int output) {
        try { return json.writeValueAsString(Map.of("producer", PRODUCER, "reason", reason, "rule_ids", rules,
                "input_tokens", input, "output_tokens", output)); }
        catch (Exception ignored) { throw new IllegalStateException("LLM metadata unavailable"); }
    }
    private Set<String> rules(JsonNode metadata) {
        var rules = new java.util.HashSet<String>(); metadata.path("rule_ids").forEach(value -> rules.add(value.asText())); return rules;
    }
    @Scheduled(fixedDelay = 60000)
    public void purgePreviews() { long now = System.currentTimeMillis(); previews.entrySet().removeIf(entry -> entry.getValue().expires <= now); }
    public void clearPreviews(long userId) { previews.entrySet().removeIf(entry -> entry.getValue().owner == userId); }
    private static LocalDateTime now() { return LocalDateTime.now(ZoneId.of("Asia/Seoul")).withNano(0); }
    @PreDestroy public void shutdown() { executor.shutdownNow(); previews.clear(); }
}
