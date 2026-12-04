package kr.gachon.guardrail.paste;

import jakarta.validation.constraints.*;
import java.util.Map;
import kr.gachon.guardrail.auth.AuthenticatedUser;
import kr.gachon.guardrail.common.ApiError;
import kr.gachon.guardrail.common.ApiResponse;
import kr.gachon.guardrail.consultation.CheckProcessingService;
import kr.gachon.guardrail.consultation.QuestionRateLimiter;
import org.springframework.http.*;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.validation.annotation.Validated;
import org.springframework.web.bind.annotation.*;

@Validated @RestController
public class PasteController {
    private final PasteService service;
    public PasteController(PasteService service) { this.service=service; }
    public record Input(
            @com.fasterxml.jackson.databind.annotation.JsonDeserialize(using=StrictText.class) String question,
            @com.fasterxml.jackson.databind.annotation.JsonDeserialize(using=StrictText.class) String answer,
            @com.fasterxml.jackson.databind.annotation.JsonDeserialize(using=StrictText.class) String sourceAi) {
        @Override public String toString() { return "PasteRequest[redacted]"; }
    }
    // Jackson's scalar setting does not prevent number-to-string conversion in every case.
    public static class StrictText extends com.fasterxml.jackson.databind.JsonDeserializer<String> {
        @Override public String deserialize(com.fasterxml.jackson.core.JsonParser parser,
                com.fasterxml.jackson.databind.DeserializationContext context) throws java.io.IOException {
            if(!parser.hasToken(com.fasterxml.jackson.core.JsonToken.VALUE_STRING))
                throw com.fasterxml.jackson.databind.JsonMappingException.from(parser,"문자열 입력이 필요합니다");
            return parser.getText();
        }
    }
    @PostMapping("/api/paste-checks") @ResponseStatus(HttpStatus.ACCEPTED)
    Map<String,Object> create(@AuthenticationPrincipal AuthenticatedUser user,@RequestBody Input input) { return service.create(user,input); }
    @GetMapping("/api/paste-checks")
    Map<String,Object> list(@AuthenticationPrincipal AuthenticatedUser user,
            @RequestParam(name="page",defaultValue="0") @Min(0) int page,
            @RequestParam(name="size",defaultValue="20") @Min(1) @Max(100) int size) { return service.list(user,page,size); }
    @DeleteMapping("/api/paste-checks/{checkId}")
    Map<String,Object> delete(@AuthenticationPrincipal AuthenticatedUser user,
            @PathVariable("checkId") @Pattern(regexp="[A-Za-z0-9_-]{1,20}") String id) {
        service.delete(user,id,true); return ApiResponse.ok();
    }
    @DeleteMapping("/api/paste-checks")
    Map<String,Object> deleteAll(@AuthenticationPrincipal AuthenticatedUser user,
            @RequestParam(name="confirm",defaultValue="false") boolean confirm) {
        return ApiResponse.ok("deleted",service.delete(user,null,confirm));
    }
    @ExceptionHandler(QuestionRateLimiter.LimitExceeded.class)
    ResponseEntity<?> limited(QuestionRateLimiter.LimitExceeded e) {
        return ResponseEntity.status(429).header("Retry-After",Integer.toString(e.retryAfter))
                .body(ApiResponse.of(ApiError.RATE_LIMIT.code,ApiError.RATE_LIMIT.message,"emergency",CheckProcessingService.emergency(e.emergency)));
    }
}
