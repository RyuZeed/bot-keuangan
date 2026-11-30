from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import time
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv


@dataclass(frozen=True)
class Config:
    telegram_bot_token: str
    allowed_users: tuple[int, ...]
    spreadsheet_url: str
    spreadsheet_worksheet: str
    google_credentials_file: str
    google_credentials_json: str
    database_path: Path
    timezone: ZoneInfo
    daily_summary_time: time
    daily_summary_chat_ids: tuple[int, ...]
    sync_retry_interval_seconds: int
    sync_webhook_host: str = "127.0.0.1"
    sync_webhook_port: int = 0
    sync_api_secret: str = ""

    @property
    def sync_webhook_enabled(self) -> bool:
        return bool(self.sync_webhook_port > 0 and self.sync_api_secret)

    @property
    def google_sheets_enabled(self) -> bool:
        return bool(
            self.spreadsheet_url
            and (self.google_credentials_file or self.google_credentials_json)
        )

    def load_google_credentials_dict(self) -> dict | None:
        if self.google_credentials_json:
            try:
                return json.loads(self.google_credentials_json)
            except json.JSONDecodeError as exc:
                raise ValueError(
                    "Format GOOGLE_CREDENTIALS tidak valid (harus JSON)."
                ) from exc

        if self.google_credentials_file:
            cred_path = Path(self.google_credentials_file)
            if not cred_path.exists():
                raise FileNotFoundError(
                    f"File kredensial Google tidak ditemukan: {cred_path}"
                )
            try:
                return json.loads(cred_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                raise ValueError(
                    f"Isi file {cred_path} bukan JSON yang valid."
                ) from exc

        return None


def _parse_int_list(raw: str, var_name: str) -> tuple[int, ...]:
    if not raw.strip():
        return ()
    result: list[int] = []
    for item in raw.split(","):
        cleaned = item.strip()
        if not cleaned:
            continue
        try:
            result.append(int(cleaned))
        except ValueError as exc:
            raise ValueError(
                f"{var_name} berisi nilai bukan angka: {cleaned!r}"
            ) from exc
    return tuple(dict.fromkeys(result))


def _parse_time_hhmm(raw: str) -> time:
    parts = raw.strip().split(":")
    if len(parts) != 2:
        raise ValueError(f"DAILY_SUMMARY_TIME harus berformat HH:MM, dapat: {raw!r}")
    try:
        hour, minute = int(parts[0]), int(parts[1])
        return time(hour=hour, minute=minute)
    except ValueError as exc:
        raise ValueError(
            f"DAILY_SUMMARY_TIME tidak valid: {raw!r} (contoh: 00:00)"
        ) from exc


def load_config(env_path: str | Path | None = None) -> Config:
    load_dotenv(dotenv_path=env_path)

    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise ValueError(
            "TELEGRAM_BOT_TOKEN belum diisi di file .env. "
            "Buat token baru di @BotFather lalu masukkan ke .env."
        )

    allowed_users = _parse_int_list(
        os.getenv("ALLOWED_USERS", ""), "ALLOWED_USERS"
    )
    if not allowed_users:
        raise ValueError(
            "ALLOWED_USERS belum diisi di file .env. "
            "Isi dengan Telegram User ID kamu (pisahkan dengan koma bila lebih dari satu)."
        )

    tz_name = os.getenv("TIMEZONE", "Asia/Jakarta").strip() or "Asia/Jakarta"
    try:
        tz = ZoneInfo(tz_name)
    except Exception as exc:
        raise ValueError(f"TIMEZONE tidak dikenali: {tz_name!r}") from exc

    summary_time = _parse_time_hhmm(os.getenv("DAILY_SUMMARY_TIME", "00:00"))
    summary_chat_ids = _parse_int_list(
        os.getenv("DAILY_SUMMARY_CHAT_IDS", ""), "DAILY_SUMMARY_CHAT_IDS"
    )
    if not summary_chat_ids:
        summary_chat_ids = allowed_users

    retry_raw = os.getenv("SYNC_RETRY_INTERVAL_SECONDS", "300").strip() or "300"
    try:
        retry_seconds = int(retry_raw)
        if retry_seconds < 10:
            raise ValueError
    except ValueError as exc:
        raise ValueError(
            "SYNC_RETRY_INTERVAL_SECONDS harus angka minimal 10 detik."
        ) from exc

    db_path = Path(os.getenv("DATABASE_PATH", "data/keuangan.db").strip() or "data/keuangan.db")

    webhook_host = os.getenv("SYNC_WEBHOOK_HOST", "127.0.0.1").strip() or "127.0.0.1"
    webhook_port_raw = os.getenv("SYNC_WEBHOOK_PORT", "0").strip() or "0"
    try:
        webhook_port = int(webhook_port_raw)
        if webhook_port < 0 or webhook_port > 65535:
            raise ValueError
    except ValueError as exc:
        raise ValueError("SYNC_WEBHOOK_PORT harus angka port 0-65535.") from exc

    sync_api_secret = os.getenv("SYNC_API_SECRET", "").strip()
    if webhook_port > 0 and not sync_api_secret:
        raise ValueError(
            "SYNC_API_SECRET wajib diisi jika SYNC_WEBHOOK_PORT aktif."
        )

    return Config(
        telegram_bot_token=token,
        allowed_users=allowed_users,
        spreadsheet_url=os.getenv("SPREADSHEET_URL", "").strip(),
        spreadsheet_worksheet=os.getenv("SPREADSHEET_WORKSHEET", "").strip(),
        google_credentials_file=os.getenv("GOOGLE_CREDENTIALS_FILE", "").strip(),
        google_credentials_json=os.getenv("GOOGLE_CREDENTIALS", "").strip(),
        database_path=db_path,
        timezone=tz,
        daily_summary_time=summary_time,
        daily_summary_chat_ids=summary_chat_ids,
        sync_retry_interval_seconds=retry_seconds,
        sync_webhook_host=webhook_host,
        sync_webhook_port=webhook_port,
        sync_api_secret=sync_api_secret,
    )
