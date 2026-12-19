from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    """SQLite ledger for HTTP 402 invoices, payment events, and treasury reloads.

    Privacy invariant: raw user prompts and AI response bodies are NEVER persisted
    in this database. When a caller enables `no_hash`, not even the SHA-256 hash
    is recorded (`prompt_sha256 = 'omitted'`).
    """

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS invoices (
                    invoice_id TEXT PRIMARY KEY,
                    tier_id TEXT NOT NULL,
                    tier_title TEXT NOT NULL,
                    status TEXT NOT NULL,
                    network TEXT NOT NULL,
                    address TEXT NOT NULL,
                    diversifier_index INTEGER,
                    memo_tag TEXT NOT NULL UNIQUE,
                    zip321_uri TEXT NOT NULL,
                    price_usd REAL NOT NULL,
                    price_kzt REAL NOT NULL,
                    price_zec REAL NOT NULL,
                    paid_amount_zec REAL DEFAULT 0.0,
                    zec_usd_rate REAL NOT NULL,
                    usd_kzt_rate REAL NOT NULL,
                    prompt_sha256 TEXT NOT NULL,
                    prompt_chars INTEGER NOT NULL,
                    payment_mode TEXT,
                    txid TEXT,
                    confirmations INTEGER DEFAULT 0,
                    overpay_order_id TEXT,
                    inference_mode TEXT,
                    inference_cost_usd REAL DEFAULT 0.0,
                    overpay_balance_cents INTEGER,
                    allowance_left_cents INTEGER,
                    net_margin_usd REAL DEFAULT 0.0,
                    created_at TEXT NOT NULL,
                    expires_at TEXT,
                    seen_at TEXT,
                    paid_at TEXT,
                    completed_at TEXT
                );

                CREATE TABLE IF NOT EXISTS treasury_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_type TEXT NOT NULL,
                    amount_usd REAL NOT NULL,
                    amount_zec REAL,
                    reference TEXT,
                    note TEXT,
                    created_at TEXT NOT NULL
                );
                """
            )
            # Safe additive migrations for existing weekend DB files
            existing = {r["name"] for r in conn.execute("PRAGMA table_info(invoices)").fetchall()}
            for col, col_def in [
                ("paid_amount_zec", "REAL DEFAULT 0.0"),
                ("expires_at", "TEXT"),
                ("seen_at", "TEXT"),
            ]:
                if col not in existing:
                    conn.execute(f"ALTER TABLE invoices ADD COLUMN {col} {col_def}")

    def create_invoice(self, row: dict[str, Any]) -> dict[str, Any]:
        cols = list(row.keys())
        placeholders = ", ".join("?" for _ in cols)
        sql = f"INSERT INTO invoices ({', '.join(cols)}) VALUES ({placeholders})"
        with self._connect() as conn:
            conn.execute(sql, [row[c] for c in cols])
        return self.get_invoice(row["invoice_id"]) or row

    def get_invoice(self, invoice_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM invoices WHERE invoice_id = ?", (invoice_id,)
            ).fetchone()
            return dict(row) if row else None

    def mark_seen(self, invoice_id: str, *, txid: str, amount_zec: float) -> dict[str, Any]:
        now = utc_now_iso()
        with self._connect() as conn:
            inv = conn.execute(
                "SELECT * FROM invoices WHERE invoice_id = ?", (invoice_id,)
            ).fetchone()
            if inv is None:
                raise KeyError(f"Invoice not found: {invoice_id}")
            if inv["status"] in ("paid", "completed"):
                return dict(inv)
            conn.execute(
                """
                UPDATE invoices
                SET status = 'seen', txid = ?, paid_amount_zec = ?, confirmations = 0, seen_at = ?
                WHERE invoice_id = ?
                """,
                (txid, amount_zec, now, invoice_id),
            )
        return self.get_invoice(invoice_id)  # type: ignore[return-value]

    def mark_expired(self, invoice_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            conn.execute(
                "UPDATE invoices SET status = 'expired' WHERE invoice_id = ? AND status = 'pending'",
                (invoice_id,),
            )
        return self.get_invoice(invoice_id)  # type: ignore[return-value]

    def mark_paid(
        self,
        invoice_id: str,
        *,
        payment_mode: str,
        txid: str,
        confirmations: int = 1,
        paid_amount_zec: float | None = None,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self._connect() as conn:
            inv = conn.execute(
                "SELECT * FROM invoices WHERE invoice_id = ?", (invoice_id,)
            ).fetchone()
            if inv is None:
                raise KeyError(f"Invoice not found: {invoice_id}")
            if inv["status"] in ("paid", "completed"):
                return dict(inv)

            dup = conn.execute(
                "SELECT invoice_id FROM invoices WHERE txid = ? AND invoice_id != ?",
                (txid, invoice_id),
            ).fetchone()
            if dup is not None:
                raise ValueError(f"Transaction ID already linked to invoice {dup['invoice_id']}.")

            amount = paid_amount_zec if paid_amount_zec is not None else float(inv["price_zec"])
            conn.execute(
                """
                UPDATE invoices
                SET status = 'paid',
                    payment_mode = ?,
                    txid = ?,
                    confirmations = ?,
                    paid_amount_zec = ?,
                    paid_at = ?
                WHERE invoice_id = ?
                """,
                (payment_mode, txid, confirmations, amount, now, invoice_id),
            )
            conn.execute(
                """
                INSERT INTO treasury_events (event_type, amount_usd, amount_zec, reference, note, created_at)
                VALUES ('revenue', ?, ?, ?, ?, ?)
                """,
                (inv["price_usd"], amount, txid, f"{payment_mode} payment for {invoice_id}", now),
            )
        return self.get_invoice(invoice_id)  # type: ignore[return-value]

    def mark_completed(
        self,
        invoice_id: str,
        *,
        overpay_order_id: str,
        inference_mode: str,
        inference_cost_usd: float,
        overpay_balance_cents: int | None = None,
        allowance_left_cents: int | None = None,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self._connect() as conn:
            inv = conn.execute(
                "SELECT * FROM invoices WHERE invoice_id = ?", (invoice_id,)
            ).fetchone()
            if inv is None:
                raise KeyError(f"Invoice not found: {invoice_id}")

            net_margin = round(float(inv["price_usd"]) - float(inference_cost_usd), 4)
            conn.execute(
                """
                UPDATE invoices
                SET status = 'completed',
                    overpay_order_id = ?,
                    inference_mode = ?,
                    inference_cost_usd = ?,
                    overpay_balance_cents = ?,
                    allowance_left_cents = ?,
                    net_margin_usd = ?,
                    completed_at = ?
                WHERE invoice_id = ?
                """,
                (
                    overpay_order_id,
                    inference_mode,
                    round(inference_cost_usd, 4),
                    overpay_balance_cents,
                    allowance_left_cents,
                    net_margin,
                    now,
                    invoice_id,
                ),
            )
            conn.execute(
                """
                INSERT INTO treasury_events (event_type, amount_usd, amount_zec, reference, note, created_at)
                VALUES ('inference_cost', ?, NULL, ?, ?, ?)
                """,
                (-abs(round(inference_cost_usd, 4)), overpay_order_id, f"{inference_mode} cost for {invoice_id}", now),
            )
        return self.get_invoice(invoice_id)  # type: ignore[return-value]

    def record_reload_event(
        self, *, amount_zec: float, amount_usd: float, txid: str, note: str
    ) -> None:
        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO treasury_events (event_type, amount_usd, amount_zec, reference, note, created_at)
                VALUES ('auto_reload', ?, ?, ?, ?, ?)
                """,
                (round(amount_usd, 4), round(amount_zec, 8), txid, note, now),
            )

    def get_daily_reload_stats(self) -> dict[str, Any]:
        today_prefix = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) AS count, COALESCE(SUM(amount_zec), 0.0) AS total_zec
                FROM treasury_events
                WHERE event_type = 'auto_reload' AND created_at LIKE ?
                """,
                (f"{today_prefix}%",),
            ).fetchone()
            recent = conn.execute(
                """
                SELECT amount_zec, amount_usd, reference, note, created_at
                FROM treasury_events
                WHERE event_type = 'auto_reload'
                ORDER BY created_at DESC
                LIMIT 10
                """
            ).fetchall()
        return {
            "count_today": int(row["count"] or 0),
            "total_zec_today": round(float(row["total_zec"] or 0.0), 8),
            "recent_reloads": [dict(r) for r in recent],
        }

    def get_session_spend_usd(self) -> float:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(inference_cost_usd), 0.0) AS spent FROM invoices"
            ).fetchone()
            return round(float(row["spent"]), 4)

    def get_summary(self) -> dict[str, Any]:
        with self._connect() as conn:
            totals = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_invoices,
                    SUM(CASE WHEN status IN ('paid', 'completed') THEN 1 ELSE 0 END) AS paid_invoices,
                    SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END) AS completed_jobs,
                    COALESCE(SUM(CASE WHEN status IN ('paid', 'completed') THEN price_usd ELSE 0 END), 0.0) AS revenue_usd,
                    COALESCE(SUM(CASE WHEN status IN ('paid', 'completed') THEN price_zec ELSE 0 END), 0.0) AS revenue_zec,
                    COALESCE(SUM(CASE WHEN status IN ('paid', 'completed') THEN price_kzt ELSE 0 END), 0.0) AS revenue_kzt,
                    COALESCE(SUM(inference_cost_usd), 0.0) AS inference_cost_usd,
                    COALESCE(SUM(net_margin_usd), 0.0) AS net_margin_usd
                FROM invoices
                """
            ).fetchone()
            recent = conn.execute(
                """
                SELECT invoice_id, tier_title, status, payment_mode, inference_mode,
                       price_usd, price_kzt, price_zec, paid_amount_zec, inference_cost_usd,
                       net_margin_usd, overpay_order_id, txid, created_at, expires_at, completed_at
                FROM invoices
                ORDER BY created_at DESC
                LIMIT 15
                """
            ).fetchall()

        revenue = round(float(totals["revenue_usd"] or 0.0), 4)
        cost = round(float(totals["inference_cost_usd"] or 0.0), 4)
        margin = round(float(totals["net_margin_usd"] or 0.0), 4)
        completed = int(totals["completed_jobs"] or 0)
        avg_cost = round(cost / completed, 4) if completed > 0 else 0.015
        self_funding_ratio = round(revenue / cost, 2) if cost > 0 else (None if revenue == 0 else 999.0)
        reloads = self.get_daily_reload_stats()

        return {
            "total_invoices": int(totals["total_invoices"] or 0),
            "paid_invoices": int(totals["paid_invoices"] or 0),
            "completed_jobs": completed,
            "avg_cost_usd": avg_cost,
            "revenue_usd": revenue,
            "revenue_zec": round(float(totals["revenue_zec"] or 0.0), 6),
            "revenue_kzt": round(float(totals["revenue_kzt"] or 0.0), 2),
            "inference_cost_usd": cost,
            "net_margin_usd": margin,
            "self_funding_ratio": self_funding_ratio,
            "recent_jobs": [dict(r) for r in recent],
            "reloads": reloads,
        }
