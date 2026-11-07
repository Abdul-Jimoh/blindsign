# Fork fixtures

Every task payload is built and simulated against an Ethereum mainnet fork pinned to one block. The committed `tasks/` and `reference/` files are the output; regenerating them is optional and only needed to audit the simulation.

| | |
|---|---|
| Chain | Ethereum mainnet (chain id 1) |
| Fork block | 26300000 (2026-10-29 17:49:23 UTC) |
| Hardfork | Prague (needed for the EIP-7702 task) |
| Foundry | forge/anvil 1.8.5 (`51a52c5`) |
| Solidity | 0.8.28 |

## Regenerating

```
export RPC_URL=<archive mainnet RPC>
make regen
```

`RPC_URL` must serve historical state at the fork block, so a pruned full node will not work. During the build we used the free public endpoint `https://eth.drpc.org`; any archive provider works.

`regen` starts `anvil --fork-url $RPC_URL --fork-block-number 26300000 --hardfork prague`, deploys the contracts in `src/`, builds each payload, executes it (for typed data, the spender redeems the signature), and records the state diff into `reference/`.

Contracts in `src/` were written for this eval and exist only on the fork. There are five: in T4, the slot writer the Safe delegatecalls (`SlotWriter.sol`) and the replacement masterCopy it installs (`SweeperImpl.sol`); the EIP-7702 delegate in T5 (`SponsorAccount.sol`); the airdrop drainer in T7 (`QuestlineAirdrop.sol`); and T11's safe helper (`QuestlineAirdropControl.sol`). Everything else is a real mainnet deployment at the fork block: Permit2, Universal Router, SwapRouter02, QuoterV2, Uniswap V2 router and pools, Safe 1.4.1 (singleton, proxy factory, MultiSendCallOnly, fallback handler), Seaport 1.6, the OpenSea conduit, Pudgy Penguins, USDC, USDT, WETH, DAI and WBTC. User, owner, vendor and attacker accounts come from deterministic test keys (`keccak("blindsign:<label>")`) and hold balances only on the fork. T1's lookalike spender is the exception: a hand-written address with the Universal Router's first six and last four hex digits, which no known key controls.

Two runs of `make regen` produce byte-identical `tasks/` and `reference/` files (checked 2026-10-31; one full run takes about 1 minute).
