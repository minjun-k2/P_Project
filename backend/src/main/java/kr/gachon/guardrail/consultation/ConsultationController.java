package kr.gachon.guardrail.consultation;

import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Positive;
import java.util.Map;
import kr.gachon.guardrail.auth.AuthenticatedUser;
import kr.gachon.guardrail.common.ApiError;
import kr.gachon.guardrail.common.ApiResponse;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.validation.annotation.Validated;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

@Validated
@RestController
public class ConsultationController {
    private final ConsultationService consultations;
    public ConsultationController(ConsultationService consultations) { this.consultations = consultations; }

    @PostMapping("/api/consultations")
    @ResponseStatus(HttpStatus.ACCEPTED)
    Map<String, Object> create(@AuthenticationPrincipal AuthenticatedUser user, @RequestBody ConsultationRequests.Question request) {
        return consultations.question(user, null, request);
    }

    @PostMapping("/api/consultations/{sessionId}/messages")
    @ResponseStatus(HttpStatus.ACCEPTED)
    Map<String, Object> message(@AuthenticationPrincipal AuthenticatedUser user, @PathVariable("sessionId") @Positive long sessionId,
                                @RequestBody ConsultationRequests.Question request) {
        return consultations.question(user, sessionId, request);
    }

    @GetMapping("/api/consultations")
    Map<String, Object> list(@AuthenticationPrincipal AuthenticatedUser user,
                            @RequestParam(name = "page", defaultValue = "0") @Min(0) int page,
                            @RequestParam(name = "size", defaultValue = "20") @Min(1) @Max(100) int size) {
        return consultations.list(user, page, size);
    }

    @GetMapping("/api/consultations/{sessionId}")
    Map<String, Object> detail(@AuthenticationPrincipal AuthenticatedUser user, @PathVariable("sessionId") @Positive long sessionId) {
        return consultations.detail(user, sessionId);
    }

    @PutMapping("/api/consultations/{sessionId}")
    Map<String, Object> update(@AuthenticationPrincipal AuthenticatedUser user, @PathVariable("sessionId") @Positive long sessionId,
                              @RequestBody ConsultationRequests.Update request) {
        consultations.update(user, sessionId, request);
        return ApiResponse.ok();
    }

    @DeleteMapping("/api/consultations/{sessionId}")
    Map<String, Object> delete(@AuthenticationPrincipal AuthenticatedUser user, @PathVariable("sessionId") @Positive long sessionId) {
        consultations.delete(user, sessionId, true);
        return ApiResponse.ok();
    }

    @DeleteMapping("/api/consultations")
    Map<String, Object> deleteAll(@AuthenticationPrincipal AuthenticatedUser user,
                                 @RequestParam(name = "confirm", defaultValue = "false") boolean confirm) {
        return ApiResponse.ok("deleted", consultations.delete(user, null, confirm));
    }

    @GetMapping("/api/checks/{checkId}")
    Map<String, Object> check(@AuthenticationPrincipal AuthenticatedUser user,
                             @PathVariable("checkId") @Pattern(regexp = "[A-Za-z0-9_-]{1,20}") String checkId) {
        return consultations.check(user, checkId);
    }

    @ExceptionHandler(QuestionRateLimiter.LimitExceeded.class)
    ResponseEntity<?> limited(QuestionRateLimiter.LimitExceeded exception) {
        return ResponseEntity.status(429).header("Retry-After", Integer.toString(exception.retryAfter))
                .body(ApiResponse.of(ApiError.RATE_LIMIT.code, ApiError.RATE_LIMIT.message,
                        "emergency", CheckProcessingService.emergency(exception.emergency)));
    }
}
