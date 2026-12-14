#!/usr/bin/env bash
# 서버에서 실행(deploy.sh 가 불러 줌): .env 준비 → DB·백엔드 띄우기 → 첫 실행이면 스키마 넣기 → 관리자 웹 반영.
set -euo pipefail

BASE="$HOME/guardrail"
ENV="$BASE/.env"
COMPOSE=(sudo docker compose --project-name guardrail --env-file "$ENV" -f "$BASE/infra/docker-compose.yml")

# 1) .env 가 없으면 비밀값을 새로 만든다(서버 밖으로 나가지 않음). OpenAI 키는 직접 넣는다(README 5단계).
if [ ! -f "$ENV" ]; then
  r() { openssl rand -hex "$1"; }
  umask 077
  cat > "$ENV" <<EOF
DB_USERNAME=guardrail_app
DB_PASSWORD=$(r 24)
DB_ROOT_PASSWORD=$(r 24)
JWT_SECRET=$(r 48)
WORKER_ENABLED=true
WORKER_TOKEN=$(r 32)
MLOPS_TRAINING_TOKEN=$(r 32)
OPENAI_API_KEY=
OPENAI_MODEL=
EOF
  echo ".env 를 새로 만들었습니다 ($ENV, 권한 600)."
fi

# 2) DB 먼저
"${COMPOSE[@]}" up -d db
echo "DB 준비 기다리는 중..."
for _ in $(seq 1 60); do
  [ "$(sudo docker inspect -f '{{.State.Health.Status}}' guardrail-db 2>/dev/null)" = healthy ] && break
  sleep 3
done

# 3) 테이블이 하나도 없으면 schema.sql 을 넣는다(처음 한 번만)
ROOTPW="$(grep '^DB_ROOT_PASSWORD=' "$ENV" | cut -d= -f2-)"
N="$(sudo docker exec -e MYSQL_PWD="$ROOTPW" guardrail-db mariadb -uroot -N -e \
  "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='guardrail'")"
if [ "$N" = "0" ]; then
  echo "빈 DB라 schema.sql 을 넣습니다."
  sudo docker exec -i -e MYSQL_PWD="$ROOTPW" guardrail-db mariadb -uroot < "$BASE/backend/src/main/resources/schema.sql"
fi

# 4) 백엔드 빌드·실행 (서버에서 직접 빌드. 처음엔 테스트 포함 몇 분 걸림)
"${COMPOSE[@]}" up -d --build backend
echo "백엔드 준비 기다리는 중..."
for _ in $(seq 1 80); do
  curl -fsS http://127.0.0.1:38080/actuator/health >/dev/null 2>&1 && break
  sleep 3
done
curl -fsS http://127.0.0.1:38080/actuator/health && echo

# 5) 관리자 웹
if [ -d "$BASE/admin-dist" ]; then
  sudo rsync -a --delete "$BASE/admin-dist/" /var/www/guardrail-admin/
fi
"${COMPOSE[@]}" ps
