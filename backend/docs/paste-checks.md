# 외부 AI 답변 붙여넣기 검사

설계서 137쪽, 194~195쪽의 `POST /api/paste-checks`를 따른다. 결과는 최신
[공개 워커 결과 계약](worker-api.md)의 `GET /api/checks/{checkId}`를 재사용한다.
구형 종합 등급·M3·추천 진료과는 새로 구현하지 않는다. OpenAI 호출 경로가 없는 서비스다.

## API

모두 JWT USER 인증이 필요하다. 인증 없음 401/607, 타인 자료 403/609, 없는 자료 404/610,
입력 오류 400/601, 호출 제한 429/616이다. 상담 질문과 회원당 분당 10회 제한을 공유한다.

| Method | 경로 | 요청 / 응답 |
| --- | --- | --- |
| POST | `/api/paste-checks` | `{question?, answer, source_ai?}` → 202, `check_id` + 현재 공개 검사 결과 |
| GET | `/api/checks/{checkId}` | 기존 결과·소유권 검사 재사용 |
| GET | `/api/paste-checks?page=0&size=20` | `checks`, `page`, `size` (1~100), 최근 요청순 |
| DELETE | `/api/paste-checks/{checkId}` | 본인 PASTE의 입력·개인 연결 제거, 200 |
| DELETE | `/api/paste-checks?confirm=true` | 본인의 PASTE 전체 정리, `deleted`는 정리한 요청 수 |

POST는 설계서 계약이다. 별도 PASTE 기록 목록·삭제 경로는 설계서에 없으므로 위 3개를
최소 확장으로 추가했다. CONSULT_SESSION/MESSAGE를 만들거나 상담 목록에 섞지 않는다.
전체 붙여넣기 삭제는 저장하지 않은 진행 중 요청도 취소한다. 상담 기록 삭제와 별개다.

입력은 문자열만 받는다. 답변은 공백만 있는 값을 제외한 1~5,000 Unicode 코드 포인트,
질문은 선택·최대 1,000자, AI 이름은 선택·최대 50자(기존 SOURCE_AI 길이)다.
빈 선택 항목은 null로 처리한다. 질문을 답변으로 대체하거나 질문을 생성하지 않는다.

```json
{"question":"(원래 질문, 선택)","answer":"(외부 AI 답변)","source_ai":"(AI 이름, 선택)"}
```

접수에는 검사 완료를 뜻하지 않는 HTTP 202를 사용한다. 결과에 `source_type="PASTE"`,
`source_ai`, 표시 가능한 마스킹 `question`을 추가한다. 상담 응답은 변경하지 않는다.
새 화면은 확률·기준값·근거·UTF16 위치 등 기존 공개 결과 필드를 그대로 사용한다.

목록 항목은 `check_id`, 마스킹된 `question`(선택), `source_ai`, `status`, `requested_at`이다.
저장 동의하에 ANSWER_MASKED가 저장된 기록만 목록에 나온다. 현재 동의를 껐어도 이전 기록은
삭제 전까지 남는다. 실패 기록이 목록에 있다고 검사된 답변을 공개하는 것은 아니다.

## 처리와 개인정보

1. 기존 회원 행 잠금으로 인증·동의와 직렬화하고 질문/답변 길이를 검사한다.
2. 질문은 ConsultationPreprocessor, 답변·AI 이름은 같은 TextMasker를 사용한다.
   원문 질문과 답변에서 응급 규칙을 실행하고 마스킹 결과에서도 재확인한다.
   어느 한쪽 마스킹 실패 시 두 텍스트 모두 저장·워커 전달을 차단한다. 규칙 119 안내는 유지한다.
3. CHECK_REQUEST의 SOURCE_TYPE은 기존 워커 규격 `PASTE`, MESSAGE_ID는 NULL이다.
   동의한 경우만 마스킹 QUESTION_MASKED/ANSWER_MASKED/SOURCE_AI를 저장한다.
4. 활성 워커 + 질문 있는 요청은 동일 트랜잭션에서 TRIAGE/ANSWER를 각각 한 번 만든다.
   기존 임대·재시도·검증·결과 저장과 ApiClient를 사용하며 LLM 생성은 호출하지 않는다.
   동일 검사에 작업이 이미 있으면 재생성을 거부한다. 별도 POST는 새 검사로 취급하며,
   앱은 중복 제출과 네트워크 불확실 상황의 자동 재전송을 차단한다.
5. 미동의 입력은 기존 최대 256건·5분 메모리 한도만 사용한다. DB PAYLOAD도 NULL이다.
   종료·최종 실패 시 PAYLOAD를 비우고, 메모리 입력을 잃으면 실패한다. 임시 결과의 텍스트는 만료될 수 있다.
6. 일반 상담과 같은 ANSWER 완료 후 답변 공개 정책을 유지한다. 미검사 외부 답변을 서버가
   생성한 건강 상담처럼 표시하지 않는다. OUT·실패·미검사는 안전 판정이 아니다.
7. 삭제·탈퇴는 입력과 임대를 제거하고 개인 참조를 NULL로 바꾼다. 수치·근거·통계 행은 유지한다.
   늦은 결과는 409/711로 거부하며 삭제된 텍스트를 복원하지 않는다.

정규식 마스킹의 미탐지 한계는 [기존 전처리 문서](preprocessing.md)와 같다. 원문·키·토큰은 로그에 남기지 않는다.
기록 저장 동의 해제는 기존 기록 삭제와 별개이며, 이후 새 입력만 영구 저장하지 않는다.

## 현재 워커와 질문 없는 입력의 차이

설계서 137쪽은 질문이 없으면 M1 없이 답변의 M2 검사만 하도록 정의한다. 그러나 현 워커
`worker/display.py:answer_result`는 emergency가 없으면 빈 질문으로도 M1을 다시 실행하며,
`DisplayRule.scope`는 질문으로만 범위를 정한다. 답변만 보내면 올바른 검사 범위를 보장할 수 없다.

AI 코드를 수정하거나 내부 JSON에 가짜 확률/대체 질문을 넣지 않는다. 현재는 질문 없는 입력을
접수하되 TRIAGE를 만들지 않고 `FAILED`, `inspection.performed=false`,
`QUESTIONLESS_WORKER_UNSUPPORTED`로 명확히 반환한다. 답변에서 감지한 응급 안내는 유지한다.
AI 담당이 질문 없는 ANSWER의 범위·M1 생략 규격을 정한 뒤 이 분기를 해제해야 한다.

WORKER_ENABLED=false에서는 `WORKER_NOT_CONNECTED`로 끝내며 실행할 수 없는 작업을 쌓지 않는다.
마스킹 실패는 `MASKING_FAILED`, 실제 작업 실패는 `WORKER_FAILED`다.
개발 DB의 WORKER_ENABLED와 OpenAI 설정은 이 구현에서 변경하지 않는다.

## 검증과 실행

```bash
DOCKER_BUILDKIT=0 docker build --target build --memory=768m --memory-swap=768m \
  --cpu-period=100000 --cpu-quota=100000 --tag guardrail-backend:worker-build backend
python3 -B backend/tests/paste_integration.py
python3 -B backend/tests/worker_integration.py

DOCKER_BUILDKIT=0 docker build --memory=768m --memory-swap=768m \
  --cpu-period=100000 --cpu-quota=100000 --tag guardrail-backend:local backend
docker compose --env-file /home/hyungjin/P_Project/.env \
  -f /home/hyungjin/P_Project/infra/docker-compose.yml up -d --no-deps --no-build --force-recreate backend
curl --fail --silent http://127.0.0.1:38080/actuator/health
```

통합 테스트는 고유한 `guardrail_worker_it_*` 격리 DB와 전용 계정·테스트 서버만 사용한다.
기존 인증·상담 회귀 스크립트도 격리 서버/DB로 재지정한다. 개발 DB에는 테스트 데이터를 쓰지 않는다.
테스트 클래스의 LLM 호출 감지 파일이 없어야 하며 실제 OpenAI 네트워크 호출은 없다.
종료 시 격리 자원을 정리하고 개발 DB 전체 테이블 체크섬·249개 컬럼·40개 FK 보존을 확인한다.
