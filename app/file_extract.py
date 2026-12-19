from __future__ import annotations

import io
from pathlib import Path

from pypdf import PdfReader

ALLOWED_EXTENSIONS = {
    ".pdf", ".txt", ".md", ".py", ".js", ".ts", ".json", ".yaml", ".yml", ".csv", ".log", ".env", ".toml", ".sql"
}
MAX_FILE_BYTES = 5 * 1024 * 1024  # 5 MB hard cap
MAX_EXTRACTED_CHARS = 12000


def extract_text_in_memory(filename: str, content: bytes) -> tuple[str, dict[str, int | str | bool]]:
    """Extract text from an uploaded file strictly in RAM (never writes to disk)."""
    ext = Path(filename or "").suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ValueError(
            f"Unsupported file type '{ext or 'none'}'. Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}"
        )
    if len(content) > MAX_FILE_BYTES:
        raise ValueError("File exceeds 5 MB limit.")
    if not content:
        raise ValueError("Uploaded file is empty.")

    if ext == ".pdf":
        reader = PdfReader(io.BytesIO(content))
        parts: list[str] = []
        for page in reader.pages:
            parts.append(page.extract_text() or "")
            if sum(len(p) for p in parts) >= MAX_EXTRACTED_CHARS:
                break
        text = "\n\n".join(p.strip() for p in parts if p.strip())
    else:
        text = content.decode("utf-8", errors="replace").strip()

    if not text:
        raise ValueError("Could not extract any readable text from the file.")

    truncated = False
    if len(text) > MAX_EXTRACTED_CHARS:
        text = text[:MAX_EXTRACTED_CHARS]
        truncated = True

    return text, {
        "filename": Path(filename).name,
        "extension": ext,
        "bytes": len(content),
        "chars": len(text),
        "truncated": truncated,
    }
