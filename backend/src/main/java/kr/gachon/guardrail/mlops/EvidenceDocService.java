package kr.gachon.guardrail.mlops;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.util.*;
import kr.gachon.guardrail.common.ApiError;
import kr.gachon.guardrail.common.ApiException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

/**
 * 근거 문서 등록·재색인 (관리자 와이어프레임 A15).
 *
 * 1. 관리자가 문서(글)와 출처(유형·이름·연도)를 올리면 빈 줄 기준으로 문단을 나눠 저장하고 '색인 대기'(PENDING)로 둔다.
 *    설계서는 파일을 서명 URL로 Cloud Storage에 올리지만 아직 연동이 없어 글을 본문으로 받는다(1MB, 2,000문단까지).
 *    문단은 EVIDENCE_DOC에 임시 ID 'P<문서 번호>-<순번>'으로 둔다(색인의 근거 ID 'E-…'와 겹치지 않음).
 * 2. '재색인'은 색인 대기 문서 목록을 담은 REINDEX 재학습 작업을 대기열에 넣는다(진행 중인 재색인이 있으면 409 · 956).
 * 3. 학습 쪽이 GET /internal/mlops/evidence-documents/pending으로 문단을 받아 색인을 새로 만들고 IDX 버전으로 등록한다.
 *    등록할 때 그 작업 번호(--job)를 주면 작업에 담긴 문서가 '색인됨'(INDEXED)과 새 색인 버전으로 바뀐다(MlopsService.register).
 *    새 색인을 운영에 쓰는 건 다른 모델과 같은 교체 절차(관리자 웹 AI 버전)다.
 */
@Service
public class EvidenceDocService {
    static final Set<String> SOURCE_TYPES = Set.of("의료진답변", "의학지식", "법정응급증상", "진료지침", "기타");
    static final int MAX_TEXT = 1_000_000, MAX_PARAGRAPHS = 2000, MIN_PARAGRAPH = 10, MAX_PARAGRAPH = 5000;
    private static final DateTimeFormatter ISO = DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm:ss'+09:00'");

    private final JdbcTemplate jdbc;
    private final ObjectMapper json;
    private final TransactionTemplate tx;

    public EvidenceDocService(JdbcTemplate jdbc, ObjectMapper json, PlatformTransactionManager manager) {
        this.jdbc = jdbc;
        this.json = json;
        this.tx = new TransactionTemplate(manager);
    }

    /** 빈 줄로 문단을 나눈다. 줄바꿈 하나는 문단 안 공백으로 본다. 너무 짧은 문단(10자 미만)은 뺀다 */
    static List<String> paragraphs(String text) {
        var out = new ArrayList<String>();
        for (String block : text.replace("\r\n", "\n").split("\n\\s*\n")) {
            String p = block.replaceAll("\\s+", " ").trim();
            if (p.length() >= MIN_PARAGRAPH) out.add(p.length() > MAX_PARAGRAPH ? p.substring(0, MAX_PARAGRAPH) : p);
        }
        return out;
    }

    public Map<String, Object> list() {
        var docs = jdbc.queryForList("""
            SELECT d.*, u.NICKNAME, v.VERSION_NO, v.STATUS AS VERSION_STATUS FROM EVIDENCE_DOCUMENT d
            LEFT JOIN USERS u ON u.USER_ID=d.CREATED_BY LEFT JOIN MODEL_VERSION v ON v.VERSION_ID=d.INDEXED_VERSION_ID
            ORDER BY (d.STATUS='PENDING') DESC, d.DOCUMENT_ID DESC LIMIT 500""").stream().map(this::doc).toList();
        var active = jdbc.queryForList("SELECT VERSION_ID,VERSION_NO FROM MODEL_VERSION WHERE MODEL_NAME='IDX' AND STATUS='ACTIVE' LIMIT 1");
        var job = jdbc.queryForList("SELECT JOB_ID,STATUS FROM TRAINING_JOB WHERE JOB_TYPE='REINDEX' AND STATUS IN ('QUEUED','RUNNING','EVALUATED') ORDER BY JOB_ID DESC LIMIT 1");
        var out = new LinkedHashMap<String, Object>();
        out.put("items", docs);
        out.put("active_index", active.isEmpty() ? null : Map.of("version_id", active.get(0).get("VERSION_ID"), "version_no", active.get(0).get("VERSION_NO")));
        out.put("open_reindex_job", job.isEmpty() ? null : Map.of("job_id", job.get(0).get("JOB_ID"), "status", job.get(0).get("STATUS")));
        out.put("source_types", SOURCE_TYPES.stream().sorted().toList());
        return out;
    }

    public Map<String, Object> register(JsonNode b, long userId) {
        String type = text(b, "source_type", 20);
        MlopsService.require(SOURCE_TYPES.contains(type));
        String name = text(b, "source_name", 100);
        String year = b.hasNonNull("source_year") && !b.path("source_year").asText().isBlank() ? text(b, "source_year", 4) : null;
        MlopsService.require(year == null || year.matches("(19|20)[0-9]{2}"));
        JsonNode t = b.path("text");
        MlopsService.require(t.isTextual() && t.asText().length() <= MAX_TEXT);
        var paras = paragraphs(t.asText());
        MlopsService.require(!paras.isEmpty() && paras.size() <= MAX_PARAGRAPHS);
        return tx.execute(s -> {
            jdbc.update("""
                INSERT INTO EVIDENCE_DOCUMENT(SOURCE_TYPE,SOURCE_NAME,SOURCE_YEAR,STORAGE_PATH,PARAGRAPHS,STATUS,INDEXED_VERSION_ID,CREATED_BY,CREATED_AT)
                VALUES(?,?,?,'db:pending',?,'PENDING',NULL,?,?)
                """, type, name, year, paras.size(), userId, MlopsService.now());
            long id = jdbc.queryForObject("SELECT MAX(DOCUMENT_ID) FROM EVIDENCE_DOCUMENT WHERE CREATED_BY=?", Long.class, userId);
            MlopsService.require(id <= 99_999);   // 임시 ID 'P<5자리>-<4자리>'가 12자를 넘지 않게
            jdbc.update("UPDATE EVIDENCE_DOCUMENT SET STORAGE_PATH=? WHERE DOCUMENT_ID=?", "db:pending/" + id, id);
            int n = 0;
            for (String p : paras)
                jdbc.update("INSERT INTO EVIDENCE_DOC(EVIDENCE_ID,DOC_ID,PARA_TEXT,SOURCE,DISEASE,SHOW_TEXT,DATA_VERSION,CREATED_AT) VALUES(?,?,?,?,NULL,'N','pending',?)",
                        String.format("P%d-%d", id, ++n), id, p, name.length() > 200 ? name.substring(0, 200) : name, MlopsService.now());
            return doc(jdbc.queryForList("""
                SELECT d.*, u.NICKNAME, NULL AS VERSION_NO, NULL AS VERSION_STATUS FROM EVIDENCE_DOCUMENT d
                LEFT JOIN USERS u ON u.USER_ID=d.CREATED_BY WHERE d.DOCUMENT_ID=?""", id).get(0));
        });
    }

    /** 색인 대기 문서만 지울 수 있다(색인된 문서는 운영 근거라 지우지 않음) */
    public void delete(long id) {
        tx.executeWithoutResult(s -> {
            var rows = jdbc.queryForList("SELECT STATUS FROM EVIDENCE_DOCUMENT WHERE DOCUMENT_ID=? FOR UPDATE", id);
            if (rows.isEmpty()) throw new ApiException(ApiError.NOT_FOUND);
            if (!"PENDING".equals(rows.get(0).get("STATUS"))) throw new ApiException(ApiError.MLOPS_DOC_NOT_PENDING);
            if (inOpenJob(id)) throw new ApiException(ApiError.MLOPS_REINDEX_OPEN);
            jdbc.update("DELETE FROM EVIDENCE_DOC WHERE DOC_ID=?", id);
            jdbc.update("DELETE FROM EVIDENCE_DOCUMENT WHERE DOCUMENT_ID=?", id);
        });
    }

    /** 색인 대기 문서를 담은 재색인 작업 등록 (MlopsService 재학습 작업과 같은 표) */
    public Map<String, Object> reindex(JsonNode b, long userId, MlopsService mlops) {
        String reason = b.path("reason").asText("").trim();
        MlopsService.require(!reason.isEmpty() && reason.length() <= 300);
        return tx.execute(s -> {
            jdbc.queryForList("SELECT DOCUMENT_ID FROM EVIDENCE_DOCUMENT WHERE STATUS='PENDING' FOR UPDATE");
            if (!jdbc.queryForList("SELECT JOB_ID FROM TRAINING_JOB WHERE JOB_TYPE='REINDEX' AND STATUS IN ('QUEUED','RUNNING','EVALUATED')").isEmpty())
                throw new ApiException(ApiError.MLOPS_REINDEX_OPEN);
            var ids = jdbc.queryForList("SELECT DOCUMENT_ID FROM EVIDENCE_DOCUMENT WHERE STATUS='PENDING' ORDER BY DOCUMENT_ID", Long.class);
            var active = jdbc.queryForList("SELECT VERSION_ID FROM MODEL_VERSION WHERE MODEL_NAME='IDX' AND STATUS='ACTIVE' LIMIT 1", Long.class);
            var req = json.createObjectNode();
            req.put("model_name", "IDX");
            req.put("job_type", "REINDEX");
            req.put("dataset", "색인 대기 문서 " + ids.size() + "개");
            if (!active.isEmpty()) req.put("base_version_id", active.get(0));
            req.put("reason", reason);
            var job = mlops.createJob(req, userId);
            long jobId = ((Number) job.get("job_id")).longValue();
            jdbc.update("UPDATE TRAINING_JOB SET PARAMS=? WHERE JOB_ID=?", encode(Map.of("dataset", job.get("dataset"), "documents", ids)), jobId);
            return job;
        });
    }

    /** 학습 쪽: 색인 대기 문서와 문단 원문 (새 색인에 넣을 것). job을 주면 그 작업에 담긴 문서만 */
    public Map<String, Object> pending(Long jobId) {
        List<Long> ids;
        if (jobId != null) {
            var p = jdbc.queryForList("SELECT PARAMS FROM TRAINING_JOB WHERE JOB_ID=? AND JOB_TYPE='REINDEX'", jobId);
            if (p.isEmpty()) throw new ApiException(ApiError.NOT_FOUND);
            ids = new ArrayList<>();
            node(p.get(0).get("PARAMS")).path("documents").forEach(x -> ids.add(x.asLong()));
        } else ids = jdbc.queryForList("SELECT DOCUMENT_ID FROM EVIDENCE_DOCUMENT WHERE STATUS='PENDING' ORDER BY DOCUMENT_ID", Long.class);
        var docs = new ArrayList<Map<String, Object>>();
        for (long id : ids) {
            var d = jdbc.queryForList("SELECT * FROM EVIDENCE_DOCUMENT WHERE DOCUMENT_ID=?", id);
            if (d.isEmpty()) continue;
            var m = new LinkedHashMap<String, Object>();
            m.put("document_id", id);
            m.put("source_type", d.get(0).get("SOURCE_TYPE"));
            m.put("source_name", d.get(0).get("SOURCE_NAME"));
            m.put("source_year", d.get(0).get("SOURCE_YEAR"));
            m.put("status", d.get(0).get("STATUS"));
            m.put("paragraphs", jdbc.queryForList("SELECT PARA_TEXT FROM EVIDENCE_DOC WHERE DOC_ID=? ORDER BY CAST(SUBSTRING_INDEX(EVIDENCE_ID,'-',-1) AS UNSIGNED)", String.class, id));
            docs.add(m);
        }
        return Map.of("documents", docs);
    }

    /** 재색인 작업으로 새 IDX 버전이 등록되면 작업에 담긴 대기 문서를 그 버전의 '색인됨'으로 (MlopsService.register가 부름) */
    int markIndexed(long jobId, long versionId) {
        var p = jdbc.queryForList("SELECT PARAMS FROM TRAINING_JOB WHERE JOB_ID=? AND JOB_TYPE='REINDEX'", jobId);
        if (p.isEmpty()) return 0;
        int n = 0;
        for (JsonNode x : node(p.get(0).get("PARAMS")).path("documents"))
            n += jdbc.update("UPDATE EVIDENCE_DOCUMENT SET STATUS='INDEXED',INDEXED_VERSION_ID=? WHERE DOCUMENT_ID=? AND STATUS='PENDING'", versionId, x.asLong());
        return n;
    }

    private boolean inOpenJob(long docId) {
        for (var p : jdbc.queryForList("SELECT PARAMS FROM TRAINING_JOB WHERE JOB_TYPE='REINDEX' AND STATUS IN ('QUEUED','RUNNING','EVALUATED')", String.class))
            for (JsonNode x : node(p).path("documents")) if (x.asLong() == docId) return true;
        return false;
    }

    private Map<String, Object> doc(Map<String, Object> r) {
        var m = new LinkedHashMap<String, Object>();
        m.put("document_id", r.get("DOCUMENT_ID"));
        m.put("source_type", r.get("SOURCE_TYPE"));
        m.put("source_name", r.get("SOURCE_NAME"));
        m.put("source_year", r.get("SOURCE_YEAR"));
        m.put("paragraphs", r.get("PARAGRAPHS"));
        m.put("status", r.get("STATUS"));
        m.put("indexed_version", r.get("INDEXED_VERSION_ID") == null ? null
                : Map.of("version_id", r.get("INDEXED_VERSION_ID"), "version_no", r.get("VERSION_NO"), "status", r.get("VERSION_STATUS")));
        m.put("created_by", r.get("NICKNAME"));
        Object at = r.get("CREATED_AT");
        m.put("created_at", at instanceof java.sql.Timestamp ts ? ISO.format(ts.toLocalDateTime()) : at instanceof LocalDateTime l ? ISO.format(l) : String.valueOf(at));
        return m;
    }

    private static String text(JsonNode b, String key, int max) {
        JsonNode v = b.path(key);
        MlopsService.require(v.isTextual() && !v.asText().isBlank() && v.asText().trim().length() <= max);
        return v.asText().trim();
    }

    private String encode(Object v) {
        try { return json.writeValueAsString(v); } catch (Exception e) { throw new ApiException(ApiError.INTERNAL); }
    }

    private JsonNode node(Object v) {
        try { return v == null ? json.nullNode() : json.readTree(String.valueOf(v)); } catch (Exception e) { throw new ApiException(ApiError.INTERNAL); }
    }
}
