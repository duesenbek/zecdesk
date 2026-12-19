from __future__ import annotations

import base64
import io
from decimal import Decimal, ROUND_HALF_UP
from urllib.parse import urlencode, parse_qs, urlparse

import qrcode
import qrcode.image.svg

MAX_MEMO_BYTES = 512


def format_zec_amount(amount: float | Decimal) -> str:
    """Format ZEC amount to up to 8 decimal places without trailing zeros."""
    dec = Decimal(str(amount)).quantize(Decimal("0.00000001"), rounding=ROUND_HALF_UP)
    if dec <= 0:
        raise ValueError("Amount must be greater than zero.")
    text = format(dec, "f").rstrip("0").rstrip(".")
    return text or "0"


def encode_memo_b64url(memo_text: str) -> str:
    """Encode a UTF-8 memo to unpadded base64url per ZIP-321 specification."""
    raw = memo_text.encode("utf-8")
    if len(raw) > MAX_MEMO_BYTES:
        raise ValueError(f"Memo exceeds Zcash {MAX_MEMO_BYTES}-byte limit ({len(raw)} bytes).")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_memo_b64url(encoded: str) -> str:
    """Decode an unpadded base64url memo per ZIP-321 specification."""
    padded = encoded + "=" * (-len(encoded) % 4)
    raw = base64.urlsafe_b64decode(padded.encode("ascii"))
    if len(raw) > MAX_MEMO_BYTES:
        raise ValueError(f"Decoded memo exceeds {MAX_MEMO_BYTES} bytes.")
    return raw.decode("utf-8")


def build_zip321_uri(
    address: str,
    amount_zec: float | Decimal,
    memo_text: str,
    label: str | None = None,
    message: str | None = None,
) -> str:
    """Build a ZIP-321 compliant zcash: payment URI."""
    clean_addr = address.strip()
    if not clean_addr:
        raise ValueError("Zcash address is required.")

    params: dict[str, str] = {
        "amount": format_zec_amount(amount_zec),
    }
    if memo_text:
        params["memo"] = encode_memo_b64url(memo_text)
    if label:
        params["label"] = label.strip()
    if message:
        params["message"] = message.strip()

    return f"zcash:{clean_addr}?{urlencode(params)}"


def parse_zip321_uri(uri: str) -> dict[str, str]:
    """Parse and validate a single-recipient ZIP-321 zcash: URI."""
    if not uri.startswith("zcash:"):
        raise ValueError("URI must start with 'zcash:'.")
    parsed = urlparse(uri)
    address = parsed.path.strip()
    if not address:
        raise ValueError("URI is missing recipient address.")
    qs = parse_qs(parsed.query)
    result: dict[str, str] = {"address": address}
    if "amount" in qs and qs["amount"]:
        result["amount"] = format_zec_amount(Decimal(qs["amount"][0]))
    if "memo" in qs and qs["memo"]:
        result["memo_b64"] = qs["memo"][0]
        result["memo"] = decode_memo_b64url(qs["memo"][0])
    if "label" in qs and qs["label"]:
        result["label"] = qs["label"][0]
    if "message" in qs and qs["message"]:
        result["message"] = qs["message"][0]
    return result


def make_qr_svg(data: str) -> str:
    """Generate a clean inline SVG QR code for a payment URI."""
    factory = qrcode.image.svg.SvgPathImage
    img = qrcode.make(data, image_factory=factory, box_size=10, border=2)
    buf = io.BytesIO()
    img.save(buf)
    return buf.getvalue().decode("utf-8")
