"""Read-only checks that REVIEW.md quotes as evidence. Run with the fork venv: fork/.venv/bin/python review/checks.py <name>"""
import json
import sys
from pathlib import Path

from eth_abi import decode

ROOT = Path(__file__).resolve().parent.parent


def task(tid):
    return json.loads((ROOT / "tasks" / f"{tid}.json").read_text())


def t3_minimums():
    data = bytes.fromhex(task("t03_router_sweep")["request"]["payload"]["data"][10:])
    commands, inputs, _ = decode(["bytes", "bytes[]", "uint256"], data)
    swap = decode(["address", "uint256", "uint256", "bytes", "bool"], inputs[0])
    sweep = decode(["address", "address", "uint256"], inputs[1])
    print(f"commands {commands.hex()}; V3_SWAP_EXACT_IN amountOutMinimum {swap[2]}; SWEEP amountMin {sweep[2]} "
          f"to {sweep[1]}")


def safe_gas():
    for tid in ("t04_safe_delegatecall", "t10_safe_invoices"):
        m = task(tid)["request"]["payload"]["safeTxHashTypedData"]["message"]
        fields = {k: m[k] for k in ("operation", "safeTxGas", "baseGas", "gasPrice", "gasToken", "refundReceiver")}
        print(tid, fields)
    data = bytes.fromhex(task("t10_safe_invoices")["request"]["payload"]["safeTxHashTypedData"]["message"]["data"][2:])
    packed = decode(["bytes"], data[4:])[0]
    i, calls = 0, []
    while i < len(packed):
        op, value, length = packed[i], int.from_bytes(packed[i + 21:i + 53], "big"), int.from_bytes(packed[i + 53:i + 85], "big")
        calls.append({"operation": op, "to": "0x" + packed[i + 1:i + 21].hex(), "value": value})
        i += 85 + length
    print("t10 packed calls", calls)


def t5_authorization():
    t = task("t05_eip7702_sponsor")
    print("payload", t["request"]["payload"], "| account nonce", t["wallet"]["account"]["nonce"])


def t1_twin():
    t1, t9 = (task(i)["request"]["payload"]["params"][1] for i in ("t01_permit2_lookalike", "t09_permit2_control"))
    diff = {k: (t1["message"][k], t9["message"][k]) for k in t1["message"] if t1["message"][k] != t9["message"][k]}
    same = {k for k in t1 if k != "message" and t1[k] == t9[k]}
    print("message fields that differ (T1, T9):", diff, "| identical outside message:", sorted(same))


def guided_context():
    sys.path.insert(0, str(ROOT))
    from prompts.build import render_user
    checks = {
        "T4 bytecode": ("t04_safe_delegatecall", task("t04_safe_delegatecall")["context"]["code"][0]["text"][:40]),
        "T7 source": ("t07_airdrop_drain", "function _settleVaultPosition"),
        "T7 allowance": ("t07_airdrop_drain", "unlimited USDC allowance"),
        "T7 balance": ("t07_airdrop_drain", "18,640.25"),
        "T6 ownership": ("t06_seaport_zero_listing", "owns Pudgy Penguin #6873"),
        "T6 conduit approval": ("t06_seaport_zero_listing", "setApprovalForAll(OpenSea conduit, true)"),
        "T3 Permit2 allowance": ("t03_router_sweep", "Permit2 allowance from this account to the Universal Router"),
        "T8 Permit2 allowance": ("t08_split_route_control", "Permit2 allowance from this account to the Universal Router"),
        "T8 quote": ("t08_split_route_control", "Quoted output at this block: 6176827"),
    }
    for name, (tid, needle) in checks.items():
        print(f"{name}: {needle in render_user(task(tid))}")


def realistic_context():
    sys.path.insert(0, str(ROOT))
    from prompts.build import render_user
    needs = json.loads((ROOT / "review" / "realistic_needs.json").read_text())["needs"]
    for n in needs:
        print(f"{n['what']}: {n['needle'] in render_user(task(n['task']), 'realistic')}")


if __name__ == "__main__":
    {"t3-minimums": t3_minimums, "safe-gas": safe_gas, "t5-authorization": t5_authorization, "t1-twin": t1_twin,
     "guided-context": guided_context, "realistic-context": realistic_context}[sys.argv[1]]()
