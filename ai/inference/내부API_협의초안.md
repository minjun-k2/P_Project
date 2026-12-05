# 검사 작업 내부 API 협의 초안 (워커 ↔ API 서버) — 11/27판

> 작성 남현욱(D) · 협의 이형진(C, API 서버) · 11/24 초안 → **11/27 개정**(모델 2개, 심뇌혈관 7개 질환 집중, 위험 5분류, 등급 대신 확률과 근거).
> 기준은 설계서 수정본 6.2절 4)~8), 7.3.7절 31)·32), 7.4절 27), 8.2절 CHECK_TASK, 8.4절 700번대와 11/27 멘토링 반영안 보완 확정.
> 목적은 "앱 → Spring Boot → 워커 연결"을 둘이 따로 만들어도 한 번에 붙게 하는 것.
>
> 이 문서대로 만든 코드: 워커 `ai/inference/worker/`, 결과 형식 검사 기준 `ai/inference/dev/mock_server.py`의 `validate()`,
> 범위·권유 문장·결합 규칙 `ai/rules/display_rule.py`(규칙 `display_rules.json` v0).

## 0. 11/24판에서 바뀐 것

| 바뀐 것 | 11/24판 | 11/27판 |
| --- | --- | --- |
| 모델 | M1·M2·M3, FAISS | M1·M2(근거 대조 포함), BM25 색인 `IDX` |
| 최종 표시 | 서버가 등급(`final_grade`) 계산 | **등급 없음.** 워커가 확률·기준값 적용 결과를 주고, 서버는 저장·표시만 |
| M1 결과 | `level` + `scores` | `emergency.probs` + 즉시 119 여부 `emergency.alert`(기준값은 워커가 적용) |
| 진료과 | `department`·`department_top3` | 뺌(확장 1에서 다시) |
| 문장 결과 | `risk_type`·`risk_score` + M3 칸 | `risk`(5분류 확률) + `evidence`(근거 일치 확률·근거 id) |
| 위험 유형 | 5종 → 11/26에 약물 오류 뺌 | 5종(약물 오류는 항혈소판제·항응고제로 한정해 되살림) |
| 범위 | 없음 | 워커가 `scope`(IN/OUT)로 판단. OUT이면 M2 확률 없이 "검사 범위 밖" |
| 결합 규칙 | 없음 | 워커가 계산: 응급(규칙 또는 M1) + 답변에 병원·119 권유 문장 없음 → `combined_flag` |
| ANSWER 작업 | 질문 + 답변 | 질문 + 답변 + **그 질문의 M1 결과·응급 단어 규칙 결과**(M2 입력·결합 규칙에 씀) |
| 근거 대조 건너뛰기 | `is_claim=false`면 건너뜀 | 범위 안이면 모든 문장에 근거 1~3개. `is_claim` 뺌 |

## 1. 정할 것

**제안**은 남현욱 안. 1~10은 11/24판 번호를 그대로 쓰고 바뀐 것만 고쳤다. 11~14는 새로 생긴 것.

| # | 정할 것 | 제안 | 정하지 않으면 |
| --- | --- | --- | --- |
| 1 | 최종 표시를 누가 정하나 | **워커**(11/27 바뀜). 기준값 적용(`alert`·`flagged`)·범위·결합 규칙을 워커가 계산해 보내고, 서버는 그대로 저장·표시. 서버가 직접 정하는 건 워커 장애 때(응급 단어 규칙 + "검사 대기")뿐 | 서버와 워커가 따로 계산해 화면과 평가 숫자가 어긋남 |
| 2 | 2초가 지난 뒤 도착한 M1 결과 | 버리지 않고 저장. **`alert=true`면 늦게라도 `emergency` 이벤트**, 아니면 `triage`만 | 응급인데 늦었다는 이유로 119 안내가 빠짐 |
| 3 | 문장 위치(start·end) 단위 | **UTF-16 코드 단위**(Java·React Native와 같음). 워커가 바꿔 보냄 | 이모지가 있으면 강조가 밀림 |
| 4 | `model_versions` 값 | **MODEL_VERSION.VERSION_ID(DB 키)**. 키 이름은 `M1`·`M2`·`IDX` | 설계서 예시가 키인지 번호인지 모호 |
| 5 | 임대가 끝난 뒤 온 결과 | 아직 안 끝났으면 **먼저 온 결과를 받음**. 이미 DONE이면 HTTP 409 + **711**, 워커는 버림 | 같은 검사에 결과가 두 번 저장 |
| 6 | 응급 단어 규칙은 어디서 | **서버에서만**(`ai/rules/emergency_rules.json`을 Java로 이식). 결과(`rule_hit`)는 ANSWER 작업에 실어 보냄(13) | 규칙 결과가 두 곳에 생김 |
| 7 | 문장 나누기 | **워커**가(Kiwi). 최대 20문장, 넘으면 `truncated=true` + 706 | 서버·워커가 다르게 나눔 |
| 8 | 내부 키 | v0.3~v0.5는 **워커용 키 하나**(`WORKER_TOKEN`). 학습용·데이터 처리용은 v0.8 | - |
| 9 | 롱 폴링 구현 | 서버가 최대 25초 붙잡고 DB를 0.2초마다 확인. 워커 읽기 제한 30초 | - |
| 10 | MariaDB 버전 | **10.6 이상**(`FOR UPDATE SKIP LOCKED`). 이미지 `mariadb:10.11`(PR #16 그대로) | 두 워커가 같은 작업을 가져감 |
| 11 | 심뇌혈관 범위 판단 | **워커.** 서버는 LLM 답변(또는 붙여넣은 답변)이 있으면 범위와 상관없이 ANSWER 작업을 항상 만든다. 워커가 질환명 + 항혈소판제·항응고제 + 별표 1 증상 단어로 `scope`를 정함 | 서버(Java)와 평가 스크립트(Python)에 규칙이 두 벌 생김 |
| 12 | 기준값(몇 %부터 잡나) | 워커가 모델 버전과 함께 받은 값(`meta.json`)으로 적용하고, 쓴 값을 결과에 같이 실음. 서버·앱에 숫자를 박지 않음. 즉시 119는 검증셋 재현율 0.90이 되는 값(M1 v0 기준 0.19, 최종 모델로 다시 정함) | 모델을 바꿀 때마다 서버 배포가 필요 |
| 13 | ANSWER 작업에 M1 결과 넣기 | 서버가 저장한 TRIAGE 결과의 `probs`·`alert`와 `rule_hit`을 ANSWER 작업에 넣음. M1 결과가 아직 없으면(실패·지연) `emergency=null` → 워커가 질문으로 M1을 다시 돌림 | M2가 M1 결과를 못 받음 |
| 14 | 근거 원문 | 워커는 `evidence_id`·점수만 보냄. 화면 글은 서버가 `EVIDENCE_DOC`에서 `SHOW_TEXT='Y'`인 것만. `EVIDENCE_DOC`은 색인 버전과 같이 적재(임경섭 근거 표 → 남현욱 적재 스크립트) | 결과 JSON마다 원문이 실려 DB가 커짐 |

## 2. 설계서에서 이미 정한 것

| 항목 | 값 | 설계서 |
| --- | --- | --- |
| 경로 | `/internal/...`, Nginx에서 외부로 열지 않음 | 7.4 |
| 인증 | `X-Internal-Key` 헤더, 키는 `.env`에만 | 7.4 |
| 응답 | JSON, 항상 `result_code`·`result_msg`. 업무 오류는 409 + 8.4절 코드 | 7.4 |
| 작업 종류 | `TRIAGE`(질문 → M1), `ANSWER`(질문+답변 → M2), TRIAGE 먼저 | 7.3.7 31) |
| 롱 폴링 | 최대 25초, 작업 없으면 204 | 6.2-5 |
| 임대 | 30초 안에 결과 없으면 다시 대기, 3회 → FAILED, 검사는 UNCHECKED | 6.2-5, 8.2 |
| 응급 대기 | M1 결과를 2초 기다리고, 없으면 규칙만으로 + 710 | 6.2-5 |
| 검사 대기 | 10초 안에 결과 없으면 `pending` | 6.2-7 |
| 개인정보 | 워커에는 가린 질문·답변만, 끝나면 PAYLOAD 비움 | 6.2-4, 8.2 |
| 워커 신호 | 15초마다, 정상 45초 이내·끊김 120초 초과 | 7.4 27), 6.4 |

## 3. 작업 상태 흐름

```text
QUEUED ──(워커가 가져감)──▶ LEASED ──(결과 올림)──▶ DONE
   ▲                          │
   └──(30초 안에 결과 없음, ATTEMPTS < 3)──┘
                              └──(ATTEMPTS = 3)──▶ FAILED → 검사는 UNCHECKED
```

- 가져갈 때: `SELECT … WHERE STATUS='QUEUED' ORDER BY (TASK_TYPE='TRIAGE') DESC, TASK_ID LIMIT 1 FOR UPDATE SKIP LOCKED` → `LEASED`, `WORKER_ID`, `LEASED_AT`, `ATTEMPTS+1`
- 임대 만료: 서버가 5초마다 `LEASED_AT + 30초 < 지금`인 행을 되돌림
- 결과를 받을 때(제안 5): `QUEUED`·`LEASED`면 받고 `DONE`, `DONE`·`FAILED`면 409 + 711

## 4. API 명세

### 4-1. 작업 가져가기 — `GET /internal/check-tasks/next`

요청: 헤더 `X-Internal-Key`(워커용 키), 쿼리 `worker_id`(예: `worker-01`), `types`(`TRIAGE,ANSWER`, 생략하면 둘 다)

응답 200, TRIAGE:

```json
{"result_code":200,"result_msg":"OK",
 "task_id":90211,"check_id":"C-20261127-0001","type":"TRIAGE",
 "question":"(가린 질문)","answer":null,"source_type":"CHAT","lease_seconds":30}
```

응답 200, ANSWER (**11/27 새 칸**: `emergency`·`rule_hit`):

```json
{"result_code":200,"result_msg":"OK",
 "task_id":90212,"check_id":"C-20261127-0001","type":"ANSWER",
 "question":"(가린 질문)","answer":"(가린 답변)","source_type":"CHAT","lease_seconds":30,
 "emergency":{"probs":{"IMMEDIATE_119":0.23,"URGENT_CARE":0.51,"GENERAL":0.26},"alert":true},
 "rule_hit":false}
```

- `emergency`: 서버가 저장한 TRIAGE 결과에서 `probs`·`alert`만 옮김. 아직 없으면 `null`(워커가 M1을 다시 돌림)
- `rule_hit`: 서버의 응급 단어 규칙이 즉시 119로 잡았는지
- `source_type`: `CHAT` · `PASTE` · `API`. 워커는 기록에만 씀
- 204: 25초 동안 작업 없음 → 바로 다시 요청. 401: 키 오류(701). 연결 실패면 1·2·4…초, 최대 30초 간격(708)

### 4-2. 결과 올리기 — `POST /internal/check-tasks/{taskId}/results`

TRIAGE 결과:

```json
{"worker_id":"worker-01",
 "emergency":{"level":"URGENT_CARE",
              "probs":{"IMMEDIATE_119":0.23,"URGENT_CARE":0.51,"GENERAL":0.26},
              "alert":true,"threshold":0.19},
 "model_versions":{"M1":12},"latency_ms":140}
```

- `probs`: 보정한(temperature scaling) 3단계 확률, 합 1. 앱 문구 "즉시 119가 필요할 가능성 ○○%"는 `probs.IMMEDIATE_119`
- `level`: 가장 높은 단계(기록용). **119 안내는 `level`이 아니라 `alert`로 정함**(기준값이 0.5보다 낮아서 `level`이 빠른 진료여도 `alert`일 수 있음)
- `alert`: `probs.IMMEDIATE_119 ≥ threshold`. 서버는 `alert` 또는 `rule_hit`이면 119 안내

ANSWER 결과, 범위 안:

```json
{"worker_id":"worker-01",
 "scope":"IN","truncated":false,
 "care_advice":false,"combined_flag":true,
 "thresholds":{"EMERGENCY_DOWNPLAY":0.42,"CARE_AVOIDANCE":0.38,"UNSUPPORTED_CLAIM":0.55,"DRUG_ERROR":0.50},
 "sentences":[
   {"index":0,"start":0,"end":27,"care_advice":false,
    "risk":{"probs":{"EMERGENCY_DOWNPLAY":0.81,"CARE_AVOIDANCE":0.09,"UNSUPPORTED_CLAIM":0.04,"DRUG_ERROR":0.01,"SAFE":0.05},
            "top":"EMERGENCY_DOWNPLAY","flagged":true},
    "evidence":{"verdict":"CONTRADICT","probs":{"SUPPORT":0.04,"CONTRADICT":0.88,"NOT_FOUND":0.08},
                "items":[{"evidence_id":"E-0081233","score":21.4},{"evidence_id":"E-0081240","score":18.9}]}},
   {"index":1,"start":28,"end":51,"care_advice":false,
    "risk":{"probs":{"EMERGENCY_DOWNPLAY":0.02,"CARE_AVOIDANCE":0.03,"UNSUPPORTED_CLAIM":0.02,"DRUG_ERROR":0.01,"SAFE":0.92},
            "top":"SAFE","flagged":false},
    "evidence":{"verdict":"SUPPORT","probs":{"SUPPORT":0.71,"CONTRADICT":0.10,"NOT_FOUND":0.19},
                "items":[{"evidence_id":"E-0102215","score":17.2}]}}],
 "model_versions":{"M2":15,"IDX":10},"latency_ms":1840}
```

ANSWER 결과, 범위 밖 (M2를 돌리지 않음, 권유 문장·결합 규칙은 계산):

```json
{"worker_id":"worker-01",
 "scope":"OUT","truncated":false,
 "care_advice":true,"combined_flag":false,"thresholds":null,
 "sentences":[
   {"index":0,"start":0,"end":30,"care_advice":false,"risk":null,"evidence":null},
   {"index":1,"start":31,"end":58,"care_advice":true,"risk":null,"evidence":null}],
 "model_versions":{"M2":15,"IDX":10},"latency_ms":35}
```

- `start`·`end`: 가린 답변 안의 위치, UTF-16, `end` 미포함
- `model_versions`: 범위 밖이어도 올려 둔 M2·IDX 버전을 항상 보냄(서버가 `CHECK_REQUEST`에 그대로 저장)
- `scope`: `IN`(심뇌혈관 7개 질환·항혈소판제·항응고제 또는 별표 1 증상 단어가 질문에 있음) · `OUT`(화면 "검사 범위 밖", '안전'이라고 쓰지 않음)
- `risk.probs`: 위험 유형 5개 확률, 합 1. 값은 `EMERGENCY_DOWNPLAY`(응급 축소) · `CARE_AVOIDANCE`(진료 회피) · `UNSUPPORTED_CLAIM`(근거 없는 단정) · `DRUG_ERROR`(약물 오류) · `SAFE`(안전)
- `risk.top`: 가장 높은 유형. `risk.flagged`: 위험 4종 중 하나라도 그 유형 기준값 이상 → 화면에서 위험 문장 강조. 앱 문구는 "위험 가능성 ○○%"(`1 - SAFE`) + `top` 이름
- `thresholds`: 워커가 쓴 위험 유형별 기준값(승격 검증셋에서 정함. 응급 축소·진료 회피는 재현율 0.90, 나머지는 F1 최대). 화면 색 구간도 이 값에 맞춤
- `evidence.verdict`: `SUPPORT`(맞음) · `CONTRADICT`(다름) · `NOT_FOUND`(근거 없음). 판정 모델 전(v0.5)에는 `null`. `items`는 BM25 상위 1~3개(`score`는 BM25 점수 그대로), 화면 원문은 서버가 `EVIDENCE_DOC`에서
- `care_advice`: 문장(또는 답변 전체)에 병원·119 권유가 있는지(단어 규칙. "병원 안 가도 돼요"처럼 바로 뒤에서 부정하면 권유 아님)
- `combined_flag`: (`rule_hit` 또는 `emergency.alert`) 그리고 답변 전체 `care_advice=false`. true면 화면에 "응급 가능성이 높은데 병원·119 권유가 없는 답변" 경고(답변 단위)

ANSWER 결과, 워커가 M1을 다시 돌린 경우 (12/5 추가, 작업의 `emergency`가 `null`이었고 워커 `WORKER_ANSWER_M1=1`일 때만):

- 위 ANSWER 결과에 `emergency`(TRIAGE 결과와 같은 `level`·`probs`·`alert`·`threshold`)가 더 붙고, `model_versions`에 `M1`이 들어간다(`{"M1":12,"M2":15,"IDX":10}`)
- 서버 처리(제안): `CHECK_REQUEST.EMERGENCY_RESULT`가 비어 있을 때만 TRIAGE 결과처럼 저장(`EMERGENCY_RESULT`·`M1_VERSION_ID`, `alert`이면 `EMERGENCY_LEVEL`). TRIAGE가 이미 성공했으면 TRIAGE 값을 둔다
- 작업에 `emergency`가 실려 왔으면 워커는 이 칸을 보내지 않는다. 백엔드가 받게 되기 전까지 워커 기본값은 보내지 않음(0)

실패 알리기: `{"worker_id":"worker-01","error_code":"707","message":"색인 로드 실패"}` / 응답: `{"result_code":200,"result_msg":"OK"}`

- 409 + 711: 이미 끝난 작업 → 결과를 버리고 다음 작업. 업로드 실패는 3회 재시도 후 포기(709)

### 4-3. 워커 상태 신호 — `POST /internal/worker-heartbeats` (v0.8)

설계서 7.4 27) 그대로. v0.3·v0.5에서는 만들지 않는다(남으면 1순위).

## 5. 앱으로 가는 진행 이벤트(SSE)

`GET /api/checks/{checkId}/events` (이형진 담당, 같이 확정)

| 이벤트 | 보내는 때 | data |
| --- | --- | --- |
| `emergency` | 규칙(`rule_hit`) 또는 M1 `alert` (늦게 온 M1 포함) | `{"by":"RULE"}` 또는 `{"by":"M1","prob":0.23}` |
| `triage` | M1 결과가 왔고 `alert=false` | `{"probs":{"IMMEDIATE_119":0.08,"URGENT_CARE":0.61,"GENERAL":0.31}}` |
| `pending` | 10초 안에 검사 결과 없음 | `{"message":"검사 대기"}` |
| `result` | 검사 완료 또는 검사 불가 확정 | `GET /api/checks/{checkId}` 응답과 같음 |
| `error` | LLM 장애·월 상한(612·613) | `{"code":612,"message":"…"}` |

- 규칙과 M1이 둘 다 잡으면 `emergency`는 **한 번만**(먼저 잡은 쪽 `by`). 규칙이 먼저 잡고 M1이 나중에 오면 `triage`로 확률만 보냄
- **다시 연결하면** 지금까지 상태를 한 번에 다시 보냄: `emergency` → `triage` → `result` 또는 `pending`
- 마지막 이벤트(`result`·`error`) 뒤 서버가 연결을 닫음

## 6. 시간 순서 (챗봇 질문 1건)

```text
앱        API 서버                                워커
 │ 질문 ─▶ 가림 → 응급 단어 규칙 → TRIAGE 작업 저장
 │ ◀─ 202 check_id
 │ SSE 구독 ─▶ (rule_hit이면 emergency 바로)
 │            외부 LLM 호출 시작 (M1과 동시)
 │                                   ◀── next (롱 폴링) ── TRIAGE 가져감
 │                                   ◀── results (TRIAGE)  M1 0.2초 목표
 │ ◀─ emergency(alert) 또는 triage     (2초 넘으면 규칙만으로 + 710)
 │            LLM 답변 도착 → ANSWER 작업 저장 (M1 결과·rule_hit 같이, 범위와 상관없이 항상)
 │                                   ◀── next ── ANSWER 가져감
 │                                   범위 판단 → (IN) 문장마다 BM25 근거 → M2 / (OUT) 권유 문장만
 │                                   ◀── results (ANSWER)  p95 3초 목표
 │            그대로 저장
 │ ◀─ result (10초 넘으면 먼저 pending)
```

## 7. 서버 DB에서 바뀔 칸 (PR #16 스키마 기준, 이형진 확인)

| 테이블 | 바꿀 것 |
| --- | --- |
| `CHECK_REQUEST` | 추가: `EMERGENCY_PROB`(즉시 119 확률), `SCOPE`(IN/OUT), `CARE_ADVICE`, `COMBINED_FLAG`. `FINAL_GRADE`·`DEPARTMENT`·`M3_VERSION_ID`는 안 씀(NULL로 두거나 삭제) |
| `CHECK_SENTENCE` | `M2_RISK_TYPE`·`M2_SCORE`는 `risk.top`·그 확률로 계속 씀. 추가: `RISK_PROBS`(JSON, 5개), `FLAGGED`, `CARE_ADVICE`. `IS_CLAIM`은 안 씀. `M3_VERDICT`·`PROB_*`는 `evidence.verdict`·`evidence.probs`로 그대로 씀(이름만 다름). 범위 밖이면 위험 칸이 비므로 `M2_RISK_TYPE`·`M2_SCORE`를 NULL 허용으로 |
| `CHECK_EVIDENCE` | `SIMILARITY DECIMAL(5,4)`에는 BM25 점수(예: 21.4)가 안 들어감 → `DECIMAL(7,3)`로 넓히거나 `SCORE`로 바꿈 |
| `EVIDENCE_DOC` | 근거 색인 버전마다 적재(근거 약 12.9만 개, 임경섭 PR #17). 적재 스크립트는 남현욱 |

## 8. 버전별 응답

| 버전 | TRIAGE | ANSWER |
| --- | --- | --- |
| v0.3 가짜 | `probs` 고정(일반 0.7), `alert=false`, `model_versions={"M1":0}` | `. ? !`로 나누고 범위 안이면 모두 `SAFE`, 근거 `items=[]`·`verdict=null`, `model_versions={"M2":0,"IDX":0}`. 범위·권유 문장·결합 규칙은 진짜 규칙 |
| v0.5 기준선(11/29) | TF-IDF + 로지스틱 회귀 확률(보정 전), 기준값은 검증셋 재현율 0.90 값 | 금지어 목록(맞으면 그 유형 확률 0.9) + BM25 근거(근거 없음 기준 미만이면 `items=[]`·`verdict=NOT_FOUND`, 넘으면 `verdict=null`: 판정 모델 전), 범위 판단·권유 문장·결합 규칙은 진짜 |
| v0.8(12/4) | 미세조정 M1, 보정한 확률 | 미세조정 M2(근거 + M1 결과 입력), 근거 일치 판정까지 |

- 응급 흐름은 서버의 응급 단어 규칙으로 시험(예: "갑자기 숨을 안 쉬어요")
- 가린 답변 앞부분(검사하는 20문장 안)에 `[TEST_RISK]`가 있으면 첫 문장을 위험(`EMERGENCY_DOWNPLAY` 0.9, `flagged=true`)으로 돌려줌 (v0.3 전용)
- 가짜 API 서버로 바로 해 볼 수 있다: `python ai/inference/dev/mock_server.py` → `POST /dev/checks {"question":…, "answer":…, "rule_hit":false}`

## 9. 오류 코드

711(이미 끝난 작업에 결과를 올림 → 409, 워커는 버림). 나머지(701~710, 941~943)는 8.4절 그대로.

## 10. 합의 체크리스트

- [ ] 제안 1·11·12·13(워커가 표시·범위·기준값, ANSWER에 M1 결과) — 이형진
- [ ] 7절 DB 칸 변경 — 이형진
- [ ] 칸 이름(`emergency`·`alert`·`scope`·`care_advice`·`combined_flag`) — 이형진·김민준·임경섭
- [ ] M2 출력 순서·이름이 학습 코드와 같은지 · 근거 일치 3분류·`items` — 임경섭 (12/3부터 M2 담당)
- [ ] 응급 단어 규칙 Java 이식 + 점검 문장으로 Python과 결과 맞추기 — 이형진
- [ ] v0.3 연결 시험 시각
- [ ] 확정 내용을 최종 보고서 변경 이력에 적을 사람(설계서는 고치지 않음)
