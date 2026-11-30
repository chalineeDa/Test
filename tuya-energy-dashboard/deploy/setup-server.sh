#!/usr/bin/env bash
# Install the Tuya energy dashboard on an Ubuntu VM
# (Google Cloud e2-micro, Oracle Cloud Always Free, or any Ubuntu/Debian server).
# Run from the folder that holds dashboard.py:   bash deploy/setup-server.sh
# Optional: pass your own domain or public IP:   bash deploy/setup-server.sh 203.0.113.10
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive

APP_DIR=/opt/tuya-dashboard
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if [ ! -f "$SRC_DIR/dashboard.py" ] || [ ! -f "$SRC_DIR/dashboard.html" ]; then
  echo "ไม่พบ dashboard.py / dashboard.html ใน $SRC_DIR" >&2
  exit 1
fi

echo "==> ตั้งเวลาเครื่องเป็นเวลาไทย (ใช้ตัดวันตอนเที่ยงคืน)"
sudo timedatectl set-timezone Asia/Bangkok

echo "==> ติดตั้งแพ็กเกจ"
sudo apt-get update -y
sudo apt-get install -y python3 curl gnupg debian-keyring debian-archive-keyring apt-transport-https openssl

echo "==> คัดลอกโปรแกรมไปที่ $APP_DIR"
id tuyadash >/dev/null 2>&1 || sudo useradd --system --home-dir "$APP_DIR" --shell /usr/sbin/nologin tuyadash
sudo mkdir -p "$APP_DIR"
sudo install -m 644 "$SRC_DIR/dashboard.py" "$SRC_DIR/dashboard.html" "$APP_DIR/"
# Bring the daily log over from the PC if it was uploaded too.
if [ -f "$SRC_DIR/energy_log.json" ] && [ ! -f "$APP_DIR/energy_log.json" ]; then
  sudo install -m 600 "$SRC_DIR/energy_log.json" "$APP_DIR/"
fi

NEW_PASSWORD=""
if [ ! -f "$APP_DIR/config.json" ]; then
  NEW_PASSWORD="$(openssl rand -base64 18 | tr -d '/+=' | cut -c1-16)"
  ACCESS_ID="ใส่ Access ID"; ACCESS_KEY="ใส่ Access Secret"; ENDPOINT="https://openapi.tuyaus.com"
  if [ -f "$SRC_DIR/config.json" ]; then
    # Reuse the keys from the PC's config.json if it was uploaded.
    ACCESS_ID="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1],encoding="utf-8-sig")).get("TUYA_ACCESS_ID",""))' "$SRC_DIR/config.json")"
    ACCESS_KEY="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1],encoding="utf-8-sig")).get("TUYA_ACCESS_KEY",""))' "$SRC_DIR/config.json")"
    ENDPOINT="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1],encoding="utf-8-sig")).get("TUYA_API_ENDPOINT","https://openapi.tuyaus.com"))' "$SRC_DIR/config.json")"
  fi
  python3 - "$ACCESS_ID" "$ACCESS_KEY" "$ENDPOINT" "$NEW_PASSWORD" <<'PY' | sudo tee "$APP_DIR/config.json" >/dev/null
import json, sys
aid, akey, endpoint, pw = sys.argv[1:5]
print(json.dumps({
    "TUYA_ACCESS_ID": aid,
    "TUYA_ACCESS_KEY": akey,
    "TUYA_API_ENDPOINT": endpoint,
    "DEVICE_IDS": "",
    "DASHBOARD_USER": "admin",
    "DASHBOARD_PASSWORD": pw,
    "LOG_INTERVAL_MINUTES": 10,
}, ensure_ascii=False, indent=2))
PY
fi
sudo chown -R tuyadash:tuyadash "$APP_DIR"
sudo chmod 600 "$APP_DIR/config.json"

echo "==> ตั้งให้รันอัตโนมัติ (systemd)"
sudo install -m 644 "$SRC_DIR/deploy/tuya-dashboard.service" /etc/systemd/system/tuya-dashboard.service
sudo systemctl daemon-reload
sudo systemctl enable tuya-dashboard >/dev/null
sudo systemctl restart tuya-dashboard || true

echo "==> ติดตั้ง Caddy (HTTPS อัตโนมัติ)"
if ! command -v caddy >/dev/null 2>&1; then
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor --yes -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list >/dev/null
  sudo apt-get update -y
  sudo apt-get install -y caddy
fi

TARGET="${1:-$(curl -fsS https://api.ipify.org)}"
if [[ "$TARGET" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  DOMAIN="${TARGET//./-}.sslip.io"   # free hostname that points at the IP
else
  DOMAIN="$TARGET"
fi
sudo tee /etc/caddy/Caddyfile >/dev/null <<CADDY
$DOMAIN {
	encode gzip
	reverse_proxy 127.0.0.1:8765
}
CADDY
sudo systemctl enable caddy >/dev/null
sudo systemctl restart caddy

# Oracle's Ubuntu images block everything but SSH with iptables REJECT rules;
# Google Cloud images don't (their firewall lives in the console instead).
if sudo iptables -S INPUT 2>/dev/null | grep -q -- '-j REJECT'; then
  echo "==> เปิดพอร์ต 80/443 ในไฟร์วอลล์ของเครื่อง"
  for port in 80 443; do
    sudo iptables -C INPUT -p tcp --dport "$port" -j ACCEPT 2>/dev/null \
      || sudo iptables -I INPUT 1 -p tcp --dport "$port" -j ACCEPT
  done
  if ! command -v netfilter-persistent >/dev/null 2>&1; then
    sudo apt-get install -y iptables-persistent
  fi
  sudo netfilter-persistent save >/dev/null
fi

echo
echo "================ เสร็จแล้ว ================"
echo "เปิดแดชบอร์ด:  https://$DOMAIN"
echo "ชื่อผู้ใช้:      admin"
if [ -n "$NEW_PASSWORD" ]; then
  echo "รหัสผ่าน:       $NEW_PASSWORD   (จดไว้ หรือดู/แก้ได้ใน $APP_DIR/config.json)"
else
  echo "รหัสผ่าน:       ตามที่ตั้งไว้ใน $APP_DIR/config.json"
fi
if sudo grep -q 'ใส่ Access' "$APP_DIR/config.json"; then
  echo
  echo "ยังไม่ได้ใส่คีย์ Tuya: sudo nano $APP_DIR/config.json"
  echo "แล้วรัน:            sudo systemctl restart tuya-dashboard"
fi
echo
echo "ดูสถานะ: sudo systemctl status tuya-dashboard   ดู log: sudo journalctl -u tuya-dashboard -f"
echo "ถ้าเปิดเว็บไม่ได้ ให้เช็คว่าเปิดพอร์ต 80 และ 443 ในหน้าเว็บของผู้ให้บริการแล้ว"
echo "  Google Cloud: ติ๊ก Allow HTTP / HTTPS traffic ที่ตัวเครื่อง · Oracle: Ingress Rules ใน Security List"
