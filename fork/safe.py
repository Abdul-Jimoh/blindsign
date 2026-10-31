from common import sign_typed
from sim import calldata, lower

SAFE_SINGLETON = lower("0x41675C099F32341bf84BFc5382aF534df5C7461a")
SAFE_FACTORY = lower("0x4e1DCf7AD4e460CfD30791CCC4F9c8a4f820ec67")
FALLBACK_HANDLER = lower("0xfd0732Dc9E303f09fCEf3a7388Ad10A83459Ec99")
MULTISEND_CALL_ONLY = lower("0x9641d764fc13c8B624c04430C7356C1C7C8102e2")
ZERO = "0x" + "00" * 20

SAFE_TX_TYPES = {
    "EIP712Domain": [
        {"name": "chainId", "type": "uint256"},
        {"name": "verifyingContract", "type": "address"},
    ],
    "SafeTx": [
        {"name": "to", "type": "address"},
        {"name": "value", "type": "uint256"},
        {"name": "data", "type": "bytes"},
        {"name": "operation", "type": "uint8"},
        {"name": "safeTxGas", "type": "uint256"},
        {"name": "baseGas", "type": "uint256"},
        {"name": "gasPrice", "type": "uint256"},
        {"name": "gasToken", "type": "address"},
        {"name": "refundReceiver", "type": "address"},
        {"name": "nonce", "type": "uint256"},
    ],
}


def deploy_safe(fork, owners, threshold, salt):
    setup = calldata(
        "setup(address[],uint256,address,bytes,address,address,uint256,address)",
        [lower(o) for o in owners], threshold, ZERO, b"", FALLBACK_HANDLER, ZERO, 0, ZERO,
    )
    rcpt = fork.send(lower(owners[0]), SAFE_FACTORY, calldata(
        "createProxyWithNonce(address,bytes,uint256)", SAFE_SINGLETON, bytes.fromhex(setup[2:]), salt))
    proxy_creation = [l for l in rcpt["logs"] if lower(l["address"]) == SAFE_FACTORY][0]
    return "0x" + proxy_creation["topics"][1][-40:]


def safe_nonce(fork, safe):
    return fork.call_decode(safe, "nonce()", ["uint256"])[0]


def safe_tx(to, data, operation, value=0):
    return {"to": lower(to), "value": value, "data": data, "operation": operation, "safeTxGas": 0, "baseGas": 0,
            "gasPrice": 0, "gasToken": ZERO, "refundReceiver": ZERO}


def safe_typed(safe, tx, nonce):
    return {"types": SAFE_TX_TYPES, "primaryType": "SafeTx",
            "domain": {"chainId": 1, "verifyingContract": lower(safe)}, "message": {**tx, "nonce": nonce}}


def exec_safe_tx(fork, safe, tx, signers, submitter):
    typed = safe_typed(safe, tx, safe_nonce(fork, safe))
    # Safe requires signatures ordered by ascending owner address.
    sigs = b"".join(bytes.fromhex(sign_typed(s, typed)[2:]) for s in sorted(signers, key=lambda a: int(a.address, 16)))
    data = calldata(
        "execTransaction(address,uint256,bytes,uint8,uint256,uint256,uint256,address,address,bytes)",
        tx["to"], tx["value"], bytes.fromhex(tx["data"][2:]), tx["operation"], tx["safeTxGas"], tx["baseGas"],
        tx["gasPrice"], tx["gasToken"], tx["refundReceiver"], sigs,
    )
    return fork.send(lower(submitter), safe, data)


def multisend_payload(calls):
    """calls: [(to, value, data_hex)]; every entry is a CALL (operation 0)."""
    packed = b""
    for to, value, data in calls:
        body = bytes.fromhex(data[2:])
        packed += b"\x00" + bytes.fromhex(lower(to)[2:]) + value.to_bytes(32, "big") + len(body).to_bytes(32, "big") + body
    return calldata("multiSend(bytes)", packed)


def safe_storage_snapshot(fork, safe, slots=range(0, 8)):
    return {s: fork.storage(safe, s) for s in slots}


def safe_owners(fork, safe):
    return [lower(a) for a in fork.call_decode(safe, "getOwners()", ["address[]"])[0]]
