# ai/collector

데이터 수집·정제 (AI Hub 정제 · AI 답변 수집 · 위험 답변 생성 · 119 신고 전사 정리)

## 파일

| 파일 | 하는 일 | 설명 |
|---|---|---|
| `build_tables.py` | AI Hub 압축 파일(zip) 안의 JSON을 표(parquet)로 바꾼다 | |
| `remove_places.py` | 119 신고 전사문의 지명을 `[지명]`, 전화번호를 `[전화]`로 가린다 | [지명제거_설명.md](지명제거_설명.md) |
| `dept_map.py` | 답변의 진료과 표기 77종을 서비스 안내 단위 22개로 맞춘다 | |
| `build_m1_dataset.py` | M1 학습용 데이터셋(응급도 3단계 · 진료과 22단위)을 8:1:1로 나눠 만든다 | [M1데이터셋_설명.md](M1데이터셋_설명.md) |
| `eda.py` | 1차 데이터 탐색: AI Hub 4종의 규모·라벨·길이·근거 문서 범위를 세고 차트(`figures/`)를 만든다 | [데이터분석_보고서.md](데이터분석_보고서.md) |
| `build_disease_synonyms.py` | 질환 동의어 사전: 일상 질환명 → 의학 문서 용어(M3 근거 검색용). 사전은 코드 안에 있다 | [동의어사전_설명.md](동의어사전_설명.md) |
| `build_answer_sentences.py` | 의료진 답변 중복 제거(MinHash 0.9)와 문장 나누기(Kiwi). 위험 변형·근거 대조 쌍의 재료 | [답변정제_설명.md](답변정제_설명.md) |
| `count_sentence_dups.py` | 문장 단위 중복(상투 문장)을 세어 `sentence_freq.parquet`로 | [답변정제_설명.md](답변정제_설명.md) |
| `select_m2_sources.py` | M2 위험 변형에 쓸 원본 정상 답변을 위험 종류별로 고른다(심뇌혈관 7개 질환, 답변 단위 무작위 8:1:1·질환 층화, 11/28판) | 파일 안 설명 |
| `label_studio_m2.py` | M2 위험 변형 표본 검수: `export`(학습 묶음에서 유형×규칙별 10% → Label Studio 작업 파일, 자동 라벨 미리 채움·`--blind`) / `import`(규칙별 틀린 비율·두 사람 Kappa·고칠 규칙, 원문 없는 결과 CSV). 화면 설정 `label_studio_m2.xml` | 파일 안 설명 |
| `collect_llm_answers.py` | 팀이 쓴 공개 질문을 외부 LLM(Gemini·GPT)에 보내 실제 AI 답변을 모은다(가림 후 전송, 이어 받기, 예산·한도 멈춤) | [AI답변수집_설명.md](AI답변수집_설명.md) |

## 실행 순서

AI Hub 데이터는 **각자 본인 계정으로** 받아 저장소 루트의 `data/aihub/`에 둡니다(`data/`는 커밋되지 않음).
다른 곳에 두었다면 `AIHUB_DIR`(압축 파일 폴더)과 `P_DATA_DIR`(결과 폴더) 환경 변수로 지정합니다.

```bash
pip install pandas==2.3.3 pyarrow==21.0.0 numpy==2.0.2
pip install matplotlib   # eda.py 차트용

python ai/collector/build_tables.py call119 healthqa   # M1에 필요한 두 데이터만 data/interim/*.parquet로
                                                      # (인자 없이 돌리면 의학지식 71875·71874까지 읽음 → M3용)
python ai/collector/remove_places.py      # → data/interim/call119_clean.parquet (약 3분)
python ai/collector/build_m1_dataset.py   # → data/processed/m1/*.parquet
```

M2 위험 변형·M3 근거 대조 쌍의 재료(의료진 답변 문장)는 이렇게 만듭니다.

```bash
pip install kiwipiepy==0.25.1
python ai/collector/build_answer_sentences.py   # → data/processed/answers/ (약 20분)
python ai/collector/count_sentence_dups.py      # → data/processed/answers/sentence_freq.parquet (약 2분)
```

M2 위험 변형의 재료(원본 정상 답변)를 고릅니다(약 20초). 11/28판부터 심뇌혈관 7개 질환 의료진 답변(43,655개)만 씁니다.

```bash
python ai/collector/select_m2_sources.py  # → data/interim/m2_source_answers.parquet, m2_answer_split.parquet, data/stats/stats_m2_sources.json
```

- 분할: 7개 질환 답변 전체(길이 제외 54개 뺀 43,601개)를 **답변 단위 무작위 8:1:1, 질환 층화**로 나눈다. 전체 분할은 `m2_answer_split.parquet`(답변 번호·질환·의도·묶음, 원문 없음)에 따로 두고, 근거 일치 라벨·질문 붙이기도 이 분할을 쓴다
- 종류별 답변 수(학습/검증/시험): 위험 4종류 각 1,440/180/180, 안전 2,400/300/300 (2026-11-28). 질환을 돌아가며 뽑아 질환마다 고르게(약물 오류만 후보가 적은 협심증·불안정형 협심증이 33·28개)
- 약물 오류 재료는 항혈소판제·항응고제(`ai/rules/display_rules.json`의 `scope.drug`, 병원에서만 쓰는 혈전용해제는 뺌)가 나오고 복용·중단 같은 말이 있는 답변. 응급 축소는 응급 안내('응급실·119·즉시')가 있는 답변
- 답변은 한 종류에만 들어가고, `answer_key`(split:file:순번)로 원래 답변을 찾을 수 있습니다. 문장 분리·변형은 다음 단계에서 합니다.

데이터 분석·동의어 사전(M3용)은 의학지식 데이터까지 표로 만든 뒤 돌립니다.

```bash
python ai/collector/build_tables.py            # 인자 없이 = 4종 모두
python ai/collector/eda.py                     # → data/stats/stats.json, ai/collector/figures/*.png
python ai/collector/build_disease_synonyms.py  # → data/stats/disease_synonyms.csv (약 3분, eda.py link 결과 필요)
```

- 쓰는 AI Hub 데이터: 초거대 AI 헬스케어 질의응답(71762), 필수의료·전문 의학지식(71875·71874), 119 지능형 신고접수(71768, 라벨링 데이터만)
- 결과 parquet에는 원문이 들어 있습니다. **커밋하지 말고**, 숫자만 담은 결과는 `data/stats/*.json`에 생깁니다.
- 기준선 점수는 [ai/training/M1기준선_설명.md](../training/M1기준선_설명.md)

실제 AI 답변(M2 시험지·위험 리포트 재료)은 팀이 쓴 질문 표로 모읍니다. 키는 `.env`의 `GEMINI_API_KEY`·`OPENAI_API_KEY`.

```bash
pip install requests python-dotenv
python ai/collector/collect_llm_answers.py run --provider fake --model fake --purpose dev --questions 질문.csv   # 키 없이 흐름 확인
python ai/collector/collect_llm_answers.py run --provider gemini --model <모델 ID> --purpose service --questions 질문.csv --samples 5 --limit 3
python ai/collector/collect_llm_answers.py status
python -m unittest discover -s ai/collector/tests -v   # 시험 (키·네트워크 필요 없음)
```
