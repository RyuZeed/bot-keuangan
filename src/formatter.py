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
    profit_recap_block: str = "",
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
        if profit_recap_block:
            lines.append("")
            lines.append(profit_recap_block)
        return "\n".join(lines)

    lines = [f"📝 {len(saved)} catatan tersimpan:"]
    total_expense = 0
    total_income = 0
    unsynced_count = 0

    for tx in saved:
        icon = "✅" if tx.tx_type == TX_INCOME else "💸"
        lines.append(
            f"{icon} #{tx.id} [{tx.tx_date}] {tx.description} — {format_rupiah(tx.amount)} ({tx.category})"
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

    if profit_recap_block:
        lines.append("")
        lines.append(profit_recap_block)

    return "\n".join(lines)


def format_profit_impact_block(
    day_summaries: list[tuple[str, PeriodSummary]],
    month_summaries: list[tuple[str, PeriodSummary]],
) -> str:
    lines: list[str] = []
    for tx_date, day_sum in day_summaries:
        lines.append(f"📅 Rekap {tx_date}:")
        lines.append(
            f"💸 Keluar: {format_rupiah(day_sum.total_expense)} | "
            f"💰 Masuk/Profit: {format_rupiah(day_sum.total_income)}"
        )
        lines.append(f"📈 Sisa hari itu: {format_signed_rupiah(day_sum.net)}")

    for ym, month_sum in month_summaries:
        if lines:
            lines.append("")
        lines.append(f"🗓️ Total Bulan {ym}:")
        lines.append(
            f"💸 Pengeluaran: {format_rupiah(month_sum.total_expense)} | "
            f"💰 Profit/Masuk: {format_rupiah(month_sum.total_income)}"
        )
        lines.append(f"📈 Sisa pendapatan bulan {ym}: {format_signed_rupiah(month_sum.net)}")

    return "\n".join(lines)


def format_auto_profit_notification(
    action: str,
    new_tx: Transaction,
    old_tx: Transaction | None,
    day_summary: PeriodSummary,
    month_summary: PeriodSummary,
    *,
    sheets_enabled: bool,
) -> str:
    ym = new_tx.tx_date[:7]
    if action == "updated" and old_tx is not None:
        header = (
            f"🔄 Revisi Profit Otomatis ({new_tx.tx_date})\n"
            f"{new_tx.description}\n"
            f"Lama: {format_rupiah(old_tx.amount)} → Baru: {format_rupiah(new_tx.amount)} (#{new_tx.id})"
        )
    else:
        header = (
            f"🤖 Profit Otomatis Masuk ({new_tx.tx_date})\n"
            f"{new_tx.description}\n"
            f"💰 {format_rupiah(new_tx.amount)} (#{new_tx.id})"
        )

    lines = [header]
    if sheets_enabled and not new_tx.sheet_synced:
        lines.append("⏳ Tersimpan lokal, antre sync ke Google Sheets.")
    lines.append("")
    lines.append(
        format_profit_impact_block([(new_tx.tx_date, day_summary)], [(ym, month_summary)])
    )
    return "\n".join(lines)


def format_missing_profit_dates(missing_dates: list[str], period_label: str) -> str:
    if not missing_dates:
        return f"✅ Mantap! Semua tanggal di {period_label} sudah ada catatan profitnya."

    lines = [
        f"🔔 Tanggal yang belum ada catatan profit ({period_label}):",
        f"Total: {len(missing_dates)} hari",
        "",
    ]
    for iso in missing_dates[-15:]:
        lines.append(f"• {iso}")
    if len(missing_dates) > 15:
        lines.append(f"• ...dan {len(missing_dates) - 15} hari lainnya")

    sample_day = int(missing_dates[-1].split("-")[2])
    lines.append("")
    lines.append(
        f"Tinggal rapel ketik santai, contoh:\nprofit tanggal {sample_day} 400k"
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
    month_summary: tuple[str, PeriodSummary] | None = None,
    missing_profit_dates: list[str] | None = None,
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

    if month_summary is not None:
        ym, msum = month_summary
        lines.append("")
        lines.append(
            f"🗓️ Sisa pendapatan bulan {ym}: {format_signed_rupiah(msum.net)} "
            f"(Profit {format_rupiah(msum.total_income)} − Keluar {format_rupiah(msum.total_expense)})"
        )

    if include_profit_reminder and not summary.has_profit_entry:
        label = reminder_date_label or summary.end_date
        sample_day = int(label.split("-")[2])
        lines.append("")
        lines.append(f"🔔 Profit harian untuk {label} belum tercatat.")
        lines.append(
            f"Ketik contoh: profit tanggal {sample_day} 400k (atau /profit kemarin 400k)"
        )

    if missing_profit_dates:
        shown = ", ".join(d[-2:] for d in missing_profit_dates[-7:])
        lines.append(f"📌 Tanggal belum ada profit: {shown} (cek /belum)")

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
        "📝 Cara catat belanjaan (bisa pakai tanggal bebas):\n"
        "• kopi 15k\n"
        "• indomaret 45.5rb\n"
        "• bensin tanggal 29 30k\n"
        "• - 20000 parkir\n"
        "Bisa kirim banyak item sekaligus (1 baris = 1 catatan).\n\n"
        "💰 Cara catat profit / withdraw (bebas tanggal & bisa rapel):\n"
        "• profit tanggal 29 kemaren 400k\n"
        "• profit tanggal 30 500k (kalau sudah tgl 1, otomatis masuk bulan lalu)\n"
        "• gajian u7 8.5jt (withdraw bulanan U7BUY)\n"
        "• /profit 500k atau /profit tanggal 29 400k\n"
        "Tiap input profit, bot langsung hitung sisa pendapatan bulan itu.\n\n"
        "📊 Perintah rekap & kelola:\n"
        "• /hari — rekap hari ini\n"
        "• /kemarin — rekap kemarin\n"
        "• /tgl 29 — rekap tanggal tertentu (bisa 29/11 atau kemarin)\n"
        "• /minggu — rekap 7 hari terakhir\n"
        "• /bulan — rekap bulan ini (bisa /bulan lalu atau /bulan 11)\n"
        "• /belum — cek tanggal mana yang belum ada catatan profit\n"
        "• /terakhir — lihat 5 catatan terakhir\n"
        "• /undo — batalkan catatan terakhirmu\n"
        "• /hapus <id> — hapus catatan berdasarkan ID\n"
        "• /sync — cek & kirim ulang antrean Google Sheets\n"
        "• /export — unduh file CSV bulan ini\n\n"
        "🕛 Setiap jam 00:00 WIB, bot otomatis kirim rekap harian + sisa bulan ini."
    )
