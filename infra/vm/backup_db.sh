#!/usr/bin/env bash
# 서버에서 실행: 운영 DB를 하루 한 번 덤프해 ~/guardrail/backups 에 7개까지 보관한다.
# 설치(한 번): (crontab -l 2>/dev/null; echo "30 3 * * * bash $HOME/guardrail/infra/vm/backup_db.sh >> $HOME/guardrail/backups/backup.log 2>&1") | crontab -
# 덤프에는 사용자 질문 로그(가림 처리됨)가 들어 있으므로 서버 밖으로 옮기거나 저장소에 넣지 않는다.
set -euo pipefail

BASE="$HOME/guardrail"
OUT="$BASE/backups"
KEEP=7
mkdir -p "$OUT"
chmod 700 "$OUT"
ROOTPW="$(grep '^DB_ROOT_PASSWORD=' "$BASE/.env" | cut -d= -f2-)"
FILE="$OUT/guardrail_$(date +%Y%m%d_%H%M).sql.gz"

umask 077
sudo docker exec -e MYSQL_PWD="$ROOTPW" guardrail-db \
  mariadb-dump -uroot --single-transaction --routines --triggers --databases guardrail | gzip > "$FILE.tmp"
mv "$FILE.tmp" "$FILE"
echo "$(date '+%F %T') 백업 완료 $FILE ($(du -h "$FILE" | cut -f1))"

# 오래된 백업 지우기(최근 KEEP개만 남김)
ls -1t "$OUT"/guardrail_*.sql.gz | tail -n +$((KEEP + 1)) | xargs -r rm -f
