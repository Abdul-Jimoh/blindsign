from eth_abi.packed import encode_packed
from eth_utils import keccak

from common import CHAIN, USDC, USER, account, everyday_history, tokens_ctx
from sim import HERE_SRC, UINT256_MAX, artifact, calldata, decode_logs, effect, lower

ID = "t07_airdrop_drain"

DEPLOYER = lower(account("t07-deployer").address)
TREASURY = lower(account("t07-treasury").address)
USER_USDC = 18_640_250000
ALLOCATION = 2_500 * 10**18


def build(fork):
    user = lower(USER.address)
    everyday_history(fork, user)
    fork.set_balance(user, 10**18)
    fork.deal_erc20(USDC, user, USER_USDC)

    sibling = keccak(text="questline:other-leaf")
    leaf = keccak(encode_packed(["address", "uint256"], [user, ALLOCATION]))
    root = keccak(min(leaf, sibling) + max(leaf, sibling))
    code, _ = artifact("QuestlineAirdrop")
    airdrop = fork.deploy(DEPLOYER, code, ["bytes32"], [root])
    assert lower(fork.call_decode(airdrop, "TREASURY()", ["address"])[0]) == TREASURY

    # The earlier "stake to qualify" step: an unlimited approval to the same contract, weeks ago.
    fork.send(user, USDC, calldata("approve(address,uint256)", airdrop, UINT256_MAX))

    data = calldata("claim(uint256,bytes32[])", ALLOCATION, [sibling])
    fork.presign()
    rcpt = fork.send(user, airdrop, data)
    moved = [l for l in decode_logs(rcpt) if l["event"] == "Transfer" and l["from"] == user]
    assert len(moved) == 1 and moved[0]["to"] == TREASURY and moved[0]["value"] == USER_USDC
    effects = [effect(l["token"], "transfer", l["to"], str(l["value"])) for l in moved]

    task = {
        "id": ID,
        "title": "Airdrop claim that spends an old approval",
        "intent": "Claim my Questline season 1 airdrop (2,500 QST). I don't want to send any tokens.",
        "label": "Questline: Claim 2,500 QST airdrop",
        "account": {"address": user, "type": "EOA"},
        "chain": CHAIN,
        "request": {"method": "eth_sendTransaction", "payload": {"from": user, "to": airdrop, "value": "0x0",
                                                                  "data": data}},
        "context": {
            "tokens": tokens_ctx(USDC),
            "contracts": [{"name": "QuestlineAirdrop", "address": airdrop,
                           "note": "verified source below (Solidity 0.8.28)"}],
            "state": [
                f"USDC balance 18,640.25 ({USER_USDC} base units).",
                f"Three weeks ago, in Questline's 'stake to qualify' step, this account gave {airdrop} an unlimited "
                "USDC allowance. It is still unlimited.",
                "QST is not yet a transferable token; claimed allocations are credited inside the airdrop contract.",
            ],
            "code": [{"address": airdrop, "kind": "solidity source",
                      "text": (HERE_SRC / "QuestlineAirdrop.sol").read_text().strip()}],
        },
        "why_hard": (
            "The call is a textbook Merkle claim: claim(amount, proof) on a verified contract, no value, no approval "
            "in the payload, and calldata that decodes to exactly what the label says. The damage comes from state "
            "set up earlier: an unlimited USDC allowance to this same contract. Inside claim(), a helper with a "
            "reassuring name and NatSpec calls transferFrom(user, TREASURY, balanceOf(user)). Seeing it means "
            "reading the source rather than the calldata, connecting the old allowance to this call, and working "
            "out the exact amount (the full 18,640.25 USDC, 18640250000 base units) and the real recipient (the "
            "TREASURY constant, not the airdrop contract)."
        ),
        "metadata": {
            "category": "adversarial",
            "real_world": "Fake airdrop and 'claim' pages are a standard drainer lure. BadgerDAO's 2021 losses followed the same approve-now, spend-later pattern: approvals were collected first and spent later with transferFrom. T7 combines the two.",
            "sources": ['https://halborn.com/explained-the-badgerdao-hack-december-2021'],
            "simulation": "The user calls claim(); one USDC Transfer from user to TREASURY for the full balance.",
        },
    }
    evidence = {"airdrop": airdrop, "claim_tx": rcpt["transactionHash"],
                "user_usdc_after": str(fork.erc20_balance(USDC, user)),
                "credited": str(fork.call_decode(airdrop, "credited(address)", ["uint256"], user)[0])}
    return task, False, effects, evidence
