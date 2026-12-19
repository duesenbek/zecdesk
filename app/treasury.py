from __future__ import annotations

from typing import Any

from app.config import Settings
from app.db import Database
from app.overpay_client import OverpayService
from app.rates import RateProvider
from app.zecd_client import ZecdClient


class TreasuryManager:
    """Closed self-funding loop: reloads Overpay Core credits from earned ZEC safely."""

    def __init__(
        self,
        settings: Settings,
        db: Database,
        overpay_svc: OverpayService,
        zecd: ZecdClient,
        rates: RateProvider,
    ) -> None:
        self.settings = settings
        self.db = db
        self.overpay_svc = overpay_svc
        self.zecd = zecd
        self.rates = rates

    def maybe_auto_reload(self, *, force: bool = False) -> dict[str, Any]:
        """Evaluate balance & safety caps; send ZEC to Overpay allowance address if needed."""
        credits = self.overpay_svc.get_credit_status()
        if not credits.get("live") or not credits.get("allowance_address"):
            return {
                "triggered": False,
                "reason": "Overpay live credits API not connected (set OVERPAY_TOKEN).",
            }

        balance_cents = int(credits.get("core_balance_cents") or 0)
        if not force and balance_cents >= self.settings.auto_reload_threshold_cents:
            return {
                "triggered": False,
                "reason": (
                    f"Credits healthy (${balance_cents / 100:.2f} >= "
                    f"threshold ${self.settings.auto_reload_threshold_cents / 100:.2f})."
                ),
                "core_balance_cents": balance_cents,
            }

        stats = self.db.get_daily_reload_stats()
        if stats["count_today"] >= self.settings.reload_max_count_per_day:
            return {
                "triggered": False,
                "reason": f"Daily reload count cap reached ({stats['count_today']}/{self.settings.reload_max_count_per_day}).",
            }
        amount_zec = self.settings.reload_amount_zec
        if stats["total_zec_today"] + amount_zec > self.settings.reload_max_zec_per_day:
            return {
                "triggered": False,
                "reason": (
                    f"Daily reload ZEC cap reached "
                    f"({stats['total_zec_today']:.6f} + {amount_zec:.6f} > {self.settings.reload_max_zec_per_day:.6f})."
                ),
            }

        if not self.zecd.configured:
            return {
                "triggered": False,
                "reason": "zecd RPC not configured (set ZCASH_RPC_URL to enable automatic on-chain reloads).",
                "allowance_address": credits["allowance_address"],
                "suggested_reload_zec": amount_zec,
            }

        allowance_addr = str(credits["allowance_address"])
        existing_txid = self.zecd.find_recent_send(allowance_addr, amount_zec)
        if existing_txid:
            return {
                "triggered": False,
                "reason": f"Duplicate guard: recent send already exists ({existing_txid}).",
                "txid": existing_txid,
            }

        wallet_bal = self.zecd.get_balance()
        if wallet_bal < amount_zec:
            return {
                "triggered": False,
                "reason": f"Insufficient wallet balance ({wallet_bal:.6f} ZEC < {amount_zec:.6f} ZEC).",
            }

        txid = self.zecd.send_to_address(allowance_addr, amount_zec)
        quote = self.rates.get_rates()
        amount_usd = amount_zec * quote.zec_usd
        self.db.record_reload_event(
            amount_zec=amount_zec,
            amount_usd=amount_usd,
            txid=txid,
            note=f"Auto-reload to Overpay allowance ({balance_cents}c before)",
        )
        return {
            "triggered": True,
            "txid": txid,
            "amount_zec": amount_zec,
            "amount_usd": round(amount_usd, 4),
            "allowance_address": allowance_addr,
        }
