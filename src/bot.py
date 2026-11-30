from __future__ import annotations

import asyncio
import calendar
import csv
import io
import logging
from datetime import date, datetime, timedelta

from telegram import BotCommand, Update
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from src.config import Config
from src.database import Database, PeriodSummary, Transaction
from src.date_parser import extract_date_from_text, parse_month_arg, parse_single_date_arg
from src.formatter import (
    format_auto_profit_notification,
    format_help,
    format_missing_profit_dates,
    format_parse_errors,
    format_profit_impact_block,
    format_recent_transactions,
    format_rupiah,
    format_saved_transactions,
    format_summary,
)
from src.parser import TX_INCOME, parse_amount, parse_message
from src.sheets import SheetBackend
from src.webhook import ProfitWebhookServer

logger = logging.getLogger(__name__)


def _month_bounds(year: int, month: int) -> tuple[str, str, str]:
    last_day = calendar.monthrange(year, month)[1]
    ym = f"{year:04d}-{month:02d}"
    return ym, f"{ym}-01", f"{ym}-{last_day:02d}"


def _month_bounds_from_iso(tx_date: str) -> tuple[str, str, str]:
    year, month = int(tx_date[0:4]), int(tx_date[5:7])
    return _month_bounds(year, month)


class FinanceBotService:
    """Logika inti bot keuangan (terpisah dari transport Telegram agar mudah dites)."""

    def __init__(
        self,
        config: Config,
        db: Database,
        sheets: SheetBackend | None = None,
    ) -> None:
        self.config = config
        self.db = db
        self.sheets = sheets
        self._sync_lock = asyncio.Lock()

    @property
    def sheets_enabled(self) -> bool:
        return bool(self.sheets and self.sheets.enabled)

    def now(self) -> datetime:
        return datetime.now(self.config.timezone)

    def is_allowed(self, user_id: int) -> bool:
        return user_id in self.config.allowed_users

    async def _sync_transaction(self, tx: Transaction) -> Transaction:
        if not self.sheets_enabled or self.sheets is None:
            return tx

        async with self._sync_lock:
            try:
                await asyncio.to_thread(self.sheets.append_transaction, tx)
            except Exception as exc:
                logger.warning("Gagal sync transaksi #%s ke Google Sheets: %s", tx.id, exc)
                self.db.mark_sync_error(tx.id, str(exc))
                updated = self.db.get_by_id(tx.id)
                return updated or tx

            self.db.mark_synced(tx.id)
            updated = self.db.get_by_id(tx.id)
            return updated or tx

    async def _sync_updated_transaction(
        self, old_tx: Transaction, new_tx: Transaction
    ) -> Transaction:
        if not self.sheets_enabled or self.sheets is None:
            return new_tx

        async with self._sync_lock:
            try:
                if old_tx.sheet_synced:
                    await asyncio.to_thread(self.sheets.update_transaction, old_tx, new_tx)
                else:
                    await asyncio.to_thread(self.sheets.append_transaction, new_tx)
            except Exception as exc:
                logger.warning("Gagal update transaksi #%s di Google Sheets: %s", new_tx.id, exc)
                self.db.mark_sync_error(new_tx.id, str(exc))
                updated = self.db.get_by_id(new_tx.id)
                return updated or new_tx

            self.db.mark_synced(new_tx.id)
            updated = self.db.get_by_id(new_tx.id)
            return updated or new_tx

    async def sync_pending(self) -> tuple[int, int]:
        """Kirim ulang transaksi yang belum masuk Google Sheets.

        Return: (berhasil_disync, masih_tersisa)
        """
        if not self.sheets_enabled or self.sheets is None:
            return 0, 0

        synced = 0
        async with self._sync_lock:
            pending = self.db.get_unsynced(limit=50)
            for tx in pending:
                try:
                    await asyncio.to_thread(self.sheets.append_transaction, tx)
                except Exception as exc:
                    logger.warning("Retry sync #%s gagal: %s", tx.id, exc)
                    self.db.mark_sync_error(tx.id, str(exc))
                    break
                else:
                    self.db.mark_synced(tx.id)
                    synced += 1

        remaining = self.db.count_unsynced()
        return synced, remaining

    def _build_profit_recap_block(self, txs: list[Transaction]) -> str:
        income_txs = [tx for tx in txs if tx.tx_type == TX_INCOME]
        if not income_txs:
            return ""

        unique_dates = list(dict.fromkeys(tx.tx_date for tx in income_txs))
        unique_months = list(dict.fromkeys(tx.tx_date[:7] for tx in income_txs))

        day_summaries: list[tuple[str, PeriodSummary]] = [
            (d, self.db.get_summary(d, d)) for d in unique_dates
        ]
        month_summaries: list[tuple[str, PeriodSummary]] = []
        for ym in unique_months:
            _, start_d, end_d = _month_bounds_from_iso(f"{ym}-01")
            month_summaries.append((ym, self.db.get_summary(start_d, end_d)))

        return format_profit_impact_block(day_summaries, month_summaries)

    async def record_message(
        self,
        *,
        user_id: int,
        user_name: str,
        text: str,
        current_time: datetime | None = None,
    ) -> str:
        now = current_time or self.now()
        today = now.date()

        parsed = parse_message(text, today=today)
        if parsed.errors:
            is_multiline = (len(parsed.items) + len(parsed.errors)) > 1
            return format_parse_errors(parsed.errors, is_multiline=is_multiline)

        if not parsed.items:
            return "Pesan kosong. Contoh catat: kopi 15k atau profit tanggal 29 400k"

        saved: list[Transaction] = []
        for item in parsed.items:
            target_date = item.tx_date or today
            tx_date = target_date.isoformat()
            if target_date == today:
                created_at = now.strftime("%Y-%m-%d %H:%M:%S")
            else:
                created_at = f"{tx_date} 23:59:00"

            tx = self.db.add_transaction(
                created_at=created_at,
                tx_date=tx_date,
                user_id=user_id,
                user_name=user_name,
                tx_type=item.tx_type,
                amount=item.amount,
                description=item.description,
                category=item.category,
            )
            tx = await self._sync_transaction(tx)
            saved.append(tx)

        recap_block = self._build_profit_recap_block(saved)
        return format_saved_transactions(
            saved, sheets_enabled=self.sheets_enabled, profit_recap_block=recap_block
        )

    async def record_profit(
        self,
        *,
        user_id: int,
        user_name: str,
        args: list[str],
        current_time: datetime | None = None,
    ) -> str:
        if not args:
            return (
                "Cara pakai:\n"
                "• /profit 500k (catat profit hari ini)\n"
                "• /profit kemarin 500k (tanggal kemarin)\n"
                "• /profit tanggal 29 400k (tanggal bebas)\n"
                "• /profit 29/11 400k u7buy (dengan catatan)\n"
                "Atau langsung ketik santai tanpa slash: profit tanggal 29 kemaren 400k"
            )

        now = current_time or self.now()
        today = now.date()
        raw_text = " ".join(args).strip()

        try:
            target_date, rest = extract_date_from_text(raw_text, today)
        except ValueError as exc:
            return f"{exc}\nContoh: /profit tanggal 29 400k"

        if not rest:
            return "Nominal profitnya belum diisi. Contoh: /profit tanggal 29 400k"

        tokens = rest.split()
        # Gabungkan "Rp 500k" bila terpisah spasi
        merged: list[str] = []
        i = 0
        while i < len(tokens):
            if tokens[i].lower() in {"rp", "rp."} and i + 1 < len(tokens):
                merged.append(f"Rp{tokens[i + 1]}")
                i += 2
            else:
                merged.append(tokens[i])
                i += 1

        amount: int | None = None
        has_unit = False
        note_tokens: list[str] = []

        # Cek nominal di token pertama atau terakhir
        first_err: ValueError | None = None
        try:
            amount, has_unit = parse_amount(merged[0])
            note_tokens = merged[1:]
        except ValueError as exc:
            first_err = exc
            if len(merged) > 1:
                try:
                    amount, has_unit = parse_amount(merged[-1])
                    note_tokens = merged[:-1]
                except ValueError:
                    pass

        if amount is None:
            return f"Nominal profit tidak valid: {first_err}\nContoh: /profit tanggal 29 400k"

        if not has_unit and amount < 100:
            return f"Nominal Rp{amount} kelihatan terlalu kecil — maksudnya {amount}k?"

        note = " ".join(note_tokens).strip()
        description = f"Profit harian ({note})" if note else "Profit harian"

        resolved_date = target_date or today
        tx_date = resolved_date.isoformat()
        if resolved_date == today:
            created_at = now.strftime("%Y-%m-%d %H:%M:%S")
        else:
            created_at = f"{tx_date} 23:59:00"

        tx = self.db.add_transaction(
            created_at=created_at,
            tx_date=tx_date,
            user_id=user_id,
            user_name=user_name,
            tx_type=TX_INCOME,
            amount=amount,
            description=description,
            category="profit",
        )
        tx = await self._sync_transaction(tx)
        recap_block = self._build_profit_recap_block([tx])
        return format_saved_transactions(
            [tx], sheets_enabled=self.sheets_enabled, profit_recap_block=recap_block
        )

    async def ingest_external_profit(
        self,
        *,
        source_key: str,
        tx_date: str,
        amount: int,
        description: str,
        notify: bool = True,
    ) -> tuple[str, Transaction, PeriodSummary, str | None]:
        """Terima profit otomatis dari dashboard (anti-dobel berdasarkan source_key)."""
        created_at = f"{tx_date} 23:59:00"
        status, tx, old_tx = self.db.upsert_external_transaction(
            external_key=source_key,
            created_at=created_at,
            tx_date=tx_date,
            user_id=0,
            user_name="Dashboard",
            tx_type=TX_INCOME,
            amount=amount,
            description=description,
            category="profit",
        )

        _, month_start, month_end = _month_bounds_from_iso(tx_date)
        month_summary = self.db.get_summary(month_start, month_end)

        if status == "unchanged":
            return status, tx, month_summary, None

        if status == "created":
            tx = await self._sync_transaction(tx)
        elif status == "updated" and old_tx is not None:
            tx = await self._sync_updated_transaction(old_tx, tx)

        day_summary = self.db.get_summary(tx_date, tx_date)
        notif_text = None
        if notify:
            notif_text = format_auto_profit_notification(
                status,
                tx,
                old_tx,
                day_summary,
                month_summary,
                sheets_enabled=self.sheets_enabled,
            )

        return status, tx, month_summary, notif_text

    async def _delete_tx(self, tx: Transaction, now: datetime) -> str:
        deleted = self.db.delete_transaction(
            tx.id, deleted_at=now.strftime("%Y-%m-%d %H:%M:%S")
        )
        if not deleted:
            return f"Catatan #{tx.id} tidak ditemukan atau sudah dihapus."

        sheet_note = ""
        if self.sheets_enabled and self.sheets is not None and tx.sheet_synced:
            try:
                async with self._sync_lock:
                    removed = await asyncio.to_thread(self.sheets.delete_transaction, tx)
                if removed:
                    sheet_note = "\n☁️ Baris di Google Sheets juga sudah dihapus."
                else:
                    sheet_note = (
                        "\n⚠️ Terhapus di lokal, tapi baris persisnya tidak ketemu di Google Sheets "
                        "(cek manual jika perlu)."
                    )
            except Exception as exc:
                logger.warning("Gagal hapus #%s dari Google Sheets: %s", tx.id, exc)
                sheet_note = (
                    "\n⚠️ Terhapus di lokal, tapi gagal menghapus dari Google Sheets "
                    "(cek manual di Sheet)."
                )

        return (
            f"🗑️ Catatan #{tx.id} dihapus:\n"
            f"{tx.description} — {format_rupiah(tx.amount)} ({tx.tx_type}, {tx.tx_date})"
            f"{sheet_note}"
        )

    async def undo_last(
        self, *, user_id: int, current_time: datetime | None = None
    ) -> str:
        last_tx = self.db.get_last_by_user(user_id)
        if not last_tx:
            return "Belum ada catatan yang bisa dibatalkan."
        return await self._delete_tx(last_tx, current_time or self.now())

    async def delete_by_id(
        self, *, raw_id: str, current_time: datetime | None = None
    ) -> str:
        cleaned = raw_id.strip().lstrip("#")
        try:
            tx_id = int(cleaned)
        except ValueError:
            return "Format salah. Contoh: /hapus 12 (lihat ID di /terakhir)"

        tx = self.db.get_by_id(tx_id)
        if not tx:
            return f"Catatan #{tx_id} tidak ditemukan."
        return await self._delete_tx(tx, current_time or self.now())

    def get_today_summary(self, current_time: datetime | None = None) -> str:
        now = current_time or self.now()
        today = now.strftime("%Y-%m-%d")
        summary = self.db.get_summary(today, today)
        ym, m_start, m_end = _month_bounds_from_iso(today)
        month_sum = self.db.get_summary(m_start, m_end)
        return format_summary("Rekap Hari Ini", summary, month_summary=(ym, month_sum))

    def get_yesterday_summary(
        self,
        current_time: datetime | None = None,
        *,
        include_profit_reminder: bool = False,
    ) -> str:
        now = current_time or self.now()
        yesterday_date = now.date() - timedelta(days=1)
        yesterday = yesterday_date.isoformat()
        summary = self.db.get_summary(yesterday, yesterday)
        ym, m_start, m_end = _month_bounds_from_iso(yesterday)
        month_sum = self.db.get_summary(m_start, m_end)

        missing = None
        if include_profit_reminder:
            missing = self.db.get_missing_profit_dates(m_start, yesterday)

        title = (
            "Rekap Harian Otomatis (Ganti Hari)"
            if include_profit_reminder
            else "Rekap Kemarin"
        )
        return format_summary(
            title,
            summary,
            include_profit_reminder=include_profit_reminder,
            reminder_date_label=yesterday,
            month_summary=(ym, month_sum),
            missing_profit_dates=missing,
        )

    def get_date_summary(
        self, raw_arg: str = "", current_time: datetime | None = None
    ) -> str:
        now = current_time or self.now()
        try:
            target = parse_single_date_arg(raw_arg, now.date())
        except ValueError as exc:
            return str(exc)

        iso = target.isoformat()
        summary = self.db.get_summary(iso, iso)
        ym, m_start, m_end = _month_bounds_from_iso(iso)
        month_sum = self.db.get_summary(m_start, m_end)
        return format_summary(f"Rekap Tanggal {iso}", summary, month_summary=(ym, month_sum))

    def get_week_summary(self, current_time: datetime | None = None) -> str:
        now = current_time or self.now()
        end_date = now.strftime("%Y-%m-%d")
        start_date = (now - timedelta(days=6)).strftime("%Y-%m-%d")
        summary = self.db.get_summary(start_date, end_date)
        return format_summary("Rekap 7 Hari Terakhir", summary)

    def get_month_summary(
        self, raw_arg: str = "", current_time: datetime | None = None
    ) -> str:
        now = current_time or self.now()
        today = now.date()
        try:
            year, month = parse_month_arg(raw_arg, today)
        except ValueError as exc:
            return str(exc)

        ym, start_date, end_date = _month_bounds(year, month)
        summary = self.db.get_summary(start_date, end_date)

        # Cek tanggal yang belum ada profit sampai kemarin (jika bulan berjalan) atau akhir bulan (jika bulan lalu)
        check_end_date: date
        if (year, month) == (today.year, today.month):
            check_end_date = today - timedelta(days=1)
        elif (year, month) < (today.year, today.month):
            check_end_date = date.fromisoformat(end_date)
        else:
            check_end_date = date.fromisoformat(start_date) - timedelta(days=1)

        missing: list[str] | None = None
        if check_end_date >= date.fromisoformat(start_date):
            missing = self.db.get_missing_profit_dates(start_date, check_end_date.isoformat())

        return format_summary(
            f"Rekap Bulan {ym}", summary, missing_profit_dates=missing
        )

    def get_missing_profit_text(
        self, raw_arg: str = "", current_time: datetime | None = None
    ) -> str:
        now = current_time or self.now()
        today = now.date()

        if raw_arg.strip():
            try:
                year, month = parse_month_arg(raw_arg, today)
            except ValueError as exc:
                return str(exc)
            ym, start_date, end_date = _month_bounds(year, month)
            check_end = (
                (today - timedelta(days=1)).isoformat()
                if (year, month) == (today.year, today.month)
                else end_date
            )
            if check_end < start_date:
                return f"Belum ada tanggal lewat di bulan {ym}."
            missing = self.db.get_missing_profit_dates(start_date, check_end)
            return format_missing_profit_dates(missing, f"bulan {ym}")

        # Default: jika hari ini tanggal 1, cek bulan lalu penuh; selain itu cek tgl 1 s/d kemarin bulan ini
        if today.day == 1:
            prev_day = today - timedelta(days=1)
            ym, start_date, end_date = _month_bounds(prev_day.year, prev_day.month)
            missing = self.db.get_missing_profit_dates(start_date, end_date)
            return format_missing_profit_dates(missing, f"bulan {ym}")

        ym, start_date, _ = _month_bounds(today.year, today.month)
        yesterday = (today - timedelta(days=1)).isoformat()
        missing = self.db.get_missing_profit_dates(start_date, yesterday)
        return format_missing_profit_dates(missing, f"bulan {ym} s/d {yesterday}")

    def get_recent_text(self, limit: int = 5) -> str:
        recent = self.db.get_recent(limit=limit)
        return format_recent_transactions(recent, sheets_enabled=self.sheets_enabled)

    def export_csv(
        self, *, scope: str = "bulan", current_time: datetime | None = None
    ) -> tuple[str, bytes, int]:
        now = current_time or self.now()
        if scope.lower() in {"semua", "all"}:
            start_date = "0000-01-01"
            end_date = "9999-12-31"
            filename = f"keuangan-semua-{now.strftime('%Y%m%d')}.csv"
        elif scope.lower() in {"lalu", "kemarin", "sebelumnya"}:
            year, month = parse_month_arg("lalu", now.date())
            ym, start_date, end_date = _month_bounds(year, month)
            filename = f"keuangan-{ym}.csv"
        else:
            start_date = now.strftime("%Y-%m-01")
            end_date = now.strftime("%Y-%m-%d")
            filename = f"keuangan-{now.strftime('%Y-%m')}.csv"

        txs = self.db.get_transactions_in_range(start_date, end_date)
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["ID", "Waktu", "Tanggal", "Nama", "Tipe", "Jumlah", "Keterangan", "Kategori"])
        for tx in txs:
            writer.writerow(
                [
                    tx.id,
                    tx.created_at,
                    tx.tx_date,
                    tx.user_name,
                    tx.tx_type,
                    tx.amount,
                    tx.description,
                    tx.category,
                ]
            )
        return filename, buf.getvalue().encode("utf-8-sig"), len(txs)


def build_application(
    config: Config,
    db: Database,
    sheets: SheetBackend | None = None,
) -> tuple[Application, FinanceBotService]:
    service = FinanceBotService(config=config, db=db, sheets=sheets)
    webhook_holder: dict[str, ProfitWebhookServer | None] = {"server": None}

    async def _guard(update: Update) -> tuple[int, str] | None:
        user = update.effective_user
        message = update.message
        if user is None or message is None:
            return None
        if not service.is_allowed(user.id):
            await message.reply_text("❌ Maaf, akun Telegram ini tidak diizinkan.")
            return None
        user_name = user.first_name or user.username or str(user.id)
        return user.id, user_name

    async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await _guard(update) is None or update.message is None:
            return
        await update.message.reply_text(format_help())

    async def cmd_profit(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        identity = await _guard(update)
        if identity is None or update.message is None:
            return
        user_id, user_name = identity
        reply = await service.record_profit(
            user_id=user_id, user_name=user_name, args=list(context.args or [])
        )
        await update.message.reply_text(reply)

    async def cmd_hari(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await _guard(update) is None or update.message is None:
            return
        await update.message.reply_text(service.get_today_summary())

    async def cmd_kemarin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await _guard(update) is None or update.message is None:
            return
        await update.message.reply_text(service.get_yesterday_summary())

    async def cmd_tgl(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await _guard(update) is None or update.message is None:
            return
        raw_arg = " ".join(context.args or [])
        await update.message.reply_text(service.get_date_summary(raw_arg))

    async def cmd_minggu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await _guard(update) is None or update.message is None:
            return
        await update.message.reply_text(service.get_week_summary())

    async def cmd_bulan(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await _guard(update) is None or update.message is None:
            return
        raw_arg = " ".join(context.args or [])
        await update.message.reply_text(service.get_month_summary(raw_arg))

    async def cmd_belum(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await _guard(update) is None or update.message is None:
            return
        raw_arg = " ".join(context.args or [])
        await update.message.reply_text(service.get_missing_profit_text(raw_arg))

    async def cmd_terakhir(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await _guard(update) is None or update.message is None:
            return
        await update.message.reply_text(service.get_recent_text(limit=5))

    async def cmd_undo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        identity = await _guard(update)
        if identity is None or update.message is None:
            return
        user_id, _ = identity
        reply = await service.undo_last(user_id=user_id)
        await update.message.reply_text(reply)

    async def cmd_hapus(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await _guard(update) is None or update.message is None:
            return
        if not context.args:
            await update.message.reply_text(
                "Masukkan ID catatannya. Contoh: /hapus 12 (cek ID lewat /terakhir)"
            )
            return
        reply = await service.delete_by_id(raw_id=context.args[0])
        await update.message.reply_text(reply)

    async def cmd_sync(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await _guard(update) is None or update.message is None:
            return
        if not service.sheets_enabled:
            await update.message.reply_text(
                "ℹ️ Google Sheets belum diaktifkan di .env (saat ini hanya simpan lokal SQLite)."
            )
            return
        synced, remaining = await service.sync_pending()
        if synced == 0 and remaining == 0:
            await update.message.reply_text("✅ Semua catatan sudah sinkron ke Google Sheets.")
        elif remaining == 0:
            await update.message.reply_text(
                f"✅ Berhasil sync {synced} catatan tertunda ke Google Sheets."
            )
        else:
            await update.message.reply_text(
                f"⚠️ Berhasil sync {synced}, masih ada {remaining} catatan tertunda "
                "(cek koneksi / izin akses Google Sheet)."
            )

    async def cmd_export(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await _guard(update) is None or update.message is None:
            return
        scope = context.args[0] if context.args else "bulan"
        filename, payload, count = service.export_csv(scope=scope)
        if count == 0:
            await update.message.reply_text("Belum ada data transaksi untuk di-export.")
            return
        bio = io.BytesIO(payload)
        bio.name = filename
        await update.message.reply_document(
            document=bio,
            filename=filename,
            caption=f"📄 Export {count} transaksi ({filename})",
        )

    async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        identity = await _guard(update)
        if identity is None or update.message is None or not update.message.text:
            return
        user_id, user_name = identity
        reply = await service.record_message(
            user_id=user_id, user_name=user_name, text=update.message.text
        )
        await update.message.reply_text(reply)

    async def _broadcast(bot, text: str) -> None:
        for chat_id in config.daily_summary_chat_ids:
            try:
                await bot.send_message(chat_id=chat_id, text=text)
            except Exception as exc:
                logger.warning("Gagal kirim pesan Telegram ke %s: %s", chat_id, exc)

    async def daily_summary_job(context: ContextTypes.DEFAULT_TYPE) -> None:
        text = service.get_yesterday_summary(include_profit_reminder=True)
        await _broadcast(context.bot, text)

    async def sync_retry_job(context: ContextTypes.DEFAULT_TYPE) -> None:
        if not service.sheets_enabled:
            return
        synced, remaining = await service.sync_pending()
        if synced or remaining:
            logger.info("Auto-sync Google Sheets: %s terkirim, %s tersisa.", synced, remaining)

    async def post_init(application: Application) -> None:
        await application.bot.set_my_commands(
            [
                BotCommand("hari", "Rekap hari ini + sisa bulan"),
                BotCommand("kemarin", "Rekap kemarin"),
                BotCommand("tgl", "Rekap tanggal tertentu (mis. /tgl 29)"),
                BotCommand("minggu", "Rekap 7 hari terakhir"),
                BotCommand("bulan", "Rekap bulan ini (atau /bulan lalu)"),
                BotCommand("belum", "Cek tanggal yang belum ada profit"),
                BotCommand("profit", "Catat profit bebas tanggal"),
                BotCommand("terakhir", "Lihat 5 catatan terakhir"),
                BotCommand("undo", "Batalkan catatan terakhir"),
                BotCommand("hapus", "Hapus catatan berdasarkan ID"),
                BotCommand("sync", "Cek & sync antrean Google Sheets"),
                BotCommand("export", "Unduh laporan CSV bulan ini"),
                BotCommand("help", "Panduan cara pakai bot"),
            ]
        )

        if config.sync_webhook_enabled:
            loop = asyncio.get_running_loop()

            async def _notify_webhook(text: str) -> None:
                await _broadcast(application.bot, text)

            server = ProfitWebhookServer(
                host=config.sync_webhook_host,
                port=config.sync_webhook_port,
                secret=config.sync_api_secret,
                service=service,
                loop=loop,
                notify_callback=_notify_webhook,
            )
            server.start()
            webhook_holder["server"] = server

    async def post_shutdown(application: Application) -> None:
        server = webhook_holder.get("server")
        if server is not None:
            server.stop()
            webhook_holder["server"] = None

    async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
        logger.exception("Error saat memproses update: %s", context.error)

    app = (
        ApplicationBuilder()
        .token(config.telegram_bot_token)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )

    app.add_handler(CommandHandler(["start", "help"], cmd_start))
    app.add_handler(CommandHandler("profit", cmd_profit))
    app.add_handler(CommandHandler("hari", cmd_hari))
    app.add_handler(CommandHandler("kemarin", cmd_kemarin))
    app.add_handler(CommandHandler(["tgl", "tanggal"], cmd_tgl))
    app.add_handler(CommandHandler("minggu", cmd_minggu))
    app.add_handler(CommandHandler("bulan", cmd_bulan))
    app.add_handler(CommandHandler("belum", cmd_belum))
    app.add_handler(CommandHandler("terakhir", cmd_terakhir))
    app.add_handler(CommandHandler("undo", cmd_undo))
    app.add_handler(CommandHandler("hapus", cmd_hapus))
    app.add_handler(CommandHandler("sync", cmd_sync))
    app.add_handler(CommandHandler("export", cmd_export))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.add_error_handler(on_error)

    if app.job_queue is not None:
        summary_time = config.daily_summary_time.replace(tzinfo=config.timezone)
        app.job_queue.run_daily(
            daily_summary_job,
            time=summary_time,
            name="daily_summary",
        )
        if service.sheets_enabled:
            app.job_queue.run_repeating(
                sync_retry_job,
                interval=config.sync_retry_interval_seconds,
                first=60,
                name="sheet_sync_retry",
            )

    return app, service
