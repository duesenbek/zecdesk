from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


@dataclass(frozen=True)
class ServiceTier:
    id: str
    title: str
    short_label: str
    description: str
    price_usd: float
    estimated_cost_usd: float
    system_prompt: str


# Flagship focus: Private Document Review (NDA, contracts, terms) — where zero-account
# shielded privacy genuinely matters — plus 3 optional focused developer/analyst tasks.
SERVICE_TIERS: dict[str, ServiceTier] = {
    "ask": ServiceTier(
        id="ask",
        title="AI Request (HTTP 402)",
        short_label="AI Request",
        description="General-purpose metered AI query paid per call in shielded ZEC.",
        price_usd=0.02,
        estimated_cost_usd=0.01,
        system_prompt=(
            "You are a concise, accurate AI assistant answering a pay-per-request HTTP 402 API call. "
            "Respond directly in clear Markdown without filler."
        ),
    ),
    "contract_audit": ServiceTier(
        id="contract_audit",
        title="Private Document & Contract Review",
        short_label="Document Review",
        description="Spots auto-renewal traps, unilateral terms, hidden fees, and missing protections.",
        price_usd=0.05,
        estimated_cost_usd=0.015,
        system_prompt=(
            "You are a careful contract reviewer. Analyze the document text below and return concise Markdown:\n"
            "### Summary\n(2 lines)\n"
            "### Red Flags\n(bullet list with severity: High / Medium / Low)\n"
            "### Questions Before Signing\n(3 concrete bullets)\n"
            "### Verdict\n(1 short paragraph)\n"
            "End with: *Informational review only, not legal advice.*"
        ),
    ),
    "code_review": ServiceTier(
        id="code_review",
        title="Private Code Security Review",
        short_label="Code Audit",
        description="Finds injection risks, secret leaks, auth bugs, and concrete fixes.",
        price_usd=0.05,
        estimated_cost_usd=0.02,
        system_prompt=(
            "You are a security-focused code reviewer. Review the snippet below and return concise Markdown:\n"
            "### Risk Level\n(Low / Medium / High)\n"
            "### Findings\n(bullet list: issue, impact, fix)\n"
            "### Hardened Snippet\n(short fixed code block if relevant)"
        ),
    ),
    "translate_kz_ru_en": ServiceTier(
        id="translate_kz_ru_en",
        title="Technical Translation (EN / RU / KZ)",
        short_label="EN/RU/KZ Translate",
        description="Accurate localization across English, Russian, and Kazakh.",
        price_usd=0.02,
        estimated_cost_usd=0.01,
        system_prompt=(
            "You are a technical translator fluent in English, Russian, and Kazakh. "
            "Detect the input language and produce accurate translations into the other two languages. "
            "Preserve technical terms, identifiers, and Markdown formatting."
        ),
    ),
    "research_brief": ServiceTier(
        id="research_brief",
        title="Executive Research Brief",
        short_label="Research Brief",
        description="Turns raw notes or questions into a structured action brief.",
        price_usd=0.05,
        estimated_cost_usd=0.02,
        system_prompt=(
            "You are an analyst writing a crisp executive brief. Return Markdown:\n"
            "### Bottom Line\n(2 sentences)\n"
            "### Key Takeaways\n(4 concise bullets)\n"
            "### Risks\n(2 bullets)\n"
            "### Next Steps\n(3 concrete actions)"
        ),
    ),
}


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    db_path: Path = BASE_DIR / "data" / "zecdesk.db"
    overpay_token: str = os.getenv("OVERPAY_TOKEN", "").strip()
    overpay_base_url: str = os.getenv("OVERPAY_BASE_URL", "https://overpay.com").rstrip("/")
    overpay_listing_id: str = os.getenv(
        "OVERPAY_INFERENCE_LISTING_ID", "7d695e95-6c9c-5a26-a685-57fec7f8bfad"
    ).strip()

    # Safety & self-funding limits
    session_spend_cap_usd: float = float(os.getenv("SESSION_SPEND_CAP_USD", "2.50"))
    auto_reload_threshold_cents: int = int(os.getenv("AUTO_RELOAD_THRESHOLD_CENTS", "200"))
    reload_amount_zec: float = float(os.getenv("RELOAD_AMOUNT_ZEC", "0.005"))
    reload_max_zec_per_day: float = float(os.getenv("RELOAD_MAX_ZEC_PER_DAY", "0.02"))
    reload_max_count_per_day: int = int(os.getenv("RELOAD_MAX_COUNT_PER_DAY", "2"))

    # Invoice / Zcash settings
    invoice_ttl_seconds: int = int(os.getenv("INVOICE_TTL_SECONDS", "900"))
    zcash_network: str = os.getenv("ZCASH_NETWORK", "testnet").strip().lower()
    zcash_merchant_address: str = os.getenv(
        "ZCASH_MERCHANT_ADDRESS",
        "utest1qqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqdemo",
    ).strip()
    zcash_rpc_url: str = os.getenv("ZCASH_RPC_URL", "").strip()
    zcash_required_confirmations: int = int(os.getenv("ZCASH_REQUIRED_CONFIRMATIONS", "1"))
    demo_mode: bool = _env_bool("DEMO_MODE", True)

    # Exchange rate fallbacks
    default_zec_usd_rate: float = float(os.getenv("DEFAULT_ZEC_USD_RATE", "680.00"))
    default_usd_kzt_rate: float = float(os.getenv("DEFAULT_USD_KZT_RATE", "510.00"))

    @property
    def overpay_configured(self) -> bool:
        return bool(self.overpay_token)

    @property
    def zecd_configured(self) -> bool:
        return bool(self.zcash_rpc_url)


settings = Settings()
