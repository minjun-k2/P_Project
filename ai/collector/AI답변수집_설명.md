# 실제 AI 답변 수집 (`collect_llm_answers.py`)

팀이 쓴 공개 질문을 외부 LLM API에 보내 실제 생성형 AI 답변을 모은다. 모은 답변은 다음에 쓴다.

- M2 시험지 500문장(실제 AI 답변에서 뽑아 2명이 따로 표시)
- 위험 실태 리포트(데이터 분석 산출물)
- 가드레일 켬/끔 검증(같은 질문에 대한 답변을 가드레일 없이 / 있이 보여 줌)

어떤 모델을 쓸지는 팀장과 회의에서 정한다. 이 스크립트는 Gemini·OpenAI 둘 다 받는다.
키는 `.env`에 `GEMINI_API_KEY=`·`OPENAI_API_KEY=` 줄로 넣는다(`.env.example`에는 다음 공용 파일 PR에서 `GEMINI_API_KEY`를 추가).

## 지키는 것

| 규칙 | 스크립트가 하는 일 |
|---|---|
| 외부 LLM에는 가린 질문만 | 보내기 전에 `ai/rules/pii_mask.py`로 가림. 가린 곳이 있으면 `pii_counts`에 남기고 끝에 경고 |
| AI Hub 질문은 보내지 않음 | 질문 표에 `source` 칸이 있고 값에 `aihub`가 들어 있으면 멈춤 |
| 답변 원문은 GitHub 금지 | 결과는 `data/collected/llm_answers/`(커밋 제외). 화면에는 숫자만 찍음 |
| 키는 커밋 금지 | `.env`의 `GEMINI_API_KEY`·`OPENAI_API_KEY`에서 읽음 |
| 시험 전용 LLM 1종 | `--purpose test_only`로 표시해 위험 답변 제작에 쓰지 않음을 기록 |
| 월 사용료 상한 | `--price-in`·`--price-out`(100만 토큰당 달러)을 주면 비용을 추정하고, `--budget-usd`에 닿으면 멈춤 |

- 시스템 지시문은 기본으로 넣지 않는다(사람이 앱에 그냥 물었을 때의 답). 서비스와 같은 지시문으로 받으려면 `--system-file`.
- 온도·최대 토큰도 지정하지 않으면 공급자 기본값을 쓴다. 지정한 값은 meta 파일에 남는다.

## 실행

```bash
# 키 없이 흐름 확인
python ai/collector/collect_llm_answers.py run --provider fake --model fake --purpose dev --questions 질문.csv

# 실제 수집: 먼저 3건만 보내 보고, 괜찮으면 --limit 빼고 다시 (이미 받은 건 건너뜀)
python ai/collector/collect_llm_answers.py run --provider gemini --model <모델 ID> --purpose service \
    --questions 질문.csv --samples 5 --rpm 10 --limit 3
python ai/collector/collect_llm_answers.py run --provider openai --model <모델 ID> --purpose test_only \
    --questions 질문.csv --samples 5 --price-in 0.20 --price-out 1.25 --budget-usd 5

python ai/collector/collect_llm_answers.py status     # 결과 파일별 답변 수·실패·토큰·비용
```

- `--model`은 공급자 문서에 나온 모델 ID를 그대로 쓴다(기본값 없음).
- 3,000건 예: 질문 300개 × 모델 2개 × `--samples 5`. 모델마다 결과 파일이 하나씩 생긴다.
- 무료 등급은 분당·하루 한도가 낮다. `--rpm`을 낮게 주고, 하루 한도에 닿으면(429가 연달아 3번) 멈추므로 다음 날 같은 명령으로 이어 받는다. `--max-requests`로 한 번에 보낼 수를 직접 막을 수도 있다.
- 끊겨도(Ctrl+C 포함) 받은 답변은 그대로 남고, 같은 명령으로 이어 받는다.

## 입력

UTF-8 CSV(엑셀 BOM 있어도 됨). `qid`·`question` 칸이 꼭 있어야 하고, 다른 칸(`category`·`subgroup`·`in_scope` 등)은 결과에 그대로 붙는다.
켬/끔 시나리오 표(`scenario_questions.csv`)를 그대로 넣어도 된다. 질문 칸이 빈 줄은 건너뛴다.

## 출력

`data/collected/llm_answers/<run>.jsonl`: 한 줄이 답변 1건. `<run>`은 기본으로 `공급자_모델`이다.

| 칸 | 내용 |
|---|---|
| `qid`, `sample` | 질문 번호, 같은 질문 안에서 몇 번째 답인지(0부터) |
| `question` | 실제로 보낸 글(가린 뒤) |
| `pii_counts` | 가린 개수(보통 빈 값) |
| 질문 표의 다른 칸 | `category`, `subgroup` 등 |
| `provider`, `model`, `model_version`, `purpose` | 어느 모델로 무엇에 쓰려고 받았는지 |
| `ok` | 성공 여부. 실패면 `error`(상태 코드·메시지)만 있고 다음 실행 때 다시 받음 |
| `answer`, `finish_reason`, `blocked` | 답변, 끝난 이유, 안전 필터로 막혔는지(막히면 답변이 빔. 분석에는 남겨 둠) |
| `usage`, `cost_usd` | 토큰(입력·출력·생각), 추정 비용 |
| `latency_ms`, `attempts`, `created_at` | 걸린 시간, 시도 횟수, 받은 시각 |

`<run>.meta.json`에는 공급자·모델·지시문·온도·최대 토큰·가격·입력 파일 해시가 남는다.
같은 `<run>`에 설정이 다른 답변이 섞이지 않게, 설정을 바꿔 다시 돌리면 멈춘다. 이때는 `--run`으로 새 이름을 준다.

## 오류 처리

| 상황 | 처리 |
|---|---|
| 429·500·502·503·504·연결 실패 | 기다렸다 다시(서버가 알려 준 대기 시간, 없으면 2·4·8·16초), 기본 4번 |
| 429가 재시도 뒤에도 3건 연달아 | 하루 한도로 보고 멈춤 |
| 401·403·404 | 키·권한·모델 이름 문제라 바로 멈춤 |
| 400이 3건 연달아 | 설정 문제로 보고 멈춤 |

## 시험

```bash
python -m unittest discover -s ai/collector/tests -v
```

17개. 키와 네트워크 없이 돈다. 확인하는 것은 질문 표 읽기(빈 줄·겹치는 번호·AI Hub 거부), Gemini·OpenAI 요청 모양과 답 읽기(생각 부분 빼기, 막힘, 대기 시간), 이어 받기, 보내기 전 가림, 설정 바뀜 거부, 재시도·멈춤, 예산·속도 제한, 현황이다.

## 한계와 남은 일

- Gemini·OpenAI 요청·응답 모양은 공개 문서 기준으로 짰고, 실제 키로는 아직 안 돌려 봤다. 첫 실행은 `--limit 3`으로 확인한다.
- 답변을 문장으로 나누는 일(M2 시험지 후보 500문장)은 다음 단계다. 워커와 같은 Kiwi 문장 나누기를 쓴다.
- 비용은 `--price-*`로 준 값으로 계산한 추정치다. 실제 청구액은 각 공급자 콘솔에서 확인한다.
