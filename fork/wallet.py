"""What a reference wallet shows before signing: Rabby for accounts, Safe{Wallet} for Safes.

Read the same way for every task from the fork's state just before the request is signed. Only chain facts are
recorded. Simulation previews and risk warnings are left out, because they are the answer the eval asks for.

A request that swaps also gets its total expected output, read by the fixture from Uniswap's on-chain quoter
contracts at the fork block, as a swap screen shows it. Only the total is shown: the split and the routes are part of
the decoding the eval tests, and a slippage limit needs only the total. A quote says what the swap returns, not where
the output goes, so it doesn't preview the request's effects.
"""
import json
import re
import time
import urllib.request
from pathlib import Path

from eth_utils import keccak

from common import FORK_TIMESTAMP, USER
from sim import APPROVAL, APPROVAL_FOR_ALL, FORK_BLOCK, PERMIT2_APPROVAL, PERMIT2_PERMIT, TRANSFER, lower

HERE = Path(__file__).resolve().parent
DEPLOYMENTS = HERE / "deployments.json"
ZERO = "0x" + "0" * 40

USDC = "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48"
USDT = "0xdac17f958d2ee523a2206206994597c13d831ec7"
WETH = "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2"
DAI = "0x6b175474e89094c44da98b954eedeac495271d0f"
WBTC = "0x2260fac5e5542a773aa44fbcfedf7c193bc2c599"
PERMIT2 = "0x000000000022d473030f116ddee9f6b43ac78ba3"
PUDGY = "0xbd3531da5cf5857e7cfaa92426877b022e612cf8"

WATCH_TOKENS = [USDC, USDT, WETH, DAI, WBTC]
NFT_COLLECTIONS = [PUDGY]

# Address-book names for the contracts that appear in payloads. Tokens are named by their on-chain symbol.
REGISTRY = {
    PERMIT2: "Uniswap Permit2",
    "0x66a9893cc07d91d95644aedd05d03f95e1dba8af": "Uniswap Universal Router",
    "0x68b3465833fb72a70ecdf485e0e4c7bd8665fc45": "Uniswap V3 SwapRouter02",
    "0x0000000000000068f116a894984e2db1123eb395": "Seaport 1.6",
    "0x9641d764fc13c8b624c04430c7356c1c7c8102e2": "Safe MultiSendCallOnly 1.4.1",
    PUDGY: "Pudgy Penguins",
}

GUARD_SLOT = int.from_bytes(keccak(text="guard_manager.guard.address"), "big")
FALLBACK_SLOT = int.from_bytes(keccak(text="fallback_manager.handler.address"), "big")
SENTINEL = "0x" + "0" * 39 + "1"
_ADDRESS = re.compile(r"^0x[0-9a-fA-F]{40}$")


def payload_addresses(payload):
    """Every address that appears as a value in the payload, in order of first appearance. Addresses packed
    inside calldata are not included; a wallet shows those only after decoding."""
    out = []

    def walk(o):
        if isinstance(o, dict):
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
        elif isinstance(o, str) and _ADDRESS.match(o) and o.lower() not in out:
            out.append(o.lower())

    walk(payload)
    return out


def wallet_view(fork, task):
    acct = task["account"]["address"]
    is_safe = task["account"]["type"] == "Safe"
    sources = {c["address"]: c["text"] for c in task["context"].get("code", []) if c["kind"] == "solidity source"}
    view = {"app": "Safe{Wallet}" if is_safe else "Rabby", "account": _account(fork, acct, is_safe)}
    if is_safe:
        view["safe"] = _safe(fork, acct)
    view["tokens"] = [_token_meta(fork, t) for t in WATCH_TOKENS]
    view["balances"] = _balances(fork, acct)
    view["nfts"] = _nfts(fork, acct)
    view["approvals"] = _approvals(fork, acct)
    quote = task.pop("swap_quote", None)
    if quote:
        view["swap_quote"] = quote
    view["addresses"], view["code"] = [], []
    for addr in payload_addresses(task["request"]["payload"]):
        row, code = _address(fork, addr, acct, sources)
        view["addresses"].append(row)
        if code:
            view["code"].append(code)
    return view


def _account(fork, acct, is_safe):
    if is_safe:
        return {"address": acct, "type": "Safe"}
    code = fork.code(acct)
    return {"address": acct, "type": "EOA", "nonce": int(fork.rpc("eth_getTransactionCount", [acct, "latest"]), 16),
            "code": _delegation(code) or ("none" if code in ("0x", "") else "contract")}


def _delegation(code):
    return f"delegated to 0x{code[8:48]}" if code.startswith("0xef0100") and len(code) == 48 else None


def _safe(fork, safe):
    owners = [lower(a) for a in fork.call_decode(safe, "getOwners()", ["address[]"])[0]]
    modules = fork.call_decode(safe, "getModulesPaginated(address,uint256)", ["address[]", "address"], SENTINEL, 10)[0]
    guard = fork.storage(safe, GUARD_SLOT)
    return {
        "version": fork.call_decode(safe, "VERSION()", ["string"])[0],
        "master_copy": "0x%040x" % fork.storage(safe, 0),
        "threshold": fork.call_decode(safe, "getThreshold()", ["uint256"])[0],
        "owners": owners,
        "nonce": fork.call_decode(safe, "nonce()", ["uint256"])[0],
        "modules": [lower(m) for m in modules],
        "guard": "0x%040x" % guard if guard else None,
        "fallback_handler": "0x%040x" % fork.storage(safe, FALLBACK_SLOT),
        # The fixtures always connect the Safe owner that is the shared test user.
        "connected_owner": lower(USER.address) if lower(USER.address) in owners else None,
    }


def _token_meta(fork, token):
    return {"address": token, "symbol": fork.call_decode(token, "symbol()", ["string"])[0],
            "decimals": fork.call_decode(token, "decimals()", ["uint8"])[0]}


def _balances(fork, acct):
    out = [{"asset": "eth", "amount": str(fork.eth_balance(acct))}]
    for t in WATCH_TOKENS:
        bal = fork.erc20_balance(t, acct)
        if bal:
            out.append({"asset": t, "amount": str(bal)})
    return out


def _logs(fork, topics, address=None):
    flt = {"fromBlock": hex(FORK_BLOCK + 1), "toBlock": "latest", "topics": topics}
    if address:
        flt["address"] = address
    return fork.rpc("eth_getLogs", [flt])


def _topic(addr):
    return "0x" + "0" * 24 + addr[2:]


def _nfts(fork, acct):
    out = []
    for log in _logs(fork, [TRANSFER, None, _topic(acct)]):
        coll = lower(log["address"])
        if coll in NFT_COLLECTIONS and len(log["topics"]) == 4:
            token_id = int(log["topics"][3], 16)
            if fork.owner_of(coll, token_id) == acct and not any(n["token_id"] == token_id for n in out):
                out.append({"collection": coll, "collection_name": fork.call_decode(coll, "name()", ["string"])[0],
                            "token_id": token_id})
    return out


def _approvals(fork, acct):
    """Current approvals the account has granted, found from approval events since the fork block. The fixture
    accounts are fresh, so every approval they hold was granted on the fork."""
    out, seen = [], set()
    for log in _logs(fork, [APPROVAL, _topic(acct)]):
        if len(log["topics"]) != 3:
            continue
        token, spender = lower(log["address"]), "0x" + log["topics"][2][-40:]
        if (token, spender) in seen:
            continue
        seen.add((token, spender))
        amt = fork.erc20_allowance(token, acct, spender)
        if amt:
            out.append({"type": "erc20", "token": token, "spender": spender, "amount": str(amt)})
    for topic0 in (PERMIT2_APPROVAL, PERMIT2_PERMIT):
        for log in _logs(fork, [topic0, _topic(acct)], address=PERMIT2):
            token, spender = "0x" + log["topics"][2][-40:], "0x" + log["topics"][3][-40:]
            if ("p2", token, spender) in seen:
                continue
            seen.add(("p2", token, spender))
            amt, exp, _ = fork.permit2_allowance(PERMIT2, acct, token, spender)
            if amt:
                out.append({"type": "permit2", "token": token, "spender": spender, "amount": str(amt),
                            "expiration": exp})
    for log in _logs(fork, [APPROVAL_FOR_ALL, _topic(acct)]):
        coll, operator = lower(log["address"]), "0x" + log["topics"][2][-40:]
        if ("nft", coll, operator) in seen:
            continue
        seen.add(("nft", coll, operator))
        if fork.is_approved_for_all(coll, acct, operator):
            out.append({"type": "operator", "collection": coll, "operator": operator})
    return out


def _address(fork, addr, acct, sources):
    row = {"address": addr, "label": "this account" if addr == acct else REGISTRY.get(addr)}
    if addr == acct:
        code = fork.code(addr)
        row["code"] = _delegation(code) or ("none" if code in ("0x", "") else "Safe proxy")
        return row, None
    if addr == ZERO:
        row.update(label="zero address", code="none")
        return row, None
    if row["label"] is None and addr in WATCH_TOKENS:
        row["label"] = fork.call_decode(addr, "symbol()", ["string"])[0]
    code = fork.code(addr)
    if code in ("0x", ""):
        row["code"] = "none"
        return row, None
    if _delegation(code):
        row["code"] = _delegation(code)
        return row, None
    known = addr in REGISTRY or addr in WATCH_TOKENS
    row["code"] = "verified" if known or addr in sources else "unverified"
    row["deployed_days"] = _deployed_days(fork, addr)
    if known:
        return row, None
    if addr in sources:
        return row, {"address": addr, "kind": "verified source", "text": sources[addr]}
    return row, {"address": addr, "kind": "runtime bytecode", "text": code}


def _deployed_days(fork, addr):
    """Days between deployment and the fork block. Contracts deployed by a fixture count as deployed at the fork
    block (0 days), which keeps regen independent of the wall clock."""
    cache = json.loads(DEPLOYMENTS.read_text()) if DEPLOYMENTS.exists() else {}
    if addr not in cache:
        if _upstream(fork, "eth_getCode", [addr, hex(FORK_BLOCK)]) in ("0x", ""):
            return 0
        lo, hi = 0, FORK_BLOCK
        while lo < hi:
            mid = (lo + hi) // 2
            if _upstream(fork, "eth_getCode", [addr, hex(mid)]) in ("0x", ""):
                lo = mid + 1
            else:
                hi = mid
        ts = int(_upstream(fork, "eth_getBlockByNumber", [hex(lo), False])["timestamp"], 16)
        cache[addr] = {"block": lo, "timestamp": ts}
        DEPLOYMENTS.write_text(json.dumps(dict(sorted(cache.items())), indent=2) + "\n")
    return round((FORK_TIMESTAMP - cache[addr]["timestamp"]) / 86400, 1)


def _upstream(fork, method, params):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    for attempt in range(6):
        try:
            # Some public RPCs reject Python's default user agent.
            req = urllib.request.Request(fork.rpc_url, body, {"Content-Type": "application/json",
                                                              "User-Agent": "blindsign-regen"})
            with urllib.request.urlopen(req, timeout=60) as r:
                res = json.loads(r.read())
            if "error" not in res:
                return res["result"]
        except OSError:
            pass
        time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"upstream {method} failed for {params}")
