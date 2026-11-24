# ai/inference

추론 워커 (롱 폴링 · ONNX Runtime · FAISS) - M1 → M2 → M3 검사

API 서버의 내부 API(`/internal/check-tasks/…`)에서 검사 작업을 **롱 폴링**으로 가져가 판정하고 결과를 올린다.
워커는 포트를 열지 않는다. Docker 없이 venv로 실행해서 GCP VM과 학과 서버에서 같은 코드로 돈다.

지금은 **v0.3 뼈대**다. 모델 없이 정해진 값을 돌려주는 가짜 엔진(`fake`)으로 앱 → API 서버 → 워커 연결과 형식을 확인한다.

| 단계 | 엔진 | 내용 |
|---|---|---|
| v0.3 (11/26) | `fake` | TRIAGE는 항상 일반·내과, ANSWER는 모든 문장 안전. 답변에 `[TEST_RISK]`가 있으면 첫 문장을 약물 오류로 |
| v0.5 (11/29) | `baseline` | M1 TF-IDF, M2 금지어 목록, M3 BM25 기준선 (다음 작업) |
| v0.8 (12/6) | `onnx` | 미세조정 M1·M2·M3 int8 ONNX + FAISS (다음 작업) |

## 파일

| 파일 | 하는 일 |
|---|---|
| `worker/main.py` | 가져가기 → 판정 → 올리기 반복. 연결이 끊기면 1·2·4…초(최대 30초) 간격으로 다시 시도(708), 멈춤 신호에는 처리 중인 작업을 끝내고 멈춤 |
| `worker/client.py` | 내부 API 호출. 204 = 작업 없음, 401 = 키 오류(701), 409 + 711 = 이미 끝난 작업(결과 버림), 업로드 3회 실패(709) |
| `worker/engines/` | 판정 엔진. 워커 본체는 `triage()`·`check_answer()`만 부른다 |
| `worker/sentences.py` | 답변 문장 나누기. 위치(start·end)는 **UTF-16 단위**(API 서버 Java·앱 React Native와 같은 기준) |
| `worker/logs.py` | 설계서 8.3절 형식 로그 `날짜.시각 [레벨] 코드 : 메시지 key=value`. **질문·답변 원문은 남기지 않는다** |
| `dev/mock_server.py` | 시험용 가짜 API 서버(표준 라이브러리만). 롱 폴링·TRIAGE 먼저·임대 30초·3회 실패·711·결과 형식 검사까지 흉내 낸다 |
| `tests/test_worker.py` | 시험 11개 (문장 위치, 가짜 엔진, 가짜 서버와 끝까지, 키 오류, 임대 만료, 서버 없음) |

## 실행

```bash
cd ai/inference
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 저장소 루트 .env (없으면 .env.example 복사)
#   BACKEND_URL=http://localhost:8080   WORKER_TOKEN=<워커용 내부 키>
python -m worker
```

| 환경 변수 | 기본값 | 설명 |
|---|---|---|
| `BACKEND_URL` | `http://localhost:8080` | API 서버 주소 |
| `WORKER_TOKEN` | (없음) | `X-Internal-Key` 헤더에 넣는 워커용 내부 키 |
| `WORKER_ID` | `worker-local` | 로그·작업 임대에 남는 워커 이름 |
| `WORKER_TYPES` | `TRIAGE,ANSWER` | 가져갈 작업 종류 |
| `WORKER_ENGINE` | `fake` | 판정 엔진 |
| `WORKER_LOG_DIR` | (비움 = 화면만) | 운영 VM은 `/var/log/guardrail` (guardrail-worker.log 30일, guardrail-worker-error.log 90일) |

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

내부 API 협의 초안(11/25 팀 합의에서 확정)을 따른다. 요점만:

- 가져가기: `GET /internal/check-tasks/next?worker_id=&types=` → 200 작업 1건 / 204 없음. 서버는 최대 25초 붙잡고, 워커 읽기 제한은 30초
- 올리기: `POST /internal/check-tasks/{taskId}/results` → 200. 이미 끝난 작업이면 409 + `result_code` 711
- 워커는 응급 단어 규칙을 돌리지 않는다(서버에서만). 최종 등급도 서버가 정한다
- 엔진 오류는 실패로 알린다: `{"worker_id", "error_code", "message"}` — TRIAGE 710, ANSWER 943(임시, 11/25 확인)
- `dev/mock_server.py`의 `validate()`가 결과 형식 검사 규칙이다. 서버도 같은 규칙으로 받으면 된다
