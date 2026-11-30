from __future__ import annotations

import asyncio
import hmac
import json
import logging
import threading
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING, Awaitable, Callable

if TYPE_CHECKING:
    from src.bot import FinanceBotService

logger = logging.getLogger(__name__)

MAX_BODY_BYTES = 16_384


class ProfitWebhookServer:
    """Server HTTP kecil (stdlib) di VPS untuk menerima profit otomatis dari dashboard PC."""

    def __init__(
        self,
        *,
        host: str,
        port: int,
        secret: str,
        service: FinanceBotService,
        loop: asyncio.AbstractEventLoop,
        notify_callback: Callable[[str], Awaitable[None]] | None = None,
    ) -> None:
        self._host = host
        self._port = port
        self._secret = secret
        self._service = service
        self._loop = loop
        self._notify_callback = notify_callback
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def bound_port(self) -> int:
        if self._httpd is None:
            return self._port
        return int(self._httpd.server_address[1])

    def start(self) -> None:
        secret = self._secret
        service = self._service
        loop = self._loop
        notify_callback = self._notify_callback

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                logger.info("Webhook %s - " + format, self.address_string(), *args)

            def _send_json(self, status: int, payload: dict) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:  # noqa: N802
                if self.path.rstrip("/") == "/health":
                    self._send_json(200, {"ok": True})
                    return
                self._send_json(404, {"ok": False, "error": "Not found"})

            def do_POST(self) -> None:  # noqa: N802
                if self.path.rstrip("/") != "/api/profit":
                    self._send_json(404, {"ok": False, "error": "Not found"})
                    return

                provided = self.headers.get("X-Sync-Secret", "")
                if not provided or not hmac.compare_digest(provided, secret):
                    self._send_json(401, {"ok": False, "error": "Unauthorized"})
                    return

                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    self._send_json(400, {"ok": False, "error": "Invalid Content-Length"})
                    return

                if length <= 0 or length > MAX_BODY_BYTES:
                    self._send_json(400, {"ok": False, "error": "Body kosong atau terlalu besar"})
                    return

                raw = self.rfile.read(length)
                try:
                    data = json.loads(raw.decode("utf-8"))
                except Exception:
                    self._send_json(400, {"ok": False, "error": "JSON tidak valid"})
                    return

                if not isinstance(data, dict):
                    self._send_json(400, {"ok": False, "error": "Payload harus JSON object"})
                    return

                raw_date = str(data.get("date", "")).strip()
                try:
                    tx_date = date.fromisoformat(raw_date).isoformat()
                except ValueError:
                    self._send_json(400, {"ok": False, "error": "Field 'date' harus YYYY-MM-DD"})
                    return

                raw_amount = data.get("amount")
                if isinstance(raw_amount, bool) or not isinstance(raw_amount, (int, float)):
                    self._send_json(400, {"ok": False, "error": "Field 'amount' harus angka"})
                    return
                amount = int(round(raw_amount))
                if amount <= 0:
                    self._send_json(400, {"ok": False, "error": "Field 'amount' harus > 0"})
                    return

                source_key = str(data.get("source_key", "")).strip()
                if not source_key or len(source_key) > 120:
                    self._send_json(
                        400, {"ok": False, "error": "Field 'source_key' wajib diisi (maks 120 char)"}
                    )
                    return

                description = str(data.get("description", "Profit Itemku")).strip() or "Profit Itemku"
                notify = bool(data.get("notify", True))

                async def _process() -> dict:
                    status, tx, month_sum, notif_text = await service.ingest_external_profit(
                        source_key=source_key,
                        tx_date=tx_date,
                        amount=amount,
                        description=description,
                        notify=notify,
                    )
                    if notif_text and notify_callback is not None:
                        try:
                            await notify_callback(notif_text)
                        except Exception as exc:
                            logger.warning("Gagal kirim notif Telegram webhook: %s", exc)
                    return {
                        "ok": True,
                        "status": status,
                        "id": tx.id,
                        "date": tx.tx_date,
                        "amount": tx.amount,
                        "month_net": month_sum.net,
                    }

                try:
                    future = asyncio.run_coroutine_threadsafe(_process(), loop)
                    result = future.result(timeout=30)
                except Exception as exc:
                    logger.exception("Error memproses webhook /api/profit: %s", exc)
                    self._send_json(500, {"ok": False, "error": str(exc)})
                    return

                self._send_json(200, result)

        self._httpd = ThreadingHTTPServer((self._host, self._port), Handler)
        self._thread = threading.Thread(
            target=self._httpd.serve_forever,
            name="profit-webhook-server",
            daemon=True,
        )
        self._thread.start()
        logger.info(
            "Webhook penerima profit aktif di http://%s:%d/api/profit",
            self._host,
            self.bound_port,
        )

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None
