from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

WIB = ZoneInfo("Asia/Jakarta")
DEFAULT_ENV_FILE = Path(__file__).resolve().parent / ".env.pc"


@dataclass(frozen=True)
class SyncItem:
    day: str
    itemku_profit: int
    ps99_profit: int
    bb_profit: int
    orders: int
    description: str
    source_key: str


def format_rp(amount: int) -> str:
    sign = "-" if amount < 0 else ""
    return f"{sign}Rp{abs(amount):,}".replace(",", ".")


def load_env_file(env_path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not env_path.exists():
        return values
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key:
            values[key] = val
    return values


def get_setting(name: str, env_values: dict[str, str], default: str = "") -> str:
    return (os.environ.get(name) or env_values.get(name) or default).strip()


def build_target_dates(
    today: date,
    *,
    single_date: str | None = None,
    lookback_days: int = 3,
    include_today: bool = False,
) -> list[str]:
    if single_date:
        return [date.fromisoformat(single_date).isoformat()]

    end_day = today if include_today else today - timedelta(days=1)
    days_count = max(1, lookback_days)
    start_day = end_day - timedelta(days=days_count - 1)
    result: list[str] = []
    cur = start_day
    while cur <= end_day:
        result.append(cur.isoformat())
        cur += timedelta(days=1)
    return result


def build_itemku_description(ps99_profit: int, bb_profit: int) -> str:
    parts: list[str] = []
    if ps99_profit != 0:
        parts.append(f"PS99 {format_rp(ps99_profit)}")
    if bb_profit != 0:
        parts.append(f"BB {format_rp(bb_profit)}")
    if parts:
        return f"Profit Itemku ({' + '.join(parts)})"
    return "Profit Itemku"


def fetch_dashboard_month(base_url: str, ym: str, timeout: int = 15) -> list[dict]:
    url = f"{base_url.rstrip('/')}/api/bot/profit?month={ym}"
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = json.loads(resp.read().decode("utf-8"))

    data = body.get("data") if isinstance(body, dict) else None
    days = data.get("days") if isinstance(data, dict) else None
    if not isinstance(days, list):
        raise ValueError(f"Format respons dashboard untuk {ym} tidak dikenali.")
    return days


def collect_sync_items(
    dashboard_base_url: str, target_dates: list[str], *, timeout: int = 15
) -> list[SyncItem]:
    months = list(dict.fromkeys(d[:7] for d in target_dates))
    by_day: dict[str, dict] = {}
    for ym in months:
        for row in fetch_dashboard_month(dashboard_base_url, ym, timeout=timeout):
            day_str = str(row.get("day", "")).strip()
            if day_str:
                by_day[day_str] = row

    items: list[SyncItem] = []
    for day_str in target_dates:
        row = by_day.get(day_str)
        if not row:
            continue
        itemku_profit = int(round(float(row.get("itemkuProfit", 0) or 0)))
        ps99_profit = int(round(float(row.get("ps99Profit", 0) or 0)))
        bb_profit = int(round(float(row.get("bbProfit", 0) or 0)))
        orders = int(row.get("orders", 0) or 0)
        if itemku_profit <= 0:
            continue
        items.append(
            SyncItem(
                day=day_str,
                itemku_profit=itemku_profit,
                ps99_profit=ps99_profit,
                bb_profit=bb_profit,
                orders=orders,
                description=build_itemku_description(ps99_profit, bb_profit),
                source_key=f"dashboard_itemku:{day_str}",
            )
        )
    return items


def push_item_to_vps(
    vps_base_url: str,
    secret: str,
    item: SyncItem,
    *,
    notify: bool = True,
    timeout: int = 20,
) -> dict:
    url = f"{vps_base_url.rstrip('/')}/api/profit"
    payload = json.dumps(
        {
            "date": item.day,
            "amount": item.itemku_profit,
            "source_key": item.source_key,
            "description": item.description,
            "notify": notify,
        }
    ).encode("utf-8")

    req = urllib.request.Request(
        url,
        data=payload,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-Sync-Secret": secret,
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def run_sync(
    *,
    dashboard_base_url: str,
    vps_sync_url: str,
    secret: str,
    target_dates: list[str],
    dry_run: bool = False,
    notify: bool = True,
) -> list[dict]:
    items = collect_sync_items(dashboard_base_url, target_dates)
    results: list[dict] = []

    if not items:
        print(f"[SYNC] Tidak ada profit Itemku > 0 untuk tanggal: {', '.join(target_dates)}")
        return results

    for item in items:
        if dry_run:
            print(
                f"[DRY-RUN] {item.day} | {format_rp(item.itemku_profit)} | "
                f"{item.description} | key={item.source_key}"
            )
            results.append({"day": item.day, "status": "dry_run", "amount": item.itemku_profit})
            continue

        res = push_item_to_vps(vps_sync_url, secret, item, notify=notify)
        status = res.get("status", "ok")
        print(
            f"[SYNC] {item.day} | {format_rp(item.itemku_profit)} | "
            f"{item.description} -> {status}"
        )
        results.append(res)

    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Baca profit harian Itemku (PS99 + Blade Ball) dari dashboard lokal lalu kirim ke bot VPS."
    )
    parser.add_argument("--env", default=str(DEFAULT_ENV_FILE), help="Path ke file .env.pc")
    parser.add_argument("--date", default=None, help="Sync 1 tanggal spesifik (YYYY-MM-DD)")
    parser.add_argument("--days", type=int, default=None, help="Cek mundur N hari terakhir sampai kemarin")
    parser.add_argument("--include-today", action="store_true", help="Sertakan tanggal hari ini juga")
    parser.add_argument("--dry-run", action="store_true", help="Tampilkan angka saja tanpa mengirim ke VPS")
    parser.add_argument("--quiet", action="store_true", help="Kirim ke VPS tanpa notif Telegram")
    args = parser.parse_args(argv)

    env_values = load_env_file(Path(args.env))
    dashboard_url = get_setting("DASHBOARD_BASE_URL", env_values, "http://127.0.0.1:3000")
    vps_url = get_setting("VPS_SYNC_URL", env_values)
    secret = get_setting("SYNC_API_SECRET", env_values)
    lookback = args.days or int(get_setting("LOOKBACK_DAYS", env_values, "3") or "3")

    if not args.dry_run and (not vps_url or not secret):
        print(
            "[ERROR] VPS_SYNC_URL dan SYNC_API_SECRET wajib diisi di pc_sync/.env.pc "
            "(atau jalankan dengan --dry-run untuk cek angka dari dashboard dulu).",
            file=sys.stderr,
        )
        return 1

    today = datetime.now(WIB).date()
    target_dates = build_target_dates(
        today,
        single_date=args.date,
        lookback_days=lookback,
        include_today=args.include_today,
    )

    try:
        run_sync(
            dashboard_base_url=dashboard_url,
            vps_sync_url=vps_url,
            secret=secret,
            target_dates=target_dates,
            dry_run=args.dry_run,
            notify=not args.quiet,
        )
    except urllib.error.URLError as exc:
        print(f"[ERROR] Gagal terhubung (pastikan dashboard/VPS nyala): {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"[ERROR] Gagal sync: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
