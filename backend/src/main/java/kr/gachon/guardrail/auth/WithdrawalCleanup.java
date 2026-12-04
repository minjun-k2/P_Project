package kr.gachon.guardrail.auth;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
public class WithdrawalCleanup {
    private final JdbcTemplate jdbc;
    private kr.gachon.guardrail.worker.WorkerTaskService workers;
    @org.springframework.beans.factory.annotation.Autowired
    public void setWorkers(kr.gachon.guardrail.worker.WorkerTaskService workers) { this.workers=workers; }

    public WithdrawalCleanup(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    // Called inside the account transaction, before removing identifying joins.
    public void anonymize(long userId) {
        if(workers!=null) workers.clearUser(userId);
        jdbc.update("""
                UPDATE REPORT_REVIEW rr JOIN REPORT p ON p.REPORT_ID = rr.REPORT_ID
                LEFT JOIN CHECK_REQUEST r ON r.CHECK_ID = p.CHECK_ID
                LEFT JOIN CONSULT_MESSAGE m ON m.MESSAGE_ID = r.MESSAGE_ID
                LEFT JOIN CONSULT_SESSION s ON s.SESSION_ID = m.SESSION_ID
                SET rr.MEMO = NULL
                WHERE p.USER_ID = ? OR r.USER_ID = ? OR s.USER_ID = ?
                """, userId, userId, userId);
        jdbc.update("""
                UPDATE REPORT p LEFT JOIN CHECK_REQUEST r ON r.CHECK_ID = p.CHECK_ID
                LEFT JOIN CONSULT_MESSAGE m ON m.MESSAGE_ID = r.MESSAGE_ID
                LEFT JOIN CONSULT_SESSION s ON s.SESSION_ID = m.SESSION_ID
                SET p.CONTENT = NULL, p.USER_ID = IF(p.USER_ID = ?, NULL, p.USER_ID)
                WHERE p.USER_ID = ? OR r.USER_ID = ? OR s.USER_ID = ?
                """, userId, userId, userId, userId);
        jdbc.update("""
                UPDATE CHECK_SENTENCE cs JOIN CHECK_REQUEST r ON r.CHECK_ID = cs.CHECK_ID
                LEFT JOIN CONSULT_MESSAGE m ON m.MESSAGE_ID = r.MESSAGE_ID
                LEFT JOIN CONSULT_SESSION s ON s.SESSION_ID = m.SESSION_ID
                SET cs.REASON = NULL WHERE r.USER_ID = ? OR s.USER_ID = ?
                """, userId, userId);
        jdbc.update("""
                UPDATE CHECK_TASK t JOIN CHECK_REQUEST r ON r.CHECK_ID = t.CHECK_ID
                LEFT JOIN CONSULT_MESSAGE m ON m.MESSAGE_ID = r.MESSAGE_ID
                LEFT JOIN CONSULT_SESSION s ON s.SESSION_ID = m.SESSION_ID
                SET t.PAYLOAD = NULL,
                    t.STATUS = IF(t.STATUS IN ('QUEUED', 'LEASED'), 'FAILED', t.STATUS),
                    t.LEASED_AT = NULL
                WHERE r.USER_ID = ? OR s.USER_ID = ?
                """, userId, userId);
        jdbc.update("""
                UPDATE CHECK_REQUEST r
                LEFT JOIN CONSULT_MESSAGE m ON m.MESSAGE_ID = r.MESSAGE_ID
                LEFT JOIN CONSULT_SESSION s ON s.SESSION_ID = m.SESSION_ID
                SET r.USER_ID = NULL, r.MESSAGE_ID = NULL,
                    r.QUESTION_MASKED = NULL, r.ANSWER_MASKED = NULL,
                    r.SOURCE_AI = IF(r.SOURCE_TYPE='PASTE',NULL,r.SOURCE_AI),
                    r.FINAL_GRADE = IF(r.STATUS IN ('QUEUED', 'RUNNING'), 'UNCHECKED', r.FINAL_GRADE),
                    r.COMPLETED_AT = IF(r.STATUS IN ('QUEUED', 'RUNNING'),
                                        COALESCE(r.COMPLETED_AT, ?), r.COMPLETED_AT),
                    r.STATUS = IF(r.STATUS IN ('QUEUED', 'RUNNING'), 'FAILED', r.STATUS)
                WHERE r.USER_ID = ? OR s.USER_ID = ?
                """, java.time.LocalDateTime.now(java.time.ZoneId.of("Asia/Seoul")), userId, userId);
        jdbc.update("""
                DELETE m FROM CONSULT_MESSAGE m
                JOIN CONSULT_SESSION s ON s.SESSION_ID = m.SESSION_ID WHERE s.USER_ID = ?
                """, userId);
        jdbc.update("DELETE FROM CONSULT_SESSION WHERE USER_ID = ?", userId);
    }
}
