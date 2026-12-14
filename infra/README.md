# infra

Google Cloud 배포 설정 (VM · Docker Compose · GitHub Actions)

- 운영 배포(무료, Azure for Students VM 1대): [`vm/README.md`](vm/README.md). 학과 서버 워커가 이 서버로 롱 폴링한다
- GCP 배포 준비안: [`gcp/README.md`](gcp/README.md)

## 로컬 MariaDB

`docker-compose.yml`은 MariaDB와 Spring Boot API를 구성합니다. Compose 프로젝트는
`guardrail`, DB 서비스는 `db`, DB 컨테이너는 `guardrail-db`입니다.

| 항목 | 설정 |
|---|---|
| 이미지 / 데이터베이스 | `mariadb:10.11` / `guardrail` |
| 호스트 → 컨테이너 | `127.0.0.1:33308` → `3306` |
| 네트워크 | `guardrail-net` |
| 데이터 볼륨 | `guardrail-db-data` → `/var/lib/mysql` |
| 자원 상한 | 메모리 512MiB, CPU 1코어 |
| DB 설정 | InnoDB 버퍼 풀 128MiB, 최대 연결 50개, UTF-8(`utf8mb4`) |
| 로그 | 파일당 10MiB, 최대 3개 |

### 환경변수

프로젝트 루트의 `.env`를 사용합니다. 기존 파일과 값은 유지하고,
다음 항목이 준비되어 있는지 확인합니다.

- `DB_USERNAME`: 애플리케이션 전용 DB 사용자. `root`와 구분합니다.
- `DB_PASSWORD`: 애플리케이션 사용자 비밀번호.
- `DB_ROOT_PASSWORD`: 별도로 생성한 MariaDB 관리자 비밀번호.
- `DB_URL`: 호스트에서 실행할 백엔드용 `jdbc:mariadb://127.0.0.1:33308/guardrail`.

`DB_USERNAME`과 `DB_PASSWORD`는 기존 `.env.example`의 변수명입니다.
`DB_ROOT_PASSWORD`는 로컬 `.env`에 추가하며, 공용 `.env.example`은 유지합니다.
새 `.env`는 접근 권한 `600`으로 보관하고 Git에 커밋하지 않습니다.
일반 `docker compose config`는 비밀번호를 출력하므로 검증에는 `--quiet`를 사용합니다.

### 설정 검증과 실행

환경변수 파일과 Compose 파일 경로를 항상 명시합니다.

```bash
# 문법 및 필수 환경변수 검증. Docker 자원을 생성하지 않습니다.
docker compose --project-name guardrail \
  --env-file /home/hyungjin/P_Project/.env \
  -f /home/hyungjin/P_Project/infra/docker-compose.yml config --quiet

# DB 시작
docker compose --project-name guardrail \
  --env-file /home/hyungjin/P_Project/.env \
  -f /home/hyungjin/P_Project/infra/docker-compose.yml up -d db

# 상태 및 healthcheck 결과 확인
docker compose --project-name guardrail \
  --env-file /home/hyungjin/P_Project/.env \
  -f /home/hyungjin/P_Project/infra/docker-compose.yml ps db

# DB 중지. 데이터 볼륨은 유지합니다.
docker compose --project-name guardrail \
  --env-file /home/hyungjin/P_Project/.env \
  -f /home/hyungjin/P_Project/infra/docker-compose.yml stop db
```

Healthcheck는 공식 이미지의 `healthcheck.sh --connect --innodb_initialized`로
연결과 InnoDB 초기화 상태를 확인합니다.
DB 이름·사용자·비밀번호 초기화는 데이터 볼륨이 비어 있는 최초 실행에 적용됩니다.
이후 `.env`의 비밀번호만 바꾸면 기존 DB 비밀번호가 자동으로 변경되지는 않습니다.
애플리케이션 테이블 생성 SQL은 포함하지 않습니다.

### Windows HeidiSQL 연결

Windows 터미널에서 SSH 터널을 열어 둡니다. SSH 계정이 다르면 `hyungjin`을 바꿉니다.

```powershell
ssh -N -L 127.0.0.1:33309:127.0.0.1:33308 hyungjin@192.168.65.131
```

HeidiSQL에서 MariaDB/MySQL TCP/IP 연결을 선택하고, 호스트 `127.0.0.1`,
포트 `33309`, 데이터베이스 `guardrail`, `.env`의 `DB_USERNAME`과 `DB_PASSWORD`를 사용합니다.

## Spring Boot 백엔드

백엔드 서비스 `backend`의 컨테이너는 `guardrail-backend`이며,
`guardrail-net`에서 `jdbc:mariadb://db:3306/guardrail`로 DB에 연결합니다.
`depends_on`의 `db.condition: service_healthy`로 DB 준비를 기다립니다.

호스트 포트는 `127.0.0.1:38080`, 컨테이너 포트는 `8080`입니다.
실행 메모리는 512MiB·CPU는 1코어로 제한하며,
`/actuator/health`가 애플리케이션과 DB 연결 상태를 점검합니다.

현재 VM의 빌드 도구 조건과 자원 제한을 반영한 빌드·실행·검증 명령은
[backend/README.md](../backend/README.md)를 따릅니다.

이 파일은 로컬 개발용입니다. GCP 운영 구성과 Nginx·HTTPS·관리자 웹 배포 순서는
[gcp/README.md](gcp/README.md)를 따릅니다. 운영 구성은 별도 네트워크·볼륨을 사용합니다.
