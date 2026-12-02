package kr.gachon.guardrail.consultation;

import java.sql.PreparedStatement;
import java.sql.Statement;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.List;
import java.util.Map;
import kr.gachon.guardrail.common.ApiError;
import kr.gachon.guardrail.common.ApiException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.support.GeneratedKeyHolder;
import org.springframework.stereotype.Repository;

@Repository
public class ConsultationRepository {
    private final JdbcTemplate jdbc;
    private kr.gachon.guardrail.worker.WorkerTaskService workers;
    @org.springframework.beans.factory.annotation.Autowired
    public void setWorkers(kr.gachon.guardrail.worker.WorkerTaskService workers) { this.workers=workers; }
    public ConsultationRepository(JdbcTemplate jdbc) { this.jdbc = jdbc; }

    public void requireOwner(long sessionId, long userId) {
        List<Long> owners = jdbc.query("SELECT USER_ID FROM CONSULT_SESSION WHERE SESSION_ID = ?",
                (rs, row) -> rs.getLong(1), sessionId);
        if (owners.isEmpty()) throw new ApiException(ApiError.NOT_FOUND);
        if (owners.get(0) != userId) throw new ApiException(ApiError.FORBIDDEN);
    }

    public long createSession(long userId, String title, LocalDateTime now) {
        return insertId("INSERT INTO CONSULT_SESSION(USER_ID,TITLE,PINNED,CREATED_AT,UPDATED_AT) VALUES(?,?,'N',?,?)",
                userId, title, now, now);
    }

    public long createMessage(long sessionId, String masked, LocalDateTime now) {
        long id = insertId("INSERT INTO CONSULT_MESSAGE(SESSION_ID,SENDER,CONTENT_MASKED,CREATED_AT) VALUES(?,'USER',?,?)",
                sessionId, masked, now);
        jdbc.update("UPDATE CONSULT_SESSION SET UPDATED_AT=? WHERE SESSION_ID=?", now, sessionId);
        return id;
    }

    public boolean createUnchecked(String id, long userId, Long messageId, String level, String metadata, LocalDateTime now) {
        // Question/answer are deliberately not duplicated here, even for consenting users.
        try {
            jdbc.update("""
                INSERT INTO CHECK_REQUEST(CHECK_ID,SOURCE_TYPE,USER_ID,MESSAGE_ID,STATUS,EMERGENCY_LEVEL,
                    EMERGENCY_BY,FINAL_GRADE,REQUESTED_AT,COMPLETED_AT)
                VALUES(?,'CHAT',?,?,'FAILED',?,'RULE','UNCHECKED',?,?)
                """, id, userId, messageId, level, now, now);
        } catch (org.springframework.dao.DuplicateKeyException exception) {
            return false; // Only the check ID insert is retried, before any dependent task exists.
        }
        // Terminal audit metadata only. No question, answer or runnable/queued task.
        jdbc.update("""
                INSERT INTO CHECK_TASK(CHECK_ID,TASK_TYPE,STATUS,PAYLOAD,ATTEMPTS,CREATED_AT)
                VALUES(?,'TRIAGE','FAILED',?,0,?)
                """, id, metadata, now);
        return true;
    }

    public Map<String, Object> check(String id, long userId) {
        List<Map<String, Object>> rows = jdbc.queryForList("""
                SELECT r.*, (SELECT COALESCE(t.RESULT_META,t.PAYLOAD) FROM CHECK_TASK t WHERE t.CHECK_ID=r.CHECK_ID
                    ORDER BY t.TASK_ID DESC LIMIT 1) AS PROCESSING_METADATA
                FROM CHECK_REQUEST r WHERE r.CHECK_ID=?
                """, id);
        if (rows.isEmpty()) throw new ApiException(ApiError.NOT_FOUND);
        Map<String, Object> row = rows.get(0);
        Object owner = row.get("USER_ID");
        if (!(owner instanceof Number n) || n.longValue() != userId) throw new ApiException(ApiError.FORBIDDEN);
        return row;
    }

    public void beginGeneration(String id, String metadata) {
        if(workers!=null && workers.managed(id)) { workers.generationStarted(id,metadata); return; }
        jdbc.update("UPDATE CHECK_REQUEST SET STATUS='RUNNING',FINAL_GRADE='PENDING',COMPLETED_AT=NULL WHERE CHECK_ID=?", id);
        jdbc.update("UPDATE CHECK_TASK SET PAYLOAD=? WHERE CHECK_ID=? AND TASK_TYPE='TRIAGE'", metadata, id);
    }

    public void generationUnavailable(String id, String metadata, LocalDateTime now) {
        if(workers!=null && workers.managed(id)) { workers.generationUnavailable(id,metadata); return; }
        jdbc.update("UPDATE CHECK_REQUEST SET STATUS='FAILED',FINAL_GRADE='UNCHECKED',COMPLETED_AT=? WHERE CHECK_ID=?", now, id);
        jdbc.update("UPDATE CHECK_TASK SET PAYLOAD=? WHERE CHECK_ID=? AND TASK_TYPE='TRIAGE'", metadata, id);
    }

    public List<kr.gachon.guardrail.llm.OpenAiClient.Message> recentContext(long sessionId, long beforeMessageId) {
        var rows = jdbc.query("""
                SELECT SENDER,LEFT(CONTENT_MASKED,10000) AS CONTENT FROM CONSULT_MESSAGE
                WHERE SESSION_ID=? AND MESSAGE_ID<? AND SENDER IN ('USER','AI')
                ORDER BY MESSAGE_ID DESC LIMIT 4
                """, (rs, index) -> new kr.gachon.guardrail.llm.OpenAiClient.Message(
                "USER".equals(rs.getString("SENDER")) ? "user" : "assistant", rs.getString("CONTENT")), sessionId, beforeMessageId);
        java.util.Collections.reverse(rows);
        return rows;
    }

    /** Called after rechecking the account lock, ownership and current saving consent. */
    public boolean finishGeneration(String id, long userId, String answer, String model, String metadata,
                                    boolean save, boolean preview, LocalDateTime now) {
        if(workers!=null && workers.managed(id)) return workers.finishGeneration(id,userId,answer,model,metadata,save);
        int changed = jdbc.update("""
                UPDATE CHECK_REQUEST SET STATUS='FAILED',FINAL_GRADE='UNCHECKED',COMPLETED_AT=?,
                    ANSWER_MASKED=?,SOURCE_AI=? WHERE CHECK_ID=? AND USER_ID=? AND STATUS='RUNNING'
                """, now, save ? answer : null, answer == null ? null : model, id, userId);
        if (changed == 0) return false; // Deleted/anonymized or already finished; never resurrect data.
        jdbc.update("UPDATE CHECK_TASK SET PAYLOAD=? WHERE CHECK_ID=? AND TASK_TYPE='TRIAGE'", metadata, id);
        if (answer != null) {
            // An ANSWER audit exists regardless of scope. No runnable task until the real worker is connected.
            jdbc.update("""
                    INSERT INTO CHECK_TASK(CHECK_ID,TASK_TYPE,STATUS,PAYLOAD,ATTEMPTS,CREATED_AT)
                    VALUES(?,'ANSWER','FAILED',?,0,?)
                    """, id, metadata, now);
            if (save && preview) {
                jdbc.update("""
                        INSERT INTO CONSULT_MESSAGE(SESSION_ID,SENDER,CONTENT_MASKED,LLM_NAME,CREATED_AT)
                        SELECT q.SESSION_ID,'AI',?,?,? FROM CONSULT_MESSAGE q
                        JOIN CHECK_REQUEST r ON r.MESSAGE_ID=q.MESSAGE_ID JOIN CONSULT_SESSION s ON s.SESSION_ID=q.SESSION_ID
                        WHERE r.CHECK_ID=? AND r.USER_ID=? AND s.USER_ID=?
                        """, answer, model, now, id, userId, userId);
                jdbc.update("""
                        UPDATE CONSULT_SESSION s JOIN CONSULT_MESSAGE q ON q.SESSION_ID=s.SESSION_ID
                        JOIN CHECK_REQUEST r ON r.MESSAGE_ID=q.MESSAGE_ID SET s.UPDATED_AT=? WHERE r.CHECK_ID=?
                        """, now, id);
            }
        }
        return true;
    }

    public List<Map<String, Object>> sessions(long userId, int page, int size) {
        return jdbc.query("""
                SELECT s.*, (SELECT r.FINAL_GRADE FROM CHECK_REQUEST r
                    JOIN CONSULT_MESSAGE m ON m.MESSAGE_ID=r.MESSAGE_ID
                    WHERE m.SESSION_ID=s.SESSION_ID AND r.USER_ID=?
                    ORDER BY m.MESSAGE_ID DESC,r.REQUESTED_AT DESC,r.CHECK_ID DESC LIMIT 1) AS LAST_GRADE
                FROM CONSULT_SESSION s WHERE s.USER_ID=?
                ORDER BY (s.PINNED='Y') DESC,s.UPDATED_AT DESC,s.SESSION_ID DESC LIMIT ? OFFSET ?
                """, (rs, row) -> {
                    Map<String, Object> result = new java.util.LinkedHashMap<>();
                    result.put("session_id", rs.getLong("SESSION_ID"));
                    result.put("title", rs.getString("TITLE"));
                    result.put("pinned", "Y".equals(rs.getString("PINNED")));
                    result.put("last_grade", rs.getString("LAST_GRADE"));
                    result.put("updated_at", rs.getTimestamp("UPDATED_AT").toLocalDateTime().atOffset(ZoneOffset.ofHours(9)).toString());
                    return result;
                }, userId, userId, size, (long) page * size);
    }

    public Map<String, Object> session(long id) {
        return jdbc.queryForMap("SELECT TITLE,PINNED FROM CONSULT_SESSION WHERE SESSION_ID=?", id);
    }

    public List<Map<String, Object>> messages(long sessionId, long userId) {
        return messages(sessionId, userId, false);
    }

    public List<Map<String, Object>> messages(long sessionId, long userId, boolean uncheckedPreview) {
        return jdbc.query("""
                SELECT m.*,r.CHECK_ID,r.FINAL_GRADE FROM CONSULT_MESSAGE m
                LEFT JOIN CHECK_REQUEST r ON r.CHECK_ID=(SELECT q.CHECK_ID FROM CHECK_REQUEST q
                    WHERE q.MESSAGE_ID=m.MESSAGE_ID AND q.USER_ID=?
                    ORDER BY q.REQUESTED_AT DESC,q.CHECK_ID DESC LIMIT 1)
                WHERE m.SESSION_ID=? AND (m.SENDER<>'AI' OR ? OR EXISTS (
                    SELECT 1 FROM CHECK_REQUEST checked WHERE checked.USER_ID=? AND checked.STATUS='DONE'
                    AND checked.SCOPE IN ('IN','OUT') AND checked.ANSWER_MASKED=m.CONTENT_MASKED
                    AND checked.MESSAGE_ID=(SELECT previous.MESSAGE_ID FROM CONSULT_MESSAGE previous
                        WHERE previous.SESSION_ID=m.SESSION_ID AND previous.SENDER='USER' AND previous.MESSAGE_ID<m.MESSAGE_ID
                        ORDER BY previous.MESSAGE_ID DESC LIMIT 1))) ORDER BY m.MESSAGE_ID
                """, (rs, row) -> {
                    Map<String, Object> result = new java.util.LinkedHashMap<>();
                    result.put("message_id", rs.getLong("MESSAGE_ID"));
                    result.put("sender", rs.getString("SENDER"));
                    result.put("content", rs.getString("CONTENT_MASKED"));
                    result.put("check_id", rs.getString("CHECK_ID"));
                    result.put("final_grade", rs.getString("FINAL_GRADE"));
                    result.put("created_at", rs.getTimestamp("CREATED_AT").toLocalDateTime().atOffset(ZoneOffset.ofHours(9)).toString());
                    return result;
                }, userId, sessionId, uncheckedPreview, userId);
    }

    public void update(long id, String title, Boolean pinned, LocalDateTime now) {
        jdbc.update("""
                UPDATE CONSULT_SESSION SET TITLE=COALESCE(?,TITLE),PINNED=COALESCE(?,PINNED),UPDATED_AT=?
                WHERE SESSION_ID=?
                """, title, pinned == null ? null : (pinned ? "Y" : "N"), now, id);
    }

    private long insertId(String sql, Object... args) {
        GeneratedKeyHolder key = new GeneratedKeyHolder();
        jdbc.update(connection -> {
            PreparedStatement statement = connection.prepareStatement(sql, Statement.RETURN_GENERATED_KEYS);
            for (int i = 0; i < args.length; i++) statement.setObject(i + 1, args[i]);
            return statement;
        }, key);
        return java.util.Objects.requireNonNull(key.getKey()).longValue();
    }
}
