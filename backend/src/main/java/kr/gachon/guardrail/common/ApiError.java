package kr.gachon.guardrail.common;

public enum ApiError {
    INPUT(400, 601, "입력 형식 오류"),
    DUPLICATE_ID(409, 602, "아이디 중복"),
    PASSWORD_RULE(400, 603, "비밀번호 규칙 위반"),
    AGREEMENTS(400, 604, "필수 동의 누락"),
    LOGIN(401, 605, "아이디 또는 비밀번호 불일치"),
    LOCKED(423, 606, "로그인 5회 실패로 10분 잠금"),
    TOKEN(401, 607, "토큰 없음·만료·위조"),
    CURRENT_PASSWORD(400, 608, "현재 비밀번호 불일치"),
    FORBIDDEN(403, 609, "다른 사람(다른 업체)의 자료 접근"),
    NOT_FOUND(404, 610, "대상 없음"),
    RATE_LIMIT(429, 616, "호출 한도 초과"),
    INACTIVE(403, 617, "탈퇴·정지 계정"),
    DUPLICATE_REPORT(409, 618, "같은 문장에 같은 유형으로 이미 신고함"),
    WORKER_KEY(401, 701, "내부 API 인증 실패"),
    WORKER_STALE(409, 711, "이미 종료되었거나 사용할 수 없는 작업"),
    WORKER_BUSY(503, 708, "내부 API 일시 사용 불가"),
    MLOPS_NOT_PROMOTABLE(409, 951, "교체할 수 없는 버전 (시험 통과 대기 버전만 가능)"),
    MLOPS_NO_ROLLBACK(409, 952, "되돌릴 직전 운영 버전이 없음"),
    MLOPS_EVIDENCE_CONFLICT(409, 953, "이미 등록된 근거 ID와 버전 또는 내용이 충돌함"),
    MLOPS_JOB_CLOSED(409, 954, "이미 끝난 재학습 작업"),
    MLOPS_DOC_NOT_PENDING(409, 955, "색인 대기 문서만 지울 수 있음"),
    MLOPS_REINDEX_OPEN(409, 956, "진행 중인 재색인 작업이 있음"),
    WORKER_SIZE(413, 601, "요청 크기 초과"),
    INTERNAL(500, 500, "서버 내부 오류");

    public final int status;
    public final int code;
    public final String message;

    ApiError(int status, int code, String message) {
        this.status = status;
        this.code = code;
        this.message = message;
    }
}
