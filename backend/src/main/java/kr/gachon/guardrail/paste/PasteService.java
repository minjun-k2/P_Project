package kr.gachon.guardrail.paste;

import java.security.SecureRandom;
import java.util.*;
import kr.gachon.guardrail.auth.AccountService;
import kr.gachon.guardrail.auth.AuthenticatedUser;
import kr.gachon.guardrail.common.*;
import kr.gachon.guardrail.consultation.ConsultationRepository;
import kr.gachon.guardrail.consultation.QuestionRateLimiter;
import kr.gachon.guardrail.worker.WorkerResultReader;
import kr.gachon.guardrail.worker.WorkerTaskService;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/** PASTE requests have no CONSULT_SESSION/MESSAGE. No LLM dependency or generation path. */
@Service
public class PasteService {
    private final AccountService accounts;
    private final PastePreprocessor preprocessor;
    private final QuestionRateLimiter limit;
    private final JdbcTemplate jdbc;
    private final ConsultationRepository checks;
    private final WorkerTaskService workers;
    private final WorkerResultReader results;
    private final SecureRandom random=new SecureRandom();
    public PasteService(AccountService accounts,PastePreprocessor preprocessor,QuestionRateLimiter limit,JdbcTemplate jdbc,
                        ConsultationRepository checks,WorkerTaskService workers,WorkerResultReader results) {
        this.accounts=accounts; this.preprocessor=preprocessor; this.limit=limit; this.jdbc=jdbc;
        this.checks=checks; this.workers=workers; this.results=results;
    }
    @Transactional
    public Map<String,Object> create(AuthenticatedUser principal,PasteController.Input request) {
        var account=accounts.lockCurrentAccount(principal);
        var input=preprocessor.process(request.question(),request.answer(),request.sourceAi());
        limit.acquire(account.userId(),input.emergency());
        var now=java.time.LocalDateTime.now(java.time.ZoneId.of("Asia/Seoul")).withNano(0);
        String id=null;
        for(int attempt=0;attempt<5;attempt++) {
            byte[] bytes=new byte[13]; random.nextBytes(bytes);
            String candidate="C-"+Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
            try {
                jdbc.update("""
                    INSERT INTO CHECK_REQUEST(CHECK_ID,SOURCE_TYPE,USER_ID,SOURCE_AI,QUESTION_MASKED,ANSWER_MASKED,
                        STATUS,EMERGENCY_LEVEL,EMERGENCY_BY,RULE_HIT,REQUESTED_AT,COMPLETED_AT)
                    VALUES(?,'PASTE',?,?,?,?,'FAILED',?,'RULE',?,?,?)
                    """,candidate,account.userId(),account.saveHistory()?input.sourceAi():null,account.saveHistory()?input.question():null,
                        account.saveHistory()?input.answer():null,input.emergency().level().name(),input.emergency().immediate119(),now,now);
                id=candidate; break;
            } catch(org.springframework.dao.DuplicateKeyException ignored) { /* Retry only the random PK insert. */ }
        }
        if(id==null) throw new ApiException(ApiError.INTERNAL);
        try { workers.startPaste(id,account.userId(),account.saveHistory(),input); }
        catch(ApiException exception) {
            if(exception.error==ApiError.RATE_LIMIT) throw new QuestionRateLimiter.LimitExceeded(2,input.emergency());
            throw exception;
        }
        var response=ApiResponse.of(202,"접수","check_id",id);
        response.putAll(results.result(checks.check(id,account.userId()),account.userId(),false));
        return response;
    }
    @Transactional
    public Map<String,Object> list(AuthenticatedUser principal,int page,int size) {
        long owner=accounts.lockCurrentAccount(principal).userId();
        var items=jdbc.queryForList("""
            SELECT CHECK_ID,QUESTION_MASKED,SOURCE_AI,STATUS,REQUESTED_AT FROM CHECK_REQUEST
            WHERE USER_ID=? AND SOURCE_TYPE='PASTE' AND ANSWER_MASKED IS NOT NULL
            ORDER BY REQUESTED_AT DESC,CHECK_ID DESC LIMIT ? OFFSET ?
            """,owner,size,(long)page*size).stream().map(row -> {
                var item=new LinkedHashMap<String,Object>(); item.put("check_id",row.get("CHECK_ID"));
                item.put("question",row.get("QUESTION_MASKED")); item.put("source_ai",row.get("SOURCE_AI"));
                item.put("status",row.get("STATUS"));
                item.put("requested_at",((java.sql.Timestamp)row.get("REQUESTED_AT")).toLocalDateTime().atOffset(java.time.ZoneOffset.ofHours(9)).toString());
                return item;
            }).toList();
        return ApiResponse.ok("checks",items,"page",page,"size",size);
    }
    @Transactional
    public int delete(AuthenticatedUser principal,String id,boolean confirm) {
        long owner=accounts.lockCurrentAccount(principal).userId();
        if(id==null && !confirm) throw new ApiException(ApiError.INPUT);
        List<String> ids;
        if(id!=null) {
            var row=checks.check(id,owner);
            if(!"PASTE".equals(row.get("SOURCE_TYPE"))) throw new ApiException(ApiError.NOT_FOUND);
            ids=List.of(id);
        } else ids=jdbc.queryForList("SELECT CHECK_ID FROM CHECK_REQUEST WHERE USER_ID=? AND SOURCE_TYPE='PASTE' ORDER BY CHECK_ID",String.class,owner);
        for(String check:ids) {
            workers.clearCheck(check);
            jdbc.update("UPDATE REPORT_REVIEW v JOIN REPORT p ON p.REPORT_ID=v.REPORT_ID SET v.MEMO=NULL WHERE p.CHECK_ID=?",check);
            jdbc.update("UPDATE REPORT SET CONTENT=NULL WHERE CHECK_ID=?",check);
            jdbc.update("UPDATE CHECK_SENTENCE SET REASON=NULL WHERE CHECK_ID=?",check);
            jdbc.update("UPDATE CHECK_TASK SET PAYLOAD=NULL,LEASED_AT=NULL,STATUS=IF(STATUS IN ('QUEUED','LEASED'),'FAILED',STATUS) WHERE CHECK_ID=?",check);
            jdbc.update("""
                UPDATE CHECK_REQUEST SET USER_ID=NULL,QUESTION_MASKED=NULL,ANSWER_MASKED=NULL,SOURCE_AI=NULL,
                    COMPLETED_AT=COALESCE(COMPLETED_AT,?),STATUS=IF(STATUS IN ('QUEUED','RUNNING'),'FAILED',STATUS)
                WHERE CHECK_ID=? AND USER_ID=? AND SOURCE_TYPE='PASTE'
                """,java.time.LocalDateTime.now(java.time.ZoneId.of("Asia/Seoul")).withNano(0),check,owner);
        }
        return ids.size();
    }
}
