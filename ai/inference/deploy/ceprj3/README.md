# 학과 서버(ceprj3)에서 추론 워커 돌리기

워커는 포트를 열지 않고 운영 백엔드의 `/internal/`로 롱 폴링하는 CPU 추론 프로그램이다(학과 서버 규칙: 학습·추론만, 웹서버·DB·Docker 금지).
서버에서는 `~/guardrail`을 저장소 루트처럼 쓴다(`ai/`, `data/`, `.env`, `logs/`). 가상환경 금지라 서버에 설치된 `python3`(3.9) 패키지를 그대로 쓴다.

| 파일 | 어디서 | 하는 일 |
|---|---|---|
| `sync.sh` | 내 컴퓨터 | 워커 코드(`ai/`)와 모델·색인(`data/models/m1`, `m2`, `data/index/m2`)을 `ceprj3:~/guardrail`로 올림 |
| `check.sh` | 서버 | 패키지 버전 확인 + 백엔드 없이 모델·색인을 읽어 질문 1개·답변 2문장을 한 번 판정 |
| `worker.env.example` | 서버 | `~/guardrail/.env` 틀. `BACKEND_URL`·`WORKER_TOKEN`만 채우면 됨 |
| `start.sh` / `stop.sh` / `status.sh` | 서버 | 워커 백그라운드 실행·멈춤·상태(로그 `~/guardrail/logs/`) |
| `tunnel.sh` | 내 컴퓨터 | (시연용) 클라우드 배포 전, 학과 서버 워커를 내 컴퓨터 백엔드에 붙이는 SSH 역방향 터널 `start`·`stop`·`status` |

## 순서

1. SSH 키 등록(처음 한 번, 비밀번호는 본인이 입력)

   ```bash
   ssh-keygen -t ed25519 -f ~/.ssh/ceprj3_ed25519
   ssh-copy-id -i ~/.ssh/ceprj3_ed25519.pub t26317@ceprj3.gachon.ac.kr
   ```

   `~/.ssh/config`에 `Host ceprj3`(HostName ceprj3.gachon.ac.kr, User t26317, IdentityFile ~/.ssh/ceprj3_ed25519)를 두면 아래 명령을 그대로 쓸 수 있다.

2. 올리고 확인

   ```bash
   ai/inference/deploy/ceprj3/sync.sh
   ssh ceprj3 'bash ~/guardrail/ai/inference/deploy/ceprj3/check.sh'
   ```

3. 운영 백엔드가 인터넷에 올라간 뒤 설정하고 실행

   ```bash
   ssh ceprj3
   cp ~/guardrail/ai/inference/deploy/ceprj3/worker.env.example ~/guardrail/.env && chmod 600 ~/guardrail/.env
   vi ~/guardrail/.env          # BACKEND_URL=https://<운영 주소>, WORKER_TOKEN=<운영 백엔드와 같은 값>
   bash ~/guardrail/ai/inference/deploy/ceprj3/start.sh
   ```

   관리자 웹 '워커 상태'에 `ceprj3-01`이 정상으로 보이면 끝. 모델을 바꿀 때는 `sync.sh`(필요하면 `M1=… M2=… IDX=…`)로 올리고 관리자 웹에서 교체·재로드한다.

## 클라우드 배포 전 시연 (역방향 터널)

운영 백엔드가 아직 인터넷에 없을 때, 내 컴퓨터에서 백엔드(Docker, 127.0.0.1:38080)를 띄우고 터널을 연다.
학과 서버의 `127.0.0.1:63007`(우리 팀 포트, 서버 밖에는 열리지 않음)이 내 컴퓨터 백엔드로 이어진다.

```bash
ai/inference/deploy/ceprj3/tunnel.sh start
ssh ceprj3 'bash ~/guardrail/ai/inference/deploy/ceprj3/start.sh'     # .env의 BACKEND_URL=http://127.0.0.1:63007
# … 시연 …
ssh ceprj3 'bash ~/guardrail/ai/inference/deploy/ceprj3/stop.sh'
ai/inference/deploy/ceprj3/tunnel.sh stop
```

내 컴퓨터가 켜져 있고 터널이 열린 동안만 동작한다. 시연이 끝나면 워커와 터널을 모두 닫는다.
(12/13 확인: 앱 경로로 보낸 응급 질문을 학과 서버 워커가 19ms에 판정, 관리자 웹 '워커 상태'에 `ceprj3-01` 정상)

## 주의

- GPU는 쓰지 않는다(`CUDA_VISIBLE_DEVICES=""`, onnxruntime CPU, 스레드 2개). 공용 서버라 다른 팀 작업을 막지 않게 한다.
- 워커 상시 실행은 조교 허락을 받은 뒤 켠다. 시연·검증이 끝나면 `stop.sh`로 멈춘다.
- `.env`(워커 키)는 서버의 `~/guardrail/.env`에만 두고 저장소·메신저에 올리지 않는다. 학습 키(`MLOPS_TRAINING_TOKEN`)는 넣지 않는다.
- 모델 파일은 ONNX Runtime 1.32에서 만들었고 서버는 1.19.2라 시작할 때 "버전 다름" 경고가 한 줄 나온다. 내 컴퓨터(1.19.2)에서도 같은 경고가 나오지만 정상 동작한다.
- 서버의 requests는 2.25.1로 요구 버전(2.31)보다 낮아 `check.sh`에 '버전 다름'이 뜨지만, 백엔드 연결·작업 처리는 정상이었다.
