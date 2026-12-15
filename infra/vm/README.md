# 클라우드 VM 배포 (Azure for Students)

웹 서버(Nginx)·Spring Boot·MariaDB를 VM 1대에 올린다.
추론 워커는 학과 서버(ceprj3)에서 돌고, 이 서버의 `https://<도메인>/internal/...`로 롱 폴링한다.
GCP 기본안 대신 비용 0원(Azure for Students 크레딧 $100, 카드 없음)으로 운영하기 위한 구성이다.
`infra/docker-compose.yml`은 그대로 쓰고, 스크립트는 Ubuntu 22.04 VM이면 Oracle·GCP에서도 동작한다.

| 항목 | 값 |
|---|---|
| 서버 | Ubuntu Server 22.04 LTS (x64), 메모리 4GB 권장 (예: B2s 또는 B2als_v2). 크레딧에서 차감 |
| 리전 | Korea Central. 학생 구독 정책으로 막히면 허용 목록의 가까운 리전(Japan East 등) |
| 사용자 | `azureuser` |
| 도메인 | `<IP의 점을 -로>.sslip.io` (가입 없이 IP로 풀림). 예: `20-41-1-2.sslip.io` |
| HTTPS | Let's Encrypt (certbot --nginx) |
| 열린 포트 | 22, 80, 443. 백엔드 38080·DB 33308은 서버 안(127.0.0.1)에서만 |
| 경로 | `/` 관리자 웹, `/api/` 앱·관리자 API, `/internal/` 워커·학습 내부 API(토큰 필요) |

무료 사용 시간(750시간)이 붙는 VM(B1s·B2ats_v2 등)은 메모리 1GB라 Spring Boot·MariaDB를 서버에서
빌드하기에 부족하다. 1GB로 해야 하면 `setup_server.sh`가 스왑 2GB를 붙이지만 첫 빌드가 느리거나 실패할 수 있다.
크레딧이 떨어지면 VM이 멈출 뿐 요금은 청구되지 않는다. 프로젝트가 끝나면 리소스 그룹을 지운다.

## 1. VM 만들기 (Azure Portal)

1. portal.azure.com → **가상 머신 → 만들기 → Azure 가상 머신**
2. 구독 `Azure for Students`, 리소스 그룹 새로 만들기(예: `guardrail-rg`), 이름 `guardrail-web`
3. 지역 `(Asia Pacific) Korea Central`, 이미지 `Ubuntu Server 22.04 LTS - x64 Gen2`, 크기 4GB급
4. 인증 형식 **SSH 공개 키**, 사용자 이름 `azureuser`, **새 키 쌍 생성** → 만들 때 `.pem` 파일을 내려받는다
5. 인바운드 포트: **SSH(22), HTTP(80), HTTPS(443)** 허용
6. 디스크는 표준 SSD 30GB로 충분. 나머지는 기본값 → **검토 + 만들기**
7. 만든 뒤 **공용 IP 주소**를 적는다(IP가 바뀌지 않게 공용 IP 리소스의 할당을 '정적'으로 두면 좋다)

## 2. 서버 세팅 + 첫 배포 (내 컴퓨터에서)

```bash
chmod 600 <pem 파일 경로>
infra/vm/deploy.sh <공인 IP> <pem 파일 경로> azureuser --setup <IP의 점을 -로>.sslip.io
```

- 서버 세팅(`setup_server.sh`): (메모리 작으면 스왑) Docker·Nginx·certbot 설치, Nginx 설정
- 배포(`remote_up.sh`): 서버 `~/guardrail/.env`가 없으면 비밀값을 새로 만들고, DB가 비어 있으면
  `backend/src/main/resources/schema.sql`을 넣고, 백엔드를 서버에서 빌드해 띄우고, 관리자 웹 빌드를 반영
- 처음 백엔드 빌드는 몇 분 걸린다(테스트 포함).

## 3. 다음 배포부터

```bash
infra/vm/deploy.sh <공인 IP> <pem 파일 경로>
```

## 4. HTTPS 인증서 (처음 한 번)

Let's Encrypt 약관에 동의하는 단계라 실행하는 사람이 직접 확인한다.

```bash
ssh -i <pem 파일 경로> azureuser@<공인 IP>
sudo certbot --nginx -d <도메인> --redirect
```

자동 갱신은 certbot 설치 시 함께 켜진다(`systemctl list-timers | grep certbot`).

## 5. 비밀값

- 서버 `~/guardrail/.env`(권한 600)에만 있다. 저장소·노션·메신저에 붙이지 않는다.
- OpenAI 키는 서버에서 직접 넣고 다시 띄운다.
  ```bash
  nano ~/guardrail/.env            # OPENAI_API_KEY=, OPENAI_MODEL= 채우기
  sudo docker compose --project-name guardrail --env-file ~/guardrail/.env -f ~/guardrail/infra/docker-compose.yml up -d backend
  ```
- 학과 서버 워커에는 `BACKEND_URL=https://<도메인>`과 서버 `.env`의 `WORKER_TOKEN`을 넣는다.
  학습 쪽(`ai/mlops`)은 `MLOPS_TRAINING_TOKEN`.

## 6. 관리자 계정

앱(또는 `POST /api/users`)으로 가입한 뒤 서버에서 역할만 바꾼다.

```bash
sudo docker exec -it guardrail-db sh -c 'mariadb -uroot -p"$MARIADB_ROOT_PASSWORD" guardrail'
UPDATE USERS SET ROLE='ADMIN' WHERE LOGIN_ID='<아이디>';
```

## 7. 앱 주소

모바일앱은 `frontend/app/.env`에 `EXPO_PUBLIC_API_BASE_URL=https://<도메인>`.

## 8. 확인

```bash
curl -fsS https://<도메인>/actuator/health                       # {"status":"UP",...}
curl -s -o /dev/null -w '%{http_code}\n' https://<도메인>/api/checks   # 401
```

## 주의

- 크레딧 잔액은 Azure Portal → 구독 → Azure for Students에서 본다.
- DB 백업: `backup_db.sh`를 서버 `~/guardrail/infra/vm/`에 두고 cron으로 매일 03:30에 돌린다(설치 명령은 스크립트 첫 줄 주석). 덤프는 `~/guardrail/backups/`에 최근 7개만 남고, 가린 질문 로그가 들어 있으므로 서버 밖이나 저장소로 옮기지 않는다. 공개용 덤프는 `infra/db/`를 쓴다
- 외부 LLM 시간 초과(`LLM_TIMEOUT`)가 오래 쉰 뒤 첫 질문에서만 나면 백엔드 JVM의 HTTP keepalive 설정을 확인한다. Azure는 4분 넘게 쉰 연결을 말없이 끊으므로 `backend/Dockerfile`에서 30초로 줄였다
  ```bash
  sudo docker exec guardrail-db sh -c 'mariadb-dump -uroot -p"$MARIADB_ROOT_PASSWORD" guardrail' > ~/guardrail-$(date +%Y%m%d).sql
  ```
- 이 서버의 `/internal/`은 인터넷에 열려 있고 `X-Internal-Key` 토큰으로만 막는다. 토큰이 새면 `.env`에서 바꾸고 다시 띄운다.
- 22번 포트는 가능하면 Azure 네트워크 보안 그룹에서 내 IP만 허용으로 좁힌다.
