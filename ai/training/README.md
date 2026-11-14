# ai/training

M1 응급도·진료과 분류 · M2 위험 답변 탐지 · M3 근거 대조 학습·평가 코드, ONNX 변환

## 파일

| 파일 | 하는 일 | 설명 |
|---|---|---|
| `baseline_m1.py` | M1 기준선: 응급 단어 규칙, TF-IDF + 로지스틱 회귀 | [M1기준선_설명.md](M1기준선_설명.md) |
| `check_region_leak.py` | 119 신고 글만으로 지역을 맞혀 보고, 지역 단서가 남았는지 검사 | [M1기준선_설명.md](M1기준선_설명.md) |

입력은 `ai/collector/build_m1_dataset.py`가 만든 `data/processed/m1/`입니다([실행 순서](../collector/README.md#실행-순서)).

```bash
pip install scikit-learn==1.5.2   # + ai/collector의 pandas · pyarrow · numpy
python ai/training/baseline_m1.py         # 약 3분 → data/stats/stats_m1_baseline.json
python ai/training/check_region_leak.py   # 약 1분 → data/stats/stats_region_leak.json
```
