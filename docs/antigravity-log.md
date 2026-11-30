# Antigravity Commit Log

| Tanggal (WIB) | Judul Commit | Ringkasan Perubahan | File Utama |
|---|---|---|---|
| 2026-11-30 22:13 | Build ulang bot keuangan Telegram (SQLite + Google Sheets + VPS) | Bangun ulang bot dari nol: input belanjaan santai & multi-baris, perbaikan parse angka desimal, hapus kategori `restock`, tambah `/profit` + rekap otomatis 00:00 WIB, backup lokal SQLite + auto-retry Google Sheets, `/undo`, `/hapus`, `/export`, setup systemd VPS Linux, dan 21 tes otomatis. | `main.py`, `src/bot.py`, `src/parser.py`, `src/categories.py`, `src/database.py`, `src/sheets.py`, `src/formatter.py`, `src/config.py`, `deploy/bot-keuangan.service`, `deploy/install-vps.sh`, `README.md`, `tests/` |
