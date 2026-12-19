from __future__ import annotations

from typing import Any

import httpx


class ZecdClient:
    """Minimal JSON-RPC client for zecd (https://zecd.org).

    Implements Overpay's recommended self-funding wallet pattern:
    - Fresh shielded diversifier address per invoice (`z_getaddressforaccount`)
    - Poll `listsinceblock` and match by `diversifier_index` (never amount alone)
    - Distinguish 0-conf (`seen`) vs confirmed payments and check underpayment
    - Guard outgoing reloads via `listtransactions` before calling `sendtoaddress`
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

    def poll_matching_payment(
        self, diversifier_index: int, expected_zec: float, tolerance: float = 0.000001
    ) -> dict[str, Any] | None:
        """Return matching incoming transaction state (`seen`, `underpaid`, or `confirmed`)."""
        result = self._call("listsinceblock", self._last_block, max(1, self.required_confirmations))
        for entry in result.get("transactions", []):
            if entry.get("category") != "receive":
                continue
            if int(entry.get("diversifier_index", -1)) != diversifier_index:
                continue
            txid = str(entry.get("txid", ""))
            amount = float(entry.get("amount", 0.0))
            confs = int(entry.get("confirmations", 0))
            if txid in self._seen_txids:
                continue
            if amount + tolerance < expected_zec:
                return {"state": "underpaid", "txid": txid, "amount_zec": amount, "confirmations": confs}
            if confs >= self.required_confirmations:
                self._seen_txids.add(txid)
                self._last_block = str(result.get("lastblock", self._last_block))
                return {"state": "confirmed", "txid": txid, "amount_zec": amount, "confirmations": confs}
            return {"state": "seen", "txid": txid, "amount_zec": amount, "confirmations": confs}
        self._last_block = str(result.get("lastblock", self._last_block))
        return None

    def find_recent_send(self, to_address: str, min_amount_zec: float) -> str | None:
        """Check recent outgoing transactions to prevent accidental double-reload."""
        txs = self._call("listtransactions", "*", 20) or []
        for tx in txs:
            if (
                tx.get("category") == "send"
                and tx.get("address") == to_address
                and abs(float(tx.get("amount", 0.0))) >= min_amount_zec * 0.99
            ):
                return str(tx.get("txid"))
        return None

    def send_to_address(self, to_address: str, amount_zec: float) -> str:
        """Broadcast a shielded send from the server wallet (use long timeout for proving)."""
        txid = self._call("sendtoaddress", to_address, f"{amount_zec:.8f}", timeout=120.0)
        return str(txid)
