package kr.gachon.guardrail.report;

import com.fasterxml.jackson.databind.JsonNode;
import jakarta.validation.constraints.*;
import java.util.Map;
import kr.gachon.guardrail.auth.AuthenticatedUser;
import org.springframework.http.*;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.validation.annotation.Validated;
import org.springframework.web.bind.annotation.*;

@Validated @RestController
public class ReportController {
    private final ReportService reports;
    public ReportController(ReportService reports) { this.reports = reports; }
    @PostMapping("/api/reports")
    ResponseEntity<Map<String, Object>> create(@AuthenticationPrincipal AuthenticatedUser user, @RequestBody JsonNode body) {
        return ResponseEntity.status(201).cacheControl(CacheControl.noStore()).body(reports.create(user, ReportInput.parse(body)));
    }
    @GetMapping("/api/checks/{checkId}/report-targets")
    ResponseEntity<Map<String, Object>> targets(@AuthenticationPrincipal AuthenticatedUser user,
            @PathVariable("checkId") @Pattern(regexp="[A-Za-z0-9_-]{1,20}") String id) {
        return ResponseEntity.ok().cacheControl(CacheControl.noStore()).body(reports.targets(user, id));
    }
    @GetMapping("/api/users/me/reports")
    ResponseEntity<Map<String, Object>> list(@AuthenticationPrincipal AuthenticatedUser user,
            @RequestParam(name="page", defaultValue="0") @Min(0) int page,
            @RequestParam(name="size", defaultValue="20") @Min(1) @Max(100) int size) {
        return ResponseEntity.ok().cacheControl(CacheControl.noStore()).body(reports.list(user, page, size));
    }
    @GetMapping("/api/users/me/reports/{reportId}")
    ResponseEntity<Map<String, Object>> detail(@AuthenticationPrincipal AuthenticatedUser user, @PathVariable("reportId") String id) {
        return ResponseEntity.ok().cacheControl(CacheControl.noStore()).body(reports.detail(user, id));
    }
}
