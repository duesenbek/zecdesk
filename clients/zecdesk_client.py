"""Minimal Python client for the ZecDesk HTTP 402 Zcash AI Gateway."""

from __future__ import annotations

from typing import Any, Callable

import httpx

PayerFn = Callable[[dict[str, Any]], str]


class ZecDeskClient:
    """Calls `POST /v1/ask`, pays the HTTP 402 Zcash invoice, and returns the AI output."""

    def __init__(self, base_url: str = "http://127.0.0.1:8000", timeout: float = 120.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def ask(
        self,
        prompt: str,
        *,
        tier_id: str = "contract_audit",
        no_hash: bool = False,
        payer: PayerFn | None = None,
        http_client: httpx.Client | None = None,
    ) -> dict[str, Any]:
        payload = {"tier_id": tier_id, "prompt": prompt, "no_hash": no_hash}
        owns_client = http_client is None
        client = http_client or httpx.Client(timeout=self.timeout)
        try:
            # 1. Request work without payment -> expect HTTP 402 Payment Required
            resp = client.post(f"{self.base_url}/v1/ask", json=payload)
            if resp.status_code == 200:
                return resp.json()
            if resp.status_code != 402:
                resp.raise_for_status()

            challenge = resp.json()
            invoice_id = challenge["invoice_id"]

            # 2. Pay the Zcash invoice via supplied wallet function
            if payer is None:
                raise RuntimeError(
                    f"HTTP 402 Payment Required: pay {challenge['amount_zec']} ZEC to "
                    f"{challenge['address']} (URI: {challenge['zip321_uri']})"
                )
            payer(challenge)

            # 3. Retry with X-Zcash-Invoice header to collect the AI output
            paid_resp = client.post(
                f"{self.base_url}/v1/ask",
                json=payload,
                headers={"X-Zcash-Invoice": invoice_id},
            )
            paid_resp.raise_for_status()
            return paid_resp.json()
        finally:
            if owns_client:
                client.close()
