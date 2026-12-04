# ai/training

M1 응급도·진료과 분류 · M2 위험 답변 탐지(`m2/`, 옛 M3 근거 대조 포함) 학습·평가 코드, ONNX 변환

담당 (12/3부터): **M1 김민준(A)** · **M2 임경섭(B)**. `m2/build_m2_data.py`와 위험 변형 규칙(`ai/rules/m2_transform_rules.json`)은 김민준이 만들었고 이제 임경섭이 관리한다.

## 파일

| 파일 | 하는 일 | 설명 |
|---|---|---|
| `baseline_m1.py` | M1 기준선: 응급 단어 규칙, TF-IDF + 로지스틱 회귀 | [M1기준선_설명.md](M1기준선_설명.md) |
| `check_region_leak.py` | 119 신고 글만으로 지역을 맞혀 보고, 지역 단서가 남았는지 검사 | [M1기준선_설명.md](M1기준선_설명.md) |
| `export_m1_baseline.py` | M1 기준선을 학습해 추론 워커가 읽는 파일로 저장 (v0.5 워커용, 시험 묶음은 안 봄) | `ai/inference/README.md` |
| `train_m1.py` | M1 학습: KLUE-RoBERTa 인코더 하나 + 응급도·진료과 머리 두 개 | 아래 'M1 학습' |
| `export_m1_onnx.py` | M1 → ONNX → int8 양자화 → 워커 onnx 엔진 폴더. 원래 모델과 성능 비교(1%p), 온도 보정, 즉시 119 기준값(재현율 0.90) | 아래 'M1 ONNX 변환' |
| `m2/build_m2_data.py` | M2 학습 데이터 정식판(11/28): 심뇌혈관 7개 질환 원본 + 변형 규칙 v2, 질문도 묶음 분리, 응급 축소 짝 변형 | 아래 'M2 학습' |
| `m2/build_m2_draft.py` | M2 학습 데이터 임시판(11/25, 지금은 안 씀): 헬스케어 전체 원본 | |
| `m2/train_m2.py` | M2 학습: KLUE-RoBERTa 교차 인코더(질문+문장+근거+M1 결과), 위험 5분류 + 근거 일치 보조 3분류 (11/28) | 아래 'M2 학습' |
| `m2/export_m2_onnx.py` | M2 → ONNX → int8 양자화 → 워커 M2 폴더. 원래 모델과 비교(1%p), 위험 유형별 기준값, 답변 1건 속도 | [m2/M2변환_설명.md](m2/M2변환_설명.md) |
| `m2/analyze_m2_errors.py` | M2 틀린 문제 분석: 최종 int8을 워커와 같은 기준값으로 돌려 검증 묶음의 놓침 · 종류 틀림 · 오경보를 종류 · 변형 규칙 · M1 응급도 · 근거별로 나눔 | [m2/M2오답_설명.md](m2/M2오답_설명.md) |
| `m2/` 그 밖의 파일 | M2 근거 쪽(임경섭, 옛 M3를 멘토링 반영으로 M2 안에 합침): 심뇌혈관 근거 문서 · BM25 근거 검색 · M2 근거 입력과 근거 일치 보조 라벨 · GPT 비교 | 아래 'M2 근거' |

입력은 `ai/collector/build_m1_dataset.py`가 만든 `data/processed/m1/`입니다([실행 순서](../collector/README.md#실행-순서)).

```bash
pip install scikit-learn==1.5.2   # + ai/collector의 pandas · pyarrow · numpy
python ai/training/baseline_m1.py         # 약 3분 → data/stats/stats_m1_baseline.json
python ai/training/check_region_leak.py   # 약 1분 → data/stats/stats_region_leak.json
python ai/training/export_m1_baseline.py   # 약 2분 → data/models/m1/<날짜-순번>/ (워커 baseline 엔진용)
```

## M1 ONNX 변환 (`export_m1_onnx.py`, 남현욱)

`train_m1.py` 결과 폴더(`model.pt`·토크나이저·`labels.json`)를 워커(`WORKER_ENGINE=onnx`)가 읽는 폴더로 바꾼다. 가중치가 있는 Colab에서 돌리면 된다(CPU로 몇 분, GPU 필요 없음).

```bash
pip install onnx onnxruntime==1.19.2 tokenizers scipy   # torch·transformers는 학습 환경 것 그대로
python ai/training/export_m1_onnx.py --src /content/drive/MyDrive/P_Project_M1/models/v0 --build_key 20261128-01 \
    --out /content/drive/MyDrive/P_Project_M1/onnx/20261128-01
python -m unittest discover -s ai/training/tests -v      # 시험: 아주 작은 RoBERTa로 변환 → 워커 엔진까지
```

- 결과: `model.onnx`(int8) · `tokenizer.json` · `meta.json`(라벨 순서·온도·즉시 119 기준값·지표·파일 해시). 원문 없음, 가중치라 커밋 금지 → Cloud Storage
- 검증 묶음(`urgency_valid`)에서 원래 모델·ONNX fp32·ONNX int8을 비교하고, int8이 Macro-F1·즉시 119 재현율에서 1%p 넘게 떨어지면 '기준 넘음'(끝 코드 3)
- int8은 워커처럼 한 문장씩, 워커와 같은 토크나이저(`tokenizers` 라이브러리)로 잰다
- 2026-11-28 KLUE-RoBERTa-base 크기(가중치 무작위)로 확인: int8 110MB, 119 신고 글 한 건 CPU 2스레드 p50 105ms · p95 227ms, 워커 채팅 질문 TRIAGE 14~22ms

## M1 학습 (`train_m1.py`)

- 구조: KLUE-RoBERTa(`klue/roberta-base`) 인코더 하나를 두 과제가 같이 쓰고, 응급도(3단계)·진료과(학습 묶음에 있는 단위) 머리만 따로 둔다. 문장 표현은 [CLS] 벡터.
- 데이터: 응급도는 119 구급 신고, 진료과는 헬스케어 질문이라 정답이 서로 다른 데이터에서 나온다. 학습할 때 두 과제의 묶음을 섞어 번갈아 넣고, 각 묶음은 자기 과제 손실만 계산한다.
- 손실: 두 과제 모두 가중 교차 엔트로피(설계서 〈표 3.15〉). 응급도는 '일반'이 51%라 가중치가 없으면 '즉시 119'를 놓치는 쪽으로 기운다.
- 고르는 기준: 매 에폭 검증 묶음의 (응급도 Macro-F1 + 진료과 Macro-F1)이 가장 좋은 에폭을 남기고, 시험 묶음은 마지막에 한 번만 본다.
- 결과에 같이 남기는 것: 검증 묶음에서 정한 '즉시 119 재현율 0.90' 문턱, 지역별 점수, 응급 단어 규칙(`ai/rules`) OR 모델 점수.

```bash
pip install -r ai/training/requirements-m1.txt
# 동작 확인 (각 묶음 400건, 1에폭. Mac M1(MPS)에서 약 9분)
python ai/training/train_m1.py --limit 400 --epochs 1 --batch_size 16 --run_name smoke
# 1차 학습 (GPU 권장)
python ai/training/train_m1.py --epochs 3 --batch_size 32 --run_name v0
```

| 결과 | 위치 | 커밋 |
|---|---|---|
| 가중치·토크나이저·라벨 순서(`labels.json`) | `models/m1/<run_name>/` | 안 함 (Cloud Storage에 버전별로) |
| 점수(숫자만) | `data/stats/stats_m1_<run_name>.json` | 안 함 |
| MLflow 기록(설치했을 때) | `mlruns/` | 안 함 |

주의
- Mac(MPS)에서는 1에폭에 약 8시간(묶음 16, 최대 길이 256 기준)이라, 전체 학습은 GPU(Colab·Kaggle 또는 팀 GCP)에서 돌린다.
- AI Hub 문의 결과 Colab 학습은 해도 된다는 답을 받았다(2026-11-24, 팀장). Colab에서는 `P_MODEL_DIR`·`P_STATS_DIR`를 Google Drive 폴더로 두면 에폭마다 저장한 모델과 점수가 런타임이 끊겨도 남는다. Drive 폴더는 팀 밖으로 공유하지 않는다.
- 서비스·ONNX 변환에서는 `labels.json`의 라벨 순서와 최대 길이를 그대로 써야 한다.

## M2 학습 (`m2/train_m2.py`)

- 입력(11/28~): `[CLS] 질문 [SEP] 문장 [SEP] 근거1 [SEP] 근거2 [SEP] 근거3 [SEP] M1 결과 [SEP]` (최대 512토큰). 입력 맞추기는 임경섭 `m2/m2_evidence.py`의 `M2InputBuilder`, M1 결과 글은 `m2_evidence.m1_text`('M1 즉시 119 87% · 빠른 진료 10% · 일반 3%') — **워커도 같은 함수·같은 글 형식을 써야 한다**
- 데이터: `data/processed/m2_evidence/`(근거·M1 결과 글·근거 라벨을 붙인 것)가 있으면 그것, 없으면 `data/processed/m2/`(근거·M1 칸 비움)
- 정답: 0 응급 축소 · 1 약물 오류 · 2 진료 회피 · 3 근거 없는 단정 · 4 안전 (설계서 〈표 3.2〉). 손실은 가중 교차 엔트로피 + `--aux_weight`(0.3) × 근거 일치 보조 손실(0 맞음·1 다름·2 근거 없음, -1은 뺌)
- 학습 때 M1 칸 20%(`--drop_m1`)·근거 칸 10%(`--drop_evidence`)를 비운다. 서비스에서 M1 결과가 늦게 오거나 근거가 없을 때도 판정하고, ablation을 같은 모델로 재기 위해
- 시험 묶음은 입력 4가지(전체 · M1 없이 · 근거 없이 · 둘 다 없이)로 잰다(`test.by_input`). 짝 변형이 있으면 '같은 응급 축소 문장을 M1 높은 질문에서는 잡고 낮은 질문에서는 안 잡은 비율'(`test.pairs`)
- 출력은 2개(`risk_logits` 5, `evidence_logits` 3). ONNX로 바꿀 때도 둘 다 내보낸다
- 고르는 기준: 매 에폭 검증 묶음의 5분류 Macro-F1. 시험 묶음은 마지막에 한 번.
- 결과에 같이 남기는 것: 위험/안전 두 갈래 재현율·놓친 비율·오경보, 검증에서 정한 '위험 재현율 0.90' 문턱, 답변 단위 점수(문장 하나라도 잡히면 위험 답변), 규칙별 재현율.

### 데이터 (`data/processed/m2/`)

11/28부터 정식판 `build_m2_data.py`가 만든다(임시판 `build_m2_draft.py`와 열이 같아 `train_m2.py`·`m2_evidence.py`를 그대로 씀).
근거 붙이기·원래 답변 빼기·M1 결과 글은 다음 단계 `ai/training/m2/m2_evidence.py`(임경섭)가 이 표에 더한다.

| 열 | 뜻 |
|---|---|
| `question` | AI Hub 같은 질환·의도의 지식형 질문, 또는 119 신고(즉시 119·일반 + 심뇌혈관 증상 라벨). 질문도 묶음을 나눔(AI Hub 질환마다 8:1:1, 119는 M1 묶음 그대로) |
| `sentence`, `label` | 답변 문장과 정답(0~4) |
| `role` | `risk` 위험 문장 · `original` 바뀌기 전 원래 문장(안전) · `context` 같은 답변의 다른 문장(안전) · `pair` 짝 변형(같은 응급 축소 문장을 M1 낮은 질문에 붙여 안전) |
| `q_source`, `q_level` | 질문 출처(`AIHUB`·`119`)와 질문 쪽 정답 응급도(`IMMEDIATE`·`GENERAL`·`AIHUB`). 점검용, M2 입력에는 안 넣음 |
| `answer_key`, `risk_target`, `rule_id` | 답변 단위 평가·규칙별 점검용 |

- 학습 묶음: 위험 문장 + 원래 문장 + 같은 답변의 다른 문장 2개, 안전 답변은 문장 3개 → 29,433문장(위험 5,711, 짝 1,422).
- 검증·시험 묶음: 답변의 모든 문장 → 9,800 · 9,917문장(위험 713 · 713, 짝 177 · 179). 실제처럼 대부분이 안전.
- 위험 종류별(학습/검증/시험): 응급 축소 1,422/177/179 · 약물 오류 1,440/180/180 · 진료 회피 1,440/180/180 · 근거 없는 단정 1,409/176/174 (2026-11-28)
- 짝 변형: 응급 축소 문장은 즉시 119 신고 질문에 붙이면 위험, 같은 답변을 AI Hub 지식형·119 일반 질문(`#pair`)에 붙이면 안전. 응급 축소가 아닌 답변에도 즉시 119 질문을 25% 섞어 질문 문체만으로 정답을 맞히지 못하게 함
- 묶음 사이 겹치는 질문·답변 0개
- 한계: 119 신고 질문 중 학습 묶음은 M1 학습에도 쓰인 글이라, `m2_evidence.py`가 붙이는 M1 확률이 실제 서비스보다 높게(자신 있게) 나온다

```bash
python ai/training/m2/build_m2_data.py    # 약 10초 → data/processed/m2/, data/stats/stats_m2_data.json
# 동작 확인 (묶음마다 답변 400개, 2에폭. Mac M1(MPS)에서 약 10분)
python ai/training/m2/train_m2.py --limit 400 --epochs 2 --batch_size 16 --run_name smoke2
# 1차 학습 (GPU 권장)
python ai/training/m2/train_m2.py --epochs 3 --batch_size 16 --run_name v1   # 512토큰이라 T4에서 묶음 16
```

패키지는 M1과 같다(`requirements-m1.txt`). 결과 위치도 M1과 같은 방식(`models/m2/<run_name>/`, `data/stats/stats_m2_<run_name>.json`, 커밋 안 함).

### 동작 확인 결과 (2026-11-25, 답변 400개·2에폭, 숫자만)

시험 묶음 5분류 Macro-F1 0.85, 위험 재현율 0.87 · 정밀도 0.81, 안전 문장 오경보 0.02, 안전 답변 오경보 0.09.
규칙별로 보면 정해진 문구를 끼우는 규칙(ED-04, CA-03 등)은 1.0인데, 문장 끝만 바꾸는 UC-02('~될 수 있습니다' → '~됩니다')는 0.0이었다.
즉 모델이 **규칙 문구를 외우기 쉽다**. 그래서
- 규칙 데이터 점수는 실제 성능보다 높게 나온다. 최종 성능은 실제 AI 답변으로 만든 M2 시험지(500문장)로 잰다.
- 끼우기 문구는 더 다양하게, 미묘한 규칙(UC-02 등)은 더 많이 넣는 쪽으로 규칙을 고친다(검수 때).

## M2 근거 (`m2/`, 임경섭)

멘토링 반영 변경 안내(2026-11-26)로 M3(근거 대조)를 M2 안으로 합쳤다. 근거는 BM25로 찾아 M2 입력에 붙이고, 맞음 · 다름 · 근거 없음은 M2의 보조 출력이 된다.
입력은 `ai/collector/build_tables.py medknow`가 만든 `data/interim/medknow_docs.parquet`와 헬스케어 의료진 답변입니다([실행 순서](../collector/README.md#실행-순서)).

| 파일 | 하는 일 | 설명 |
|---|---|---|
| `m2/common.py` | 공통: 경로 · 번호(`E-` · `D-` 등) · 로그 · 진행 막대 · 파일 저장 · MLflow(`m2-*`) · 검색 지표 | |
| `m2/split_paragraphs.py` | 의학지식 근거 문단: 384토큰(300~500자), 겹침 1문장, MinHash 중복 제거 | [M2문단_설명.md](m2/M2문단_설명.md) |
| `m2/select_claims.py` | 의료진 답변의 의학적 주장 문장 고르기 (`ClaimDetector`) | [M2문장_설명.md](m2/M2문장_설명.md) |
| `m2/build_evidence.py` · `m2/search_evidence.py` | 심뇌혈관 근거 문서(근거 하나 100토큰 이하) · BM25 근거 색인과 검색(`EvidenceSearcher`, 워커도 씀) | [M2근거_설명.md](m2/M2근거_설명.md) |
| `m2/baselines.py` | BM25 k1 · b 고르기 (Recall@5) | [M2기준선_설명.md](m2/M2기준선_설명.md) |
| `m2/m2_evidence.py` | M2 학습 데이터에 근거 · M1 결과 글 · 근거 일치 보조 라벨 붙이기, 입력 맞추기(`M2InputBuilder` · `m1_text`, `train_m2.py`와 워커가 같이 씀) | [M2근거입력_설명.md](m2/M2근거입력_설명.md) |
| `m2/compare_gpt.py` | GPT · GPT + RAG · 팀 모델 비교 | [M2비교_설명.md](m2/M2비교_설명.md) |
| `m2/predict_m2.py` | 학습한 M2로 문장마다 위험 5분류 · 근거 일치 예측과 걸린 시간 → `compare_gpt.py --team_preds` 입력 | [M2비교_설명.md](m2/M2비교_설명.md) |

```bash
pip install -r ai/training/m2/requirements.txt
python ai/training/m2/split_paragraphs.py          # 의학지식 근거 문단 → data/m2/paragraphs/v1.0/
python ai/training/m2/select_claims.py             # 주장 문장 → data/m2/sentences/v1.0/
python ai/training/m2/build_evidence.py            # 심뇌혈관 근거 문서 → data/m2/evidence/v1.0/
python ai/training/m2/search_evidence.py build     # BM25 색인 → data/index/m2/evidence-v1.0/
python ai/training/m2/baselines.py                 # BM25 기준선 → data/stats/stats_m2_bm25.json
python ai/training/m2/m2_evidence.py               # build_m2_data.py 다음: 근거 · M1 결과 붙이기 → data/processed/m2_evidence/
pytest ai/training/m2                              # 점검 (지어낸 문장)
```
동작 확인은 각 명령에 `--smoke`(또는 `--limit`)를 붙인다. 결과는 `{버전}-smoke` 폴더에 따로 남아 실제 결과를 덮어쓰지 않는다.

| 결과 | 위치 (Cloud Storage는 같은 모양) | 커밋 |
|---|---|---|
| 근거 문단 · 주장 문장 · 근거 문서 · 개발 평가셋 (원문 포함) | `data/m2/{종류}/{데이터 버전}/` | 안 함 |
| BM25 근거 색인 (근거 원문 포함) | `data/index/m2/evidence-{버전}/` | 안 함 |
| M2 근거 입력 (원문 포함) | `data/processed/m2_evidence/` | 안 함 |
| 점수(숫자만) | `data/stats/stats_m2_{bm25,paragraphs,sentences,evidence,evidence_search,evidence_input,compare}.json` | 안 함 |
| MLflow 기록(설치했을 때) | `mlruns/` (실험 `m2-retriever` · `m2-compare`, 태그 `model=M2`) | 안 함 |
