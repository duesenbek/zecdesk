from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    """SQLite ledger for invoices, payments, and self-funding P&L.

    Privacy invariant: raw user prompts and AI response bodies are NEVER persisted
    in this database. Only cryptographic hashes (SHA-256) and billing metadata are stored.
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

    def create_invoice(self, row: dict[str, Any]) -> dict[str, Any]:
        cols = list(row.keys())
        placeholders = ", ".join("?" for _ in cols)
        sql = f"INSERT INTO invoices ({', '.join(cols)}) VALUES ({placeholders})"
        with self._connect() as conn:
            conn.execute(sql, [row[c] for c in cols])
        return self.get_invoice(row["invoice_id"]) or row

    def get_invoice(self, invoice_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            cur = conn.execute("SELECT * FROM invoices WHERE invoice_id = ?", (invoice_id,))
            row = cur.fetchone()
            return dict(row) if row else None

    def mark_paid(
        self,
        invoice_id: str,
        *,
        payment_mode: str,
        txid: str,
        confirmations: int = 1,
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

            # Prevent reusing the same txid across different invoices
            dup = conn.execute(
                "SELECT invoice_id FROM invoices WHERE txid = ? AND invoice_id != ?",
                (txid, invoice_id),
            ).fetchone()
            if dup is not None:
                raise ValueError(f"Transaction ID already linked to invoice {dup['invoice_id']}.")

            conn.execute(
                """
                UPDATE invoices
                SET status = 'paid',
                    payment_mode = ?,
                    txid = ?,
                    confirmations = ?,
                    paid_at = ?
                WHERE invoice_id = ?
                """,
                (payment_mode, txid, confirmations, now, invoice_id),
            )
            conn.execute(
                """
                INSERT INTO treasury_events (event_type, amount_usd, amount_zec, reference, note, created_at)
                VALUES ('revenue', ?, ?, ?, ?, ?)
                """,
                (
                    inv["price_usd"],
                    inv["price_zec"],
                    txid,
                    f"{payment_mode} payment for {invoice_id}",
                    now,
                ),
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
                (
                    -abs(round(inference_cost_usd, 4)),
                    overpay_order_id,
                    f"{inference_mode} cost for {invoice_id}",
                    now,
                ),
            )
        return self.get_invoice(invoice_id)  # type: ignore[return-value]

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
                       price_usd, price_kzt, price_zec, inference_cost_usd,
                       net_margin_usd, overpay_order_id, txid, created_at, completed_at
                FROM invoices
                ORDER BY created_at DESC
                LIMIT 15
                """
            ).fetchall()

        revenue = round(float(totals["revenue_usd"] or 0.0), 4)
        cost = round(float(totals["inference_cost_usd"] or 0.0), 4)
        margin = round(float(totals["net_margin_usd"] or 0.0), 4)
        self_funding_ratio = round(revenue / cost, 2) if cost > 0 else (None if revenue == 0 else 999.0)
        return {
            "total_invoices": int(totals["total_invoices"] or 0),
            "paid_invoices": int(totals["paid_invoices"] or 0),
            "completed_jobs": int(totals["completed_jobs"] or 0),
            "revenue_usd": revenue,
            "revenue_zec": round(float(totals["revenue_zec"] or 0.0), 6),
            "revenue_kzt": round(float(totals["revenue_kzt"] or 0.0), 2),
            "inference_cost_usd": cost,
            "net_margin_usd": margin,
            "self_funding_ratio": self_funding_ratio,
            "recent_jobs": [dict(r) for r in recent],
        }
