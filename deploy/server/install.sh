#!/bin/sh
# Runs INSIDE the policycheck room (as root). Installs or updates the app from /root/policycheck.tgz.
set -eu
export DEBIAN_FRONTEND=noninteractive
if ! command -v python3 >/dev/null || ! dpkg -s python3-venv >/dev/null 2>&1; then
  apt-get update -qq
  apt-get install -y -qq python3 python3-venv ca-certificates curl fonts-noto-core fonts-noto-cjk >/dev/null
fi
id pc >/dev/null 2>&1 || useradd --system --no-create-home --home-dir /var/lib/policycheck --shell /usr/sbin/nologin pc
id pcguard >/dev/null 2>&1 || useradd --system --no-create-home --home-dir /var/log/pc-guard --shell /usr/sbin/nologin pcguard
mkdir -p /opt/policycheck/app /var/lib/policycheck /var/tmp/pc-scan /var/log/pc-guard
rm -rf /opt/policycheck/app.new && mkdir /opt/policycheck/app.new
printf "net.ipv6.conf.all.disable_ipv6=1
net.ipv6.conf.default.disable_ipv6=1
" > /etc/sysctl.d/90-no-ipv6.conf
sysctl -q -p /etc/sysctl.d/90-no-ipv6.conf || true
tar -xzf /root/policycheck.tgz -C /opt/policycheck/app.new
rm -rf /opt/policycheck/app && mv /opt/policycheck/app.new /opt/policycheck/app
cd /opt/policycheck/app
[ -x /opt/policycheck/venv/bin/python ] || python3 -m venv /opt/policycheck/venv
/opt/policycheck/venv/bin/pip install -q --upgrade pip
/opt/policycheck/venv/bin/pip install -q -r requirements.txt
export PLAYWRIGHT_BROWSERS_PATH=/opt/policycheck/browsers
/opt/policycheck/venv/bin/playwright install-deps chromium >/dev/null 2>&1 || \
  apt-get install -y -qq libnss3 libnspr4 libatk1.0-0t64 libatk-bridge2.0-0t64 libcups2t64 libdrm2 libxkbcommon0 \
    libxcomposite1 libxdamage1 libxfixes3 libxrandr2 libgbm1 libpango-1.0-0 libcairo2 libasound2t64 libatspi2.0-0t64 >/dev/null
/opt/policycheck/venv/bin/playwright install chromium --only-shell
if ! command -v cloudflared >/dev/null; then
  curl -fsSL -o /tmp/cf.deb https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64.deb
  dpkg -i /tmp/cf.deb >/dev/null && rm /tmp/cf.deb
fi
cp deploy/server/*.service /etc/systemd/system/
# Code, venv and browser stay root-owned (read-only for the app); only data and scan temp are writable.
chown -R root:root /opt/policycheck
chmod -R go-w,a+rX /opt/policycheck
chown -R pc:pc /var/lib/policycheck /var/tmp/pc-scan
chmod 700 /var/lib/policycheck
chown -R pcguard:pcguard /var/log/pc-guard
install -d -m 700 /etc/policycheck
systemctl daemon-reload
systemctl enable --now pc-guard pc-app
[ -f /etc/policycheck/tunnel.json ] && systemctl enable --now pc-tunnel || echo "tunnel credentials not installed yet"
systemctl reset-failed pc-guard pc-app 2>/dev/null || true
systemctl restart pc-guard pc-app
echo "installed"
