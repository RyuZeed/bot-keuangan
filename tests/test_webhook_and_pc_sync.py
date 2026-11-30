from __future__ import annotations

import asyncio
import json
import threading
import unittest
import urllib.error
import urllib.request
from datetime import date, datetime, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from zoneinfo import ZoneInfo

from pc_sync.sync_itemku_profit import build_target_dates, build_u7buy_months, run_sync
from src.bot import FinanceBotService
from src.config import Config
from src.database import Database
from src.webhook import ProfitWebhookServer
from tests.test_bot import FakeSheets


class MockDashboardServer:
    def __init__(
        self,
        month_data: dict[str, list[dict]],
        month_summary: dict[str, dict] | None = None,
    ) -> None:
        self.month_data = month_data
        self.month_summary = month_summary if month_summary is not None else {}
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def base_url(self) -> str:
        assert self._httpd is not None
        return f"http://127.0.0.1:{self._httpd.server_address[1]}"

    def start(self) -> None:
        month_data = self.month_data
        month_summary = self.month_summary

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                return

            def do_GET(self) -> None:  # noqa: N802
                if self.path.startswith("/api/bot/profit?month="):
                    ym = self.path.split("month=", 1)[1].split("&", 1)[0]
                    days = month_data.get(ym, [])
                    payload: dict = {"month": ym, "days": days}
                    if ym in month_summary:
                        payload["summary"] = month_summary[ym]
                    body = json.dumps({"code": 200, "data": payload}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(404)
                self.end_headers()

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._httpd:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._thread:
            self._thread.join(timeout=5)
            self._thread = None


class TestWebhookAndPcSync(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tz = ZoneInfo("Asia/Jakarta")
        self.config = Config(
            telegram_bot_token="123456:TEST_TOKEN",
            allowed_users=(101,),
            spreadsheet_url="https://docs.google.com/spreadsheets/d/dummy/edit",
            spreadsheet_worksheet="",
            google_credentials_file="",
            google_credentials_json="",
            database_path=Path(":memory:"),
            timezone=self.tz,
            daily_summary_time=time(0, 0),
            daily_summary_chat_ids=(101,),
            sync_retry_interval_seconds=300,
            sync_webhook_host="127.0.0.1",
            sync_webhook_port=0,
            sync_api_secret="rahasia-super-panjang-untuk-tes",
        )
        self.db = Database(":memory:")
        self.sheets = FakeSheets(enabled=True)
        self.service = FinanceBotService(self.config, self.db, self.sheets)
        self.notifications: list[str] = []

        async def capture_notif(text: str) -> None:
            self.notifications.append(text)

        self.webhook = ProfitWebhookServer(
            host="127.0.0.1",
            port=0,
            secret=self.config.sync_api_secret,
            service=self.service,
            loop=asyncio.get_running_loop(),
            notify_callback=capture_notif,
        )
        self.webhook.start()

        self.dashboard_data = {
            "2026-11": [
                {
                    "day": "2026-11-29",
                    "ps99Profit": 250_000,
                    "bbProfit": 150_000,
                    "itemkuProfit": 400_000,
                    "loss": 0,
                    "profit": 400_000,
                    "orders": 12,
                },
                {
                    "day": "2026-11-30",
                    "ps99Profit": 300_000,
                    "bbProfit": 0,
                    "itemkuProfit": 300_000,
                    "loss": 0,
                    "profit": 300_000,
                    "orders": 8,
                },
            ]
        }
        self.dashboard_summary: dict[str, dict] = {}
        self.dashboard = MockDashboardServer(self.dashboard_data, self.dashboard_summary)
        self.dashboard.start()

    async def asyncTearDown(self) -> None:
        self.dashboard.stop()
        self.webhook.stop()
        self.db.close()

    async def test_webhook_health_and_unauthorized_rejected(self) -> None:
        base = f"http://127.0.0.1:{self.webhook.bound_port}"

        def _check_health() -> dict:
            with urllib.request.urlopen(f"{base}/health", timeout=5) as resp:
                return json.loads(resp.read().decode("utf-8"))

        health = await asyncio.to_thread(_check_health)
        self.assertTrue(health["ok"])

        def _bad_post() -> int:
            req = urllib.request.Request(
                f"{base}/api/profit",
                data=b'{"date":"2026-11-29","amount":100000,"source_key":"x"}',
                method="POST",
                headers={"Content-Type": "application/json", "X-Sync-Secret": "salah"},
            )
            try:
                urllib.request.urlopen(req, timeout=5)
                return 200
            except urllib.error.HTTPError as exc:
                return exc.code

        status_code = await asyncio.to_thread(_bad_post)
        self.assertEqual(status_code, 401)

    async def test_pc_sync_end_to_end_create_dedup_and_update(self) -> None:
        # Catat pengeluaran tanggal 29 sebesar 300k dulu
        await self.service.record_message(
            user_id=101,
            user_name="Rio",
            text="belanja 300k",
            current_time=datetime(2026, 11, 29, 12, 0, 0, tzinfo=self.tz),
        )
        self.assertEqual(len(self.sheets.rows), 1)

        vps_url = f"http://127.0.0.1:{self.webhook.bound_port}"
        # Hari ini 1 Desember -> lookback 2 hari = 29 Nov & 30 Nov (lintas bulan!)
        target_dates = build_target_dates(date(2026, 12, 1), lookback_days=2)
        self.assertEqual(target_dates, ["2026-11-29", "2026-11-30"])

        # 1. Sync pertama -> created 2 hari
        res1 = await asyncio.to_thread(
            run_sync,
            dashboard_base_url=self.dashboard.base_url,
            vps_sync_url=vps_url,
            secret=self.config.sync_api_secret,
            target_dates=target_dates,
        )
        self.assertEqual([r["status"] for r in res1], ["created", "created"])
        self.assertEqual(len(self.sheets.rows), 3)  # 1 belanja + 2 profit
        self.assertEqual(len(self.notifications), 2)
        self.assertIn("PS99 Rp250.000 + BB Rp150.000", self.notifications[0])
        self.assertIn("Sisa pendapatan bulan 2026-11: +Rp100.000", self.notifications[0])
        self.assertIn("Sisa pendapatan bulan 2026-11: +Rp400.000", self.notifications[1])

        # 2. Sync kedua dengan data sama -> unchanged, zero duplikat, zero notif tambahan
        res2 = await asyncio.to_thread(
            run_sync,
            dashboard_base_url=self.dashboard.base_url,
            vps_sync_url=vps_url,
            secret=self.config.sync_api_secret,
            target_dates=target_dates,
        )
        self.assertEqual([r["status"] for r in res2], ["unchanged", "unchanged"])
        self.assertEqual(len(self.sheets.rows), 3)
        self.assertEqual(len(self.notifications), 2)

        # 3. Revisi harga di dashboard (tgl 30 naik dari 300k ke 350k) -> updated di tempat!
        self.dashboard_data["2026-11"][1]["ps99Profit"] = 350_000
        self.dashboard_data["2026-11"][1]["itemkuProfit"] = 350_000
        res3 = await asyncio.to_thread(
            run_sync,
            dashboard_base_url=self.dashboard.base_url,
            vps_sync_url=vps_url,
            secret=self.config.sync_api_secret,
            target_dates=target_dates,
        )
        self.assertEqual([r["status"] for r in res3], ["unchanged", "updated"])
        # Jumlah baris di Google Sheets TETAP 3 (update in-place, bukan nambah baris dobel!)
        self.assertEqual(len(self.sheets.rows), 3)
        self.assertEqual(self.sheets.rows[2][3], 350_000)
        self.assertEqual(len(self.notifications), 3)
        self.assertIn("Revisi Profit Otomatis", self.notifications[2])
        self.assertIn("+Rp450.000", self.notifications[2])

    async def test_pc_sync_u7buy_monthly_skip_create_dedup_and_update(self) -> None:
        vps_url = f"http://127.0.0.1:{self.webhook.bound_port}"

        # Tengah bulan Desember: cek bulan lalu (Nov) + bulan ini (Des)
        months = build_u7buy_months(date(2026, 12, 10), ["2026-12-08", "2026-12-09"])
        self.assertEqual(months, ["2026-11", "2026-12"])
        self.assertEqual(
            build_u7buy_months(date(2026, 12, 10), ["2026-11-29"], single_date="2026-11-29"),
            ["2026-11"],
        )

        # 1. Kurs belum diisi & ada modal kosong -> harus di-skip (tidak kirim angka mentah)
        self.dashboard_summary["2026-11"] = {
            "u7buy": {
                "orders": 34,
                "usdRate": 18460,
                "profit": 612_780,
                "missingCost": 1,
                "missingRate": 0,
            }
        }
        self.dashboard_summary["2026-12"] = {
            "u7buy": {
                "orders": 2,
                "usdRate": None,
                "profit": None,
                "missingCost": 0,
                "missingRate": 0,
            }
        }
        res_skip = await asyncio.to_thread(
            run_sync,
            dashboard_base_url=self.dashboard.base_url,
            vps_sync_url=vps_url,
            secret=self.config.sync_api_secret,
            target_dates=["2026-12-09"],
            u7buy_months=months,
        )
        self.assertEqual(res_skip, [])
        self.assertEqual(len(self.sheets.rows), 0)

        # 2. Modal lengkap untuk 2026-11 -> created 1 baris di tanggal akhir bulan (2026-11-30)
        self.dashboard_summary["2026-11"]["u7buy"]["missingCost"] = 0
        res1 = await asyncio.to_thread(
            run_sync,
            dashboard_base_url=self.dashboard.base_url,
            vps_sync_url=vps_url,
            secret=self.config.sync_api_secret,
            target_dates=["2026-12-09"],
            u7buy_months=months,
        )
        self.assertEqual([r["status"] for r in res1], ["created"])
        self.assertEqual(res1[0]["date"], "2026-11-30")
        self.assertEqual(res1[0]["amount"], 612_780)
        self.assertEqual(len(self.sheets.rows), 1)
        self.assertIn("Profit U7BUY 2026-11 (34 order, kurs Rp18.460)", self.notifications[0])

        # 3. Sync ulang dengan angka sama -> unchanged, tidak dobel
        res2 = await asyncio.to_thread(
            run_sync,
            dashboard_base_url=self.dashboard.base_url,
            vps_sync_url=vps_url,
            secret=self.config.sync_api_secret,
            target_dates=["2026-12-09"],
            u7buy_months=months,
        )
        self.assertEqual([r["status"] for r in res2], ["unchanged"])
        self.assertEqual(len(self.sheets.rows), 1)
        self.assertEqual(len(self.notifications), 1)

        # 4. Update kurs/profit U7BUY 2026-11 -> updated in-place di baris yang sama
        self.dashboard_summary["2026-11"]["u7buy"]["usdRate"] = 18500
        self.dashboard_summary["2026-11"]["u7buy"]["profit"] = 624_200
        res3 = await asyncio.to_thread(
            run_sync,
            dashboard_base_url=self.dashboard.base_url,
            vps_sync_url=vps_url,
            secret=self.config.sync_api_secret,
            target_dates=["2026-12-09"],
            u7buy_months=months,
        )
        self.assertEqual([r["status"] for r in res3], ["updated"])
        self.assertEqual(len(self.sheets.rows), 1)
        self.assertEqual(self.sheets.rows[0][3], 624_200)
        self.assertEqual(len(self.notifications), 2)
        self.assertIn("Revisi Profit Otomatis", self.notifications[1])

    async def test_sync_min_date_blocks_previous_month_itemku_and_u7buy(self) -> None:
        # Start 1 Desember 2026 -> semua tanggal & bulan November wajib diblokir
        self.assertEqual(
            build_target_dates(date(2026, 12, 1), lookback_days=3, min_date="2026-12-01"),
            [],
        )
        self.assertEqual(
            build_target_dates(date(2026, 12, 2), lookback_days=3, min_date="2026-12-01"),
            ["2026-12-01"],
        )
        self.assertEqual(
            build_target_dates(date(2026, 12, 1), single_date="2026-11-30", min_date="2026-12-01"),
            [],
        )
        self.assertEqual(
            build_u7buy_months(date(2026, 12, 10), ["2026-12-09"], min_date="2026-12-01"),
            ["2026-12"],
        )
        # Masuk Januari 2027 -> Desember 2026 tetap ikut supaya revisi U7BUY Des tetap ter-sync
        self.assertEqual(
            build_u7buy_months(date(2027, 1, 5), ["2027-01-04"], min_date="2026-12-01"),
            ["2026-12", "2027-01"],
        )

        # Pastikan run_sync dengan tanggal & bulan terfilter tidak mengirim apa pun ke VPS
        vps_url = f"http://127.0.0.1:{self.webhook.bound_port}"
        self.dashboard_summary["2026-11"] = {
            "u7buy": {
                "orders": 34,
                "usdRate": 18460,
                "profit": 612_780,
                "missingCost": 0,
                "missingRate": 0,
            }
        }
        res = await asyncio.to_thread(
            run_sync,
            dashboard_base_url=self.dashboard.base_url,
            vps_sync_url=vps_url,
            secret=self.config.sync_api_secret,
            target_dates=build_target_dates(
                date(2026, 12, 1), lookback_days=3, min_date="2026-12-01"
            ),
            u7buy_months=build_u7buy_months(
                date(2026, 12, 1), [], min_date="2026-12-01"
            ),
        )
        self.assertEqual(res, [])
        self.assertEqual(len(self.sheets.rows), 0)
        self.assertEqual(len(self.notifications), 0)


if __name__ == "__main__":
    unittest.main()
