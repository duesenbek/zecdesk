from __future__ import annotations

import time
from dataclasses import dataclass

import httpx


@dataclass
class RateQuote:
    zec_usd: float
    usd_kzt: float
    source: str
    updated_at: float


class RateProvider:
    """Fetches ZEC/USD and USD/KZT with short cache and deterministic fallback."""

    def __init__(self, default_zec_usd: float, default_usd_kzt: float, ttl_seconds: int = 300) -> None:
        self.default_zec_usd = default_zec_usd
        self.default_usd_kzt = default_usd_kzt
        self.ttl_seconds = ttl_seconds
        self._cached: RateQuote | None = None

    def get_rates(self) -> RateQuote:
        now = time.time()
        if self._cached and (now - self._cached.updated_at) < self.ttl_seconds:
            return self._cached

        zec_usd = self.default_zec_usd
        usd_kzt = self.default_usd_kzt
        source = "fallback_env"

        try:
            with httpx.Client(timeout=4.0) as http:
                resp = http.get(
                    "https://api.coingecko.com/api/v3/simple/price",
                    params={"ids": "zcash", "vs_currencies": "usd"},
                )
                if resp.status_code == 200:
                    val = resp.json().get("zcash", {}).get("usd")
                    if val and float(val) > 0:
                        zec_usd = float(val)
                        source = "coingecko_live"
        except Exception:
            pass

        quote = RateQuote(zec_usd=zec_usd, usd_kzt=usd_kzt, source=source, updated_at=now)
        self._cached = quote
        return quote
