# ZecDesk

**Self-funding, account-free AI micro-service paid in shielded Zcash (ZIP-321) and powered by Overpay's Inference API.**

- **Primary Track:** Track I — Payments, Finance & Commerce
- **Sponsor Challenge:** Overpay Challenge — Open for Business
- **Team:** Duisenbek Bekzat (Solo Developer)
- **License:** MIT

---

## Problem & Solution

**Who this is for:** Developers, founders, freelancers, and students (including Kazakhstan users seeing live KZT pricing) who want quick AI document audits, code security reviews, EN/RU/KZ translations, or research briefs without creating accounts, sharing emails, or linking credit cards.

**What ZecDesk solves:**
1. **No subscription or identity friction:** Users pick a task, paste text, and pay a micro-invoice in ZEC via a standard **ZIP-321 payment URI & QR code**.
2. **Real prompt minimization:** User text lives only in RAM while pending and is immediately purged after the response is returned. Only a SHA-256 hash and billing metadata are recorded in SQLite.
3. **Self-funding unit economics (Overpay Open for Business):** Each completed job records exact revenue (`USD`, `KZT`, `ZEC`), Overpay inference cost, net margin, remaining session spend cap, and the live **standing ZEC allowance reload address** (`GET /api/v1/merchant_credits/allowance_address`).

### What works now
- 4 priced AI tasks with live `USD` / `KZT` / `ZEC` conversion (CoinGecko live ZEC/USD with `.env` fallback).
- Standards-compliant **ZIP-321 URI** generation with unpadded base64url memo encoding and 512-byte UTF-8 validation (`app/zip321.py`), plus inline SVG QR code rendering.
- Payment flow supporting:
  - **Live `zecd` JSON-RPC mode** (`z_getaddressforaccount 0` + `listsinceblock` matching by `diversifier_index` and deduplicating `txid`).
  - **Manual testnet `txid` confirmation** with cross-invoice replay protection.
  - **Clearly labeled Demo/Simulation mode** so reviewers can verify the flow without running a node or spending real ZEC.
- **Overpay Inference API integration** (`overpay` Python SDK) + live Core Credits check + `$5.00` reload quote endpoint (`POST /api/v1/merchant_credits/load/zcash`), with a clearly labeled `demo_preview` fallback when `OVERPAY_TOKEN` is unset.
- **Hard session spend cap** (`SESSION_SPEND_CAP_USD`) that blocks further inference calls with HTTP `429` when reached.
- Automated `pytest` suite covering ZIP-321 encoding/limits, end-to-end payment/replay protection, privacy (prompt never stored in SQLite), and spend-cap enforcement.

---

## Zcash Integration & Privacy Architecture

- **Tools & Protocols:** ZIP-321 (`zcash:` payment URIs with base64url memos), optional `zecd` light-wallet JSON-RPC (`https://zecd.org`), Overpay Python SDK (`overpay`), Overpay Merchant Credits API.
- **Network:** Testnet by default (`ZCASH_NETWORK=testnet`). Supports live mainnet or testnet via `.env`.

### Guarantees vs. Trust Assumptions
- **Provided by Zcash:** Shielded transaction privacy (sender, amount, and memo remain encrypted on-chain when using shielded addresses) and settlement finality once confirmed.
- **Enforced by ZecDesk:** Ephemeral RAM-only prompt handling, SHA-256 commitment logging, duplicate-`txid` replay protection, per-invoice `diversifier_index` matching in `zecd` mode, and `SESSION_SPEND_CAP_USD` enforcement.
- **Depends on third parties / operator:** The server operator receives the prompt in memory to forward it to Overpay's Inference API; Overpay processes the inference request and manages prepaid Core credits; CoinGecko is optionally queried for ZEC/USD pricing.
- **Simulated when unconfigured:** Without `OVERPAY_TOKEN`, inference returns a clearly labeled `DEMO PREVIEW`. Without `ZCASH_RPC_URL`, payments can be tested with the clearly labeled `SIMULATION` button or manual testnet `txid` entry.

---

## Installation & Running

### Prerequisites
- Python 3.10+ (tested on Python 3.12.8 on Windows)

### Setup
```bash
git clone https://github.com/duesenbek/zecdesk.git
cd zecdesk
pip install -r requirements.txt
cp .env.example .env   # On Windows PowerShell: Copy-Item .env.example .env
```

### Configuration (`.env`)
Leave keys blank to run safely in demo/preview mode, or fill in your own credentials (never commit `.env`):
```env
OVERPAY_TOKEN=<your-overpay-developer-key>
OVERPAY_BASE_URL=https://overpay.com
OVERPAY_INFERENCE_LISTING_ID=7d695e95-6c9c-5a26-a685-57fec7f8bfad
SESSION_SPEND_CAP_USD=2.50
AUTO_RELOAD_THRESHOLD_CENTS=200
ZCASH_NETWORK=testnet
ZCASH_MERCHANT_ADDRESS=<your-testnet-or-mainnet-u1-address>
ZCASH_RPC_URL=
```

### Run the app
```bash
uvicorn app.main:app --reload --port 8000
```
Open `http://127.0.0.1:8000`.

---

## Testing

Run the automated test suite:
```bash
python -m pytest -v
```
Expected result: `3 passed` (covers ZIP-321 roundtrip and 512-byte limit, full create -> unpaid 402 -> pay -> duplicate txid 409 -> run -> replay 409 -> SQLite privacy check -> treasury P&L, and 429 spend-cap enforcement).

### Reproducing the core demo manually
1. Select a task (e.g., **Contract & Terms Red-Flag Audit**).
2. Click **Insert sample input** and **Generate ZIP-321 Invoice**.
3. Inspect the generated QR code, `zcash:` URI, memo tag, and prompt SHA-256 hash.
4. Click **Simulate Payment (Demo)** (or paste a testnet `txid`, or pay the fresh `zecd` address if configured).
5. Click **Run AI Task via Overpay** and review the returned output, revenue/cost/margin line, and **Prompt purged from RAM** badge.
6. Check the **Self-Funding Treasury Dashboard** below for updated P&L, self-funding ratio, and spend-cap meter.

---

## Limitations
- Prompts held in RAM are lost if the server restarts before a paid invoice runs.
- Live payment polling requires a running `zecd` light-wallet instance connected via `ZCASH_RPC_URL`.
- Automatic credit top-up (`sendtoaddress`) is exposed as a quote + allowance address workflow rather than unattended hot-wallet broadcasting, for safety during weekend testing.
- KZT prices are display conversions calculated in ZEC, not fiat KZT settlement.

---

## Existing Work, Licenses & AI Assistance
- All ZecDesk application code was created during Zcash Build Weekend (December 19–20, 2026).
- Third-party packages: FastAPI, Uvicorn, HTTPX, Pydantic, python-dotenv, `overpay`, `qrcode`, Pillow, pytest.
- Built with assistance from an AI coding agent (architecture, scaffolding, tests, and documentation); reviewed and tested locally.

---

## Submitted Version & Demo
- **Repository URL:** https://github.com/duesenbek/zecdesk
- **Demo Video (Telegram Submission topic):** `<ADD_TELEGRAM_VIDEO_LINK>`
- **Exact Commit Hash:** Provided in the official submission form (`git rev-parse HEAD`).
