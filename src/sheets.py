from __future__ import annotations

import logging
import re
from typing import Any, Protocol

import gspread
from google.oauth2.service_account import Credentials

from src.config import Config
from src.database import Transaction

logger = logging.getLogger(__name__)

SCOPES = (
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
)
SHEET_HEADERS = ["Waktu", "Nama", "Tipe", "Jumlah", "Keterangan", "Kategori"]
_NON_DIGIT_RE = re.compile(r"\D+")


class SheetBackend(Protocol):
    @property
    def enabled(self) -> bool: ...

    def append_transaction(self, tx: Transaction) -> None: ...

    def update_transaction(self, old_tx: Transaction, new_tx: Transaction) -> bool: ...

    def delete_transaction(self, tx: Transaction) -> bool: ...


class SheetsSync:
    """Sinkronisasi transaksi ke Google Sheets dengan lazy-connect & aman jika offline."""

    def __init__(self, config: Config) -> None:
        self._config = config
        self._worksheet: Any = None

    @property
    def enabled(self) -> bool:
        return self._config.google_sheets_enabled

    def _connect(self) -> Any:
        if not self.enabled:
            raise RuntimeError("Google Sheets belum dikonfigurasi di .env.")

        creds_dict = self._config.load_google_credentials_dict()
        if not creds_dict:
            raise RuntimeError("Kredensial Google Service Account kosong.")

        creds = Credentials.from_service_account_info(creds_dict, scopes=SCOPES)
        client = gspread.authorize(creds)
        spreadsheet = client.open_by_url(self._config.spreadsheet_url)

        if self._config.spreadsheet_worksheet:
            worksheet = spreadsheet.worksheet(self._config.spreadsheet_worksheet)
        else:
            worksheet = spreadsheet.sheet1

        # Tambahkan header hanya jika sheet masih benar-benar kosong
        first_row = worksheet.row_values(1)
        if not first_row:
            worksheet.append_row(SHEET_HEADERS, value_input_option="USER_ENTERED")

        self._worksheet = worksheet
        logger.info("Terhubung ke Google Sheets: %s", worksheet.title)
        return worksheet

    def _get_worksheet(self) -> Any:
        if self._worksheet is None:
            return self._connect()
        return self._worksheet

    def append_transaction(self, tx: Transaction) -> None:
        row = tx.to_sheet_row()
        try:
            ws = self._get_worksheet()
            ws.append_row(row, value_input_option="USER_ENTERED")
        except Exception:
            # Coba reconnect sekali bila sesi/token kedaluwarsa
            self._worksheet = None
            ws = self._connect()
            ws.append_row(row, value_input_option="USER_ENTERED")

    def _find_matching_row(self, all_values: list[list[str]], tx: Transaction) -> int | None:
        target_amount = str(tx.amount)
        start_idx = max(0, len(all_values) - 200)
        for row_num in range(len(all_values), start_idx, -1):
            row = all_values[row_num - 1]
            if len(row) < 6:
                continue
            row_amount_digits = _NON_DIGIT_RE.sub("", row[3])
            if (
                row[0].strip() == tx.created_at
                and row[1].strip() == tx.user_name
                and row[2].strip() == tx.tx_type
                and row_amount_digits == target_amount
                and row[4].strip() == tx.description
                and row[5].strip() == tx.category
            ):
                return row_num
        return None

    def update_transaction(self, old_tx: Transaction, new_tx: Transaction) -> bool:
        if not self.enabled:
            return False

        try:
            ws = self._get_worksheet()
            all_values = ws.get_all_values()
        except Exception:
            self._worksheet = None
            ws = self._connect()
            all_values = ws.get_all_values()

        row_num = self._find_matching_row(all_values, old_tx)
        if row_num is not None:
            ws.update(
                f"A{row_num}:F{row_num}",
                [new_tx.to_sheet_row()],
                value_input_option="USER_ENTERED",
            )
            return True

        # Fallback: bila baris lama belum ada/dihapus manual di Sheet, tambah sebagai baris baru
        ws.append_row(new_tx.to_sheet_row(), value_input_option="USER_ENTERED")
        return False

    def delete_transaction(self, tx: Transaction) -> bool:
        if not self.enabled:
            return False

        try:
            ws = self._get_worksheet()
            all_values = ws.get_all_values()
        except Exception:
            self._worksheet = None
            ws = self._connect()
            all_values = ws.get_all_values()

        row_num = self._find_matching_row(all_values, tx)
        if row_num is not None:
            ws.delete_rows(row_num)
            return True

        return False
