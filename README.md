# ZecDesk.

**HTTP 402 Payment Required AI Gateway paid in shielded Zcash (ZIP-321) and powered by Overpay's Inference API.**

- **Primary Track:** Track I — Payments, Finance & Commerce
- **Sponsor Challenge:** Overpay Challenge — Open for Business
- **Repository:** https://github.com/duesenbek/zecdesk
- **Team:** Duisenbek Bekzat (Solo Developer)
- **License:** MIT

## Screenshots

| Zero-Leak Redactor & RAM File Upload | ZIP-321 Testnet QR Invoice |
| :---: | :---: |
| ![Zero-Leak Redactor](docs/request-redactor.jpg) | ![ZIP-321 QR Invoice](docs/invoice-qr.jpg) |

![Self-Funding Treasury](docs/treasury.jpg)

---

## Why ZecDesk?

AI agents and privacy-sensitive users shouldn't need a credit card, email, or persistent account to pay for one-off intelligence.

ZecDesk brings **HTTP `402 Payment Required`** to Zcash:
1. A human (browser) or autonomous agent (`POST /v1/ask`) requests a **Private Document Review** (or code audit / translation / research brief).
2. ZecDesk returns **`402 Payment Required`** with a `WWW-Authenticate: Zcash-ZIP321` header, fresh shielded address (when `zecd` is connected), expiry timestamp, QR code, and `amount_zec`.
3. Once paid, ZecDesk executes the request via **Overpay's live Inference API**, returns the answer, and **purges the prompt from RAM immediately** (plus an optional **zero-log mode** that omits even the SHA-256 hash).
4. **Closed Self-Funding Loop:** Earned ZEC stays in the server's own wallet; when Overpay Core credits dip below `AUTO_RELOAD_THRESHOLD_CENTS`, `TreasuryManager` sends ZEC to the account's **standing allowance address** with daily count caps, ZEC caps, and `listtransactions` duplicate-send protection.

### Verified Live Economics (Overpay Inference API)
From a real live call recorded during Build Weekend:
- **Order ID:** `66152a1b-1eb5-4ce0-ac44-2e57cbaaf54a` (`OVERPAY_LIVE`)
- **Invoice Price:** `$0.25`
- **Actual Measured Overpay Cost:** `$0.0100`
- **Net Margin:** `$0.2400` (**25× self-funding ratio**)

---

## Architecture

- `app/redactor.py` — Built-in **Zero-Leak Redactor** that locally strips API keys, private key blocks, passwords, Bearer tokens, Luhn-valid cards, IBANs, emails, and phones before anything leaves for Overpay.
- `app/file_extract.py` — RAM-only file extractor (`PDF`, `TXT`, `MD`, `PY`, `JS`, `TS`, `JSON`, `YAML`, `CSV`, `LOG`, `ENV`, `TOML`, `SQL`) via `io.BytesIO` — uploaded files never touch disk.
- `POST /v1/ask` — Machine-to-machine HTTP `402` gateway (`X-Zcash-Invoice` retry header).
- `clients/zecdesk_client.py` — Minimal Python SDK handling `402 → pay → retry → 200`.
- `examples/buyer_agent.py` — Autonomous buyer agent with per-call `--max-zec` budget cap (`--simulate` or live `BUYER_ZCASH_RPC_URL`).
- `app/zip321.py` — ZIP-321 URI encoder/parser with unpadded base64url memo and 512-byte UTF-8 check + SVG QR.
- `app/zecd_client.py` — `zecd` JSON-RPC client (`z_getaddressforaccount`, `listsinceblock` matching by `diversifier_index`, `0-conf` seen vs confirmed, underpayment check, `listtransactions` anti-double-pay, `sendtoaddress`).
- `app/treasury.py` — Closed self-funding auto-reload engine with daily ZEC/count caps.
- `app/db.py` — SQLite ledger storing billing metadata only (never prompt or response text; optional `no_hash` omits even SHA-256).

---

## Guarantees vs. Trust Assumptions

- **Guaranteed by Zcash:** Shielded transaction privacy (sender, amount, memo encrypted on-chain for shielded addresses) and settlement finality once confirmed.
- **Enforced by ZecDesk:** RAM-only prompt vault purged on completion, optional zero-log mode (`no_hash=True`), invoice expiry (`410 Gone`), duplicate-`txid` replay protection (`409 Conflict`), session spend cap (`429`), and daily auto-reload caps.
- **Depends on operator / third parties:** The server holds the prompt in RAM briefly to forward it to Overpay's Inference API; Overpay executes model inference and manages Core credits; CoinGecko provides optional live ZEC/USD rates.
- **Simulated when unconfigured:** Without `OVERPAY_TOKEN`, inference runs in clearly labeled `demo_preview` mode. Without `ZCASH_RPC_URL`, payments can be verified manually by testnet `txid` or via `DEMO_MODE=1` simulation.

---

## Quick Start

```bash
git clone https://github.com/duesenbek/zecdesk.git
cd zecdesk
pip install -r requirements.txt
cp .env.example .env   # PowerShell: Copy-Item .env.example .env
uvicorn app.main:app --reload --port 8000
```

Open `http://127.0.0.1:8000` (tabs: **Request**, **402 API**, **Treasury**).

### Run the autonomous buyer agent
```bash
python examples/buyer_agent.py --simulate
```

### Docker
```bash
docker compose up --build
```
Uncomment the `zecd` service in `docker-compose.yml` and set `ZCASH_RPC_URL` when attaching a live Zebra + `zecd` node.

---

## Testing

```bash
python -m pytest -v
```
Expected result: **`6 passed`** covering:
- ZIP-321 roundtrip & 512-byte memo limit
- Full invoice lifecycle, duplicate-`txid` replay guard (`409`), SQLite privacy invariant
- HTTP `402 Payment Required` handshake + `ZecDeskClient` SDK + `no_hash=True` zero-log mode
- Invoice expiration (`410 Gone`)
- Session spend cap (`429`)
- Closed auto-reload daily count cap and duplicate-send guard (mocked `zecd` RPC)

---

## Limitations & Attribution
- Live automatic on-chain payment detection and auto-reload require a running `zecd` wallet server (`ZCASH_RPC_URL`).
- Prompts held in RAM are cleared if the server restarts before a paid invoice runs.
- KZT figures are display conversions settled in ZEC, not fiat KZT settlement.
- Built during Zcash Build Weekend (December 19–20, 2026) with AI coding assistant help; reviewed and tested locally.
- Third-party packages: FastAPI, Uvicorn, HTTPX, Pydantic, python-dotenv, `overpay`, `qrcode`, Pillow, pytest.

---

## Submitted Version & Demo
- **Repository URL:** https://github.com/duesenbek/zecdesk
- **Demo Video (Telegram Submission topic):** https://t.me/zcashkz/595/1509
- **Commit Hash:** Provided in the submission form (`git rev-parse HEAD`).
