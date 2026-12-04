package kr.gachon.guardrail.mlops;

import com.fasterxml.jackson.databind.JsonNode;
import jakarta.validation.constraints.Positive;
import java.util.Map;
import kr.gachon.guardrail.auth.AuthenticatedUser;
import kr.gachon.guardrail.common.ApiResponse;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.validation.annotation.Validated;
import org.springframework.web.bind.annotation.*;

/** 관리자 웹 MLOps 화면 API (frontend/admin/관리자API_초안.md). ADMIN 역할만 (SecurityConfig) */
@Validated
@RestController
@RequestMapping("/api/admin")
public class AdminMlopsController {
    private final MlopsService mlops;
    private final EvidenceDocService docs;

    public AdminMlopsController(MlopsService mlops, EvidenceDocService docs) { this.mlops = mlops; this.docs = docs; }

    // ------------------------------------------------------------ 근거 문서 (A15)
    @GetMapping("/evidence-documents")
    Map<String, Object> documents() {
        var out = ApiResponse.ok();
        out.putAll(docs.list());
        return out;
    }

    @PostMapping("/evidence-documents")
    Map<String, Object> addDocument(@AuthenticationPrincipal AuthenticatedUser user, @RequestBody JsonNode body) {
        return ApiResponse.ok("document", docs.register(body, user.userId()));
    }

    @DeleteMapping("/evidence-documents/{documentId}")
    Map<String, Object> deleteDocument(@PathVariable("documentId") @Positive long documentId) {
        docs.delete(documentId);
        return ApiResponse.ok();
    }

    @PostMapping("/evidence-documents/reindex")
    Map<String, Object> reindex(@AuthenticationPrincipal AuthenticatedUser user, @RequestBody JsonNode body) {
        return ApiResponse.ok("job", docs.reindex(body, user.userId(), mlops));
    }

    @GetMapping("/model-versions")
    Map<String, Object> versions(@RequestParam(name = "model") String model) {
        return ApiResponse.ok("items", mlops.listVersions(model));
    }

    @GetMapping("/model-versions/{versionId}")
    Map<String, Object> version(@PathVariable("versionId") @Positive long versionId) {
        var d = mlops.versionDetail(versionId);
        return ApiResponse.ok("version", d.get("version"), "active", d.get("active"),
                "rollback_target", d.get("rollback_target"), "rules", d.get("rules"));
    }

    @PostMapping("/model-versions/{versionId}/promotion")
    Map<String, Object> promote(@AuthenticationPrincipal AuthenticatedUser user,
                                @PathVariable("versionId") @Positive long versionId, @RequestBody JsonNode body) {
        return ApiResponse.ok("deployment", mlops.promote(versionId, body.path("reason").asText(null), user.userId()).get("deployment"));
    }

    @PostMapping("/models/{model}/rollback")
    Map<String, Object> rollback(@AuthenticationPrincipal AuthenticatedUser user,
                                 @PathVariable("model") String model, @RequestBody JsonNode body) {
        return ApiResponse.ok("deployment", mlops.rollback(model, body.path("reason").asText(null), user.userId()).get("deployment"));
    }

    @GetMapping("/training-jobs")
    Map<String, Object> jobs(@RequestParam(name = "model", required = false) String model,
                             @RequestParam(name = "status", required = false) String status) {
        return ApiResponse.ok("items", mlops.listJobs(blank(model), blank(status)));
    }

    @GetMapping("/training-jobs/{jobId}")
    Map<String, Object> job(@PathVariable("jobId") @Positive long jobId) {
        var d = mlops.jobDetail(jobId);
        return ApiResponse.ok("job", d.get("job"), "events", d.get("events"));
    }

    @PostMapping("/training-jobs")
    Map<String, Object> createJob(@AuthenticationPrincipal AuthenticatedUser user, @RequestBody JsonNode body) {
        return ApiResponse.ok("job", mlops.createJob(body, user.userId()));
    }

    @GetMapping("/dashboard")
    Map<String, Object> dashboard() {
        var d = mlops.dashboard();
        var out = ApiResponse.ok();
        out.putAll(d);
        return out;
    }

    @GetMapping("/workers")
    Map<String, Object> workers() {
        return ApiResponse.ok("items", mlops.workers(), "thresholds", Map.of("ok_sec", MlopsService.OK_SEC, "down_sec", MlopsService.DOWN_SEC));
    }

    private static String blank(String s) { return s == null || s.isBlank() ? null : s; }
}
