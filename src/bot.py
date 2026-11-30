from __future__ import annotations

import asyncio
import csv
import io
import logging
from datetime import datetime, timedelta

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
from src.database import Database, Transaction
from src.formatter import (
    format_help,
    format_parse_errors,
    format_recent_transactions,
    format_rupiah,
    format_saved_transactions,
    format_summary,
)
from src.parser import TX_INCOME, parse_amount, parse_message
from src.sheets import SheetBackend

logger = logging.getLogger(__name__)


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

    async def sync_pending(self) -> tuple[int, int]:
        """Kirim ulang transaksi yang belum masuk Google Sheets.

        Return: (berhasil_disync, masih_gagal)
        """
        if not self.sheets_enabled or self.sheets is None:
            return 0, 0

        synced = 0
        failed = 0
        async with self._sync_lock:
            pending = self.db.get_unsynced(limit=50)
            for tx in pending:
                try:
                    await asyncio.to_thread(self.sheets.append_transaction, tx)
                except Exception as exc:
                    logger.warning("Retry sync #%s gagal: %s", tx.id, exc)
                    self.db.mark_sync_error(tx.id, str(exc))
                    failed += 1
                    # Hentikan batch bila koneksi Google Sheets sedang bermasalah
                    break
                else:
                    self.db.mark_synced(tx.id)
                    synced += 1

        remaining = self.db.count_unsynced()
        return synced, remaining

    async def record_message(
        self,
        *,
        user_id: int,
        user_name: str,
        text: str,
        current_time: datetime | None = None,
    ) -> str:
        parsed = parse_message(text)
        if parsed.errors:
            is_multiline = (len(parsed.items) + len(parsed.errors)) > 1
            return format_parse_errors(parsed.errors, is_multiline=is_multiline)

        if not parsed.items:
            return "Pesan kosong. Contoh catat: kopi 15k"

        now = current_time or self.now()
        created_at = now.strftime("%Y-%m-%d %H:%M:%S")
        tx_date = now.strftime("%Y-%m-%d")

        saved: list[Transaction] = []
        for item in parsed.items:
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

        return format_saved_transactions(saved, sheets_enabled=self.sheets_enabled)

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
                "• /profit kemarin 500k (catat profit tanggal kemarin)\n"
                "• /profit 500k u7buy (dengan catatan tambahan)"
            )

        now = current_time or self.now()
        target_tokens = list(args)
        is_yesterday = False

        if target_tokens[0].lower() in {"kemarin", "yesterday"}:
            is_yesterday = True
            target_tokens = target_tokens[1:]

        if not target_tokens:
            return "Nominal profitnya belum diisi. Contoh: /profit kemarin 500k"

        # Gabungkan "Rp 500k" bila terpisah spasi
        if target_tokens[0].lower() in {"rp", "rp."} and len(target_tokens) >= 2:
            amount_token = f"Rp{target_tokens[1]}"
            note_tokens = target_tokens[2:]
        else:
            amount_token = target_tokens[0]
            note_tokens = target_tokens[1:]

        try:
            amount, has_unit = parse_amount(amount_token)
        except ValueError as exc:
            return f"Nominal profit tidak valid: {exc}\nContoh: /profit 500k"

        if not has_unit and amount < 100:
            return (
                f"Nominal Rp{amount} kelihatan terlalu kecil — "
                f"maksudnya /profit {'kemarin ' if is_yesterday else ''}{amount}k?"
            )

        note = " ".join(note_tokens).strip()
        description = f"Profit harian ({note})" if note else "Profit harian"

        if is_yesterday:
            target_dt = now - timedelta(days=1)
            tx_date = target_dt.strftime("%Y-%m-%d")
            created_at = f"{tx_date} 23:59:00"
        else:
            tx_date = now.strftime("%Y-%m-%d")
            created_at = now.strftime("%Y-%m-%d %H:%M:%S")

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
        return format_saved_transactions([tx], sheets_enabled=self.sheets_enabled)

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
        return format_summary("Rekap Hari Ini", summary)

    def get_yesterday_summary(
        self,
        current_time: datetime | None = None,
        *,
        include_profit_reminder: bool = False,
    ) -> str:
        now = current_time or self.now()
        yesterday = (now - timedelta(days=1)).strftime("%Y-%m-%d")
        summary = self.db.get_summary(yesterday, yesterday)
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
        )

    def get_week_summary(self, current_time: datetime | None = None) -> str:
        now = current_time or self.now()
        end_date = now.strftime("%Y-%m-%d")
        start_date = (now - timedelta(days=6)).strftime("%Y-%m-%d")
        summary = self.db.get_summary(start_date, end_date)
        return format_summary("Rekap 7 Hari Terakhir", summary)

    def get_month_summary(self, current_time: datetime | None = None) -> str:
        now = current_time or self.now()
        start_date = now.strftime("%Y-%m-01")
        end_date = now.strftime("%Y-%m-%d")
        summary = self.db.get_summary(start_date, end_date)
        return format_summary(f"Rekap Bulan {now.strftime('%Y-%m')}", summary)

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
        # UTF-8 dengan BOM supaya rapi saat dibuka di Microsoft Excel
        return filename, buf.getvalue().encode("utf-8-sig"), len(txs)


def build_application(
    config: Config,
    db: Database,
    sheets: SheetBackend | None = None,
) -> tuple[Application, FinanceBotService]:
    service = FinanceBotService(config=config, db=db, sheets=sheets)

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

    async def cmd_minggu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await _guard(update) is None or update.message is None:
            return
        await update.message.reply_text(service.get_week_summary())

    async def cmd_bulan(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await _guard(update) is None or update.message is None:
            return
        await update.message.reply_text(service.get_month_summary())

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

    async def daily_summary_job(context: ContextTypes.DEFAULT_TYPE) -> None:
        text = service.get_yesterday_summary(include_profit_reminder=True)
        for chat_id in config.daily_summary_chat_ids:
            try:
                await context.bot.send_message(chat_id=chat_id, text=text)
            except Exception as exc:
                logger.warning("Gagal kirim rekap harian ke %s: %s", chat_id, exc)

    async def sync_retry_job(context: ContextTypes.DEFAULT_TYPE) -> None:
        if not service.sheets_enabled:
            return
        synced, remaining = await service.sync_pending()
        if synced or remaining:
            logger.info("Auto-sync Google Sheets: %s terkirim, %s tersisa.", synced, remaining)

    async def post_init(application: Application) -> None:
        await application.bot.set_my_commands(
            [
                BotCommand("hari", "Rekap pengeluaran & profit hari ini"),
                BotCommand("kemarin", "Rekap kemarin"),
                BotCommand("minggu", "Rekap 7 hari terakhir"),
                BotCommand("bulan", "Rekap bulan ini"),
                BotCommand("profit", "Catat profit harian (contoh: /profit 500k)"),
                BotCommand("terakhir", "Lihat 5 catatan terakhir"),
                BotCommand("undo", "Batalkan catatan terakhir"),
                BotCommand("hapus", "Hapus catatan berdasarkan ID"),
                BotCommand("sync", "Cek & sync antrean Google Sheets"),
                BotCommand("export", "Unduh laporan CSV bulan ini"),
                BotCommand("help", "Panduan cara pakai bot"),
            ]
        )

    async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
        logger.exception("Error saat memproses update: %s", context.error)

    app = ApplicationBuilder().token(config.telegram_bot_token).post_init(post_init).build()

    app.add_handler(CommandHandler(["start", "help"], cmd_start))
    app.add_handler(CommandHandler("profit", cmd_profit))
    app.add_handler(CommandHandler("hari", cmd_hari))
    app.add_handler(CommandHandler("kemarin", cmd_kemarin))
    app.add_handler(CommandHandler("minggu", cmd_minggu))
    app.add_handler(CommandHandler("bulan", cmd_bulan))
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
