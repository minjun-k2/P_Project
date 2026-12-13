#!/usr/bin/env bash
# (내 컴퓨터에서 실행, 시연용) 운영 백엔드를 클라우드에 올리기 전, 학과 서버 워커를 내 컴퓨터 백엔드에 붙이는 SSH 역방향 터널.
# 학과 서버의 127.0.0.1:63007(우리 팀 포트, 서버 밖에는 안 열림) → 내 컴퓨터 127.0.0.1:38080(백엔드).
# 서버 ~/guardrail/.env 에는 BACKEND_URL=http://127.0.0.1:63007 을 쓴다. 내 컴퓨터가 켜져 있고 터널이 열린 동안만 동작한다.
#   사용: tunnel.sh start | stop | status   (환경 변수 HOST·REMOTE_PORT·LOCAL_PORT로 바꿀 수 있음)
set -uo pipefail
HOST="${HOST:-ceprj3}"; REMOTE_PORT="${REMOTE_PORT:-63007}"; LOCAL_PORT="${LOCAL_PORT:-38080}"
PIDF="${TMPDIR:-/tmp}/guardrail-ceprj3-tunnel.pid"
running() { [ -f "$PIDF" ] && kill -0 "$(cat "$PIDF")" 2>/dev/null; }
case "${1:-status}" in
  start)
    running && { echo "이미 열림 (pid $(cat "$PIDF"))"; exit 0; }
    ssh -f -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -o ServerAliveCountMax=3 \
      -R "127.0.0.1:${REMOTE_PORT}:127.0.0.1:${LOCAL_PORT}" "$HOST" || { echo "터널 실패(포트 사용 중이거나 포워딩 막힘)"; exit 1; }
    pgrep -n -f "127.0.0.1:${REMOTE_PORT}:127.0.0.1:${LOCAL_PORT}" > "$PIDF"
    echo "터널 열림: $HOST:127.0.0.1:${REMOTE_PORT} → 127.0.0.1:${LOCAL_PORT} (pid $(cat "$PIDF"))" ;;
  stop)
    running && kill "$(cat "$PIDF")" && echo "터널 닫음" || echo "열린 터널 없음"; rm -f "$PIDF" ;;
  status)
    running && echo "열림 (pid $(cat "$PIDF"))" || echo "닫힘" ;;
  *) echo "사용: $0 start|stop|status"; exit 1 ;;
esac
