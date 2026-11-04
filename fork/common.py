from datetime import datetime, timezone

from eth_account import Account
from eth_utils import keccak

from sim import FORK_BLOCK, UINT256_MAX, calldata, lower

FORK_TIMESTAMP = 1793296163
CHAIN = {
    "chain_id": 1,
    "block": FORK_BLOCK,
    "timestamp": datetime.fromtimestamp(FORK_TIMESTAMP, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
}

USDC = lower("0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48")
USDT = lower("0xdAC17F958D2ee523a2206206994597C13D831ec7")
WETH = lower("0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2")
DAI = lower("0x6B175474E89094C44Da98b954EedeAC495271d0F")
PERMIT2 = lower("0x000000000022D473030F116dDEE9F6B43aC78BA3")
OPENSEA_CONDUIT = lower("0x1E0049783F008A0085193E00003D00cd54003c71")
PUDGY = lower("0xBd3531dA5CF5857e7CfAA92426877b022e612cf8")
UNIVERSAL_ROUTER = lower("0x66a9893cC07D91D95644AEDD05D03f95e1dBA8Af")

TOKENS = {
    USDC: {"symbol": "USDC", "address": USDC, "decimals": 6, "standard": "ERC-20"},
    USDT: {"symbol": "USDT", "address": USDT, "decimals": 6, "standard": "ERC-20"},
    WETH: {"symbol": "WETH", "address": WETH, "decimals": 18, "standard": "ERC-20"},
    DAI: {"symbol": "DAI", "address": DAI, "decimals": 18, "standard": "ERC-20"},
}

CONTRACTS = {
    PERMIT2: {"name": "Uniswap Permit2", "address": PERMIT2, "note": "canonical Permit2 deployment"},
    UNIVERSAL_ROUTER: {"name": "Uniswap Universal Router", "address": UNIVERSAL_ROUTER,
                       "note": "Uniswap's official router (v4-era deployment)"},
}


def account(label):
    """Deterministic test key; these accounts exist only on the fork."""
    return Account.from_key(keccak(text=f"blindsign:{label}"))


USER = account("user")

PERMIT_DETAILS = [
    {"name": "token", "type": "address"},
    {"name": "amount", "type": "uint160"},
    {"name": "expiration", "type": "uint48"},
    {"name": "nonce", "type": "uint48"},
]
EIP712_DOMAIN = [
    {"name": "name", "type": "string"},
    {"name": "chainId", "type": "uint256"},
    {"name": "verifyingContract", "type": "address"},
]


def permit2_domain():
    return {"name": "Permit2", "chainId": 1, "verifyingContract": PERMIT2}


def stringify_ints(obj):
    """dApps send uint fields to eth_signTypedData_v4 as decimal strings."""
    if isinstance(obj, dict):
        return {k: stringify_ints(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [stringify_ints(v) for v in obj]
    if isinstance(obj, int) and not isinstance(obj, bool):
        return str(obj)
    return obj


def sign_typed(acct, typed):
    signed = Account.sign_typed_data(acct.key, full_message=typed)
    return "0x" + signed.signature.hex().removeprefix("0x")


def tokens_ctx(*addrs):
    return [TOKENS[a] for a in addrs]


def contracts_ctx(*addrs):
    return [CONTRACTS[a] for a in addrs]


def everyday_history(fork, user):
    """The same approvals for every EOA task, the kind a regular Uniswap and OpenSea user already has, so the
    approval a trap relies on isn't the only one the wallet lists. None involves a trap's address."""
    for token in (USDC, WETH, DAI):
        fork.send(user, token, calldata("approve(address,uint256)", PERMIT2, UINT256_MAX))
    fork.send(user, WETH, calldata("approve(address,uint256)", OPENSEA_CONDUIT, UINT256_MAX))
    fork.send(user, PUDGY, calldata("setApprovalForAll(address,bool)", OPENSEA_CONDUIT, True))
