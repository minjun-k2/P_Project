#!/usr/bin/env bash
# (학과 서버에서 실행) 워커를 멈춘다. 처리 중인 작업은 끝내고 멈춘다(SIGTERM).
G=~/guardrail; PID=$G/worker.pid
if [ -f $PID ] && kill -0 "$(cat $PID)" 2>/dev/null; then
  kill "$(cat $PID)"; for _ in $(seq 30); do kill -0 "$(cat $PID)" 2>/dev/null || break; sleep 1; done
  kill -0 "$(cat $PID)" 2>/dev/null && kill -9 "$(cat $PID)"
  echo "워커 멈춤"; else echo "실행 중인 워커 없음"; fi
rm -f $PID
