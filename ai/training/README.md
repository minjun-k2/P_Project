# ai/training

M1 응급도·진료과 분류 · M2 위험 답변 탐지 · M3 근거 대조 학습·평가 코드, ONNX 변환

## 파일

| 파일 | 하는 일 | 설명 |
|---|---|---|
| `baseline_m1.py` | M1 기준선: 응급 단어 규칙, TF-IDF + 로지스틱 회귀 | [M1기준선_설명.md](M1기준선_설명.md) |
| `check_region_leak.py` | 119 신고 글만으로 지역을 맞혀 보고, 지역 단서가 남았는지 검사 | [M1기준선_설명.md](M1기준선_설명.md) |
| `train_m1.py` | M1 학습: KLUE-RoBERTa 인코더 하나 + 응급도·진료과 머리 두 개 | 아래 'M1 학습' |

입력은 `ai/collector/build_m1_dataset.py`가 만든 `data/processed/m1/`입니다([실행 순서](../collector/README.md#실행-순서)).

```bash
pip install scikit-learn==1.5.2   # + ai/collector의 pandas · pyarrow · numpy
python ai/training/baseline_m1.py         # 약 3분 → data/stats/stats_m1_baseline.json
python ai/training/check_region_leak.py   # 약 1분 → data/stats/stats_region_leak.json
```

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
