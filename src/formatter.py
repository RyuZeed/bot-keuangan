from __future__ import annotations

from src.database import PeriodSummary, Transaction
from src.parser import ParseLineError, TX_EXPENSE, TX_INCOME


def format_rupiah(amount: int) -> str:
    sign = "-" if amount < 0 else ""
    return f"{sign}Rp{abs(amount):,}".replace(",", ".")


def format_signed_rupiah(amount: int) -> str:
    if amount > 0:
        return f"+{format_rupiah(amount)}"
    return format_rupiah(amount)


def format_saved_transactions(
    saved: list[Transaction],
    *,
    sheets_enabled: bool,
) -> str:
    if len(saved) == 1:
        tx = saved[0]
        icon = "✅" if tx.tx_type == TX_INCOME else "💸"
        lines = [
            f"{icon} {tx.description}",
            f"{format_rupiah(tx.amount)} | {tx.tx_type}",
            f"📂 {tx.category}  •  #{tx.id}  •  {tx.tx_date}",
        ]
        if sheets_enabled and not tx.sheet_synced:
            lines.append("⏳ Tersimpan lokal, antre sync ke Google Sheets.")
        return "\n".join(lines)

    lines = [f"📝 {len(saved)} catatan tersimpan:"]
    total_expense = 0
    total_income = 0
    unsynced_count = 0

    for tx in saved:
        icon = "✅" if tx.tx_type == TX_INCOME else "💸"
        lines.append(
            f"{icon} #{tx.id} {tx.description} — {format_rupiah(tx.amount)} ({tx.category})"
        )
        if tx.tx_type == TX_EXPENSE:
            total_expense += tx.amount
        else:
            total_income += tx.amount
        if not tx.sheet_synced:
            unsynced_count += 1

    totals: list[str] = []
    if total_expense:
        totals.append(f"Keluar: {format_rupiah(total_expense)}")
    if total_income:
        totals.append(f"Masuk: {format_rupiah(total_income)}")
    if totals:
        lines.append("")
        lines.append(" • ".join(totals))

    if sheets_enabled and unsynced_count:
        lines.append(
            f"⏳ {unsynced_count} catatan antre sync ke Google Sheets (otomatis dicoba ulang)."
        )

    return "\n".join(lines)


def format_parse_errors(
    errors: list[ParseLineError], *, is_multiline: bool = False
) -> str:
    if len(errors) == 1 and not is_multiline:
        err = errors[0]
        return (
            f"Format belum kebaca: {err.reason}\n\n"
            "Contoh cara catat:\n"
            "• kopi 15k\n"
            "• indomaret 45rb\n"
            "• - 20000 bensin\n"
            "• /profit 500k"
        )

    lines = ["Ada baris yang belum kebaca (belum ada yang disimpan supaya tidak dobel):"]
    for err in errors[:5]:
        lines.append(f"• Baris {err.line_number} ({err.raw_line}): {err.reason}")
    if len(errors) > 5:
        lines.append(f"• ...dan {len(errors) - 5} baris lainnya")
    lines.append("\nPerbaiki baris di atas lalu kirim ulang ya.")
    return "\n".join(lines)


def format_summary(
    title: str,
    summary: PeriodSummary,
    *,
    include_profit_reminder: bool = False,
    reminder_date_label: str | None = None,
) -> str:
    date_info = (
        summary.start_date
        if summary.start_date == summary.end_date
        else f"{summary.start_date} s/d {summary.end_date}"
    )

    lines = [
        f"📊 {title}",
        f"📅 {date_info}",
        "",
        f"💸 Pengeluaran: {format_rupiah(summary.total_expense)} ({summary.expense_count}x)",
        f"💰 Pemasukan/Profit: {format_rupiah(summary.total_income)} ({summary.income_count}x)",
        f"📈 Sisa Bersih: {format_signed_rupiah(summary.net)}",
    ]

    if summary.expense_by_category:
        lines.append("")
        lines.append("📂 Pengeluaran per kategori:")
        for category, total in summary.expense_by_category:
            lines.append(f"• {category}: {format_rupiah(total)}")

    if summary.income_by_category and len(summary.income_by_category) > 1:
        lines.append("")
        lines.append("💵 Pemasukan per kategori:")
        for category, total in summary.income_by_category:
            lines.append(f"• {category}: {format_rupiah(total)}")

    if include_profit_reminder and not summary.has_profit_entry:
        label = reminder_date_label or summary.end_date
        lines.append("")
        lines.append(f"🔔 Profit harian untuk {label} belum tercatat.")
        lines.append("Ketik contoh: /profit kemarin 500k (atau /profit 500k untuk hari ini)")

    return "\n".join(lines)


def format_recent_transactions(
    transactions: list[Transaction],
    *,
    sheets_enabled: bool,
) -> str:
    if not transactions:
        return "Belum ada catatan transaksi."

    lines = [f"🧾 {len(transactions)} catatan terakhir:"]
    for tx in transactions:
        icon = "✅" if tx.tx_type == TX_INCOME else "💸"
        sync_badge = ""
        if sheets_enabled:
            sync_badge = " ☁️" if tx.sheet_synced else " ⏳"
        lines.append(
            f"{icon} #{tx.id} | {tx.tx_date} | {tx.description} "
            f"{format_rupiah(tx.amount)} ({tx.category}){sync_badge}"
        )

    lines.append("\nPakai /undo untuk hapus catatan terakhirmu, atau /hapus <id>.")
    return "\n".join(lines)


def format_help() -> str:
    return (
        "🤖 Bot Keuangan siap dipakai!\n\n"
        "📝 Cara catat belanjaan (santai, tidak wajib tanda -):\n"
        "• kopi 15k\n"
        "• indomaret 45.5rb\n"
        "• bensin 30.000\n"
        "• - 20000 parkir\n"
        "Bisa kirim banyak item sekaligus (1 baris = 1 belanjaan).\n\n"
        "💰 Cara catat profit harian:\n"
        "• /profit 500k (masuk hari ini)\n"
        "• /profit kemarin 500k (masuk tanggal kemarin)\n"
        "• + 500k profit u7 (format lama tetap bisa)\n\n"
        "📊 Perintah rekap & kelola:\n"
        "• /hari — rekap hari ini\n"
        "• /kemarin — rekap kemarin\n"
        "• /minggu — rekap 7 hari terakhir\n"
        "• /bulan — rekap bulan ini\n"
        "• /terakhir — lihat 5 catatan terakhir\n"
        "• /undo — batalkan catatan terakhirmu\n"
        "• /hapus <id> — hapus catatan berdasarkan ID\n"
        "• /sync — cek & kirim ulang antrean Google Sheets\n"
        "• /export — unduh file CSV bulan ini\n\n"
        "🕛 Setiap jam 00:00 WIB, bot otomatis kirim rekap harian + pengingat profit."
    )
