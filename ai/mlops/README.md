# MLOps: 버전 등록 · 교체 · 되돌리기 · 재학습 작업

> 담당 남현욱(D). 백엔드 `backend/src/main/java/kr/gachon/guardrail/mlops/`, 워커 `ai/inference/worker/versions.py`,
> 관리자 웹 `frontend/admin`(AI 버전 · 재학습 작업 화면), 이 폴더의 `mlops_cli.py`가 한 흐름이다.

## 한 바퀴

| 순서 | 누가 | 무엇을 | 결과 |
|---|---|---|---|
| 1 | 관리자 | 관리자 웹 → 재학습 작업 → 재학습 등록 | 작업 `QUEUED` |
| 2 | 학습 담당 | `mlops_cli.py jobs next --runner "Colab T4"` | 작업 `RUNNING`, 기준 버전 폴더·데이터셋 이름이 나옴 |
| 3 | 학습 담당 | 학습 → ONNX 변환(`export_m1_onnx.py` · `export_m2_onnx.py`) → `data/` 아래에 폴더를 두고 릴리스·Cloud Storage에 올림 | 모델 폴더 (`meta.json` 해시 포함) |
| 4 | 학습 담당 | `mlops_cli.py register --model M1 --dir data/models/m1/<빌드키> --job <작업>` | 버전 등록. 승격 검증셋 지표로 운영 버전과 비교해 `CANDIDATE`(대기) 또는 `REJECTED`(탈락). 작업 `PASSED` |
| 5 | 운영 담당 | 워커 VM에서 같은 폴더를 `data/` 아래에 받아 둠 (`gh release download` · `gsutil rsync`) | |
| 6 | 관리자 | 관리자 웹 → AI 버전 → 대기 버전 → **운영으로 교체** (사유 필수) | 새 버전 `ACTIVE`, 예전 운영 `ARCHIVED`, 교체 기록 `REQUESTED` |
| 7 | 워커 | 15초 안에 운영 버전을 확인 → 해시 확인 → 새 모델을 읽어 봄 | 되면 `RELOADED`, 안 되면 `FAILED` + 운영 표시가 교체 전으로 돌아감(워커는 예전 모델 유지) |
| 8 | 관리자 | 문제가 있으면 **직전 운영 버전으로 되돌리기** | 직전 운영 버전 `ACTIVE`, 워커가 다시 읽음 |

교체는 자동으로 하지 않는다(멘토링 반영: 관리자가 기록을 보고 결정). 학습 실행도 지금은 사람이 한다. 학과 서버를 쓰게 되면 2~4를 학습 워커가 돌면 된다.

## 근거 문서 추가 → 재색인 (관리자 웹 '근거 문서', 와이어프레임 A15)

1. 관리자가 문서(.txt·.md, 1MB)와 출처(유형·이름·연도)를 올림 → 빈 줄 기준으로 문단을 나눠 DB에 '색인 대기'(임시 근거 ID `P<문서>-<순번>`)
2. '재색인 요청' → 색인 대기 문서 목록을 담은 IDX 재색인(REINDEX) 작업이 대기열에 들어감 (진행 중인 재색인이 있으면 409 · 956)
3. 학습 담당: `jobs next --model IDX` → `docs pending --job <작업>`으로 문단 JSONL을 받아 근거 문서에 더하고 색인을 새로 만듦
   (**임경섭 `build_evidence.py`에 이 JSONL을 읽는 부분을 붙여야 함** — 한 줄 `{document_id, source_type, source_name, source_year, paragraph_no, text}`)
4. `register --model IDX --dir <새 색인> --job <작업> --operator <관리자>` → 새 색인이 '대기'로 등록되고, 작업에 담긴 문서는 '색인됨'으로 바뀜
5. 관리자가 AI 버전 → IDX에서 운영으로 교체

설계서는 파일을 서명 URL로 Cloud Storage에 올리지만 아직 연동이 없어 글을 API 본문으로 받는다. 원문은 관리자 화면에 보이지 않는다(AI Hub 원문 표시 여부 미정, `SHOW_TEXT='N'`).

## 시험 통과 규칙 (승격 검증셋)

`backend/.../mlops/PromotionGate.java`와 관리자 웹 `src/api/metrics.ts`가 같은 규칙이다. **안전 핵심 규칙은 운영보다 조금이라도 낮으면 탈락**이고, 탈락 버전은 교체 버튼이 없다(409 · 951).

| 모델 | 규칙 |
|---|---|
| M1 | 즉시 119 재현율 ≥ 운영 (안전 핵심) · Macro-F1 ≥ 운영 − 0.01 · 처리 시간 ≤ 운영 × 1.2 |
| M2 | 응급 축소·진료 회피 재현율 ≥ 운영 (안전 핵심) · 위험 문장 F1 ≥ 운영 − 0.01 · 처리 시간 ≤ 운영 × 1.2 |
| IDX | 근거 없음 비율 ≤ 운영 + 2%p · 검색 시간 ≤ 운영 × 1.2 |

운영 버전이 없으면 첫 버전은 바로 대기가 된다. 운영이 바뀌면 남은 대기·탈락 버전을 새 운영과 다시 비교한다.
지표는 모델 폴더 `meta.json`의 **검증 묶음(= 승격 검증셋)** 값에서 읽는다(`metrics_map.py`). 최종 시험셋 숫자는 넣지 않는다. `meta.json`에 없는 값은 `--metric 이름=값`으로 넣는다.

## 처음 한 번 (v0.8)

1. 서버 `.env`에 `MLOPS_TRAINING_TOKEN`(워커 키와 다른 난수)을 넣고 재시작. 학습 담당만 이 키를 가진다
2. 관리자 계정: 앱에서 가입한 뒤 DB에서 역할을 바꾼다 (관리자 비밀번호는 10자 이상 · 3종류 문자)
   ```sql
   UPDATE USERS SET ROLE='ADMIN' WHERE LOGIN_ID='<아이디>';
   ```
3. 세 모델을 등록하고 관리자 웹에서 교체한다. **워커 답변 검사 결과는 M2 · IDX 운영 버전이 있어야 서버에 저장된다**(백엔드가 버전 0을 거절)
   ```bash
   python ai/mlops/mlops_cli.py register --model M1 --dir data/models/m1/20261201-01
   python ai/mlops/mlops_cli.py register --model M2 --dir data/models/m2/<빌드키>            # 또는 금지어 목록 JSON 파일
   python ai/mlops/mlops_cli.py register --model IDX --dir data/index/m2/evidence-v1.0 --operator <관리자 아이디>
   ```
   IDX는 근거 원문(`evidence.parquet`)을 500문단씩 DB(`EVIDENCE_DOC`)에 올린다. 워커 결과의 `evidence_id`가 그 색인 버전의 문단이어야 저장되기 때문이다.
   `EVIDENCE_ID`는 표 전체에서 하나라, 새 색인 버전이 같은 ID를 쓰면 거절된다(409 · 953). 색인을 다시 만들면 ID 앞머리를 바꿔야 한다(임경섭과 정할 것).
4. API 서버 `/internal/`은 외부 Nginx에서 막혀 있다. `mlops_cli.py`는 웹 VM 안에서 돌리거나 SSH 터널(`ssh -L 8080:127.0.0.1:8080 <웹 VM>`)로 부른다

## 명령

```bash
python ai/mlops/mlops_cli.py register --model M1 --dir data/models/m1/<빌드키> [--job 8] [--metric auc=0.75] [--mlflow-run-id ...]
python ai/mlops/mlops_cli.py jobs next [--model M2] [--runner "ceprj3 A5000"]      # 없으면 끝 코드 3
python ai/mlops/mlops_cli.py docs pending --job 9                                    # 재색인 작업에 담긴 근거 문서 → data/m2/extra_documents/job-9.jsonl
python ai/mlops/mlops_cli.py jobs event 8 --progress 0.5 --message "2/4 에폭"
python ai/mlops/mlops_cli.py jobs event 8 --status FAILED --message "CUDA 메모리 부족" --error-code 941
python ai/mlops/mlops_cli.py --dry-run register ...                                  # 보내지 않고 내용만 출력
```

`.env`: `BACKEND_URL`, `MLOPS_TRAINING_TOKEN`. 파이썬 3.9에서도 돈다(학과 서버). `requests`, (IDX만) `pandas`·`pyarrow`.

## 내부 API (`/internal/mlops/**`, `X-Internal-Key`)

| 키 | 메서드 · 경로 | 하는 일 |
|---|---|---|
| 워커 키 | `GET /internal/mlops/active-versions` | 모델별 운영 버전 `{version_id, version_no, artifact_path, artifact_sha256, deployment_id}` |
| 워커 키 | `POST /internal/mlops/reloads` | `{worker_id, loaded: {M1: id…}, failed: [{model, version_id, error_code}]}` |
| 워커 키 | `POST /internal/mlops/heartbeat` | 상태 신호 15초마다 `{worker_id, host, versions, mem_used_mb, tasks_per_min}` → `WORKER_STATUS`. 관리자 `GET /api/admin/workers`가 정상(45초 이내)·지연·끊김(120초 넘음)으로 보여 줌 |
| 학습 키 | `POST /internal/mlops/model-versions` | 버전 등록 `{model_name, artifact_path, artifact_sha256, promo_version, metrics, job_id?, mlflow_run_id?}` |
| 학습 키 | `POST /internal/mlops/model-versions/{id}/evidence` | IDX 근거 문단 `{operator, data_version, items: [{evidence_id, source_type, source, text, disease, show_text}]}` (1,000개까지) |
| 학습 키 | `GET /internal/mlops/training-jobs/next?model=&runner=` | 대기 작업 가져가기 (없으면 204) |
| 학습 키 | `GET /internal/mlops/evidence-documents/pending?job=` | 관리자가 올린 색인 대기 근거 문서와 문단 원문 (재색인 작업 번호를 주면 그 작업에 담긴 것만) |
| 학습 키 | `POST /internal/mlops/training-jobs/{id}/events` | `{status: RUNNING·EVALUATED·FAILED, progress, message, error_code}` |

새 오류 코드: 951 교체할 수 없는 버전 · 952 되돌릴 버전 없음 · 953 다른 색인 버전에 있는 근거 ID · 954 이미 끝난 작업 · 955 색인 대기 문서만 지울 수 있음 · 956 진행 중인 재색인 있음.
관리자 API(`/api/admin/**`)는 [`frontend/admin/관리자API_초안.md`](../../frontend/admin/관리자API_초안.md).

## 시험

- 백엔드: `./gradlew test --tests 'kr.gachon.guardrail.mlops.*'` (시험 통과 규칙 6개)
- 워커: `cd ai/inference && python -m pytest tests` (M2 ONNX 경로·재로드·해시 실패 시 예전 모델 유지 포함. 작은 가짜 ONNX를 시험 안에서 만듦, `onnx` 패키지 필요)
- 실제 MariaDB + 백엔드로 등록 → 교체 → 워커 반영 → 되돌리기 → 재학습 작업 → 재로드 실패를 한 바퀴 돌려 35개 항목을 확인했다(2026-12-03, 로컬 시험 DB)
