# 관리자·내부 API 인증 준비

2026-12-06, `hyungjin` / `ebb372e` 기준. 실제 비밀값은 이 문서에 넣지 않는다.
AI·관리자 웹·Java 인증 코드·DB 스키마는 변경하지 않는다.

## 현재 구조

- 조회 당시 로컬 `guardrail.USERS`의 ADMIN은 0명이다. 자동 초기 관리자/기본 비밀번호는 없다.
- 관리자도 `POST /api/auth/tokens`에 `login_id`, `password`로 로그인한다.
  응답 `role=ADMIN`, JWT Access/Refresh는 기존 일반 인증 구조와 같다.
  `Authorization: Bearer <access_token>`으로 허용된 관리자 API에 접근한다.
- 공개 `POST /api/users`는 USER 전용이다. ADMIN을 요청 JSON에 넣어 생성/승격하지 않는다.
  기존 AI README의 '가입 후 DB 역할 변경' 대신 이번 준비 절차는 **신규 관리자 전용 행만 생성**한다.
- SecurityConfig의 명시된 관리자 MLOps Method/경로만 ADMIN에게 열린다. 나머지 관리자 경로는 차단 상태다.
  내부 키는 관리자 JWT를 대신하지 않고, 관리자 JWT도 내부 키를 대신하지 않는다.

## 로컬 최초 관리자 생성 — 운영자 터미널에서 실행

```bash
cd /home/hyungjin/P_Project
python3 -B backend/scripts/create-admin.py
```

실제 계정 생성은 **사용자가 직접 숨김 비밀번호를 입력할 때** 진행한다. 채팅에 비밀번호를 보내지 않는다.
현재 준비 작업에서는 실제 관리자 비밀번호가 제공되지 않았으므로 개발 DB에 관리자를 생성하지 않는다.

- 요구 환경: Docker 접근 권한, Ubuntu 24.04 / Python 3.12의 시스템 BCrypt.
  Python 3.13 이상은 crypt가 없어 실행을 중단한다. 의존성을 자동 설치하지 않는다.
- 아이디 영문·숫자 4~20자, 닉네임 2~12자. 비밀번호는 관리자 기존 규칙과 같은
  ASCII 10~72자, 공백 없이 영문·숫자·특수문자 3종이다.
- 실제 프로젝트 필수 동의 4개를 본인이 확인·동의한 경우에만 진행한다.
  동의 확인 시각을 TERMS_AGREED_AT에 기록하며 상담 기록 저장은 N이다.
- 비밀번호는 getpass로 두 번 입력한다. argv·환경변수·SQL·파일·출력에 원문을 쓰지 않는다.
  BCrypt cost 10(기존 Spring 기본값) 해시만 USERS에 삽입한다.
- 운영자 전용 Docker/DB 권한으로 한 행을 생성한다. 최초 관리자용 advisory lock과 기존 행 검사로
  중복 실행·동시 생성·동일 아이디 재사용을 막는다. 기존 계정 승격·비밀번호 재설정·삭제는 하지 않는다.
- 생성 후 실제 로그인, dashboard/workers/model-versions?model=M1/evidence-documents 읽기,
  로그아웃 및 이전 JWT 폐기를 검증한다. 토큰·응답 본문은 표시하지 않는다.
- API 접속은 로컬 HTTP(SSH 터널 포함) 또는 인증서가 유효한 HTTPS만 허용하며 리다이렉트를 따라가지 않는다.
- 생성 후 API 검증에 실패해도 생성 행을 자동 삭제하지 않는다. 서버 상태를 고친 후 아래 명령으로 확인한다.

```bash
python3 -B backend/scripts/create-admin.py --verify-only
```

기존 관리자가 있으면 추가 생성은 중단한다. 재검증 로그인은 기존 '마지막 기기 하나' 정책에 따라
이전 로그인 세션을 교체하며, 검증 종료 때 로그아웃한다. 실제 사용은 관리자 웹에서 다시 로그인한다.

## 로컬 내부 토큰

`WORKER_TOKEN`, `MLOPS_TRAINING_TOKEN`에 각각 독립적인 48바이트(384비트) 난수를 생성해
루트 비추적 `.env`에 저장했다. 값은 서로 다르며 파일 권한은 0600이다. 다른 환경변수는 보존했다.
Compose는 두 변수를 backend에 이미 전달한다. 이번 설정 적용은 backend만 재생성하며 DB는 유지한다.

```bash
WORKER_ENABLED=false docker compose --env-file /home/hyungjin/P_Project/.env \
  -f /home/hyungjin/P_Project/infra/docker-compose.yml config --quiet
WORKER_ENABLED=false docker compose --env-file /home/hyungjin/P_Project/.env \
  -f /home/hyungjin/P_Project/infra/docker-compose.yml \
  up -d --no-deps --no-build --force-recreate backend
```

값을 바꾸면 단순 restart로는 컨테이너 환경변수가 갱신되지 않으므로 재생성이 필요하다.
`docker compose config`/`docker inspect`의 원문 환경변수 출력은 공유하지 않는다.

| 인증 | 담당 | 주요 범위 |
| --- | --- | --- |
| 관리자 JWT | 관리자 계정 운영자 | `/api/admin/...`에 선언된 관리자 기능 |
| WORKER_TOKEN / X-Internal-Key | 백엔드 운영자 + ceprj3 워커 담당 | 작업 가져오기·결과 제출·운영 버전 조회·heartbeat·reload 보고 |
| MLOPS_TRAINING_TOKEN / X-Internal-Key | 백엔드 운영자 + 모델/근거 등록 담당 | 모델 버전 등록·근거 적재·학습 작업·색인 대기 문서 |

WORKER_ENABLED=false이면 워커 작업 API는 올바른 키를 보내도 403/609이다.
워커 키의 MLOps 인증도 비활성화되어 401/701이다. **학습 키는 이 토글과 별개**이며 올바르면 사용 가능하다.
잘못된/없는 내부 키는 401/701, 인증된 내부 역할의 잘못된 범위 접근은 403/609다.

## GCP 배포 이후 작업

1. 배포 담당자가 DB/스키마와 백엔드를 준비하고 비밀값은 배포 환경의 제한된 설정에 주입한다.
   개발과 운영은 별도 토큰 쌍을 권장한다. 운영용도 두 키를 독립 난수로 만들고 같은 값을 재사용하지 않는다.
   GCP Secret Manager 사용 여부는 인프라 담당자가 정한다. 이번 작업에서 리소스는 만들지 않는다.
2. 운영 DB의 관리자 존재 여부를 먼저 조회한다. 새 DB라면 운영자가 **GCP VM의 대화형 SSH 터미널**에서
   위 생성 스크립트를 실행한다. 컨테이너명/DB/루프백 포트가 같으면 기본 명령을 사용한다.
   해당 VM의 Python 3.12·시스템 BCrypt 준비 여부를 확인한다. 비밀번호는 관리자가 직접 입력한다.
3. 운영 backend와 ceprj3에 동일한 운영 WORKER_TOKEN을, 운영 backend와 등록 담당자에게 동일한
   운영 MLOPS_TRAINING_TOKEN을 각각 제공한다. ceprj3 워커에는 학습 키를 넣지 않는다.
4. 내부 API를 인터넷에 공개하지 않는다. Nginx 외부 경로는 `/internal/`을 차단하고,
   ceprj3에서 GCP VM으로 SSH 터널을 사용할 수 있다. 아래는 **미실행 예시**이며 실제 주소·계정은 담당자 확정 후 넣는다.

   ```bash
   ssh -N -L 127.0.0.1:48080:127.0.0.1:38080 <gcp-ssh-user>@<gcp-host>
   # ceprj3 워커의 BACKEND_URL=http://127.0.0.1:48080
   ```

   키 값은 명령 인자에 쓰지 않는다. ceprj3 사용자 범위의 제한된 설정 파일/보안 저장소에서 로드한다.
   MariaDB 33308/3306은 외부에 공개하거나 이 터널에 추가하지 않는다.
5. M1/M2/IDX 양수 버전 등록·근거 적재·실제 파일 배치 및 SSH 접근을 담당자가 확인한 뒤,
   별도 통합 단계에서 WORKER_ENABLED 활성화를 결정한다. 지금은 false를 유지한다.
   워커 설정 `WORKER_M1_ALERT_THRESHOLD=0.40`, `WORKER_ANSWER_M1=1`도 담당자가 적용한다.
6. 운영 관리자 로그인과 양쪽 내부 키의 정상/누락/오류/역할 교차 접근을 다시 검증한다.

## 팀원에게 전달할 정보

- 공통 비밀 아님: 확정된 내부 BACKEND_URL, SSH 터널 방법, X-Internal-Key 헤더,
  실제 `/internal/check-tasks/...`, `/internal/mlops/...` 경로, WORKER_ID, 모델/색인 경로와 양수 버전 ID.
- 워커 담당자에게만 해당 환경의 WORKER_TOKEN, 등록 담당자에게만 MLOPS_TRAINING_TOKEN을 전달한다.
  승인된 비밀번호 관리자 공유 기능 또는 암호화된 별도 채널을 사용하고, 보고서·이슈·PR·단체 채팅에 붙이지 않는다.
- 전체 루트 `.env`를 전달하지 않는다. DB 비밀번호·JWT_SECRET·OpenAI 키·관리자 비밀번호는
  워커/학습 담당자에게 공유할 필요가 없다. 외부로 값을 전송하는 작업은 이번에 수행하지 않는다.

## 집중 검증

```bash
python3 -B backend/tests/internal_auth_integration.py
```

기존 worker-build 이미지와 격리 DB/HTTP 도구를 재사용한다. 원래 개발 DB는 수정하지 않는다.
새 생성 절차의 BCrypt → Spring 관리자 로그인·읽기 API·로그아웃, 일반 가입의 권한 주입 차단,
내부 키 누락·오류·교차 사용 및 JWT와의 분리를 확인한다. 워커 키의 활성 경계를 검사하기 위해
**임시 격리 테스트 API 서버만** 활성 설정을 사용하며 실제 워커는 실행하지 않는다.
실제 개발 backend는 계속 false다. 모델·근거·작업을 등록하지 않고 OpenAI를 호출하지 않는다.

2026-12-06 검증 결과:

- 격리 핵심 검증 10개와 정리 후 개발 DB 24개 테이블 체크섬 보존 확인 통과.
  생성 절차의 해시를 실제 Spring 로그인으로 확인했다. 일반 가입을 통한 ADMIN 생성은 거부됐다.
- 숨김 입력 실패를 평문 입력으로 대체하지 않는 별도 검증도 통과했다.
- 실제 로컬 .env 두 토큰과 컨테이너 주입 값 일치, 키 상이, 0600·Git 제외 확인.
  학습 키 읽기 200, 누락/오류/비활성 워커 키 401, 관리자 JWT 대체 401 확인.
- backend/db healthy, Actuator·DB UP. WORKER_ENABLED=false, DB 구조 24/249/40 유지.
- 실제 로컬 관리자 수는 여전히 0이다. 비밀번호를 직접 입력하기 전까지 생성/로그인 완료로 보지 않는다.
- GCP/ceprj3 실제 통신과 운영 관리자 검증은 배포 후 진행한다. 실제 모델·OpenAI 호출은 없었다.
