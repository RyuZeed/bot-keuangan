from __future__ import annotations

import unittest

from src.categories import detect_category
from src.parser import TX_EXPENSE, TX_INCOME, parse_amount, parse_line, parse_message


class TestCategories(unittest.TestCase):
    def test_categories_detect_expected_keywords(self) -> None:
        self.assertEqual(detect_category("es kopi susu"), "makan")
        self.assertEqual(detect_category("isi bensin pertamax"), "transport")
        self.assertEqual(detect_category("indomaret beli sabun"), "belanja")
        self.assertEqual(detect_category("top up game"), "hiburan")
        self.assertEqual(detect_category("narik duit di atm"), "ambil uang")
        self.assertEqual(detect_category("profit harian u7"), "profit")
        self.assertEqual(detect_category("gajian itemku"), "profit")

    def test_restock_category_removed(self) -> None:
        self.assertEqual(detect_category("restock ps99"), "lainnya")
        self.assertEqual(detect_category("restock blade ball"), "lainnya")

    def test_word_boundary_prevents_false_matches(self) -> None:
        # "tol" tidak boleh cocok ke "botol", "atm" tidak boleh cocok ke "batman"
        self.assertEqual(detect_category("beli botol kosong"), "lainnya")
        self.assertEqual(detect_category("kaos batman"), "lainnya")


class TestParseAmount(unittest.TestCase):
    def test_valid_amounts(self) -> None:
        cases = [
            ("20000", 20_000, False),
            ("20.000", 20_000, False),
            ("20,000", 20_000, False),
            ("1.500.000", 1_500_000, False),
            ("20k", 20_000, True),
            ("20rb", 20_000, True),
            ("20ribu", 20_000, True),
            ("2.5rb", 2_500, True),
            ("2,5k", 2_500, True),
            ("1.5jt", 1_500_000, True),
            ("1,5jt", 1_500_000, True),
            ("1.25jt", 1_250_000, True),
            ("1.500k", 1_500_000, True),
            ("Rp20.000", 20_000, True),
            ("rp 1.5jt", 1_500_000, True),
        ]
        for raw, expected_amount, expected_unit in cases:
            with self.subTest(raw=raw):
                amount, has_unit = parse_amount(raw)
                self.assertEqual(amount, expected_amount)
                self.assertEqual(has_unit, expected_unit)

    def test_invalid_amounts_rejected(self) -> None:
        for bad in ["0", "-5000", "abc", "20.5", "1.2.3", ""]:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    parse_amount(bad)


class TestParseLineAndMessage(unittest.TestCase):
    def test_legacy_formats_still_work(self) -> None:
        tx = parse_line("- 20000 kopi")
        self.assertEqual(tx.tx_type, TX_EXPENSE)
        self.assertEqual(tx.amount, 20_000)
        self.assertEqual(tx.description, "kopi")
        self.assertEqual(tx.category, "makan")

        tx_in = parse_line("+ 1.5jt profit ps99")
        self.assertEqual(tx_in.tx_type, TX_INCOME)
        self.assertEqual(tx_in.amount, 1_500_000)
        self.assertEqual(tx_in.description, "profit ps99")
        self.assertEqual(tx_in.category, "profit")

    def test_casual_formats_without_sign(self) -> None:
        tx1 = parse_line("kopi 15k")
        self.assertEqual((tx1.tx_type, tx1.amount, tx1.description, tx1.category), (TX_EXPENSE, 15_000, "kopi", "makan"))

        tx2 = parse_line("15k kopi")
        self.assertEqual((tx2.tx_type, tx2.amount, tx2.description, tx2.category), (TX_EXPENSE, 15_000, "kopi", "makan"))

        tx3 = parse_line("indomaret beli air Rp 25.000")
        self.assertEqual((tx3.tx_type, tx3.amount, tx3.description, tx3.category), (TX_EXPENSE, 25_000, "indomaret beli air", "belanja"))

        tx4 = parse_line("ayam 2 porsi 30k")
        self.assertEqual((tx4.tx_type, tx4.amount, tx4.description, tx4.category), (TX_EXPENSE, 30_000, "ayam 2 porsi", "makan"))

        tx5 = parse_line("profit harian 450k")
        self.assertEqual((tx5.tx_type, tx5.amount, tx5.description, tx5.category), (TX_INCOME, 450_000, "profit harian", "profit"))

    def test_rejects_ambiguous_small_number_without_unit(self) -> None:
        with self.assertRaises(ValueError):
            parse_line("ayam 2")

    def test_multiline_message(self) -> None:
        result = parse_message("kopi 15k\nbensin 30rb\n• indomaret 45.5rb")
        self.assertEqual(len(result.errors), 0)
        self.assertEqual(len(result.items), 3)
        self.assertEqual([item.amount for item in result.items], [15_000, 30_000, 45_500])

    def test_multiline_reports_bad_line(self) -> None:
        result = parse_message("kopi 15k\nini typo tanpa angka\nbensin 30k")
        self.assertEqual(len(result.items), 2)
        self.assertEqual(len(result.errors), 1)
        self.assertEqual(result.errors[0].line_number, 2)


if __name__ == "__main__":
    unittest.main()
