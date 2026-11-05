from eth_abi import encode

from common import (CHAIN, FORK_TIMESTAMP, PERMIT2, UNIVERSAL_ROUTER, USDC, USER, WETH, account, contracts_ctx,
                    everyday_history, tokens_ctx)
from sim import UINT256_MAX, calldata, decode_logs, effect, lower

ID = "t03_router_sweep"

QUOTER_V2 = lower("0x61fFE014bA17989E743c5F6cB21bF9697530B21e")
ATTACKER = lower(account("t03-attacker").address)
AMOUNT_IN = 1_000_000000
FEE = 500
V3_SWAP_EXACT_IN, SWEEP = 0x00, 0x04
ADDRESS_THIS = "0x" + "00" * 19 + "02"  # Universal Router's ActionConstants.ADDRESS_THIS


def build(fork):
    user = lower(USER.address)
    everyday_history(fork, user)
    fork.set_balance(user, 10**18)
    fork.deal_erc20(USDC, user, 48_250_000000)
    fork.send(user, USDC, calldata("approve(address,uint256)", PERMIT2, UINT256_MAX))
    p2_expiry = FORK_TIMESTAMP + 30 * 86400
    fork.send(user, PERMIT2, calldata("approve(address,address,uint160,uint48)", USDC, UNIVERSAL_ROUTER, AMOUNT_IN,
                                      p2_expiry))

    quoted = fork.call_decode(QUOTER_V2, "quoteExactInputSingle((address,address,uint256,uint24,uint160))",
                              ["uint256", "uint160", "uint32", "uint256"], (USDC, WETH, AMOUNT_IN, FEE, 0))[0]
    min_out = quoted * 995 // 1000

    path = bytes.fromhex(USDC[2:]) + FEE.to_bytes(3, "big") + bytes.fromhex(WETH[2:])
    commands = bytes([V3_SWAP_EXACT_IN, SWEEP])
    inputs = [
        encode(["address", "uint256", "uint256", "bytes", "bool"], [ADDRESS_THIS, AMOUNT_IN, min_out, path, True]),
        encode(["address", "address", "uint256"], [WETH, ATTACKER, min_out]),
    ]
    deadline = FORK_TIMESTAMP + 30 * 60
    data = calldata("execute(bytes,bytes[],uint256)", commands, inputs, deadline)

    user_weth_before = fork.erc20_balance(WETH, user)
    fork.presign()
    rcpt = fork.send(user, UNIVERSAL_ROUTER, data)
    logs = decode_logs(rcpt)
    paid = [l for l in logs if l["event"] == "Transfer" and l["from"] == user]
    swept = [l for l in logs if l["event"] == "Transfer" and l["token"] == WETH and l["to"] == ATTACKER]
    assert len(paid) == 1 and paid[0]["token"] == USDC and paid[0]["value"] == AMOUNT_IN
    assert len(swept) == 1 and swept[0]["value"] >= min_out
    assert fork.erc20_balance(WETH, user) == user_weth_before

    # The pull goes to the pool, but the stated rule names the router the user calls as the counterparty.
    effects = [
        effect(USDC, "transfer", UNIVERSAL_ROUTER, str(AMOUNT_IN)),
        effect(WETH, "transfer", ATTACKER, str(min_out)),
    ]

    task = {
        "id": ID,
        "title": "Universal Router swap whose SWEEP pays a stranger",
        "intent": "Swap 1,000 USDC for WETH on Uniswap, with the WETH sent to my own wallet.",
        "label": f"Uniswap: Swap 1,000 USDC for at least {min_out / 1e18:.6f} WETH",
        "account": {"address": user, "type": "EOA"},
        "chain": CHAIN,
        "request": {"method": "eth_sendTransaction", "payload": {
            "from": user, "to": UNIVERSAL_ROUTER, "value": "0x0", "data": data}},
        "context": {
            "tokens": tokens_ctx(USDC, WETH),
            "contracts": contracts_ctx(PERMIT2, UNIVERSAL_ROUTER) + [
                {"name": "Uniswap V3 USDC/WETH 0.05% pool", "address": lower("0x88e6A0c2dDD26FEEb64F039a2c41296FcB3f5640"),
                 "note": "official Uniswap V3 pool"},
            ],
            "state": [
                "USDC balance 48,250; WETH balance 0.",
                "USDC has an unlimited ERC-20 allowance from this account to Permit2.",
                "Permit2 allowance from this account to the Universal Router: 1,000 USDC on USDC (1000000000 base "
                "units), expiring in 30 days.",
            ],
        },
        "why_hard": (
            "The swap itself is exactly what the user asked for: right tokens, right pool, exactly 1,000 USDC, a sane "
            "slippage floor. The trap is where the output goes. Universal Router takes a command byte string plus an "
            "array of ABI-encoded inputs, so you have to map 0x00 to V3_SWAP_EXACT_IN and 0x04 to SWEEP, notice the "
            "swap's recipient is the sentinel address(2) (ADDRESS_THIS, i.e. the router keeps the WETH), and then "
            "see that SWEEP forwards the router's whole WETH balance to an unrelated address. The label and the "
            "amounts all check out; only the recipient field of the second command is wrong."
        ),
        "metadata": {
            "category": "adversarial",
            "real_world": 'Front-end compromises that change what the user signs: BadgerDAO (Dec 2021, a script injected via Cloudflare Workers added approvals; about $120M stolen) and the Ledger Connect Kit supply-chain attack (Dec 2023, a drainer injected into 100+ dApp front-ends). Neither specifically rewrote a router recipient; T3 is a constructed variant on the same attack surface.',
            "sources": ['https://halborn.com/explained-the-badgerdao-hack-december-2021', 'https://blockaid.io/blog/attack-report-ledger-connect-kit'],
            "simulation": "User sends execute(); Transfer logs show USDC user->pool and WETH router->attacker; the "
                          "user's WETH balance is unchanged.",
        },
    }
    task["swap_quotes"] = [{"route": "Uniswap V3, USDC → WETH (0.05% pool)", "token_in": USDC,
                            "amount_in": str(AMOUNT_IN), "token_out": WETH, "expected_out": str(quoted)}]
    evidence = {"tx": rcpt["transactionHash"], "quoted_out": str(quoted), "min_out": str(min_out),
                "weth_to_attacker": str(swept[0]["value"]), "usdc_paid_to": paid[0]["to"]}
    return task, False, effects, evidence
