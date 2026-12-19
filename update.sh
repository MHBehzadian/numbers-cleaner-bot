#!/usr/bin/env bash
# آپدیت ربات به آخرین نسخه گیت‌هاب:  sudo bash update.sh
set -euo pipefail
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$APP_DIR"
sudo -u "${SUDO_USER:-$(id -un)}" git pull --ff-only
"$APP_DIR/.venv/bin/pip" install -r requirements.txt
systemctl restart numbers-cleaner-bot 2>/dev/null && echo "✅ آپدیت و ری‌استارت شد" || echo "✅ آپدیت شد (ربات را دستی دوباره اجرا کنید)"
