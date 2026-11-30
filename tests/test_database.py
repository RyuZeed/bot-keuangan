from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from src.database import Database
from src.parser import TX_EXPENSE, TX_INCOME


class TestDatabase(unittest.TestCase):
    def setUp(self) -> None:
        self.db = Database(":memory:")

    def tearDown(self) -> None:
        self.db.close()

    def test_add_and_sheet_row_compatibility(self) -> None:
        tx = self.db.add_transaction(
            created_at="2026-11-30 10:15:00",
            tx_date="2026-11-30",
            user_id=101,
            user_name="Rio",
            tx_type=TX_EXPENSE,
            amount=25_000,
            description="kopi susu",
            category="makan",
        )
        self.assertEqual(tx.id, 1)
        self.assertFalse(tx.sheet_synced)
        self.assertEqual(
            tx.to_sheet_row(),
            ["2026-11-30 10:15:00", "Rio", "Pengeluaran", 25_000, "kopi susu", "makan"],
        )

    def test_summary_and_profit_detection(self) -> None:
        self.db.add_transaction(
            created_at="2026-11-29 09:00:00",
            tx_date="2026-11-29",
            user_id=101,
            user_name="Rio",
            tx_type=TX_EXPENSE,
            amount=20_000,
            description="kopi",
            category="makan",
        )
        self.db.add_transaction(
            created_at="2026-11-29 13:00:00",
            tx_date="2026-11-29",
            user_id=101,
            user_name="Rio",
            tx_type=TX_EXPENSE,
            amount=50_000,
            description="indomaret",
            category="belanja",
        )
        summary_before = self.db.get_summary("2026-11-29", "2026-11-29")
        self.assertEqual(summary_before.total_expense, 70_000)
        self.assertEqual(summary_before.total_income, 0)
        self.assertEqual(summary_before.net, -70_000)
        self.assertFalse(summary_before.has_profit_entry)
        self.assertEqual(summary_before.expense_by_category, (("belanja", 50_000), ("makan", 20_000)))

        self.db.add_transaction(
            created_at="2026-11-29 23:59:00",
            tx_date="2026-11-29",
            user_id=101,
            user_name="Rio",
            tx_type=TX_INCOME,
            amount=500_000,
            description="Profit harian",
            category="profit",
        )
        summary_after = self.db.get_summary("2026-11-29", "2026-11-29")
        self.assertEqual(summary_after.total_income, 500_000)
        self.assertEqual(summary_after.net, 430_000)
        self.assertTrue(summary_after.has_profit_entry)

    def test_sync_queue_and_soft_delete(self) -> None:
        tx1 = self.db.add_transaction(
            created_at="2026-11-30 10:00:00",
            tx_date="2026-11-30",
            user_id=101,
            user_name="Rio",
            tx_type=TX_EXPENSE,
            amount=15_000,
            description="kopi",
            category="makan",
        )
        tx2 = self.db.add_transaction(
            created_at="2026-11-30 11:00:00",
            tx_date="2026-11-30",
            user_id=101,
            user_name="Rio",
            tx_type=TX_EXPENSE,
            amount=30_000,
            description="bensin",
            category="transport",
        )

        self.assertEqual(self.db.count_unsynced(), 2)
        self.db.mark_sync_error(tx1.id, "timeout")
        self.db.mark_synced(tx2.id)
        self.assertEqual(self.db.count_unsynced(), 1)
        self.assertEqual([t.id for t in self.db.get_unsynced()], [tx1.id])

        # Soft delete mengeluarkan transaksi dari antrean sync & rekap
        self.assertTrue(self.db.delete_transaction(tx1.id, "2026-11-30 11:05:00"))
        self.assertEqual(self.db.count_unsynced(), 0)
        self.assertIsNone(self.db.get_by_id(tx1.id))
        summary = self.db.get_summary("2026-11-30", "2026-11-30")
        self.assertEqual(summary.total_expense, 30_000)

    def test_upsert_external_transaction_and_missing_profit_dates(self) -> None:
        st1, tx1, old1 = self.db.upsert_external_transaction(
            external_key="dashboard_itemku:2026-11-29",
            created_at="2026-11-29 23:59:00",
            tx_date="2026-11-29",
            user_id=0,
            user_name="Dashboard",
            tx_type=TX_INCOME,
            amount=400_000,
            description="Profit Itemku (PS99 Rp250.000 + BB Rp150.000)",
            category="profit",
        )
        self.assertEqual(st1, "created")
        self.assertIsNone(old1)

        # Data identik -> unchanged (anti-dobel)
        st2, tx2, _ = self.db.upsert_external_transaction(
            external_key="dashboard_itemku:2026-11-29",
            created_at="2026-11-29 23:59:00",
            tx_date="2026-11-29",
            user_id=0,
            user_name="Dashboard",
            tx_type=TX_INCOME,
            amount=400_000,
            description="Profit Itemku (PS99 Rp250.000 + BB Rp150.000)",
            category="profit",
        )
        self.assertEqual(st2, "unchanged")
        self.assertEqual(tx2.id, tx1.id)

        # Revisi nominal -> updated dengan ID sama
        st3, tx3, old3 = self.db.upsert_external_transaction(
            external_key="dashboard_itemku:2026-11-29",
            created_at="2026-11-29 23:59:00",
            tx_date="2026-11-29",
            user_id=0,
            user_name="Dashboard",
            tx_type=TX_INCOME,
            amount=450_000,
            description="Profit Itemku (PS99 Rp300.000 + BB Rp150.000)",
            category="profit",
        )
        self.assertEqual(st3, "updated")
        self.assertEqual(tx3.id, tx1.id)
        self.assertIsNotNone(old3)
        self.assertEqual(old3.amount, 400_000)

        missing = self.db.get_missing_profit_dates("2026-11-28", "2026-11-30")
        self.assertEqual(missing, ["2026-11-28", "2026-11-30"])

    def test_auto_migrates_legacy_db_without_external_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "legacy.db"
            conn = sqlite3.connect(str(db_path))
            conn.execute(
                """
                CREATE TABLE transactions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    tx_date TEXT NOT NULL,
                    user_id INTEGER NOT NULL,
                    user_name TEXT NOT NULL,
                    tx_type TEXT NOT NULL,
                    amount INTEGER NOT NULL,
                    description TEXT NOT NULL,
                    category TEXT NOT NULL,
                    sheet_synced INTEGER NOT NULL DEFAULT 0,
                    sheet_sync_error TEXT NOT NULL DEFAULT '',
                    deleted_at TEXT DEFAULT NULL
                )
                """
            )
            conn.execute(
                """
                INSERT INTO transactions (
                    created_at, tx_date, user_id, user_name,
                    tx_type, amount, description, category, sheet_synced
                )
                VALUES ('2026-11-29 10:00:00', '2026-11-29', 101, 'Rio', 'Pengeluaran', 20000, 'kopi', 'makan', 1)
                """
            )
            conn.commit()
            conn.close()

            migrated = Database(db_path)
            try:
                old_row = migrated.get_by_id(1)
                self.assertIsNotNone(old_row)
                self.assertEqual(old_row.description, "kopi")
                status, created, _ = migrated.upsert_external_transaction(
                    external_key="dashboard_itemku:2026-11-29",
                    created_at="2026-11-29 23:59:00",
                    tx_date="2026-11-29",
                    user_id=0,
                    user_name="Dashboard",
                    tx_type=TX_INCOME,
                    amount=300_000,
                    description="Profit Itemku",
                    category="profit",
                )
                self.assertEqual(status, "created")
                self.assertEqual(created.external_key, "dashboard_itemku:2026-11-29")
            finally:
                migrated.close()


if __name__ == "__main__":
    unittest.main()
