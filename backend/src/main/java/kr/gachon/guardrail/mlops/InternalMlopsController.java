package kr.gachon.guardrail.mlops;

import com.fasterxml.jackson.databind.JsonNode;
import jakarta.validation.constraints.Positive;
import java.util.Map;
import kr.gachon.guardrail.common.ApiResponse;
import org.springframework.http.ResponseEntity;
import org.springframework.validation.annotation.Validated;
import org.springframework.web.bind.annotation.*;

/**
 * MLOps 내부 API (MlopsSecurityConfig: 워커 키 → WORKER, 학습 키 → TRAINER).
 *   WORKER  GET  /internal/mlops/active-versions               운영 버전 (워커가 15초마다)
 *   WORKER  POST /internal/mlops/reloads                       재로드 결과
 *   WORKER  POST /internal/mlops/heartbeat                     상태 신호 (15초마다)
 *   TRAINER POST /internal/mlops/model-versions                버전 등록 (승격 규칙 판정)
 *   TRAINER POST /internal/mlops/model-versions/{id}/evidence  근거 색인 버전의 근거 문단 올리기
 *   TRAINER GET  /internal/mlops/training-jobs/next            대기 작업 가져가기 (없으면 204)
 *   TRAINER POST /internal/mlops/training-jobs/{id}/events     진행 보고
 */
@Validated
@RestController
@RequestMapping("/internal/mlops")
public class InternalMlopsController {
    private final MlopsService mlops;
    private final EvidenceDocService docs;

    public InternalMlopsController(MlopsService mlops, EvidenceDocService docs) { this.mlops = mlops; this.docs = docs; }

    /** 학습 쪽: 새 색인에 넣을 색인 대기 문서와 문단 원문 (?job=재색인 작업 번호면 그 작업에 담긴 문서만) */
    @GetMapping("/evidence-documents/pending")
    Map<String, Object> pendingDocuments(@RequestParam(name = "job", required = false) @Positive Long job) {
        return ApiResponse.ok("documents", docs.pending(job).get("documents"));
    }

    @GetMapping("/active-versions")
    ResponseEntity<Map<String, Object>> active() {
        return ResponseEntity.ok().header("Cache-Control", "no-store").body(ApiResponse.ok("versions", mlops.activeVersions()));
    }

    @PostMapping("/heartbeat")
    Map<String, Object> heartbeat(@RequestBody JsonNode body) {
        mlops.heartbeat(body);
        return ApiResponse.ok();
    }

    @PostMapping("/reloads")
    Map<String, Object> reloads(@RequestBody JsonNode body) {
        return ApiResponse.ok("result", mlops.reloaded(body));
    }

    @PostMapping("/model-versions")
    Map<String, Object> register(@RequestBody JsonNode body) {
        var r = mlops.register(body);
        return ApiResponse.ok("version", r.get("version"), "rules", r.get("rules"));
    }

    @PostMapping("/model-versions/{versionId}/evidence")
    Map<String, Object> evidence(@PathVariable("versionId") @Positive long versionId, @RequestBody JsonNode body) {
        return ApiResponse.ok("result", mlops.uploadEvidence(versionId, body));
    }

    @GetMapping("/training-jobs/next")
    ResponseEntity<Map<String, Object>> next(@RequestParam(name = "model", required = false) String model,
                                             @RequestParam(name = "runner", required = false) String runner) {
        var job = mlops.claimJob(model == null || model.isBlank() ? null : model, runner);
        return job == null ? ResponseEntity.noContent().build() : ResponseEntity.ok(ApiResponse.ok("job", job));
    }

    @PostMapping("/training-jobs/{jobId}/events")
    Map<String, Object> event(@PathVariable("jobId") @Positive long jobId, @RequestBody JsonNode body) {
        mlops.jobEventFromTrainer(jobId, body);
        return ApiResponse.ok();
    }
}
