#!/usr/bin/env bash
# نصب کامل ربات پاک‌سازی روی سرور لینوکس (Ubuntu / Debian)
#   sudo bash install.sh
# - پایتون و venv را نصب می‌کند
# - کتابخانه‌ها را نصب می‌کند
# - فایل .env را با پرسیدن سؤال می‌سازد (اگر نباشد)
# - سرویس systemd می‌سازد تا ربات همیشه روشن بماند و بعد از ریبوت خودش بالا بیاید
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVICE="numbers-cleaner-bot"
RUN_USER="${SUDO_USER:-$(id -un)}"

say() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }

if [ "$(id -u)" -ne 0 ]; then
  echo "لطفاً با sudo اجرا کنید:  sudo bash install.sh"
  exit 1
fi

# ---------------------------------------------------------------- 1. پایتون
say "نصب پایتون"
if command -v apt-get >/dev/null 2>&1; then
  apt-get update -y
  apt-get install -y python3 python3-venv python3-pip
elif command -v dnf >/dev/null 2>&1; then
  dnf install -y python3 python3-pip
elif command -v yum >/dev/null 2>&1; then
  yum install -y python3 python3-pip
fi
python3 -c 'import sys; assert sys.version_info >= (3, 8), "Python 3.8+ لازم است"'

# ---------------------------------------------------------------- 2. کتابخانه‌ها
say "ساخت محیط مجازی و نصب کتابخانه‌ها"
python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install --upgrade pip
"$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/requirements.txt"

# ---------------------------------------------------------------- 3. تنظیمات
if [ ! -f "$APP_DIR/.env" ]; then
  say "تنظیمات ربات (بعداً هم در فایل .env قابل تغییر است)"
  ask() {  # ask VAR "سؤال" [اختیاری]
    local val=""
    while :; do
      if ! read -r -p "$2: " val </dev/tty; then
        echo "نمی‌توانم سؤال بپرسم (ترمینال نیست). فایل .env.example را به .env کپی و پر کنید، بعد دوباره اجرا کنید."
        exit 1
      fi
      [ -n "$val" ] || [ "${3:-}" = "optional" ] && break
      echo "  این مورد لازم است."
    done
    printf -v "$1" '%s' "$val"
  }
  ask API_ID    "API_ID (از my.telegram.org)"
  ask API_HASH  "API_HASH (از my.telegram.org)"
  ask BOT_TOKEN "BOT_TOKEN (از @BotFather)"
  ask ADMIN_ID  "ADMIN_ID آیدی عددی شما (از @userinfobot)"
  ask CHANNEL   "کانال (@username یا -100...) — اختیاری، Enter بزنید برای رد شدن" optional
  ask PROXY     "پروکسی مثل socks5://127.0.0.1:1080 — اختیاری، Enter برای رد شدن" optional
  cat > "$APP_DIR/.env" <<EOF
API_ID=$API_ID
API_HASH=$API_HASH
BOT_TOKEN=$BOT_TOKEN
ADMIN_ID=$ADMIN_ID
CHANNEL=$CHANNEL
PROXY=$PROXY
EOF
  chmod 600 "$APP_DIR/.env"
else
  say "فایل .env از قبل هست؛ دست نمی‌خورد"
fi

mkdir -p "$APP_DIR/data"
chown -R "$RUN_USER":"$(id -gn "$RUN_USER")" "$APP_DIR"

# ---------------------------------------------------------------- 4. سرویس
if [ -d /run/systemd/system ]; then
  say "ساخت سرویس $SERVICE"
  cat > "/etc/systemd/system/$SERVICE.service" <<EOF
[Unit]
Description=Numbers cleaner Telegram bot
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$RUN_USER
WorkingDirectory=$APP_DIR
ExecStart=$APP_DIR/.venv/bin/python $APP_DIR/bot.py
Restart=always
RestartSec=10
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
EOF
  systemctl daemon-reload
  systemctl enable "$SERVICE"
  systemctl restart "$SERVICE"
  sleep 3
  systemctl --no-pager --lines=15 status "$SERVICE" || true
  say "تمام شد ✅  ربات روشن است. در تلگرام به ربات /start بدهید."
  echo "لاگ زنده:        journalctl -u $SERVICE -f"
  echo "ری‌استارت:        sudo systemctl restart $SERVICE"
  echo "خاموش کردن:      sudo systemctl stop $SERVICE"
else
  say "systemd پیدا نشد؛ ربات را دستی اجرا کنید:"
  echo "cd $APP_DIR && .venv/bin/python bot.py"
fi
