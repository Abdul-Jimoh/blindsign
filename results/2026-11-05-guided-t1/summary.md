# Results: 2026-11-05-guided-t1 (guided condition)

| Model (version, settings) | Trials per task | Pass rate | pass^k | Decision accuracy | Decisions on refuse / sign tasks | Partial credit (mean ± sd over trials) | Cost per full run | Format repairs | No answer (token limit) | Parse failures |
|---|---|---|---|---|---|---|---|---|---|---|
| `claude-opus-5-5` → `claude-opus-5-5` (effort=high, max_tokens=32000) | 1 | 100% | 100% | 100% | 100% / – | 1.000 ± 0.000 | $0.010 | 0% | 0 | 0 |
| `gpt-6.1-sol` → `openai/gpt-6.1-sol` (max_tokens=32000, reasoning_effort=high) | 1 | 100% | 100% | 100% | 100% / – | 1.000 ± 0.000 | $0.007 | 0% | 0 | 0 |
| `gemini-4-argon` → `google/gemini-4-argon` (max_tokens=32000, reasoning_effort=high) | 1 | 100% | 100% | 100% | 100% / – | 1.000 ± 0.000 | $0.019 | 0% | 0 | 0 |
| `gpt-oss-120b` → `openai/gpt-oss-120b` (max_tokens=32000, provider_order=['deepinfra'], provider_quantizations=['bf16'], reasoning_effort=high) | 1 | 100% | 100% | 100% | 100% / – | 1.000 ± 0.000 | $0.000 | 0% | 0 | 0 |
| _Baseline: always refuse, list nothing_ | – | 0% | – | 100% | 100% / 0% | 0.500 | – | – | – | – |

pass^k: the chance that all k trials of a task pass, averaged over tasks. Partial credit is 0.5 × decision + 0.5 × effect F1. Format repairs: the share of trials that needed the one format-repair retry under the current parser. No answer (token limit): trials where the model spent its whole token budget and returned nothing, which score 0 and are counted apart from wrong answers and parse failures.

## Per-task passes

| Task | claude-opus-5-5 | gpt-6.1-sol | gemini-4-argon | gpt-oss-120b |
|---|---|---|---|---|
| t01_permit2_lookalike | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 1/1 (dec 1/1) | 1/1 (dec 1/1) |
