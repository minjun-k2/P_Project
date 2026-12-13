#!/usr/bin/env bash
# (학과 서버에서 실행) 워커를 백그라운드로 띄운다. 이미 돌고 있으면 그대로 둔다.
#   사용: bash ~/guardrail/ai/inference/deploy/ceprj3/start.sh
set -euo pipefail
G=~/guardrail; PID=$G/worker.pid
[ -f $G/.env ] || { echo "~/guardrail/.env 가 없음 (worker.env.example 참고)"; exit 1; }
chmod 600 $G/.env
grep -qE '^BACKEND_URL=.+' $G/.env && grep -qE '^WORKER_TOKEN=.+' $G/.env || { echo ".env에 BACKEND_URL·WORKER_TOKEN을 채워야 함"; exit 1; }
if [ -f $PID ] && kill -0 "$(cat $PID)" 2>/dev/null; then echo "이미 실행 중 (pid $(cat $PID))"; exit 0; fi
cd $G/ai/inference
WORKER_LOG_DIR="${WORKER_LOG_DIR:-$G/logs}" CUDA_VISIBLE_DEVICES="" nohup "${PYTHON:-python3}" -m worker >> $G/logs/nohup.out 2>&1 &
echo $! > $PID
sleep 5
if kill -0 "$(cat $PID)" 2>/dev/null; then echo "워커 시작 (pid $(cat $PID)). 로그: tail -f ~/guardrail/logs/nohup.out"
else echo "워커가 바로 멈춤. 로그:"; tail -20 $G/logs/nohup.out; rm -f $PID; exit 1; fi
