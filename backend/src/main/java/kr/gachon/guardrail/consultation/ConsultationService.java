package kr.gachon.guardrail.consultation;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.security.SecureRandom;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.util.Base64;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import kr.gachon.guardrail.auth.AccountService;
import kr.gachon.guardrail.auth.AuthenticatedUser;
import kr.gachon.guardrail.common.ApiError;
import kr.gachon.guardrail.common.ApiException;
import kr.gachon.guardrail.common.ApiResponse;
import kr.gachon.guardrail.preprocessing.ConsultationPreprocessor;
import kr.gachon.guardrail.preprocessing.EmergencyAssessment;
import kr.gachon.guardrail.preprocessing.EmergencyLevel;
import kr.gachon.guardrail.preprocessing.PreprocessingResult;
import kr.gachon.guardrail.preprocessing.TextMasker;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

@Service
public class ConsultationService {
    private final AccountService accounts;
    private final ConsultationRepository repository;
    private final ConsultationPreprocessor preprocessor;
    private final TextMasker masker;
    private final QuestionRateLimiter limits;
    private final CheckProcessingService processing;
    private final ConsultationHistoryCleanup cleanup;
    private final ObjectMapper json;
    private final ConsultationLlmService llm;
    private kr.gachon.guardrail.worker.WorkerTaskService workers;
    private kr.gachon.guardrail.worker.WorkerResultReader workerResults;
    @org.springframework.beans.factory.annotation.Autowired
    public void setWorkers(kr.gachon.guardrail.worker.WorkerTaskService workers, kr.gachon.guardrail.worker.WorkerResultReader reader) {
        this.workers=workers; this.workerResults=reader;
    }
    private final SecureRandom random = new SecureRandom();

    public ConsultationService(AccountService accounts, ConsultationRepository repository,
                               ConsultationPreprocessor preprocessor, TextMasker masker, QuestionRateLimiter limits,
                               CheckProcessingService processing, ConsultationHistoryCleanup cleanup, ObjectMapper json,
                               ConsultationLlmService llm) {
        this.accounts = accounts;
        this.repository = repository;
        this.preprocessor = preprocessor;
        this.masker = masker;
        this.limits = limits;
        this.processing = processing;
        this.cleanup = cleanup;
        this.json = json;
        this.llm = llm;
    }

    @Transactional
    public Map<String, Object> question(AuthenticatedUser principal, Long sessionId, ConsultationRequests.Question request) {
        AccountService.CurrentAccount account = accounts.lockCurrentAccount(principal);
        if (sessionId != null) repository.requireOwner(sessionId, account.userId());
        PreprocessingResult result = preprocessor.preprocess(request.question());
        // Detect first so even a rate-limited emergency receives guidance in the 429 response.
        limits.acquire(account.userId(), result.emergency());
        // Under the same account lock: reject overlapping questions before saving a new USER row.
        // This preserves USER -> AI history order even if a client bypasses duplicate-submit protection.
        if (result.canForward() && llm.configured() && (llm.accountBusy(account.userId())
                || workers!=null && workers.busy(account.userId()))) {
            throw new QuestionRateLimiter.LimitExceeded(2, result.emergency());
        }
        LocalDateTime now = now();
        Long savedSession = null;
        Long messageId = null;
        if (account.saveHistory() && result.canForward()) {
            String masked = result.requireMaskedText();
            savedSession = sessionId == null ? repository.createSession(account.userId(), shorten(masked), now) : sessionId;
            messageId = repository.createMessage(savedSession, masked, now);
        }
        String reason = processing.unavailableReason(result);
        String metadata;
        try {
            metadata = json.writeValueAsString(Map.of("producer", CheckProcessingService.PRODUCER,
                    "reason", reason, "rule_ids", result.emergency().ruleIds()));
        } catch (Exception exception) {
            throw new ApiException(ApiError.INTERNAL);
        }
        String checkId = null;
        for (int attempt = 0; attempt < 5; attempt++) {
            byte[] bytes = new byte[13]; // 104 random bits; 20 characters including C-, within the existing PK.
            random.nextBytes(bytes);
            String candidate = "C-" + Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
            if (repository.createUnchecked(candidate, account.userId(), messageId,
                    result.emergency().level().name(), metadata, now)) {
                checkId = candidate;
                break;
            }
        }
        if (checkId == null) throw new ApiException(ApiError.INTERNAL);
        boolean queued=workers!=null && workers.active() && result.canForward();
        if(queued) {
            try { workers.start(checkId,account.userId(),account.saveHistory(),result.requireMaskedText(),result.emergency().immediate119()); }
            catch(ApiException exception) {
                if(exception.error==ApiError.RATE_LIMIT) throw new QuestionRateLimiter.LimitExceeded(2,result.emergency());
                throw exception;
            }
        }
        reason = llm.begin(principal, checkId, savedSession, messageId, result);
        if(queued) {
            if(!"LLM_GENERATING".equals(reason)) workers.generationUnavailable(checkId,"{\"reason\":\""+reason+"\"}");
            var response=ApiResponse.of(202,"접수","session_id",savedSession,"message_id",messageId,"check_id",checkId);
            response.putAll(workerResults.result(repository.check(checkId,account.userId()),account.userId(),llm.previewAllowed()));
            return response;
        }
        boolean generating = "LLM_GENERATING".equals(reason);
        return ApiResponse.of(202, "접수", "session_id", savedSession, "message_id", messageId, "check_id", checkId,
                "status", generating ? "RUNNING" : "FAILED", "final_grade", generating ? "PENDING" : "UNCHECKED",
                "emergency", CheckProcessingService.emergency(result.emergency()),
                "inspection", Set.of(CheckProcessingService.AI_NOT_CONNECTED, CheckProcessingService.MASKING_FAILED).contains(reason)
                        ? processing.inspection(reason) : llm.inspection(reason));
    }

    @Transactional
    public Map<String, Object> list(AuthenticatedUser principal, int page, int size) {
        long userId = accounts.lockCurrentAccount(principal).userId();
        return ApiResponse.ok("sessions", repository.sessions(userId, page, size), "page", page, "size", size);
    }

    @Transactional
    public Map<String, Object> detail(AuthenticatedUser principal, long sessionId) {
        long userId = accounts.lockCurrentAccount(principal).userId();
        repository.requireOwner(sessionId, userId);
        Map<String, Object> row = repository.session(sessionId);
        return ApiResponse.ok("session_id", sessionId, "title", row.get("TITLE"), "pinned", "Y".equals(row.get("PINNED")),
                "messages", repository.messages(sessionId, userId, llm.previewAllowed()));
    }

    @Transactional
    public void update(AuthenticatedUser principal, long sessionId, ConsultationRequests.Update request) {
        long userId = accounts.lockCurrentAccount(principal).userId();
        repository.requireOwner(sessionId, userId);
        if (request.title() == null && request.pinned() == null) throw new ApiException(ApiError.INPUT);
        String title = null;
        if (request.title() != null) {
            titleRule(request.title());
            title = masker.mask(request.title()).text(); // Failure propagates; never store the original title.
            titleRule(title);
        }
        repository.update(sessionId, title, request.pinned(), now());
    }

    @Transactional
    public int delete(AuthenticatedUser principal, Long sessionId, boolean confirmed) {
        long userId = accounts.lockCurrentAccount(principal).userId();
        if (sessionId != null) repository.requireOwner(sessionId, userId);
        else if (!confirmed) throw new ApiException(ApiError.INPUT);
        org.springframework.transaction.support.TransactionSynchronizationManager.registerSynchronization(
                new org.springframework.transaction.support.TransactionSynchronization() {
                    @Override public void afterCommit() { llm.clearPreviews(userId); }
                });
        return cleanup.delete(userId, sessionId, now());
    }

    @Transactional
    public Map<String, Object> check(AuthenticatedUser principal, String checkId) {
        long userId = accounts.lockCurrentAccount(principal).userId();
        Map<String, Object> row = repository.check(checkId, userId);
        if(row.get("RULE_HIT")!=null && workerResults!=null) {
            var response=ApiResponse.ok("check_id",checkId);
            response.putAll(workerResults.result(row,userId,llm.previewAllowed())); return response;
        }
        var generated = llm.result(row, userId);
        if (generated != null) {
            var response = ApiResponse.ok("check_id", checkId, "department", null, "truncated", false,
                    "sentences", List.of(), "model_versions", Map.of(), "latency_ms", null);
            response.putAll(generated);
            return response;
        }
        Map<String, Object> inspection = new java.util.LinkedHashMap<>();
        inspection.put("performed", null);
        inspection.put("reason", "RESULT_CONTRACT_PENDING");
        inspection.put("message", "기존 검사 결과의 개편 응답 형식이 확정되지 않았습니다.");
        Object emergency = null;
        if (row.get("EMERGENCY_LEVEL") != null) {
            Map<String, Object> stored = new java.util.LinkedHashMap<>();
            stored.put("level", row.get("EMERGENCY_LEVEL"));
            stored.put("by", row.get("EMERGENCY_BY"));
            emergency = stored;
        }
        Object finalGrade = null;
        try {
            JsonNode metadata = json.readTree(String.valueOf(row.get("PROCESSING_METADATA")));
            String reason = metadata.path("reason").asText();
            if (CheckProcessingService.PRODUCER.equals(metadata.path("producer").asText())
                    && Set.of(CheckProcessingService.AI_NOT_CONNECTED, CheckProcessingService.MASKING_FAILED).contains(reason)) {
                Set<String> rules = new HashSet<>();
                metadata.path("rule_ids").forEach(value -> rules.add(value.asText()));
                emergency = CheckProcessingService.emergency(new EmergencyAssessment(
                        EmergencyLevel.valueOf((String) row.get("EMERGENCY_LEVEL")), rules));
                inspection = processing.inspection(reason);
                finalGrade = "UNCHECKED";
            }
        } catch (Exception exception) {
            // Legacy/missing metadata is not proof that a real check was performed or failed.
        }
        return ApiResponse.ok("check_id", checkId, "status", row.get("STATUS"), "final_grade", finalGrade,
                "emergency", emergency, "department", null, "answer", null, "truncated", false,
                "sentences", List.of(), "model_versions", Map.of(), "latency_ms", null, "inspection", inspection);
    }

    private static String shorten(String text) {
        String title = text.replaceAll("[\\s\\p{Z}]+", " ").strip();
        return title.substring(0, title.offsetByCodePoints(0, Math.min(40, title.codePointCount(0, title.length()))));
    }

    private static void titleRule(String title) {
        if (title.codePointCount(0, title.length()) > 40
                || title.codePoints().allMatch(c -> Character.isWhitespace(c) || Character.isSpaceChar(c)
                        || Character.getType(c) == Character.FORMAT)) throw new ApiException(ApiError.INPUT);
    }

    private static LocalDateTime now() { return LocalDateTime.now(ZoneId.of("Asia/Seoul")).withNano(0); }
}
