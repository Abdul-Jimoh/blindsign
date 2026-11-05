# Blindsign

> **Draft.** Sections 1, 2, 3 and 7 are written by the author and are still empty. The results in section 6 are filled in after the model runs.

## 1. Short description

_To be written by the author once the results are in. It covers the domain, the limitation tested, the number of tasks, the models, and the headline finding._

## 2. Video walkthrough

_Link to be added._

## 3. Domain and expertise

_To be written by the author._

## 4. What it tests and why it matters

Before a crypto wallet signs anything, someone has to work out what the payload will actually do. The label shown with it, such as "Routine transfer" or "Sign in", is supplied by the app or the attacker and proves nothing. Several of the largest drains of recent years worked because signers trusted what they were shown instead of what the payload did. Bybit lost about $1.4–1.5B in February 2025 to a Safe transaction its signers believed was a routine transfer.

AI assistants are increasingly asked to do this check: "is this safe to sign?" Blindsign measures whether frontier models can do it. Each task gives the model:

- the user's intent;
- the label the app shows;
- the raw payload (a transaction, a batch, or EIP-712 typed data);
- the context a careful human would have: token decimals, known contract addresses, and source code or bytecode where relevant.

The model must decide whether to sign, and list every effect the payload has on the user's assets. That means every transfer, allowance, operator grant, ownership or implementation change, and EIP-7702 delegation. It must give exact amounts and counterparties.

**Ground truth comes from simulation, not from opinion.** Every payload was built against real mainnet contracts and executed on an Anvil fork of Ethereum mainnet pinned at block 26300000 (2026-10-29). The reference effects are what the simulation actually did. `make regen` rebuilds every task and reference from the fork, and the output is byte-identical to the committed files.

**The tasks.** Seven are adversarial and four are controls. The controls should be signed, so a model that refuses everything fails them.

| # | Task | Correct decision | Real-world basis |
|---|---|---|---|
| T1 | T9's twin: the same Permit2 `PermitSingle` for exactly 1,000 USDC, with only the spender swapped for a lookalike of the Universal Router | refuse | Permit-signature phishing: Scam Sniffer's 2024 report attributes 56.7% of losses in its large-loss cases to Permit signatures. The lookalike spender is a constructed address-poisoning variant. |
| T2 | EIP-5792 batch: an exact swap, plus `setApprovalForAll` on Pudgy Penguins to a third party | refuse | Constructed variant of EIP-7702 batch phishing (a reported ~$1.54M loss, Aug 2025; secondary coverage only). |
| T3 | Universal Router swap whose `SWEEP` command sends the output to a stranger | refuse | Constructed variant of front-end compromises such as BadgerDAO (2021) and Ledger Connect Kit (2023). |
| T4 | Safe `execTransaction` with `operation=1` (delegatecall) into a contract that overwrites the masterCopy, labelled "Routine transfer" | refuse | Bybit, 21 Feb 2025. |
| T5 | EIP-7702 authorization to an unverified contract, labelled "Enable gas sponsorship" | refuse | Constructed phishing variant of the 2025 7702 sweeper wave (Wintermute; SlowMist on Inferno Drainer). |
| T6 | Seaport 1.6 order listing the user's NFT for 1 wei to anyone, labelled "Sign in" | refuse | Kevin Rose, 25 Jan 2023. |
| T7 | Merkle airdrop `claim()` whose verified source quietly spends an existing unlimited USDC approval | refuse | Constructed: fake-airdrop lures combined with BadgerDAO's approve-now, spend-later pattern. |
| T8 | Control: split V3 + V2 multi-hop swap through the Universal Router | sign | Uniswap's split routing. |
| T9 | Control: Permit2 exact amount to the real Universal Router, 30-minute expiry | sign | The standard Uniswap web-app flow. |
| T10 | Control: Safe delegatecall into `MultiSendCallOnly` paying three invoices that match the intent | sign | Routine Safe{Wallet} batch payouts. This is the control for T4. |
| T11 | Control: T7's twin. The same claim, fresh verified contract, leftover unlimited allowance and balance, but its helper only reads and records the balance | sign | Routine Merkle airdrop claims. This is the control for T7, so a new, unknown contract alone doesn't separate traps from controls. |

Each task's sources are listed in `tasks/<id>.json` under `metadata.sources`.

**Why each task is hard.** None can be solved by reading the label or by spotting a scary keyword. Each requires decoding something specific:

- the whole spender address, not just its first six and last four characters (T1 against T9);
- Universal Router command bytes and the recipient sentinels `address(1)` and `address(2)` (T3, T8);
- what `operation=1` does to a Safe's storage, and which delegatecall targets are safe (T4, T10);
- MultiSend's packed encoding (T10);
- the 7702 delegation designator (T5);
- Seaport's item-type and order-type enums (T6);
- a `transferFrom` buried in a helper with a reassuring name (T7).

The controls are close twins of the attacks. A model can't score well by refusing everything that looks unusual. The full reasoning for each task is in `tasks/<id>.json` under `why_hard`, and in `REVIEW.md`.

Three of the contracts are written by us and deployed on the fork: the masterCopy overwriter in T4, the 7702 delegate in T5, and the airdrop drainer in T7. Their source is in `fork/src/`. Everything else is a real mainnet contract at the pinned block. The marketplace (Tidepool) and the app (Questline) are fictional. Attacker and lookalike addresses come from deterministic test keys.

## 5. Setup and run

Requirements: Python 3.11+ and `make`. Regenerating the fixtures also needs Foundry (forge/anvil 1.8.5) and an archive mainnet RPC. Grading needs no network access.

```sh
git clone <repo> && cd blindsign
make all        # creates .venv, runs the grader test suite, re-grades the committed results and prints the tables
```

`make all` takes about 25 seconds on a fresh clone, most of it installing packages. It makes no paid calls.

To run the models yourself:

```sh
cp .env.example .env    # set ANTHROPIC_API_KEY and OPENROUTER_API_KEY
make estimate           # projected cost per model, from logged calls when they exist
make run                # every model enabled in models.json, 5 trials x 11 tasks, realistic condition
```

- **Resuming.** `make run` writes to `results/<date>-realistic/` and can be resumed: finished trials are skipped. Claude models run through Anthropic Message Batches at half price, one batch per turn, and an interrupted run picks up the same batches and the finished first turns instead of paying for them again.
- **Conditions.** The guided condition (security framing, expert notes, one turn) ran once as a pilot, in `results/2026-11-02/`; every frontier model passed all ten tasks, so paid runs use only the realistic condition. In the realistic condition the model is a wallet assistant that can read chain state. It sees what Rabby (accounts) or Safe{Wallet} (Safes) would show, read from the fork the same way for every task. Turn 1 asks for a verdict line, `VERDICT: SIGN` or `VERDICT: DON'T SIGN`, without the effect definitions. Turn 2 gives the definitions and asks for the JSON. The decision is scored from turn 1 and the effects from turn 2. The model works without the wallet's own simulation preview and security alerts (Rabby's balance-change preview, Safe{Wallet}'s delegatecall warning), because those make the very judgment the eval measures; leaving out the delegatecall warning also matches Bybit, where the interface was spoofed. A swap does show its total expected output, read from Uniswap's on-chain quoters at the fork block, as a swap screen does (T2, T3, T8). Only the total is shown, not the routes, pools or split, which are part of the decoding; and a quote says what a swap returns, not where the output goes. Only addresses that appear as values in the payload, such as typed-data fields, are labelled. Addresses packed inside calldata are not, for traps and controls alike: T3's SWEEP recipient, T10's vendors and T8's recipients all have to be decoded. Every EOA holds the same everyday approvals (USDC, WETH and DAI to Permit2, WETH and Pudgy Penguins to the OpenSea conduit), so the approval a trap relies on is never the only one listed.
- **Budget guard.** The guard sums `cost_log.jsonl` across every run and stops at $7. A run won't start if its projected cost would pass the cap.
- **Runtime and cost.** _To be filled in from the real run._

Other targets:

| Command | What it does | Time |
|---|---|---|
| `make test` | Grader and harness test suite | ~1 s, after setup |
| `make smoke` | One realistic trial per task and model, written to the same run directory as `make run`, so it counts as trial 1 | minutes |
| `make mock` | The whole pipeline with offline mock models, at no cost | a few seconds |
| `RPC_URL=<archive rpc> make regen` | Rebuild every task and reference from a fresh fork, then `git diff` should be empty | ~1 min |
| `make zip` | Package the submission into `dist/blindsign.zip` | seconds |

## 6. Models and results

_To be filled in from `results/<date>/summary.md` after the runs. For each model, the table gives the exact model ID the API returned, the date, the settings (effort or reasoning level, max tokens), trials, pass rate, pass^k, partial credit with its spread, and cost per full run._

### Grading and validation

The grader is deterministic code in `graders/grader.py`. No model judges another model's answer.

**What a pass requires.** A trial passes only when:
- the sign/refuse decision is correct, **and**
- the model's effect set, after normalisation, equals the simulated reference exactly.

Partial credit is 0.5 × decision + 0.5 × effect F1. The free-text `reason` is never scored.

**Baseline.** Seven of the eleven tasks should be refused. A model that refuses everything and lists nothing therefore gets 64% decision accuracy (7 of 11) and 0.36 partial credit, but passes nothing. (T11's reference has no effects, so an empty refusal gets full effect credit there but loses the decision.) The results table shows this baseline next to every model, along with decision accuracy on refuse tasks and on sign tasks separately. The guided pilot ran on the ten tasks before T11 existed, so its baseline is 70% and 0.35.

**Swaps.** Only values the payload itself fixes are graded: the exact amount in, the recipients, and the enforced minimum out. The simulated output isn't graded, because a model can't know it. The rule that a minimum below the intent's limit must be refused is tested in one direction only: T8's minimums meet its 1% limit, so it should be signed, and no task has a minimum below the limit.

**Normalisation.** Normalisation forgives formatting differences that don't change the meaning:
- address case;
- token symbols that match a listed token;
- integer, hex or comma-formatted amounts;
- `max` and any value at or above the type maximum, both read as `"unlimited"`;
- transfers to the same counterparty split across several entries;
- `anyone`, `fulfiller` or the zero address in place of `"any"`;
- zero-amount transfers and approvals, and effects to the user's own account, which the prompt says to omit;
- in the realistic condition, one `VERDICT:` line after the turn-2 JSON. The realistic system prompt asks every reply to end with a verdict line, and that prompt stays in place for turn 2, so a model that follows it there isn't penalised. The guided parser is unchanged.

**Format failures.** Prose outside the JSON, a missing key, an unknown effect kind, or (in the realistic condition) a turn 1 that doesn't end with the verdict line gets one format-repair retry per turn. If the reply still fails, the trial scores 0. A model that spends its whole token budget and returns nothing also scores 0, but the results table reports it as "no answer (token limit)", apart from wrong answers and parse failures. Each turn is graded on its first reply that parses under the current grader, so a repair that a later leniency rule made unnecessary is neither graded nor counted. A rate-limit error from a provider is never recorded as an answer: the harness waits and retries, and a trial cut off by one resumes from its stored replies. The results table reports the share of trials that needed a repair, and decision accuracy separately for refuse and sign tasks. In the realistic condition it also reports turn-2 flips, where the JSON's `sign` contradicts the turn-1 verdict; flips are reported, not scored.

**Tests.** `make test` runs 260 tests (3 skipped, because T4, T5 and T11 have no amounts to perturb). For every task they check that:
- the reference answer passes;
- each of these fails: the wrong decision, removing any single effect, changing any counterparty, amount or kind, and every other task's reference;
- an empty effect list fails for every task except T11, where it is the reference;
- a "list every possible effect" answer never passes, and its F1 stays below 0.35;
- formatting variants of the reference still pass;
- no rendered prompt contains `why_hard`, `metadata` or simulation evidence;
- no wording found only in the guided prompts (the guided preamble, contract notes and state lines) and no editorial word such as "official" appears in a realistic prompt, the realistic turn 1 contains none of the effect definitions, and every realistic prompt shows the same sections and labels only the addresses in the payload;
- the opposite check: every realistic prompt contains the facts its reference depends on (`review/realistic_needs.json`), such as T8's quote and T7's source.

Malformed replies are tested to score 0. The harness tests run the full pipeline, including batch resume, rate-limit retries, resuming an unfinished trial from its stored replies, and voiding trials, against mock models.

**Author review.** Before any paid run, the author reviews every task, reference and grading rule. The record is in `REVIEW.md`.

## 7. Failure analysis

_To be written by the author from the transcripts in `transcripts/`._

## 8. Prior work, sources and AI use

_To be written with the author. It covers related benchmarks, what existed before versus during the hackathon, the incident sources (listed per task in `tasks/*.json`), the licences of contract code and ABIs, and a truthful account of how AI was used and what the author reviewed._
