from __future__ import annotations

import logging
import sys

from src.bot import build_application
from src.config import load_config
from src.database import Database
from src.sheets import SheetsSync


def setup_logging() -> None:
    logging.basicConfig(
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        level=logging.INFO,
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)


def main() -> int:
    setup_logging()
    logger = logging.getLogger(__name__)

    try:
        config = load_config()
    except Exception as exc:
        logger.error("Konfigurasi gagal dimuat: %s", exc)
        return 1

    db = Database(config.database_path)
    sheets = SheetsSync(config) if config.google_sheets_enabled else None

    if sheets is None:
        logger.warning(
            "SPREADSHEET_URL / kredensial Google belum diisi — "
            "bot berjalan dengan penyimpanan lokal SQLite saja (%s).",
            config.database_path,
        )
    else:
        logger.info("Sinkronisasi Google Sheets aktif + backup lokal SQLite (%s).", config.database_path)

    app, _ = build_application(config=config, db=db, sheets=sheets)
    logger.info(
        "Bot Keuangan aktif untuk %d user. Rekap otomatis jam %s (%s).",
        len(config.allowed_users),
        config.daily_summary_time.strftime("%H:%M"),
        config.timezone.key,
    )

    try:
        app.run_polling(drop_pending_updates=False)
    finally:
        db.close()

    return 0


if __name__ == "__main__":
    sys.exit(main())
