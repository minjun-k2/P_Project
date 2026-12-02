# 수동 DB 마이그레이션

MariaDB 10.11에서 버전 SQL을 명시적으로 실행한다. Flyway/Liquibase는 사용하지 않으며
`spring.sql.init.mode=never`, `ddl-auto=validate`를 유지한다. 앱 시작으로 SQL이 실행되지 않는다.

## 20261202_01 — AI 워커 결과 저장

- 신규 DB: `backend/src/main/resources/schema.sql` (24개 테이블, 249개 컬럼, 40개 FK).
- 기존 DB: `backend/db/migrations/20261202_01_ai_worker_result_storage.sql`.
- 조회 전용 진행 확인: `backend/db/migrations/20261202_01_verify.sql`.
- 변경 전 기준: 24개 테이블, 238개 컬럼, 40개 FK. 이미 일부 적용된 경우도 지원한다.
- 11개 신규 컬럼은 NULL 허용이며 기존 행을 채우지 않는다. 기존 PAYLOAD도 변경하지 않는다.
- 기존 컬럼/PK/FK/인덱스, FINAL_GRADE/DEPARTMENT/M3_VERSION_ID를 삭제하지 않는다.

저장 필드명은 백엔드 내부 잠정 합의안이다. 워커 JSON과 공개 API 계약을 변경하지 않는다.
EMERGENCY_RESULT는 M1의 level/probs/alert/threshold, RULE_HIT는 서버의 응급 규칙 결과,
RISK_THRESHOLDS는 ANSWER에 적용한 위험 4종의 기준값을 위한 공간이다.
RESULT_META는 입력 PAYLOAD와 별도로 처리 사유/오류 코드/처리 시간 등을 보관할 공간이다.
이번 변경은 저장 공간만 추가한다. 실제 필드 기록과 작업 완료 후 PAYLOAD 폐기는 후속 구현이다.
RESULT_META에 질문·답변·외부 예외 원문을 복제해서는 안 된다.

## 기존 DB 적용

프로젝트 루트에서 실행한다. 실제 비밀번호는 컨테이너 환경변수로만 전달한다.
대상이 다른 팀원의 컨테이너라면 컨테이너명과 선택 DB만 해당 환경에 맞춘다.

```bash
cd /home/hyungjin/P_Project

# 16개 대상 항목과 현재 개수 확인. 이 명령은 조회만 수행한다.
docker exec -i guardrail-db sh -c \
  'MYSQL_PWD="$MARIADB_ROOT_PASSWORD" exec mariadb --user=root --default-character-set=utf8mb4 --database=guardrail' \
  < backend/db/migrations/20261202_01_verify.sql
```

1. 쓰기 요청과 다른 DDL 작업을 중지하고 현재 `@@GLOBAL.read_only` 값을 기록한다.
   이 프로젝트의 API 쓰기 제어는 `docker stop --time 30 guardrail-backend`로 한다.
2. 이 프로젝트 전용 DB 인스턴스에서 root로 `SET GLOBAL read_only=ON`을 적용한다.
   일반 DB 계정의 쓰기를 차단하지만 관리자 계정은 우회할 수 있으므로 다른 관리자 작업도 중지한다.
3. 24개 테이블의 실제 구조와 데이터를 Git 밖에 백업한다. 디렉터리는 700, 파일은 600으로 제한한다.
   백업에는 비밀번호 해시·토큰 해시·개인 상담 데이터가 있을 수 있으므로 내용을 출력하거나 Git에 넣지 않는다.
4. 백업을 별도 DB에 복원해 원본 구조와 행 수·기존 컬럼 데이터 지문을 비교한다.
   TRAINING_JOB↔MODEL_VERSION 순환 FK는 테이블/데이터 적재 후 해당 FK를 추가한다.
   외래키 검사를 끄지 않으며, 일반 dump에 검사 비활성화 구문이 있다면 그대로 복원하지 않는다.
5. 복원 DB에 버전 SQL을 적용하고 진행 확인 SQL의 16개 항목이 모두 APPLIED인지 확인한다.
   검증에 실패하면 개발 DB에 적용하지 않는다.
6. 개발 DB에 아래 SQL을 적용하고 같은 검사를 수행한다.

```bash
docker exec -i guardrail-db sh -c \
  'MYSQL_PWD="$MARIADB_ROOT_PASSWORD" exec mariadb --user=root --default-character-set=utf8mb4 --database=guardrail' \
  < backend/db/migrations/20261202_01_ai_worker_result_storage.sql

docker exec -i guardrail-db sh -c \
  'MYSQL_PWD="$MARIADB_ROOT_PASSWORD" exec mariadb --user=root --default-character-set=utf8mb4 --database=guardrail' \
  < backend/db/migrations/20261202_01_verify.sql
```

`--force`를 추가하지 않는다. 사전 검사 실패 후 ALTER 실행을 계속해서는 안 된다.
사전 검사는 기존 5개 컬럼의 타입·기본값·정렬 규칙·주석·추가 속성과 이미 추가된 컬럼을 확인한다.
이 저장소 기준과 다른 주석/기본값/속성이 있으면 임의로 지우지 않고 중단한다.

7. 24 / 249 / 40, 기존 행 수와 기존 컬럼 데이터, 신규 컬럼의 기존 행 NULL 상태를 확인한다.
8. `read_only`를 **작업 전 값**으로 돌린 뒤 `docker start guardrail-backend`로 원래 컨테이너를 시작한다.
   다른 프로젝트 컨테이너, DB 볼륨, Compose 설정은 변경하지 않는다.

## 중복·부분 적용

- 진행 확인의 APPLIED: 목표 타입·NULL·기본값·주석·정렬 규칙·JSON_VALID 제약이 일치함.
- PENDING: 아직 없는 신규 컬럼 또는 변경 전 컬럼. 버전 SQL 전체를 다시 실행해 이어갈 수 있다.
- UNEXPECTED: 예상하지 않은 상태. SHOW CREATE TABLE로 원인을 확인하고 전체 SQL을 강행하지 않는다.
- 모두 APPLIED이면 재실행할 필요가 없다. 재실행해도 ADD COLUMN IF NOT EXISTS가 기존 컬럼을 건너뛰고
  같은 MODIFY 정의가 적용되어 기존 값을 변경하지 않는다. 중복 컬럼 안내는 정상이다.
- 버전 SQL은 20261202_01 전후 스키마만 허용한다. 후속 마이그레이션으로 다른 컬럼이 추가된 DB에
  과거 버전 SQL을 강제로 재적용하지 않는다.

## 신규 DB 구축

빈 `guardrail` DB와 애플리케이션 계정은 기존 Compose의 MariaDB 초기화 설정을 이용한다.
기존 볼륨이 있는 환경에서 볼륨 삭제로 초기화하지 않는다.

```bash
docker exec -i guardrail-db sh -c \
  'MYSQL_PWD="$MARIADB_ROOT_PASSWORD" exec mariadb --user=root --default-character-set=utf8mb4 --database=guardrail' \
  < backend/src/main/resources/schema.sql

docker exec -i guardrail-db sh -c \
  'MYSQL_PWD="$MARIADB_ROOT_PASSWORD" exec mariadb --user=root --default-character-set=utf8mb4 --database=guardrail' \
  < backend/db/migrations/20261202_01_verify.sql
```

schema.sql은 `USE guardrail`을 포함하고 최초 1회만 적용하는 파일이다. 이미 테이블이 있는 DB에 재실행하지 않는다.
격리된 신규 구축 검증에서는 입력 스트림의 이 USE 한 곳만 검증 DB 이름으로 바꾼다.

## 복구

ALTER TABLE은 암묵적으로 커밋되므로 여러 ALTER를 ROLLBACK으로 되돌릴 수 없다.
실패 시 쓰기 중지 상태에서 진행 확인 SQL로 부분 적용 여부를 확인한다.
PENDING만 남았다면 원인을 해결한 후 같은 버전 SQL로 전진 복구한다.
신규 컬럼을 DROP하거나 SIMILARITY를 좁혀 되돌리지 않는다.

데이터 복원이 필요하면 검증된 백업을 **새 빈 복구 DB**에 복원한다. 기존 guardrail 테이블에
백업을 덧씌우거나 기존 DB를 삭제하지 않는다. 복구 DB의 지문·FK·접속 권한을 검증한 뒤
DB_URL 전환 등 복구 절차를 결정한다. 전체 복원 전 쓰기를 재개하지 않는다.

이번 로컬 실행의 백업은 다음 디렉터리에 보관했다(UTC 타임스탬프).

`/home/hyungjin/guardrail-backups/20261202T143456Z_20261202_01_c9ea5ee8/`

- `guardrail_before.sql`: DB 선택 구문과 삭제 구문 없이 복원 가능한 구조+데이터 백업.
- `schema_before.sql`, `data_before.sql`: 구조·데이터 분리본.
- `guardrail_before.sql.sha256`: 백업 파일 무결성 지문.
- `baseline.json`: 변경 전 구조와 기존 컬럼별 행 인코딩으로 계산한 테이블 지문(원문 미포함).
- `execution.json`: 실행·검증·유지보수 상태 기록.

다른 팀원은 이 백업을 자기 DB의 백업으로 대신 사용하지 말고 각자 데이터의 백업과 복원 검증을 수행한다.

## 검증

```bash
python3 -B backend/tests/auth_integration.py
python3 -B backend/tests/consultation_integration.py
git diff --check
```

통합 테스트는 가상 계정·지정된 테스트 행만 사용하고 finally에서 정리한다. 두 테스트는 전체 테이블
체크섬을 비교하므로 동시에 실행하지 않는다. 상담 통합 테스트는 외부 LLM 미설정 환경에서만 실행한다.
OPENAI_API_KEY와 OPENAI_MODEL이 모두 설정된 환경에서 그대로 실행하면 외부 호출이 발생할 수 있다.
이번 실행에서는 외부 LLM 비활성 상태를 확인했다.

타입 검증은 격리 DB에서 수행했다: OUT 문장의 NULL, 신규 JSON 4개 컬럼의 유효/잘못된 JSON,
실제 SIMILARITY 컬럼에서 복제한 임시 컬럼의 BM25 21.4 저장을 확인했다.
가짜 모델·근거를 등록하지 않기 위해 CHECK_EVIDENCE에 가짜 FK를 가진 행은 넣지 않았다.
복원 후 마이그레이션, 동일 SQL 재적용, CHECK_REQUEST만 먼저 적용한 부분 상태의 재개,
신규 schema.sql과 업그레이드 DB의 구조 일치를 검증했다.
