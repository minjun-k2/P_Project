# ai/inference

추론 워커 (롱 폴링 · ONNX Runtime · BM25) - M1 응급도 → M2 위험 탐지(근거 대조 포함)

API 서버의 내부 API(`/internal/check-tasks/…`)에서 검사 작업을 **롱 폴링**으로 가져가 판정하고 결과를 올린다.
워커는 포트를 열지 않는다. Docker 없이 venv로 실행해서 GCP VM과 학과 서버에서 같은 코드로 돈다.

지금은 **v0.5 기준선**까지 있다. `fake`는 연결·형식 확인용, `baseline`은 M1 기준선 모델과 Kiwi 문장 나누기로 실제 판정을 한다.

| 단계 | 엔진 | 내용 |
|---|---|---|
| v0.3 (11/26) | `fake` | TRIAGE는 항상 일반 0.7(alert 없음), ANSWER는 범위 안이면 모든 문장 안전. 답변 앞부분에 `[TEST_RISK]`가 있으면 첫 문장을 응급 축소로. 범위·권유 문장·결합 규칙은 진짜 |
| v0.5 (11/29) | `baseline` | M1 TF-IDF 기준선(응급도 확률, 1건 1~4ms, 기준값은 `meta.json`의 `thresholds`), Kiwi 문장 나누기, M2 금지어 목록(파일이 있으면), BM25 근거(색인 폴더가 있으면, 임경섭 `ai/training/m2`) |
| v0.8 (12/4) | `onnx` | M1 미세조정 int8 ONNX(`ai/training/export_m1_onnx.py` 결과 폴더, 온도·기준값은 `meta.json`). M2는 아직 기준선과 같음(금지어·BM25), 미세조정 M2는 다음 작업 |

## 파일

| 파일 | 하는 일 |
|---|---|
| `worker/main.py` | 가져가기 → 판정 → 올리기 반복. 연결이 끊기면 1·2·4…초(최대 30초) 간격으로 다시 시도(708), 멈춤 신호에는 처리 중인 작업을 끝내고 멈춤 |
| `worker/client.py` | 내부 API 호출. 204 = 작업 없음, 401 = 키 오류(701), 409 + 711 = 이미 끝난 작업(결과 버림), 업로드 3회 실패(709) |
| `worker/engines/` | 판정 엔진. 확률만 만든다: `m1_probs()`·`m2_scores()`·`model_versions()`. `baseline.py`는 모델 폴더의 `meta.json` 해시(703)·scikit-learn 버전(704)을 확인하고 읽는다 |
| `worker/evidence.py` | BM25 근거 검색 연결. 임경섭 `EvidenceSearcher`를 그대로 불러 쓰고(학습·서비스 근거가 같게), 근거 없음 기준 이상만 남긴다 |
| `worker/display.py` | 결과 본문 만들기: 기준값 적용(`alert`·`flagged`), 범위(`scope`), 병원·119 권유 문장(`care_advice`), 결합 규칙(`combined_flag`). 규칙은 `ai/rules/display_rule.py` |
| `worker/sentences.py` | 답변 문장 나누기. 위치(start·end)는 **UTF-16 단위**(API 서버 Java·앱 React Native와 같은 기준) |
| `worker/logs.py` | 설계서 8.3절 형식 로그 `날짜.시각 [레벨] 코드 : 메시지 key=value`. **질문·답변 원문은 남기지 않는다** |
| `dev/mock_server.py` | 시험용 가짜 API 서버(표준 라이브러리만). 롱 폴링·TRIAGE 먼저·임대 30초·3회 실패·711·결과 형식 검사까지 흉내 낸다 |
| `tests/test_worker.py` | 시험 11개 (문장 위치, 가짜 엔진, 가짜 서버와 끝까지, 키 오류, 임대 만료, 서버 없음) |
| `tests/test_baseline.py` | 시험 7개 (작은 M1 모델을 그 자리에서 만들어 판정 형식·해시 703·버전 704·금지어 목록·Kiwi 위치 확인) |

## 실행

```bash
cd ai/inference
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 저장소 루트 .env (없으면 .env.example 복사)
#   BACKEND_URL=http://localhost:8080   WORKER_TOKEN=<워커용 내부 키>
python -m worker

# v0.5 기준선으로 (먼저 python ai/training/export_m1_baseline.py)
WORKER_ENGINE=baseline WORKER_M1_DIR=../../data/models/m1/20261125-01 python -m worker
```

학과 서버(ceprj3)에서 돌리는 방법은 [`deploy/ceprj3/README.md`](deploy/ceprj3/README.md)(가상환경 없이 서버 python3, 올리기·점검·실행 스크립트).

모델 폴더를 못 읽으면(파일 없음 702, 해시 다름 703, 버전 다름·읽기 실패 704) 워커는 작업을 가져가지 않고 멈춘다.
그동안 서버는 2초 뒤 응급 단어 규칙만으로 119 안내를 하고(710), 답변은 '검사 대기'로 둔다. 잘못된 엔진으로 '안전'을 내지 않기 위해서다.

| 환경 변수 | 기본값 | 설명 |
|---|---|---|
| `BACKEND_URL` | `http://localhost:8080` | API 서버 주소 |
| `WORKER_TOKEN` | (없음) | `X-Internal-Key` 헤더에 넣는 워커용 내부 키 |
| `WORKER_ID` | `worker-local` | 로그·작업 임대에 남는 워커 이름 |
| `WORKER_TYPES` | `TRIAGE,ANSWER` | 가져갈 작업 종류 |
| `WORKER_ENGINE` | `fake` | 판정 엔진 |
| `WORKER_M1_DIR` | (없음) | baseline: `ai/training/export_m1_baseline.py` 결과 폴더 / onnx: `ai/training/export_m1_onnx.py` 결과 폴더 (`data/models/m1/<날짜-순번>/`) |
| `WORKER_ORT_THREADS` | 0 (알아서) | onnx: onnxruntime CPU 스레드. GCP VM(vCPU 2)은 2 |
| `WORKER_M1_ALERT_THRESHOLD` | (비움 = meta.json 평가 기준값) | 화면 119 안내 기준값. **서비스는 0.40.** 평가 기준값 0.10(119 신고 민감도 0.90)을 그대로 쓰면 평소 건강 질문의 90%에 119가 뜬다(12/3 헬스케어 질문 5,132건: 0.30이면 7%, 0.40이면 0%). 서버는 이 `alert` 또는 응급 단어 규칙(`rule_hit`)이면 119 안내 |
| `WORKER_INDEX_DIR` | (비움 = 근거 없이) | BM25 근거 색인 폴더(`ai/training/m2/search_evidence.py build` 결과, `data/index/m2/evidence-<버전>/`). 근거 없음 기준 미만이면 `items=[]`·`verdict=NOT_FOUND` |
| `WORKER_M2_KEYWORDS` | (비움 = 모든 문장 안전) | baseline: M2 금지어 목록 JSON `{"version_id": 0, "rules": [{"id", "risk_type", "patterns": [정규식…]}]}` |
| `WORKER_M2_DIR` | (비움 = 금지어 목록) | onnx: M2 int8 ONNX 폴더(`ai/training/m2/export_m2_onnx.py` 결과). 입력은 학습과 같은 `M2InputBuilder`(질문 + 문장 + 근거 원문 + M1 결과) |
| `WORKER_DATA_DIR` | 저장소 `data/` | 서버 운영 버전의 `artifact_path`를 찾는 기준 폴더 (`ai/mlops/mlops_cli.py register`와 같은 기준) |
| `WORKER_VERSION_CHECK` | 15 | 운영 버전 확인 간격(초). 0이면 끄고 위 폴더만 쓴다 |
| `WORKER_HEARTBEAT` | 15 | 상태 신호 간격(초, `worker/status.py`). 관리자 웹 '워커 상태'에 정상(45초 이내)·지연·끊김(120초 넘음)으로 보임. 0이면 끔 |
| `WORKER_LOG_DIR` | (비움 = 화면만) | 운영 VM은 `/var/log/guardrail` (guardrail-worker.log 30일, guardrail-worker-error.log 90일) |

모델 폴더 경로는 실행 위치(`ai/inference`)에 없으면 저장소 루트 기준으로 찾는다(`data/models/m1/...`와 `../../data/models/m1/...` 둘 다 됨).

### 운영 버전·재로드 (v0.8, `worker/versions.py`)

관리자 웹에서 '운영으로 교체'·'되돌리기'를 누르면 서버 운영 버전이 바뀐다. 워커는
1. 시작할 때 `GET /internal/mlops/active-versions`로 운영 버전을 받아 그 폴더로 엔진을 만든다(서버가 안 되면 `.env` 폴더)
2. 작업 사이에 `WORKER_VERSION_CHECK`초마다 다시 묻고, 바뀐 모델이 있으면 `WORKER_DATA_DIR/<artifact_path>`를 찾아
   해시(폴더는 `meta.json`, 파일은 그 파일)를 확인한 뒤 새 엔진을 옆에서 만들어 본다
3. 되면 바꿔 끼우고, 안 되면(702 파일 없음 · 703 해시 다름 · 704 읽기 실패) **예전 모델을 계속 쓴다**. 한 번 실패한 버전은 다시 읽지 않는다
4. `POST /internal/mlops/reloads`로 결과를 알린다 → 서버 교체 기록 `RELOADED` / `FAILED`(실패면 운영 표시를 교체 전으로 되돌림)

결과의 `model_versions`에는 서버가 준 `version_id`를 넣는다(백엔드는 DB에 등록된 버전만 받고 0은 거절).
모델 파일을 워커 VM에 가져다 두는 일은 워커가 하지 않는다. 교체 전에 `gh release download`·`gsutil rsync`로 `data/` 아래에 받아 둔다.
등록·교체 흐름 전체는 [`ai/mlops/README.md`](../mlops/README.md).

### API 서버 없이 시험하기

```bash
# 창 1: 가짜 API 서버
python dev/mock_server.py --port 8080 --token dev-token

# 창 2: 워커
BACKEND_URL=http://localhost:8080 WORKER_TOKEN=dev-token python -m worker

# 창 3: 검사 요청 넣고 결과 보기 (지어낸 문장)
curl -X POST localhost:8080/dev/checks -H 'Content-Type: application/json' \
  -d '{"question":"어제부터 열이 나요","answer":"해열제를 드세요. 사흘 넘게 열이 나면 병원에 가세요."}'
curl localhost:8080/dev/checks/C-20261126-0001
```

시험: `python -m unittest discover -s tests -v`

## API 서버와 맞춘 약속

내부 API 협의 초안 11/27판([내부API_협의초안.md](내부API_협의초안.md))을 따른다. 요점만:

- 가져가기: `GET /internal/check-tasks/next?worker_id=&types=` → 200 작업 1건 / 204 없음. 서버는 최대 25초 붙잡고, 워커 읽기 제한은 30초
- 올리기: `POST /internal/check-tasks/{taskId}/results` → 200. 이미 끝난 작업이면 409 + `result_code` 711
- 워커는 응급 단어 규칙을 돌리지 않는다(서버에서만). 서버는 그 결과(`rule_hit`)와 M1 결과(`emergency`)를 ANSWER 작업에 실어 준다. `emergency`가 없으면 워커가 M1을 다시 돌린다. `WORKER_ANSWER_M1=1`이면 다시 돌린 M1 결과도 ANSWER 결과에 `emergency`(TRIAGE와 같은 모양)·`model_versions.M1`으로 올린다. TRIAGE가 실패·지연돼도 서버가 119 안내를 살릴 수 있게 하는 것이다. 백엔드가 이 칸을 받기 전까지는 0(기본, 올리지 않음)
- 등급은 없다. 기준값 적용·범위·권유 문장·결합 규칙은 워커가 계산하고, 서버는 그대로 저장·표시한다
- 범위 밖(`scope=OUT`)이면 M2를 돌리지 않고 문장의 `risk`·`evidence`를 null로 보낸다(화면 '검사 범위 밖')
- 엔진 오류는 실패로 알린다: `{"worker_id", "error_code", "message"}` — TRIAGE 710, ANSWER 943(임시, 11/25 확인)
- `dev/mock_server.py`의 `validate()`가 결과 형식 검사 규칙이다. 서버도 같은 규칙으로 받으면 된다
