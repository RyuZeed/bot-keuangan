# Bot Keuangan Telegram (Google Sheets + SQLite + Auto Sync Itemku)

Versi build ulang dari `RyuZeed/bot-keuangan` yang lebih santai dipakai, mendukung input tanggal bebas, hitung sisa pendapatan bulanan otomatis, dan bisa menerima profit harian Itemku (PS99 + Blade Ball) langsung dari dashboard PC Windows tanpa menyentuh kode dashboard.

## Fitur Utama
- **Ngetik belanjaan & profit super santai (bisa tanggal bebas + rapel):**
  - Belanjaan biasa: `kopi 15k`, `indomaret 45.5rb`, `bensin 30.000`, `- 20000 parkir`
  - Belanjaan tanggal sebelumnya: `bensin tanggal 29 30k`, `kopi kemarin 15k`
  - Profit harian tanggal bebas (bisa rapel sekaligus 1 chat):
    ```
    profit tanggal 30 500k
    profit tanggal 1 100k
    ```
    - Jika sekarang tanggal 1 bulan baru lalu kamu ketik `profit tanggal 30 500k`, bot otomatis memasukkannya ke tanggal **30 bulan sebelumnya**.
  - Withdraw bulanan U7BUY: `gajian u7 8.5jt` atau `profit tanggal 30 8.5jt u7buy`
  - Format perintah `/profit tanggal 29 400k` atau `/profit kemarin 400k` juga didukung.
- **Sisa pendapatan bulan ini langsung muncul** setiap kali profit masuk (baik manual maupun otomatis dari dashboard): `Total Profit − Total Pengeluaran`.
- **Perbaikan hitung nominal** — `1.5jt` / `1,5jt` jadi `Rp1.500.000`, `2.5rb` jadi `Rp2.500`.
- **Kategori otomatis (tanpa `restock`):** `makan`, `transport`, `belanja`, `hiburan`, `ambil uang`, `profit`, `lainnya`.
- **Perintah rekap & kelola di Telegram:**
  - `/hari`, `/kemarin`, `/tgl 29` (atau `/tgl 29/11`), `/minggu`
  - `/bulan`, `/bulan lalu`, `/bulan 11`
  - `/belum` — lihat tanggal mana saja yang belum ada catatan profit
  - `/terakhir`, `/undo`, `/hapus <id>`, `/sync`, `/export` (bisa `/export lalu` atau `/export semua`)
- **Otomatis tarik profit harian Itemku (PS99 + Blade Ball) dari Dashboard PC (Opsional):**
  - 100% read-only ke `http://127.0.0.1:3000/api/bot/profit` (tidak mengubah/merestart kode dashboard).
  - Anti-dobel per tanggal (`dashboard_itemku:YYYY-MM-DD`): kalau harga di dashboard direvisi, baris lama ikut diperbarui (bukan ditambah dobel).
- **Aman & anti hilang data:** Semua catatan disimpan dulu ke SQLite lokal (`data/keuangan.db`), lalu disinkronkan ke **Google Sheets** dengan 6 kolom yang sama seperti Sheet lama (`Waktu`, `Nama`, `Tipe`, `Jumlah`, `Keterangan`, `Kategori`).

---

## Langkah Persiapan Wajib (Keamanan)
1. **Ganti token Telegram lama:** Karena token bot lama sempat tertulis di commit awal repo GitHub publik, buka `@BotFather` -> `/mybots` -> pilih bot -> **API Token** -> **Revoke current token**.
2. **Siapkan `credentials.json`** (Google Service Account dengan akses **Editor** ke Google Sheet kamu).
3. **Isi file `.env`** dari `.env.example` (jangan pernah upload `.env`, `pc_sync/.env.pc`, atau `credentials.json` ke GitHub).

---

## Cara Pasang / Update di VPS Linux (Ubuntu / Debian)

### Pasang pertama kali
```bash
cd /opt/bot-keuangan
sudo apt update && sudo apt install -y python3 python3-venv python3-pip
bash deploy/install-vps.sh
nano /opt/bot-keuangan/.env
sudo cp deploy/bot-keuangan.service /etc/systemd/system/bot-keuangan.service
sudo systemctl daemon-reload
sudo systemctl enable --now bot-keuangan
```

### Update setelah ada fitur baru di GitHub
```bash
cd /opt/bot-keuangan
git pull origin master
.venv/bin/python -m unittest discover -s tests -v
sudo systemctl restart bot-keuangan
sudo systemctl status bot-keuangan
```

---

## Cara Aktifkan Auto-Sync Profit Itemku (PC Windows → VPS)

### 1. Di VPS (`/opt/bot-keuangan/.env`)
Tambahkan / isi 3 baris ini lalu restart service `bot-keuangan`:
```env
SYNC_WEBHOOK_HOST=127.0.0.1
SYNC_WEBHOOK_PORT=8787
SYNC_API_SECRET=ganti_dengan_password_acak_panjang
```
Disarankan expose `http://127.0.0.1:8787` lewat **Cloudflare Tunnel** (misal `https://keuangan.meowx.web.id`) supaya otomatis HTTPS dan tidak perlu buka port firewall di VPS.

### 2. Di PC Windows (PowerShell)
1. Salin file konfigurasi pengirim:
   ```powershell
   Copy-Item .\pc_sync\.env.pc.example .\pc_sync\.env.pc
   ```
2. Edit `pc_sync\.env.pc`, isi `VPS_SYNC_URL` (contoh `https://keuangan.meowx.web.id`) dan `SYNC_API_SECRET` (harus sama dengan `.env` VPS).
3. Tes baca angka dari dashboard dulu tanpa mengirim apa pun (`--dry-run`):
   ```powershell
   .\.venv\Scripts\python.exe .\pc_sync\sync_itemku_profit.py --dry-run
   ```
4. Tes kirim 1 kali manual:
   ```powershell
   .\.venv\Scripts\python.exe .\pc_sync\sync_itemku_profit.py
   ```
5. Pasang jadwal otomatis Windows Task Scheduler (jalan tiap jam `00:05 WIB` + 2 menit setelah login Windows):
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\pc_sync\install-task.ps1
   ```

---

## Menjalankan Tes Otomatis (PowerShell)

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```
