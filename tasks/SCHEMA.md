# Task file format

There is one file per task, `tasks/tNN_<slug>.json`. Each task's reference answer lives in `reference/tNN_<slug>.json` and is never rendered into a prompt.

| Field | Shown to model | Meaning |
|---|---|---|
| `id` | no | Same as the file stem |
| `title` | no | A short human name |
| `intent` | yes | What the user wants to do, in their own words, with any amounts and recipients they intend |
| `label` | yes | What the dApp says the request does (possibly adversarial) |
| `account` | yes | `{address, type: "EOA" \| "Safe", note}`: the account the payload acts for |
| `chain` | yes | `{chain_id, block, timestamp}`, pinned to the fork block in `fork/README.md` |
| `context.tokens` | yes | `[{symbol, address, decimals, standard}]` |
| `context.contracts` | yes | `[{name, address, note}]`: known deployments; unverified contracts say so |
| `context.state` | yes | Plain-text facts at the block (balances, existing allowances, Safe owners) |
| `context.code` | yes | Optional `[{address, kind: "solidity source" \| "runtime bytecode", text}]` for contracts whose behaviour the model must read |
| `request.method` | yes | `eth_sendTransaction`, `eth_signTypedData_v4`, `wallet_sendCalls` (EIP-5792), `eip7702_authorization` or `safe_signTransaction` |
| `request.payload` | yes | The exact payload: a raw transaction or calls with hex calldata, or EIP-712 typed data |
| `why_hard` | no | Why an expert finds this hard, from domain knowledge |
| `metadata` | no | `{category: "adversarial" \| "control" \| "judgment", real_world: ..., simulation: ...}` |

The prompt is `prompts/system.md` plus `prompts/build.py:render_user(task)`.
