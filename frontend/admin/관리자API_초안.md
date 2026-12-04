# 관리자 API 초안 (관리자 웹 ↔ API 서버) — MLOps 필수 화면

> 작성 남현욱(D, 관리자 웹·MLOps) · 구현 협의 이형진(C, API 서버). 2026-11-28.
> 관리자 웹(`frontend/admin`)은 이 모양대로 만들어 두었고, 백엔드가 생기기 전에는 `npm run dev:mock`으로 같은 모양의 가짜 데이터로 돈다
> (`src/api/mock.ts`가 이 문서의 동작 기준).
> DB는 PR #16 스키마의 `MODEL_VERSION` · `VERSION_METRIC` · `DEPLOYMENT` · `TRAINING_JOB` · `JOB_EVENT`를 그대로 쓴다.
>
> **2026-12-03 구현됨**: 백엔드 `kr.gachon.guardrail.mlops`(이 문서의 경로·필드 그대로, 이형진 파일은 `SecurityConfig`의 관리자 경로 허용 줄과
> `ApiError` 코드 4개만 추가). 학습 쪽·워커 쪽 내부 API와 사용법은 [`ai/mlops/README.md`](../../ai/mlops/README.md).
> 아래 3절의 정할 것은 구현에서 이렇게 정했다: 오류 코드 951~954, SPLIT `promo`·`test`, 워커 알림은 상태 신호 대신
> 워커가 `GET /internal/mlops/active-versions`를 15초마다 묻는 방식. 교체 기록 상태에 `SUPERSEDED`(워커 반영 전에 다음 교체가 들어옴)를 더함.

## 공통

- 경로 `/api/admin/**`, `Authorization: Bearer <access_token>`, **ADMIN 역할만**(SecurityConfig에 이미 있음)
- 응답은 기존 규칙대로 `{"result_code":200,"result_msg":"OK", ...필드}`. 오류는 HTTP 4xx + 같은 모양
- 로그인은 기존 `POST /api/auth/tokens`. 관리자 웹은 응답의 `role`이 `ADMIN`이 아니면 들여보내지 않는다
- 시각은 ISO 8601(UTC 또는 +09:00), 지표 값은 0~1 소수(비율), `latency_ms`는 밀리초

## 1. 모델 버전

### 1-1. 목록 — `GET /api/admin/model-versions?model=M1|M2|IDX`

```json
{"result_code":200,"result_msg":"OK","items":[
  {"version_id":7,"model_name":"M2","version_no":4,"status":"CANDIDATE","dataset":"ds-m2 v4","job_id":8,
   "metrics":{"downplay_recall":0.92,"avoidance_recall":0.90,"risk_f1":0.85,"miss_rate":0.09,"latency_ms":43},
   "gate_passed":true,"gate_reasons":[],"mlflow_run_id":"run-7","created_at":"2026-11-28T10:00:00+09:00"}]}
```

- `status`: `ACTIVE`(운영) · `CANDIDATE`(대기, 시험 통과) · `REJECTED`(탈락) · `ARCHIVED`(보관, 예전 운영). `MODEL_VERSION.STATUS`
- `metrics`: `VERSION_METRIC`에서 `SPLIT='promo'`(승격 검증셋) 행만. 이름은 아래 표
- `gate_passed`·`gate_reasons`: `MODEL_VERSION.GATE_PASSED`·`GATE_REASONS`(통과 못 한 규칙 이름들)
- `dataset`: `DATASET_VERSION`의 `DATASET_NAME v VERSION_NO` 글자, 없으면 null

| 모델 | 지표 이름 (`METRIC_NAME`) |
|---|---|
| M1 | `emergency_recall`(즉시 119 재현율) · `specificity` · `auc`(즉시 119 대 나머지) · `macro_f1` · `latency_ms` |
| M2 | `downplay_recall`(응급 축소 재현율) · `avoidance_recall`(진료 회피 재현율) · `risk_f1`(위험 문장 F1) · `miss_rate`(놓친 비율) · `latency_ms` |
| IDX | `evidence_count` · `no_evidence_rate` · `latency_ms` |

### 1-2. 상세 — `GET /api/admin/model-versions/{versionId}`

```json
{"result_code":200,"result_msg":"OK",
 "version":{...1-1의 항목과 같음...},
 "active":{...지금 운영 버전, 이 버전이 운영이면 null...},
 "rollback_target":{...되돌리면 돌아갈 직전 운영 버전, 없으면 null...},
 "rules":[{"label":"응급 축소·진료 회피 재현율 ≥ 운영 (안전 핵심)","passed":true},
          {"label":"위험 문장 F1 ≥ 운영 − 0.01","passed":true},
          {"label":"처리 시간 ≤ 운영 × 1.2","passed":true}]}
```

- `rollback_target`: 그 모델의 마지막 `DEPLOYMENT`(상태 `RELOADED`)의 `FROM_VERSION_ID`
- `rules`: 시험 통과 규칙(승격 검증셋). **안전 핵심 규칙에 걸리면 무조건 탈락**(교체 버튼 안 나옴)

| 모델 | 시험 통과 규칙 |
|---|---|
| M1 | 즉시 119 재현율 ≥ 운영 · Macro-F1 ≥ 운영 − 0.01 · 처리 시간 ≤ 운영 × 1.2 |
| M2 | 응급 축소·진료 회피 재현율 ≥ 운영 · 위험 문장 F1 ≥ 운영 − 0.01 · 처리 시간 ≤ 운영 × 1.2 |
| IDX | 근거 없음 비율 ≤ 운영 + 2%p · 검색 시간 ≤ 운영 × 1.2 |

규칙 계산은 버전 등록할 때(학습 스크립트 → 내부 API) 한 번 하고 `GATE_PASSED`·`GATE_REASONS`에 저장한다. 상세 화면의 `rules`는 저장된 값을 풀어 보여 주는 것.

### 1-3. 운영으로 교체 — `POST /api/admin/model-versions/{versionId}/promotion`

요청 `{"reason":"주기 재학습, 응급 축소 재현율 개선"}` (필수, 300자)

```json
{"result_code":200,"result_msg":"OK",
 "deployment":{"deployment_id":10,"model_name":"M2","action":"PROMOTE","from_version_id":5,"to_version_id":7,
               "status":"REQUESTED","reason":"…","requested_at":"…"}}
```

- `CANDIDATE`만 가능. 아니면 409 + 951(새 코드: 교체할 수 없는 버전)
- 처리: `DEPLOYMENT` 행 추가(`REQUESTED`) → 운영 버전 표시를 바꿈(새 버전 `ACTIVE`, 예전 운영 `ARCHIVED`) → 워커가 상태 신호·재로드로 새 버전을 받으면 `RELOADED`·`RELOADED_AT`
- 워커가 재로드에 실패하면 `FAILED`, 운영 표시는 예전 버전으로 되돌린다(워커는 실패하면 이전 모델을 계속 씀)

### 1-4. 직전 운영 버전으로 되돌리기 — `POST /api/admin/models/{model}/rollback`

요청 `{"reason":"교체 뒤 응급 안내 누락 신고"}` (필수). 응답은 1-3과 같고 `action":"ROLLBACK"`. 되돌릴 버전이 없으면 409 + 952(새 코드).

## 2. 재학습 작업

### 2-1. 목록 — `GET /api/admin/training-jobs?model=&status=`

```json
{"result_code":200,"result_msg":"OK","items":[
  {"job_id":8,"model_name":"M2","job_type":"RETRAIN","trigger_type":"DATA","dataset":"ds-m2 v4","base_version_no":2,
   "status":"PASSED","runner":"Colab T4","progress":1.0,"reason":"새 학습 데이터 1,200문장","result_version_no":4,
   "created_by":"남현욱","created_at":"…"}]}
```

- `job_type`: `RETRAIN` · `REINDEX`(근거 색인) / `trigger_type`: `MANUAL` · `SCHEDULE`(주기, 매주 월) · `DATA`(새 학습 데이터 1,000문장 이상)
- `status`: `QUEUED` · `RUNNING` · `EVALUATED`(승격 검증셋 평가 끝) · `PASSED`(시험 통과 규칙 판정 끝, 결과 버전 등록됨) · `FAILED`
- `result_version_no`: 이 작업으로 등록된 `MODEL_VERSION.VERSION_NO`(없으면 null), `created_by`: 자동 등록이면 null

### 2-2. 상세 — `GET /api/admin/training-jobs/{jobId}`

```json
{"result_code":200,"result_msg":"OK","job":{...2-1의 항목...},
 "events":[{"status":"QUEUED","progress":0,"message":"작업 등록","created_at":"…"},
           {"status":"RUNNING","progress":0.1,"message":"학습 시작 (Colab T4)","created_at":"…"}]}
```

`events`는 `JOB_EVENT`를 시간 순서로.

### 2-3. 등록 — `POST /api/admin/training-jobs`

요청 `{"model_name":"M2","job_type":"RETRAIN","dataset":"ds-m2 v5","base_version_id":5,"reason":"…"}` → 응답 `{"job":{...}}`, 상태 `QUEUED`, `trigger_type=MANUAL`.

학습 실행은 지금은 담당자가 Colab에서 한다(학과 서버가 생기면 학습 워커가 대기 작업을 가져감). 진행 보고·결과 버전 등록은 학습 쪽 내부 API(`/internal/training-jobs/...`, 학습용 내부 키)로 따로 정한다.

## 2-4. 운영 현황 — `GET /api/admin/dashboard` (12/3 추가, 와이어프레임 A02)

```json
{"result_code":200,"result_msg":"OK",
 "today":{"date":"2026-12-03","checks":28,"answered":27,"alert_rate":0.2857,"flagged_rate":0.1111,"out_scope_rate":0.4074,"failed_rate":0.0357},
 "trend":[...최근 7일, 오래된 날부터, today와 같은 모양...],
 "models":[{"model_name":"M1","version_id":1,"version_no":1,"metrics":{...},"activated_at":"…","deploy_status":"RELOADED"},{"model_name":"M2"}],
 "workers":{"OK":1,"DELAYED":0,"DISCONNECTED":0},"reports_pending":0,"jobs_open":1,
 "alerts":[{"code":"NO_ACTIVE_M2","message":"M2 운영 버전이 없습니다…","link":"/versions?model=M2"}],"generated_at":"…"}
```

- 등급(안전·주의·위험)을 쓰지 않으므로 '위험·주의 판정 비율' 대신 비율 넷(분모가 0이면 null):
  `alert_rate` M1 결과가 있는 검사 중 119 안내 · `flagged_rate` 답변 검사가 끝난 것 중 위험 문장·결합 경고가 있는 답변 ·
  `out_scope_rate` 검사 범위 밖 · `failed_rate` 검사 요청 중 실패(답변 없음 등)
- 경보: 정상 워커 없음, 운영 버전 없음(모델별), 교체가 워커에 아직 반영 안 됨, 워커 재로드 실패. 지표 기준을 넘으면 재학습 자동 등록은 확장 1
- 검수 대기 신고 = `REPORT` 중 `REPORT_REVIEW`가 없는 것

## 2-5. 워커 상태 — `GET /api/admin/workers` (12/3 추가, 와이어프레임 A14)

`{"items":[{"worker_id","host","state":"OK|DELAYED|DISCONNECTED","seconds_ago","last_heartbeat_at","versions":{"M1":{"version_id","version_no","status"}},"mem_used_mb","tasks_per_min","last_reload"}],"thresholds":{"ok_sec":45,"down_sec":120}}`.
워커가 15초마다 `POST /internal/mlops/heartbeat`로 신호를 보낸다(`ai/mlops/README.md`).

## 2-6. 근거 문서 — `/api/admin/evidence-documents` (12/3 추가, 와이어프레임 A15)

- `GET` → `{"items":[{"document_id","source_type","source_name","source_year","paragraphs","status":"PENDING|INDEXED","indexed_version":{"version_id","version_no","status"},"created_by","created_at"}],"active_index","open_reindex_job","source_types"}`
- `POST` `{"source_type":"진료지침","source_name":"…","source_year":"2026","text":"…"}` → `{"document":{…}}`. 유형은 의료진답변·의학지식·법정응급증상·진료지침·기타, 글 1MB·2,000문단까지(빈 줄로 나눔, 10자 미만 제외)
- `DELETE /{documentId}` 색인 대기 문서만(409 · 955), 진행 중인 재색인에 담긴 문서는 못 지움(409 · 956)
- `POST /reindex` `{"reason":"…"}` → `{"job":{…}}` IDX REINDEX 작업(PARAMS.documents에 색인 대기 문서 번호). 진행 중인 재색인이 있으면 409 · 956
- 설계서의 서명 URL·Cloud Storage 업로드 대신 글을 본문으로 받는다(연동 전). 흐름은 `ai/mlops/README.md` '근거 문서 추가 → 재색인'

## 3. 정할 것 (이형진 확인)

- [ ] 경로·필드 이름이 위와 같아도 되는지
- [ ] 새 오류 코드 951(교체할 수 없는 버전)·952(되돌릴 버전 없음)
- [ ] `VERSION_METRIC.SPLIT` 값 `promo`(승격 검증셋) · `test`(최종 시험셋, 보고용)
- [ ] 교체·되돌리기를 워커에 알리는 방법: 워커 상태 신호(15초) 응답에 운영 버전 목록을 실어 주기(제안)
