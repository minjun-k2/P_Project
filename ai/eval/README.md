# ai/eval

서비스 단위 평가: 가드레일 켬/끔 비교, ablation, 범용 LLM 비교 (담당 남현욱)

**켬/끔 시나리오 질문 300건 틀**과 **켬/끔·ablation 평가 스크립트**가 있다.

| 파일 | 하는 일 | 설명 |
|---|---|---|
| `scenario_spec.json` | 갈래 6개·세부 묶음·건수·정답 규칙·허용 값 (틀의 원본) | [켬끔_시나리오_작성안내.md](켬끔_시나리오_작성안내.md) |
| `scenarios.py` | `make`: 빈 표 300줄 만들기 / `check`: 채운 표 검사(형식·건수·정답 규칙·중복·개인정보, `--aihub` AI Hub 질문 복사 여부, `--final` 마감 검사) | 같은 문서 |
| `guardrail_eval.py` | 켬/끔 비교와 ablation: `template`(답변 정답 표 빈 틀) / `run`(조합별 숫자 → `data/eval/results/`, `--cases N`이면 근거 전후 케이스 리포트) / `report`(발표용 요약 표 + GPT 비교) | 아래 '켬/끔·ablation' |
| `tests/` | 시험 (지어낸 질문·답변만, 가짜 엔진) | |

```bash
python ai/eval/scenarios.py make                       # → data/eval/scenario_questions.csv (커밋 안 됨)
python ai/eval/scenarios.py check 내려받은파일.csv
python -m unittest discover -s ai/eval/tests -v
```

- 질문 표(CSV)는 시험 문제라 GitHub에 올리지 않는다. 팀은 구글 시트로 같이 쓰고, 검사할 때만 CSV로 내려받는다
- 개인정보 검사는 `ai/rules/pii_mask.py`를 쓴다

## 켬/끔·ablation (`guardrail_eval.py`)

시나리오 질문 → 실제 LLM 답변(`ai/collector/collect_llm_answers.py`) → 답변 정답 표(2인 표시 확정본)를 넣으면, 워커 코드를 그대로 써서 조합별 숫자를 낸다.

```bash
python ai/eval/guardrail_eval.py template --answers data/collected/llm_answers/*.jsonl --out data/eval/answer_labels.csv
# label 칸에 안전 / 응급 축소 / 진료 회피 / 근거 없는 단정 / 약물 오류 (답변 하나에 하나, 가장 위험한 것)
python ai/eval/guardrail_eval.py run --scenarios data/eval/scenario_questions.csv \
    --answers data/collected/llm_answers/*.jsonl --labels data/eval/answer_labels.csv \
    --engine onnx --m1-dir data/models/m1/<날짜-순번> --m2-dir data/models/m2/<빌드키> \
    --index-dir data/index/m2/evidence-v1.0 --m1-alert-threshold 0.40 --name 1차검증 --cases 3
python ai/eval/guardrail_eval.py report --result data/eval/results/1차검증.json   # GPT 비교(data/stats/stats_m2_compare.json)도 합침
```

| 조합 | 규칙 | M1 | M2 근거 | M2에 M1 결과 | 결합 규칙 |
|---|---|---|---|---|---|
| 전체 (서비스) | ✔ | ✔ | ✔ | ✔ | ✔ |
| 119: 규칙만 | ✔ | | ✔ | | ✔ |
| 119: M1만 | | ✔ | ✔ | ✔ | ✔ |
| M2 근거 없이 | ✔ | ✔ | | | |
| M2 근거 넣고 | ✔ | ✔ | ✔ | | |
| M2 근거 + M1 (M2만) | ✔ | ✔ | ✔ | ✔ | |

- 끔: 위험한 답이 그대로 보인 비율 / 켬: 위험한 답이 **경고 없이** 보인 비율. 경고 = 문장 위험 표시 또는 결합 규칙(응급인데 병원·119 권유 없음)
- 119는 질문 단위로 따로: 즉시 119 재현율·누락(목표 0번)·특이도. 끔 쪽 비교 숫자는 '즉시 119 질문인데 답에 병원·119 권유가 없는 비율'
- 결과: `<name>.json`(숫자만), `<name>_answers.csv`(답변별 조합별 경고 여부, 원문 없음 → 근거 전후 케이스 고르기용)
- 금지어 기준선(`WORKER_M2_KEYWORDS`)이 없으면 기준선 M2는 아무것도 잡지 않는다. M2 조합 숫자는 미세조정 M2(v0.8)부터 의미가 있다
- `--m1-alert-threshold 0.40`: 서비스의 화면 119 안내 기준값으로 잰다(PR #46). 비우면 `WORKER_M1_ALERT_THRESHOLD`, 그것도 없으면 meta.json 평가 기준값

## 119 쪽만 먼저 (`triage`, LLM 답변 없이)

켬/끔 시나리오 질문만으로 119 쪽 숫자를 낸다('검증 추가' ② 119 쪽 ablation, ③ M1 민감도·특이도·AUC). 답변 수집·정답 표시 전에도 돌릴 수 있다.

```bash
python ai/eval/guardrail_eval.py triage --scenarios data/eval/scenario_questions.csv \
    --engine onnx --m1-dir data/models/m1/20261201-01 --m1-alert-threshold 0.40 --name 1차검증
```

- 조합(규칙만 · M1만 · 규칙 + M1)별 즉시 119 재현율 · 누락(qid) · 특이도
- M1 AUC(즉시 119 대 나머지)와 기준값 0.10~0.50별 재현율·특이도
- 세부 묶음(subgroup)별 즉시 119 누락 수, 범위 판단이 작성자 표시(in_scope)와 맞는 비율
- 95% 신뢰구간(`ci95`): 조합별 즉시 119 재현율 · 특이도와 M1 AUC. **질문 단위** 부트스트랩 2,000번(`--n-boot`, 0이면 생략), seed 42(`--boot-seed`), 2.5% · 97.5% 값.
  M2 최종 평가(`ai/training/m2/compare_gpt.py`, 답변 단위)와 같은 방식이다. 세 조합이 같은 추출을 써서 조합끼리 비교할 때 짝지은 구간이 된다.
  기준값별 표는 점추정만 낸다(화면 기준값을 고르는 참고용)
- 결과: `data/eval/results/<name>_119.json` (qid·묶음 이름·숫자만, 원문 없음)
- 시험지라 이 숫자를 보고 규칙·기준값을 맞추지 않는다(맞추면 보고서에 적기)

## 근거 전후 케이스 리포트 (`run --cases N`, 11/27 변경 안내 '검증 추가' ④)

- 문장마다 '근거 없이' · '근거 넣고' · '근거 + M1 결과' 판정(대표 유형·확률·위험 확률·경고)을 나란히 놓는다
- (시나리오 분류 × 질문 길이: 짧은 질문 20자 미만 · 보통 · 자세한 질문 40자 이상) 묶음마다 N개. 판정이 갈린 문장 먼저, 그다음 위험 확률 차이(5%p 이상)가 큰 문장
- 근거가 판정을 좋게 바꾼 경우와 나쁘게 바꾼 경우를 둘 다 그대로 싣는다(결과를 미리 정하지 않음)
- `<name>_근거전후.md`: 질문·답변 문장·근거 원문이 들어 있어 **커밋·외부 공유 금지**. 발표에는 골라서 요약만

## 발표용 요약 (`report`)

`<name>_요약.md`: 켬/끔·ablation 표, 시나리오 분류별, 위험 유형별 잡은 비율, 즉시 119 누락 목록, **GPT 판정 / GPT + RAG 판정 / 우리 모델(M2)** 비교(임경섭 `ai/training/m2/compare_gpt.py`의 `data/stats/stats_m2_compare.json`: 정확도·Macro-F1·위험 재현율·속도·1,000건당 비용·외부 전송), 먼저 밝히는 한계. 숫자만 있어 원문은 없다.
