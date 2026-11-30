from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime, time
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

from src.bot import FinanceBotService, build_application
from src.config import Config, load_config
from src.database import Database, Transaction


class FakeSheets:
    def __init__(self, *, enabled: bool = True, fail_next: bool = False) -> None:
        self._enabled = enabled
        self.fail_next = fail_next
        self.rows: list[list[str | int]] = []

    @property
    def enabled(self) -> bool:
        return self._enabled

    def append_transaction(self, tx: Transaction) -> None:
        if self.fail_next:
            raise ConnectionError("Google Sheets sedang offline")
        self.rows.append(tx.to_sheet_row())

    def update_transaction(self, old_tx: Transaction, new_tx: Transaction) -> bool:
        if self.fail_next:
            raise ConnectionError("Google Sheets sedang offline")
        target = old_tx.to_sheet_row()
        for idx in range(len(self.rows) - 1, -1, -1):
            if self.rows[idx] == target:
                self.rows[idx] = new_tx.to_sheet_row()
                return True
        self.rows.append(new_tx.to_sheet_row())
        return False

    def delete_transaction(self, tx: Transaction) -> bool:
        target = tx.to_sheet_row()
        for idx in range(len(self.rows) - 1, -1, -1):
            if self.rows[idx] == target:
                self.rows.pop(idx)
                return True
        return False


def make_test_config() -> Config:
    return Config(
        telegram_bot_token="123456:TEST_TOKEN_DO_NOT_USE",
        allowed_users=(101, 202),
        spreadsheet_url="https://docs.google.com/spreadsheets/d/dummy/edit",
        spreadsheet_worksheet="",
        google_credentials_file="",
        google_credentials_json="",
        database_path=Path(":memory:"),
        timezone=ZoneInfo("Asia/Jakarta"),
        daily_summary_time=time(0, 0),
        daily_summary_chat_ids=(101, 202),
        sync_retry_interval_seconds=300,
    )


class TestFinanceBotService(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.config = make_test_config()
        self.db = Database(":memory:")
        self.sheets = FakeSheets(enabled=True)
        self.service = FinanceBotService(self.config, self.db, self.sheets)
        self.tz = self.config.timezone

    def tearDown(self) -> None:
        self.db.close()

    async def test_record_single_and_multiline_and_sync_to_sheets(self) -> None:
        now = datetime(2026, 11, 30, 14, 0, 0, tzinfo=self.tz)
        reply = await self.service.record_message(
            user_id=101,
            user_name="Rio",
            text="kopi 15k\nindomaret 45.5rb",
            current_time=now,
        )
        self.assertIn("2 catatan tersimpan", reply)
        self.assertIn("Rp60.500", reply)
        self.assertEqual(len(self.sheets.rows), 2)
        self.assertEqual(self.db.count_unsynced(), 0)

    async def test_multiline_with_error_saves_nothing_to_prevent_duplicates(self) -> None:
        now = datetime(2026, 11, 30, 14, 0, 0, tzinfo=self.tz)
        reply = await self.service.record_message(
            user_id=101,
            user_name="Rio",
            text="kopi 15k\nbaris salah",
            current_time=now,
        )
        self.assertIn("belum ada yang disimpan supaya tidak dobel", reply)
        self.assertIn("Baris 2 (baris salah)", reply)
        self.assertEqual(len(self.db.get_recent(10)), 0)
        self.assertEqual(len(self.sheets.rows), 0)

    async def test_offline_sheets_queues_locally_and_retries_without_duplicates(self) -> None:
        now = datetime(2026, 11, 30, 15, 0, 0, tzinfo=self.tz)
        self.sheets.fail_next = True

        reply = await self.service.record_message(
            user_id=101,
            user_name="Rio",
            text="bensin 30k",
            current_time=now,
        )
        self.assertIn("antre sync ke Google Sheets", reply)
        self.assertEqual(self.db.count_unsynced(), 1)
        self.assertEqual(len(self.sheets.rows), 0)

        # Google Sheets hidup kembali -> sync pending
        self.sheets.fail_next = False
        synced, remaining = await self.service.sync_pending()
        self.assertEqual((synced, remaining), (1, 0))
        self.assertEqual(len(self.sheets.rows), 1)

        # Panggil sync lagi -> tidak boleh dobel
        synced2, remaining2 = await self.service.sync_pending()
        self.assertEqual((synced2, remaining2), (0, 0))
        self.assertEqual(len(self.sheets.rows), 1)

    async def test_midnight_summary_reminds_profit_and_profit_kemarin_clears_it(self) -> None:
        day1 = datetime(2026, 11, 29, 18, 0, 0, tzinfo=self.tz)
        await self.service.record_message(
            user_id=101,
            user_name="Rio",
            text="ayam geprek 25k",
            current_time=day1,
        )

        midnight = datetime(2026, 11, 30, 0, 0, 5, tzinfo=self.tz)
        auto_msg = self.service.get_yesterday_summary(
            current_time=midnight, include_profit_reminder=True
        )
        self.assertIn("2026-11-29", auto_msg)
        self.assertIn("Rp25.000", auto_msg)
        self.assertIn("Profit harian untuk 2026-11-29 belum tercatat", auto_msg)

        # User balas lewat /profit kemarin 500k u7buy
        profit_reply = await self.service.record_profit(
            user_id=101,
            user_name="Rio",
            args=["kemarin", "500k", "u7buy"],
            current_time=midnight,
        )
        self.assertIn("Profit harian (u7buy)", profit_reply)
        self.assertIn("2026-11-29", profit_reply)

        after_msg = self.service.get_yesterday_summary(
            current_time=midnight, include_profit_reminder=True
        )
        self.assertIn("+Rp475.000", after_msg)
        self.assertNotIn("belum tercatat", after_msg)

    async def test_flexible_date_profit_shows_monthly_net_and_cross_month_rapel(self) -> None:
        # Tanggal 29 ada pengeluaran 300k
        nov29 = datetime(2026, 11, 29, 14, 0, 0, tzinfo=self.tz)
        await self.service.record_message(
            user_id=101, user_name="Rio", text="belanja bulanan 300k", current_time=nov29
        )

        # Tanggal 30 user ingat lalu ketik: profit tanggal 29 kemaren 400k
        nov30 = datetime(2026, 11, 30, 10, 0, 0, tzinfo=self.tz)
        reply = await self.service.record_message(
            user_id=101,
            user_name="Rio",
            text="profit tanggal 29 kemaren 400k",
            current_time=nov30,
        )
        self.assertIn("2026-11-29", reply)
        self.assertIn("Sisa pendapatan bulan 2026-11: +Rp100.000", reply)

        # Tanggal 1 Des user rapel profit tgl 30 (500k) dan tgl 1 (100k) sekaligus
        dec1 = datetime(2026, 12, 1, 9, 0, 0, tzinfo=self.tz)
        rapel = await self.service.record_message(
            user_id=101,
            user_name="Rio",
            text="profit tanggal 30 500k\nprofit tanggal 1 100k",
            current_time=dec1,
        )
        self.assertIn("[2026-11-30]", rapel)
        self.assertIn("[2026-12-01]", rapel)
        self.assertIn("Sisa pendapatan bulan 2026-11: +Rp600.000", rapel)
        self.assertIn("Sisa pendapatan bulan 2026-12: +Rp100.000", rapel)

        # Cek /bulan lalu & /tgl 30 & /belum
        bulan_lalu = self.service.get_month_summary("lalu", current_time=dec1)
        self.assertIn("Rekap Bulan 2026-11", bulan_lalu)
        self.assertIn("+Rp600.000", bulan_lalu)

        tgl_30 = self.service.get_date_summary("30", current_time=dec1)
        self.assertIn("Rekap Tanggal 2026-11-30", tgl_30)
        self.assertIn("Rp500.000", tgl_30)

        belum = self.service.get_missing_profit_text(current_time=dec1)
        self.assertIn("2026-11-28", belum)
        self.assertNotIn("2026-11-29", belum)
        self.assertNotIn("2026-11-30", belum)

    async def test_undo_and_delete_remove_from_db_and_sheets(self) -> None:
        now = datetime(2026, 11, 30, 16, 0, 0, tzinfo=self.tz)
        await self.service.record_message(
            user_id=101, user_name="Rio", text="kopi 20k", current_time=now
        )
        self.assertEqual(len(self.sheets.rows), 1)

        undo_reply = await self.service.undo_last(user_id=101, current_time=now)
        self.assertIn("dihapus", undo_reply)
        self.assertIn("Google Sheets juga sudah dihapus", undo_reply)
        self.assertEqual(len(self.sheets.rows), 0)
        self.assertEqual(len(self.db.get_recent(5)), 0)

    async def test_export_csv(self) -> None:
        now = datetime(2026, 11, 30, 16, 0, 0, tzinfo=self.tz)
        await self.service.record_message(
            user_id=101, user_name="Rio", text="kopi 20k", current_time=now
        )
        filename, payload, count = self.service.export_csv(scope="bulan", current_time=now)
        self.assertEqual(filename, "keuangan-2026-11.csv")
        self.assertEqual(count, 1)
        decoded = payload.decode("utf-8-sig")
        self.assertIn("ID,Waktu,Tanggal,Nama,Tipe,Jumlah,Keterangan,Kategori", decoded)
        self.assertIn("kopi,makan", decoded)

    def test_build_application_registers_handlers_and_jobs(self) -> None:
        app, _ = build_application(self.config, self.db, self.sheets)
        self.assertIsNotNone(app.job_queue)
        job_names = {job.name for job in app.job_queue.jobs()}
        self.assertIn("daily_summary", job_names)
        self.assertIn("sheet_sync_retry", job_names)

    def test_load_config_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            env_file = Path(tmpdir) / ".env"
            env_file.write_text(
                "TELEGRAM_BOT_TOKEN=dummy_token\n"
                "ALLOWED_USERS=111,222\n"
                "DAILY_SUMMARY_TIME=00:00\n",
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {}, clear=True):
                cfg = load_config(env_path=env_file)
            self.assertEqual(cfg.allowed_users, (111, 222))
            self.assertEqual(cfg.daily_summary_chat_ids, (111, 222))
            self.assertFalse(cfg.google_sheets_enabled)


if __name__ == "__main__":
    unittest.main()
