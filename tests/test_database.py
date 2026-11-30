from __future__ import annotations

import unittest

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


if __name__ == "__main__":
    unittest.main()
