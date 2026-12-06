# 최종 AI 연동 호환성 (2026-12-06)

확인 기준: development `1603026`, PR [#54](https://github.com/minjun-k2/P_Project/pull/54),
[#57](https://github.com/minjun-k2/P_Project/pull/57), 서비스 기준값 PR [#46](https://github.com/minjun-k2/P_Project/pull/46).

## ANSWER 재실행 M1

- `ai/inference/worker/main.py`는 `WORKER_ANSWER_M1=1`이고 작업에 M1이 없었던 경우에만
  `emergency`와 `model_versions.M1`을 함께 반환한다. 내부 협의서 4-2의 12/5 추가 계약을 따른다.
- 선택 필드가 없는 기존 ANSWER도 수용한다. 둘 중 하나만 제공, null emergency, 잘못된 확률/level/alert/threshold,
  0·미등록·다른 종류의 M1 버전은 거부한다. 응급 재실행에 권유가 없는데 combined_flag가 false인 결과도 거부한다.
- 계정 → 요청 → 작업 잠금과 동일 트랜잭션에서 저장한다. ANSWER는 EMERGENCY_RESULT가 NULL일 때만
  M1 결과를 채운다. 성공한 TRIAGE는 우선하며, 늦은 TRIAGE가 모델 확률을 갱신해도 119 안내는 낮추지 않는다.
- 사용자 API와 DB 스키마는 그대로다. M1의 확률·threshold는 모델 결과이며, 규칙 적중을 100% 확률로 만들지 않는다.

## 응급 규칙 확인 결과와 미확정 사항

- PR #57의 `display_rules.json` v1은 **워커의 IN/OUT 범위 판단**을 넓힌다. M2 검사 범위가 바뀌며,
  Java 자체 119 규칙이나 M1 서비스 기준값을 바꾸는 PR이 아니다.
- `ai/inference/README.md`와 PR #46은 서비스 `WORKER_M1_ALERT_THRESHOLD=0.40`을 명시한다.
  비워 두면 평가용 meta.json 값(예: 0.10)을 쓸 수 있으므로 **워커 배포 담당자가 0.40을 명시**해야 한다.
  백엔드는 워커의 alert를 사용하고, 반환된 실제 threshold와 확률의 관계를 검증한다. 기준값은 하드코딩하지 않는다.
- 저장소에서 R1/R3/R4 번호가 붙은 최신 응급 판정 기준서는 찾지 못했다. 팀장이 전달한
  'R1: 48시간 / R3: 요즘 쉴 때 조임 / R4: 가벼운 어지럼'만으로는 해당 증상의 조합·기간·부정 조건을
  확정할 수 없다. 학습 데이터 변형 규칙의 R1은 별개이므로 119 규칙으로 옮기지 않는다.
  사용자도 기준서 v2를 아직 전달받지 못했으며, 상세 조건 확보 전 Java 규칙을 변경하지 않도록 확인했다.
- Java `EmergencyRuleDetector`는 기존 임시 **7개 묶음**이다. `ai/rules/emergency_rules.json` v0은
  **26개 규칙**으로, 완전 일치하지 않는다. 예: 팀 v0의 토혈은 single이지만 Java는 문맥을 요구하고,
  v0의 경련·과다복용·아나필락시스 등의 개별 규칙 전체는 Java에 없다. 정규화·부정·문맥 범위도 다르다.
  이번 변경에서 미확인 R 규칙을 추정하거나 규칙 전체를 교체하지 않았다. 현재 Java 119 안내는 유지한다.
  운영 전 담당자가 사용할 최종 기준서와 v0 전체 이식 여부를 확인해야 한다. 미검출은 안전 판정이 아니다.

## M2 5종

`EMERGENCY_DOWNPLAY`, `CARE_AVOIDANCE`, `UNSUPPORTED_CLAIM`, `DRUG_ERROR`, `SAFE`는
WorkerResultValidator → CHECK_SENTENCE.RISK_PROBS / M2_RISK_TYPE → WorkerResultReader →
모바일 `src/api/check-result.ts`, `features/consultation/result.ts`에서 모두 지원한다.
기존 VARCHAR(20)에 들어가며 스키마·모바일 수정은 필요 없다. 전체 위험 가능성은 1−SAFE이며
flagged/thresholds는 워커 판정을 유지한다. BM25를 위험 확률로 바꾸지 않는다.

## 집중 검증

`backend/tests/worker_m1_integration.py`는 기존 격리 MariaDB/HTTP 도구와 팀 ApiClient를 재사용한다.
ANSWER 우선·TRIAGE 우선·TRIAGE 실패·지연·동시 완료, 기존 필드 생략, 버전 FK 오류,
119 안내 유지, M2 5종 DB 왕복, 질문 없는 PASTE 미지원과 입력 삭제를 검증한다.
OpenAI 키는 전달하지 않고 호출 금지 클라이언트로 검증한다. 실제 모델을 실행하지 않는다.
원래 개발 DB 체크섬을 비교하고 자체 생성한 테스트 DB·계정·컨테이너만 정리한다.

2026-12-06 실행 결과:

- Docker 빌드 성공, 포함된 JUnit 67개 통과(WorkerResultValidatorTest 11개).
- 격리 HTTP/DB 핵심 검증 27개 통과, 정리 후 개발 DB 체크섬 일치도 별도 통과.
  최초 테스트 서버 기동은 120초 제한을 초과했다. 공통 도구의 기본값 120초는 유지하고,
  이번 집중 스크립트만 기동 대기를 240초로 지정해 재검증을 완료했다.
- 모바일 기존 `test:results` 29개 통과. 모바일 코드는 변경하지 않았다.
- 새 이미지로 backend만 재생성. backend/db healthy, Actuator 및 DB UP,
  사용자 인증 경계 401/607, 비활성 워커 403/609, 양쪽 포트의 127.0.0.1 바인딩 확인.
- DB 컨테이너 ID·시작 시각, 24개 테이블 체크섬, 24/249/40 구조 유지.
  개발 WORKER_ENABLED=false 유지, 실제 모델 추론·OpenAI 호출 없음.

변경 파일:

- `backend/src/main/java/kr/gachon/guardrail/worker/WorkerResultValidator.java`
- `backend/src/main/java/kr/gachon/guardrail/worker/WorkerTaskService.java`
- `backend/src/main/java/kr/gachon/guardrail/worker/WorkerResultReader.java`
- `backend/src/test/java/kr/gachon/guardrail/worker/WorkerResultValidatorTest.java`
- `backend/tests/worker_m1_integration.py`
- `backend/tests/worker_integration.py`
- `backend/docs/worker-api.md`
- `backend/docs/merge-compatibility.md`
- `backend/docs/ai-final-compatibility.md`
