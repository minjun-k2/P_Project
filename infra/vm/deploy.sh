#!/usr/bin/env bash
# 내 컴퓨터에서 실행: 관리자 웹을 빌드하고, 백엔드 소스·compose·빌드 결과를 서버로 보낸 뒤 서버에서 다시 띄운다.
# 사용: infra/vm/deploy.sh <서버 공인 IP> <SSH 비밀 키 경로> [서버 사용자, 기본 azureuser]
# 처음 한 번은 서버 세팅(setup_server.sh)도 함께: infra/vm/deploy.sh <IP> <키> azureuser --setup <도메인>
set -euo pipefail

HOST="${1:?서버 IP}"; KEY="${2:?SSH 키 경로}"; RUSER="${3:-azureuser}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
DEST="$RUSER@$HOST"
SSHOPT=(-i "$KEY" -o StrictHostKeyChecking=accept-new)

if [ "${4:-}" = "--setup" ]; then
  DOMAIN="${5:?--setup 다음에 도메인}"
  ssh "${SSHOPT[@]}" "$DEST" "mkdir -p ~/guardrail-setup"
  scp "${SSHOPT[@]}" "$ROOT/infra/vm/setup_server.sh" "$ROOT/infra/vm/nginx-guardrail.conf" "$DEST:guardrail-setup/"
  ssh "${SSHOPT[@]}" "$DEST" "sudo bash ~/guardrail-setup/setup_server.sh '$DOMAIN'"
fi

echo "== 관리자 웹 빌드"
(cd "$ROOT/frontend/admin" && npm run build)

echo "== 서버로 보내기"
RS=(rsync -az -e "ssh ${SSHOPT[*]}")
ssh "${SSHOPT[@]}" "$DEST" "mkdir -p ~/guardrail/infra ~/guardrail/backend ~/guardrail/admin-dist"
"${RS[@]}" --delete --exclude build/ --exclude .gradle/ "$ROOT/backend/" "$DEST:guardrail/backend/"
"${RS[@]}" "$ROOT/infra/docker-compose.yml" "$DEST:guardrail/infra/"
"${RS[@]}" --delete "$ROOT/frontend/admin/dist/" "$DEST:guardrail/admin-dist/"

echo "== 서버에서 띄우기"
ssh "${SSHOPT[@]}" "$DEST" 'bash -s' < "$ROOT/infra/vm/remote_up.sh"
