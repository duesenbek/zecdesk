from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any

import httpx

from app.config import Settings

try:
    import overpay  # type: ignore[import-untyped]
except Exception:  # pragma: no cover
    overpay = None


@dataclass
class InferenceResult:
    order_id: str
    mode: str  # "overpay_live" or "demo_preview"
    content: str
    cost_usd: float
    balance_cents: int | None = None
    allowance_left_cents: int | None = None


class OverpayService:
    """Thin wrapper over Overpay's official SDK and Merchant Credits REST API."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._client: Any = None
        if self.settings.overpay_configured and overpay is not None:
            self._client = overpay.Client(
                self.settings.overpay_base_url,
                token=self.settings.overpay_token,
            )

    @property
    def is_live(self) -> bool:
        return self._client is not None and self.settings.overpay_configured

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.settings.overpay_token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def get_credit_status(self) -> dict[str, Any]:
        """Fetch live Core credit balance and standing ZEC allowance reload address."""
        if not self.settings.overpay_configured:
            return {
                "live": False,
                "core_balance_cents": None,
                "allowance_address": None,
                "payment_uri": None,
                "required_confirmations": None,
                "needs_reload": False,
                "note": "Set OVERPAY_TOKEN in .env to enable live credits and ZEC auto-reload address.",
            }
        try:
            with httpx.Client(timeout=10.0) as http:
                credits_resp = http.get(
                    f"{self.settings.overpay_base_url}/api/v1/merchant_credits",
                    headers=self._headers(),
                )
                credits_resp.raise_for_status()
                rows = credits_resp.json().get("data", [])
                core_cents = sum(
                    int(r.get("balance_cents", 0)) for r in rows if r.get("core")
                )

                addr_resp = http.get(
                    f"{self.settings.overpay_base_url}/api/v1/merchant_credits/allowance_address",
                    headers=self._headers(),
                )
                addr_resp.raise_for_status()
                addr_data = addr_resp.json().get("data", {})

                return {
                    "live": True,
                    "core_balance_cents": core_cents,
                    "allowance_address": addr_data.get("address"),
                    "payment_uri": addr_data.get("payment_uri"),
                    "required_confirmations": addr_data.get("required_confirmations"),
                    "needs_reload": core_cents < self.settings.auto_reload_threshold_cents,
                    "note": "Connected to Overpay Merchant Credits API.",
                }
        except Exception as exc:
            return {
                "live": False,
                "core_balance_cents": None,
                "allowance_address": None,
                "payment_uri": None,
                "required_confirmations": None,
                "needs_reload": False,
                "note": f"Could not reach Overpay credits API: {exc}",
            }

    def request_reload_quote(self, amount_cents: int) -> dict[str, Any]:
        """Request an exact ZEC quote to reload Overpay credits."""
        if amount_cents < 100:
            raise ValueError("Minimum reload amount is $1.00 (100 cents).")
        if not self.settings.overpay_configured:
            return {
                "live": False,
                "amount_cents": amount_cents,
                "note": "OVERPAY_TOKEN is not configured; reload quote is unavailable in demo mode.",
            }
        with httpx.Client(timeout=15.0) as http:
            resp = http.post(
                f"{self.settings.overpay_base_url}/api/v1/merchant_credits/load/zcash",
                headers=self._headers(),
                json={"amount_cents": amount_cents},
            )
            resp.raise_for_status()
            return {"live": True, **resp.json().get("data", {})}

    def run_inference(
        self,
        *,
        full_prompt: str,
        tier_id: str,
        estimated_cost_usd: float,
    ) -> InferenceResult:
        """Run AI inference through Overpay, or return a clearly labeled demo preview."""
        if not self.is_live:
            return self._demo_preview(tier_id=tier_id, estimated_cost_usd=estimated_cost_usd)

        before_cents = self._safe_core_balance_cents()
        reply = self._client.place_and_pay(
            listing_id=self.settings.overpay_listing_id,
            buyer_note={"prompt": full_prompt},
        )
        done = self._client.wait(reply.order_id).wait()
        order = done.order if hasattr(done, "order") else {}
        delivered_raw = order.get("delivered_content", "{}")
        content = self._extract_text(delivered_raw)

        after_cents = order.get("balance_cents")
        if after_cents is None:
            after_cents = self._safe_core_balance_cents()
        allowance_left = order.get("allowance_left_cents")

        cost_usd = estimated_cost_usd
        if before_cents is not None and after_cents is not None and before_cents >= after_cents:
            measured = (before_cents - after_cents) / 100.0
            if measured > 0:
                cost_usd = round(measured, 4)

        return InferenceResult(
            order_id=str(reply.order_id),
            mode="overpay_live",
            content=content,
            cost_usd=cost_usd,
            balance_cents=int(after_cents) if after_cents is not None else None,
            allowance_left_cents=int(allowance_left) if allowance_left is not None else None,
        )

    def _safe_core_balance_cents(self) -> int | None:
        try:
            with httpx.Client(timeout=8.0) as http:
                resp = http.get(
                    f"{self.settings.overpay_base_url}/api/v1/merchant_credits",
                    headers=self._headers(),
                )
                resp.raise_for_status()
                rows = resp.json().get("data", [])
                return sum(int(r.get("balance_cents", 0)) for r in rows if r.get("core"))
        except Exception:
            return None

    @staticmethod
    def _extract_text(delivered_raw: Any) -> str:
        if isinstance(delivered_raw, dict):
            return str(delivered_raw.get("description") or json.dumps(delivered_raw, indent=2))
        if isinstance(delivered_raw, str):
            try:
                parsed = json.loads(delivered_raw)
                if isinstance(parsed, dict) and "description" in parsed:
                    return str(parsed["description"])
            except Exception:
                pass
            return delivered_raw
        return str(delivered_raw)

    @staticmethod
    def _demo_preview(tier_id: str, estimated_cost_usd: float) -> InferenceResult:
        samples = {
            "contract_audit": (
                "> **DEMO PREVIEW** — `OVERPAY_TOKEN` is not set in `.env`. Add your Overpay developer key for live model inference.\n\n"
                "### Summary\n"
                "Standard service agreement containing broad unilateral modification and auto-renewal terms.\n\n"
                "### Red Flags\n"
                "- **High:** Auto-renews annually unless canceled 60 days prior.\n"
                "- **Medium:** Provider may update pricing or terms with 7 days notice.\n"
                "- **Low:** Data retention window is unspecified after account closure.\n\n"
                "### Questions to Ask Before Signing\n"
                "1. Can renewal require written opt-in instead of silent auto-renewal?\n"
                "2. Will you cap price increases or lock pricing for 12 months?\n"
                "3. How quickly is submitted content deleted upon termination?\n\n"
                "*Informational summary only, not legal advice.*"
            ),
            "code_review": (
                "> **DEMO PREVIEW** — `OVERPAY_TOKEN` is not set in `.env`. Add your Overpay developer key for live model inference.\n\n"
                "### Overall Risk: Medium\n\n"
                "### Findings\n"
                "- **Secret Handling:** Ensure API keys and RPC credentials load strictly from environment variables and never appear in logs.\n"
                "- **Input Validation:** Enforce max payload length and strict schema checks before forwarding user text to inference.\n"
                "- **Replay Protection:** Match incoming Zcash payments by unique `diversifier_index` and deduplicate by `txid`.\n\n"
                "### Hardened Practice\n"
                "```python\n"
                "if txid in seen_txids:\n"
                "    return  # Ignore duplicate confirmation\n"
                "```"
            ),
            "translate_kz_ru_en": (
                "> **DEMO PREVIEW** — `OVERPAY_TOKEN` is not set in `.env`. Add your Overpay developer key for live model inference.\n\n"
                "**English:** Private AI assistance paid directly with shielded Zcash — no account, email, or card required.\n\n"
                "**Русский:** Приватный AI-сервис с прямой оплатой в экранированном Zcash — без аккаунта, почты и банковской карты.\n\n"
                "**Қазақша:** Тікелей қорғалған Zcash арқылы төленетін жеке AI-қызмет — аккаунт, пошта немесе банк картасы қажет емес."
            ),
            "research_brief": (
                "> **DEMO PREVIEW** — `OVERPAY_TOKEN` is not set in `.env`. Add your Overpay developer key for live model inference.\n\n"
                "### Bottom Line Up Front\n"
                "Pay-per-use AI services funded via shielded ZEC remove subscription friction and eliminate identity metadata for privacy-sensitive users.\n\n"
                "### Key Takeaways\n"
                "- Unique invoices via ZIP-321 URIs work across mobile and desktop Zcash wallets.\n"
                "- Overpay's metered inference API turns raw ZEC revenue directly into compute budget.\n"
                "- Tracking cost per order against invoice price proves unit economics immediately.\n\n"
                "### Recommended Next Steps\n"
                "1. Connect a live `OVERPAY_TOKEN` and `zecd` light wallet instance.\n"
                "2. Run 5 real paid jobs to calibrate margin vs. token cost.\n"
                "3. Enable automated credit reloads when Core balance drops below `$2.00`."
            ),
        }
        return InferenceResult(
            order_id=f"demo-{uuid.uuid4().hex[:10]}",
            mode="demo_preview",
            content=samples.get(tier_id, samples["research_brief"]),
            cost_usd=estimated_cost_usd,
            balance_cents=None,
            allowance_left_cents=None,
        )
