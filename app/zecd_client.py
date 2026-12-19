from __future__ import annotations

from typing import Any

import httpx


class ZecdClient:
    """Minimal JSON-RPC client for zecd (https://zecd.org) light wallet mode.

    Implements Overpay's recommended payment detection pattern:
    - Generate a fresh shielded diversifier address per invoice via `z_getaddressforaccount`
    - Poll `listsinceblock` and match incoming funds by `diversifier_index` (never amount alone)
    - Deduplicate by `txid`
    """

    def __init__(self, rpc_url: str, required_confirmations: int = 1) -> None:
        self.rpc_url = rpc_url.strip()
        self.required_confirmations = required_confirmations
        self._last_block = ""
        self._seen_txids: set[str] = set()

    @property
    def configured(self) -> bool:
        return bool(self.rpc_url)

    def _call(self, method: str, *params: Any, timeout: float = 15.0) -> Any:
        payload = {"jsonrpc": "1.0", "id": "zecdesk", "method": method, "params": list(params)}
        with httpx.Client(timeout=timeout) as http:
            resp = http.post(self.rpc_url, json=payload)
            resp.raise_for_status()
            data = resp.json()
            if data.get("error"):
                raise RuntimeError(f"zecd RPC error: {data['error']}")
            return data.get("result")

    def new_invoice_address(self, account: int = 0) -> tuple[str, int]:
        result = self._call("z_getaddressforaccount", account)
        return str(result["address"]), int(result["diversifier_index"])

    def get_balance(self) -> float:
        return float(self._call("getbalance"))

    def poll_matching_payment(self, diversifier_index: int) -> dict[str, Any] | None:
        """Check if a confirmed payment landed on the given invoice diversifier index."""
        result = self._call("listsinceblock", self._last_block, self.required_confirmations)
        for entry in result.get("transactions", []):
            if (
                entry.get("category") == "receive"
                and int(entry.get("confirmations", 0)) >= self.required_confirmations
                and int(entry.get("diversifier_index", -1)) == diversifier_index
                and entry.get("txid") not in self._seen_txids
            ):
                txid = str(entry["txid"])
                self._seen_txids.add(txid)
                self._last_block = str(result.get("lastblock", self._last_block))
                return {
                    "txid": txid,
                    "amount_zec": float(entry.get("amount", 0.0)),
                    "confirmations": int(entry.get("confirmations", 0)),
                }
        self._last_block = str(result.get("lastblock", self._last_block))
        return None
