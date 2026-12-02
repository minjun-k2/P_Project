package kr.gachon.guardrail.consultation;

import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.List;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
public class ConsultationHistoryCleanup {
    private final JdbcTemplate jdbc;
    private kr.gachon.guardrail.worker.WorkerTaskService workers;
    @org.springframework.beans.factory.annotation.Autowired
    public void setWorkers(kr.gachon.guardrail.worker.WorkerTaskService workers) { this.workers=workers; }
    public ConsultationHistoryCleanup(JdbcTemplate jdbc) { this.jdbc = jdbc; }

    /** Called under the account lock. Preserve check/report/evidence/statistics rows, remove private text. */
    public int delete(long userId, Long sessionId, LocalDateTime now) {
        if(workers!=null) workers.clearHistory(userId,sessionId);
        String scope = "s.USER_ID=?" + (sessionId == null ? "" : " AND s.SESSION_ID=?");
        Object[] args = sessionId == null ? new Object[]{userId} : new Object[]{userId, sessionId};
        String joins = " JOIN CONSULT_MESSAGE m ON m.MESSAGE_ID=r.MESSAGE_ID JOIN CONSULT_SESSION s ON s.SESSION_ID=m.SESSION_ID ";
        jdbc.update("UPDATE REPORT_REVIEW v JOIN REPORT p ON p.REPORT_ID=v.REPORT_ID JOIN CHECK_REQUEST r ON r.CHECK_ID=p.CHECK_ID"
                + joins + "SET v.MEMO=NULL WHERE " + scope, args);
        jdbc.update("UPDATE REPORT p JOIN CHECK_REQUEST r ON r.CHECK_ID=p.CHECK_ID"
                + joins + "SET p.CONTENT=NULL WHERE " + scope, args);
        jdbc.update("UPDATE CHECK_SENTENCE c JOIN CHECK_REQUEST r ON r.CHECK_ID=c.CHECK_ID"
                + joins + "SET c.REASON=NULL WHERE " + scope, args);
        jdbc.update("UPDATE CHECK_TASK t JOIN CHECK_REQUEST r ON r.CHECK_ID=t.CHECK_ID" + joins
                + "SET t.PAYLOAD=NULL,t.STATUS=IF(t.STATUS IN ('QUEUED','LEASED'),'FAILED',t.STATUS),t.LEASED_AT=NULL WHERE " + scope, args);
        List<Object> parameters = new ArrayList<>(List.of(userId, now));
        parameters.addAll(List.of(args));
        jdbc.update("UPDATE CHECK_REQUEST r" + joins + """
                SET r.USER_ID=IF(r.USER_ID=?,NULL,r.USER_ID),r.MESSAGE_ID=NULL,
                    r.QUESTION_MASKED=NULL,r.ANSWER_MASKED=NULL,
                    r.FINAL_GRADE=IF(r.STATUS IN ('QUEUED','RUNNING'),'UNCHECKED',r.FINAL_GRADE),
                    r.COMPLETED_AT=IF(r.STATUS IN ('QUEUED','RUNNING'),COALESCE(r.COMPLETED_AT,?),r.COMPLETED_AT),
                    r.STATUS=IF(r.STATUS IN ('QUEUED','RUNNING'),'FAILED',r.STATUS)
                WHERE
                """ + scope, parameters.toArray());
        if(workers!=null && sessionId==null) workers.cancelUnsaved(userId);
        jdbc.update("DELETE m FROM CONSULT_MESSAGE m JOIN CONSULT_SESSION s ON s.SESSION_ID=m.SESSION_ID WHERE " + scope, args);
        return jdbc.update("DELETE s FROM CONSULT_SESSION s WHERE " + scope, args);
    }
}
