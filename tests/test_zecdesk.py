from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import Database
from app.main import create_app
from app.rates import RateProvider
from app.treasury import TreasuryManager
from app.zip321 import (
    build_zip321_uri,
    decode_memo_b64url,
    encode_memo_b64url,
    parse_zip321_uri,
)
from clients.zecdesk_client import ZecDeskClient


def _make_client(
    tmp_path: Path, *, spend_cap: float = 2.50, ttl_seconds: int = 900, demo_mode: bool = True
) -> tuple[TestClient, Path]:
    db_path = tmp_path / "test_zecdesk.db"
    cfg = Settings(
        db_path=db_path,
        overpay_token="",
        zcash_rpc_url="",
        session_spend_cap_usd=spend_cap,
        invoice_ttl_seconds=ttl_seconds,
        demo_mode=demo_mode,
    )
    return TestClient(create_app(cfg)), db_path


def test_zip321_roundtrip_and_memo_limit() -> None:
    uri = build_zip321_uri(
        address="utest1exampleaddress",
        amount_zec=0.005952,
        memo_text="zecdesk:zd_abc123",
        label="ZecDesk 402",
        message="Document Review",
    )
    assert uri.startswith("zcash:utest1exampleaddress?")
    parsed = parse_zip321_uri(uri)
    assert parsed["address"] == "utest1exampleaddress"
    assert parsed["amount"] == "0.005952"
    assert parsed["memo"] == "zecdesk:zd_abc123"
    assert decode_memo_b64url(encode_memo_b64url("a" * 512)) == "a" * 512
    with pytest.raises(ValueError):
        encode_memo_b64url("a" * 513)


def test_end_to_end_invoice_privacy_and_treasury(tmp_path: Path) -> None:
    client, db_path = _make_client(tmp_path)
    secret_prompt = "CONFIDENTIAL_NDA_CLAUSE_999111_DO_NOT_PERSIST"

    inv = client.post(
        "/api/invoices",
        json={"tier_id": "contract_audit", "prompt": secret_prompt},
    ).json()
    inv_id = inv["invoice_id"]
    assert inv["status"] == "pending"
    assert "<svg" in inv["qr_svg"]

    # Blocked before payment
    assert client.post(f"/api/invoices/{inv_id}/run").status_code == 402

    # Pay via simulation
    pay = client.post(f"/api/invoices/{inv_id}/confirm-demo").json()
    assert pay["status"] == "paid"

    # Duplicate txid blocked across second invoice
    inv2 = client.post(
        "/api/invoices",
        json={"tier_id": "translate_kz_ru_en", "prompt": "Hello Zcash"},
    ).json()
    assert (
        client.post(
            f"/api/invoices/{inv2['invoice_id']}/confirm-manual",
            json={"txid": pay["txid"]},
        ).status_code
        == 409
    )

    # Run once paid
    run = client.post(f"/api/invoices/{inv_id}/run")
    assert run.status_code == 200
    assert run.json()["prompt_purged_from_memory"] is True

    # Replay run blocked
    assert client.post(f"/api/invoices/{inv_id}/run").status_code == 409

    # Raw prompt never in SQLite
    assert secret_prompt.encode("utf-8") not in db_path.read_bytes()

    treasury = client.get("/api/treasury").json()
    assert treasury["completed_jobs"] == 1
    assert treasury["revenue_usd"] == 0.05
    assert treasury["self_funding_ratio"] is not None


def test_http_402_gateway_and_sdk_zero_hash(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)
    prompt = "Section 4: Vendor retains perpetual rights to all customer data."

    # Direct POST /v1/ask returns 402 + WWW-Authenticate
    r402 = client.post("/v1/ask", json={"tier_id": "contract_audit", "prompt": prompt, "no_hash": True})
    assert r402.status_code == 402
    assert "Zcash-ZIP321" in r402.headers.get("WWW-Authenticate", "")
    body = r402.json()
    assert body["prompt_sha256"] == "omitted"

    # Retrying with unpaid invoice stays 402
    r_still = client.post(
        "/v1/ask",
        json={"tier_id": "contract_audit", "prompt": prompt, "no_hash": True},
        headers={"X-Zcash-Invoice": body["invoice_id"]},
    )
    assert r_still.status_code == 402

    # SDK end-to-end handshake
    sdk = ZecDeskClient(base_url="http://testserver")
    res = sdk.ask(
        prompt,
        tier_id="contract_audit",
        no_hash=True,
        http_client=client,
        payer=lambda ch: client.post(f"/api/invoices/{ch['invoice_id']}/confirm-demo").json()["txid"],
    )
    assert res["invoice"]["status"] == "completed"
    assert res["invoice"]["prompt_sha256"] == "omitted"
    assert res["prompt_purged_from_memory"] is True


def test_invoice_expiration(tmp_path: Path) -> None:
    client, db_path = _make_client(tmp_path)
    inv = client.post(
        "/api/invoices",
        json={"tier_id": "contract_audit", "prompt": "Test expiry clause."},
    ).json()
    # Force expires_at into the past
    past = (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat(timespec="seconds")
    db = Database(db_path)
    with db._connect() as conn:
        conn.execute("UPDATE invoices SET expires_at = ? WHERE invoice_id = ?", (past, inv["invoice_id"]))

    r = client.post(f"/api/invoices/{inv['invoice_id']}/confirm-demo")
    assert r.status_code == 410


def test_spend_cap_enforced(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path, spend_cap=0.01)
    inv = client.post(
        "/api/invoices",
        json={"tier_id": "code_review", "prompt": "print('hello')"},
    ).json()
    client.post(f"/api/invoices/{inv['invoice_id']}/confirm-demo")
    assert client.post(f"/api/invoices/{inv['invoice_id']}/run").status_code == 429


def test_auto_reload_safety_guards(tmp_path: Path) -> None:
    db = Database(tmp_path / "reload.db")
    cfg = Settings(
        db_path=tmp_path / "reload.db",
        overpay_token="dummy",
        auto_reload_threshold_cents=200,
        reload_amount_zec=0.005,
        reload_max_zec_per_day=0.01,
        reload_max_count_per_day=1,
    )
    overpay_mock = MagicMock()
    overpay_mock.get_credit_status.return_value = {
        "live": True,
        "core_balance_cents": 150,
        "allowance_address": "u1allowanceexample",
    }
    zecd_mock = MagicMock()
    zecd_mock.configured = True
    zecd_mock.find_recent_send.return_value = None
    zecd_mock.get_balance.return_value = 0.05
    zecd_mock.send_to_address.return_value = "tx_reload_001"

    tm = TreasuryManager(cfg, db, overpay_mock, zecd_mock, RateProvider(680.0, 510.0))

    # First reload succeeds
    r1 = tm.maybe_auto_reload()
    assert r1["triggered"] is True
    assert r1["txid"] == "tx_reload_001"

    # Second reload same day is blocked by count cap
    r2 = tm.maybe_auto_reload()
    assert r2["triggered"] is False
    assert "count cap" in r2["reason"]

    # Duplicate-send guard blocks if recent send already exists
    cfg2 = Settings(
        db_path=tmp_path / "reload2.db",
        overpay_token="dummy",
        auto_reload_threshold_cents=200,
        reload_amount_zec=0.005,
        reload_max_count_per_day=5,
    )
    zecd_mock.find_recent_send.return_value = "tx_existing_999"
    tm2 = TreasuryManager(cfg2, Database(tmp_path / "reload2.db"), overpay_mock, zecd_mock, RateProvider(680.0, 510.0))
    r3 = tm2.maybe_auto_reload()
    assert r3["triggered"] is False
    assert "Duplicate guard" in r3["reason"]


def test_zero_leak_redactor_strips_secrets_and_pii(tmp_path: Path) -> None:
    from app.redactor import redact_text

    raw = (
        "Email ceo@acme.kz, call +7 701 555 1234. "
        "KEY=sk-proj1234567890abcdefghijklmnop password=\"superSecret99\" "
        "Card 4532 0151 1283 0366"
    )
    res = redact_text(raw)
    assert "ceo@acme.kz" not in res.text
    assert "+7 701 555 1234" not in res.text
    assert "sk-proj1234567890abcdefghijklmnop" not in res.text
    assert "superSecret99" not in res.text
    assert "4532 0151 1283 0366" not in res.text
    assert res.total >= 5

    client, _ = _make_client(tmp_path)
    prev = client.post("/api/redact-preview", json={"text": raw})
    assert prev.status_code == 200
    assert prev.json()["total"] >= 5

    inv = client.post("/api/invoices", json={"prompt": raw, "redact_secrets": True}).json()
    assert inv["redacted_total"] >= 5


def test_ram_only_file_extract_and_rejection(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)
    sample = b"def auth():\n    token = 'sk-proj1234567890abcdefghijklmnop'\n    return token\n"
    ok = client.post(
        "/api/extract-file",
        files={"file": ("app.py", sample, "text/plain")},
    )
    assert ok.status_code == 200
    data = ok.json()
    assert data["stored_on_disk"] is False
    assert data["meta"]["filename"] == "app.py"
    assert data["redacted_total"] >= 1

    bad = client.post(
        "/api/extract-file",
        files={"file": ("malware.exe", b"MZ...", "application/octet-stream")},
    )
    assert bad.status_code == 400

