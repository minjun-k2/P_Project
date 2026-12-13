#!/usr/bin/env bash
# (학과 서버에서 실행) 워커 상태와 최근 로그
G=~/guardrail; PID=$G/worker.pid
if [ -f $PID ] && kill -0 "$(cat $PID)" 2>/dev/null; then ps -o pid,etime,%cpu,rss,cmd -p "$(cat $PID)"; else echo "실행 중 아님"; fi
echo "--- 최근 로그"; tail -15 $G/logs/nohup.out 2>/dev/null
