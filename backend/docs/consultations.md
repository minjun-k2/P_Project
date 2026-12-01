# 상담 세션·메시지 API

> OpenAI 생성·개발용 미검사 preview·동의 처리의 현재 동작은 [OpenAI 연동](openai.md)을 우선한다.
> 아래 미연동 설명은 키/모델 미설정 및 기존 prototype 검사 행의 호환 계약이다.

설계서 128~135, 190~193, 197~200쪽을 읽고, 기존 24개 테이블을 변경하지 않고 구현했다.
2026-11-28 기준 M1·M2 개편 JSON·임계값·검사 범위·외부 LLM 제공업체는 미확정이다.
이 문서는 백엔드 기록 관리와 미검사 상태 계약만 정의하며 AI 모델의 최종 응답 계약을 대신하지 않는다.

## API

모든 API는 기존 JWT Bearer 인증과 USER 역할이 필요하다. 인증 없음은 401/607,
타인 자료는 403/609, 없는 자료는 404/610이다. SSE·워커 내부 API·업체 API는 계속 차단한다.

| Method | 경로 | 요청 / 응답 |
|---|---|---|
| POST | `/api/consultations` | `{question}` → 202, `session_id`, `message_id`, `check_id`, 미검사 상태·응급 안내 |
| POST | `/api/consultations/{sessionId}/messages` | `{question}` → 위와 동일 |
| GET | `/api/consultations?page=0&size=20` | `sessions`, `page`, `size` (size 1~100) |
| GET | `/api/consultations/{sessionId}` | 제목·고정 여부·마스킹된 `messages` |
| PUT | `/api/consultations/{sessionId}` | `{title?, pinned?}` 중 하나 이상 → 200 |
| DELETE | `/api/consultations/{sessionId}` | 200 |
| DELETE | `/api/consultations?confirm=true` | 200, `deleted`는 삭제된 세션 수 |
| GET | `/api/checks/{checkId}` | 저장된 처리 상태·응급 안내·미검사 사유 |

기본 목록은 고정 먼저, 수정 시각 내림차순, 동률은 세션 ID 내림차순이다.
날짜는 +09:00 ISO-8601이다. 질문 1~1,000자와 제목 1~40자는 Unicode 코드 포인트로 센다.
제목은 마스킹 전후 모두 길이를 검증하며 자동 제목은 마스킹된 질문 앞 40자다.
미입력·빈값·길이 초과·잘못된 페이지·전체 삭제 confirm 누락/false는 400/601이다.

## 질문 처리와 개인정보

1. 현재 계정을 행 잠금하고 JWT 세션 해시·상태를 재확인한다. 기존 상담이면 소유권도 확인한다.
   동의 변경·로그아웃·탈퇴가 같은 회원 잠금을 사용하므로 필터 인증 후 경쟁 조건도 막는다.
2. 기존 `ConsultationPreprocessor.preprocess`를 호출한다. 원문은 지역 변수로만 사용하며 로그에 남기지 않는다.
3. 두 질문 API를 합쳐 회원당 최근 60초에 10회만 허용한다. 초과는 429/616과 `Retry-After`.
   제한 응답에도 감지한 응급 안내를 포함한다. 단일 백엔드 메모리 제한이며 재시작하면 초기화된다.
   여러 인스턴스 배포 시 공통 제한 저장소로 교체해야 한다. 만료 항목을 정리하고 최대 10,000계정으로 제한한다.
4. **현재 USERS.PRIVACY_AGREED=Y이고 마스킹에 성공했을 때만** 세션·USER 메시지를 저장한다.
   제목도 같은 마스킹 모듈을 사용한다. AI/SYSTEM 답변 메시지는 생성하지 않는다.
5. 미동의/마스킹 실패이면 세션·메시지 ID는 null이다. 기존 상담으로 질문해도 기존 기록은 그대로 두고
   새 텍스트·제목·메시지를 추가하지 않는다. 세션이 없는 사용자는 후속 질문도 새 상담 POST를 사용한다.
6. `CHECK_REQUEST`에는 소유권·응급 수준·완료 시각만 저장하고 QUESTION_MASKED/ANSWER_MASKED는 항상 NULL이다.
   저장 동의가 있어도 질문은 CONSULT_MESSAGE에만 두어 본문을 중복 저장하지 않는다.
   CHECK_TASK에는 `producer`, 사유, 규칙 ID만 JSON으로 기록한다. 질문·답변·개인정보 원문은 넣지 않는다.

검사번호는 `C-` + 104비트 난수의 URL-safe Base64(총 20자)다. DB PK가 중복을 최종 차단하며
중복 시 다시 생성한다. 사용자별 행 잠금과 별개로 여러 사용자의 동시 요청에도 PK로 보호한다.

정규식 마스킹은 미탐지 가능성이 있다. 성공 여부가 완전 익명화를 보증하지는 않는다.
기존 [전처리 한계](preprocessing.md)를 그대로 적용한다. 마스킹 예외 시 원문 대체 저장/전송은 하지 않는다.

## 현재 미검사 상태

접수 HTTP 202는 요청 등록을 뜻하며 AI 작업 대기를 뜻하지 않는다.

```json
{
  "status": "FAILED",
  "final_grade": "UNCHECKED",
  "inspection": {
    "performed": false,
    "reason": "AI_NOT_CONNECTED",
    "message": "외부 LLM 및 AI 검사가 연결되지 않아 검사하지 않았습니다."
  }
}
```

- 기존 DB와 호환되는 FAILED/UNCHECKED만 쓴다. SAFE·CAUTION·RISK 등 임상 등급을 계산하지 않는다.
- 마스킹 실패 사유는 `MASKING_FAILED`. 응급 안내는 이 실패와 독립적으로 유지한다.
- CHECK_TASK는 즉시 FAILED로 끝나는 메타데이터 행이다. QUEUED/LEASED 작업은 생성하지 않는다.
- 결과 조회의 `answer`와 `latency_ms`는 null, `sentences`는 빈 배열, `model_versions`는 빈 객체다.
  모델 확률·추천 진료과·근거를 만들지 않는다. 응급 규칙 미검출 GENERAL은 안전 판정이 아니다.
- 개편 계약이 없는 기존 검사 행은 저장된 상태와 응급 수준만 제공하고
  `inspection.performed=null`, `reason=RESULT_CONTRACT_PENDING`으로 구분한다.
  구형 모델의 등급·답변·확률을 새 계약의 결과로 해석하여 반환하지 않는다.

## 기록 삭제와 탈퇴 호환

회원 행 잠금 안에서 소유한 세션에 연결된 자료만 정리한다.

- CONSULT_MESSAGE → CONSULT_SESSION 순서로 실제 삭제한다.
- 관련 CHECK_REQUEST의 메시지 FK·질문·답변을 NULL로 바꾸며, 삭제 회원 본인의 USER_ID만 NULL로 바꾼다.
  검사 행·수치·근거 관계는 통계용으로 보존한다. 삭제 후 비식별 검사 ID 조회는 403/609다.
- 관련 CHECK_TASK payload와 임대 정보를 비우고 진행 중 작업을 FAILED로 끝낸다.
- 연결된 검사 사유·신고 본문·검수 메모의 자유문구를 비운다. REPORT/REPORT_REVIEW 행과
  신고자 참조·판정 값은 유지한다. 다른 사용자 검사·신고나 QUALITY_DAILY는 일괄 삭제하지 않는다.
- 전체 삭제도 본인 세션에 연결된 범위만 대상으로 한다. 세션 없는 비동의 요청의 텍스트 없는
  검사 메타데이터는 상담 기록 삭제 대상이 아니다.
- 기존 회원 탈퇴 `WithdrawalCleanup`은 그대로 유지하며, 새 상담·삭제와 회원 잠금으로 직렬화한다.

## 이후 연결할 위치

`ConsultationService`는 인증·동의·소유권·전처리·저장을, `CheckProcessingService`는 현재 미연동 상태를 맡는다.
LLM/워커 계약 확정 후 이 경계에 실제 처리 계획을 연결한다. 외부 호출은 DB 잠금을 유지한 채 실행하지 않고
접수 트랜잭션 커밋 후 처리하도록 구성해야 한다. 이번에는 실행할 비동기 작업을 예약하지 않는다.

실제 연동 시에도 전처리 실패의 전달 차단, 미동의 텍스트의 임시 처리 후 삭제, 결과 수신의 소유권·버전 검증,
응급 안내의 단조 유지(`retainAtLeast`)를 지켜야 한다. 새 모델 확률 필드·검사 범위·M2 생략 정책은 합의 후 추가한다.

## 검증

Dockerfile의 `test bootJar`에 기존 전처리 테스트와 분당 제한·저장 차단·ID 충돌 재시도 테스트가 포함된다.
실제 새 이미지로 backend 서비스만 재생성한 다음 아래 테스트를 실행한다.

```bash
python3 -B backend/tests/consultation_integration.py
```

기존 인증 검증 스크립트의 HTTP/SQL 도우미만 재사용하며 인증 전체 테스트를 자동 실행하지 않는다.
가상 질문·임의 계정만 쓰고, 본인 실행의 접두어/ID로 제한해 finally에서 임시 자료를 정리한다.
24개 테이블의 기존 데이터 체크섬과 238개 컬럼·40개 FK를 전후 대조한다.
