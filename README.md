# Bot Keuangan Telegram (Google Sheets + Backup Lokal)

Versi build ulang dari `RyuZeed/bot-keuangan` yang lebih santai dipakai, aman, tahan error Google Sheets, dan siap jalan 24 jam di VPS Ubuntu/Debian.

## Fitur Utama
- **Ngetik belanjaan super santai** — tidak wajib tanda `-`:
  - `kopi 15k`
  - `indomaret 45.5rb`
  - `bensin 30.000`
  - `- 20000 parkir` (format lama tetap jalan)
  - Bisa tulis **banyak belanjaan sekaligus** dalam 1 chat (1 baris = 1 item).
- **Perbaikan hitung nominal** — `1.5jt` / `1,5jt` jadi `Rp1.500.000`, `2.5rb` jadi `Rp2.500`.
- **Kategori otomatis (tanpa `restock`):** `makan`, `transport`, `belanja`, `hiburan`, `ambil uang`, `profit`, `lainnya`.
- **Profit harian & rekap otomatis tiap ganti hari (00:00 WIB):**
  - Tiap jam `00:00 WIB`, bot otomatis kirim rekap hari yang baru selesai + pengingat kalau profit harian belum dicatat.
  - Catat profit cepat lewat `/profit 500k` (hari ini) atau `/profit kemarin 500k` (tanggal kemarin).
- **Rekap & kelola langsung dari chat:**
  - `/hari`, `/kemarin`, `/minggu`, `/bulan`
  - `/terakhir` (lihat 5 catatan terakhir + status sync Google Sheets)
  - `/undo` (hapus catatan terakhirmu) & `/hapus <id>`
  - `/sync` (kirim ulang antrean ke Google Sheets kalau sempat offline)
  - `/export` (unduh laporan CSV bulan ini, atau `/export semua`)
- **Aman & anti hilang data:** Semua catatan disimpan dulu ke SQLite lokal (`data/keuangan.db`), lalu disinkronkan ke **Google Sheets** dengan 6 kolom yang sama seperti Sheet lama (`Waktu`, `Nama`, `Tipe`, `Jumlah`, `Keterangan`, `Kategori`). Kalau internet / Google sedang error, otomatis dicoba ulang tiap 5 menit.

---

## Langkah Persiapan Wajib (Keamanan)
1. **Ganti token Telegram lama:** Karena token bot lama sempat tertulis di repo GitHub publik, buka `@BotFather` di Telegram -> `/mybots` -> pilih bot kamu -> **API Token** -> **Revoke current token** untuk dapat token baru.
2. **Siapkan file Google Service Account (`credentials.json`):** Pastikan email service account sudah diberi akses **Editor** di Google Sheet kamu.
3. **Isi file `.env`:** Salin `.env.example` menjadi `.env`, lalu isi `TELEGRAM_BOT_TOKEN`, `ALLOWED_USERS`, `SPREADSHEET_URL`, dan `GOOGLE_CREDENTIALS_FILE=credentials.json`.
   > Jangan pernah upload `.env` atau `credentials.json` ke GitHub (sudah otomatis dicegah oleh `.gitignore`).

---

## Cara Pasang 24 Jam di VPS Linux (Ubuntu / Debian)

1. Upload/clone folder proyek ini ke VPS, misalnya di `/opt/bot-keuangan`.
2. Masuk ke folder dan jalankan skrip instalasi:
   ```bash
   cd /opt/bot-keuangan
   sudo apt update && sudo apt install -y python3 python3-venv python3-pip
   bash deploy/install-vps.sh
   ```
3. Taruh file `credentials.json` di `/opt/bot-keuangan/credentials.json` lalu edit `.env`:
   ```bash
   nano /opt/bot-keuangan/.env
   ```
4. Tes jalan dulu sebentar untuk pastikan tidak ada error:
   ```bash
   .venv/bin/python main.py
   ```
   Kalau sudah muncul log `Bot Keuangan aktif...` dan membalas chat di Telegram, tekan `Ctrl+C`.
5. Pasang sebagai service 24 jam (`systemd`) supaya otomatis nyala kalau VPS restart:
   ```bash
   sudo cp deploy/bot-keuangan.service /etc/systemd/system/bot-keuangan.service
   sudo systemctl daemon-reload
   sudo systemctl enable --now bot-keuangan
   ```
6. Perintah pantau di VPS:
   ```bash
   sudo systemctl status bot-keuangan      # cek status hidup/mati
   sudo journalctl -u bot-keuangan -f      # lihat log langsung
   sudo systemctl restart bot-keuangan     # restart bot setelah ubah .env
   ```

---

## Cara Coba di PC Windows (PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
# Edit .env dulu, lalu jalankan:
python main.py
```

## Menjalankan Tes Otomatis (PowerShell)

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```
