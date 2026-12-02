# backend

API 서버: Spring Boot **3.3.13**, Java **17**, Gradle Wrapper **8.14.3**, MariaDB **10.11**.
설계서 272쪽의 Spring Boot 3.3·Java 17·Gradle 8과 278쪽의 `kr.gachon.guardrail` 패키지를 따른다.
3.3.13은 설계서에 지정된 3.3 계열의 마지막 공개 패치다.

## 빌드 및 실행

호스트에 Java·Gradle을 설치하지 않고 Docker에서 빌드한다.
이 VM에는 Buildx가 없어 현재 Docker Engine에서 지원하는 기존 빌더를 명령 단위로 사용한다.
빌드 컨테이너는 768MiB·CPU 1코어, Gradle은 힙 256MiB·작업자 1개로 제한한다.
이미지 빌드에서 전처리 단위 테스트 후 `bootJar`를 만든다. 테스트 JVM은 힙 128MiB·동시 실행 1개다.

```bash
DOCKER_BUILDKIT=0 docker build \
  --memory=768m --memory-swap=768m \
  --cpu-period=100000 --cpu-quota=100000 \
  --tag guardrail-backend:local /home/hyungjin/P_Project/backend

docker compose --project-name guardrail \
  --env-file /home/hyungjin/P_Project/.env \
  -f /home/hyungjin/P_Project/infra/docker-compose.yml config --quiet

# 기존 DB가 healthy인 상태에서 백엔드만 시작하거나 교체한다.
docker compose --project-name guardrail \
  --env-file /home/hyungjin/P_Project/.env \
  -f /home/hyungjin/P_Project/infra/docker-compose.yml up -d --no-deps --no-build backend
```

Compose 서비스는 `backend`, 이미지 태그는 `guardrail-backend:local`, 컨테이너명은
`guardrail-backend`다. 전체 Compose를 시작할 때는 `db`의 healthcheck 통과를 기다린다.
위 명령의 `--no-deps`는 이미 실행 중인 DB를 유지하면서 백엔드만 시작할 때 사용한다.

## 설정

- 루트 `.env`의 `DB_USERNAME`, `DB_PASSWORD`를 Compose가 전달한다.
- 컨테이너의 `DB_URL`은 `jdbc:mariadb://db:3306/guardrail`로 설정한다.
  루트 `.env`에 있는 호스트용 DB URL은 변경하지 않는다.
- 호스트 접속 주소는 `http://127.0.0.1:38080`, 컨테이너 내부 포트는 `8080`이다.
- 실행 컨테이너는 메모리 512MiB·CPU 1코어, JVM 힙은 최대 256MiB다.
  Hikari 최대 연결 수는 3개, Tomcat 최대 스레드는 20개다.
- JPA는 `ddl-auto: validate`, `open-in-view: false`이며 SQL 초기화는 `never`다.
  기존 `schema.sql`은 애플리케이션 시작 시 실행되지 않는다.
- `USERS`의 15개 컬럼은 JPA에 명시적으로 매핑하며, 대소문자를 유지하는 물리 이름 전략을 쓴다.
  나머지 23개 테이블 전체의 엔티티 매핑은 후속 기능 개발 범위다.

## DB 스키마 및 마이그레이션

현재 스키마는 24개 테이블·249개 컬럼·40개 FK다. 신규 DB는 `src/main/resources/schema.sql`,
기존 DB는 `db/migrations/20261202_01_ai_worker_result_storage.sql`을 사용한다.
백업·격리 복원 검증·적용·부분 적용 확인·복구는 [DB 마이그레이션 안내](docs/database-migrations.md)를 따른다.
애플리케이션 시작 시 SQL을 자동 실행하지 않으며 Flyway/Liquibase 의존성은 추가하지 않는다.

## 상태 확인과 접근 정책

```bash
docker compose --project-name guardrail \
  --env-file /home/hyungjin/P_Project/.env \
  -f /home/hyungjin/P_Project/infra/docker-compose.yml ps

curl --fail --silent --show-error http://127.0.0.1:38080/actuator/health

# 미구현 API에 인증 없이 접근하면 401/607이어야 한다.
curl --silent --output /dev/null --write-out '%{http_code}\n' \
  http://127.0.0.1:38080/api/checks
```

Health 응답의 전체 `status`와 `components.db.status`가 `UP`인지 확인한다.
DB 제품명·접속 정보 등 health 상세 값은 공개하지 않는다.
기본 로그인 화면·HTTP Basic·임시 사용자 자동 생성은 사용하지 않는다.

## 회원·인증 API

설계서 122~127, 182~190, 230쪽과 관리자 규칙(19, 117, 145~146, 206쪽)을 따른다.
요청 필드명은 snake_case이며, 알 수 없는 JSON 필드와 중복 JSON 키는 거절한다.
업무 응답에는 `result_code`와 `result_msg`를 포함한다. 오류에는 내부 예외나 입력 원문을 담지 않는다.

| Method | 경로 | 인증 |
|---|---|---|
| GET | `/api/users/login-id-availability?login_id=...` | 없음 |
| POST | `/api/users` | 없음, 성공 201 |
| POST | `/api/auth/tokens` | 아이디·비밀번호 |
| PUT | `/api/auth/tokens` | 본문의 Refresh Token |
| DELETE | `/api/auth/tokens` | Bearer Access Token |
| GET / PUT / DELETE | `/api/users/me` | Bearer Access Token |
| PUT | `/api/users/me/password` | Bearer Access Token |

- 공개 가입은 항상 USER다. `role`을 비롯한 임의 필드는 601로 거절한다.
- 필수 동의 4종을 검증하고, 로그인 아이디 중복은 DB UNIQUE 제약으로 처리한다.
- 일반 비밀번호는 영문·숫자·ASCII 기호 중 2종 이상, 8~20자다.
  관리자는 10자 이상·3종 모두 필요하다. 명세에 관리자 상한은 없어 BCrypt 한계인 72바이트를 적용한다.
  공백과 ASCII 범위 밖의 비밀번호는 허용하지 않는다.
- JWT 라이브러리는 JJWT 0.13.0이며 HS256·발급자·용도·발급/만료 시각을 검증한다.
  Access Token은 30분, 서명된 Refresh Token은 14일이다.
- JWT 키는 루트 `.env`의 `JWT_SECRET`에 Base64로 인코딩한 32바이트 이상의 난수를 사용한다.
  Compose가 백엔드에만 전달하며 소스나 빌드 이미지에 포함하지 않는다.
- DB에는 Refresh Token의 SHA-256만 저장한다. Access Token은 해당 해시에 연결하며,
  매 요청 DB의 현재 해시·상태·역할을 확인한다. HTTP 세션과 인증 쿠키는 사용하지 않는다.
- 로그인·재발급·회원 변경은 회원 행 잠금으로 직렬화한다. 보호 작업은 잠금 획득 후에도
  토큰을 다시 확인한다. 605/606 예외에도 실패 횟수·10분 잠금은 커밋한다.
- 재발급은 두 토큰을 교체한다. 재로그인·재발급·로그아웃·비밀번호 변경·탈퇴 시
  이전 Access/Refresh Token을 모두 무효화한다. 마지막 로그인 기기만 유지한다.
- 필수 인증 누락은 401/607, 권한 부족은 403/609다.
  관리자 경로는 ADMIN, 업체 경로는 COMPANY 경계를 선언하되 미구현 기능은 모두 차단한다.
  API 키·내부 워커 인증도 아직 차단한다. 기존 GET health는 공개 상태를 유지한다.
- 저장 동의를 끄면 동의 시각을 기록하며 기존 상담은 유지한다.
- 탈퇴는 USER만 지원한다. 계정은 WITHDRAWN으로 남겨 아이디 재사용을 막고,
  닉네임·인증 정보·상담 대화·메시지를 정리한다. 검사/신고의 회원 참조를 NULL로 바꾸고,
  메시지 FK·질문/답변·작업 payload·신고/검수 자유문구를 제거한다.
  검사 결과·신고·근거 관계는 유지하며 대기 중인 검사는 FAILED/UNCHECKED로 끝낸다.
  ADMIN/COMPANY/REVIEWER 탈퇴는 별도 참조 정책 합의 전까지 403/609로 차단한다.

## 실제 컨테이너 인증 검증

```bash
python3 -B /home/hyungjin/P_Project/backend/tests/auth_integration.py
```

추가 Python 패키지 없이 실행한다. 실행 중인 백엔드와 DB 및 읽기 가능한 로컬 `.env`가 필요하다.
무작위 접두어를 가진 임시 계정과 비의료용 표식 데이터만 사용하고 비밀번호·토큰·키는 출력하지 않는다.
위조/만료/용도, 동시 가입·재발급·로그인, 잠금, 비밀번호 변경, 탈퇴 FK·개인정보 정리를 검사한다.
잠금 만료는 해당 임시 계정의 시각만 과거로 조정해 확인한다.
종료 시 임시 데이터만 정리하고 24개 테이블의 기존 데이터 체크섬과 컬럼·FK 수를 비교한다.

## 개인정보 마스킹·응급 규칙 전처리

호출 방법, 임시 규칙의 범위·한계와 가상 입력 예시는 [전처리 설명](docs/preprocessing.md)을 참고한다.
전처리 내부 서비스는 상담 API와 OpenAI 전송 경계에서 재사용한다. AI 검사 워커는 아직 미연결이다.

## 상담 기록 API

AI 워커용 내부 API·작업 임대·결과 저장 및 공개 정책은 [워커 API 안내](docs/worker-api.md)를 참고한다.
WORKER_ENABLED는 기본 false이며 WORKER_TOKEN을 함께 설정해야 활성화된다.

JWT USER 인증이 필요한 상담·검사 조회 API 8개를 제공한다.
[상담 API 설명](docs/consultations.md)에 요청·응답, 저장 동의, 미검사 상태와 삭제 정책을 정리했다.
OpenAI 답변 생성 설정과 공개 정책은 [OpenAI 연동 문서](docs/openai.md)를 참고한다.
실제 모델 검사는 아직 미연동이며 답변 생성 성공을 검사 완료로 처리하지 않는다.
실제 컨테이너 검증은 `python3 -B backend/tests/consultation_integration.py`로 실행한다.
