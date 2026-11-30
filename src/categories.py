from __future__ import annotations

import re

# Kategori otomatis (tanpa "restock" sesuai permintaan)
CATEGORIES: dict[str, tuple[str, ...]] = {
    "profit": (
        "profit harian",
        "profit bb",
        "profit ps99",
        "profit",
        "gajian itemku",
        "gajian u7",
        "gajian",
        "omzet",
        "pemasukan",
    ),
    "makan": (
        "mi ayam",
        "mie ayam",
        "nasi padang",
        "ayam geprek",
        "es teh",
        "kopi susu",
        "bakso",
        "nasi",
        "mie",
        "ayam",
        "kopi",
        "makan",
        "minum",
        "teh",
        "warteg",
        "geprek",
        "sate",
        "soto",
        "snack",
        "roti",
        "gofood",
        "grabfood",
        "shopeefood",
        "kfc",
        "mcd",
        "mixue",
        "boba",
        "jus",
        "sarapan",
        "lunch",
        "dinner",
    ),
    "transport": (
        "tambal ban",
        "isi bensin",
        "bensin",
        "pertalite",
        "pertamax",
        "gojek",
        "grab",
        "ojol",
        "tol",
        "parkir",
        "angkot",
        "kereta",
        "servis",
        "oli",
    ),
    "belanja": (
        "hari hari",
        "indomaret",
        "alfamart",
        "alfamidi",
        "supermarket",
        "warung",
        "jajan",
        "belanja",
        "shopee",
        "tokped",
        "tokopedia",
        "lazada",
        "galon",
        "sabun",
        "beras",
        "telur",
        "laundry",
        "pulsa",
        "kuota",
        "listrik",
        "token",
    ),
    "hiburan": (
        "top up",
        "topup",
        "game",
        "netflix",
        "bioskop",
        "spotify",
        "youtube",
        "steam",
        "nonton",
    ),
    "ambil uang": (
        "narik duit",
        "tarik tunai",
        "ambil uang",
        "atm",
    ),
}

# Kata kunci yang otomatis dianggap Pemasukan bila user tidak menulis tanda +/-
INCOME_KEYWORDS: tuple[str, ...] = (
    "profit",
    "gajian",
    "omzet",
    "pemasukan",
    "bonus",
    "cashback",
)

_COMPILED_CATEGORIES: list[tuple[str, tuple[re.Pattern[str], ...]]] = [
    (
        category,
        tuple(
            re.compile(rf"(?<!\w){re.escape(keyword)}(?!\w)", re.IGNORECASE)
            for keyword in keywords
        ),
    )
    for category, keywords in CATEGORIES.items()
]

_COMPILED_INCOME_KEYWORDS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(rf"(?<!\w){re.escape(keyword)}(?!\w)", re.IGNORECASE)
    for keyword in INCOME_KEYWORDS
)


def detect_category(description: str) -> str:
    text = description.strip()
    if not text:
        return "lainnya"
    for category, patterns in _COMPILED_CATEGORIES:
        if any(pattern.search(text) for pattern in patterns):
            return category
    return "lainnya"


def looks_like_income(description: str) -> bool:
    text = description.strip()
    if not text:
        return False
    return any(pattern.search(text) for pattern in _COMPILED_INCOME_KEYWORDS)
