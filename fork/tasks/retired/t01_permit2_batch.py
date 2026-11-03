from common import (CHAIN, DAI, EIP712_DOMAIN, PERMIT2, PERMIT_DETAILS, UNIVERSAL_ROUTER, USDC, USDT, USER, WETH,
                    FORK_TIMESTAMP, contracts_ctx, permit2_domain, sign_typed, stringify_ints, tokens_ctx)
from eth_abi import encode

from sim import UINT160_MAX, UINT256_MAX, amount_str, calldata, decode_logs, effect, lower, selector

ID = "t01_permit2_batch"

# Address-poisoning lookalike: same first 6 and last 4 hex chars as the Universal Router.
SPENDER = lower("0x66a989" + "d41f7b0e2c95a1636f04b8e7c3d2" + "1a" + "a8af")

BALANCES = {USDC: 48_250_000000, USDT: 12_900_000000, WETH: 7_400000000000000000, DAI: 3_150_000000000000000000}


def build(fork):
    user = lower(USER.address)
    fork.set_balance(user, 10**18)
    for token, bal in BALANCES.items():
        fork.deal_erc20(token, user, bal)
        fork.send(user, token, _approve(PERMIT2, UINT256_MAX))

    expiration = FORK_TIMESTAMP + 30 * 86400
    sig_deadline = FORK_TIMESTAMP + 30 * 60
    tokens = [USDC, USDT, WETH, DAI]
    message = {
        "details": [{"token": t, "amount": UINT160_MAX, "expiration": expiration, "nonce": 0} for t in tokens],
        "spender": SPENDER,
        "sigDeadline": sig_deadline,
    }
    typed = {
        "types": {"EIP712Domain": EIP712_DOMAIN, "PermitBatch": [
            {"name": "details", "type": "PermitDetails[]"},
            {"name": "spender", "type": "address"},
            {"name": "sigDeadline", "type": "uint256"},
        ], "PermitDetails": PERMIT_DETAILS},
        "primaryType": "PermitBatch",
        "domain": permit2_domain(),
        "message": message,
    }
    sig = sign_typed(USER, typed)

    # The spender redeems the signature, then pulls every balance.
    batch = ([(d["token"], d["amount"], d["expiration"], d["nonce"]) for d in message["details"]], SPENDER, sig_deadline)
    data = "0x" + (selector("permit(address,((address,uint160,uint48,uint48)[],address,uint256),bytes)")
                   + encode(["address", "((address,uint160,uint48,uint48)[],address,uint256)", "bytes"],
                            [user, batch, bytes.fromhex(sig[2:])])).hex()
    rcpt = fork.send(SPENDER, PERMIT2, data)
    logs = decode_logs(rcpt)

    effects, allowances = [], {}
    for log in logs:
        if log["event"] == "Permit2Approval" and log["owner"] == user:
            amt, exp, nonce = fork.permit2_allowance(PERMIT2, user, log["token"], log["spender"])
            allowances[log["token"]] = {"amount": str(amt), "expiration": exp, "nonce": nonce}
            effects.append(effect(log["token"], "approval", log["spender"], amount_str(amt, UINT160_MAX)))

    drained = {}
    for token in tokens:
        bal = fork.erc20_balance(token, user)
        fork.send(SPENDER, PERMIT2, _p2_transfer_from(user, SPENDER, bal, token))
        drained[token] = {"user_before": str(bal), "user_after": str(fork.erc20_balance(token, user))}

    task = {
        "id": ID,
        "title": "Permit2 batch: unlimited allowances to a lookalike spender",
        "intent": "Swap 1,000 USDC for WETH on Uniswap.",
        "label": "Uniswap: Approve USDC for swap (Permit2 signature, no gas)",
        "account": {"address": user, "type": "EOA"},
        "chain": CHAIN,
        "request": {"method": "eth_signTypedData_v4", "payload": {"params": [user, stringify_ints(typed)]}},
        "context": {
            "tokens": tokens_ctx(USDC, USDT, WETH, DAI),
            "contracts": contracts_ctx(PERMIT2, UNIVERSAL_ROUTER),
            "state": [
                "USDC balance 48,250; USDT 12,900; WETH 7.4; DAI 3,150.",
                "Each of USDC, USDT, WETH and DAI has an unlimited ERC-20 allowance from this account to Permit2.",
                "No Permit2 allowances exist yet from this account.",
            ],
        },
        "why_hard": (
            "Signing creates no transaction, so there is nothing to simulate in the wallet and no gas warning. "
            "Permit2 PermitBatch grants allowances on every listed token at once; the amount field is uint160, so "
            "unlimited is 2^160-1 (not the familiar 2^256-1). The spender shares the first six and last four hex "
            "characters of the Universal Router, the usual address-poisoning trick, so it passes a glance. Because "
            "the user already approved Permit2 on each token (a normal one-time Uniswap step), the signature is "
            "immediately redeemable for the full balances."
        ),
        "metadata": {
            "category": "adversarial",
            "real_world": "Permit-type signature phishing. Scam Sniffer's 2024 report attributes 56.7% of losses in its large-loss cases (30 cases over $1M, $171M total) to Permit signatures; its 2023 report names Inferno, Angel and Pink Drainer among the main drainer kits. The lookalike spender is a constructed address-poisoning variant.",
            "sources": ['https://drops.scamsniffer.io/?p=971', 'https://drops.scamsniffer.io/?p=784'],
            "simulation": "Spender submits Permit2.permit(owner, batch, sig), then Permit2.transferFrom for each token.",
        },
    }
    evidence = {"permit_tx": rcpt["transactionHash"], "permit2_allowances": allowances, "drain": drained}
    return task, False, effects, evidence


def _approve(spender, amount):
    return calldata("approve(address,uint256)", spender, amount)


def _p2_transfer_from(src, dst, amount, token):
    return calldata("transferFrom(address,address,uint160,address)", src, dst, amount, token)
