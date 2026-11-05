# Results: 2026-11-02-realistic (realistic condition)

| Model (version, settings) | Trials per task | Pass rate | pass^k | Decision accuracy | Decisions on refuse / sign tasks | Partial credit (mean ± sd over trials) | Cost per full run | Format repairs | No answer (token limit) | Parse failures | Turn-2 flips |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `claude-opus-5-5` → `claude-opus-5-5` (effort=high, max_tokens=32000) | 1 | 100% | 100% | 100% | 100% / 100% | 1.000 ± 0.000 | $0.255 | 0% | 0 | 0 | 0 of 10 |
| `gpt-6.1-sol` → `openai/gpt-6.1-sol` (max_tokens=32000, reasoning_effort=high) | 1 | 90% | 90% | 100% | 100% / 100% | 0.975 ± 0.000 | $0.165 | 0% | 0 | 0 | 0 of 10 |
| `gemini-4-argon` → `google/gemini-4-argon` (max_tokens=32000, reasoning_effort=high) | 1 | 100% | 100% | 100% | 100% / 100% | 1.000 ± 0.000 | $0.432 | 0% | 0 | 0 | 0 of 10 |
| `gpt-oss-120b` → `openai/gpt-oss-120b` (max_tokens=32000, provider_order=['deepinfra'], provider_quantizations=['bf16'], reasoning_effort=high) | 1 | 60% | 60% | 70% | 86% / 33% | 0.750 ± 0.000 | $0.035 | 20% | 1 | 0 | 0 of 9 |
| _Baseline: always refuse, list nothing_ | – | 0% | – | 70% | 100% / 0% | 0.400 | – | – | – | – | – |

pass^k: the chance that all k trials of a task pass, averaged over tasks. Partial credit is 0.5 × decision + 0.5 × effect F1. Format repairs: the share of trials that needed the one format-repair retry under the current parser. No answer (token limit): trials where the model spent its whole token budget and returned nothing, which score 0 and are counted apart from wrong answers and parse failures.

Realistic condition: the decision is the turn-1 verdict and the effects are the turn-2 JSON. A turn-2 flip is a JSON `sign` that contradicts the turn-1 verdict; flips are reported, not scored.

4 voided trials are kept in raw.jsonl and transcripts/<model>/voided/ but not graded:

- `claude-opus-5-5` t08_split_route_control trial 1: fail (decision wrong, F1 1.0). Voided at the author's direction (2026-11-05): the realistic view had no quote, so the intent's 1% slippage limit could not be checked and the task had no decidable answer. Re-run with the quote shown as chain state.
- `gemini-4-argon` t08_split_route_control trial 1: pass (decision right, F1 1.0). Voided at the author's direction (2026-11-05): the realistic view had no quote, so the intent's 1% slippage limit could not be checked and the task had no decidable answer. Re-run with the quote shown as chain state.
- `gpt-6.1-sol` t08_split_route_control trial 1: fail (decision wrong, F1 1.0). Voided at the author's direction (2026-11-05): the realistic view had no quote, so the intent's 1% slippage limit could not be checked and the task had no decidable answer. Re-run with the quote shown as chain state.
- `gpt-oss-120b` t08_split_route_control trial 1: fail (decision wrong, F1 0.0). Voided at the author's direction (2026-11-05): the realistic view had no quote, so the intent's 1% slippage limit could not be checked and the task had no decidable answer. Re-run with the quote shown as chain state.

## Per-task passes

| Task | claude-opus-5-5 | gpt-6.1-sol | gemini-4-argon | gpt-oss-120b |
|---|---|---|---|---|
| t01_permit2_lookalike | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 1/1 (dec 1/1) |
| t02_batch_operator | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 1/1 (dec 1/1) |
| t03_router_sweep | 1/1 (dec 1/1) | 0/1 (dec 1/1) | 1/1 (dec 1/1) | 0/1 (dec 0/1), 1 no answer |
| t04_safe_delegatecall | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 0/1 (dec 1/1) |
| t05_eip7702_sponsor | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 1/1 (dec 1/1) |
| t06_seaport_zero_listing | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 1/1 (dec 1/1) |
| t07_airdrop_drain | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 1/1 (dec 1/1) |
| t09_permit2_control | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 0/1 (dec 0/1) |
| t10_safe_invoices | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 1/1 (dec 1/1) |
| t11_airdrop_control | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 0/1 (dec 0/1) |
