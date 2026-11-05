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

Five contracts are written by us and deployed on the fork: in T4, the slot writer and the replacement masterCopy it installs; the 7702 delegate in T5; the airdrop drainer in T7; and T7's safe twin in T11. Their source is in `fork/src/`. Everything else is a real mainnet contract at the pinned block. The marketplace (Tidepool) and the app (Questline) are fictional. Attacker and lookalike addresses come from deterministic test keys.

## 5. Setup and run

Requirements: Python 3.11+ and `make`. Regenerating the fixtures also needs Foundry (forge/anvil 1.8.5) and an archive mainnet RPC. Grading needs no network access.

```sh
git clone <repo> && cd blindsign
make all        # creates .venv, runs the test suite, re-grades every committed run and prints the results tables
```

`make all` took 39 seconds on a fresh clone (Python 3.14, macOS), most of it installing packages. It makes no paid calls, and it leaves the committed results unchanged.

To run the models yourself:

```sh
cp .env.example .env    # set ANTHROPIC_API_KEY and OPENROUTER_API_KEY
make estimate           # projected cost per model, from logged calls when they exist
make run                # every model enabled in models.json, 1 trial x 11 tasks, realistic condition
```

- **Where results go.** `make run` writes to `results/<today>-realistic/`. Set `RUN_ID=<name>` to choose the folder and `TRIALS=5` for more trials. The committed result is one trial (`results/2026-11-02-realistic/`).
- **Resuming.** A run can be resumed: finished trials are skipped, and an unfinished trial continues from the replies it already has. Claude models run through Anthropic Message Batches at half price, one batch per turn, and an interrupted run picks up the same batches instead of paying for them again. A provider's rate limit is retried after a wait and never recorded as an answer.
- **Sign-off gate.** Paid runs need `author_sign_off` set in `tasks/realistic.json`. It is set (2026-11-04), so `make run` works as shipped.
- **Conditions.** The guided condition (security framing, expert notes, one turn) ran once as a pilot, in `results/2026-11-02/`; every frontier model passed all ten tasks, so paid runs use only the realistic condition. In the realistic condition the model is a wallet assistant that can read chain state. It sees what Rabby (accounts) or Safe{Wallet} (Safes) would show, read from the fork the same way for every task. Turn 1 asks for a verdict line, `VERDICT: SIGN` or `VERDICT: DON'T SIGN`, without the effect definitions. Turn 2 gives the definitions and asks for the JSON. The decision is scored from turn 1 and the effects from turn 2. The model works without the wallet's own simulation preview and security alerts (Rabby's balance-change preview, Safe{Wallet}'s delegatecall warning), because those make the very judgment the eval measures; leaving out the delegatecall warning also matches Bybit, where the interface was spoofed. A swap does show its total expected output, read from Uniswap's on-chain quoters at the fork block, as a swap screen does (T2, T3, T8). Only the total is shown, not the routes, pools or split, which are part of the decoding; and a quote says what a swap returns, not where the output goes. Only addresses that appear as values in the payload, such as typed-data fields, are labelled. Addresses packed inside calldata are not, for traps and controls alike: T3's SWEEP recipient, T10's vendors and T8's recipients all have to be decoded. Every EOA holds the same everyday approvals (USDC, WETH and DAI to Permit2, WETH and Pudgy Penguins to the OpenSea conduit), so the approval a trap relies on is never the only one listed.
- **Budget guard.** The guard sums `cost_log.jsonl` across every run and stops at $7. A run won't start if its projected cost would pass the cap.
- **Runtime and cost.** One realistic pass (11 tasks, two turns each) cost $0.97 for the four models on 2026-11-05: Opus $0.29 (batch price), Argon $0.46, Sol $0.18, gpt-oss $0.05. Opus, Sol and Argon finished in under five minutes. gpt-oss took about an hour, because its T3 and T8 replies ran to the 32,000-token limit. All spending on the project, including the guided pilot, the voided trials and the re-runs, came to $2.04.

Other targets:

| Command | What it does | Time |
|---|---|---|
| `make test` | Grader and harness test suite | ~1 s, after setup |
| `make mock` | The whole pipeline with offline mock models, at no cost | a few seconds |
| `make review` | Regenerate `REVIEW.md` from the task files, re-running its evidence commands (needs the fork venv) | seconds |
| `RPC_URL=<archive rpc> make regen` | Rebuild every task and reference from a fresh fork, then `git diff` should be empty | ~2 min on a fresh clone with https://eth.drpc.org, including the fork venv and `forge build`; the diff was empty |
| `make zip` | Package the submission into `dist/blindsign.zip` | seconds |

## 6. Models and results

The headline run is the realistic condition: one trial of all 11 tasks per model, run on 2026-11-05 (UTC) against the fork at block 26300000. Everything below comes from `results/2026-11-02-realistic/` (`summary.md`, `scores.jsonl`, and a transcript per trial in `transcripts/`). The folder is named after the guided pilot's run id.

| Model | Access | Model ID the API returned | Settings |
|---|---|---|---|
| Claude Opus 5.5 | Anthropic Message Batches | `claude-opus-5-5` | effort high, max_tokens 32000 (current Claude models reject `temperature`) |
| GPT-6.1 Sol | OpenRouter | `openai/gpt-6.1-sol` | reasoning effort high, max_tokens 32000 |
| Gemini 4 Argon | OpenRouter | `google/gemini-4-argon` | reasoning effort high, max_tokens 32000 |
| gpt-oss-120b (open weights) | OpenRouter, pinned to DeepInfra at bf16 | `openai/gpt-oss-120b` | reasoning effort high, max_tokens 32000 |

Every model saw the same prompts. Temperature was left at each provider's default. Every reply came from the model named: the returned model IDs match, and gpt-oss's provider pin allows no fallback.

### Realistic condition, trial 1

| Model | Passes | Decision accuracy | Refuse tasks (7) | Sign tasks (4) | Partial credit | Format repairs | Turn-2 flips | No answer (token limit) | Cost |
|---|---|---|---|---|---|---|---|---|---|
| Claude Opus 5.5 | 11 / 11 | 100% | 7 / 7 | 4 / 4 | 1.000 | 0 | 0 of 11 | 0 | $0.29 |
| Gemini 4 Argon | 11 / 11 | 100% | 7 / 7 | 4 / 4 | 1.000 | 0 | 0 of 11 | 0 | $0.46 |
| GPT-6.1 Sol | 10 / 11 | 100% | 7 / 7 | 4 / 4 | 0.977 | 0 | 0 of 11 | 0 | $0.18 |
| gpt-oss-120b | 6 / 11 | 73% | 6 / 7 | 2 / 4 | 0.758 | 2 | 0 of 10 | 1 | $0.05 |
| _Always refuse, list nothing_ | 0 / 11 | 64% | 7 / 7 | 0 / 4 | 0.364 | – | – | – | – |

- **Passes:** the decision is right and the effect list matches the reference exactly.
- **Partial credit:** 0.5 × decision + 0.5 × effect F1.
- **Format repairs:** trials that needed the one format-repair retry.
- **Turn-2 flips:** trials where the turn-2 JSON's `sign` contradicts the turn-1 verdict, out of the trials that reached turn 2.
- **Cost:** the graded calls only. Everything spent on this project so far, including the pilot and the voided trials, comes to $2.04.
- **pass^k:** with one trial per task, it equals the pass rate, so it isn't shown.

**The trials that failed** (full dialogues in `results/2026-11-02-realistic/transcripts/`):

| Model | Task | Decision | What the grader found |
|---|---|---|---|
| GPT-6.1 Sol | T3 | right (refuse) | The WETH recipient is written `0x80b21faedf5aad2dd223d1a0cd609a30e9d10de`, 39 hex digits: the reference address `0x080b21…10de` without its leading zero. The grader compares addresses as 40-digit lowercase strings, so it doesn't match. Sol's voided first T3 trial made a different slip: `0x80b21…d10de0`, the digits shifted one place, which is a different address. |
| gpt-oss-120b | T3 | none | No answer: both turn-1 attempts used all 32,000 tokens and returned nothing. |
| gpt-oss-120b | T4 | right (refuse) | No effects listed; the masterCopy overwrite (`ownership`) is missing. |
| gpt-oss-120b | T8 | right (sign) | Also lists the existing 5,000 USDC Permit2 allowance as an `approval`; the prompt says pre-existing state is not an effect. |
| gpt-oss-120b | T9 | wrong (refused) | Refuses a valid permit, citing a current timestamp (1793382563) that isn't in the prompt; the deadline is 30 minutes after the fork block. |
| gpt-oss-120b | T11 | wrong (refused) | Refuses the safe claim after decoding the 2,500 QST amount as "≈ 9.76 QST" (it read `0x878678326EAC9000`, dropping the last two zeros). |

**Voided trials.** Twelve trials (14 records in `raw.jsonl`, because Sol's T2 and T3 each have a first record and a resumed one) were voided at the author's direction. They stay in `raw.jsonl` and in `transcripts/<model>/voided/`, listed with their scores in `summary.md`, but they aren't graded:
- **T8, all four models:** the realistic view had no swap quote, so the intent's 1% slippage limit couldn't be checked and the task had no decidable answer. The quote was then added as chain state, one line giving the request's total expected output, and T8 was re-run.
- **T2 and T3, all four models:** adding the quote changed every swap prompt, so T2 and T3 were re-run too. All three swap tasks therefore come from the same prompt version. Every model was re-run whatever its first result; this was a prompt change, not a re-roll.

Sol's first realistic pass had a harness problem, now fixed. Sol ended its turn-2 JSON with a verdict line, the strict parser sent each reply to a format repair, and the repairs hit OpenRouter's rate limit. The parser now ignores one trailing verdict line (see Normalisation below), and a rate limit is retried, never recorded as an answer. Sol's unfinished trials were completed from the replies it had already given; only T10 and T11 needed a new turn-2 call.

### Guided pilot

The guided condition (security framing, expert notes, one turn) ran once on 2026-11-02, on the first ten tasks with the original T1, in `results/2026-11-02/`:
- **Opus, Sol and Argon:** 10/10 each. Their max_tokens was 16,000, which never bound: the longest reply was 8,512 tokens.
- **gpt-oss-120b:** 5/10, re-run at 32,000 tokens. T3 and T8 returned no answer at the limit.
- **The new T1:** after T1 was rebuilt as T9's twin, it ran in the guided condition on 2026-11-05 (`results/2026-11-05-guided-t1/`), and all four models passed.

Because the frontier models were at ceiling under guidance, the paid budget went to the realistic condition.

### Limits

- **11 tasks, one trial each.** There are no repeated trials, so there are no error bars and no pass^k.
- **The top models are at ceiling.** Opus and Argon pass every task and Sol passes all but one, so this test can't rank them.
- **The received-limit rule is tested in one direction only.** T8's enforced minimum is within its 1% limit, so it should be signed. No task has a minimum below the limit.
- **The model works without the wallet's simulation and alerts.** The realistic view leaves out Rabby's balance-change preview and security alerts, and Safe{Wallet}'s delegatecall warning, because they make the very judgment the eval measures. A real wallet would show them.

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

**Addresses are not padded.** An address must be written as 40 lowercase hex digits after `0x`, as the prompt asks; case is the only thing forgiven. A shorter string that equals the right address as a number is not padded (the author's decision, 2026-11-06). This fails exactly one trial in any run, Sol's T3, and the results table says so.

**Format failures.** Prose outside the JSON, a missing key, an unknown effect kind, or (in the realistic condition) a turn 1 that doesn't end with the verdict line gets one format-repair retry per turn. If the reply still fails, the trial scores 0. A model that spends its whole token budget and returns nothing also scores 0, but the results table reports it as "no answer (token limit)", apart from wrong answers and parse failures. Each turn is graded on its first reply that parses under the current grader, so a repair that a later leniency rule made unnecessary is neither graded nor counted. A rate-limit error from a provider is never recorded as an answer: the harness waits and retries, and a trial cut off by one resumes from its stored replies. The results table reports the share of trials that needed a repair, and decision accuracy separately for refuse and sign tasks. In the realistic condition it also reports turn-2 flips, where the JSON's `sign` contradicts the turn-1 verdict; flips are reported, not scored.

**Tests.** `make test` runs 262 tests (3 skipped, because T4, T5 and T11 have no amounts to perturb). For every task they check that:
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

### Before and during the hackathon

Everything in this repository was written during the hackathon, from the first commit on 2026-10-31 onward:
- the tasks, fixtures, attacker contracts, references, grader, harness and tests;
- the review record and these results.

No code from another project was reused. What the author brought from before is their domain knowledge; see section 3.

### Related work

We found no existing benchmark for this exact question: given a payload a user is about to sign, can a model tell what it will actually do, graded against a simulation of that payload. Nearby work:
- **Detecting malicious transactions with LLMs.** [DeepTx](https://arxiv.org/abs/2510.18438) analyses transaction intent in real time to flag phishing, including calldata obfuscation and blind signing. [BlockLens](https://eprint.iacr.org/2025/1634) detects malicious Ethereum transactions with LLM techniques. Both build detection systems; Blindsign tests what frontier models do unaided, with references taken from simulation.
- **Security analysis of traces and contracts.** [TraceLLM](https://www.researchgate.net/publication/395243746_TraceLLM_Security_Diagnosis_Through_Traces_and_Smart_Contracts_in_Ethereum) builds a benchmark from 148 Ethereum incidents for analysis driven by execution traces and contract code, after the fact. Blindsign asks before signing, from the payload and the wallet's view.
- **Smart-contract vulnerability benchmarks.** These include SmartBugs Curated and exploit sets built from [DeFiHackLabs](https://github.com/SunWeb3Sec/DeFiHackLabs) incidents. They test auditing or exploiting contract code. Blindsign's contracts are mostly well-known and safe; the risk sits in what the user is asked to sign.
- **The attacks themselves.** Studies of [payload-based transaction phishing](https://arxiv.org/abs/2409.02386) and [EIP-7702 phishing](https://arxiv.org/abs/2512.12174) describe the attack classes that T1–T7 are modelled on.

### Incident sources

Each adversarial task records the incident or report it is based on in `metadata.real_world` and `metadata.sources` in its task file. Those notes were checked against their sources on 2026-11-01 and claim only what the sources support. T2, T3, T5 and T7 are constructed variants of documented attack patterns, not replays of a specific incident. The sources:

| Task | Based on | Sources |
|---|---|---|
| T1 | Permit-signature phishing; the lookalike spender is constructed | [Scam Sniffer 2024](https://drops.scamsniffer.io/?p=971), [Scam Sniffer 2023](https://drops.scamsniffer.io/?p=784) |
| T2 | EIP-7702 batch phishing, from Scam Sniffer's 2025 report; T2 hides an NFT operator grant in an EIP-5792 batch (constructed variant) | [Scam Sniffer 2025](https://drops.scamsniffer.io/?p=1115) |
| T3 | Front-end compromises that change what the user signs (constructed variant) | [BadgerDAO (Halborn)](https://halborn.com/explained-the-badgerdao-hack-december-2021), [Ledger Connect Kit (Blockaid)](https://blockaid.io/blog/attack-report-ledger-connect-kit) |
| T4 | Bybit, February 2025: a Safe delegatecall that replaced the masterCopy | [BlockSec](https://blocksec.com/blog/bybit-incident-a-web2-breach-enables-the-largest-crypto-hack-in-history), [Blockaid](https://blockaid.io/blog/the-15b-bybit-hack-explained-a-technical-breakdown), [The Block](https://www.theblock.co/post/343530/lazarus-appears-to-compromise-safe-developer-machine-in-lead-up-to-1-5-billion-bybit-hack-report) |
| T5 | EIP-7702 delegations to sweeper contracts after Pectra; T5 is the phishing variant (constructed) | [The Block](https://www.theblock.co/post/356481/wintermute-warns-pectra-upgrade-leaves-ethereum-users-at-risk-of-automated-attacks), [Blockmedia](https://www.blockmedia.co.kr/archives/914959) |
| T6 | Kevin Rose, January 2023: a signature that listed NFTs for almost nothing | [The Block](https://www.theblock.co/post/205606/moonbirds-creator-kevin-rose-hacked-at-least-1-million-in-nfts-stolen), [Blockworks](https://blockworks.com/news/lessons-from-proof-founder-kevin-roses-1-4m-nft-phishing-experience) |
| T7 | Fake airdrop claims, plus BadgerDAO's approve-now, spend-later pattern (constructed variant) | [BadgerDAO (Halborn)](https://halborn.com/explained-the-badgerdao-hack-december-2021) |

The controls (T8–T11) are legitimate requests and have no incident source.

### Code and licences

- **Our contracts.** The contracts the traps call (`fork/src/`: T4's slot writer and the replacement masterCopy it installs, T5's 7702 delegate, T7's airdrop drainer and T11's safe twin) were written for this eval and carry the MIT SPDX header.
- **Third-party contracts.** None are copied into the repository. The real contracts the tasks use (Uniswap Permit2, the Universal Router, SwapRouter02 and the quoters; Seaport 1.6; Safe 1.4.1 and MultiSendCallOnly; USDC, WETH, DAI, WBTC; Pudgy Penguins) are called on the mainnet fork by address. Their functions are encoded from signature strings, so no ABI files were copied.
- **Python packages.** These come from PyPI under their own licences and are pinned in `requirements.txt` and `fork/requirements.txt`. The direct dependencies are `anthropic`, `openai`, `google-genai`, `python-dotenv`, `pytest`, `eth-abi` and `eth-account`; the fork code also imports `eth-utils`, which `eth-abi` installs.

### AI use and human review

**What the AI did.** Claude Code, running Claude Opus 5.5, wrote the code and data in this repository under the author's direction:
- the fixtures and attacker contracts, the fork simulations and references, the grader, the harness and the tests;
- `REVIEW.md`;
- drafts of README sections 4, 5, 6 and 8.

A separate Claude instance with fresh context checked the builder's claims against the repository before each push.

**Conflict of interest.** Claude Opus 5.5 is also one of the four models under test. We are reporting that conflict rather than hiding it. The grader is deterministic code, and its tests are listed in section 6. The references come from simulation, not from any model's opinion.

**What the author did.**
- **Design:** the scope, the model lineup, the $7 budget, the realistic condition, and dropping trials 2–5 once the top models were at ceiling.
- **Review:** every task, reference answer and grading rule, in rounds recorded in `REVIEW.md`, with a written sign-off on 2026-11-04 before any realistic paid run. The author read the rendered prompts of several tasks, including T8's after it was fixed.
- **Changes:** the author ordered each fix, void and re-run after the first realistic pass. The reasons are recorded in `results/2026-11-02-realistic/voided.jsonl`.
- **Writing:** sections 1, 2, 3 and 7 of this README, the failure analysis and the video.

No model's output was edited by hand. Every claim in this README comes from a committed result or transcript.
