#!/bin/bash
# =====================================================================
#  BHA Social Hub - automatic installer for an Oracle Cloud free server
#  (Ubuntu 24.04). Paste this whole file into "Cloud-init script" when
#  creating the server. It installs everything by itself in ~10 minutes.
# =====================================================================

# ====== CHANGE ONLY THIS LINE: your GitHub name / repository name ======
GITHUB_REPO="YOUR-GITHUB-NAME/bha-social-hub"
# ======================================================================

exec > /var/log/bha-install.log 2>&1
set -eux
export DEBIAN_FRONTEND=noninteractive
APP_DIR=/opt/bha-social-hub
DATA_DIR=/var/lib/bha-social-hub

# --- 1. A little extra memory (swap) so the 1 GB server never runs out ---
if [ ! -f /swapfile ]; then
  fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

# --- 2. Software ---
echo iptables-persistent iptables-persistent/autosave_v4 boolean true | debconf-set-selections
echo iptables-persistent iptables-persistent/autosave_v6 boolean true | debconf-set-selections
apt-get update
apt-get install -y python3-venv python3-pip caddy curl tar iptables-persistent

# --- 3. Open web ports 80/443 in the server's own firewall (Oracle blocks them by default) ---
for PORT in 443 80; do
  if ! iptables -C INPUT -p tcp --dport $PORT -j ACCEPT 2>/dev/null; then
    LINE=$(iptables -L INPUT --line-numbers | awk '/REJECT/ {print $1; exit}')
    if [ -n "$LINE" ]; then iptables -I INPUT "$LINE" -p tcp --dport $PORT -j ACCEPT
    else iptables -A INPUT -p tcp --dport $PORT -j ACCEPT; fi
  fi
done
netfilter-persistent save

# --- 4. Download the code from GitHub ---
cat > /usr/local/bin/bha-update <<EOF
#!/bin/bash
# Re-downloads the latest code from GitHub and restarts. Run: sudo bha-update
set -e
rm -rf /tmp/bha-src && mkdir -p /tmp/bha-src
curl -fsSL "https://github.com/${GITHUB_REPO}/archive/HEAD.tar.gz" | tar xz -C /tmp/bha-src
SRC=\$(dirname "\$(dirname "\$(find /tmp/bha-src -path '*/app/main.py' | head -1)")")
mkdir -p ${APP_DIR}
rm -rf ${APP_DIR}/app && cp -r "\$SRC/app" "\$SRC/requirements.txt" ${APP_DIR}/
[ -d ${APP_DIR}/venv ] || python3 -m venv ${APP_DIR}/venv
${APP_DIR}/venv/bin/pip install --quiet --upgrade pip
${APP_DIR}/venv/bin/pip install --quiet -r ${APP_DIR}/requirements.txt
chown -R bha:bha ${APP_DIR}
systemctl restart bha-social-hub 2>/dev/null || true
echo "Updated."
EOF
chmod +x /usr/local/bin/bha-update
id bha >/dev/null 2>&1 || useradd --system --home ${APP_DIR} --shell /usr/sbin/nologin bha
mkdir -p ${DATA_DIR} && chown bha:bha ${DATA_DIR}
/usr/local/bin/bha-update

# --- 5. Settings: public address (free HTTPS name based on the server's IP) ---
IP=$(curl -fsS https://api.ipify.org || curl -fsS https://ifconfig.me)
HOST="${IP//./-}.sslip.io"
cat > /etc/bha-social-hub.env <<EOF
BASE_URL=https://${HOST}
DATA_DIR=${DATA_DIR}
TIMEZONE=Asia/Karachi
PORT=8000
GITHUB_REPO=${GITHUB_REPO}
EOF

# --- 6. Run it as a service that starts by itself and restarts if it ever crashes ---
cat > /etc/systemd/system/bha-social-hub.service <<EOF
[Unit]
Description=BHA Social Hub
After=network-online.target
Wants=network-online.target

[Service]
User=bha
WorkingDirectory=${APP_DIR}
EnvironmentFile=/etc/bha-social-hub.env
ExecStart=${APP_DIR}/venv/bin/python -m app.main
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now bha-social-hub

# --- 7. HTTPS (automatic free certificate) ---
cat > /etc/caddy/Caddyfile <<EOF
${HOST} {
    reverse_proxy 127.0.0.1:8000
}
http://${IP} {
    redir https://${HOST}{uri}
}
EOF
systemctl restart caddy

echo "BHA Social Hub installed: https://${HOST}" | tee /var/log/bha-install-done.txt
