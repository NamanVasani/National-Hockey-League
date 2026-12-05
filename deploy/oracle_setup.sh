#!/usr/bin/env bash
# One-time setup of IceEdge on an Oracle Cloud "Always Free" Ubuntu 24.04 VM (Ampere A1, arm64).
# Run on the VM as the default `ubuntu` user, after copying the bundle made by deploy/make_bundle.py:
#   scp iceedge-bundle-*.tar.gz ubuntu@<VM_IP>:~/
#   scp deploy/oracle_setup.sh ubuntu@<VM_IP>:~/
#   ssh ubuntu@<VM_IP> 'bash oracle_setup.sh iceedge-bundle-<stamp>.tar.gz <your-domain-or-IP.sslip.io>'
# Without a domain, use <VM_IP with dots replaced by dashes>.sslip.io (e.g. 129-151-10-20.sslip.io): it resolves to
# the VM and lets Caddy obtain a real HTTPS certificate. Also open TCP 80 and 443 in the VM's subnet Security List.
set -euo pipefail
BUNDLE=${1:?usage: oracle_setup.sh <bundle.tar.gz> <domain>}
DOMAIN=${2:?usage: oracle_setup.sh <bundle.tar.gz> <domain>}

sudo apt-get update
sudo apt-get install -y software-properties-common debian-keyring debian-archive-keyring apt-transport-https curl sqlite3
sudo add-apt-repository -y ppa:deadsnakes/ppa
sudo apt-get update
sudo apt-get install -y python3.11 python3.11-venv python3.11-dev build-essential

# Caddy (HTTPS reverse proxy) from its official repository
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list
sudo apt-get update && sudo apt-get install -y caddy

# Service account and project
sudo useradd --system --create-home --home-dir /srv/iceedge --shell /usr/sbin/nologin iceedge 2>/dev/null || true
sudo tar -xzf "$BUNDLE" -C /srv/iceedge
sudo chown -R iceedge:iceedge /srv/iceedge
sudo chmod 700 /srv/iceedge/data
# systemd ReadWritePaths= must exist before the probe/backup units start
sudo -u iceedge mkdir -p -m 700 /srv/iceedge/data/operations /srv/iceedge/data/backups
sudo -u iceedge python3.11 -m venv /srv/iceedge/.venv
sudo -u iceedge /srv/iceedge/.venv/bin/pip install --upgrade pip setuptools
sudo -u iceedge /srv/iceedge/.venv/bin/pip install -r /srv/iceedge/requirements.txt

# Private settings: keep the Mac's .env values; set the public origin for this server
if [ ! -f /srv/iceedge/.env ]; then sudo -u iceedge cp /srv/iceedge/.env.example /srv/iceedge/.env; fi
sudo -u iceedge sed -i "s|^ICEEDGE_PUBLIC_ORIGIN=.*|ICEEDGE_PUBLIC_ORIGIN=https://$DOMAIN|" /srv/iceedge/.env
grep -q '^ICEEDGE_PUBLIC_ORIGIN=' /srv/iceedge/.env || echo "ICEEDGE_PUBLIC_ORIGIN=https://$DOMAIN" | sudo -u iceedge tee -a /srv/iceedge/.env >/dev/null
sudo chmod 600 /srv/iceedge/.env

# systemd units (website + daily worker, health probe, daily backup)
sudo cp /srv/iceedge/deploy/iceedge.service /srv/iceedge/deploy/iceedge-probe.service /srv/iceedge/deploy/iceedge-probe.timer \
        /srv/iceedge/deploy/iceedge-backup.service /srv/iceedge/deploy/iceedge-backup.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now iceedge.service iceedge-probe.timer iceedge-backup.timer

# HTTPS
sudo cp /srv/iceedge/deploy/Caddyfile /etc/caddy/Caddyfile
sudo mkdir -p /etc/systemd/system/caddy.service.d
printf '[Service]\nEnvironment=ICEEDGE_DOMAIN=%s\n' "$DOMAIN" | sudo tee /etc/systemd/system/caddy.service.d/domain.conf >/dev/null
sudo usermod -aG iceedge caddy
sudo ICEEDGE_DOMAIN="$DOMAIN" caddy validate --config /etc/caddy/Caddyfile
sudo systemctl daemon-reload && sudo systemctl restart caddy

# Ubuntu images on Oracle ship an iptables REJECT rule; allow web traffic.
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 80 -j ACCEPT
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 443 -j ACCEPT
sudo apt-get install -y iptables-persistent && sudo netfilter-persistent save

sleep 20
curl -fsS http://127.0.0.1:8000/health && echo
echo "IceEdge is running. Open https://$DOMAIN (certificate issue can take a minute)."
