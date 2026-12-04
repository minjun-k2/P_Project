package kr.gachon.guardrail.mlops;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.math.BigDecimal;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.time.format.DateTimeFormatter;
import java.util.*;
import java.util.regex.Pattern;
import kr.gachon.guardrail.common.ApiError;
import kr.gachon.guardrail.common.ApiException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.support.TransactionTemplate;

/**
 * MLOps: 모델·색인 버전 등록(승격 규칙 판정), 운영 교체·되돌리기, 워커 재로드 반영, 재학습 작업 대기열.
 * 테이블: MODEL_VERSION · VERSION_METRIC · DEPLOYMENT · TRAINING_JOB · JOB_EVENT · WORKER_STATUS · EVIDENCE_DOCUMENT · EVIDENCE_DOC.
 * 응답 모양은 frontend/admin/관리자API_초안.md와 frontend/admin/src/api/types.ts.
 *
 * 상태
 *   MODEL_VERSION.STATUS  CANDIDATE(시험 통과, 대기) · REJECTED(탈락) · ACTIVE(운영) · ARCHIVED(예전 운영)
 *   DEPLOYMENT.STATUS     REQUESTED(관리자가 바꿈, 워커 반영 전) · RELOADED · FAILED(워커가 못 읽음 → 운영 표시 되돌림)
 *                         · SUPERSEDED(반영 전에 다음 교체가 들어옴)
 *   TRAINING_JOB.STATUS   QUEUED → RUNNING → EVALUATED → PASSED(판정 끝·버전 등록됨) / FAILED
 */
@Service
public class MlopsService {
    public static final List<String> MODELS = List.of("M1", "M2", "IDX");
    static final String PROMO = "promo";   // VERSION_METRIC.SPLIT: 승격 검증셋
    static final String TEST = "test";     // 최종 시험셋 (보고용, 판정에 안 씀)
    private static final Pattern SHA = Pattern.compile("[0-9a-f]{64}");
    private static final Pattern PATH = Pattern.compile("[A-Za-z0-9._/-]{1,300}");
    private static final Pattern METRIC = Pattern.compile("[a-z0-9_]{1,30}");
    private static final Pattern EVIDENCE_ID = Pattern.compile("[A-Za-z0-9_-]{1,12}");
    private static final DateTimeFormatter ISO = DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm:ss'+09:00'");

    private final JdbcTemplate jdbc;
    private final ObjectMapper json;
    private final TransactionTemplate tx;
    private final EvidenceDocService docs;

    public MlopsService(JdbcTemplate jdbc, ObjectMapper json, PlatformTransactionManager manager, EvidenceDocService docs) {
        this.jdbc = jdbc;
        this.json = json;
        this.docs = docs;
        this.tx = new TransactionTemplate(manager);
        this.tx.setIsolationLevel(TransactionDefinition.ISOLATION_READ_COMMITTED);
    }

    // ================================================================ 관리자: 버전
    public List<Map<String, Object>> listVersions(String model) {
        model(model);
        return jdbc.queryForList(VERSION_SELECT + " WHERE v.MODEL_NAME=? ORDER BY v.VERSION_NO DESC", model)
                .stream().map(this::version).toList();
    }

    public Map<String, Object> versionDetail(long id) {
        var row = versionRow(id);
        String model = (String) row.get("MODEL_NAME");
        var ver = version(row);
        var active = activeRow(model);
        boolean isActive = "ACTIVE".equals(row.get("STATUS"));
        Long back = rollbackTarget(model);
        var out = new LinkedHashMap<String, Object>();
        out.put("version", ver);
        out.put("active", isActive || active == null ? null : version(active));
        out.put("rollback_target", back == null ? null : version(versionRow(back)));
        out.put("rules", isActive || "ARCHIVED".equals(row.get("STATUS")) ? List.of()
                : PromotionGate.rules(model, metrics(id, PROMO), active == null ? null : metrics(((Number) active.get("VERSION_ID")).longValue(), PROMO))
                .stream().map(r -> Map.of("label", r.label(), "passed", r.passed())).toList());
        return out;
    }

    /** 대기(CANDIDATE) 버전을 운영으로. 예전 운영은 ARCHIVED, 워커가 다음 확인 때 받아 간다 */
    public Map<String, Object> promote(long id, String reason, long userId) {
        reason = reason(reason);
        String r = reason;
        return tx.execute(s -> {
            var row = versionRow(id);
            String model = (String) row.get("MODEL_NAME");
            lockModel(model);
            row = versionRow(id);
            if (!"CANDIDATE".equals(row.get("STATUS"))) throw new ApiException(ApiError.MLOPS_NOT_PROMOTABLE);
            var active = activeRow(model);
            Long from = active == null ? null : ((Number) active.get("VERSION_ID")).longValue();
            if (from != null) setStatus(from, "ARCHIVED");
            setStatus(id, "ACTIVE");
            long dep = deploy(model, "PROMOTE", from, id, r, userId);
            regate(model);
            return deployment(dep);
        });
    }

    /** 직전 운영 버전으로 되돌리기. 교체 이력을 쌓아 두고(교체 = 넣기, 되돌리기 = 빼기) 맨 위로 돌아간다 */
    public Map<String, Object> rollback(String model, String reason, long userId) {
        model(model);
        String r = reason(reason);
        return tx.execute(s -> {
            lockModel(model);
            var active = activeRow(model);
            Long back = rollbackTarget(model);
            if (active == null || back == null) throw new ApiException(ApiError.MLOPS_NO_ROLLBACK);
            long from = ((Number) active.get("VERSION_ID")).longValue();
            setStatus(from, "ARCHIVED");
            setStatus(back, "ACTIVE");
            long dep = deploy(model, "ROLLBACK", from, back, r, userId);
            regate(model);
            return deployment(dep);
        });
    }

    // ================================================================ 학습 쪽: 버전 등록
    /**
     * 학습·변환이 끝난 모델 폴더(또는 색인)를 버전으로 등록한다. 승격 검증셋 지표로 운영 버전과 비교해
     * CANDIDATE / REJECTED를 정한다. 교체는 하지 않는다(교체는 관리자가 기록을 보고 결정).
     */
    public Map<String, Object> register(JsonNode b) {
        String model = text(b, "model_name", 10);
        model(model);
        String path = text(b, "artifact_path", 300);
        require(PATH.matcher(path).matches() && !path.contains("..") && !path.startsWith("/"));
        String sha = text(b, "artifact_sha256", 64);
        require(SHA.matcher(sha).matches());
        int promoVersion = b.path("promo_version").isMissingNode() ? 1 : b.path("promo_version").intValue();
        require(promoVersion >= 1 && promoVersion < 1000);
        var promo = metricMap(b.path("metrics"));
        var test = b.has("test_metrics") ? metricMap(b.path("test_metrics")) : Map.<String, Double>of();
        Long jobId = optLong(b, "job_id");
        Long datasetId = optLong(b, "dataset_version_id");
        String mlflow = b.hasNonNull("mlflow_run_id") ? text(b, "mlflow_run_id", 40) : null;
        return tx.execute(s -> {
            lockModel(model);
            if (jobId != null) {
                var job = jdbc.queryForList("SELECT MODEL_NAME,STATUS FROM TRAINING_JOB WHERE JOB_ID=? FOR UPDATE", jobId);
                require(job.size() == 1 && model.equals(job.get(0).get("MODEL_NAME"))
                        && Set.of("QUEUED", "RUNNING", "EVALUATED").contains(job.get(0).get("STATUS")));
            }
            if (datasetId != null)
                require(jdbc.queryForObject("SELECT COUNT(*) FROM DATASET_VERSION WHERE DATASET_VERSION_ID=?", Integer.class, datasetId) == 1);
            int no = jdbc.queryForObject("SELECT COALESCE(MAX(VERSION_NO),0)+1 FROM MODEL_VERSION WHERE MODEL_NAME=?", Integer.class, model);
            var active = activeRow(model);
            var rules = PromotionGate.rules(model, promo, active == null ? null : metrics(((Number) active.get("VERSION_ID")).longValue(), PROMO));
            boolean ok = PromotionGate.passed(rules);
            jdbc.update("""
                INSERT INTO MODEL_VERSION(MODEL_NAME,VERSION_NO,JOB_ID,DATASET_VERSION_ID,ARTIFACT_PATH,ARTIFACT_SHA256,
                    PROMO_VERSION,GATE_PASSED,GATE_REASONS,STATUS,MLFLOW_RUN_ID,CREATED_AT) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                """, model, no, jobId, datasetId, path, sha, promoVersion, ok, PromotionGate.reasons(rules),
                    ok ? "CANDIDATE" : "REJECTED", mlflow, now());
            long id = jdbc.queryForObject("SELECT VERSION_ID FROM MODEL_VERSION WHERE MODEL_NAME=? AND VERSION_NO=?", Long.class, model, no);
            promo.forEach((k, v) -> insertMetric(id, k, PROMO, v));
            test.forEach((k, v) -> insertMetric(id, k, TEST, v));
            if (jobId != null) {
                jobEvent(jobId, "EVALUATED", 1.0, "승격 검증셋 평가 결과 등록 → v" + no);
                jobEvent(jobId, "PASSED", 1.0, "시험 통과 규칙 판정: " + (ok ? "통과, v" + no + " 대기" : "탈락 (" + PromotionGate.reasons(rules) + ")"));
                if ("IDX".equals(model)) {   // 재색인 작업에 담긴 색인 대기 문서 → 이 색인 버전의 '색인됨'
                    int n = docs.markIndexed(jobId, id);
                    if (n > 0) jobEvent(jobId, "PASSED", 1.0, "근거 문서 " + n + "개를 v" + no + " 색인에 넣음");
                }
            }
            var out = new LinkedHashMap<String, Object>();
            out.put("version", version(versionRow(id)));
            out.put("rules", rules.stream().map(r -> Map.of("label", r.label(), "passed", r.passed())).toList());
            return out;
        });
    }

    /**
     * 근거 색인(IDX) 버전의 근거 문단을 올린다(여러 번 나눠서). 워커 결과의 evidence_id는 이 표에 있어야 저장된다.
     * EVIDENCE_ID는 표 전체에서 하나라서, 다른 색인 버전에 이미 있는 ID면 거절한다(새 색인은 ID 앞머리를 바꿔야 함).
     */
    public Map<String, Object> uploadEvidence(long versionId, JsonNode b) {
        String operator = text(b, "operator", 50);
        String dataVersion = text(b, "data_version", 10);
        JsonNode items = b.path("items");
        require(items.isArray() && items.size() >= 1 && items.size() <= 1000);
        return tx.execute(s -> {
            // Serialize uploads with promotion and other uploads of this index.
            jdbc.queryForList("SELECT VERSION_ID FROM MODEL_VERSION WHERE VERSION_ID=? FOR UPDATE", versionId);
            var row = versionRow(versionId);
            require("IDX".equals(row.get("MODEL_NAME")) && !"ARCHIVED".equals(row.get("STATUS")));
            long user = adminUser(operator);
            int inserted = 0, updated = 0;
            Map<String, Long> docs = new HashMap<>();
            for (JsonNode it : items) {
                String eid = text(it, "evidence_id", 12);
                require(EVIDENCE_ID.matcher(eid).matches());
                String type = text(it, "source_type", 20);
                String source = text(it, "source", 200);
                String para = text(it, "text", 5000);
                String disease = it.hasNonNull("disease") && !it.path("disease").asText().isBlank() ? text(it, "disease", 50) : null;
                String show = it.path("show_text").asBoolean(false) ? "Y" : "N";
                long doc = docs.computeIfAbsent(type, t -> evidenceDocument(versionId, t, (String) row.get("ARTIFACT_PATH"), user));
                var existing = jdbc.queryForList("SELECT * FROM EVIDENCE_DOC WHERE EVIDENCE_ID=? FOR UPDATE", eid);
                if (existing.isEmpty()) {
                    jdbc.update("INSERT INTO EVIDENCE_DOC(EVIDENCE_ID,DOC_ID,PARA_TEXT,SOURCE,DISEASE,SHOW_TEXT,DATA_VERSION,CREATED_AT) VALUES(?,?,?,?,?,?,?,?)",
                            eid, doc, para, source, disease, show, dataVersion, now());
                    inserted++;
                } else {
                    long owner = ((Number) existing.get(0).get("DOC_ID")).longValue();
                    Long ownerVersion = jdbc.queryForObject("SELECT INDEXED_VERSION_ID FROM EVIDENCE_DOCUMENT WHERE DOCUMENT_ID=?", Long.class, owner);
                    if (!Long.valueOf(versionId).equals(ownerVersion)) throw new ApiException(ApiError.MLOPS_EVIDENCE_CONFLICT);
                    // Public check history joins these rows. Only an identical retry is safe;
                    // revised content/permissions require a new index and a new evidence ID.
                    var previous = existing.get(0);
                    if (owner != doc || !Objects.equals(previous.get("PARA_TEXT"), para)
                            || !Objects.equals(previous.get("SOURCE"), source)
                            || !Objects.equals(previous.get("DISEASE"), disease)
                            || !Objects.equals(previous.get("SHOW_TEXT"), show)
                            || !Objects.equals(previous.get("DATA_VERSION"), dataVersion))
                        throw new ApiException(ApiError.MLOPS_EVIDENCE_CONFLICT);
                    updated++;
                }
            }
            for (long doc : docs.values())
                jdbc.update("UPDATE EVIDENCE_DOCUMENT SET PARAGRAPHS=(SELECT COUNT(*) FROM EVIDENCE_DOC WHERE DOC_ID=?) WHERE DOCUMENT_ID=?", doc, doc);
            int total = jdbc.queryForObject("""
                SELECT COUNT(*) FROM EVIDENCE_DOC e JOIN EVIDENCE_DOCUMENT d ON d.DOCUMENT_ID=e.DOC_ID WHERE d.INDEXED_VERSION_ID=? AND d.STORAGE_PATH NOT LIKE 'db:pending%'
                """, Integer.class, versionId);
            return Map.of("inserted", inserted, "updated", updated, "total", total);
        });
    }

    // ================================================================ 워커: 운영 버전·재로드
    /** 워커가 15초마다 묻는다. 모델마다 운영 버전과 받을 폴더·해시, 반영 전 교체 번호 */
    public Map<String, Object> activeVersions() {
        var out = new LinkedHashMap<String, Object>();
        for (String m : MODELS) {
            var a = activeRow(m);
            if (a == null) { out.put(m, null); continue; }
            long id = ((Number) a.get("VERSION_ID")).longValue();
            var v = new LinkedHashMap<String, Object>();
            v.put("version_id", id);
            v.put("version_no", a.get("VERSION_NO"));
            v.put("artifact_path", a.get("ARTIFACT_PATH"));
            v.put("artifact_sha256", a.get("ARTIFACT_SHA256"));
            var dep = jdbc.queryForList("SELECT DEPLOYMENT_ID FROM DEPLOYMENT WHERE MODEL_NAME=? AND TO_VERSION_ID=? AND STATUS='REQUESTED' ORDER BY DEPLOYMENT_ID DESC LIMIT 1", m, id);
            v.put("deployment_id", dep.isEmpty() ? null : dep.get(0).get("DEPLOYMENT_ID"));
            out.put(m, v);
        }
        return out;
    }

    /**
     * 워커 재로드 결과. loaded: 지금 쓰는 버전 {M1: id, …}, failed: [{model, version_id, error_code}].
     * 성공하면 그 버전으로 가는 REQUESTED 교체를 RELOADED로. 실패하면 FAILED로 두고 운영 표시를 교체 전으로 되돌린다
     * (워커는 실패하면 이전 모델을 계속 쓰므로, 화면과 실제가 같아지게).
     */
    public Map<String, Object> reloaded(JsonNode b) {
        String worker = text(b, "worker_id", 30);
        JsonNode loaded = b.path("loaded");
        JsonNode failed = b.path("failed");
        require(loaded.isObject() && (failed.isMissingNode() || failed.isArray()));
        return tx.execute(s -> {
            int ok = 0, bad = 0;
            for (String m : MODELS) {
                if (!loaded.hasNonNull(m)) continue;
                long id = loaded.path(m).longValue();
                for (var d : jdbc.queryForList("SELECT DEPLOYMENT_ID FROM DEPLOYMENT WHERE MODEL_NAME=? AND TO_VERSION_ID=? AND STATUS='REQUESTED' FOR UPDATE", m, id)) {
                    jdbc.update("UPDATE DEPLOYMENT SET STATUS='RELOADED',RELOADED_AT=? WHERE DEPLOYMENT_ID=?", now(), d.get("DEPLOYMENT_ID"));
                    ok++;
                }
            }
            if (failed.isArray()) for (JsonNode f : failed) {
                String m = text(f, "model", 10);
                model(m);
                long id = f.path("version_id").longValue();
                lockModel(m);
                for (var d : jdbc.queryForList("SELECT * FROM DEPLOYMENT WHERE MODEL_NAME=? AND TO_VERSION_ID=? AND STATUS='REQUESTED' ORDER BY DEPLOYMENT_ID DESC LIMIT 1 FOR UPDATE", m, id)) {
                    jdbc.update("UPDATE DEPLOYMENT SET STATUS='FAILED' WHERE DEPLOYMENT_ID=?", d.get("DEPLOYMENT_ID"));
                    Object from = d.get("FROM_VERSION_ID");
                    if ("ACTIVE".equals(versionRow(id).get("STATUS"))) {
                        // 교체(PROMOTE)면 새 버전은 대기로, 되돌리기(ROLLBACK)면 돌아가려던 버전은 다시 보관으로
                        setStatus(id, "PROMOTE".equals(d.get("ACTION")) ? "CANDIDATE" : "ARCHIVED");
                        if (from != null) setStatus(((Number) from).longValue(), "ACTIVE");
                    }
                    bad++;
                }
                regate(m);
            }
            var versions = new LinkedHashMap<String, Object>();
            for (String m : MODELS) if (loaded.hasNonNull(m)) versions.put(m, loaded.path(m).longValue());
            String last = encode(Map.of("at", ISO.format(now()), "failed", failed.isArray() ? failed : List.of()));
            jdbc.update("""
                INSERT INTO WORKER_STATUS(WORKER_ID,HOST,VERSIONS,LAST_RELOAD,LAST_HEARTBEAT_AT) VALUES(?,'internal-api',?,?,?)
                ON DUPLICATE KEY UPDATE VERSIONS=VALUES(VERSIONS),LAST_RELOAD=VALUES(LAST_RELOAD),LAST_HEARTBEAT_AT=VALUES(LAST_HEARTBEAT_AT)
                """, worker, encode(versions), last, now());
            return Map.of("reloaded", ok, "failed", bad);
        });
    }

    // ================================================================ 워커 상태 (설계서 〈표 2.2〉 워커 상태 보고)
    static final int OK_SEC = 45, DOWN_SEC = 120;   // 정상 45초 이내 · 지연 · 끊김 120초 초과
    private static final Pattern WORKER_ID = Pattern.compile("[A-Za-z0-9][A-Za-z0-9_.-]{0,29}");

    /** 워커가 15초마다 보낸다: {worker_id, host, versions: {M1: id…}, mem_used_mb, tasks_per_min} */
    public void heartbeat(JsonNode b) {
        String worker = text(b, "worker_id", 30);
        require(WORKER_ID.matcher(worker).matches());
        String host = text(b, "host", 60);
        JsonNode v = b.path("versions");
        require(v.isObject() && v.size() <= 3);
        var versions = new LinkedHashMap<String, Long>();
        v.fields().forEachRemaining(e -> {
            require(MODELS.contains(e.getKey()) && e.getValue().canConvertToLong() && e.getValue().longValue() >= 0);
            versions.put(e.getKey(), e.getValue().longValue());
        });
        Integer mem = optInt(b, "mem_used_mb", 1_000_000), rate = optInt(b, "tasks_per_min", 100_000);
        jdbc.update("""
            INSERT INTO WORKER_STATUS(WORKER_ID,HOST,VERSIONS,MEM_USED_MB,TASKS_PER_MIN,LAST_RELOAD,LAST_HEARTBEAT_AT) VALUES(?,?,?,?,?,NULL,?)
            ON DUPLICATE KEY UPDATE HOST=VALUES(HOST),VERSIONS=VALUES(VERSIONS),MEM_USED_MB=VALUES(MEM_USED_MB),
                TASKS_PER_MIN=VALUES(TASKS_PER_MIN),LAST_HEARTBEAT_AT=VALUES(LAST_HEARTBEAT_AT)
            """, worker, host, encode(versions), mem, rate, now());
    }

    /** 관리자 워커 상태 화면. 마지막 신호로부터 지난 초로 정상 · 지연 · 끊김을 정한다 */
    public List<Map<String, Object>> workers() {
        var now = now();
        var out = new ArrayList<Map<String, Object>>();
        for (var r : jdbc.queryForList("SELECT * FROM WORKER_STATUS ORDER BY LAST_HEARTBEAT_AT DESC")) {
            var at = r.get("LAST_HEARTBEAT_AT") instanceof java.sql.Timestamp t ? t.toLocalDateTime() : (LocalDateTime) r.get("LAST_HEARTBEAT_AT");
            long ago = Math.max(0, java.time.Duration.between(at, now).getSeconds());
            var m = new LinkedHashMap<String, Object>();
            m.put("worker_id", r.get("WORKER_ID"));
            m.put("host", r.get("HOST"));
            m.put("state", ago <= OK_SEC ? "OK" : ago <= DOWN_SEC ? "DELAYED" : "DISCONNECTED");
            m.put("seconds_ago", ago);
            m.put("last_heartbeat_at", iso(at));
            var versions = new LinkedHashMap<String, Object>();
            node(r.get("VERSIONS")).fields().forEachRemaining(e -> {
                long id = e.getValue().asLong();
                var no = id <= 0 ? List.<Map<String, Object>>of()
                        : jdbc.queryForList("SELECT VERSION_NO,STATUS FROM MODEL_VERSION WHERE VERSION_ID=?", id);
                versions.put(e.getKey(), no.isEmpty() ? Map.of("version_id", id)
                        : Map.of("version_id", id, "version_no", no.get(0).get("VERSION_NO"), "status", no.get(0).get("STATUS")));
            });
            m.put("versions", versions);
            m.put("mem_used_mb", r.get("MEM_USED_MB"));
            m.put("tasks_per_min", r.get("TASKS_PER_MIN"));
            m.put("last_reload", r.get("LAST_RELOAD") == null ? null : node(r.get("LAST_RELOAD")));
            out.add(m);
        }
        return out;
    }

    // ================================================================ 운영 현황 (관리자 와이어프레임 A02)
    /**
     * 오늘 숫자 · 최근 7일 추이 · 모델별 운영 버전 · 워커 · 검수 대기 신고 · 경보.
     * 등급(안전·주의·위험)은 쓰지 않으므로 '위험·주의 판정 비율' 대신 아래 비율을 쓴다(분모가 0이면 null).
     *   alert_rate     M1 결과가 있는 검사 중 119 안내(alert)가 뜬 비율
     *   flagged_rate   답변 검사가 끝난 것 중 위험 문장이 하나라도 있거나 결합 규칙에 걸린 비율
     *   out_scope_rate 답변 검사가 끝난 것 중 '검사 범위 밖' 비율
     *   failed_rate    검사 요청 중 FAILED(답변 없음·검사 실패) 비율
     */
    public Map<String, Object> dashboard() {
        var today = now().toLocalDate();
        var from = today.minusDays(6);
        var byDay = new LinkedHashMap<String, Map<String, Object>>();
        for (int i = 0; i < 7; i++) byDay.put(from.plusDays(i).toString(), null);
        for (var r : jdbc.queryForList("""
                SELECT DATE(r.REQUESTED_AT) AS D, COUNT(*) AS CHECKS,
                    SUM(r.EMERGENCY_RESULT IS NOT NULL) AS TRIAGED,
                    SUM(JSON_UNQUOTE(JSON_EXTRACT(r.EMERGENCY_RESULT,'$.alert'))='true') AS ALERTS,
                    SUM(r.SCOPE IS NOT NULL) AS ANSWERED,
                    SUM(r.SCOPE='OUT') AS OUT_SCOPE,
                    SUM(r.SCOPE IS NOT NULL AND (r.COMBINED_FLAG=1 OR EXISTS(
                        SELECT 1 FROM CHECK_SENTENCE s WHERE s.CHECK_ID=r.CHECK_ID AND s.FLAGGED=1))) AS FLAGGED,
                    SUM(r.STATUS='FAILED') AS FAILED
                FROM CHECK_REQUEST r WHERE r.REQUESTED_AT >= ? GROUP BY DATE(r.REQUESTED_AT)
                """, from.atStartOfDay())) {
            String d = r.get("D").toString();
            if (!byDay.containsKey(d)) continue;
            long checks = num(r.get("CHECKS")), triaged = num(r.get("TRIAGED")), answered = num(r.get("ANSWERED"));
            var m = new LinkedHashMap<String, Object>();
            m.put("checks", checks);
            m.put("alert_rate", rate(num(r.get("ALERTS")), triaged));
            m.put("flagged_rate", rate(num(r.get("FLAGGED")), answered));
            m.put("out_scope_rate", rate(num(r.get("OUT_SCOPE")), answered));
            m.put("failed_rate", rate(num(r.get("FAILED")), checks));
            m.put("answered", answered);
            byDay.put(d, m);
        }
        var trend = new ArrayList<Map<String, Object>>();
        byDay.forEach((d, m) -> {
            var row = new LinkedHashMap<String, Object>();
            row.put("date", d);
            if (m == null) {
                row.put("checks", 0L); row.put("answered", 0L);
                row.put("alert_rate", null); row.put("flagged_rate", null); row.put("out_scope_rate", null); row.put("failed_rate", null);
            } else row.putAll(m);
            trend.add(row);
        });

        var models = new ArrayList<Map<String, Object>>();
        var alerts = new ArrayList<Map<String, Object>>();
        for (String m : MODELS) {
            var a = activeRow(m);
            if (a == null) {
                models.add(Map.of("model_name", m));
                alerts.add(alert("NO_ACTIVE_" + m, m + " 운영 버전이 없습니다" + ("M1".equals(m)
                        ? ". 119 안내는 응급 단어 규칙만으로 합니다" : ". 답변 검사 결과가 저장되지 않습니다(검사 대기)"), "/versions?model=" + m));
                continue;
            }
            var v = new LinkedHashMap<>(version(a));
            var dep = jdbc.queryForList("""
                SELECT STATUS,REQUESTED_AT,RELOADED_AT FROM DEPLOYMENT WHERE MODEL_NAME=? AND TO_VERSION_ID=? AND STATUS<>'FAILED'
                ORDER BY DEPLOYMENT_ID DESC LIMIT 1""", m, a.get("VERSION_ID"));
            v.put("activated_at", dep.isEmpty() ? null : iso(dep.get(0).get("REQUESTED_AT")));
            v.put("deploy_status", dep.isEmpty() ? null : dep.get(0).get("STATUS"));
            if (!dep.isEmpty() && "REQUESTED".equals(dep.get(0).get("STATUS")))
                alerts.add(alert("RELOAD_PENDING_" + m, m + " v" + a.get("VERSION_NO") + " 교체가 아직 워커에 반영되지 않았습니다", "/workers"));
            models.add(v);
        }

        var workers = workers();
        var count = new LinkedHashMap<String, Long>(Map.of("OK", 0L, "DELAYED", 0L, "DISCONNECTED", 0L));
        for (var w : workers) count.merge((String) w.get("state"), 1L, Long::sum);
        if (workers.isEmpty() || count.get("OK") == 0)
            alerts.add(0, alert("NO_WORKER", "정상인 추론 워커가 없습니다. 119 안내는 응급 단어 규칙만으로 하고 답변 검사는 '검사 대기'로 남습니다", "/workers"));
        for (var w : workers) {
            var reload = (JsonNode) w.get("last_reload");
            if (reload != null && reload.path("failed").size() > 0 && !"DISCONNECTED".equals(w.get("state")))
                alerts.add(alert("RELOAD_FAILED_" + w.get("worker_id"), w.get("worker_id") + " 워커가 새 모델을 읽지 못해 예전 모델로 돌고 있습니다", "/workers"));
        }
        long reports = jdbc.queryForObject("""
            SELECT COUNT(*) FROM REPORT p LEFT JOIN REPORT_REVIEW v ON v.REPORT_ID=p.REPORT_ID WHERE v.REPORT_ID IS NULL""", Long.class);
        long queued = jdbc.queryForObject("SELECT COUNT(*) FROM TRAINING_JOB WHERE STATUS IN ('QUEUED','RUNNING')", Long.class);

        var out = new LinkedHashMap<String, Object>();
        out.put("today", trend.get(trend.size() - 1));
        out.put("trend", trend);
        out.put("models", models);
        out.put("workers", count);
        out.put("reports_pending", reports);
        out.put("jobs_open", queued);
        out.put("alerts", alerts);
        out.put("generated_at", iso(now()));
        return out;
    }

    private static Map<String, Object> alert(String code, String message, String link) {
        return Map.of("code", code, "message", message, "link", link);
    }

    private static long num(Object v) { return v == null ? 0 : ((Number) v).longValue(); }

    private static Double rate(long n, long d) { return d == 0 ? null : Math.round(10000.0 * n / d) / 10000.0; }

    private static Integer optInt(JsonNode b, String key, int max) {
        if (!b.hasNonNull(key)) return null;
        require(b.path(key).canConvertToInt() && b.path(key).intValue() >= 0 && b.path(key).intValue() <= max);
        return b.path(key).intValue();
    }

    // ================================================================ 재학습 작업
    public List<Map<String, Object>> listJobs(String model, String status) {
        if (model != null) model(model);
        if (status != null) require(Set.of("QUEUED", "RUNNING", "EVALUATED", "PASSED", "FAILED").contains(status));
        var sql = new StringBuilder(JOB_SELECT + " WHERE 1=1");
        var args = new ArrayList<Object>();
        if (model != null) { sql.append(" AND j.MODEL_NAME=?"); args.add(model); }
        if (status != null) { sql.append(" AND j.STATUS=?"); args.add(status); }
        sql.append(" ORDER BY j.JOB_ID DESC LIMIT 200");
        return jdbc.queryForList(sql.toString(), args.toArray()).stream().map(this::job).toList();
    }

    public Map<String, Object> jobDetail(long id) {
        var rows = jdbc.queryForList(JOB_SELECT + " WHERE j.JOB_ID=?", id);
        if (rows.isEmpty()) throw new ApiException(ApiError.NOT_FOUND);
        var events = jdbc.queryForList("SELECT STATUS,PROGRESS,MESSAGE,CREATED_AT FROM JOB_EVENT WHERE JOB_ID=? ORDER BY EVENT_ID", id)
                .stream().map(e -> {
                    var m = new LinkedHashMap<String, Object>();
                    m.put("status", e.get("STATUS"));
                    m.put("progress", dbl(e.get("PROGRESS")));
                    m.put("message", e.get("MESSAGE") == null ? "" : e.get("MESSAGE"));
                    m.put("created_at", iso(e.get("CREATED_AT")));
                    return (Map<String, Object>) m;
                }).toList();
        return Map.of("job", job(rows.get(0)), "events", events);
    }

    /** 관리자가 재학습(RETRAIN, M1·M2) 또는 색인 다시 만들기(REINDEX, IDX)를 대기열에 넣는다 */
    public Map<String, Object> createJob(JsonNode b, long userId) {
        String model = text(b, "model_name", 10);
        model(model);
        String type = text(b, "job_type", 10);
        require("IDX".equals(model) ? "REINDEX".equals(type) : "RETRAIN".equals(type));
        String dataset = b.hasNonNull("dataset") && !b.path("dataset").asText().isBlank() ? text(b, "dataset", 40) : null;
        String reason = reason(b.path("reason").asText(""));
        Long base = optLong(b, "base_version_id");
        return tx.execute(s -> {
            if (base != null) require(model.equals(versionRow(base).get("MODEL_NAME")));
            Long datasetId = dataset == null ? null : datasetId(dataset);
            var now = now();
            jdbc.update("""
                INSERT INTO TRAINING_JOB(MODEL_NAME,JOB_TYPE,TRIGGER_TYPE,DATASET_VERSION_ID,BASE_VERSION_ID,STATUS,RUNNER,PROGRESS,
                    PARAMS,RETRY_COUNT,CHECKPOINT_PATH,ERROR_CODE,REASON,CREATED_BY,CREATED_AT,UPDATED_AT)
                VALUES(?,?,'MANUAL',?,?,'QUEUED',NULL,0,?,0,NULL,NULL,?,?,?,?)
                """, model, type, datasetId, base, encode(dataset == null ? Map.of() : Map.of("dataset", dataset)), reason, userId, now, now);
            long id = jdbc.queryForObject("SELECT MAX(JOB_ID) FROM TRAINING_JOB WHERE CREATED_BY=? AND MODEL_NAME=?", Long.class, userId, model);
            jdbc.update("INSERT INTO JOB_EVENT(JOB_ID,STATUS,PROGRESS,MESSAGE,CREATED_AT) VALUES(?,'QUEUED',0,?,?)",
                    id, cut("작업 등록 J-" + String.format("%04d", id) + " (" + reason + ")", 300), now);
            return job(jdbc.queryForList(JOB_SELECT + " WHERE j.JOB_ID=?", id).get(0));
        });
    }

    /** 학습 담당(Colab·학과 서버)이 가장 오래된 대기 작업을 가져간다. 없으면 null */
    public Map<String, Object> claimJob(String model, String runner) {
        if (model != null) model(model);
        String run = runner == null || runner.isBlank() ? "unknown" : cut(runner, 30);
        return tx.execute(s -> {
            var rows = jdbc.queryForList("SELECT JOB_ID FROM TRAINING_JOB WHERE STATUS='QUEUED'" + (model == null ? "" : " AND MODEL_NAME=?")
                    + " ORDER BY JOB_ID LIMIT 1 FOR UPDATE SKIP LOCKED", model == null ? new Object[0] : new Object[]{model});
            if (rows.isEmpty()) return null;
            long id = ((Number) rows.get(0).get("JOB_ID")).longValue();
            jdbc.update("UPDATE TRAINING_JOB SET STATUS='RUNNING',RUNNER=?,PROGRESS=0,UPDATED_AT=? WHERE JOB_ID=?", run, now(), id);
            jdbc.update("INSERT INTO JOB_EVENT(JOB_ID,STATUS,PROGRESS,MESSAGE,CREATED_AT) VALUES(?,'RUNNING',0,?,?)", id, "학습 시작 (" + run + ")", now());
            var job = new LinkedHashMap<>(job(jdbc.queryForList(JOB_SELECT + " WHERE j.JOB_ID=?", id).get(0)));
            var p = jdbc.queryForList("SELECT j.PARAMS,v.ARTIFACT_PATH FROM TRAINING_JOB j LEFT JOIN MODEL_VERSION v ON v.VERSION_ID=j.BASE_VERSION_ID WHERE j.JOB_ID=?", id).get(0);
            job.put("params", node(p.get("PARAMS")));
            job.put("base_artifact_path", p.get("ARTIFACT_PATH"));
            return job;
        });
    }

    /** 진행 보고: RUNNING(진행률) · EVALUATED · FAILED. 판정 끝(PASSED)은 버전 등록이 남긴다 */
    public void jobEventFromTrainer(long id, JsonNode b) {
        String status = text(b, "status", 12);
        require(Set.of("RUNNING", "EVALUATED", "FAILED").contains(status));
        Double progress = b.hasNonNull("progress") ? b.path("progress").doubleValue() : null;
        require(progress == null || (progress >= 0 && progress <= 1));
        String message = b.hasNonNull("message") ? cut(b.path("message").asText(), 300) : status;
        String error = b.hasNonNull("error_code") ? text(b, "error_code", 3) : null;
        require(error == null || error.matches("[0-9]{3}"));
        tx.executeWithoutResult(s -> {
            var rows = jdbc.queryForList("SELECT STATUS FROM TRAINING_JOB WHERE JOB_ID=? FOR UPDATE", id);
            if (rows.isEmpty()) throw new ApiException(ApiError.NOT_FOUND);
            if (Set.of("PASSED", "FAILED").contains(rows.get(0).get("STATUS"))) throw new ApiException(ApiError.MLOPS_JOB_CLOSED);
            jobEvent(id, status, progress, message);
            if (error != null) jdbc.update("UPDATE TRAINING_JOB SET ERROR_CODE=? WHERE JOB_ID=?", error, id);
        });
    }

    // ================================================================ 내부
    private static final String VERSION_SELECT = """
        SELECT v.*, d.DATASET_NAME, d.VERSION_NO AS DATASET_NO FROM MODEL_VERSION v
        LEFT JOIN DATASET_VERSION d ON d.DATASET_VERSION_ID=v.DATASET_VERSION_ID""";
    private static final String JOB_SELECT = """
        SELECT j.*, d.DATASET_NAME, d.VERSION_NO AS DATASET_NO, b.VERSION_NO AS BASE_NO, u.NICKNAME,
            (SELECT MAX(r.VERSION_NO) FROM MODEL_VERSION r WHERE r.JOB_ID=j.JOB_ID) AS RESULT_NO
        FROM TRAINING_JOB j LEFT JOIN DATASET_VERSION d ON d.DATASET_VERSION_ID=j.DATASET_VERSION_ID
        LEFT JOIN MODEL_VERSION b ON b.VERSION_ID=j.BASE_VERSION_ID LEFT JOIN USERS u ON u.USER_ID=j.CREATED_BY""";

    private Map<String, Object> versionRow(long id) {
        var rows = jdbc.queryForList(VERSION_SELECT + " WHERE v.VERSION_ID=?", id);
        if (rows.isEmpty()) throw new ApiException(ApiError.NOT_FOUND);
        return rows.get(0);
    }

    private Map<String, Object> activeRow(String model) {
        var rows = jdbc.queryForList(VERSION_SELECT + " WHERE v.MODEL_NAME=? AND v.STATUS='ACTIVE' ORDER BY v.VERSION_ID DESC LIMIT 1", model);
        return rows.isEmpty() ? null : rows.get(0);
    }

    private Map<String, Object> version(Map<String, Object> r) {
        long id = ((Number) r.get("VERSION_ID")).longValue();
        var m = new LinkedHashMap<String, Object>();
        m.put("version_id", id);
        m.put("model_name", r.get("MODEL_NAME"));
        m.put("version_no", r.get("VERSION_NO"));
        m.put("status", r.get("STATUS"));
        m.put("dataset", r.get("DATASET_NAME") == null ? null : r.get("DATASET_NAME") + " v" + r.get("DATASET_NO"));
        m.put("job_id", r.get("JOB_ID"));
        m.put("metrics", metrics(id, PROMO));
        m.put("gate_passed", truth(r.get("GATE_PASSED")));
        String reasons = (String) r.get("GATE_REASONS");
        m.put("gate_reasons", reasons == null || reasons.isBlank() ? List.of() : List.of(reasons.split(" \\| ")));
        m.put("mlflow_run_id", r.get("MLFLOW_RUN_ID"));
        m.put("created_at", iso(r.get("CREATED_AT")));
        m.put("artifact_path", r.get("ARTIFACT_PATH"));
        return m;
    }

    private Map<String, Double> metrics(long id, String split) {
        var out = new LinkedHashMap<String, Double>();
        for (var row : jdbc.queryForList("SELECT METRIC_NAME,VALUE FROM VERSION_METRIC WHERE VERSION_ID=? AND SPLIT=? ORDER BY METRIC_NAME", id, split))
            out.put((String) row.get("METRIC_NAME"), ((BigDecimal) row.get("VALUE")).doubleValue());
        return out;
    }

    /** 교체 이력 쌓기: PROMOTE는 예전 운영을 넣고, ROLLBACK은 하나 뺀다. 실패·밀린 교체는 세지 않는다 */
    Long rollbackTarget(String model) {
        Deque<Long> stack = new ArrayDeque<>();
        for (var d : jdbc.queryForList("SELECT ACTION,FROM_VERSION_ID FROM DEPLOYMENT WHERE MODEL_NAME=? AND STATUS IN ('REQUESTED','RELOADED','SUPERSEDED') ORDER BY DEPLOYMENT_ID", model)) {
            if ("PROMOTE".equals(d.get("ACTION"))) {
                if (d.get("FROM_VERSION_ID") != null) stack.push(((Number) d.get("FROM_VERSION_ID")).longValue());
            } else if (!stack.isEmpty()) stack.pop();
        }
        return stack.peek();
    }

    /** 운영이 바뀌면 남은 후보·탈락 버전을 새 운영과 다시 비교한다 (관리자 웹 가짜 데이터의 regate와 같음) */
    private void regate(String model) {
        var active = activeRow(model);
        var am = active == null ? null : metrics(((Number) active.get("VERSION_ID")).longValue(), PROMO);
        for (var r : jdbc.queryForList("SELECT VERSION_ID FROM MODEL_VERSION WHERE MODEL_NAME=? AND STATUS IN ('CANDIDATE','REJECTED')", model)) {
            long id = ((Number) r.get("VERSION_ID")).longValue();
            var rules = PromotionGate.rules(model, metrics(id, PROMO), am);
            boolean ok = PromotionGate.passed(rules);
            jdbc.update("UPDATE MODEL_VERSION SET STATUS=?,GATE_PASSED=?,GATE_REASONS=? WHERE VERSION_ID=?",
                    ok ? "CANDIDATE" : "REJECTED", ok, PromotionGate.reasons(rules), id);
        }
    }

    private long deploy(String model, String action, Long from, long to, String reason, long user) {
        jdbc.update("UPDATE DEPLOYMENT SET STATUS='SUPERSEDED' WHERE MODEL_NAME=? AND STATUS='REQUESTED'", model);
        jdbc.update("""
            INSERT INTO DEPLOYMENT(MODEL_NAME,ACTION,FROM_VERSION_ID,TO_VERSION_ID,STATUS,REASON,REQUESTED_BY,REQUESTED_AT,RELOADED_AT)
            VALUES(?,?,?,?,'REQUESTED',?,?,?,NULL)
            """, model, action, from, to, reason, user, now());
        return jdbc.queryForObject("SELECT MAX(DEPLOYMENT_ID) FROM DEPLOYMENT WHERE MODEL_NAME=?", Long.class, model);
    }

    private Map<String, Object> deployment(long id) {
        var d = jdbc.queryForMap("SELECT * FROM DEPLOYMENT WHERE DEPLOYMENT_ID=?", id);
        var m = new LinkedHashMap<String, Object>();
        m.put("deployment_id", id);
        m.put("model_name", d.get("MODEL_NAME"));
        m.put("action", d.get("ACTION"));
        m.put("from_version_id", d.get("FROM_VERSION_ID"));
        m.put("to_version_id", d.get("TO_VERSION_ID"));
        m.put("status", d.get("STATUS"));
        m.put("reason", d.get("REASON"));
        m.put("requested_at", iso(d.get("REQUESTED_AT")));
        return Map.of("deployment", m);
    }

    private Map<String, Object> job(Map<String, Object> r) {
        var m = new LinkedHashMap<String, Object>();
        m.put("job_id", r.get("JOB_ID"));
        m.put("model_name", r.get("MODEL_NAME"));
        m.put("job_type", r.get("JOB_TYPE"));
        m.put("trigger_type", r.get("TRIGGER_TYPE"));
        String ds = r.get("DATASET_NAME") != null ? r.get("DATASET_NAME") + " v" + r.get("DATASET_NO")
                : node(r.get("PARAMS")).path("dataset").isTextual() ? node(r.get("PARAMS")).path("dataset").asText() : null;
        m.put("dataset", ds);
        m.put("base_version_no", r.get("BASE_NO"));
        m.put("status", r.get("STATUS"));
        m.put("runner", r.get("RUNNER"));
        m.put("progress", dbl(r.get("PROGRESS")));
        m.put("reason", r.get("REASON"));
        m.put("result_version_no", r.get("RESULT_NO"));
        m.put("created_by", r.get("NICKNAME"));
        m.put("created_at", iso(r.get("CREATED_AT")));
        return m;
    }

    private void jobEvent(long id, String status, Double progress, String message) {
        jdbc.update("INSERT INTO JOB_EVENT(JOB_ID,STATUS,PROGRESS,MESSAGE,CREATED_AT) VALUES(?,?,?,?,?)", id, status, progress, cut(message, 300), now());
        jdbc.update("UPDATE TRAINING_JOB SET STATUS=?,PROGRESS=COALESCE(?,PROGRESS),UPDATED_AT=? WHERE JOB_ID=?", status, progress, now(), id);
    }

    /** 색인에서 온 근거 문단을 담는 문서(색인 버전 × 출처 유형). 관리자가 올린 문서(db:pending/…)와 섞지 않는다 */
    private long evidenceDocument(long versionId, String type, String path, long user) {
        var rows = jdbc.queryForList("SELECT DOCUMENT_ID FROM EVIDENCE_DOCUMENT WHERE INDEXED_VERSION_ID=? AND SOURCE_TYPE=? AND STORAGE_PATH NOT LIKE 'db:pending%'", versionId, type);
        if (!rows.isEmpty()) return ((Number) rows.get(0).get("DOCUMENT_ID")).longValue();
        jdbc.update("""
            INSERT INTO EVIDENCE_DOCUMENT(SOURCE_TYPE,SOURCE_NAME,SOURCE_YEAR,STORAGE_PATH,PARAGRAPHS,STATUS,INDEXED_VERSION_ID,CREATED_BY,CREATED_AT)
            VALUES(?,?,NULL,?,0,'INDEXED',?,?,?)
            """, type, type, path, versionId, user, now());
        return jdbc.queryForObject("SELECT MAX(DOCUMENT_ID) FROM EVIDENCE_DOCUMENT WHERE INDEXED_VERSION_ID=? AND SOURCE_TYPE=? AND STORAGE_PATH NOT LIKE 'db:pending%'", Long.class, versionId, type);
    }

    private long adminUser(String login) {
        var rows = jdbc.queryForList("SELECT USER_ID FROM USERS WHERE LOGIN_ID=? AND ROLE='ADMIN' AND STATUS='ACTIVE'", login);
        require(rows.size() == 1);
        return ((Number) rows.get(0).get("USER_ID")).longValue();
    }

    private Long datasetId(String label) {
        var m = java.util.regex.Pattern.compile("(.+) v([0-9]+)").matcher(label.trim());
        if (!m.matches()) return null;
        var rows = jdbc.queryForList("SELECT DATASET_VERSION_ID FROM DATASET_VERSION WHERE DATASET_NAME=? AND VERSION_NO=?", m.group(1), Integer.parseInt(m.group(2)));
        return rows.isEmpty() ? null : ((Number) rows.get(0).get("DATASET_VERSION_ID")).longValue();
    }

    private void lockModel(String model) {
        jdbc.queryForList("SELECT VERSION_ID FROM MODEL_VERSION WHERE MODEL_NAME=? FOR UPDATE", model);
    }

    private void setStatus(long id, String status) {
        jdbc.update("UPDATE MODEL_VERSION SET STATUS=? WHERE VERSION_ID=?", status, id);
    }

    private void insertMetric(long id, String name, String split, double v) {
        jdbc.update("INSERT INTO VERSION_METRIC(VERSION_ID,METRIC_NAME,SPLIT,VALUE) VALUES(?,?,?,?)", id, name, split, BigDecimal.valueOf(v).setScale(4, java.math.RoundingMode.HALF_UP));
    }

    private Map<String, Double> metricMap(JsonNode n) {
        require(n.isObject() && n.size() <= 30);
        var out = new LinkedHashMap<String, Double>();
        n.fields().forEachRemaining(e -> {
            require(METRIC.matcher(e.getKey()).matches() && e.getValue().isNumber());
            double v = e.getValue().doubleValue();
            require(Double.isFinite(v) && Math.abs(v) < 1e6);
            out.put(e.getKey(), v);
        });
        return out;
    }

    static void model(String m) { require(m != null && MODELS.contains(m)); }

    private static String reason(String r) {
        require(r != null && !r.isBlank() && r.length() <= 300);
        return r.trim();
    }

    private static String text(JsonNode b, String key, int max) {
        JsonNode v = b.path(key);
        require(v.isTextual() && !v.asText().isBlank() && v.asText().length() <= max);
        return v.asText().trim();
    }

    private static Long optLong(JsonNode b, String key) {
        if (!b.hasNonNull(key)) return null;
        require(b.path(key).canConvertToLong() && b.path(key).longValue() > 0);
        return b.path(key).longValue();
    }

    static void require(boolean ok) { if (!ok) throw new ApiException(ApiError.INPUT); }

    private static String cut(String s, int n) { return s.length() > n ? s.substring(0, n) : s; }
    private static boolean truth(Object v) { return Boolean.TRUE.equals(v) || v instanceof Number n && n.intValue() == 1; }
    private static Double dbl(Object v) { return v == null ? null : ((Number) v).doubleValue(); }

    private static String iso(Object v) {
        if (v == null) return null;
        if (v instanceof java.sql.Timestamp t) return ISO.format(t.toLocalDateTime());
        if (v instanceof LocalDateTime t) return ISO.format(t);
        return v.toString();
    }

    static LocalDateTime now() { return LocalDateTime.now(ZoneId.of("Asia/Seoul")).withNano(0); }

    private String encode(Object v) {
        try { return json.writeValueAsString(v); } catch (Exception e) { throw new ApiException(ApiError.INTERNAL); }
    }

    private JsonNode node(Object v) {
        try { return v == null ? json.nullNode() : json.readTree(String.valueOf(v)); } catch (Exception e) { throw new ApiException(ApiError.INTERNAL); }
    }
}
