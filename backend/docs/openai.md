# OpenAI 건강 상담 답변 생성

## 현재 설정과 실행

기존 `ai/collector/collect_llm_answers.py`의 OpenAI 규격을 우선하여 서버에서만
`POST https://api.openai.com/v1/chat/completions`를 호출한다. Java 17 HttpClient와 기존 Jackson을 사용하며 새 의존성은 없다.
`store=false`, `stream=false`, `max_completion_tokens`를 명시한다.
모델은 기존 팀 설정에 기본값이 없어 **임의로 선택하지 않았다**. `OPENAI_MODEL`이 반드시 필요하다.

루트의 Git 제외 `.env`에 사용자가 직접 설정한다. 실제 키를 채팅·소스·모바일 환경변수에 넣지 않는다.

```dotenv
OPENAI_API_KEY=<본인 API 키>
OPENAI_MODEL=<팀에서 선택한 Chat Completions 호환 모델 ID>
```

기본 정책은 검사 완료 전 답변 비공개다. 워커가 없는 현재는 실제 답변이 생성되어도 공개하지 않는다.
가상 질문을 이용한 **개발용 미검사 답변 확인에만** 아래 두 설정을 함께 추가한다.

```dotenv
BACKEND_PROFILE=dev
LLM_ALLOW_UNCHECKED_PREVIEW=true
```

`dev` 또는 `local` 프로필이 아니거나 `prod`/`production`이 함께 활성화되면 preview가 차단된다.
요청 JSON으로 공개 여부를 바꿀 수 없다. 기본 포트는 계속 `127.0.0.1:38080`이며 DB 포트도 변경하지 않는다.

선택 환경변수:

| 변수 | 기본값 | 제한 |
|---|---:|---|
| OPENAI_MAX_INPUT_TOKENS | 8192 | 4096~16384, 아래 보수적 입력 예산 |
| OPENAI_MAX_OUTPUT_TOKENS | 1024 | 128~4096, reasoning을 포함하는 생성 토큰 상한 |
| OPENAI_CONNECT_TIMEOUT_SECONDS | 3 | 1~10초 |
| OPENAI_RESPONSE_TIMEOUT_SECONDS | 25 | 1~30초, 응답 본문 수신까지 포함 |

입력은 시스템 프롬프트 + 최근 메시지 최대 4개 + 현재 질문이다. 토크나이저 의존성을 추가하지 않고
UTF-8 바이트 합계 + 메시지 형식 여유 512를 입력 토큰 예산 이내로 제한한다. 이는 보수적 텍스트 예산이며
선택 모델 토크나이저의 정확한 사전 계측은 아니다. 초과하면 오래된 문맥부터 버리고, 현재 질문도 맞지 않으면 호출을 차단한다.
전역 2건·계정당 1건만 처리하며 전역 용량 초과는 즉시 `LLM_BUSY`로 종료한다. 자동 재시도와 무한 대기열은 없다.
같은 계정의 중복 질문은 새 USER 메시지 저장 전에 429/616·Retry-After 2초와 응급 안내로 거절해 대화 순서를 지킨다.
응답 본문은 64 KiB, 최종 마스킹 답변은 10,000자/60,000바이트 이내다. 중단된 답변은 공개하지 않는다.

## 처리 흐름과 공개 API

1. 기존 인증·회원 잠금·소유권·분당 제한·`ConsultationPreprocessor`를 재사용한다.
2. 기존 저장 동의에 따라 마스킹된 USER 메시지만 저장한다. 마스킹 실패에는 외부 호출을 예약하지 않는다.
3. 생성 가능하면 `RUNNING/PENDING`, `inspection.performed=null`, `reason=LLM_GENERATING`으로 접수한다.
   HTTP 202의 응급 안내를 즉시 반환하며 OpenAI 응답을 기다리지 않는다.
4. 트랜잭션 커밋 후 별도 스레드에서 인증·존재 여부를 재확인하고 외부 호출한다. 외부 호출 중 DB 잠금을 보유하지 않는다.
5. 답변을 다시 마스킹한 뒤 새 트랜잭션에서 현재 인증 세션·소유권·저장 동의를 재확인한다.
   탈퇴·삭제·세션 교체·처리 만료 후 결과는 저장하지 않는다.
6. 워커가 없으므로 `FAILED/UNCHECKED`, `inspection.performed=false`, `reason=WORKER_NOT_CONNECTED`로 끝낸다.
   생성 성공과 위험도 검사 완료는 다르다. `GET /api/checks/{id}`로 기존 앱이 폴링한다.

키 또는 모델 미설정: 기존 `AI_NOT_CONNECTED` terminal 응답과 구체적인 설정 누락 안내. 가짜 답변은 없다.
인증 오류·429·모델 사용 불가·시간 초과·빈 답변·거부·출력 한도·형식 오류에는 고정된 안전한 메시지만 사용한다.
외부 오류 본문·예외 원인·키·질문·답변을 로그나 응답 오류에 포함하지 않는다.
생성 실패의 GET 응답에는 기존 검사 정보와 함께 `error:{code:612,message:...}`를 추가한다.
40회 제한인 모바일 폴링과 별개로, 서버 재시작 등으로 남은 RUNNING 상태는 60초 뒤 조회 시 실패로 정리한다.

```json
{
  "status": "FAILED",
  "final_grade": "UNCHECKED",
  "answer": null,
  "inspection": {
    "performed": false,
    "reason": "WORKER_NOT_CONNECTED",
    "message": "답변은 생성되었지만 M1·M2 미연결로 검사하지 못해 공개하지 않습니다."
  }
}
```

개발 preview일 때만 `answer`에 실제 마스킹 답변을 넣으며, 미검사 경고를 함께 반환한다.
확률·범위·문장 분석·BM25 근거는 만들지 않는다. 기존 앱은 이 답변을 AI 말풍선에 표시하고 검사 불가를 유지한다.
시스템 프롬프트는 `src/main/resources/prompts/health-consultation.txt`에 있으며 건강 상담 전반을 다룬다.
7개 질환으로 답변 범위를 제한하거나 OpenAI에 자체 모델 판정을 맡기지 않는다.

## 개인정보와 다회차 상담

- 저장 동의: 마스킹된 질문과 생성 답변을 기존 테이블에 저장한다. 이전 대화도 외부 전송 직전에 다시 마스킹한다.
  preview 허용 시 AI 메시지를 기존 CONSULT_MESSAGE에 저장하여 기록 복원과 후속 상담 문맥으로 쓴다.
- preview 기본 비활성: 생성 답변은 CHECK_REQUEST.ANSWER_MASKED에만 보관하고 공개하지 않는다.
  상담 상세 API도 미검사 AI 메시지를 숨겨 기록 조회를 통한 우회 공개를 막는다.
- 저장 미동의 또는 생성 도중 동의 해제: 답변을 DB의 텍스트 필드나 CHECK_TASK.PAYLOAD에 저장하지 않는다.
  개발 preview용 마스킹 답변만 메모리에 최대 5분·128건 보관하고 매분 정리한다. 조회 시에도 기한과 소유권을 확인한다.
  재시작·기록 정리·보관 기한 경과 후에는 해당 임시 답변을 복구할 수 없다.
- **미동의 다회차 문맥 제한:** 기존 API는 `{question}`만 받으며 세션 ID도 null이다.
  따라서 미동의 질문은 현재 질문만 전송한다. API 계약을 임의 확장하거나 숨은 영구 세션을 만들지 않는다.
  후속 협의안은 크기 제한된 마스킹 대화 전달 또는 만료되는 비영구 대화 ID이며, 이번 단계에 도입하지 않았다.
- 정규식 마스킹은 모든 개인정보 제거를 보증하지 않는다. 실제 개인정보를 시연 입력에 사용하지 않는다.
- 현재 처리 흐름은 단일 프로세스다. 캐시·월 비용 상한·공유 작업 큐·서버 재시작 후 생성 재개는 미구현이다.
  토큰 사용량 숫자만 작업 메타데이터에 저장한다. 월 상한을 구현한 것처럼 613을 반환하지 않는다.

## 워커 연결 경계

11/27 내부 협의에 맞춰 답변이 있으면 범위에 관계없이 ANSWER 작업을 남긴다.
현재는 처리할 워커/내부 API가 없으므로 TRIAGE 및 ANSWER를 FAILED 메타데이터로만 남긴다.
작업 PAYLOAD에는 producer·reason·rule_ids·토큰 수만 저장한다. 텍스트나 가짜 모델 결과를 넣거나 QUEUED로 방치하지 않는다.
다음 단계에서 실제 작업 임대·롱 폴링·결과 업로드와 `question/answer/emergency/rule_hit` payload를 연결해야 한다.
scope IN/OUT과 임계값 적용은 워커 담당이며 백엔드에서 하드코딩하지 않는다. 이번 변경은 스키마·모델 컬럼을 수정하지 않는다.

## 빌드·검증·실행

```bash
cd /home/hyungjin/P_Project
docker compose --env-file /home/hyungjin/P_Project/.env -f /home/hyungjin/P_Project/infra/docker-compose.yml config --quiet
docker compose --env-file /home/hyungjin/P_Project/.env -f /home/hyungjin/P_Project/infra/docker-compose.yml build backend
docker compose --env-file /home/hyungjin/P_Project/.env -f /home/hyungjin/P_Project/infra/docker-compose.yml up -d --no-deps backend
curl --fail --silent http://127.0.0.1:38080/actuator/health
```

Dockerfile에서 Java 17·Gradle `test bootJar`를 실행한다. 추가 JUnit은 로컬 모의 HTTP와 가상 저장소만 사용하며 과금 API를 호출하지 않는다.
DB 컨테이너·볼륨을 재생성하지 않는다. 이미지가 바뀐 뒤 실행 컨테이너 JAR만 바꿔 검증하지 않는다.

공식 API: https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create
