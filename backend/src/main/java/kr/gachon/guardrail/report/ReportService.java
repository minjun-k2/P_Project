package kr.gachon.guardrail.report;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.sql.Statement;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.time.ZoneOffset;
import java.util.*;
import kr.gachon.guardrail.auth.AccountService;
import kr.gachon.guardrail.auth.AuthenticatedUser;
import kr.gachon.guardrail.common.*;
import kr.gachon.guardrail.consultation.ConsultationRepository;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.support.GeneratedKeyHolder;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

@Service
public class ReportService {
    private final AccountService accounts;
    private final ConsultationRepository checks;
    private final JdbcTemplate jdbc;
    private final ObjectMapper json;
    private final ReportContent content;

    public ReportService(AccountService accounts, ConsultationRepository checks, JdbcTemplate jdbc,
                         ObjectMapper json, ReportContent content) {
        this.accounts = accounts; this.checks = checks; this.jdbc = jdbc; this.json = json; this.content = content;
    }

    @Transactional
    public Map<String, Object> targets(AuthenticatedUser principal, String checkId) {
        var account = accounts.lockCurrentAccount(principal);
        var row = checks.check(checkId, account.userId());
        requireUserSource(row);
        return ApiResponse.ok("check_id", checkId, "source_type", row.get("SOURCE_TYPE"),
                "session_title", title(row), "content_allowed", account.saveHistory(), "targets", targetList(row));
    }

    @Transactional
    public Map<String, Object> create(AuthenticatedUser principal, ReportInput input) {
        var account = accounts.lockCurrentAccount(principal);
        // Same account -> check lock order as deletion/withdrawal and worker completion.
        var row = checks.check(input.checkId(), account.userId());
        requireUserSource(row);
        jdbc.queryForList("SELECT CHECK_ID FROM CHECK_REQUEST WHERE CHECK_ID=? FOR UPDATE", input.checkId());
        var target = targetList(row).stream().filter(t -> Objects.equals(t.get("sentence_index"), input.sentenceIndex()))
                .findFirst().orElseThrow(() -> new ApiException(ApiError.INPUT));
        ReportInput.require(((List<?>) target.get("types")).contains(input.type()));
        if (jdbc.queryForObject("""
                SELECT COUNT(*) FROM REPORT WHERE CHECK_ID=? AND USER_ID=?
                    AND SENTENCE_INDEX <=> ? AND REPORT_TYPE=?
                """, Integer.class, input.checkId(), account.userId(), input.sentenceIndex(), input.type()) > 0)
            throw new ApiException(ApiError.DUPLICATE_REPORT);
        String masked = content.prepare(input.content(), account.saveHistory());
        String model = null, original = null;
        if (input.sentenceIndex() != null) {
            var sentence = jdbc.queryForMap("SELECT M2_RISK_TYPE,M3_VERDICT FROM CHECK_SENTENCE WHERE CHECK_ID=? AND SENTENCE_INDEX=?",
                    input.checkId(), input.sentenceIndex());
            model = "M2"; // Evidence classification is now integrated into M2; never assign legacy M3.
            original = (String) sentence.get("EVIDENCE_ERROR".equals(input.type()) ? "M3_VERDICT" : "M2_RISK_TYPE");
        } else if ("EMERGENCY_MISS".equals(input.type()) && row.get("M1_VERSION_ID") != null) {
            model = "M1"; original = node(row.get("EMERGENCY_RESULT")).path("level").asText(null);
        } else if ("EVIDENCE_ERROR".equals(input.type())) {
            model = "M2"; // A whole-answer evidence complaint has no single representative verdict.
        }
        var now = LocalDateTime.now(ZoneId.of("Asia/Seoul")).withNano(0);
        Object[] args = {input.checkId(), input.sentenceIndex(), account.userId(), input.type(), masked, model, original, now};
        var key = new GeneratedKeyHolder();
        jdbc.update(connection -> {
            var statement = connection.prepareStatement("""
                INSERT INTO REPORT(CHECK_ID,SENTENCE_INDEX,USER_ID,REPORT_TYPE,CONTENT,STATUS,TARGET_MODEL,ORIGINAL_LABEL,CREATED_AT)
                VALUES(?,?,?,?,?,'PENDING',?,?,?)
                """, Statement.RETURN_GENERATED_KEYS);
            for (int i = 0; i < args.length; i++) statement.setObject(i + 1, args[i]);
            return statement;
        }, key);
        return ApiResponse.of(201, "접수", "report_id", "R-" + Objects.requireNonNull(key.getKey()).longValue());
    }

    @Transactional
    public Map<String, Object> list(AuthenticatedUser principal, int page, int size) {
        long owner = accounts.lockCurrentAccount(principal).userId();
        var reports = jdbc.queryForList(SELECT + " WHERE p.USER_ID=? ORDER BY p.CREATED_AT DESC,p.REPORT_ID DESC LIMIT ? OFFSET ?",
                owner, size, (long) page * size).stream().map(row -> present(row, owner)).toList();
        long total = jdbc.queryForObject("SELECT COUNT(*) FROM REPORT WHERE USER_ID=?", Long.class, owner);
        return ApiResponse.ok("reports", reports, "page", page, "size", size, "total", total);
    }

    @Transactional
    public Map<String, Object> detail(AuthenticatedUser principal, String reportId) {
        long owner = accounts.lockCurrentAccount(principal).userId();
        long id;
        try { ReportInput.require(reportId.matches("R-[1-9][0-9]{0,18}")); id = Long.parseLong(reportId.substring(2)); }
        catch (NumberFormatException ignored) { throw new ApiException(ApiError.INPUT); }
        var rows = jdbc.queryForList(SELECT + " WHERE p.REPORT_ID=?", id);
        if (rows.isEmpty()) throw new ApiException(ApiError.NOT_FOUND);
        Object user = rows.get(0).get("USER_ID");
        if (!(user instanceof Number n) || n.longValue() != owner) throw new ApiException(ApiError.FORBIDDEN);
        return ApiResponse.ok("report", present(rows.get(0), owner));
    }

    private List<Map<String, Object>> targetList(Map<String, Object> row) {
        String check = (String) row.get("CHECK_ID");
        var targets = new ArrayList<Map<String, Object>>();
        var whole = new ArrayList<String>();
        boolean m1 = row.get("M1_VERSION_ID") != null && node(row.get("EMERGENCY_RESULT")).isObject();
        var sentences = jdbc.queryForList("SELECT * FROM CHECK_SENTENCE WHERE CHECK_ID=? ORDER BY SENTENCE_INDEX", check);
        boolean m2 = "IN".equals(row.get("SCOPE")) && jdbc.queryForObject(
                "SELECT COUNT(*) FROM CHECK_TASK WHERE CHECK_ID=? AND TASK_TYPE='ANSWER' AND STATUS='DONE'", Integer.class, check) > 0;
        if (m1 || m2) whole.addAll(List.of("FALSE_ALARM", "MISSED_RISK"));
        var allEvidence = jdbc.queryForList("SELECT DISTINCT EVIDENCE_ID FROM CHECK_EVIDENCE WHERE CHECK_ID=? ORDER BY EVIDENCE_ID", String.class, check);
        if (m2 && (!allEvidence.isEmpty() || sentences.stream().anyMatch(s -> s.get("M3_VERDICT") != null))) whole.add("EVIDENCE_ERROR");
        whole.add("EMERGENCY_MISS"); // Includes failed/unchecked results: missing emergency guidance can still be reported.
        targets.add(target(null, whole, allEvidence));
        if (m2) for (var s : sentences) {
            int index = ((Number) s.get("SENTENCE_INDEX")).intValue();
            var types = new ArrayList<String>();
            if (s.get("RISK_PROBS") != null || s.get("M2_RISK_TYPE") != null)
                types.addAll(List.of("FALSE_ALARM", "MISSED_RISK"));
            var ids = jdbc.queryForList("SELECT EVIDENCE_ID FROM CHECK_EVIDENCE WHERE CHECK_ID=? AND SENTENCE_INDEX=? ORDER BY RANK_NO",
                    String.class, check, index);
            if (!ids.isEmpty() || s.get("M3_VERDICT") != null) types.add("EVIDENCE_ERROR");
            types.add("EMERGENCY_MISS");
            targets.add(target(index, types, ids));
        }
        return targets;
    }

    private static Map<String, Object> target(Integer index, List<String> types, List<String> evidence) {
        var t = new LinkedHashMap<String, Object>(); t.put("sentence_index", index);
        t.put("label", index == null ? "답변 전체 · 응급 안내" : "문장 " + (index + 1));
        t.put("types", types); t.put("evidence_ids", evidence); return t;
    }

    private static void requireUserSource(Map<String, Object> row) {
        if (!Set.of("CHAT", "PASTE").contains(row.get("SOURCE_TYPE"))) throw new ApiException(ApiError.NOT_FOUND);
    }

    private String title(Map<String, Object> row) {
        if ("PASTE".equals(row.get("SOURCE_TYPE"))) return "외부 AI 답변 검사";
        if (row.get("MESSAGE_ID") != null) {
            var names = jdbc.queryForList("SELECT s.TITLE FROM CONSULT_SESSION s JOIN CONSULT_MESSAGE m ON m.SESSION_ID=s.SESSION_ID WHERE m.MESSAGE_ID=?",
                    String.class, row.get("MESSAGE_ID"));
            if (!names.isEmpty()) return names.get(0);
        }
        return "건강 상담 검사";
    }

    private static final String SELECT = """
        SELECT p.*,r.USER_ID AS CHECK_OWNER,r.SOURCE_TYPE,m.SESSION_ID,s.TITLE,
            v.DECISION,v.REVIEWED_AT
        FROM REPORT p JOIN CHECK_REQUEST r ON r.CHECK_ID=p.CHECK_ID
        LEFT JOIN CONSULT_MESSAGE m ON m.MESSAGE_ID=r.MESSAGE_ID
        LEFT JOIN CONSULT_SESSION s ON s.SESSION_ID=m.SESSION_ID
        LEFT JOIN REPORT_REVIEW v ON v.REPORT_ID=p.REPORT_ID
        """;

    private Map<String, Object> present(Map<String, Object> r, long owner) {
        boolean deleted = !(r.get("CHECK_OWNER") instanceof Number n) || n.longValue() != owner;
        var out = new LinkedHashMap<String, Object>();
        out.put("report_id", "R-" + r.get("REPORT_ID")); out.put("check_id", r.get("CHECK_ID"));
        out.put("sentence_index", r.get("SENTENCE_INDEX")); out.put("type", r.get("REPORT_TYPE"));
        out.put("content", deleted ? null : r.get("CONTENT")); out.put("status", r.get("STATUS"));
        out.put("session_title", deleted ? "삭제된 검사 기록" : r.get("TITLE") != null ? r.get("TITLE")
                : "PASTE".equals(r.get("SOURCE_TYPE")) ? "외부 AI 답변 검사" : "건강 상담 검사");
        out.put("source_type", r.get("SOURCE_TYPE")); out.put("target_deleted", deleted);
        out.put("target_model", r.get("TARGET_MODEL")); out.put("original_label", r.get("ORIGINAL_LABEL"));
        out.put("created_at", iso(r.get("CREATED_AT")));
        // Admin-only memo, corrected training label, reviewer identity and dataset IDs are never exposed.
        out.put("review", r.get("DECISION") == null ? null : Map.of("decision", r.get("DECISION"), "reviewed_at", iso(r.get("REVIEWED_AT"))));
        return out;
    }

    private static String iso(Object value) {
        return ((java.sql.Timestamp) value).toLocalDateTime().atOffset(ZoneOffset.ofHours(9)).toString();
    }
    private JsonNode node(Object value) {
        try { return value == null ? json.nullNode() : json.readTree(value.toString()); }
        catch (Exception ignored) { throw new ApiException(ApiError.INTERNAL); }
    }
}
