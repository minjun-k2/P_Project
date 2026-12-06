# AI 워커 내부 API (백엔드 MVP)

JSON 계약은 [11/27 협의서 4절](../../ai/inference/내부API_협의초안.md)의 작업/결과 형식을 따른다.
Python 워커와 모델 코드는 수정하지 않는다. 수동 DB 마이그레이션 이후 스키마(24/249/40)를 사용한다.

## 설정과 접근 경계

| 환경변수 | 의미 |
| --- | --- |
| WORKER_ENABLED | 기본 false. 활성화할 때만 true |
| WORKER_TOKEN | 워커와 공유하는 내부 전용 키. 미설정이면 활성화·인증을 허용하지 않음 |
| OPENAI_API_KEY / OPENAI_MODEL | 기존 외부 답변 설정. 워커 활성화와 별개 |
| LLM_ALLOW_UNCHECKED_PREVIEW | 기존 dev/local 프로필에서만 미검사 답변 미리보기 허용 |

WORKER_TOKEN은 충분한 난수로 별도 생성해 루트 비추적 .env와 워커 환경에만 설정한다.
모바일 앱·EXPO_PUBLIC 변수에 넣지 않는다. 기본 키는 제공하지 않는다.
이번 작업에서는 루트 .env의 키를 생성/변경하거나 워커를 기본 활성화하지 않았다.

별도 Spring Security 체인에서 X-Internal-Key만 인증한다. 사용자 JWT로 내부 API를 호출할 수 없다.
활성 환경의 키 오류는 HTTP 401/701, 비활성 환경은 기존과 동일하게 403/609다.
일반 작업 체인은 아래 두 Method/경로만 허용한다. 별도 우선순위 체인의
`/internal/mlops/**`는 운영 버전 조회·재로드·heartbeat와 학습 담당 API를 제공한다.
병합 후 통합 점검과 설정은 [통합 호환성 기록](merge-compatibility.md)을 참고한다.

| Method | 경로 | 결과 |
| --- | --- | --- |
| GET | /internal/check-tasks/next?worker_id=...&types=TRIAGE,ANSWER | 200 작업 1건 또는 최대 25초 후 204 |
| POST | /internal/check-tasks/{taskId}/results | 200 OK, 종료된 작업은 409/711 |

형식 오류는 공통 HTTP 400/601, 본문 64KiB 초과는 413/601이다. 모델 버전 0은 거부한다.
동시 롱 폴러는 4개로 제한하며 초과는 503/708이다. 수면 중 DB 연결·트랜잭션·잠금을 유지하지 않는다.
호스트 백엔드 포트는 계속 127.0.0.1에 바인딩한다. 배포 Nginx의 외부 server에는
`location ^~ /internal/ { return 404; }`를 적용하고 워커는 내부 네트워크의 백엔드에 직접 연결해야 한다.
이번 작업에서는 Nginx를 생성하거나 외부 포트를 열지 않는다.

## 작업과 상태

- 비활성 기본 환경에서는 기존 미연동 응답·응급 안내를 유지한다.
- 활성 환경은 마스킹 성공 후 TRIAGE를 생성한다. OpenAI 미설정·실패와 관계없이 M1 처리가 가능하다.
- 실제 마스킹된 답변이 생기면 scope와 관계없이 ANSWER를 생성한다. M1 alert만으로 생략하지 않는다.
- ANSWER 할당 시 저장된 M1의 probs/alert와 서버 rule_hit을 보낸다. M1 미도착 시 emergency=null이다.
- PR #54(12/5): ANSWER 결과의 `emergency`와 `model_versions.M1`은 함께 생략하거나 함께 보낸다.
  보내면 TRIAGE와 동일한 형식·확률·alert/threshold·양수 M1 DB 버전 검증을 적용한다.
  워커 담당자가 `WORKER_ANSWER_M1=1`을 설정해야 재실행 결과를 전송한다(워커 기본값은 0).
  백엔드 `WORKER_ENABLED=false` 기본값과 실제 개발 환경은 유지한다.
- QUEUED → LEASED → DONE/FAILED. SELECT FOR UPDATE SKIP LOCKED로 TRIAGE부터 할당한다.
- 임대 30초, 최대 3회. 5초 주기로 확인하며 재시도 가능하면 QUEUED로 돌린다.
- 대기만 하는 작업도 운영상 180초 후 실패로 끝내 입력 보관을 제한한다. 모델 확률 기준값과는 무관한 보관 한도다.
- 종료 전에는 과거 임대자가 먼저 제출한 결과도 받는다. 실제 임대 이력이 없는 워커는 제출할 수 없다.
- 결과 검증·문장/근거 저장·상태 변경·PAYLOAD 삭제는 한 트랜잭션이다. 계정 → 요청 → 작업 순서로 잠근다.
- 요청 단위 DONE은 ANSWER 처리 완료와 TRIAGE 종료를 뜻한다. ANSWER가 먼저 끝나도 TRIAGE 대기 중에는
  RUNNING을 유지해 기존 모바일 폴링이 늦은 119 안내를 받을 수 있게 한다. OUT은 M2 미실행이며 안전 판정이 아니다.
  답변이 없으면 TRIAGE만 처리한 후 요청은 FAILED로 끝나지만 M1 확률·응급 안내는 제공한다.

WORKER_STATUS는 최초 폴링에서 지연 등록한다(HOST=internal-api). 이후 MLOps heartbeat가 실제
호스트·메모리·처리량을 갱신한다. 작업 할당은 기존 heartbeat 정보와 LAST_RELOAD를 덮어쓰지 않는다.

## 결과 저장

| 데이터 | 저장 위치 |
| --- | --- |
| M1 level/probs/alert/threshold | CHECK_REQUEST.EMERGENCY_RESULT |
| 서버 응급 규칙 | CHECK_REQUEST.RULE_HIT, 기존 EMERGENCY_LEVEL/BY |
| scope·권유·결합 경고·4개 기준값·잘림 | CHECK_REQUEST.SCOPE/CARE_ADVICE/COMBINED_FLAG/RISK_THRESHOLDS/TRUNCATED |
| 모델·색인 FK | 기존 M1_VERSION_ID/M2_VERSION_ID/IDX_VERSION_ID |
| 5개 위험 확률·강조·권유 | CHECK_SENTENCE.RISK_PROBS/FLAGGED/CARE_ADVICE |
| 대표 유형·그 유형 확률 | CHECK_SENTENCE.M2_RISK_TYPE/M2_SCORE |
| 근거 판정·3개 확률 | 기존 M3_VERDICT/PROB_SUPPORT/PROB_CONTRADICT/PROB_NOT_FOUND |
| 근거 ID·BM25·순위 | CHECK_EVIDENCE. 개별 VERDICT는 제공되지 않으므로 NULL |
| 처리 사유·임대 이력·LLM 상태 등 | CHECK_TASK.RESULT_META |

OUT 문장은 risk/evidence와 관련 확률을 NULL로 저장한다. IS_CLAIM도 만들지 않는다.
확률 키·0~1 범위·합계·최대 유형·alert/flagged와 적용 기준값의 관계를 검증한다.
문장 위치는 UTF-16이며 서로 겹치거나 surrogate pair를 나누거나 검사하지 않은 단어를 누락하면 거절한다.
BM25는 확률이 아니며 SIMILARITY DECIMAL(12,4)에 원래 점수로 저장한다.
근거는 요청 IDX 버전과 연결된 EVIDENCE_DOCUMENT를 참조해야 한다.
모델 버전은 양수인 실제 MODEL_VERSION 키이며 M1/M2/IDX 종류도 일치해야 한다.

ANSWER의 재실행 M1은 요청 행 잠금 아래 EMERGENCY_RESULT가 SQL NULL일 때만 저장한다.
이미 성공한 TRIAGE의 확률·버전·alert는 ANSWER로 덮어쓰지 않는다. 이후 정상 TRIAGE가 도착하면
기존 TRIAGE 처리처럼 모델 결과를 갱신하되, 앞서 규칙/재실행 M1이 올린 119 안내는 해제하지 않는다.
TRIAGE 실패 뒤 ANSWER로 M1을 확보했다면 공개 결과에 확률을 제공하고 '규칙 안내만 가능'이라고 표시하지 않는다.
서비스 기준값은 워커의 `WORKER_M1_ALERT_THRESHOLD=0.40` 설정이다(PR #46).
백엔드는 이를 고정하지 않고 실제 반환된 threshold와 alert의 일관성을 검증한다.

RESULT_META 허용 값은 서버가 만든 producer/reason/llm_state/llm_reason/rule_ids/ephemeral,
최대 3개 leased_workers와 검증된 error_code/latency_ms다. 워커의 자유 문구 message는 저장하지 않는다.
기존 감사 기록은 RESULT_META가 없으면 PAYLOAD를 읽는 하위 호환을 유지한다.

## 개인정보·답변 공개

저장 동의한 입력만 임시 DB PAYLOAD에 넣고, 작업 종료·최종 실패 때 NULL로 비운다.
미동의 입력과 답변은 최대 256개·5분의 메모리 저장소에만 두며 DB의 PAYLOAD/질문/답변/대화에는 쓰지 않는다.
서버 재시작·만료로 메모리 입력을 잃으면 작업은 실패로 끝낸다. 원문을 복원하거나 가짜 답변으로 채우지 않는다.
OpenAI 처리 완료 시 현재 동의를 다시 확인한다. 생성 중 동의를 껐다면 새 답변을 영구 저장하지 않는다.

일반 모드에서 답변은 ANSWER 완료 후 공개하며 실패 답변은 조회와 기록에서 숨긴다.
dev/local 미리보기는 기존 명시적 설정이 있을 때만 경고와 함께 허용한다.
OUT 답변에는 검사 범위 밖 경고를 제공한다. 잘린 결과에는 검사하지 않은 뒷부분이 있음을 알린다.
근거 원문은 SHOW_TEXT=Y인 경우만 SQL에서 가져온다.
기록 삭제·탈퇴는 대기 작업을 무효화하고 입력을 지운다. 늦은 결과로 개인 텍스트를 복원하지 않는다.

## 공개 결과 조회

기존 GET /api/checks/{checkId}의 소유권 인증과 응답 틀을 유지하면서 다음 필드를 제공한다.

- status, inspection(performed/reason/message): 진행·완료·실패·OUT 구분
- emergency: 기존 level/by/guidance + M1 probs/alert/threshold/model_level
- answer, scope, care_advice, combined_flag, thresholds, truncated, offset_unit=UTF16
- sentences: 워커 문장 결과 + text. evidence.items에 source/show_text/text를 권한에 따라 추가
- model_versions, latency_ms, processing(TRIAGE/ANSWER/답변 생성 상태)

신규 결과의 final_grade·department는 NULL이다. 전체 위험 가능성은 위험 4개 확률의 합이며
대표 유형의 M2_SCORE 또는 BM25를 전체 위험 확률로 쓰지 않는다.
모바일 어댑터는 공개 응답의 scope/M1/문장 결과를 매핑한다. 외부 답변의 [붙여넣기 검사](paste-checks.md)도
동일 작업 임대·결과 검증·저장·조회 파이프라인을 사용한다. 질문 없는 PASTE의 현재 워커 제약은 해당 문서를 참고한다.
현재 모바일 자동 폴링은 약 60초(1.5초 × 40회)로 제한된다. 그 이후 도착한 M1은 사용자의 재조회로
확인할 수 있으며, 최대 3회 임대 시간과의 정합성·응급 알림 방식은 후속 모바일 작업에서 협의해야 한다.

## 검증 실행

```bash
DOCKER_BUILDKIT=0 docker build --target build --memory=768m --memory-swap=768m \
  --cpu-period=100000 --cpu-quota=100000 --tag guardrail-backend:worker-build backend
python3 -B backend/tests/worker_integration.py
# PR #54 변경만 집중 검증 (동일 build 이미지 사용, 격리 DB·모의 결과)
python3 -B backend/tests/worker_m1_integration.py
```

통합 스크립트는 동일 MariaDB 인스턴스 안에 이름이 고유한 격리 DB·전용 DB 계정을 만든다.
테스트 클래스 전용 서버를 127.0.0.1의 임의 포트에 실행한다. 모의 OpenAI 클라이언트만 사용하며
실제 모델/의료 근거를 등록하지 않는다. 양수 테스트 버전·비의료 근거는 격리 DB에만 넣는다.
수정하지 않은 ai/inference/worker/client.py의 ApiClient로 실제 HTTP를 호출한다.
테스트 컨테이너·DB·계정·임시 환경 파일을 정리하고 개발 DB 체크섬이 유지되는지 확인한다.
workerTestServer와 모의 클라이언트는 src/test에만 있으며 운영 bootJar에는 포함되지 않는다.

## 후속 협의

- PR #54의 ANSWER 재실행 M1 선택 필드를 지원한다. 워커 설정과 실제 모델 검증은 별도 준비한다.
- 현재 워커는 M2 ONNX와 meta.json의 유형별 임계값을 지원한다. 실제 파일 준비와 추론은 별도 검증이 필요하다.
- 가짜 워커의 버전 0은 실제 DB FK에 저장할 수 없다. 운영 버전을 등록·승격하고 VersionWatcher가 반환한
  양수 DB ID로 매핑해야 한다. 파일 경로·해시 확인과 워커 VM의 파일 배치는 별도 준비한다.
- Java 응급 규칙은 기존 구현을 유지했다. ai/rules/emergency_rules.json v0와 패턴의 완전한 일치는 별도 점검이 필요하다.
  PR #57은 워커 scope 판단 v1 변경이며 Java 119 규칙 변경이 아니다. R1/R3/R4 상세 기준서와
  현재 7개 Java 규칙/팀 v0 전체 규칙의 정합성은 [최종 연동 기록](ai-final-compatibility.md)을 참고한다.
- 개발 mock_server의 형식 오류 799는 주석의 서버 적용 지침에 따라 공통 400/601로 처리한다.
- SSE와 메시지 브로커는 미구현이다. heartbeat·모델/근거 적재 API는 MLOps 코드에 있으며 실제 모델 실행은 미검증이다.
