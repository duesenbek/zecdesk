from __future__ import annotations

import hashlib
import uuid
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.config import BASE_DIR, SERVICE_TIERS, Settings, settings as default_settings
from app.db import Database, utc_now_iso
from app.overpay_client import OverpayService
from app.rates import RateProvider
from app.zip321 import build_zip321_uri, make_qr_svg


class CreateInvoiceRequest(BaseModel):
    tier_id: str
    prompt: str = Field(min_length=5, max_length=12000)


class ManualConfirmRequest(BaseModel):
    txid: str = Field(min_length=8, max_length=128)


class ReloadQuoteRequest(BaseModel):
    amount_cents: int = Field(ge=100, le=50000)


def create_app(app_settings: Settings | None = None) -> FastAPI:
    cfg = app_settings or default_settings
    db = Database(cfg.db_path)
    overpay_svc = OverpayService(cfg)
    zecd = ZecdClient(cfg.zcash_rpc_url, cfg.zcash_required_confirmations)
    rates = RateProvider(cfg.default_zec_usd_rate, cfg.default_usd_kzt_rate)

    # Ephemeral RAM-only prompt vault: prompts are purged right after inference completes
    # and are never written to SQLite or disk.
    ephemeral_prompts: dict[str, str] = {}

    app = FastAPI(
        title="ZecDesk",
        description="Self-funding private AI micro-service paid in shielded Zcash via Overpay Inference API.",
        version="1.0.0",
    )

    static_dir: Path = BASE_DIR / "static"
    if static_dir.exists():
        app.mount("/static", StaticFiles(directory=static_dir), name="static")

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(static_dir / "index.html")

    @app.get("/api/config")
    def get_config() -> dict[str, Any]:
        quote = rates.get_rates()
        tiers = []
        for t in SERVICE_TIERS.values():
            price_zec = float(
                (Decimal(str(t.price_usd)) / Decimal(str(quote.zec_usd))).quantize(
                    Decimal("0.000001"), rounding=ROUND_HALF_UP
                )
            )
            price_kzt = round(t.price_usd * quote.usd_kzt, 0)
            tiers.append(
                {
                    "id": t.id,
                    "title": t.title,
                    "short_label": t.short_label,
                    "description": t.description,
                    "price_usd": t.price_usd,
                    "price_kzt": price_kzt,
                    "price_zec": price_zec,
                    "estimated_cost_usd": t.estimated_cost_usd,
                }
            )
        return {
            "app_name": "ZecDesk",
            "network": cfg.zcash_network,
            "overpay_live": overpay_svc.is_live,
            "zecd_live": zecd.configured,
            "session_spend_cap_usd": cfg.session_spend_cap_usd,
            "auto_reload_threshold_cents": cfg.auto_reload_threshold_cents,
            "rates": {
                "zec_usd": quote.zec_usd,
                "usd_kzt": quote.usd_kzt,
                "source": quote.source,
            },
            "tiers": tiers,
        }

    @app.post("/api/invoices")
    def create_invoice(req: CreateInvoiceRequest) -> dict[str, Any]:
        tier = SERVICE_TIERS.get(req.tier_id)
        if tier is None:
            raise HTTPException(status_code=400, detail=f"Unknown service tier: {req.tier_id}")

        quote = rates.get_rates()
        price_zec = Decimal(str(tier.price_usd)) / Decimal(str(quote.zec_usd))
        price_zec = price_zec.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
        price_kzt = round(tier.price_usd * quote.usd_kzt, 2)

        invoice_id = f"zd_{uuid.uuid4().hex[:10]}"
        memo_tag = f"zecdesk:{invoice_id}"

        address = cfg.zcash_merchant_address
        diversifier_index: int | None = None
        if zecd.configured:
            try:
                address, diversifier_index = zecd.new_invoice_address(0)
            except Exception as exc:
                raise HTTPException(status_code=502, detail=f"zecd address generation failed: {exc}")

        uri = build_zip321_uri(
            address=address,
            amount_zec=price_zec,
            memo_text=memo_tag,
            label="ZecDesk AI",
            message=tier.short_label,
        )
        qr_svg = make_qr_svg(uri)

        prompt_clean = req.prompt.strip()
        prompt_hash = hashlib.sha256(prompt_clean.encode("utf-8")).hexdigest()
        ephemeral_prompts[invoice_id] = prompt_clean

        row = db.create_invoice(
            {
                "invoice_id": invoice_id,
                "tier_id": tier.id,
                "tier_title": tier.title,
                "status": "pending",
                "network": cfg.zcash_network,
                "address": address,
                "diversifier_index": diversifier_index,
                "memo_tag": memo_tag,
                "zip321_uri": uri,
                "price_usd": tier.price_usd,
                "price_kzt": price_kzt,
                "price_zec": float(price_zec),
                "zec_usd_rate": quote.zec_usd,
                "usd_kzt_rate": quote.usd_kzt,
                "prompt_sha256": prompt_hash,
                "prompt_chars": len(prompt_clean),
                "created_at": utc_now_iso(),
            }
        )
        return {**row, "qr_svg": qr_svg, "ephemeral_prompt_cached": True}

    @app.get("/api/invoices/{invoice_id}")
    def get_invoice(invoice_id: str) -> dict[str, Any]:
        inv = db.get_invoice(invoice_id)
        if inv is None:
            raise HTTPException(status_code=404, detail="Invoice not found.")

        if inv["status"] == "pending" and zecd.configured and inv["diversifier_index"] is not None:
            try:
                match = zecd.poll_matching_payment(int(inv["diversifier_index"]))
                if match:
                    inv = db.mark_paid(
                        invoice_id,
                        payment_mode="zecd_live",
                        txid=match["txid"],
                        confirmations=match["confirmations"],
                    )
            except Exception:
                pass

        return {**inv, "qr_svg": make_qr_svg(inv["zip321_uri"])}

    @app.post("/api/invoices/{invoice_id}/confirm-demo")
    def confirm_demo_payment(invoice_id: str) -> dict[str, Any]:
        inv = db.get_invoice(invoice_id)
        if inv is None:
            raise HTTPException(status_code=404, detail="Invoice not found.")
        fake_txid = f"sim_{uuid.uuid4().hex[:16]}"
        updated = db.mark_paid(
            invoice_id,
            payment_mode="simulation",
            txid=fake_txid,
            confirmations=1,
        )
        return updated

    @app.post("/api/invoices/{invoice_id}/confirm-manual")
    def confirm_manual_payment(invoice_id: str, req: ManualConfirmRequest) -> dict[str, Any]:
        inv = db.get_invoice(invoice_id)
        if inv is None:
            raise HTTPException(status_code=404, detail="Invoice not found.")
        try:
            updated = db.mark_paid(
                invoice_id,
                payment_mode="manual_testnet",
                txid=req.txid.strip(),
                confirmations=1,
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        return updated

    @app.post("/api/invoices/{invoice_id}/run")
    def run_invoice_job(invoice_id: str) -> dict[str, Any]:
        inv = db.get_invoice(invoice_id)
        if inv is None:
            raise HTTPException(status_code=404, detail="Invoice not found.")
        if inv["status"] not in ("paid", "completed"):
            raise HTTPException(status_code=402, detail="Invoice must be paid before running inference.")
        if inv["status"] == "completed":
            raise HTTPException(
                status_code=409,
                detail="This invoice was already fulfilled and its prompt has been purged from memory.",
            )

        tier = SERVICE_TIERS.get(inv["tier_id"])
        if tier is None:
            raise HTTPException(status_code=500, detail="Service tier configuration missing.")

        spent = db.get_session_spend_usd()
        if spent + tier.estimated_cost_usd > cfg.session_spend_cap_usd:
            raise HTTPException(
                status_code=429,
                detail=(
                    f"Session spend cap reached (${spent:.2f} / ${cfg.session_spend_cap_usd:.2f}). "
                    "Raise SESSION_SPEND_CAP_USD or reload credits."
                ),
            )

        user_prompt = ephemeral_prompts.pop(invoice_id, None)
        if not user_prompt:
            raise HTTPException(
                status_code=410,
                detail="Ephemeral prompt is no longer in memory. Please create a new invoice.",
            )

        full_prompt = f"{tier.system_prompt}\n\n---\n\n{user_prompt}"
        try:
            result = overpay_svc.run_inference(
                full_prompt=full_prompt,
                tier_id=tier.id,
                estimated_cost_usd=tier.estimated_cost_usd,
            )
        except Exception as exc:
            # Put prompt back in memory so user can retry without losing a paid job
            ephemeral_prompts[invoice_id] = user_prompt
            raise HTTPException(status_code=502, detail=f"Overpay inference error: {exc}")

        updated = db.mark_completed(
            invoice_id,
            overpay_order_id=result.order_id,
            inference_mode=result.mode,
            inference_cost_usd=result.cost_usd,
            overpay_balance_cents=result.balance_cents,
            allowance_left_cents=result.allowance_left_cents,
        )
        return {
            "invoice": updated,
            "result_markdown": result.content,
            "inference_mode": result.mode,
            "prompt_purged_from_memory": True,
        }

    @app.get("/api/treasury")
    def get_treasury() -> dict[str, Any]:
        summary = db.get_summary()
        credits = overpay_svc.get_credit_status()
        spent = summary["inference_cost_usd"]
        return {
            **summary,
            "session_spend_cap_usd": cfg.session_spend_cap_usd,
            "session_cap_remaining_usd": round(max(0.0, cfg.session_spend_cap_usd - spent), 4),
            "overpay_credits": credits,
            "zecd_live": zecd.configured,
        }

    @app.post("/api/treasury/quote-reload")
    def quote_reload(req: ReloadQuoteRequest) -> dict[str, Any]:
        try:
            return overpay_svc.request_reload_quote(req.amount_cents)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc))

    return app


from app.zecd_client import ZecdClient  # noqa: E402

app = create_app()
