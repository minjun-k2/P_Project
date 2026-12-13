#!/usr/bin/env bash
# (내 컴퓨터에서 실행) 워커 코드와 모델·색인을 학과 서버 ceprj3의 ~/guardrail 로 올린다.
# 서버에서는 ~/guardrail 이 저장소 루트처럼 보이게 같은 폴더 구조(ai/, data/)를 쓴다.
#   사용: ai/inference/deploy/ceprj3/sync.sh [SSH 호스트(기본 ceprj3)]
# 모델·색인 폴더는 아래 M1·M2·IDX 변수로 바꾼다(관리자 웹 운영 버전의 artifact_path와 같게).
set -euo pipefail
HOST="${1:-ceprj3}"
ROOT="$(cd "$(dirname "$0")/../../../.." && pwd)"
M1="${M1:-data/models/m1/20261201-01}"
M2="${M2:-data/models/m2/20261205-01}"
IDX="${IDX:-data/index/m2/evidence-v1.0}"
for d in "$M1" "$M2" "$IDX"; do [ -d "$ROOT/$d" ] || { echo "없는 폴더: $d" >&2; exit 1; }; done

ssh "$HOST" 'mkdir -p ~/guardrail/logs ~/guardrail/data && chmod 700 ~/guardrail'
# 코드: 워커가 불러 쓰는 ai/inference·ai/rules·ai/training(m2 근거 검색). 캐시·가상환경은 빼고, 서버에 없는 파일은 지운다
rsync -az --delete --exclude '__pycache__' --exclude '.venv' --exclude '*.pyc' \
  "$ROOT/ai/" "$HOST:guardrail/ai/"
# 모델·색인: 경로 그대로(상대 경로 유지)
for d in "$M1" "$M2" "$IDX"; do
  ssh "$HOST" "mkdir -p ~/guardrail/$d"
  rsync -az --delete "$ROOT/$d/" "$HOST:guardrail/$d/"
done
echo "올림: $HOST:~/guardrail (코드 + $M1 + $M2 + $IDX)"
echo "다음: ssh $HOST 'bash ~/guardrail/ai/inference/deploy/ceprj3/check.sh'"
