#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${1:-$(pwd)}"
cd "$APP_DIR"

echo "==> Cek Python & venv..."
if ! command -v python3 >/dev/null 2>&1; then
  echo "Python3 belum terpasang. Jalankan: sudo apt update && sudo apt install -y python3 python3-venv python3-pip"
  exit 1
fi

if [ ! -d ".venv" ]; then
  python3 -m venv .venv
fi

echo "==> Install dependensi Python..."
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt

if [ ! -f ".env" ]; then
  cp .env.example .env
  echo "==> File .env baru dibuat dari .env.example."
  echo "    WAJIB edit .env dulu (isi TELEGRAM_BOT_TOKEN, ALLOWED_USERS, SPREADSHEET_URL)."
fi

echo "==> Selesai! Untuk tes jalan manual: .venv/bin/python main.py"
