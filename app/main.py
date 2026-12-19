from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.config import BASE_DIR, SERVICE_TIERS, Settings, settings as default_settings
from app.db import Database, utc_now_iso
from app.file_extract import extract_text_in_memory
from app.overpay_client import OverpayService
from app.rates import RateProvider
from app.redactor import redact_text
from app.treasury import TreasuryManager
from app.zecd_client import ZecdClient
from app.zip321 import build_zip321_uri, make_qr_svg


class CreateInvoiceRequest(BaseModel):
    tier_id: str = "ask"
    prompt: str = Field(min_length=5, max_length=12000)
    no_hash: bool = False
    redact_secrets: bool = True


class AskRequest(BaseModel):
    tier_id: str = "ask"
    prompt: str = Field(min_length=5, max_length=12000)
    no_hash: bool = False
    redact_secrets: bool = True


class RedactPreviewRequest(BaseModel):
    text: str = Field(max_length=12000)


class ManualConfirmRequest(BaseModel):
    txid: str = Field(min_length=8, max_length=128)


class ReloadQuoteRequest(BaseModel):
    amount_cents: int = Field(ge=100, le=50000)


class AutoReloadRequest(BaseModel):
    force: bool = False


def _is_expired(expires_at: str | None) -> bool:
    if not expires_at:
        return False
    try:
        dt = datetime.fromisoformat(expires_at)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) >= dt
    except Exception:
        return False


def create_app(app_settings: Settings | None = None) -> FastAPI:
    cfg = app_settings or default_settings
    db = Database(cfg.db_path)
    overpay_svc = OverpayService(cfg)
    zecd = ZecdClient(cfg.zcash_rpc_url, cfg.zcash_required_confirmations)
    rates = RateProvider(cfg.default_zec_usd_rate, cfg.default_usd_kzt_rate)
    treasury = TreasuryManager(cfg, db, overpay_svc, zecd, rates)

    # Ephemeral RAM-only prompt vault: prompts are deleted right after inference
    # completes and are never written to SQLite or disk.
    ephemeral_prompts: dict[str, str] = {}

    def _create_invoice_internal(
        tier_id: str, prompt: str, no_hash: bool = False, redact_secrets: bool = True
    ) -> dict[str, Any]:
        tier = SERVICE_TIERS.get(tier_id)
        if tier is None:
            raise HTTPException(status_code=400, detail=f"Unknown service tier: {tier_id}")

        quote = rates.get_rates()
        price_zec = (Decimal(str(tier.price_usd)) / Decimal(str(quote.zec_usd))).quantize(
            Decimal("0.000001"), rounding=ROUND_HALF_UP
        )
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
            label="ZecDesk 402",
            message=tier.short_label,
        )
        qr_svg = make_qr_svg(uri)

        prompt_raw = prompt.strip()
        redacted_counts: dict[str, int] = {}
        if redact_secrets:
            red = redact_text(prompt_raw)
            prompt_clean = red.text
            redacted_counts = red.counts
        else:
            prompt_clean = prompt_raw

        prompt_hash = (
            "omitted" if no_hash else hashlib.sha256(prompt_clean.encode("utf-8")).hexdigest()
        )
        ephemeral_prompts[invoice_id] = prompt_clean

        expires_at = (
            datetime.now(timezone.utc) + timedelta(seconds=cfg.invoice_ttl_seconds)
        ).isoformat(timespec="seconds")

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
                "paid_amount_zec": 0.0,
                "zec_usd_rate": quote.zec_usd,
                "usd_kzt_rate": quote.usd_kzt,
                "prompt_sha256": prompt_hash,
                "prompt_chars": len(prompt_clean),
                "created_at": utc_now_iso(),
                "expires_at": expires_at,
            }
        )
        return {
            **row,
            "qr_svg": qr_svg,
            "ephemeral_prompt_cached": True,
            "redacted_counts": redacted_counts,
            "redacted_total": sum(redacted_counts.values()),
        }

    def _sync_invoice_payment(inv: dict[str, Any]) -> dict[str, Any]:
        if inv["status"] in ("pending", "seen") and _is_expired(inv.get("expires_at")):
            if inv["status"] == "pending":
                return db.mark_expired(inv["invoice_id"])
        if inv["status"] in ("pending", "seen") and zecd.configured and inv["diversifier_index"] is not None:
            try:
                match = zecd.poll_matching_payment(
                    int(inv["diversifier_index"]), float(inv["price_zec"])
                )
                if match:
                    if match["state"] == "confirmed":
                        return db.mark_paid(
                            inv["invoice_id"],
                            payment_mode="zecd_live",
                            txid=match["txid"],
                            confirmations=match["confirmations"],
                            paid_amount_zec=match["amount_zec"],
                        )
                    if match["state"] == "seen":
                        return db.mark_seen(
                            inv["invoice_id"],
                            txid=match["txid"],
                            amount_zec=match["amount_zec"],
                        )
            except Exception:
                pass
        return inv

    def _execute_invoice(invoice_id: str) -> dict[str, Any]:
        inv = db.get_invoice(invoice_id)
        if inv is None:
            raise HTTPException(status_code=404, detail="Invoice not found.")
        inv = _sync_invoice_payment(inv)
        if inv["status"] == "expired":
            raise HTTPException(status_code=410, detail="Invoice expired. Create a new invoice.")
        if inv["status"] not in ("paid", "completed"):
            raise HTTPException(status_code=402, detail="Invoice must be paid before running inference.")
        if inv["status"] == "completed":
            raise HTTPException(
                status_code=409,
                detail="Invoice already fulfilled; prompt has been purged from memory.",
            )

        tier = SERVICE_TIERS.get(inv["tier_id"])
        if tier is None:
            raise HTTPException(status_code=500, detail="Service tier missing.")

        spent = db.get_session_spend_usd()
        if spent + tier.estimated_cost_usd > cfg.session_spend_cap_usd:
            raise HTTPException(
                status_code=429,
                detail=(
                    f"Session spend cap reached (${spent:.2f} / ${cfg.session_spend_cap_usd:.2f})."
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

    def _payment_required_response(inv: dict[str, Any]) -> JSONResponse:
        return JSONResponse(
            status_code=402,
            headers={
                "WWW-Authenticate": f'Zcash-ZIP321 realm="ZecDesk", invoice="{inv["invoice_id"]}", uri="{inv["zip321_uri"]}"',
                "X-Zcash-Invoice": inv["invoice_id"],
            },
            content={
                "error": "payment_required",
                "message": "Pay the shielded Zcash invoice, then retry with header X-Zcash-Invoice.",
                "invoice_id": inv["invoice_id"],
                "status": inv["status"],
                "network": inv["network"],
                "address": inv["address"],
                "amount_zec": inv["price_zec"],
                "amount_usd": inv["price_usd"],
                "amount_kzt": inv["price_kzt"],
                "memo_tag": inv["memo_tag"],
                "zip321_uri": inv["zip321_uri"],
                "expires_at": inv.get("expires_at"),
                "prompt_sha256": inv["prompt_sha256"],
            },
        )

    app = FastAPI(
        title="ZecDesk — Zcash HTTP 402 AI Gateway",
        description="Account-free AI paid per request in shielded Zcash (HTTP 402 + ZIP-321 + Overpay Inference API).",
        version="2.0.0",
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
            tiers.append(
                {
                    "id": t.id,
                    "title": t.title,
                    "short_label": t.short_label,
                    "description": t.description,
                    "price_usd": t.price_usd,
                    "price_kzt": round(t.price_usd * quote.usd_kzt, 0),
                    "price_zec": price_zec,
                    "estimated_cost_usd": t.estimated_cost_usd,
                }
            )
        return {
            "app_name": "ZecDesk",
            "version": "2.0.0",
            "network": cfg.zcash_network,
            "overpay_live": overpay_svc.is_live,
            "zecd_live": zecd.configured,
            "demo_mode": cfg.demo_mode,
            "invoice_ttl_seconds": cfg.invoice_ttl_seconds,
            "session_spend_cap_usd": cfg.session_spend_cap_usd,
            "auto_reload_threshold_cents": cfg.auto_reload_threshold_cents,
            "rates": {"zec_usd": quote.zec_usd, "usd_kzt": quote.usd_kzt, "source": quote.source},
            "tiers": tiers,
        }

    # --- Zero-Leak Redactor & RAM-Only File Extraction ---
    @app.post("/api/redact-preview")
    def redact_preview(req: RedactPreviewRequest) -> dict[str, Any]:
        res = redact_text(req.text)
        return {"counts": res.counts, "total": res.total, "redacted_text": res.text}

    @app.post("/api/extract-file")
    async def extract_file(file: UploadFile = File(...)) -> dict[str, Any]:
        raw = await file.read()
        try:
            text, meta = extract_text_in_memory(file.filename or "upload.txt", raw)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=422, detail=f"Could not parse file: {exc}")
        red = redact_text(text)
        return {
            "text": text,
            "meta": meta,
            "redacted_counts": red.counts,
            "redacted_total": red.total,
            "stored_on_disk": False,
        }

    # --- HTTP 402 Machine-to-Machine Gateway Endpoint ---
    @app.post("/v1/ask")
    def ask_402(
        req: AskRequest,
        x_zcash_invoice: str | None = Header(default=None, alias="X-Zcash-Invoice"),
    ) -> Any:
        """Standard HTTP 402 Payment Required flow for AI agents and scripts."""
        if not x_zcash_invoice:
            inv = _create_invoice_internal(
                req.tier_id, req.prompt, no_hash=req.no_hash, redact_secrets=req.redact_secrets
            )
            return _payment_required_response(inv)

        inv = db.get_invoice(x_zcash_invoice.strip())
        if inv is None:
            raise HTTPException(status_code=404, detail="Invoice not found.")
        inv = _sync_invoice_payment(inv)
        if inv["status"] == "expired":
            raise HTTPException(status_code=410, detail="Invoice expired. Request a new 402 challenge.")
        if inv["status"] in ("pending", "seen"):
            return _payment_required_response(inv)
        return _execute_invoice(inv["invoice_id"])

    # --- Browser UI Endpoints ---
    @app.post("/api/invoices")
    def create_invoice(req: CreateInvoiceRequest) -> dict[str, Any]:
        return _create_invoice_internal(
            req.tier_id, req.prompt, no_hash=req.no_hash, redact_secrets=req.redact_secrets
        )

    @app.get("/api/invoices/{invoice_id}")
    def get_invoice(invoice_id: str) -> dict[str, Any]:
        inv = db.get_invoice(invoice_id)
        if inv is None:
            raise HTTPException(status_code=404, detail="Invoice not found.")
        inv = _sync_invoice_payment(inv)
        return {**inv, "qr_svg": make_qr_svg(inv["zip321_uri"])}

    @app.post("/api/invoices/{invoice_id}/confirm-demo")
    def confirm_demo_payment(invoice_id: str) -> dict[str, Any]:
        if not cfg.demo_mode:
            raise HTTPException(status_code=403, detail="Simulation disabled (DEMO_MODE=0).")
        inv = db.get_invoice(invoice_id)
        if inv is None:
            raise HTTPException(status_code=404, detail="Invoice not found.")
        if _is_expired(inv.get("expires_at")):
            db.mark_expired(invoice_id)
            raise HTTPException(status_code=410, detail="Invoice expired.")
        fake_txid = f"sim_{uuid.uuid4().hex[:16]}"
        return db.mark_paid(
            invoice_id,
            payment_mode="simulation",
            txid=fake_txid,
            confirmations=1,
            paid_amount_zec=float(inv["price_zec"]),
        )

    @app.post("/api/invoices/{invoice_id}/confirm-manual")
    def confirm_manual_payment(invoice_id: str, req: ManualConfirmRequest) -> dict[str, Any]:
        inv = db.get_invoice(invoice_id)
        if inv is None:
            raise HTTPException(status_code=404, detail="Invoice not found.")
        if _is_expired(inv.get("expires_at")):
            db.mark_expired(invoice_id)
            raise HTTPException(status_code=410, detail="Invoice expired.")
        try:
            return db.mark_paid(
                invoice_id,
                payment_mode="manual_testnet",
                txid=req.txid.strip(),
                confirmations=1,
                paid_amount_zec=float(inv["price_zec"]),
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc))

    @app.post("/api/invoices/{invoice_id}/run")
    def run_invoice_job(invoice_id: str) -> dict[str, Any]:
        return _execute_invoice(invoice_id)

    # --- Treasury & Closed Auto-Reload ---
    @app.get("/api/treasury")
    def get_treasury() -> dict[str, Any]:
        summary = db.get_summary()
        credits = overpay_svc.get_credit_status()
        spent = summary["inference_cost_usd"]
        core_cents = credits.get("core_balance_cents")
        avg_cost = summary["avg_cost_usd"] or 0.015
        runway_jobs = int((core_cents / 100.0) / avg_cost) if (core_cents is not None and avg_cost > 0) else None
        return {
            **summary,
            "runway_jobs": runway_jobs,
            "session_spend_cap_usd": cfg.session_spend_cap_usd,
            "session_cap_remaining_usd": round(max(0.0, cfg.session_spend_cap_usd - spent), 4),
            "reload_policy": {
                "threshold_cents": cfg.auto_reload_threshold_cents,
                "reload_amount_zec": cfg.reload_amount_zec,
                "max_zec_per_day": cfg.reload_max_zec_per_day,
                "max_count_per_day": cfg.reload_max_count_per_day,
            },
            "overpay_credits": credits,
            "zecd_live": zecd.configured,
        }

    @app.post("/api/treasury/quote-reload")
    def quote_reload(req: ReloadQuoteRequest) -> dict[str, Any]:
        try:
            return overpay_svc.request_reload_quote(req.amount_cents)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc))

    @app.post("/api/treasury/auto-reload")
    def trigger_auto_reload(req: AutoReloadRequest) -> dict[str, Any]:
        return treasury.maybe_auto_reload(force=req.force)

    return app


app = create_app()
