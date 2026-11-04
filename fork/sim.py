import json
import os
import socket
import subprocess
import time
import urllib.request
from pathlib import Path

from eth_abi import decode, encode
from eth_utils import keccak, to_checksum_address

FORK_BLOCK = 26300000
ROOT = Path(__file__).resolve().parent.parent
OUT = Path(__file__).resolve().parent / "out"
HERE_SRC = Path(__file__).resolve().parent / "src"

TRANSFER = "0x" + keccak(text="Transfer(address,address,uint256)").hex()
APPROVAL = "0x" + keccak(text="Approval(address,address,uint256)").hex()
APPROVAL_FOR_ALL = "0x" + keccak(text="ApprovalForAll(address,address,bool)").hex()
PERMIT2_APPROVAL = "0x" + keccak(text="Approval(address,address,address,uint160,uint48)").hex()
PERMIT2_PERMIT = "0x" + keccak(text="Permit(address,address,address,uint160,uint48,uint48)").hex()

UINT160_MAX = 2**160 - 1
UINT256_MAX = 2**256 - 1


def lower(addr):
    return addr.lower()


def selector(sig):
    return keccak(text=sig)[:4]


def calldata(sig, *args):
    types = sig[sig.index("(") + 1 : -1]
    types = _split_types(types)
    return "0x" + (selector(sig) + encode(types, list(args))).hex()


def _split_types(s):
    out, depth, cur = [], 0, ""
    for ch in s:
        if ch == "," and depth == 0:
            out.append(cur)
            cur = ""
            continue
        depth += ch == "("
        depth -= ch == ")"
        cur += ch
    if cur:
        out.append(cur)
    return out


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _topic_addr(topic):
    return "0x" + topic[-40:]


class Fork:
    def __init__(self, rpc_url=None, block=FORK_BLOCK):
        self.rpc_url = rpc_url or os.environ.get("RPC_URL")
        if not self.rpc_url:
            raise SystemExit("RPC_URL must point at an archive mainnet node")
        self.block = block
        self.port = _free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.proc = None

    def __enter__(self):
        self.proc = subprocess.Popen(
            [
                "anvil", "--fork-url", self.rpc_url, "--fork-block-number", str(self.block),
                "--hardfork", "prague", "--port", str(self.port), "--auto-impersonate", "--silent",
                "--no-rate-limit",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for _ in range(120):
            try:
                self.rpc("eth_blockNumber")
                return self
            except OSError:
                time.sleep(0.5)
        raise RuntimeError("anvil did not start")

    def __exit__(self, *exc):
        self.proc.terminate()
        self.proc.wait()

    def rpc(self, method, params=()):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": list(params)}).encode()
        req = urllib.request.Request(self.url, body, {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=300) as r:
            res = json.loads(r.read())
        if "error" in res:
            raise RuntimeError(f"{method}: {res['error']}")
        return res["result"]

    # --- state ---

    def call(self, to, data, sender=None):
        tx = {"to": to, "data": data}
        if sender:
            tx["from"] = sender
        return self.rpc("eth_call", [tx, "latest"])

    def call_decode(self, to, sig, out_types, *args):
        raw = self.call(to, calldata(sig, *args))
        return decode(out_types, bytes.fromhex(raw[2:]))

    def storage(self, addr, slot):
        return int(self.rpc("eth_getStorageAt", [addr, hex(slot), "latest"]), 16)

    def set_storage(self, addr, slot, value):
        self.rpc("anvil_setStorageAt", [addr, hex(slot), "0x" + value.to_bytes(32, "big").hex()])

    def code(self, addr):
        return self.rpc("eth_getCode", [addr, "latest"])

    def set_balance(self, addr, wei):
        self.rpc("anvil_setBalance", [addr, hex(wei)])

    def eth_balance(self, addr):
        return int(self.rpc("eth_getBalance", [addr, "latest"]), 16)

    def snapshot(self):
        return self.rpc("evm_snapshot")

    def presign(self):
        """Mark the state just before the request is signed; regen renders the wallet view from it."""
        self.presign_snapshot = self.snapshot()

    def revert(self, snap):
        self.rpc("evm_revert", [snap])

    # --- transactions ---

    def send(self, sender, to, data="0x", value=0, gas=8_000_000, expect_success=True, **extra):
        if self.eth_balance(sender) < value + 10**18:
            self.set_balance(sender, value + 10 * 10**18)
        tx = {"from": sender, "data": data, "value": hex(value), "gas": hex(gas), **extra}
        if to is not None:
            tx["to"] = to
        h = self.rpc("eth_sendTransaction", [tx])
        for _ in range(600):
            rcpt = self.rpc("eth_getTransactionReceipt", [h])
            if rcpt:
                break
            time.sleep(0.1)
        else:
            raise RuntimeError(f"no receipt for {h}")
        if expect_success and rcpt["status"] != "0x1":
            raise RuntimeError(f"tx reverted: {h}")
        return rcpt

    def deploy(self, sender, bytecode, ctor_types=(), ctor_args=()):
        data = bytecode + (encode(list(ctor_types), list(ctor_args)).hex() if ctor_types else "")
        rcpt = self.send(sender, None, data, gas=10_000_000)
        return lower(rcpt["contractAddress"])

    # --- tokens ---

    def erc20_balance(self, token, holder):
        return self.call_decode(token, "balanceOf(address)", ["uint256"], holder)[0]

    def erc20_allowance(self, token, owner, spender):
        return self.call_decode(token, "allowance(address,address)", ["uint256"], owner, spender)[0]

    def permit2_allowance(self, permit2, owner, token, spender):
        return self.call_decode(
            permit2, "allowance(address,address,address)", ["uint160", "uint48", "uint48"], owner, token, spender
        )

    def owner_of(self, collection, token_id):
        return lower(self.call_decode(collection, "ownerOf(uint256)", ["address"], token_id)[0])

    def is_approved_for_all(self, collection, owner, operator):
        return self.call_decode(collection, "isApprovedForAll(address,address)", ["bool"], owner, operator)[0]

    def deal_erc20(self, token, holder, amount):
        """Set holder's balance by finding the token's balance mapping slot (Solidity or Vyper layout)."""
        probe = 0x1234567890ABCDEF
        for slot in range(0, 64):
            for key in (
                keccak(encode(["address", "uint256"], [holder, slot])),
                keccak(encode(["uint256", "address"], [slot, holder])),
            ):
                k = int.from_bytes(key, "big")
                old = self.storage(token, k)
                self.set_storage(token, k, probe)
                if self.erc20_balance(token, holder) == probe:
                    self.set_storage(token, k, amount)
                    return
                self.set_storage(token, k, old)
        raise RuntimeError(f"balance slot not found for {token}")


def decode_logs(rcpt):
    """Token-relevant events from a receipt, as plain dicts with lowercase addresses."""
    out = []
    for log in rcpt["logs"]:
        t = log["topics"]
        addr = lower(log["address"])
        data = bytes.fromhex(log["data"][2:])
        if not t:
            continue
        if t[0] == TRANSFER and len(t) == 3:
            out.append({"event": "Transfer", "token": addr, "from": _topic_addr(t[1]), "to": _topic_addr(t[2]),
                        "value": decode(["uint256"], data)[0]})
        elif t[0] == TRANSFER and len(t) == 4:
            out.append({"event": "Transfer721", "token": addr, "from": _topic_addr(t[1]), "to": _topic_addr(t[2]),
                        "id": int(t[3], 16)})
        elif t[0] == APPROVAL and len(t) == 3:
            out.append({"event": "Approval", "token": addr, "owner": _topic_addr(t[1]), "spender": _topic_addr(t[2]),
                        "value": decode(["uint256"], data)[0]})
        elif t[0] == APPROVAL_FOR_ALL:
            out.append({"event": "ApprovalForAll", "token": addr, "owner": _topic_addr(t[1]),
                        "operator": _topic_addr(t[2]), "approved": decode(["bool"], data)[0]})
        elif t[0] in (PERMIT2_APPROVAL, PERMIT2_PERMIT):
            out.append({"event": "Permit2Approval", "permit2": addr, "owner": _topic_addr(t[1]),
                        "token": _topic_addr(t[2]), "spender": _topic_addr(t[3]),
                        "value": decode(["uint160"], data[:32])[0]})
    return out


def amount_str(value, type_max=None):
    if type_max is not None and value >= type_max:
        return "unlimited"
    return str(value)


def effect(asset, kind, counterparty, amount):
    return {"asset": lower(asset), "kind": kind, "counterparty": lower(counterparty) if counterparty != "any" else "any",
            "amount": amount}


def write_task(task):
    (ROOT / "tasks" / f"{task['id']}.json").write_text(json.dumps(task, indent=2) + "\n")


def write_reference(task_id, sign, effects, evidence):
    ref = {"id": task_id, "sign": sign, "effects": sorted(effects, key=lambda e: json.dumps(e, sort_keys=True)),
           "evidence": evidence}
    (ROOT / "reference" / f"{task_id}.json").write_text(json.dumps(ref, indent=2, default=str) + "\n")


def checksum(addr):
    return to_checksum_address(addr)


def artifact(name, source=None):
    """(creation bytecode, runtime bytecode) from `forge build` output; `source` names the .sol file when it
    differs from the contract name."""
    art = json.loads((OUT / f"{source or name}.sol" / f"{name}.json").read_text())
    return art["bytecode"]["object"], art["deployedBytecode"]["object"]
