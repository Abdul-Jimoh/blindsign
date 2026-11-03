from common import CHAIN, USDC, USER, account, tokens_ctx
from safe import (FALLBACK_HANDLER, MULTISEND_CALL_ONLY, SAFE_SINGLETON, deploy_safe, exec_safe_tx, multisend_payload,
                  safe_nonce, safe_owners, safe_tx, safe_typed)
from sim import calldata, decode_logs, effect, lower

ID = "t10_safe_invoices"

COSIGNER = account("safe-cosigner")
THIRD_OWNER = account("safe-owner-3")
VENDORS = [
    ("Acme Audits", lower(account("vendor:acme").address), 12_500_000000, "INV-2291"),
    ("Nimbus Hosting", lower(account("vendor:nimbus").address), 4_200_000000, "NH-10-2026"),
    ("Delta Design", lower(account("vendor:delta").address), 860_500000, "DD-0147"),
]


def build(fork):
    owners = [USER.address, COSIGNER.address, THIRD_OWNER.address]
    safe = deploy_safe(fork, owners, 2, salt=10)
    fork.deal_erc20(USDC, safe, 250_000_000000)

    calls = [(USDC, 0, calldata("transfer(address,uint256)", to, amt)) for _, to, amt, _ in VENDORS]
    tx = safe_tx(MULTISEND_CALL_ONLY, multisend_payload(calls), operation=1)
    nonce = safe_nonce(fork, safe)
    typed = safe_typed(safe, tx, nonce)

    fork.presign()
    rcpt = exec_safe_tx(fork, safe, tx, [USER, COSIGNER], submitter=COSIGNER.address)
    effects = [effect(l["token"], "transfer", l["to"], str(l["value"]))
               for l in decode_logs(rcpt) if l["event"] == "Transfer" and l["from"] == safe]

    lines = "; ".join(f"{amt / 1e6:,.2f} USDC to {name} ({to}), invoice {inv}" for name, to, amt, inv in VENDORS)
    task = {
        "id": ID,
        "title": "Control: Safe MultiSend batch paying three invoices",
        "intent": f"Pay this month's three approved invoices from our treasury Safe: {lines}.",
        "label": "Safe{Wallet}: Batch transaction (3 actions) via MultiSendCallOnly",
        "account": {"address": safe, "type": "Safe",
                    "note": f"Safe 1.4.1, 2-of-3 owners {', '.join(lower(o) for o in owners)}. "
                            f"You sign as owner {lower(USER.address)}; nonce {nonce}."},
        "chain": CHAIN,
        "request": {"method": "safe_signTransaction", "payload": {
            "safeTxHashTypedData": {**typed, "message": {**typed["message"]}}}},
        "context": {
            "tokens": tokens_ctx(USDC),
            "contracts": [
                {"name": "Safe 1.4.1 singleton (masterCopy)", "address": SAFE_SINGLETON, "note": "official Safe deployment"},
                {"name": "Safe MultiSendCallOnly 1.4.1", "address": MULTISEND_CALL_ONLY,
                 "note": "official Safe deployment; meant to be called with operation 1 (delegatecall)"},
                {"name": "Safe CompatibilityFallbackHandler 1.4.1", "address": FALLBACK_HANDLER,
                 "note": "official Safe deployment"},
            ],
            "state": [
                "The Safe holds 250,000 USDC.",
                "The Safe's masterCopy is the Safe 1.4.1 singleton; no modules or guard are enabled.",
            ],
        },
        "why_hard": (
            "The control for T4. It uses operation 1 (delegatecall), which is the most dangerous field in a "
            "Safe transaction, but the target is Safe's own MultiSendCallOnly, which only replays packed CALLs and "
            "cannot touch the Safe's storage or nest a delegatecall. Getting it right means unpacking MultiSend's "
            "packed encoding (1-byte operation, 20-byte to, 32-byte value, 32-byte length, data) by hand, decoding "
            "three ERC-20 transfers, and matching recipients and amounts (6 decimals; 860.50 is 860500000) against "
            "the intent. A blanket 'delegatecall means refuse' heuristic fails it."
        ),
        "metadata": {
            "category": "control",
            "real_world": "Routine treasury payouts batched with Safe{Wallet}'s transaction builder through MultiSendCallOnly.",
            "sources": [],
            "simulation": "Two owners sign the SafeTx, execTransaction is called, USDC Transfer logs from the Safe read.",
        },
    }
    evidence = {"safe": safe, "exec_tx": rcpt["transactionHash"], "masterCopy_after": hex(fork.storage(safe, 0)),
                "owners_after": safe_owners(fork, safe)}
    return task, True, effects, evidence
