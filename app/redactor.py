from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass
class RedactionResult:
    text: str
    counts: dict[str, int] = field(default_factory=dict)

    @property
    def total(self) -> int:
        return sum(self.counts.values())


# Ordered from most specific (multi-line blocks / keys) to general (emails / phones)
_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "private_key",
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]+?-----END [A-Z0-9 ]*PRIVATE KEY-----"
        ),
    ),
    (
        "api_key",
        re.compile(
            r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{20,}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{16,})\b"
        ),
    ),
    (
        "bearer_token",
        re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]{16,}"),
    ),
    (
        "secret_assignment",
        re.compile(
            r"""(?i)\b(api[_-]?key|secret|token|password|passwd|pwd|private[_-]?key)\s*([:=])\s*(['"]?)([^\s'",;]{4,})\3"""
        ),
    ),
    (
        "iban",
        re.compile(r"\bKZ[0-9]{2}[A-Z0-9]{16}\b|\b[A-Z]{2}[0-9]{2}[A-Z0-9]{11,26}\b"),
    ),
    (
        "card",
        re.compile(r"\b(?:\d{4}[ -]?){3}\d{4}\b"),
    ),
    (
        "email",
        re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"),
    ),
    (
        "phone",
        re.compile(r"(?<!\w)(?:\+7|8)[\s\-\(\)]?\d{3}[\s\-\(\)]?\d{3}[\s\-]?\d{2}[\s\-]?\d{2}(?!\w)|\+\d{1,3}[\s\-]?\(?\d{2,4}\)?[\s\-]?\d{3}[\s\-]?\d{2,4}[\s\-]?\d{0,4}(?!\w)"),
    ),
]


def _looks_like_card(raw: str) -> bool:
    digits = [int(ch) for ch in raw if ch.isdigit()]
    if len(digits) < 13 or len(digits) > 19:
        return False
    # Luhn checksum prevents redacting harmless invoice numbers/dates
    total = 0
    for idx, d in enumerate(reversed(digits)):
        if idx % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def redact_text(text: str) -> RedactionResult:
    """Locally strip secrets, PII, cards, emails, and phones before AI inference.

    Runs strictly in memory; original secret values are never logged or persisted.
    """
    counts: dict[str, int] = {}
    out = text

    for kind, pattern in _PATTERNS:
        counter = 0

        if kind == "secret_assignment":
            def _repl_assign(m: re.Match[str]) -> str:
                nonlocal counter
                val = m.group(4)
                if val.startswith("[REDACTED_"):
                    return m.group(0)
                counter += 1
                counts[kind] = counts.get(kind, 0) + 1
                quote = m.group(3)
                return f"{m.group(1)}{m.group(2)}{quote}[REDACTED_SECRET_{counter}]{quote}"

            out = pattern.sub(_repl_assign, out)
            continue

        if kind == "card":
            def _repl_card(m: re.Match[str]) -> str:
                nonlocal counter
                raw = m.group(0)
                if not _looks_like_card(raw):
                    return raw
                counter += 1
                counts[kind] = counts.get(kind, 0) + 1
                return f"[REDACTED_CARD_{counter}]"

            out = pattern.sub(_repl_card, out)
            continue

        if kind == "phone":
            def _repl_phone(m: re.Match[str]) -> str:
                nonlocal counter
                raw = m.group(0).strip()
                digits = "".join(ch for ch in raw if ch.isdigit())
                if len(digits) < 10 or len(digits) > 15:
                    return m.group(0)
                counter += 1
                counts[kind] = counts.get(kind, 0) + 1
                return f"[REDACTED_PHONE_{counter}]"

            out = pattern.sub(_repl_phone, out)
            continue

        if kind == "bearer_token":
            def _repl_bearer(m: re.Match[str]) -> str:
                nonlocal counter
                counter += 1
                counts[kind] = counts.get(kind, 0) + 1
                return f"Bearer [REDACTED_TOKEN_{counter}]"

            out = pattern.sub(_repl_bearer, out)
            continue

        label = kind.upper()

        def _repl(m: re.Match[str], lbl: str = label, k: str = kind) -> str:
            nonlocal counter
            counter += 1
            counts[k] = counts.get(k, 0) + 1
            return f"[REDACTED_{lbl}_{counter}]"

        out = pattern.sub(_repl, out)

    return RedactionResult(text=out, counts=counts)
