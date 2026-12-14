#!/usr/bin/env bash
# 클라우드 VM(Ubuntu 22.04) 처음 한 번 세팅. Azure 기준, Oracle·GCP VM에서도 그대로 동작.
# 서버에서 실행: sudo bash setup_server.sh <도메인>
#   도메인 예: 공인 IP가 20.41.1.2 이면 20-41-1-2.sslip.io (가입 없이 IP로 풀리는 주소)
# 하는 일: 메모리가 작으면 스왑 2GB, Docker·Nginx·certbot 설치, (필요하면) Ubuntu 방화벽 80·443, Nginx 설정.
# HTTPS 인증서(certbot)는 Let's Encrypt 약관 동의가 필요해서 이 스크립트에서 받지 않는다(README 4단계).
set -euo pipefail

DOMAIN="${1:?도메인을 주세요. 예: sudo bash setup_server.sh 20-41-1-2.sslip.io}"
HERE="$(cd "$(dirname "$0")" && pwd)"
RUN_USER="${SUDO_USER:-$(id -un)}"
export DEBIAN_FRONTEND=noninteractive

echo "== 1) 스왑 (메모리 4GB 미만일 때만 2GB)"
MEM_MB="$(awk '/MemTotal/{print int($2/1024)}' /proc/meminfo)"
if [ "$MEM_MB" -lt 3800 ] && ! swapon --show | grep -q /swapfile; then
  fallocate -l 2G /swapfile
  chmod 600 /swapfile
  mkswap /swapfile
  swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

echo "== 2) 기본 패키지"
apt-get update
apt-get install -y ca-certificates curl gnupg rsync nginx certbot python3-certbot-nginx

echo "== 3) Docker (공식 저장소)"
if ! command -v docker >/dev/null 2>&1; then
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
    > /etc/apt/sources.list.d/docker.list
  apt-get update
  apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi
usermod -aG docker "$RUN_USER"
systemctl enable --now docker

echo "== 4) Ubuntu 방화벽"
# Azure·GCP의 Ubuntu는 안쪽 방화벽이 꺼져 있어 할 일이 없다(포트는 클라우드 콘솔에서 연다).
# Oracle 이미지는 iptables에 REJECT 줄이 있어서, 그 앞에 80·443 허용 줄을 넣는다.
N="$(iptables -L INPUT --line-numbers -n | awk '$2=="REJECT"{print $1; exit}')"
if [ -n "$N" ]; then
  apt-get install -y iptables-persistent netfilter-persistent
  for PORT in 443 80; do
    iptables -C INPUT -p tcp -m state --state NEW --dport "$PORT" -j ACCEPT 2>/dev/null \
      || iptables -I INPUT "$N" -p tcp -m state --state NEW --dport "$PORT" -j ACCEPT
  done
  netfilter-persistent save
fi
if command -v ufw >/dev/null 2>&1 && ufw status | grep -q "Status: active"; then
  ufw allow 80/tcp
  ufw allow 443/tcp
fi

echo "== 5) Nginx (관리자 웹 + /api·/internal을 Spring Boot로)"
mkdir -p /var/www/guardrail-admin
if [ ! -f /var/www/guardrail-admin/index.html ]; then
  echo '<!doctype html><title>guardrail</title><p>관리자 웹을 아직 올리지 않았습니다.</p>' > /var/www/guardrail-admin/index.html
fi
sed "s/__DOMAIN__/${DOMAIN}/g" "$HERE/nginx-guardrail.conf" > /etc/nginx/sites-available/guardrail
ln -sf /etc/nginx/sites-available/guardrail /etc/nginx/sites-enabled/guardrail
rm -f /etc/nginx/sites-enabled/default
nginx -t
systemctl reload nginx

echo "== 6) 작업 폴더"
install -d -o "$RUN_USER" -g "$RUN_USER" "/home/$RUN_USER/guardrail"

echo
echo "끝. 다음: 내 컴퓨터에서 deploy.sh 로 백엔드를 올리고, README 4단계로 HTTPS 인증서를 받는다."
echo "확인: curl -I http://${DOMAIN}/"
