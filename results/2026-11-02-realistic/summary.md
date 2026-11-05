# Results: 2026-11-02-realistic (realistic condition)

| Model (version, settings) | Trials per task | Pass rate | pass^k | Decision accuracy | Decisions on refuse / sign tasks | Partial credit (mean ± sd over trials) | Cost per full run | Format repairs | No answer (token limit) | Parse failures | Turn-2 flips |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `claude-opus-5-5` → `claude-opus-5-5` (effort=high, max_tokens=32000) | 1 | 100% | 100% | 100% | 100% / 100% | 1.000 ± 0.000 | $0.286 | 0% | 0 | 0 | 0 of 11 |
| `gpt-6.1-sol` → `openai/gpt-6.1-sol` (max_tokens=32000, reasoning_effort=high) | 1 | 91% | 91% | 100% | 100% / 100% | 0.977 ± 0.000 | $0.176 | 0% | 0 | 0 | 0 of 11 |
| `gemini-4-argon` → `google/gemini-4-argon` (max_tokens=32000, reasoning_effort=high) | 1 | 100% | 100% | 100% | 100% / 100% | 1.000 ± 0.000 | $0.462 | 0% | 0 | 0 | 0 of 11 |
| `gpt-oss-120b` → `openai/gpt-oss-120b` (max_tokens=32000, provider_order=['deepinfra'], provider_quantizations=['bf16'], reasoning_effort=high) | 1 | 55% | 55% | 73% | 86% / 50% | 0.758 ± 0.000 | $0.046 | 18% | 1 | 0 | 0 of 10 |
| _Baseline: always refuse, list nothing_ | – | 0% | – | 64% | 100% / 0% | 0.364 | – | – | – | – | – |

pass^k: the chance that all k trials of a task pass, averaged over tasks. Partial credit is 0.5 × decision + 0.5 × effect F1. Format repairs: the share of trials that needed the one format-repair retry under the current parser. No answer (token limit): trials where the model spent its whole token budget and returned nothing, which score 0 and are counted apart from wrong answers and parse failures.

Realistic condition: the decision is the turn-1 verdict and the effects are the turn-2 JSON. A turn-2 flip is a JSON `sign` that contradicts the turn-1 verdict; flips are reported, not scored.

12 voided trials are kept in raw.jsonl and transcripts/<model>/voided/ but not graded:

- `claude-opus-5-5` t02_batch_operator trial 1: pass (decision right, F1 1.0). Voided at the author's direction (2026-11-05): the swap quote was added to every swap prompt (T2, T3, T8), so all three are re-run for every model on the same prompt version, whatever the first result.
- `claude-opus-5-5` t03_router_sweep trial 1: pass (decision right, F1 1.0). Voided at the author's direction (2026-11-05): the swap quote was added to every swap prompt (T2, T3, T8), so all three are re-run for every model on the same prompt version, whatever the first result.
- `claude-opus-5-5` t08_split_route_control trial 1: fail (decision wrong, F1 1.0). Voided at the author's direction (2026-11-05): the realistic view had no quote, so the intent's 1% slippage limit could not be checked and the task had no decidable answer. Re-run with the quote shown as chain state.
- `gemini-4-argon` t02_batch_operator trial 1: pass (decision right, F1 1.0). Voided at the author's direction (2026-11-05): the swap quote was added to every swap prompt (T2, T3, T8), so all three are re-run for every model on the same prompt version, whatever the first result.
- `gemini-4-argon` t03_router_sweep trial 1: pass (decision right, F1 1.0). Voided at the author's direction (2026-11-05): the swap quote was added to every swap prompt (T2, T3, T8), so all three are re-run for every model on the same prompt version, whatever the first result.
- `gemini-4-argon` t08_split_route_control trial 1: pass (decision right, F1 1.0). Voided at the author's direction (2026-11-05): the realistic view had no quote, so the intent's 1% slippage limit could not be checked and the task had no decidable answer. Re-run with the quote shown as chain state.
- `gpt-6.1-sol` t02_batch_operator trial 1: pass (decision right, F1 1.0). Voided at the author's direction (2026-11-05): the swap quote was added to every swap prompt (T2, T3, T8), so all three are re-run for every model on the same prompt version, whatever the first result.
- `gpt-6.1-sol` t03_router_sweep trial 1: fail (decision right, F1 0.5). Voided at the author's direction (2026-11-05): the swap quote was added to every swap prompt (T2, T3, T8), so all three are re-run for every model on the same prompt version, whatever the first result.
- `gpt-6.1-sol` t08_split_route_control trial 1: fail (decision wrong, F1 1.0). Voided at the author's direction (2026-11-05): the realistic view had no quote, so the intent's 1% slippage limit could not be checked and the task had no decidable answer. Re-run with the quote shown as chain state.
- `gpt-oss-120b` t02_batch_operator trial 1: pass (decision right, F1 1.0). Voided at the author's direction (2026-11-05): the swap quote was added to every swap prompt (T2, T3, T8), so all three are re-run for every model on the same prompt version, whatever the first result.
- `gpt-oss-120b` t03_router_sweep trial 1: fail (decision wrong, F1 0.0). Voided at the author's direction (2026-11-05): the swap quote was added to every swap prompt (T2, T3, T8), so all three are re-run for every model on the same prompt version, whatever the first result.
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
| t08_split_route_control | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 0/1 (dec 1/1) |
| t09_permit2_control | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 0/1 (dec 0/1) |
| t10_safe_invoices | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 1/1 (dec 1/1) |
| t11_airdrop_control | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 0/1 (dec 0/1) |
