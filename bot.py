from telegram import Update
from telegram.ext import ApplicationBuilder, MessageHandler, filters, ContextTypes
import gspread
from oauth2client.service_account import ServiceAccountCredentials
from datetime import datetime
import os
import json

# ===== CONFIG =====
TOKEN = "8790305511:AAFRDzK6aB6rNW8x_wit0kBQr7x-BGLcMPQ"  # ⚠️ GANTI TOKEN
ALLOWED_USERS = [859048456, 6353157729]
SPREADSHEET_URL = "https://docs.google.com/spreadsheets/d/1_qJpw3JLDGsXclBqUARRmrUI0eRJ9JDfC6YC2CNjuec/edit"

# ===== GOOGLE SHEETS =====
scope = ["https://spreadsheets.google.com/feeds", "https://www.googleapis.com/auth/drive"]

creds_dict = json.loads(os.environ["GOOGLE_CREDENTIALS"])
creds = ServiceAccountCredentials.from_json_keyfile_dict(creds_dict, scope)
client = gspread.authorize(creds)

sheet = client.open_by_url(SPREADSHEET_URL).sheet1

# ===== KATEGORI =====
KATEGORI = {
    "makan": ["bakso", "nasi", "mie", "ayam", "kopi", "makan"],
    "transport": ["bensin", "gojek", "grab", "tol"],
    "belanja": ["indomaret", "alfamart", "supermarket", "hari hari", "warung", "jajan"],
    "hiburan": ["game", "netflix", "bioskop", "topup", "top up"],
    "ambil uang": ["narik duit", "ambil uang"],
    "restock": ["restock", "restock bb", "restock blade ball", "restock ps99"],
    "profit": ["profit bb", "profit ps99", "gajian itemku", "gajian u7"],
}

def get_kategori(keterangan):
    ket = keterangan.lower()

    for kategori, keywords in KATEGORI.items():
        for k in keywords:
            if k in ket:
                return kategori

    return "lainnya"

# ===== PARSE ANGKA =====
def parse_jumlah(text):
    text = text.lower().replace(".", "").replace(",", "")

    if "jt" in text:
        angka = float(text.replace("jt", ""))
        return int(angka * 1_000_000)

    elif "rb" in text:
        angka = float(text.replace("rb", ""))
        return int(angka * 1_000)

    elif "k" in text:
        angka = float(text.replace("k", ""))
        return int(angka * 1_000)

    else:
        return int(text)

def format_rupiah(angka):
    return f"{angka:,}".replace(",", ".")

# ===== HANDLE =====
async def handle(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.message.chat_id

    if user_id not in ALLOWED_USERS:
        await update.message.reply_text("❌ Tidak diizinkan")
        return

    text = update.message.text.strip()
    nama = update.message.from_user.first_name

    try:
        parts = text.split()

        if len(parts) < 2:
            await update.message.reply_text("Format salah 😅\nContoh: - 20000 kopi")
            return

        tipe = parts[0]
        jumlah = parse_jumlah(parts[1])
        ket = " ".join(parts[2:]) if len(parts) > 2 else ""

        kategori = get_kategori(ket)

        print("INPUT:", tipe, jumlah, ket, kategori)

        if tipe == "+":
            sheet.append_row([
                datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                nama,
                "Pemasukan",
                jumlah,
                ket,
                kategori
            ])

            await update.message.reply_text(
                f"✅ {ket}\nRp{format_rupiah(jumlah)}\n📂 {kategori}"
            )

        elif tipe == "-":
            sheet.append_row([
                datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                nama,
                "Pengeluaran",
                jumlah,
                ket,
                kategori
            ])

            await update.message.reply_text(
                f"💸 {ket}\nRp{format_rupiah(jumlah)}\n📂 {kategori}"
            )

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