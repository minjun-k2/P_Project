# GuardRail GCP 배포 준비

이 문서는 **GCP 서버 정보 확보 후 운영자가 실행할 절차**다. 현재 로컬에서 운영 Compose를 up 하지 않는다.
GCP 리소스·방화벽·도메인·인증서를 생성하지 않았으며 실제 운영 HTTPS/워커 통신 검증은 남아 있다.

## 먼저 받아야 할 정보

| 항목 | 확인 담당 / 영향 |
| --- | --- |
| GCP VM SSH 주소·사용자·OS·CPU/RAM·아키텍처 | 팀장/인프라. Docker/Compose와 빌드 가능 메모리 확인 |
| 실제 도메인과 DNS A 레코드 | 팀장. 소문자 FQDN, VM 직접 접속 구조. IPv6/AAAA·로드밸런서/CDN은 별도 협의 |
| ceprj3의 실제 **외부 송신 IPv4 한 개** | 워커 담당. 교내 사설 IP나 임의 CIDR을 쓰지 않음. NAT 주소의 고정/공유 여부 확인 |
| 공인 TLS 인증서 발급·갱신 방식 | 도메인/인프라 담당. 아래 Certbot 예시는 방식 확정 후 선택 |
| 모델·근거 등록 담당자의 SSH 접근 권한 | 팀장 + 등록 담당. 학습 키와 SSH 터널 사용 |
| 운영 OpenAI 키·확정 모델명 | 백엔드 담당. 키를 워커/관리자 웹/APK에 전달하지 않음 |

도메인·IP·인증서 경로와 비밀값이 비어 있으면 Compose가 실패한다. 게이트웨이는 기본 루프백 바인딩이며,
설정을 채우기 전에도, 채운 직후에도 자동으로 외부 포트를 열지 않는다. 허용 IP는 목록/CIDR이 아닌 단일 IPv4다.
IP allowlist는 직접 TCP 접속의 주소를 보므로 GCP LB·CDN 뒤에 그대로 배치하지 않는다.
그 구조로 변경하면 신뢰 프록시·실제 IP 처리를 먼저 별도 검토한다. 클라이언트 X-Forwarded-For는 신뢰하지 않는다.
공유 NAT이면 IP만으로 ceprj3를 구분할 수 없으므로 워커 전용 키 검증을 반드시 함께 사용한다.

## 구성과 기존 설정 재사용

- `compose.yml`만 지정한다. 기존 `infra/docker-compose.yml`의 DB/backend를 extends로 재사용한다.
  프로젝트/컨테이너/네트워크/볼륨은 `guardrail-prod`, `guardrail-*-prod`, `guardrail-prod-net`,
  `guardrail-prod-db-data`로 로컬 자원과 다르다.
- MariaDB는 호스트 포트가 없다. backend만 운영자용 `127.0.0.1:38080`을 유지한다.
- gateway는 Nginx + 관리자 정적 웹을 한 이미지로 제공한다. `/login`, `/dashboard`, `/versions` 등
  기존 BrowserRouter 경로와 같은 origin의 `/api`를 유지한다. 관리자 UI/소스를 변경하지 않았다.
- 관리자 빌드에서 `VITE_USE_MOCK=0`, 프론트엔드 .env는 COPY하지 않는다. 빌드 context는
  `frontend/admin`이며 루트 .env/백엔드는 들어가지 않는다. 게이트웨이에는 API/DB/JWT 키를 주입하지 않는다.
- backend는 prod 프로필, 미검사 답변 미리보기 false, 기존 JPA validate·SQL init never를 유지한다.
  WORKER_ENABLED=false인 동안 미검사 답변이 공개되지 않는 것은 정상 정책이다.
- 메모리 상한 DB 512MiB + backend 512MiB + gateway 256MiB. 빌드는 직렬·768MiB/1 CPU로 제한한다.
  VM RAM이 아직 미정이므로 OS 사용량과 빌드 여유를 확인한 후 인프라 담당자가 사양을 결정한다.

## GCP 접속 후 실행 순서

### 1. 승인된 배포 코드와 실행 도구 확인

준비 파일이 PR에 병합된 뒤 승인된 커밋의 저장소를 GCP에 준비한다. 이번 로컬 작업은 commit/push하지 않는다.
아래 `cd`는 **실제 체크아웃 경로**로 바꾼다. `DEPLOY_REPO`를 HOME 등 시스템 변수 대신 사용한다.

```bash
cd <GCP의-실제-P_Project-경로>
DEPLOY_REPO="$PWD"
DEPLOY_ENV=/etc/guardrail/production.env
cat /etc/os-release
uname -m
free -h
df -h .
docker --version
docker compose version
openssl version
python3 --version
```

검증 환경은 Compose 2.40.3이며 `!reset`을 지원해야 한다. 최초 관리자 스크립트는
Ubuntu 24.04/Python 3.12의 시스템 BCrypt를 사용하므로 다른 OS면 지원 여부를 먼저 확인한다.
Docker 설치·방화벽 변경은 실제 OS 확인 후 인프라 담당자가 수행한다.

### 2. 운영 비밀 파일 준비 — 기존 파일 덮어쓰지 않음

```bash
sudo install -d -m 700 -o "$(id -u)" -g "$(id -g)" /etc/guardrail
if [ ! -e "$DEPLOY_ENV" ]; then
  install -m 600 infra/gcp/.env.example "$DEPLOY_ENV"
fi
chmod 600 "$DEPLOY_ENV"
```

아래는 **GCP에서만** 실행하는 빈 난수 항목 채우기다. 이미 설정된 값은 유지하며 출력하지 않는다.
DB가 초기화된 뒤 .env 비밀번호만 교체해도 DB 내부 비밀번호는 바뀌지 않는다. 임의 재발급하지 않는다.

```bash
python3 - "$DEPLOY_ENV" <<'PY'
import base64, os, re, secrets, sys
from pathlib import Path
p = Path(sys.argv[1])
if p.is_symlink() or not p.is_file(): raise SystemExit('Regular secret file required')
os.chmod(p, 0o600)
text = p.read_text()
for name in ['DB_PASSWORD', 'DB_ROOT_PASSWORD', 'WORKER_TOKEN', 'MLOPS_TRAINING_TOKEN', 'JWT_SECRET']:
    value = base64.b64encode(secrets.token_bytes(32)).decode() if name == 'JWT_SECRET' else secrets.token_urlsafe(48)
    text = re.sub(r'(?m)^' + name + r'=$', lambda _: name + '=' + value, text)
p.write_text(text)
print('Empty random-secret fields filled; values suppressed.')
PY
nano "$DEPLOY_ENV"
```

편집기에서 PUBLIC_HOSTNAME, CEPRJ3_EGRESS_IPV4, TLS_CERT_ROOT, DB_USERNAME(전용 계정·root 금지),
OPENAI_API_KEY, OPENAI_MODEL을 **확정된 실제 값**으로 입력한다. OpenAI 키는 신규 생성 난수로 대체하지 않는다.
JWT_SECRET은 Base64 디코딩 시 32바이트 이상이어야 하고, 두 내부 키는 서로 달라야 한다.
GATEWAY_BIND_IP=127.0.0.1, WORKER_ENABLED=false를 유지한다.
파일 전체를 팀원에게 보내거나 `source`/`cat`/일반 `compose config`/전체 `docker inspect`로 공유하지 않는다.

### 3. 도메인·공인 TLS 인증서 확보

TLS_CERT_ROOT에는 `live/<실제 도메인>/fullchain.pem`, `privkey.pem`과 해당 `archive/`가 있어야 한다.
Certbot의 live 심볼릭 링크 때문에 전체 인증서 루트를 읽기 전용으로 마운트한다. 저장소에 넣지 않는다.
자체 서명 인증서를 운영 APK에 쓰지 않는다.

발급 방식이 **Certbot standalone**으로 확정되고 DNS·방화벽 준비가 끝난 경우에만 사용할 예시:

```bash
read -r -p '확정 도메인(.env와 동일): ' PUBLIC_HOSTNAME
# gateway가 아직 실행되지 않고, 검증용 HTTP 80 접근이 승인된 뒤 실행한다.
sudo certbot certonly --standalone --cert-name "$PUBLIC_HOSTNAME" -d "$PUBLIC_HOSTNAME"
sudo openssl x509 -in "/etc/letsencrypt/live/$PUBLIC_HOSTNAME/fullchain.pem" -noout -checkhost "$PUBLIC_HOSTNAME"
sudo openssl x509 -in "/etc/letsencrypt/live/$PUBLIC_HOSTNAME/fullchain.pem" -noout -checkend 86400
```

이 방식이면 TLS_CERT_ROOT는 실제 Certbot 루트(통상 `/etc/letsencrypt`)로 설정한다.
인증서 자동 갱신은 인프라 담당자가 별도로 설정한다. standalone 갱신은 80 포트 충돌을 피하도록
gateway 중지/재시작 pre/post hook이 필요하다. 다른 방식의 갱신 후에는 `nginx -t`와 reload가 필요하다.
인증서 발급·갱신·GCP 방화벽 명령은 이번 작업에서 실행하지 않았다.

### 4. 필수 값과 Compose 문법 확인

```bash
docker compose --env-file "$DEPLOY_ENV" -f "$DEPLOY_REPO/infra/gcp/compose.yml" config --quiet
```

이후 명령을 짧게 쓰기 위한 현재 셸 함수:

```bash
grprod() { docker compose --env-file "$DEPLOY_ENV" -f "$DEPLOY_REPO/infra/gcp/compose.yml" "$@"; }
```

### 5. 새 운영 DB 초기화·구조 확인

```bash
grprod up -d db
grprod ps db
grprod exec -T db sh -c 'MYSQL_PWD="$MARIADB_ROOT_PASSWORD" exec mariadb -uroot --batch guardrail' <<'SQL'
SELECT (SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA='guardrail') AS tables_count,
       (SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA='guardrail') AS columns_count,
       (SELECT COUNT(*) FROM information_schema.REFERENTIAL_CONSTRAINTS WHERE CONSTRAINT_SCHEMA='guardrail') AS fk_count;
SQL
```

DB가 healthy가 된 뒤 **24/249/40**을 확인한다. 새 빈 운영 볼륨에서만 기존 schema.sql이
`/docker-entrypoint-initdb.d/001-schema.sql`로 최초 한 번 실행된다. 기존 볼륨에는 재실행되지 않는다.
수가 맞지 않으면 backend를 올리지 말고 초기화 상태를 확인한다. 볼륨 삭제로 해결하지 않는다.
기존 DB 업그레이드는 [기존 마이그레이션 절차](../../backend/docs/database-migrations.md)를 따른다.

### 6. 이미지 직렬 빌드·백엔드 시작

```bash
DOCKER_BUILDKIT=0 docker build --memory=768m --memory-swap=768m \
  --cpu-period=100000 --cpu-quota=100000 -t guardrail-backend:prod backend

# 기존 환경에 buildx가 없어도, 명시한 관리자 소스만 tar context로 전달한다.
# 루트/관리자 .env, node_modules, dist, 다른 팀원 소스는 context에 포함하지 않는다.
set -o pipefail
tar -C infra/gcp -cf - Dockerfile -C ../../frontend/admin \
  package.json package-lock.json tsconfig.json vite.config.ts index.html src | \
  DOCKER_BUILDKIT=0 docker build --memory=768m --memory-swap=768m \
    --cpu-period=100000 --cpu-quota=100000 -t guardrail-gateway:prod -

grprod up -d --no-deps --no-build backend
grprod ps backend
curl --fail --silent http://127.0.0.1:38080/actuator/health
```

Health가 UP이 될 때까지 기다린다. backend 기존 Dockerfile의 단위 테스트/bootJar를 재사용한다.
관리자 웹 빌드도 기존 `npm ci`, `npm run build`(타입 검사 포함)를 그대로 사용한다.
일반 Compose 빌드도 정의되어 있으나 buildx/BuildKit 사용 시 Dockerfile별 ignore를 적용해야 한다.
소스의 명시적 COPY가 .env 파일을 이미지에 넣지 않으며 위 tar 방식이 가장 제한된 context다.

### 7. 최초 관리자 생성·검증

```bash
python3 -B backend/scripts/create-admin.py --db-container guardrail-db-prod
```

대화형 SSH 터미널에서 비밀번호를 숨김 입력한다. 기존 관리자가 있으면 추가/수정하지 않으며,
`--verify-only --db-container guardrail-db-prod`로 확인할 수 있다.
스크립트가 관리자 로그인·읽기 API·로그아웃을 검증한다. 공개 가입으로 ADMIN을 만들지 않는다.
자세한 규칙은 [관리자·내부 인증 절차](../../backend/docs/admin-internal-auth.md)를 따른다.

### 8. 루프백 HTTPS 확인 후에만 외부 공개 준비

```bash
grprod run --rm --no-deps gateway nginx -t
grprod up -d --no-deps --no-build gateway
grprod ps
curl --fail --resolve "$PUBLIC_HOSTNAME:443:127.0.0.1" "https://$PUBLIC_HOSTNAME/login" -o /dev/null
```

`PUBLIC_HOSTNAME` 셸 값이 실제 .env와 같은지 확인한다. 다른 방식으로 인증서를 발급했다면
위 확인용 `read`로 확정 도메인을 입력한다. `curl -k`로 인증서 검증을 우회하지 않는다.
이 단계까지 바인딩은 루프백이다. 정상 인증서·DNS·단일 ceprj3 송신 IPv4 확인 후 인프라 담당자가
GATEWAY_BIND_IP를 명시적으로 `0.0.0.0`으로 바꾸고 GCP/OS 방화벽의 필요한 HTTP/HTTPS 정책을 적용한다.
실제 공개 승인 전에는 이 값을 바꾸지 않는다. DB 및 backend 직접 포트는 외부에 열지 않는다.

공개 단계에서 gateway를 변경했다면 `grprod up -d --no-deps --no-build --force-recreate gateway`를 사용한다.
backend를 재생성한 배포에서는 준비 완료 후 `grprod exec -T gateway nginx -s reload`로
변경된 backend 컨테이너 DNS/IP를 다시 읽는다. 기존 DB에는 `down -v`·prune을 쓰지 않는다.

## 워커와 학습 등록 접근 분리

| 접근자 | 접속 방식 | 인증/범위 |
| --- | --- | --- |
| 모바일·관리자 웹 | 실제 도메인의 HTTPS `/api/` | 사용자/ADMIN JWT, backend의 기존 권한 검사 |
| ceprj3 워커 | 실제 도메인의 HTTPS | 단일 송신 IP allowlist + WORKER_TOKEN |
| 모델/근거 등록 담당 | GCP SSH 터널 → backend 루프백 | MLOPS_TRAINING_TOKEN, 등록·근거·학습 API |

외부에 허용한 워커 경로는 다음뿐이다. Method도 제한하고 백엔드의 내부 키 검사를 그대로 적용한다.

- GET `/internal/check-tasks/next`, `/internal/mlops/active-versions`
- POST `/internal/check-tasks/{양수 taskId}/results`, `/internal/mlops/heartbeat`, `/internal/mlops/reloads`

그 밖의 `/internal/`은 **허용 IP에서도 404**다. 등록 담당자의 학습 API를 HTTPS에 함께 열지 않는다.
SSH 접근 권한을 받은 등록 담당자의 터널 예시(실제 사용자/호스트 확인 후):

```bash
ssh -N -L 127.0.0.1:48080:127.0.0.1:38080 <gcp-ssh-user>@<gcp-host>
# 이 담당자의 CLI에서만 BACKEND_URL=http://127.0.0.1:48080 사용
```

학습 키는 WORKER_ENABLED=false와 별개로 동작한다. 워커에는 학습 키를 전달하지 않는다.
등록 API는 ONNX 바이너리 업로드가 아닌 버전/해시/경로와 근거 문단 등록이다.
backend 학습 API 및 관리자 문서 등록 한도는 4MiB다. 근거는 기존 CLI의 500문단 배치를 사용하고,
4MiB를 넘으면 배치를 줄인다. 워커 결과는 64KiB다. Nginx proxy read/send timeout은 65초로
서버의 25초 롱 폴링과 워커 기본 30초 read timeout보다 길다. 프록시 자체 재시도는 하지 않는다.

## 실제 AI 활성화 전 팀원 전달/확인 목록

- 팀장: 확정 도메인/DNS/공인 인증서/VM 사양, 등록 담당 SSH 권한, ceprj3 송신 IP와 방화벽 정책.
- 워커 담당: 실제 HTTPS BACKEND_URL과 WORKER_TOKEN만 보안 채널로 전달.
  `WORKER_ENGINE=onnx`, `WORKER_M1_ALERT_THRESHOLD=0.40`, `WORKER_ANSWER_M1=1`,
  실제 M1/M2/색인 경로 및 양수 운영 버전을 준비한다. 이 설정을 GCP backend 변수로 혼동하지 않는다.
- 등록 담당: 별도 MLOPS_TRAINING_TOKEN과 SSH 터널, 실제 관리자 아이디(operator), 버전·근거 적재 계약.
  원문·SHOW_TEXT·색인별 evidence_id와 실제 모델/색인 파일은 각 담당자가 준비한다.
- 두 내부 키·DB 비밀번호·JWT 키는 운영 환경에서 새로 생성한다. OpenAI 키는 승인된 실제 키를 적용한다.
  전체 .env·DB/JWT/OpenAI 키·관리자 비밀번호를 워커/등록 담당자에게 전달하지 않는다.
- 실제 모델/근거 등록·ceprj3 HTTPS 접근·양쪽 인증이 준비된 후에만 별도 승인된 통합 단계에서
  운영 WORKER_ENABLED 활성화를 결정한다. 이번 준비 및 로컬 .env는 false를 유지한다.
- APK의 EXPO_PUBLIC_API_BASE_URL에는 최종 HTTPS 도메인만 설정한다. 비밀키는 넣지 않는다.

## 공식 설정 근거

- [Compose extends와 상대 경로](https://docs.docker.com/compose/how-tos/multiple-compose-files/extends/),
  [포트 제거용 !reset](https://docs.docker.com/reference/compose-file/merge/)
- [Nginx IP allow/deny](https://nginx.org/en/docs/http/ngx_http_access_module.html),
  [proxy timeout](https://nginx.org/en/docs/http/ngx_http_proxy_module.html#proxy_read_timeout),
  [요청 크기 한도](https://nginx.org/en/docs/http/ngx_http_core_module.html#client_max_body_size)
- [공식 Nginx 이미지 envsubst](https://github.com/nginx/docker-nginx/blob/master/entrypoint/20-envsubst-on-templates.sh),
  [Certbot standalone·갱신 hook](https://eff-certbot.readthedocs.io/en/stable/using.html)

## 로컬에서 수행한 검증 범위

- 실제 서버 값 대신 `/tmp`의 격리 fixture만 사용해 production Compose `config --quiet`를 검증했다.
  DB host port 없음, 운영 네트워크/볼륨 분리, gateway 기본 루프백, 필수 값 누락 시 실패,
  prod 프로필·미검사 미리보기 false, gateway에 backend 비밀값 미전달을 확인했다.
- 제한된 tar context로 관리자 웹 `npm ci` → 기존 TypeScript/정적 빌드 → Nginx 이미지 빌드 성공.
  Node 24와 Nginx stable-alpine을 사용하며 기존 frontend/admin 파일은 수정하지 않았다.
- 포트 publish 없는 `--network none` 임시 컨테이너와 테스트 인증서로 Nginx 문법/SPA/HTTPS redirect,
  worker 경로·Method·IP 제한, X-Forwarded-For 위조 차단, 학습 경로 404,
  worker 64KiB / 관리자 4MiB 제한 등 29개 집중 검증을 통과했다.
  허용 IP의 프록시 도달은 격리 컨테이너 내 upstream 부재(502)로 구분했다.
  실제 Spring Boot/GCP/ceprj3 HTTPS 연동이나 공인 인증서 발급 성공을 의미하지 않는다.
- 전체 백엔드/모바일 테스트·OpenAI/모델 실행은 하지 않는다. 로컬 DB/컨테이너는 재생성하지 않는다.
