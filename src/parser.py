from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from src.categories import detect_category, looks_like_income
from src.date_parser import extract_date_from_text

TX_INCOME = "Pemasukan"
TX_EXPENSE = "Pengeluaran"

_AMOUNT_PATTERN = re.compile(
    r"^(?:rp\.?\s*)?(\d+(?:[.,]\d+)*)\s*(juta|jt|ribu|rbu|rb|k)?$",
    re.IGNORECASE,
)
_THOUSANDS_DOT_RE = re.compile(r"^\d{1,3}(?:\.\d{3})+$")
_THOUSANDS_COMMA_RE = re.compile(r"^\d{1,3}(?:,\d{3})+$")
_DECIMAL_RE = re.compile(r"^\d+[.,]\d{1,2}$")
_RP_SPACE_RE = re.compile(r"\brp\.?\s+(?=\d)", re.IGNORECASE)

_MULTIPLIERS: dict[str, int] = {
    "juta": 1_000_000,
    "jt": 1_000_000,
    "ribu": 1_000,
    "rbu": 1_000,
    "rb": 1_000,
    "k": 1_000,
}


@dataclass(frozen=True)
class ParsedTransaction:
    tx_type: str
    amount: int
    description: str
    category: str
    tx_date: date | None = None


@dataclass(frozen=True)
class ParseLineError:
    line_number: int
    raw_line: str
    reason: str


@dataclass(frozen=True)
class ParseBatchResult:
    items: list[ParsedTransaction]
    errors: list[ParseLineError]


def parse_amount(raw: str) -> tuple[int, bool]:
    """Parse nominal Rupiah menjadi (jumlah_int, punya_suffix_atau_rp).

    Mendukung:
    - 20000, 20.000, 20,000, 1.500.000
    - 20k, 20rb, 20ribu, 1.5jt, 1,5jt, 2.5rb
    - Rp20.000, rp 20k
    """
    cleaned = raw.strip()
    if not cleaned:
        raise ValueError("Nominal kosong.")

    has_rp = cleaned.lower().startswith("rp")
    match = _AMOUNT_PATTERN.match(cleaned)
    if not match:
        raise ValueError(f"Format nominal tidak dikenali: {raw}")

    num_str, suffix = match.groups()
    suffix_lower = suffix.lower() if suffix else ""
    multiplier = _MULTIPLIERS.get(suffix_lower, 1)
    has_unit = bool(suffix_lower or has_rp)

    if suffix_lower:
        if _THOUSANDS_DOT_RE.match(num_str):
            value = Decimal(num_str.replace(".", ""))
        elif _THOUSANDS_COMMA_RE.match(num_str):
            value = Decimal(num_str.replace(",", ""))
        elif _DECIMAL_RE.match(num_str):
            value = Decimal(num_str.replace(",", "."))
        elif num_str.isdigit():
            value = Decimal(num_str)
        else:
            raise ValueError(f"Angka tidak valid: {raw}")
    else:
        if num_str.isdigit():
            value = Decimal(num_str)
        elif _THOUSANDS_DOT_RE.match(num_str):
            value = Decimal(num_str.replace(".", ""))
        elif _THOUSANDS_COMMA_RE.match(num_str):
            value = Decimal(num_str.replace(",", ""))
        else:
            raise ValueError(
                f"Angka desimal tanpa satuan tidak jelas: {raw} (contoh: 1.5jt atau 20.000)"
            )

    try:
        total = int((value * multiplier).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    except InvalidOperation as exc:
        raise ValueError(f"Angka tidak valid: {raw}") from exc

    if total <= 0:
        raise ValueError("Nominal harus lebih dari 0.")

    return total, has_unit


def _try_parse_token(token: str) -> tuple[int, bool] | None:
    try:
        return parse_amount(token)
    except ValueError:
        return None


def parse_line(raw_line: str, *, today: date | None = None) -> ParsedTransaction:
    """Parse 1 baris catatan transaksi (termasuk tanggal bebas jika disebutkan).

    Contoh yang didukung:
    - `- 20000 kopi`, `-20k kopi`, `+ 500k profit`
    - `kopi 15k`, `es kopi susu 22rb`, `indomaret 45.5rb`
    - `profit tanggal 29 kemaren 400k`, `profit tanggal 30 500k`
    - `bensin tanggal 29 30k`, `kopi 29/11 15k`
    """
    line = raw_line.strip()
    if not line:
        raise ValueError("Baris kosong.")

    # Bersihkan bullet ringan (* atau •) di awal baris
    if line.startswith(("• ", "* ")):
        line = line[2:].strip()

    explicit_type: str | None = None
    if line.startswith("+"):
        explicit_type = TX_INCOME
        line = line[1:].strip()
    elif line.startswith("-"):
        explicit_type = TX_EXPENSE
        line = line[1:].strip()

    if not line:
        raise ValueError("Nominal dan keterangan belum diisi.")

    parsed_date: date | None = None
    if today is not None:
        parsed_date, line = extract_date_from_text(line, today)
        if not line:
            raise ValueError("Nominal belum diisi. Contoh: profit tanggal 29 400k")

    # Satukan "Rp 20.000" -> "Rp20.000" supaya dianggap 1 token nominal
    normalized = _RP_SPACE_RE.sub("Rp", line)
    tokens = normalized.split()
    if not tokens:
        raise ValueError("Nominal belum diisi.")

    amount: int | None = None
    has_unit = False
    desc_tokens: list[str] = []

    first_parsed = _try_parse_token(tokens[0])
    last_parsed = _try_parse_token(tokens[-1]) if len(tokens) > 1 else None

    if len(tokens) == 1:
        if first_parsed is None:
            raise ValueError("Tidak ada nominal. Contoh: kopi 15k atau - 20000 kopi")
        if explicit_type is None:
            raise ValueError(
                "Tulis keterangannya juga ya. Contoh: kopi 15k atau profit tanggal 29 400k"
            )
        amount, has_unit = first_parsed
        desc_tokens = []
    elif first_parsed is not None and last_parsed is None:
        amount, has_unit = first_parsed
        desc_tokens = tokens[1:]
    elif last_parsed is not None and first_parsed is None:
        amount, has_unit = last_parsed
        desc_tokens = tokens[:-1]
    elif first_parsed is not None and last_parsed is not None:
        # Jika awal & akhir sama-sama angka (misal "20k kopi 2" vs "2 kopi 20k"),
        # prioritaskan yang punya satuan (k/rb/jt/Rp) atau angka yang lebih besar.
        if last_parsed[1] and not first_parsed[1]:
            amount, has_unit = last_parsed
            desc_tokens = tokens[:-1]
        elif first_parsed[1] and not last_parsed[1]:
            amount, has_unit = first_parsed
            desc_tokens = tokens[1:]
        elif last_parsed[0] >= first_parsed[0]:
            amount, has_unit = last_parsed
            desc_tokens = tokens[:-1]
        else:
            amount, has_unit = first_parsed
            desc_tokens = tokens[1:]
    else:
        raise ValueError(
            "Nominal tidak ditemukan di awal atau akhir. Contoh: kopi 15k"
        )

    assert amount is not None
    # Cegah salah catat kalimat biasa yang kebetulan ada angka kecil (misal "ayam 2")
    if explicit_type is None and not has_unit and amount < 100:
        raise ValueError(
            f"Nominal Rp{amount} kelihatan terlalu kecil — maksudnya {amount}k / {amount}rb?"
        )

    description = " ".join(desc_tokens).strip()
    if explicit_type is not None:
        tx_type = explicit_type
    elif looks_like_income(description):
        tx_type = TX_INCOME
    else:
        tx_type = TX_EXPENSE

    if not description or (tx_type == TX_INCOME and description.lower() == "profit"):
        description = "Profit harian" if tx_type == TX_INCOME else "Pengeluaran"

    category = detect_category(description)
    if tx_type == TX_INCOME and category == "lainnya" and description.lower() == "profit harian":
        category = "profit"

    return ParsedTransaction(
        tx_type=tx_type,
        amount=amount,
        description=description,
        category=category,
        tx_date=parsed_date,
    )


def parse_message(text: str, *, today: date | None = None) -> ParseBatchResult:
    """Parse satu pesan Telegram yang bisa berisi 1 atau banyak baris belanjaan/profit."""
    items: list[ParsedTransaction] = []
    errors: list[ParseLineError] = []

    for idx, raw_line in enumerate(text.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped:
            continue
        try:
            items.append(parse_line(stripped, today=today))
        except ValueError as exc:
            errors.append(
                ParseLineError(line_number=idx, raw_line=stripped, reason=str(exc))
            )

    return ParseBatchResult(items=items, errors=errors)
