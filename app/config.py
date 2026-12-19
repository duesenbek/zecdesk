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


SERVICE_TIERS: dict[str, ServiceTier] = {
    "contract_audit": ServiceTier(
        id="contract_audit",
        title="Contract & Terms Red-Flag Audit",
        short_label="Contract Audit",
        description="Spots hidden fees, lock-in clauses, data-sharing traps, and missing protections.",
        price_usd=0.25,
        estimated_cost_usd=0.02,
        system_prompt=(
            "You are a careful contract reviewer. Analyze the text below and return concise Markdown with:\n"
            "1. **Summary** (2 lines)\n"
            "2. **Red Flags** (bullet list with severity: High/Medium/Low)\n"
            "3. **Questions to Ask Before Signing** (3 bullets)\n"
            "4. **Plain-Language Verdict**\n"
            "Add a brief note that this is informational, not legal advice."
        ),
    ),
    "code_review": ServiceTier(
        id="code_review",
        title="Private Code Security Review",
        short_label="Code Audit",
        description="Finds injection risks, secret leaks, auth bugs, and concrete patches without account tracking.",
        price_usd=0.35,
        estimated_cost_usd=0.03,
        system_prompt=(
            "You are a security-focused code reviewer. Review the code snippet below and return concise Markdown:\n"
            "1. **Overall Risk** (Low / Medium / High)\n"
            "2. **Findings** (issue, line/area, impact, fix)\n"
            "3. **Hardened Example** (short fixed snippet if applicable)\n"
            "Be direct and technical."
        ),
    ),
    "translate_kz_ru_en": ServiceTier(
        id="translate_kz_ru_en",
        title="Technical Translator (EN / RU / KZ)",
        short_label="EN/RU/KZ Translate",
        description="Clean localization for docs, pitches, and UI copy across English, Russian, and Kazakh.",
        price_usd=0.15,
        estimated_cost_usd=0.015,
        system_prompt=(
            "You are a technical translator fluent in English, Russian, and Kazakh.\n"
            "Detect the input language. Produce natural, accurate translations into the other two languages "
            "(if Kazakh/Russian -> provide English + the other; if English -> provide Russian and Kazakh).\n"
            "Preserve technical terms, code identifiers, and markdown formatting."
        ),
    ),
    "research_brief": ServiceTier(
        id="research_brief",
        title="Executive Research Brief",
        short_label="Research Brief",
        description="Turns messy notes or a market question into a structured 1-page action brief.",
        price_usd=0.40,
        estimated_cost_usd=0.035,
        system_prompt=(
            "You are an analyst writing a crisp executive brief. Using the prompt below, return Markdown with:\n"
            "1. **Bottom Line Up Front** (2-3 sentences)\n"
            "2. **Key Takeaways** (4-5 bullets)\n"
            "3. **Risks & Blind Spots** (2-3 bullets)\n"
            "4. **Recommended Next Steps** (3 concrete actions)"
        ),
    ),
}


@dataclass(frozen=True)
class Settings:
    db_path: Path = BASE_DIR / "data" / "zecdesk.db"
    overpay_token: str = os.getenv("OVERPAY_TOKEN", "").strip()
    overpay_base_url: str = os.getenv("OVERPAY_BASE_URL", "https://overpay.com").rstrip("/")
    overpay_listing_id: str = os.getenv(
        "OVERPAY_INFERENCE_LISTING_ID", "7d695e95-6c9c-5a26-a685-57fec7f8bfad"
    ).strip()
    session_spend_cap_usd: float = float(os.getenv("SESSION_SPEND_CAP_USD", "2.50"))
    auto_reload_threshold_cents: int = int(os.getenv("AUTO_RELOAD_THRESHOLD_CENTS", "200"))
    zcash_network: str = os.getenv("ZCASH_NETWORK", "testnet").strip().lower()
    zcash_merchant_address: str = os.getenv(
        "ZCASH_MERCHANT_ADDRESS",
        "utest1qqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqdemo",
    ).strip()
    zcash_rpc_url: str = os.getenv("ZCASH_RPC_URL", "").strip()
    zcash_required_confirmations: int = int(os.getenv("ZCASH_REQUIRED_CONFIRMATIONS", "1"))
    default_zec_usd_rate: float = float(os.getenv("DEFAULT_ZEC_USD_RATE", "42.00"))
    default_usd_kzt_rate: float = float(os.getenv("DEFAULT_USD_KZT_RATE", "510.00"))

    @property
    def overpay_configured(self) -> bool:
        return bool(self.overpay_token)

    @property
    def zecd_configured(self) -> bool:
        return bool(self.zcash_rpc_url)


settings = Settings()
