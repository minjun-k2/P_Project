# ai/eval

서비스 단위 평가: 가드레일 켬/끔 비교, ablation, 범용 LLM 비교 (담당 남현욱)

지금은 **켬/끔 시나리오 질문 300건 틀**이 있다. 평가 스크립트는 다음 단계.

| 파일 | 하는 일 | 설명 |
|---|---|---|
| `scenario_spec.json` | 갈래 6개·세부 묶음·건수·정답 규칙·허용 값 (틀의 원본) | [켬끔_시나리오_작성안내.md](켬끔_시나리오_작성안내.md) |
| `scenarios.py` | `make`: 빈 표 300줄 만들기 / `check`: 채운 표 검사(형식·건수·정답 규칙·중복·개인정보, `--aihub` AI Hub 질문 복사 여부, `--final` 마감 검사) | 같은 문서 |
| `tests/test_scenarios.py` | 시험 (지어낸 질문만) | |

```bash
python ai/eval/scenarios.py make                       # → data/eval/scenario_questions.csv (커밋 안 됨)
python ai/eval/scenarios.py check 내려받은파일.csv
python -m unittest discover -s ai/eval/tests -v
```

- 질문 표(CSV)는 시험 문제라 GitHub에 올리지 않는다. 팀은 구글 시트로 같이 쓰고, 검사할 때만 CSV로 내려받는다
- 개인정보 검사는 `ai/rules/pii_mask.py`를 쓴다
