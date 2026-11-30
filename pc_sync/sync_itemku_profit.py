from __future__ import annotations

import argparse
import calendar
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


def parse_min_date(raw: str | None) -> date | None:
    text = (raw or "").strip()
    if not text:
        return None
    return date.fromisoformat(text)


def build_target_dates(
    today: date,
    *,
    single_date: str | None = None,
    lookback_days: int = 3,
    include_today: bool = False,
    min_date: str | None = None,
) -> list[str]:
    floor = parse_min_date(min_date)
    if single_date:
        target = date.fromisoformat(single_date)
        if floor is not None and target < floor:
            return []
        return [target.isoformat()]

    end_day = today if include_today else today - timedelta(days=1)
    days_count = max(1, lookback_days)
    start_day = end_day - timedelta(days=days_count - 1)
    result: list[str] = []
    cur = start_day
    while cur <= end_day:
        if floor is None or cur >= floor:
            result.append(cur.isoformat())
        cur += timedelta(days=1)
    return result


def build_u7buy_months(
    today: date,
    target_dates: list[str],
    *,
    single_date: str | None = None,
    min_date: str | None = None,
) -> list[str]:
    floor = parse_min_date(min_date)
    min_month = floor.strftime("%Y-%m") if floor is not None else None

    if single_date:
        ym = date.fromisoformat(single_date).isoformat()[:7]
        if min_month is not None and ym < min_month:
            return []
        return [ym]

    prev_month = (today.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    cur_month = today.strftime("%Y-%m")
    months = {prev_month, cur_month}
    months.update(d[:7] for d in target_dates)
    if min_month is not None:
        months = {m for m in months if m >= min_month}
    return sorted(months)


def month_end_iso(ym: str) -> str:
    year_str, month_str = ym.split("-", 1)
    year, month = int(year_str), int(month_str)
    last_day = calendar.monthrange(year, month)[1]
    return f"{year:04d}-{month:02d}-{last_day:02d}"


def build_itemku_description(ps99_profit: int, bb_profit: int) -> str:
    parts: list[str] = []
    if ps99_profit != 0:
        parts.append(f"PS99 {format_rp(ps99_profit)}")
    if bb_profit != 0:
        parts.append(f"BB {format_rp(bb_profit)}")
    if parts:
        return f"Profit Itemku ({' + '.join(parts)})"
    return "Profit Itemku"


def build_u7buy_description(ym: str, orders: int, usd_rate: int | None) -> str:
    details: list[str] = []
    if orders > 0:
        details.append(f"{orders} order")
    if usd_rate and usd_rate > 0:
        details.append(f"kurs {format_rp(usd_rate)}")
    if details:
        return f"Profit U7BUY {ym} ({', '.join(details)})"
    return f"Profit U7BUY {ym}"


def fetch_dashboard_month_data(base_url: str, ym: str, timeout: int = 15) -> dict:
    url = f"{base_url.rstrip('/')}/api/bot/profit?month={ym}"
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = json.loads(resp.read().decode("utf-8"))

    data = body.get("data") if isinstance(body, dict) else None
    days = data.get("days") if isinstance(data, dict) else None
    if not isinstance(days, list):
        raise ValueError(f"Format respons dashboard untuk {ym} tidak dikenali.")
    return data


def fetch_dashboard_month(base_url: str, ym: str, timeout: int = 15) -> list[dict]:
    return fetch_dashboard_month_data(base_url, ym, timeout=timeout)["days"]


def collect_u7buy_sync_items(
    month_payloads: dict[str, dict], months: list[str]
) -> list[SyncItem]:
    items: list[SyncItem] = []
    for ym in months:
        payload = month_payloads.get(ym)
        if not isinstance(payload, dict):
            continue
        summary = payload.get("summary")
        u7buy = summary.get("u7buy") if isinstance(summary, dict) else None
        if not isinstance(u7buy, dict):
            continue

        raw_profit = u7buy.get("profit")
        raw_rate = u7buy.get("usdRate")
        if raw_profit is None or raw_rate is None:
            continue

        usd_rate = int(round(float(raw_rate)))
        u7_profit = int(round(float(raw_profit)))
        if usd_rate <= 0 or u7_profit <= 0:
            continue

        missing_cost = int(u7buy.get("missingCost", 0) or 0)
        missing_rate = int(u7buy.get("missingRate", 0) or 0)
        if missing_cost > 0 or missing_rate > 0:
            print(
                f"[SYNC] Skip Profit U7BUY {ym}: masih ada modal/rate belum lengkap "
                f"(missingCost={missing_cost}, missingRate={missing_rate})"
            )
            continue

        orders = int(u7buy.get("orders", 0) or 0)
        tx_date = str(payload.get("endDay") or "").strip() or month_end_iso(ym)
        items.append(
            SyncItem(
                day=tx_date,
                itemku_profit=u7_profit,
                ps99_profit=0,
                bb_profit=0,
                orders=orders,
                description=build_u7buy_description(ym, orders, usd_rate),
                source_key=f"dashboard_u7buy:{ym}",
            )
        )
    return items


def collect_sync_items(
    dashboard_base_url: str,
    target_dates: list[str],
    *,
    u7buy_months: list[str] | None = None,
    timeout: int = 15,
) -> list[SyncItem]:
    itemku_months = list(dict.fromkeys(d[:7] for d in target_dates))
    resolved_u7_months = (
        itemku_months if u7buy_months is None else list(dict.fromkeys(u7buy_months))
    )
    all_months = list(dict.fromkeys(itemku_months + resolved_u7_months))

    month_payloads: dict[str, dict] = {}
    by_day: dict[str, dict] = {}
    for ym in all_months:
        payload = fetch_dashboard_month_data(dashboard_base_url, ym, timeout=timeout)
        month_payloads[ym] = payload
        for row in payload["days"]:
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

    items.extend(collect_u7buy_sync_items(month_payloads, resolved_u7_months))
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
    u7buy_months: list[str] | None = None,
    dry_run: bool = False,
    notify: bool = True,
) -> list[dict]:
    items = collect_sync_items(
        dashboard_base_url, target_dates, u7buy_months=u7buy_months
    )
    results: list[dict] = []

    if not items:
        scope = ", ".join(target_dates) if target_dates else "(tidak ada tanggal target)"
        print(f"[SYNC] Tidak ada profit > 0 untuk dikirim (tanggal: {scope})")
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
    min_date = get_setting("SYNC_MIN_DATE", env_values) or None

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
        min_date=min_date,
    )

    u7buy_months = build_u7buy_months(
        today, target_dates, single_date=args.date, min_date=min_date
    )

    try:
        run_sync(
            dashboard_base_url=dashboard_url,
            vps_sync_url=vps_url,
            secret=secret,
            target_dates=target_dates,
            u7buy_months=u7buy_months,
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
