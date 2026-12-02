package kr.gachon.guardrail.worker;

import com.fasterxml.jackson.databind.JsonNode;
import java.util.Arrays;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.Semaphore;
import java.util.stream.Collectors;
import kr.gachon.guardrail.common.ApiError;
import kr.gachon.guardrail.common.ApiException;
import kr.gachon.guardrail.common.ApiResponse;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

@RestController
public class WorkerController {
    private final WorkerTaskService service;
    private final Semaphore pollers=new Semaphore(4);
    public WorkerController(WorkerTaskService service) { this.service=service; }

    @GetMapping("/internal/check-tasks/next")
    public ResponseEntity<?> next(@RequestParam(name="worker_id") String worker,
                                  @RequestParam(name="types",defaultValue="TRIAGE,ANSWER") String types) throws InterruptedException {
        WorkerResultValidator.workerId(worker);
        WorkerResultValidator.require(types.length()<=32);
        Set<String> requested=Arrays.stream(types.split(",",-1)).collect(Collectors.toSet());
        WorkerResultValidator.require(!requested.isEmpty() && Set.of("TRIAGE","ANSWER").containsAll(requested));
        if(!pollers.tryAcquire()) throw new ApiException(ApiError.WORKER_BUSY);
        try {
            long deadline=System.nanoTime()+25_000_000_000L;
            do {
                Map<String,Object> task=service.claim(worker,requested);
                if(task!=null) return ResponseEntity.ok().header("Cache-Control","no-store").body(task);
                Thread.sleep(200);
            } while(System.nanoTime()<deadline);
            return ResponseEntity.noContent().header("Cache-Control","no-store").build();
        } finally { pollers.release(); }
    }

    @PostMapping("/internal/check-tasks/{taskId}/results")
    public Map<String,Object> result(@PathVariable("taskId") long task, @RequestBody JsonNode body) {
        WorkerResultValidator.require(task>0); service.complete(task,body); return ApiResponse.ok();
    }
}
