from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from src.parser import TX_EXPENSE, TX_INCOME


@dataclass(frozen=True)
class Transaction:
    id: int
    created_at: str
    tx_date: str
    user_id: int
    user_name: str
    tx_type: str
    amount: int
    description: str
    category: str
    sheet_synced: bool
    sheet_sync_error: str
    external_key: str | None = None

    def to_sheet_row(self) -> list[str | int]:
        """6 kolom kompatibel dengan Google Sheet repo lama."""
        return [
            self.created_at,
            self.user_name,
            self.tx_type,
            self.amount,
            self.description,
            self.category,
        ]


@dataclass(frozen=True)
class PeriodSummary:
    start_date: str
    end_date: str
    total_expense: int
    total_income: int
    expense_count: int
    income_count: int
    has_profit_entry: bool
    expense_by_category: tuple[tuple[str, int], ...]
    income_by_category: tuple[tuple[str, int], ...]

    @property
    def net(self) -> int:
        return self.total_income - self.total_expense


class Database:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        if str(db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._conn:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS transactions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    tx_date TEXT NOT NULL,
                    user_id INTEGER NOT NULL,
                    user_name TEXT NOT NULL,
                    tx_type TEXT NOT NULL,
                    amount INTEGER NOT NULL,
                    description TEXT NOT NULL,
                    category TEXT NOT NULL,
                    sheet_synced INTEGER NOT NULL DEFAULT 0,
                    sheet_sync_error TEXT NOT NULL DEFAULT '',
                    deleted_at TEXT DEFAULT NULL,
                    external_key TEXT DEFAULT NULL
                )
                """
            )
            # Migrasi aman untuk DB lama yang belum punya kolom external_key
            cols = {
                row["name"]
                for row in self._conn.execute("PRAGMA table_info(transactions)").fetchall()
            }
            if "external_key" not in cols:
                self._conn.execute(
                    "ALTER TABLE transactions ADD COLUMN external_key TEXT DEFAULT NULL"
                )
            self._conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_tx_date_active
                ON transactions (tx_date)
                WHERE deleted_at IS NULL
                """
            )
            self._conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_tx_unsynced
                ON transactions (sheet_synced, id)
                WHERE deleted_at IS NULL
                """
            )
            self._conn.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_tx_external_key_active
                ON transactions (external_key)
                WHERE deleted_at IS NULL AND external_key IS NOT NULL
                """
            )

    def close(self) -> None:
        self._conn.close()

    @staticmethod
    def _row_to_tx(row: sqlite3.Row) -> Transaction:
        return Transaction(
            id=int(row["id"]),
            created_at=str(row["created_at"]),
            tx_date=str(row["tx_date"]),
            user_id=int(row["user_id"]),
            user_name=str(row["user_name"]),
            tx_type=str(row["tx_type"]),
            amount=int(row["amount"]),
            description=str(row["description"]),
            category=str(row["category"]),
            sheet_synced=bool(row["sheet_synced"]),
            sheet_sync_error=str(row["sheet_sync_error"] or ""),
            external_key=str(row["external_key"]) if row["external_key"] else None,
        )

    def add_transaction(
        self,
        *,
        created_at: str,
        tx_date: str,
        user_id: int,
        user_name: str,
        tx_type: str,
        amount: int,
        description: str,
        category: str,
        external_key: str | None = None,
    ) -> Transaction:
        with self._conn:
            cursor = self._conn.execute(
                """
                INSERT INTO transactions (
                    created_at, tx_date, user_id, user_name,
                    tx_type, amount, description, category, external_key
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    created_at,
                    tx_date,
                    user_id,
                    user_name,
                    tx_type,
                    amount,
                    description,
                    category,
                    external_key,
                ),
            )
            tx_id = int(cursor.lastrowid)

        tx = self.get_by_id(tx_id)
        assert tx is not None
        return tx

    def get_by_external_key(self, external_key: str) -> Transaction | None:
        row = self._conn.execute(
            """
            SELECT * FROM transactions
            WHERE external_key = ? AND deleted_at IS NULL
            """,
            (external_key,),
        ).fetchone()
        return self._row_to_tx(row) if row else None

    def upsert_external_transaction(
        self,
        *,
        external_key: str,
        created_at: str,
        tx_date: str,
        user_id: int,
        user_name: str,
        tx_type: str,
        amount: int,
        description: str,
        category: str,
    ) -> tuple[str, Transaction, Transaction | None]:
        """Simpan atau perbarui transaksi otomatis berdasarkan external_key (anti-dobel).

        Return: (status, tx_terbaru, tx_lama_bila_updated)
        status in {'created', 'unchanged', 'updated'}
        """
        existing = self.get_by_external_key(external_key)
        if existing is None:
            created = self.add_transaction(
                created_at=created_at,
                tx_date=tx_date,
                user_id=user_id,
                user_name=user_name,
                tx_type=tx_type,
                amount=amount,
                description=description,
                category=category,
                external_key=external_key,
            )
            return "created", created, None

        if (
            existing.tx_date == tx_date
            and existing.tx_type == tx_type
            and existing.amount == amount
            and existing.description == description
            and existing.category == category
        ):
            return "unchanged", existing, None

        with self._conn:
            self._conn.execute(
                """
                UPDATE transactions
                SET created_at = ?, tx_date = ?, user_name = ?,
                    tx_type = ?, amount = ?, description = ?, category = ?,
                    sheet_synced = 0, sheet_sync_error = ''
                WHERE id = ?
                """,
                (
                    created_at,
                    tx_date,
                    user_name,
                    tx_type,
                    amount,
                    description,
                    category,
                    existing.id,
                ),
            )
        updated = self.get_by_id(existing.id)
        assert updated is not None
        return "updated", updated, existing

    def get_by_id(self, tx_id: int) -> Transaction | None:
        row = self._conn.execute(
            "SELECT * FROM transactions WHERE id = ? AND deleted_at IS NULL",
            (tx_id,),
        ).fetchone()
        return self._row_to_tx(row) if row else None

    def get_last_by_user(self, user_id: int) -> Transaction | None:
        row = self._conn.execute(
            """
            SELECT * FROM transactions
            WHERE user_id = ? AND deleted_at IS NULL
            ORDER BY id DESC
            LIMIT 1
            """,
            (user_id,),
        ).fetchone()
        return self._row_to_tx(row) if row else None

    def get_recent(self, limit: int = 5) -> list[Transaction]:
        rows = self._conn.execute(
            """
            SELECT * FROM transactions
            WHERE deleted_at IS NULL
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [self._row_to_tx(row) for row in rows]

    def mark_synced(self, tx_id: int) -> None:
        with self._conn:
            self._conn.execute(
                """
                UPDATE transactions
                SET sheet_synced = 1, sheet_sync_error = ''
                WHERE id = ?
                """,
                (tx_id,),
            )

    def mark_sync_error(self, tx_id: int, error: str) -> None:
        with self._conn:
            self._conn.execute(
                """
                UPDATE transactions
                SET sheet_synced = 0, sheet_sync_error = ?
                WHERE id = ?
                """,
                (error[:300], tx_id),
            )

    def get_unsynced(self, limit: int = 50) -> list[Transaction]:
        rows = self._conn.execute(
            """
            SELECT * FROM transactions
            WHERE deleted_at IS NULL AND sheet_synced = 0
            ORDER BY id ASC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [self._row_to_tx(row) for row in rows]

    def count_unsynced(self) -> int:
        row = self._conn.execute(
            """
            SELECT COUNT(*) AS cnt FROM transactions
            WHERE deleted_at IS NULL AND sheet_synced = 0
            """
        ).fetchone()
        return int(row["cnt"]) if row else 0

    def delete_transaction(self, tx_id: int, deleted_at: str) -> bool:
        with self._conn:
            cursor = self._conn.execute(
                """
                UPDATE transactions
                SET deleted_at = ?
                WHERE id = ? AND deleted_at IS NULL
                """,
                (deleted_at, tx_id),
            )
            return cursor.rowcount > 0

    def get_transactions_in_range(
        self, start_date: str, end_date: str
    ) -> list[Transaction]:
        rows = self._conn.execute(
            """
            SELECT * FROM transactions
            WHERE deleted_at IS NULL
              AND tx_date >= ?
              AND tx_date <= ?
            ORDER BY tx_date ASC, created_at ASC, id ASC
            """,
            (start_date, end_date),
        ).fetchall()
        return [self._row_to_tx(row) for row in rows]

    def get_summary(self, start_date: str, end_date: str) -> PeriodSummary:
        rows = self._conn.execute(
            """
            SELECT tx_type, category, COUNT(*) AS cnt, COALESCE(SUM(amount), 0) AS total
            FROM transactions
            WHERE deleted_at IS NULL
              AND tx_date >= ?
              AND tx_date <= ?
            GROUP BY tx_type, category
            """,
            (start_date, end_date),
        ).fetchall()

        total_expense = 0
        total_income = 0
        expense_count = 0
        income_count = 0
        has_profit_entry = False
        expense_cats: list[tuple[str, int]] = []
        income_cats: list[tuple[str, int]] = []

        for row in rows:
            tx_type = str(row["tx_type"])
            category = str(row["category"])
            cnt = int(row["cnt"])
            total = int(row["total"])

            if tx_type == TX_EXPENSE:
                total_expense += total
                expense_count += cnt
                expense_cats.append((category, total))
            elif tx_type == TX_INCOME:
                total_income += total
                income_count += cnt
                income_cats.append((category, total))
                if category == "profit":
                    has_profit_entry = True

        expense_cats.sort(key=lambda item: item[1], reverse=True)
        income_cats.sort(key=lambda item: item[1], reverse=True)

        return PeriodSummary(
            start_date=start_date,
            end_date=end_date,
            total_expense=total_expense,
            total_income=total_income,
            expense_count=expense_count,
            income_count=income_count,
            has_profit_entry=has_profit_entry,
            expense_by_category=tuple(expense_cats),
            income_by_category=tuple(income_cats),
        )

    def get_missing_profit_dates(self, start_date: str, end_date: str) -> list[str]:
        rows = self._conn.execute(
            """
            SELECT DISTINCT tx_date FROM transactions
            WHERE deleted_at IS NULL
              AND tx_type = ?
              AND category = 'profit'
              AND tx_date >= ?
              AND tx_date <= ?
            """,
            (TX_INCOME, start_date, end_date),
        ).fetchall()
        present = {str(row["tx_date"]) for row in rows}

        cur = date.fromisoformat(start_date)
        end = date.fromisoformat(end_date)
        missing: list[str] = []
        while cur <= end:
            iso = cur.isoformat()
            if iso not in present:
                missing.append(iso)
            cur += timedelta(days=1)
        return missing
