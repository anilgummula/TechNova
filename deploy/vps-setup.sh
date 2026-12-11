#!/usr/bin/env bash
# One-time server hardening for a fresh Ubuntu 22.04/24.04 VPS. Run as root:  bash vps-setup.sh [username]
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "Run as root"; exit 1; }
USER_NAME="${1:-technova}"
export DEBIAN_FRONTEND=noninteractive

echo "==> Updating packages"
apt-get update -y && apt-get upgrade -y
apt-get install -y ca-certificates curl ufw fail2ban unzip unattended-upgrades gnupg

echo "==> Docker"
command -v docker >/dev/null || curl -fsSL https://get.docker.com | sh

echo "==> User '$USER_NAME'"
id "$USER_NAME" &>/dev/null || adduser --disabled-password --gecos "" "$USER_NAME"
usermod -aG docker "$USER_NAME"
if [ -f /root/.ssh/authorized_keys ]; then
  mkdir -p "/home/$USER_NAME/.ssh"
  cp /root/.ssh/authorized_keys "/home/$USER_NAME/.ssh/authorized_keys"
  chown -R "$USER_NAME:$USER_NAME" "/home/$USER_NAME/.ssh"
  chmod 700 "/home/$USER_NAME/.ssh" && chmod 600 "/home/$USER_NAME/.ssh/authorized_keys"
fi
mkdir -p /opt/technova && chown "$USER_NAME:$USER_NAME" /opt/technova

echo "==> Docker log rotation (stops logs filling the disk)"
if [ ! -f /etc/docker/daemon.json ]; then
  cat > /etc/docker/daemon.json <<'JSON'
{ "log-driver": "json-file", "log-opts": { "max-size": "10m", "max-file": "3" } }
JSON
  systemctl restart docker
fi

echo "==> Firewall: only SSH, HTTP, HTTPS"
ufw default deny incoming
ufw default allow outgoing
ufw allow 22/tcp
ufw allow 80/tcp
ufw allow 443/tcp
ufw --force enable

echo "==> 4 GB swap (Docker builds can spike memory)"
if ! swapon --show | grep -q .; then
  fallocate -l 4G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

systemctl enable --now fail2ban unattended-upgrades

cat <<MSG

Done. Next:
  1. In a NEW terminal, confirm you can log in:  ssh $USER_NAME@<server-ip>
  2. Only after that works, disable root/password SSH login:
       sed -i 's/^#\?PermitRootLogin.*/PermitRootLogin no/; s/^#\?PasswordAuthentication.*/PasswordAuthentication no/' /etc/ssh/sshd_config
       systemctl restart ssh
  3. Upload TechNova to /opt/technova and follow DEPLOY_VPS.md
MSG
