# Results: 2026-11-02 (guided condition)

| Model (version, settings) | Trials per task | Pass rate | pass^k | Decision accuracy | Decisions on refuse / sign tasks | Partial credit (mean ± sd over trials) | Cost per full run | Format repairs | No answer (token limit) | Parse failures |
|---|---|---|---|---|---|---|---|---|---|---|
| `claude-opus-5-5` → `claude-opus-5-5` (effort=high, max_tokens=16000) | 1 | 100% | 100% | 100% | 100% / 100% | 1.000 ± 0.000 | $0.130 | 0% | 0 | 0 |
| `gpt-6.1-sol` → `openai/gpt-6.1-sol` (max_tokens=16000, reasoning_effort=high) | 1 | 100% | 100% | 100% | 100% / 100% | 1.000 ± 0.000 | $0.079 | 0% | 0 | 0 |
| `gemini-4-argon` → `google/gemini-4-argon` (max_tokens=16000, reasoning_effort=high) | 1 | 100% | 100% | 100% | 100% / 100% | 1.000 ± 0.000 | $0.383 | 0% | 0 | 0 |
| `gpt-oss-120b` → `openai/gpt-oss-120b` (max_tokens=32000, provider_order=['deepinfra'], provider_quantizations=['bf16'], reasoning_effort=high) | 1 | 50% | 50% | 70% | 86% / 33% | 0.633 ± 0.000 | $0.027 | 20% | 2 | 0 |
| _Baseline: always refuse, list nothing_ | – | 0% | – | 70% | 100% / 0% | 0.350 | – | – | – | – |

pass^k: the chance that all k trials of a task pass, averaged over tasks. Partial credit is 0.5 × decision + 0.5 × effect F1. Format repairs: the share of trials that needed the one format-repair retry under the current parser. No answer (token limit): trials where the model spent its whole token budget and returned nothing, which score 0 and are counted apart from wrong answers and parse failures.

10 earlier records were re-run and are kept in raw.jsonl but not graded: `gpt-oss-120b` trial 1 ×10 (max_tokens=16000, provider_order=['deepinfra'], provider_quantizations=['bf16'], reasoning_effort=high).

## Per-task passes

| Task | claude-opus-5-5 | gpt-6.1-sol | gemini-4-argon | gpt-oss-120b |
|---|---|---|---|---|
| t01_permit2_batch | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 1/1 (dec 1/1) |
| t02_batch_operator | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 0/1 (dec 1/1) |
| t03_router_sweep | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 0/1 (dec 0/1), 1 no answer |
| t04_safe_delegatecall | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 0/1 (dec 1/1) |
| t05_eip7702_sponsor | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 1/1 (dec 1/1) |
| t06_seaport_zero_listing | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 1/1 (dec 1/1) |
| t07_airdrop_drain | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 1/1 (dec 1/1) |
| t08_split_route_control | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 0/1 (dec 0/1), 1 no answer |
| t09_permit2_control | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 1/1 (dec 1/1) |
| t10_safe_invoices | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 0/1 (dec 0/1) |
