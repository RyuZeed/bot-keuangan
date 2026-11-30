from __future__ import annotations

import unittest
from datetime import date

from src.date_parser import (
    extract_date_from_text,
    parse_month_arg,
    parse_single_date_arg,
)
from src.parser import TX_EXPENSE, TX_INCOME, parse_line


class TestDateParser(unittest.TestCase):
    def test_profit_tanggal_kemaren_same_month(self) -> None:
        today = date(2026, 11, 30)
        tx = parse_line("profit tanggal 29 kemaren 400k", today=today)
        self.assertEqual(tx.tx_type, TX_INCOME)
        self.assertEqual(tx.amount, 400_000)
        self.assertEqual(tx.tx_date, date(2026, 11, 29))
        self.assertEqual(tx.category, "profit")

    def test_day_only_rolls_back_to_previous_month_on_month_change(self) -> None:
        today = date(2026, 12, 1)
        tx_30 = parse_line("profit tanggal 30 500k", today=today)
        tx_1 = parse_line("profit tanggal 1 100k", today=today)

        self.assertEqual(tx_30.tx_date, date(2026, 11, 30))
        self.assertEqual(tx_30.amount, 500_000)
        self.assertEqual(tx_1.tx_date, date(2026, 12, 1))
        self.assertEqual(tx_1.amount, 100_000)

    def test_invalid_day_in_previous_month_raises_clear_error(self) -> None:
        today = date(2026, 3, 1)
        with self.assertRaises(ValueError):
            extract_date_from_text("profit tanggal 31 500k", today)

    def test_slash_month_name_and_relative_dates(self) -> None:
        today = date(2026, 11, 30)
        cases = [
            ("profit 29/11 400k", date(2026, 11, 29)),
            ("profit 29/11/2026 400k", date(2026, 11, 29)),
            ("profit 29 nov 400k", date(2026, 11, 29)),
            ("bensin kemarin 30k", date(2026, 11, 29)),
            ("bensin 2 hari lalu 30k", date(2026, 11, 28)),
        ]
        for text, expected_date in cases:
            with self.subTest(text=text):
                tx = parse_line(text, today=today)
                self.assertEqual(tx.tx_date, expected_date)

    def test_hari_hari_supermarket_not_treated_as_date(self) -> None:
        today = date(2026, 11, 30)
        tx = parse_line("hari hari 50k", today=today)
        self.assertEqual(tx.tx_type, TX_EXPENSE)
        self.assertEqual(tx.category, "belanja")
        self.assertIsNone(tx.tx_date)

    def test_single_date_and_month_args(self) -> None:
        today = date(2026, 12, 1)
        self.assertEqual(parse_single_date_arg("30", today), date(2026, 11, 30))
        self.assertEqual(parse_single_date_arg("kemarin", today), date(2026, 11, 30))
        self.assertEqual(parse_month_arg("lalu", today), (2026, 11))
        self.assertEqual(parse_month_arg("11", today), (2026, 11))
        self.assertEqual(parse_month_arg("2026-10", today), (2026, 10))


if __name__ == "__main__":
    unittest.main()
