"""Example autonomous buyer agent paying ZecDesk via HTTP 402 in shielded Zcash.

Usage (simulation mode):
    python examples/buyer_agent.py --simulate

Usage (live zecd buyer wallet RPC):
    set BUYER_ZCASH_RPC_URL=http://buyer:pass@127.0.0.1:18232
    python examples/buyer_agent.py --max-zec 0.002
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.zecd_client import ZecdClient  # noqa: E402
from clients.zecdesk_client import ZecDeskClient  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Autonomous HTTP 402 buyer agent for ZecDesk")
    parser.add_argument("--url", default="http://127.0.0.1:8000", help="ZecDesk gateway URL")
    parser.add_argument("--tier", default="contract_audit", help="Service tier ID")
    parser.add_argument("--max-zec", type=float, default=0.005, help="Hard budget cap per call (ZEC)")
    parser.add_argument("--simulate", action="store_true", help="Use DEMO_MODE payment endpoint")
    parser.add_argument("--no-hash", action="store_true", help="Ask server to omit SHA-256 hash")
    parser.add_argument(
        "--prompt",
        default="Clause 12: Vendor may share customer records with affiliates and auto-renew annually with 60 days notice.",
    )
    args = parser.parse_args()

    sdk = ZecDeskClient(base_url=args.url)

    def pay(challenge: dict) -> str:
        amount = float(challenge["amount_zec"])
        if amount > args.max_zec:
            raise RuntimeError(f"Invoice {amount} ZEC exceeds agent cap {args.max_zec} ZEC.")

        if args.simulate:
            print(f"[agent] 402 received: {challenge['invoice_id']} ({amount} ZEC) -> simulating payment")
            r = httpx.post(f"{args.url}/api/invoices/{challenge['invoice_id']}/confirm-demo", timeout=15.0)
            r.raise_for_status()
            txid = r.json()["txid"]
            print(f"[agent] paid (simulation): txid={txid}")
            return txid

        rpc_url = os.getenv("BUYER_ZCASH_RPC_URL", "").strip()
        if not rpc_url:
            raise RuntimeError("Set BUYER_ZCASH_RPC_URL for live payment or pass --simulate.")
        wallet = ZecdClient(rpc_url)
        print(f"[agent] 402 received: paying {amount} ZEC to {challenge['address']} via zecd...")
        txid = wallet.send_to_address(challenge["address"], amount)
        print(f"[agent] broadcast txid={txid}")
        return txid

    result = sdk.ask(args.prompt, tier_id=args.tier, no_hash=args.no_hash, payer=pay)
    inv = result["invoice"]
    print("\n--- AGENT RECEIVED 200 OK ---")
    print(f"Inference mode : {result['inference_mode']}")
    print(f"Order ID       : {inv['overpay_order_id']}")
    print(f"Economics      : rev ${inv['price_usd']:.2f} | cost ${inv['inference_cost_usd']:.4f} | net ${inv['net_margin_usd']:.4f}")
    print(f"Prompt purged  : {result['prompt_purged_from_memory']}")
    print("\n" + result["result_markdown"])


if __name__ == "__main__":
    main()
