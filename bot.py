from telegram import Update
from telegram.ext import ApplicationBuilder, MessageHandler, filters, ContextTypes
import gspread
from oauth2client.service_account import ServiceAccountCredentials
from datetime import datetime

# ===== CONFIG =====
TOKEN = "8790305511:AAFRDzK6aB6rNW8x_wit0kBQr7x-BGLcMPQ"
ALLOWED_USERS = [859048456, 6353157729]
SPREADSHEET_URL = "https://docs.google.com/spreadsheets/d/1_qJpw3JLDGsXclBqUARRmrUI0eRJ9JDfC6YC2CNjuec/edit?gid=0#gid=0"

# ===== GOOGLE SHEETS =====
scope = ["https://spreadsheets.google.com/feeds", "https://www.googleapis.com/auth/drive"]

import os
import json
from oauth2client.service_account import ServiceAccountCredentials

creds_dict = json.loads(os.environ["GOOGLE_CREDENTIALS"])

creds = ServiceAccountCredentials.from_json_keyfile_dict(creds_dict, scope)
client = gspread.authorize(creds)

sheet = client.open_by_url(SPREADSHEET_URL).sheet1

# ===== HANDLE PESAN =====
async def handle(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.message.chat_id

    if user_id not in ALLOWED_USERS:
        await update.message.reply_text("❌ Tidak diizinkan")
        return

    text = update.message.text.strip()
    nama = update.message.from_user.first_name

    try:
        parts = text.split()

        tipe = parts[0]
        jumlah = int(parts[1])
        ket = " ".join(parts[2:]) if len(parts) > 2 else ""

        # DEBUG biar kelihatan di CMD
        print("INPUT:", tipe, jumlah, ket)

        if tipe == "+":
            print("➡️ MASUK PEMASUKAN")
            sheet.append_row([
                datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                nama,
                "Pemasukan",
                jumlah,
                ket
            ])
            await update.message.reply_text("✅ Pemasukan dicatat")

        elif tipe == "-":
            print("➡️ MASUK PENGELUARAN")
            sheet.append_row([
                datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                nama,
                "Pengeluaran",
                jumlah,
                ket
            ])
            await update.message.reply_text("💸 Pengeluaran dicatat")

        else:
            await update.message.reply_text("Gunakan format: + atau -")

    except Exception as e:
        print("ERROR:", e)
        await update.message.reply_text("Contoh: - 20000 kopi")

# ===== RUN =====
app = ApplicationBuilder().token(TOKEN).build()

app.add_handler(MessageHandler(filters.TEXT, handle))

print("🤖 Bot berjalan...")
app.run_polling()