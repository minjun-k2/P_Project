# development / 붙여넣기 검사 통합 점검

대상: `ad6c8d1` (`9eb96a5` + development `82819e9`).
실제 모델 추론·OpenAI 호출·개발 DB 운영 변경 없이 검증한다.

## 최소 호환 수정

- Compose backend에 `MLOPS_TRAINING_TOKEN`을 전달한다. 빈 값이면 학습 API 인증은 거부된다.
  키를 자동 생성하지 않으며 기존 `WORKER_ENABLED=false` 기본값을 유지한다.
- MLOps 요청 크기 4MiB 제한을 Content-Length 없는 chunked 요청에도 적용한다.
- 같은 IDX 버전에서 동일 근거 ID를 재전송하면 동일한 본문·출처·질환·표시 권한·데이터 버전인 경우만 허용한다.
  다른 내용이나 다른 IDX 버전은 HTTP 409/953이다. 동일 재시도의 응답 `updated` 개수는 유지하지만
  기존 근거 행은 수정하지 않는다. 업로드는 IDX 행 잠금으로 직렬화한다.
  공개 결과가 EVIDENCE_DOC를 참조하므로 과거 검사의 원문·SHOW_TEXT를 바꾸는 것을 막기 위함이다.

## 인증 경계

체인 순서: `MlopsSecurityConfig @Order(0)` → `WorkerSecurityConfig @Order(1)` → 사용자 JWT 체인.
MLOps `/internal/mlops/**`는 워커 키와 학습 키의 역할을 분리하며 나머지 `/internal/**`는 작업 API만 허용한다.
사용자/관리자 JWT로 내부 API 인증을 대신할 수 없고, 내부 키로 관리자 API를 호출할 수 없다.
관리자 API는 명시된 Method·경로의 ADMIN만 허용한다. 사용자·업체·검토자 역할은 접근할 수 없다.
WORKER_ENABLED=false이면 작업 API는 403이며 워커 키의 MLOps 인증도 허용하지 않는다.
학습 키 인증은 이 토글과 별개다. 두 키는 반드시 다른 값으로 담당자가 설정해야 한다.

## DB와 결과 계약

기존 24개 테이블 / 249개 컬럼 / 40개 FK를 그대로 사용한다. 이번 수정에 스키마 변경은 필요 없다.
`DEPLOYMENT.ACTION VARCHAR(13)`과 `STATUS VARCHAR(16)`은 현재 사용한 상태를 수용한다.
MODEL_VERSION 양수 PK를 M1/M2/IDX 종류까지 검증해 검사 FK에 저장한다. 버전 0은 거절한다.
heartbeat의 버전 0은 운영 상태 보고용 JSON에만 담길 수 있고 검사 결과용 FK가 아니다.
M2 ONNX의 5개 위험 확률, 3개 근거 확률, 유형별 기준값과 BM25 점수는 기존 결과 저장 구조를 사용한다.
색인마다 새 EVIDENCE_ID를 사용한다. 최신 `build_evidence.py --id_block 0~9`는 100만 개 단위 번호 칸을
사용한다. 같은 칸을 재사용하면 DB 충돌이 발생하므로 AI 담당과 사용 이력을 관리해야 한다.
모바일은 기존 공개 `GET /api/checks/{checkId}` 계약을 유지한다.

## 설정 담당

| 변수 | 용도 / 필요 시점 | 담당 |
| --- | --- | --- |
| MLOPS_TRAINING_TOKEN | 등록·근거 업로드·학습 작업 API 사용 시 필요. backend Compose 전달 | 백엔드/인프라 + 학습 담당 |
| WORKER_TOKEN / WORKER_ENABLED | 공유 키와 작업 활성화. 현재 비활성 유지 | 백엔드/인프라 + AI 담당 |
| BACKEND_URL | 워커·학습 CLI가 접근하는 내부 주소. 실제 실행 위치 기준 설정 | 인프라 + AI 담당 |
| WORKER_ENGINE | 실제 연동 시 onnx. fake는 실제 모델 검증을 대신하지 않음 | AI 담당 |
| WORKER_M1_DIR / WORKER_M2_DIR / WORKER_INDEX_DIR | 실제 모델·근거 색인 폴더. 파일 배치·해시 확인 필요 | AI 담당 |
| WORKER_DATA_DIR | 운영 artifact_path의 기준 폴더. 기본 저장소 data/ | AI 담당/인프라 |
| WORKER_VERSION_CHECK | 운영 버전 확인 주기. 기본 15초 | AI 담당 |
| WORKER_M1_ALERT_THRESHOLD | 화면 119 기준값 override. 최신 예시 0.40, 비우면 meta 평가 기준값 | M1 담당과 합의 |
| WORKER_HEARTBEAT / WORKER_ID / WORKER_LOG_DIR | 상태 주기(기본 15초), 식별자, 선택 로그 경로 | AI 담당/인프라 |
| WORKER_ORT_THREADS | 선택 CPU 추론 스레드 제한 | AI 담당/인프라 |
| OPENAI_API_KEY / OPENAI_MODEL | 실제 상담 답변 생성 시 필요. 이번 검증은 미설정 유지 | 백엔드 담당 |

워커 설정은 Python 프로세스에서 읽는다. backend 컨테이너에 모델 폴더나 이 변수들을 전달할 필요는 없다.
현재 로컬 `data/` 아래 실제 모델·색인 파일은 없으며 WORKER_TOKEN과 MLOPS_TRAINING_TOKEN도 미설정이다.
개발 DB의 MODEL_VERSION과 색인 연결 문서·근거 문단도 모두 0건이다. 다른 팀원의 외부 저장소 준비 상태는 확인하지 않았다.
공용 .env.example은 OPENAI_MODEL, WORKER_ENABLED 등 기존 백엔드 설정 일부가 생략되어 있으므로
backend/infra 문서의 기존 변수도 함께 확인해야 한다. 실제 키/경로를 임의로 채우지 않는다.

## AI 담당 협의 사항

- 질문 없는 PASTE는 접수하되 `QUESTIONLESS_WORKER_UNSUPPORTED`로 끝낸다. 현재 워커가 빈 질문으로
  M1을 돌리고 질문만으로 scope를 판단하므로 지원된다고 간주할 수 없다. 기존 동작을 유지한다.
- 후속 PR #54와 백엔드 호환 수정으로 ANSWER의 선택 emergency/M1 ID를 지원한다.
  워커 `WORKER_ANSWER_M1=1`일 때만 전송되며, 저장된 TRIAGE가 있으면 해당 값을 유지한다.
  상세 동시 처리·응급 규칙 제한은 [최종 연동 기록](ai-final-compatibility.md)을 참고한다.
  combined_flag를 M1 확률이나 alert로 변환하지 않는다.
- 내부 협의서 4-3의 `/internal/worker-heartbeats`와 실제 `/internal/mlops/heartbeat`가 다르다.
  SSE 문서와 실제 모바일 폴링도 다르다. 기존 공개 API와 실제 client.py 경로를 기준으로 한다.
- M1은 보정된 softmax(logits / temperature + bias)를 반환한다. 최신 WORKER_M1_ALERT_THRESHOLD
  override도 결과 threshold와 함께 전송한다. 백엔드는 기존 0.19 등 수치를 하드코딩하지 않는다.
- ONNX 엔진은 M2 폴더 미설정 시 금지어/기준선으로 돌아가며, 금지어도 없으면 SAFE 확률을 낸다.
  실제 시연 전 M1·M2·IDX 파일과 등록된 양수 운영 버전, 해시, ONNX 추론을 AI 담당과 확인해야 한다.
- 재로드 보고는 워커별 성공·실패를 받으나 실패 시 전역 운영 상태를 되돌린다. 여러 워커 운영 시의
  합의·실패 재시도 정책은 미확정이다(현재 워커는 실패한 같은 버전의 재로드를 반복하지 않음).
- VersionWatcher는 같은 폴더이면 엔진을 다시 읽지 않고 버전 ID만 갱신한다. 버전마다 다른 artifact_path를
  사용해야 하며, 같은 경로의 파일을 덮어쓰는 운영은 AI 담당과 먼저 해결해야 한다.

## 검증 명령

```bash
DOCKER_BUILDKIT=0 docker build --target build --memory=768m --memory-swap=768m \
  --cpu-period=100000 --cpu-quota=100000 --tag guardrail-backend:worker-build backend
python3 -B backend/tests/mlops_integration.py
python3 -B backend/tests/paste_integration.py
python3 -B backend/tests/worker_integration.py
```

각 스크립트는 고유한 검증 DB·계정·컨테이너만 사용하고 종료 시 정리한다. 개발 DB 체크섬을 전후 비교한다.
MLOps 검증도 모의 모델·비의료 근거를 검증 DB에만 등록한다. 실제 파일 로드/재학습/외부 API 호출은 하지 않는다.
기존 인증·상담 회귀 검증은 paste_integration.py가 동일 격리 환경으로 연결하여 실행한다.

## 이번 검증 결과

- JUnit 55개, 인증 HTTP 검증 70개, 상담 68개, 붙여넣기 40개, 워커 49개, MLOps 핵심 검증 24개 통과.
- 모바일 TypeScript 검사와 기존 테스트 92개 통과(모바일 코드 수정 없음).
- DB 24/249/40 유지, schema.sql과 실제 DB의 모든 테이블 정의 일치, 개발 DB 체크섬 보존.
- 새 런타임 이미지로 backend만 재생성, backend/DB healthy, Actuator 및 DB 컴포넌트 UP.
  DB 컨테이너 식별자·생성 시각 유지. 포트는 기존 127.0.0.1 바인딩을 유지한다.
- WORKER_ENABLED=false, OpenAI 키 미설정 유지. 새 학습 키 환경변수는 전달되지만 값은 미설정이다.
- 동시 부하 중 모의 HTTP 타임아웃 테스트에서 서버 요청 횟수가 0회로 관찰되어 빌드가 한 번 실패했다.
  다른 검증 종료 후 단독 재빌드에서 55개 모두 통과했다. 운영 코드나 테스트 조건을 완화하지 않았다.
- 실제 추론·OpenAI 호출·iPhone 실기기 검증은 수행하지 않았다.

동일한 배포 확인을 다시 수행할 때(루트에서):

```bash
WORKER_ENABLED=false docker compose --env-file "$PWD/.env" -f "$PWD/infra/docker-compose.yml" \
  up -d --no-deps --no-build --force-recreate backend
curl --fail --silent http://127.0.0.1:38080/actuator/health
```

위 명령은 이미지를 빌드하지 않는다. 코드 변경 후에는 기존 backend/Dockerfile로 새 런타임 이미지를 먼저 빌드한다.
