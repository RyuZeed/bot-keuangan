from __future__ import annotations

import calendar
import re
from datetime import date, timedelta

_MONTHS: dict[str, int] = {
    "jan": 1,
    "januari": 1,
    "january": 1,
    "feb": 2,
    "februari": 2,
    "february": 2,
    "mar": 3,
    "maret": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "mei": 5,
    "may": 5,
    "jun": 6,
    "juni": 6,
    "june": 6,
    "jul": 7,
    "juli": 7,
    "july": 7,
    "agu": 8,
    "agt": 8,
    "agst": 8,
    "agustus": 8,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "okt": 10,
    "oktober": 10,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "des": 12,
    "desember": 12,
    "dec": 12,
    "december": 12,
}

_MONTH_NAMES_RE = "|".join(sorted(_MONTHS.keys(), key=len, reverse=True))
_TRAILING_KMRN = r"(?:\s+(?:kemarin|kemaren))?"

# Urutan dari paling spesifik ke paling umum
_ISO_DATE_RE = re.compile(
    rf"(?<!\w)(?:(?:tanggal|tgl\.?)\s+)?(\d{{4}})-(\d{{1,2}})-(\d{{1,2}}){_TRAILING_KMRN}(?!\w)",
    re.IGNORECASE,
)
_DMY_SLASH_RE = re.compile(
    rf"(?<!\w)(?:(?:tanggal|tgl\.?)\s+)?(\d{{1,2}})[/-](\d{{1,2}})(?:[/-](\d{{2,4}}))?{_TRAILING_KMRN}(?!\w)",
    re.IGNORECASE,
)
_DAY_MONTH_NAME_RE = re.compile(
    rf"(?<!\w)(?:(?:tanggal|tgl\.?)\s+)?(\d{{1,2}})\s+({_MONTH_NAMES_RE})(?:\s+(\d{{2,4}}))?{_TRAILING_KMRN}(?!\w)",
    re.IGNORECASE,
)
_TANGGAL_DAY_RE = re.compile(
    rf"(?<!\w)(?:tanggal|tgl\.?)\s+(\d{{1,2}})(?![\dkrbjt.,/]){_TRAILING_KMRN}(?!\w)",
    re.IGNORECASE,
)
_DAYS_AGO_RE = re.compile(
    r"(?<!\w)(\d{1,2})\s+hari\s+(?:yang\s+)?lalu(?!\w)",
    re.IGNORECASE,
)
_YESTERDAY_RE = re.compile(
    r"(?<!\w)(?:kemarin|kemaren|yesterday)(?!\w)",
    re.IGNORECASE,
)


def _prev_month(year: int, month: int) -> tuple[int, int]:
    if month == 1:
        return year - 1, 12
    return year, month - 1


def _normalize_year(raw_year: str) -> int:
    year = int(raw_year)
    if year < 100:
        return 2000 + year
    return year


def _safe_date(year: int, month: int, day: int, label: str) -> date:
    try:
        return date(year, month, day)
    except ValueError as exc:
        raise ValueError(f"Tanggal tidak valid: {label}") from exc


def _resolve_day_only(day: int, today: date) -> date:
    if day < 1 or day > 31:
        raise ValueError(f"Tanggal {day} tidak valid (harus 1-31).")

    if day <= today.day:
        return _safe_date(today.year, today.month, day, f"tanggal {day}")

    # Jika angka tanggal > hari ini (contoh: tgl 30 saat hari ini tgl 1),
    # otomatis mundur ke bulan sebelumnya.
    prev_y, prev_m = _prev_month(today.year, today.month)
    max_day = calendar.monthrange(prev_y, prev_m)[1]
    if day > max_day:
        raise ValueError(
            f"Bulan sebelumnya ({prev_y}-{prev_m:02d}) hanya sampai tanggal {max_day}. "
            f"Tulis lengkap dengan bulan, misal {day}/01."
        )
    return date(prev_y, prev_m, day)


def _resolve_day_month(day: int, month: int, year_raw: str | None, today: date) -> date:
    if year_raw is not None:
        return _safe_date(_normalize_year(year_raw), month, day, f"{day}/{month}/{year_raw}")

    candidate = _safe_date(today.year, month, day, f"{day}/{month}")
    if candidate > today:
        candidate = _safe_date(today.year - 1, month, day, f"{day}/{month}/{today.year - 1}")
    return candidate


def _strip_span(text: str, start: int, end: int) -> str:
    cleaned = f"{text[:start]} {text[end:]}"
    return " ".join(cleaned.split())


def extract_date_from_text(text: str, today: date) -> tuple[date | None, str]:
    """Cari penanda tanggal dalam kalimat santai dan kembalikan (tanggal, sisa_teks).

    Contoh yang didukung:
    - "profit tanggal 29 kemaren 400k" -> (2026-11-29, "profit 400k")
    - "profit tanggal 30 500k" (pada 1 Des) -> (2026-11-30, "profit 500k")
    - "profit 29/11 400k" -> (2026-11-29, "profit 400k")
    - "profit 29 nov 400k" -> (2026-11-29, "profit 400k")
    - "bensin kemarin 30k" -> (today - 1d, "bensin 30k")
    - "kopi 15k" -> (None, "kopi 15k")
    """
    m = _ISO_DATE_RE.search(text)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        return _safe_date(y, mo, d, m.group(0).strip()), _strip_span(text, m.start(), m.end())

    m = _DMY_SLASH_RE.search(text)
    if m:
        d, mo, y_raw = int(m.group(1)), int(m.group(2)), m.group(3)
        return _resolve_day_month(d, mo, y_raw, today), _strip_span(text, m.start(), m.end())

    m = _DAY_MONTH_NAME_RE.search(text)
    if m:
        d = int(m.group(1))
        mo = _MONTHS[m.group(2).lower()]
        y_raw = m.group(3)
        return _resolve_day_month(d, mo, y_raw, today), _strip_span(text, m.start(), m.end())

    m = _TANGGAL_DAY_RE.search(text)
    if m:
        d = int(m.group(1))
        return _resolve_day_only(d, today), _strip_span(text, m.start(), m.end())

    m = _DAYS_AGO_RE.search(text)
    if m:
        days_ago = int(m.group(1))
        if days_ago < 1 or days_ago > 60:
            raise ValueError("Rentang 'hari lalu' maksimal 60 hari.")
        return today - timedelta(days=days_ago), _strip_span(text, m.start(), m.end())

    m = _YESTERDAY_RE.search(text)
    if m:
        return today - timedelta(days=1), _strip_span(text, m.start(), m.end())

    return None, text.strip()


def parse_single_date_arg(raw: str, today: date) -> date:
    """Parse argumen perintah /tgl <arg> (misal: '29', '29/11', 'kemarin', '29 nov')."""
    cleaned = raw.strip()
    if not cleaned:
        return today

    if cleaned.isdigit():
        return _resolve_day_only(int(cleaned), today)

    found, leftover = extract_date_from_text(cleaned, today)
    if found is not None and not leftover:
        return found

    raise ValueError(
        f"Tanggal '{cleaned}' tidak dikenali. Contoh: /tgl 29, /tgl 29/11, atau /tgl kemarin"
    )


def parse_month_arg(raw: str, today: date) -> tuple[int, int]:
    """Parse argumen /bulan <arg> (misal: 'lalu', '11', 'nov', '2026-11')."""
    cleaned = raw.strip().lower()
    if not cleaned or cleaned in {"ini", "sekarang"}:
        return today.year, today.month
    if cleaned in {"lalu", "kemarin", "kemaren", "sebelumnya"}:
        return _prev_month(today.year, today.month)

    m_ym = re.match(r"^(\d{4})-(\d{1,2})$", cleaned)
    if m_ym:
        y, mo = int(m_ym.group(1)), int(m_ym.group(2))
        if 1 <= mo <= 12:
            return y, mo
        raise ValueError("Bulan harus antara 01 sampai 12.")

    if cleaned.isdigit():
        mo = int(cleaned)
        if 1 <= mo <= 12:
            y = today.year if mo <= today.month else today.year - 1
            return y, mo
        raise ValueError("Angka bulan harus 1 sampai 12.")

    if cleaned in _MONTHS:
        mo = _MONTHS[cleaned]
        y = today.year if mo <= today.month else today.year - 1
        return y, mo

    raise ValueError(
        f"Format bulan '{raw}' tidak dikenali. Contoh: /bulan lalu, /bulan 11, atau /bulan 2026-11"
    )
