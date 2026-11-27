# backend

API 서버: Spring Boot **3.3.13**, Java **17**, Gradle Wrapper **8.14.3**, MariaDB **10.11**.
설계서 272쪽의 Spring Boot 3.3·Java 17·Gradle 8과 278쪽의 `kr.gachon.guardrail` 패키지를 따른다.
3.3.13은 설계서에 지정된 3.3 계열의 마지막 공개 패치다.

## 빌드 및 실행

호스트에 Java·Gradle을 설치하지 않고 Docker에서 빌드한다.
이 VM에는 Buildx가 없어 현재 Docker Engine에서 지원하는 기존 빌더를 명령 단위로 사용한다.
빌드 컨테이너는 768MiB·CPU 1코어, Gradle은 힙 256MiB·작업자 1개로 제한한다.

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
- 아직 엔티티가 없으므로 `validate`가 기존 24개 테이블 전체를 검증하지는 않는다.
  현재 DB 연결 확인은 Actuator의 `db` health로 한다.

## 상태 확인과 접근 정책

```bash
docker compose --project-name guardrail \
  --env-file /home/hyungjin/P_Project/.env \
  -f /home/hyungjin/P_Project/infra/docker-compose.yml ps

curl --fail --silent --show-error http://127.0.0.1:38080/actuator/health

# 인증 기능 구현 전 일반 API는 403이어야 한다.
curl --silent --output /dev/null --write-out '%{http_code}\n' \
  http://127.0.0.1:38080/api/checks
```

Health 응답의 전체 `status`와 `components.db.status`가 `UP`인지 확인한다.
DB 제품명·접속 정보 등 health 상세 값은 공개하지 않는다.
`GET /actuator/health`와 하위 health 경로만 허용하고 나머지 요청은 차단한다.
기본 로그인 화면·HTTP Basic·임시 사용자 자동 생성은 사용하지 않는다.
