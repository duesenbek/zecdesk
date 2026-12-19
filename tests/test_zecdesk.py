from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.zip321 import (
    build_zip321_uri,
    decode_memo_b64url,
    encode_memo_b64url,
    parse_zip321_uri,
)


def _make_client(tmp_path: Path, *, spend_cap: float = 2.50) -> tuple[TestClient, Path]:
    db_path = tmp_path / "test_zecdesk.db"
    cfg = Settings(
        db_path=db_path,
        overpay_token="",  # Force offline demo preview mode in automated tests
        zcash_rpc_url="",
        session_spend_cap_usd=spend_cap,
    )
    app = create_app(cfg)
    return TestClient(app), db_path


def test_zip321_roundtrip_and_memo_limit() -> None:
    uri = build_zip321_uri(
        address="utest1exampleaddress",
        amount_zec=0.005952,
        memo_text="zecdesk:zd_abc123",
        label="ZecDesk AI",
        message="Code Audit",
    )
    assert uri.startswith("zcash:utest1exampleaddress?")
    parsed = parse_zip321_uri(uri)
    assert parsed["address"] == "utest1exampleaddress"
    assert parsed["amount"] == "0.005952"
    assert parsed["memo"] == "zecdesk:zd_abc123"
    assert parsed["label"] == "ZecDesk AI"

    # Exactly 512 bytes succeeds
    max_memo = "a" * 512
    assert decode_memo_b64url(encode_memo_b64url(max_memo)) == max_memo

    # 513 bytes fails
    with pytest.raises(ValueError):
        encode_memo_b64url("a" * 513)


def test_end_to_end_invoice_privacy_and_treasury(tmp_path: Path) -> None:
    client, db_path = _make_client(tmp_path)
    secret_prompt = "CONFIDENTIAL_NDA_CLAUSE_999111_DO_NOT_PERSIST"

    # Config loads cleanly
    cfg = client.get("/api/config").json()
    assert cfg["overpay_live"] is False
    assert len(cfg["tiers"]) == 4

    # 1. Create invoice
    create_resp = client.post(
        "/api/invoices",
        json={"tier_id": "contract_audit", "prompt": secret_prompt},
    )
    assert create_resp.status_code == 200
    inv = create_resp.json()
    inv_id = inv["invoice_id"]
    assert inv["status"] == "pending"
    assert inv["zip321_uri"].startswith("zcash:")
    assert "<svg" in inv["qr_svg"]

    # 2. Cannot run inference before payment
    unpaid_run = client.post(f"/api/invoices/{inv_id}/run")
    assert unpaid_run.status_code == 402

    # 3. Confirm payment via simulation
    pay_resp = client.post(f"/api/invoices/{inv_id}/confirm-demo")
    assert pay_resp.status_code == 200
    assert pay_resp.json()["status"] == "paid"
    used_txid = pay_resp.json()["txid"]

    # 4. Duplicate txid rejected across a second invoice
    inv2 = client.post(
        "/api/invoices",
        json={"tier_id": "translate_kz_ru_en", "prompt": "Hello private Zcash world"},
    ).json()
    dup_resp = client.post(
        f"/api/invoices/{inv2['invoice_id']}/confirm-manual",
        json={"txid": used_txid},
    )
    assert dup_resp.status_code == 409

    # 5. Run inference once paid
    run_resp = client.post(f"/api/invoices/{inv_id}/run")
    assert run_resp.status_code == 200
    out = run_resp.json()
    assert out["inference_mode"] == "demo_preview"
    assert out["prompt_purged_from_memory"] is True
    assert out["invoice"]["status"] == "completed"
    assert out["invoice"]["net_margin_usd"] > 0

    # 6. Running again fails (already completed + prompt purged)
    replay_run = client.post(f"/api/invoices/{inv_id}/run")
    assert replay_run.status_code == 409

    # 7. Privacy invariant: raw prompt text is NEVER stored in SQLite
    raw_db_bytes = db_path.read_bytes()
    assert secret_prompt.encode("utf-8") not in raw_db_bytes

    # 8. Treasury P&L reflects revenue, cost, margin
    treasury = client.get("/api/treasury").json()
    assert treasury["completed_jobs"] == 1
    assert treasury["revenue_usd"] == 0.25
    assert treasury["inference_cost_usd"] == 0.02
    assert treasury["net_margin_usd"] == 0.23
    assert treasury["self_funding_ratio"] == 12.5


def test_spend_cap_enforced(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path, spend_cap=0.01)
    inv = client.post(
        "/api/invoices",
        json={"tier_id": "code_review", "prompt": "print('hello world')"},
    ).json()
    client.post(f"/api/invoices/{inv['invoice_id']}/confirm-demo")
    blocked = client.post(f"/api/invoices/{inv['invoice_id']}/run")
    assert blocked.status_code == 429
