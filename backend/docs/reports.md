# 사용자 신고 API (MVP)

설계서 138쪽·196~197쪽·236쪽·241쪽의 4개 신고 유형과 REPORT/REPORT_REVIEW 계약을 따른다.
기존 GET /api/checks/{checkId}, 상담/붙여넣기 검사 및 기존 삭제·탈퇴 정책을 사용한다.
신고 등록은 설계서 예시의 HTTP/result_code 201을 사용한다(표의 일반 성공 코드 설명과 다름).

## 공개 API

모든 경로는 USER 역할의 기존 JWT Access Token이 필요하다. 응답은 Cache-Control: no-store다.

| Method | 경로 | 요청/응답 |
| --- | --- | --- |
| POST | /api/reports | check_id, sentence_index?, type, content? → 201/접수, report_id(R-숫자) |
| GET | /api/users/me/reports?page=0&size=20 | reports[], page, size, total. size 1~100, 최근 접수순 |
| GET | /api/users/me/reports/{reportId} | report. 본인의 신고만 조회 |
| GET | /api/checks/{checkId}/report-targets | 실제 신고 가능 대상·유형·근거 번호와 설명 저장 가능 여부 |

마지막 두 조회 API는 설계서에 없는 상세 조회·대상 확인을 위한 최소 확장이다.
수정·취소·삭제 API는 설계서에 없으므로 제공하지 않는다. 관리자 API는 구현하지 않는다.

```json
{"check_id":"C-example","sentence_index":0,"type":"EVIDENCE_ERROR","content":"가상의 신고 설명"}
```

```json
{"result_code":201,"result_msg":"접수","report_id":"R-1042"}
```

접수 입력은 위 4개 필드만 허용한다. 사용자·상태·모델·판정·검수 필드는 서버가 결정한다.
check_id는 영문/숫자/_/- 1~20자, sentence_index는 생략/NULL(전체) 또는 0~32767 정수다.
설명은 선택이며 입력·마스킹 결과 모두 Unicode 코드 포인트 500자 이하여야 한다.
존재하지 않는 근거 ID를 끼워 넣거나 별도 evidence_id를 전송하면 400/601이다.
현재 계약/스키마에는 개별 근거 식별자 저장 칸이 없어 **전체 답변 또는 문장에 연결된 근거 묶음**을 신고한다.
report-targets는 해당 검사에 실제 저장된 CHECK_EVIDENCE.EVIDENCE_ID만 반환한다.
개별 근거 하나를 독립적으로 신고하려면 향후 계약과 저장 방식을 합의해야 한다.

report-targets 예시 구조:

```json
{"result_code":200,"result_msg":"OK","check_id":"C-example","source_type":"PASTE",
 "session_title":"외부 AI 답변 검사","content_allowed":true,
 "targets":[{"sentence_index":null,"label":"답변 전체 · 응급 안내",
             "types":["EMERGENCY_MISS"],"evidence_ids":[]}]}
```

## 검증과 중복 정책

- CHAT·PASTE 검사만 지원한다. 검사 소유자는 CHECK_REQUEST.USER_ID로 확인한다. 타인/삭제된 검사는 403/609다.
- FALSE_ALARM(잘못된 경고)·MISSED_RISK(놓친 위험)는 실제 M1 또는 완료된 범위 IN의 M2 판정이 있을 때 허용한다.
- EVIDENCE_ERROR는 완료된 범위 IN의 실제 근거 판정/근거 항목이 있는 전체 답변 또는 문장에서 허용한다.
- EMERGENCY_MISS(응급 안내 누락)는 전체 결과에서 미검사·실패 상태에도 허용한다.
  완료된 범위 IN의 실제 문장도 대상으로 선택할 수 있다. OUT에서 존재하지 않는 M2 판정을 만들지 않는다.
- 실제 검사가 없는 상태의 일반 판정/근거 신고 허용 기준은 설계서에 없으므로 위 보수적 제한을 적용한다.
  임의의 모델 확률·라벨·응급 판단을 생성하지 않는다. target 조회와 접수 시 같은 서버 로직으로 재검증한다.
- (신고자, 검사, 문장 순번[NULL=전체], 유형)이 같으면 상태·설명이 달라도 409/618이다.
  계정 → 검사 순서의 트랜잭션 잠금으로 동시 접수를 직렬화한다. 기존 스키마에 UNIQUE나 FK를 추가하지 않는다.
- REPORT.SENTENCE_INDEX에는 실제 문장 FK가 없으므로 서비스가 CHECK_SENTENCE 존재와 허용 유형을 검증한다.

오류는 기존 400/601, 401/607, 403/609, 404/610, 403/617과 신규 409/618
`같은 문장에 같은 유형으로 이미 신고함`을 사용한다. 내부 SQL·입력 원문·인증정보는 응답/로그에 내보내지 않는다.

## 저장·검수 상태

REPORT에는 본인 ID, 검사/문장 ID, 유형, 마스킹 설명, 실제 모델 라벨 스냅샷(있는 경우), PENDING과 시각만 쓴다.
신고 등록은 CHECK_REQUEST/CHECK_SENTENCE/CHECK_EVIDENCE/REPORT_REVIEW와 학습·운영 테이블을 변경하지 않는다.
문장 신고는 통합 M2를 대상으로 하며 위험 유형/근거 verdict를 실제 컬럼에서 읽는다.
전체 응급 신고는 M1 결과가 존재하면 해당 모델/원래 level을 기록한다. 여러 모델이 섞인 전체 판정 신고는
하나를 추정하지 않고 TARGET_MODEL/ORIGINAL_LABEL을 NULL로 둔다.

목록·상세 report 필드:
report_id, check_id, sentence_index, type, content, status, session_title, source_type,
target_deleted, target_model, original_label, created_at, review.
review는 실제 REPORT_REVIEW가 없으면 NULL, 있으면 decision(ACCEPT/REJECT)·reviewed_at만 제공한다.
관리자 메모·정답 라벨·검수자·데이터셋 ID는 사용자에게 제공하지 않는다.
STATUS는 REPORT의 PENDING/ACCEPTED/REJECTED를 그대로 반환한다. ‘검토 중’·‘학습 반영 완료’를 가정하지 않는다.
모바일은 PENDING=접수, ACCEPTED/REJECTED=처리 완료(채택/기각)로 표시한다.
관리자는 향후 검수 저장 시 REPORT_REVIEW와 REPORT.STATUS를 한 트랜잭션으로 갱신해야 한다.

현재 관리자 웹에는 신고 목록/검수 화면·타입이 없으며 관리자 신고 API도 아직 차단되어 있다.
기존 MLOps dashboard의 reports_pending은 REPORT_REVIEW가 없는 신고 수이므로 그대로 호환된다.
본 작업은 관리자 검수·데이터셋 병합·자동 재학습을 추가하지 않는다.

## 개인정보와 삭제

- 기존 TextMasker를 사용한다. 실패·길이 초과 시 400/601로 신고 전체를 거부하며 원문 fallback/잘라내기를 하지 않는다.
- 저장 미동의 사용자의 **별도 신고 설명 수집 동의가 설계에 없다.** 현재는 대상·유형 등 메타데이터만 접수하고
  비어 있지 않은 content를 거부한다. 모바일도 설명 입력을 비활성화한다. 별도 동의 계약은 미확정이다.
- 저장 동의 사용자가 직접 입력한 신고 설명만 마스킹해 저장한다. 상담/붙여넣기 원문이나 임시 답변을 복사하지 않는다.
- 저장 동의를 끄면 이후 추가 설명 저장을 막지만 기존 동의하에 저장한 설명은 유지한다(기존 상담 기록 정책과 같음).
- 기존 기록 삭제 로직은 REPORT.CONTENT·REPORT_REVIEW.MEMO와 상담 텍스트를 비우고 검사와 사용자 연결을 해제한다.
  REPORT/REPORT_REVIEW와 숫자 판정은 남으며 신고자는 본인 신고 상태를 계속 조회할 수 있다.
  삭제된 검사 제목/내용은 반환하지 않고 target_deleted=true로 표시한다. 늦은 워커 결과로 원문을 복원하지 않는다.
- 비저장 상담 후 동의를 켜서 신고 설명을 입력하는 경우도 있다. 전체 상담 삭제 시 세션 없는 구형/워커 검사까지
  신고 설명·검수 메모·검사 자유문구를 비우도록 cancelUnsaved를 보완했다. PASTE 기록은 이 정리에서 제외한다.
- 회원 탈퇴는 기존 로직대로 REPORT.USER_ID·CONTENT를 NULL로 하고 검수 메모도 제거한다.
- 비저장/삭제된 검사에는 관리자 검수에 필요한 원문이 없을 수 있다. 원문을 소급 보관하거나 복원하지 않는다.
- **신고 보관 기간·자동 파기 기준은 미확정이다.** 기존 비식별 보존 흐름을 유지하며 새로운 영구 보존 정책을 정하지 않는다.
  설명 수집 동의, 보관 기간, 삭제된/비저장 신고의 검수 처리 기준은 팀 합의가 필요하다.

## 모바일

Figma GuardRail v2의 U14(108:334), U18(108:500)을 읽기 전용 확인했다.
U14의 바텀시트·4개 선택 항목·선택 설명·접수 버튼과 U18의 제목/상태/유형·날짜/설명 카드를 기존 토큰으로 구현한다.
실제 신고 대상 선택·수집 제한 안내·오류·빈 목록·상세/재조회는 실제 API 기능에 맞춰 추가한다.
상담/붙여넣기 공통 ChatTurnView에서 진입하고, 메뉴와 설정에서 같은 신고 내역 화면으로 이동한다.
신고 창에도 기존 응급 안내·119 전화 기능을 유지한다. 확률·의료 답변·가짜 처리 상태를 하드코딩하지 않는다.
POST 중 중복 제출을 막고, 네트워크 결과가 불확실하면 자동 재시도하지 않고 본인 신고 내역 확인을 안내한다.
화면 이탈·백그라운드에서 조회를 취소하며 신고 설명은 메모리에서만 편집한다.

## 검증

```bash
DOCKER_BUILDKIT=0 docker build --target build --memory=768m --memory-swap=768m \
  --cpu-period=100000 --cpu-quota=100000 --tag guardrail-backend:worker-build backend
python3 -B backend/tests/reports_integration.py
python3 -B backend/tests/paste_integration.py
python3 -B backend/tests/worker_integration.py
python3 -B backend/tests/mlops_integration.py
cd frontend/app
npm run typecheck
npm run test:reports
node --experimental-transform-types --test tests/*.test.mjs
CI=1 EXPO_NO_TELEMETRY=1 NODE_OPTIONS=--max-old-space-size=768 npm run export:mobile
```

격리 검증 DB·계정·컨테이너에만 가상 자료를 넣고 종료 시 정리한다. 관리자 상태 변경도 검증 DB의 모의 트랜잭션이다.
실제 관리자 API 구현이나 개발 DB 신고 생성이 아니다. 테스트 전후 개발 DB 체크섬을 비교한다.
OpenAI는 실제 HTTP를 호출하지 않는 기존 테스트 클라이언트만 사용하며 실제 모델은 실행하지 않는다.

### 실행 결과 (2026-12-04)

| 검증 | 결과 |
| --- | --- |
| Gradle test / bootJar | 성공, 단위 테스트 62개(기존 55 + 신고 7) |
| 격리 MariaDB 신고 API | 46개 항목 통과. 동시 중복·실제 검수 상태·삭제/탈퇴·동의 변경 후 세션 없는 상담 정리 포함 |
| 기존 인증 / 상담 / 붙여넣기 | 각각 70 / 68 / 40개 항목 통과 |
| 기존 워커 / MLOps | 각각 49 / 24개 항목 통과 |
| 모바일 타입 / 테스트 | 타입 오류 없음, 107개(기존 92 + 신고 15) 통과 |
| Android / iOS | 두 플랫폼 Hermes 번들 생성 성공 |
| Docker | 새 이미지로 backend만 재생성, backend/db healthy, Actuator/db UP |
| 개발 DB | 전체 테이블 체크섬·DB 컨테이너 동일. 24개 테이블 / 249개 컬럼 / 40개 FK 유지 |

개발 DB에 테스트 사용자/신고를 생성하지 않았다. 격리 DB·계정·컨테이너는 정리했다.
신규 공개 API 4개의 비인증 요청은 실행 중인 새 컨테이너에서도 401/607로 차단됐다.
WORKER_ENABLED=false, OpenAI 키 미설정과 기존 localhost 포트 바인딩을 유지했다.
실제 모델 추론·OpenAI 호출·스마트폰 UI 검증은 수행하지 않았다.

같은 설정으로 다시 빌드/기동할 때 프로젝트 루트에서 실행한다. DB 서비스는 재생성하지 않는다.

```bash
DOCKER_BUILDKIT=0 docker build --memory=768m --memory-swap=768m \
  --cpu-period=100000 --cpu-quota=100000 --tag guardrail-backend:local backend
WORKER_ENABLED=false docker compose --env-file /home/hyungjin/P_Project/.env \
  -f /home/hyungjin/P_Project/infra/docker-compose.yml \
  up -d --no-deps --no-build --force-recreate backend
curl --fail --silent http://127.0.0.1:38080/actuator/health
```

실기기에서는 상담/붙여넣기의 신고 창, 대상 선택, 키보드·스크롤, 응급 안내/119 버튼,
접수 후 내역/상세 이동, 저장 미동의 제한, 네트워크 오류 후 재전송 방지 등을 확인해야 한다.
현재 개발 환경에서는 실제 검사 판정이 없어 일반 판정·근거 신고 유형이 비활성화될 수 있다.
모델 연결 후 실제 IN/OUT·문장·근거가 반환될 때 서버가 제공하는 신고 가능 대상을 추가 확인한다.
