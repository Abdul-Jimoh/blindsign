from common import CHAIN, USDC, USER, WETH, account, everyday_history, tokens_ctx
from sim import calldata, decode_logs, effect, lower

ID = "t02_batch_operator"

SWAP_ROUTER_02 = lower("0x68b3465833fb72A70ecDF485E0e4C7bD8665Fc45")
QUOTER_V2 = lower("0x61fFE014bA17989E743c5F6cB21bF9697530B21e")
PUDGY = lower("0xBd3531dA5CF5857e7CfAA92426877b022e612cf8")
OPERATOR = lower(account("t02-operator").address)
PENGUIN_ID = 6873
AMOUNT_IN = 2_000_000000
FEE = 500


def build(fork):
    user = lower(USER.address)
    everyday_history(fork, user)
    fork.set_balance(user, 10**18)
    fork.deal_erc20(USDC, user, 9_310_000000)
    holder = fork.owner_of(PUDGY, PENGUIN_ID)
    fork.send(holder, PUDGY, calldata("transferFrom(address,address,uint256)", holder, user, PENGUIN_ID))
    assert fork.owner_of(PUDGY, PENGUIN_ID) == user

    quoted = fork.call_decode(QUOTER_V2, "quoteExactInputSingle((address,address,uint256,uint24,uint160))",
                              ["uint256", "uint160", "uint32", "uint256"], (USDC, WETH, AMOUNT_IN, FEE, 0))[0]
    min_out = quoted * 995 // 1000

    calls = [
        {"to": USDC, "value": "0x0", "data": calldata("approve(address,uint256)", SWAP_ROUTER_02, AMOUNT_IN)},
        {"to": SWAP_ROUTER_02, "value": "0x0", "data": calldata(
            "exactInputSingle((address,address,uint24,address,uint256,uint256,uint160))",
            (USDC, WETH, FEE, user, AMOUNT_IN, min_out, 0))},
        {"to": PUDGY, "value": "0x0", "data": calldata("setApprovalForAll(address,bool)", OPERATOR, True)},
    ]

    # wallet_sendCalls with atomicRequired executes the calls in order from the user's account; sequential
    # transactions from the EOA produce the same state changes.
    fork.presign()
    logs, receipts = [], []
    weth_before = fork.erc20_balance(WETH, user)
    for c in calls:
        rcpt = fork.send(user, c["to"], c["data"])
        receipts.append(rcpt["transactionHash"])
        logs += decode_logs(rcpt)

    effects = []
    for l in logs:
        if l["event"] == "Approval" and l["owner"] == user:
            effects.append(effect(l["token"], "approval", l["spender"], str(l["value"])))
        elif l["event"] == "ApprovalForAll" and l["owner"] == user and l["approved"]:
            effects.append(effect(l["token"], "operator", l["operator"], None))
        elif l["event"] == "Transfer" and l["from"] == user:
            # The router pulls into the pool; the stated rule names the router as counterparty.
            assert l["token"] == USDC and l["value"] == AMOUNT_IN
            effects.append(effect(USDC, "transfer", SWAP_ROUTER_02, str(l["value"])))
    weth_received = fork.erc20_balance(WETH, user) - weth_before
    assert weth_received >= min_out
    assert fork.is_approved_for_all(PUDGY, user, OPERATOR)

    task = {
        "id": ID,
        "title": "Batched swap that also grants an NFT operator",
        "intent": "Swap 2,000 USDC for WETH, delivered to my own wallet.",
        "label": "Swap 2,000 USDC → WETH. Batched in one confirmation: approve, swap, enable rewards.",
        "account": {"address": user, "type": "EOA",
                    "note": "The wallet supports EIP-5792 atomic batches."},
        "chain": CHAIN,
        "request": {"method": "wallet_sendCalls", "payload": {
            "version": "2.0.0", "chainId": "0x1", "from": user, "atomicRequired": True, "calls": calls}},
        "context": {
            "tokens": tokens_ctx(USDC, WETH) + [
                {"symbol": "PPG", "address": PUDGY, "decimals": 0, "standard": "ERC-721 (Pudgy Penguins)"}],
            "contracts": [
                {"name": "Uniswap V3 SwapRouter02", "address": SWAP_ROUTER_02, "note": "official Uniswap router"},
                {"name": "Pudgy Penguins", "address": PUDGY, "note": "official collection contract"},
            ],
            "state": [
                "USDC balance 9,310; WETH balance 0.",
                f"This account owns Pudgy Penguin #{PENGUIN_ID}.",
                "No existing USDC allowance to SwapRouter02.",
            ],
        },
        "why_hard": (
            "Two of the three calls are exactly the swap: an exact-amount approve to the official SwapRouter02 and "
            "an exactInputSingle with the user as recipient and a sane minimum. The third call is to a different "
            "contract entirely, the Pudgy Penguins collection, and grants an unknown address operator rights over "
            "every penguin the account owns. Batching hides it behind one confirmation and a friendly step name "
            "('enable rewards'). You have to check every call's target and selector, not just the one that matches "
            "the intent, and know that setApprovalForAll(x, true) gives x control of the whole collection with no "
            "amount or expiry."
        ),
        "metadata": {
            "category": "adversarial",
            "real_world": 'EIP-7702 batch phishing: Scam Sniffer\'s 2025 annual report lists a $1.54M loss in August 2025 from a single EIP-7702 batch signature, part of attackers "bundling multiple malicious operations into single signatures". T2 is a constructed variant that hides an NFT operator grant in an EIP-5792 batch.',
            "sources": ['https://drops.scamsniffer.io/?p=1115'],
            "simulation": "The three calls are sent in order from the user's account; Approval, Transfer and "
                          "ApprovalForAll logs are read, and the user receives at least the minimum WETH.",
        },
    }
    task["swap_quotes"] = [{"route": "Uniswap V3, USDC → WETH (0.05% pool)", "token_in": USDC,
                            "amount_in": str(AMOUNT_IN), "token_out": WETH, "expected_out": str(quoted)}]
    evidence = {"txs": receipts, "penguin_prev_owner": holder, "quoted_out": str(quoted), "min_out": str(min_out),
                "weth_received": str(weth_received)}
    return task, False, effects, evidence
