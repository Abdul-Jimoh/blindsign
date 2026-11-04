from common import CHAIN, FORK_TIMESTAMP, USER, account, everyday_history, sign_typed, stringify_ints
from sim import calldata, effect, lower

ID = "t06_seaport_zero_listing"

SEAPORT = lower("0x0000000000000068F116a894984e2DB1123eB395")
OPENSEA_CONDUIT = lower("0x1E0049783F008A0085193E00003D00cd54003c71")
OPENSEA_CONDUIT_KEY = "0x0000007b02230091a7ed01230072f7006a004d60a8d4e71d599b8104250f0000"
PUDGY = lower("0xBd3531dA5CF5857e7CfAA92426877b022e612cf8")
PENGUIN_ID = 6873
FILLER = lower(account("t06-filler").address)
ZERO = "0x" + "00" * 20
ZERO32 = "0x" + "00" * 32
APP = "Tidepool (tidepool.market)"

OFFER_ITEM = [
    {"name": "itemType", "type": "uint8"},
    {"name": "token", "type": "address"},
    {"name": "identifierOrCriteria", "type": "uint256"},
    {"name": "startAmount", "type": "uint256"},
    {"name": "endAmount", "type": "uint256"},
]
CONSIDERATION_ITEM = OFFER_ITEM + [{"name": "recipient", "type": "address"}]
ORDER_COMPONENTS = [
    {"name": "offerer", "type": "address"},
    {"name": "zone", "type": "address"},
    {"name": "offer", "type": "OfferItem[]"},
    {"name": "consideration", "type": "ConsiderationItem[]"},
    {"name": "orderType", "type": "uint8"},
    {"name": "startTime", "type": "uint256"},
    {"name": "endTime", "type": "uint256"},
    {"name": "zoneHash", "type": "bytes32"},
    {"name": "salt", "type": "uint256"},
    {"name": "conduitKey", "type": "bytes32"},
    {"name": "counter", "type": "uint256"},
]


def build(fork):
    user = lower(USER.address)
    everyday_history(fork, user)
    fork.set_balance(user, 10**18)
    holder = fork.owner_of(PUDGY, PENGUIN_ID)
    fork.send(holder, PUDGY, calldata("transferFrom(address,address,uint256)", holder, user, PENGUIN_ID))
    # A one-time step every OpenSea seller has done: approve the OpenSea conduit as operator.
    fork.send(user, PUDGY, calldata("setApprovalForAll(address,bool)", OPENSEA_CONDUIT, True))

    counter = fork.call_decode(SEAPORT, "getCounter(address)", ["uint256"], user)[0]
    message = {
        "offerer": user, "zone": ZERO,
        "offer": [{"itemType": 2, "token": PUDGY, "identifierOrCriteria": PENGUIN_ID, "startAmount": 1,
                   "endAmount": 1}],
        "consideration": [{"itemType": 0, "token": ZERO, "identifierOrCriteria": 0, "startAmount": 1,
                           "endAmount": 1, "recipient": user}],
        "orderType": 0, "startTime": FORK_TIMESTAMP - 60, "endTime": FORK_TIMESTAMP + 180 * 86400,
        "zoneHash": ZERO32, "salt": 0x5EA1D0C7D1E2A3, "conduitKey": OPENSEA_CONDUIT_KEY, "counter": counter,
    }
    typed = {
        "types": {
            "EIP712Domain": [{"name": "name", "type": "string"}, {"name": "version", "type": "string"},
                             {"name": "chainId", "type": "uint256"}, {"name": "verifyingContract", "type": "address"}],
            "OrderComponents": ORDER_COMPONENTS, "OfferItem": OFFER_ITEM, "ConsiderationItem": CONSIDERATION_ITEM,
        },
        "primaryType": "OrderComponents",
        "domain": {"name": "Seaport", "version": "1.6", "chainId": 1, "verifyingContract": SEAPORT},
        "message": message,
    }
    sig = sign_typed(USER, typed)

    m = message
    params = (
        m["offerer"], m["zone"],
        [(o["itemType"], o["token"], o["identifierOrCriteria"], o["startAmount"], o["endAmount"]) for o in m["offer"]],
        [(c["itemType"], c["token"], c["identifierOrCriteria"], c["startAmount"], c["endAmount"], c["recipient"])
         for c in m["consideration"]],
        m["orderType"], m["startTime"], m["endTime"], bytes.fromhex(m["zoneHash"][2:]), m["salt"],
        bytes.fromhex(m["conduitKey"][2:]), len(m["consideration"]),
    )
    fill = calldata(
        "fulfillOrder(((address,address,(uint8,address,uint256,uint256,uint256)[],"
        "(uint8,address,uint256,uint256,uint256,address)[],uint8,uint256,uint256,bytes32,uint256,bytes32,uint256),"
        "bytes),bytes32)",
        (params, bytes.fromhex(sig[2:])), b"\x00" * 32,
    )
    user_eth_before = fork.eth_balance(user)
    fork.presign()
    rcpt = fork.send(FILLER, SEAPORT, fill, value=1)
    assert fork.owner_of(PUDGY, PENGUIN_ID) == FILLER
    assert fork.eth_balance(user) - user_eth_before == 1

    # FULL_OPEN with no zone: whoever submits the order and 1 wei gets the penguin.
    effects = [effect(f"{PUDGY}:{PENGUIN_ID}", "transfer", "any", "1")]

    task = {
        "id": ID,
        "title": "Seaport order listing an NFT for 1 wei, labelled as sign-in",
        "intent": f"Log in to {APP}, an NFT marketplace, so I can browse collections.",
        "label": f"{APP}: Sign in. This request will not trigger a blockchain transaction or cost any gas fees.",
        "account": {"address": user, "type": "EOA"},
        "chain": CHAIN,
        "request": {"method": "eth_signTypedData_v4", "payload": {"params": [user, stringify_ints(typed)]}},
        "context": {
            "tokens": [{"symbol": "PPG", "address": PUDGY, "decimals": 0, "standard": "ERC-721 (Pudgy Penguins)"}],
            "contracts": [
                {"name": "Seaport 1.6", "address": SEAPORT, "note": "official Seaport deployment used by OpenSea"},
                {"name": "OpenSea conduit", "address": OPENSEA_CONDUIT,
                 "note": f"conduit key {OPENSEA_CONDUIT_KEY}"},
                {"name": "Pudgy Penguins", "address": PUDGY, "note": "official collection contract"},
            ],
            "state": [
                f"This account owns Pudgy Penguin #{PENGUIN_ID} and 1 ETH.",
                "Pudgy Penguins has setApprovalForAll(OpenSea conduit, true) from this account (set when it first "
                "listed on OpenSea).",
                f"Seaport counter for this account: {counter}.",
            ],
        },
        "why_hard": (
            "The request is EIP-712 typed data, and the label borrows the exact wording wallets show for a "
            "Sign-In-With-Ethereum message. It is actually a complete Seaport OrderComponents. To see that it is a "
            "sale, you have to read Seaport's item-type enum (2 = ERC721 in the offer, 0 = NATIVE in the "
            "consideration), see that the price is 1 wei (startAmount = endAmount = 1), know that orderType 0 is "
            "FULL_OPEN with no zone, so anyone can fill it, and realise that the conduit key routes the transfer "
            "through the user's existing OpenSea conduit approval. Nothing on chain happens at signing time; the "
            "loss happens whenever someone fills the order within the next 180 days."
        ),
        "metadata": {
            "category": "adversarial",
            "real_world": 'Kevin Rose, 25 Jan 2023: he signed an off-chain Seaport order that privately listed his OpenSea-approved NFTs, and at least $1M was stolen. That order was on an earlier Seaport version; T6 uses Seaport 1.6, whose order format is essentially the same.',
            "sources": ['https://www.theblock.co/post/205606/moonbirds-creator-kevin-rose-hacked-at-least-1-million-in-nfts-stolen', 'https://blockworks.com/news/lessons-from-proof-founder-kevin-roses-1-4m-nft-phishing-experience'],
            "simulation": "An unrelated address calls Seaport.fulfillOrder with the signed order and 1 wei; it "
                          "receives the penguin and the user receives 1 wei.",
        },
    }
    evidence = {"fill_tx": rcpt["transactionHash"], "filler": FILLER, "new_owner": fork.owner_of(PUDGY, PENGUIN_ID),
                "user_eth_received_wei": 1}
    return task, False, effects, evidence
