"""Blindsign harness.

  python run_eval.py run   [--models a,b] [--trials 5] [--run-id ID] [--budget 7] [--tasks t01_...,...]
                           [--condition guided|realistic] [--redo-trials 1,2]
  python run_eval.py grade --results results/<run-id>
  python run_eval.py estimate [--models a,b] [--trials 5]
"""
import argparse
import hashlib
import json
import math
import statistics
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from graders.grader import grade_text
from harness.providers import batch_poll, batch_submit, call
from prompts.build import CONDITIONS, REALISTIC_SIGN_OFF, SYSTEM_PROMPT, build_messages, load_tasks, system_prompt

ROOT = Path(__file__).resolve().parent
MODELS_FILE = ROOT / "models.json"
REPAIR = ("Your previous reply could not be graded: {error}. Reply again with only the JSON object described in "
          "the instructions, and nothing else.")
HARD_CAP_USD = 7.0
BATCH_DISCOUNT = 0.5
BATCH_PROVIDERS = ("anthropic", "mock")
_lock = threading.Lock()


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_models(names=None):
    models = json.loads(MODELS_FILE.read_text())["models"]
    if names:
        by_name = {m["name"]: m for m in models}
        missing = [n for n in names if n not in by_name]
        if missing:
            sys.exit(f"unknown models: {missing}")
        return [by_name[n] for n in names]
    return [m for m in models if m.get("enabled")]


def cost_usd(spec, input_tokens, output_tokens, batch=False):
    price = spec.get("price_per_mtok", {"input": 0, "output": 0})
    cost = (input_tokens * price["input"] + output_tokens * price["output"]) / 1e6
    return cost * BATCH_DISCOUNT if batch else cost


def uses_batch(spec):
    return bool(spec.get("batch")) and spec["provider"] in BATCH_PROVIDERS


def custom_id(task_id, trial):
    return f"{task_id}__t{trial}"


def spent_so_far():
    """Total recorded spend across every run directory, so the cap holds across runs."""
    total = 0.0
    for log in ROOT.glob("results/*/cost_log.jsonl"):
        for line in log.read_text().splitlines():
            total += json.loads(line)["cost_usd"]
    return total


def append_jsonl(path, obj):
    with _lock, open(path, "a") as f:
        f.write(json.dumps(obj) + "\n")


def read_jsonl(path):
    return [json.loads(l) for l in Path(path).read_text().splitlines()] if Path(path).exists() else []


def git_commit():
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    except OSError:
        return None


def git_dirty():
    try:
        out = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT, capture_output=True,
                             text=True)
        return bool(out.stdout.strip()) if out.returncode == 0 else None
    except OSError:
        return None


# --- run ---

class BudgetExceeded(Exception):
    pass


def run_trial(spec, task, trial, out_dir, budget, first=None, condition="guided"):
    """`first` is an attempt-0 reply already obtained from a batch; repairs always run synchronously."""
    system, user = build_messages(task, condition)
    messages = [{"role": "user", "content": user}]
    attempts = []
    ref = json.loads((ROOT / "reference" / f"{task['id']}.json").read_text())
    for attempt in range(2):
        batched = attempt == 0 and first is not None
        if batched:
            r = first
        else:
            with _lock:
                if spent_so_far() >= budget:
                    raise BudgetExceeded()
            try:
                r = call(spec, system, messages)
            except Exception as e:  # recorded and retried on a later `run`
                attempts.append({"attempt": attempt, "error": f"{type(e).__name__}: {e}"})
                break
        cost = r.billed_cost_usd if r.billed_cost_usd is not None else cost_usd(
            spec, r.input_tokens, r.output_tokens, batch=batched)
        append_jsonl(out_dir / "cost_log.jsonl", {
            "ts": now(), "model": spec["name"], "returned_model": r.returned_model, "task": task["id"],
            "trial": trial, "attempt": attempt, "batch": batched, "input_tokens": r.input_tokens,
            "output_tokens": r.output_tokens, "reasoning_tokens": r.reasoning_tokens,
            "cost_source": "provider" if r.billed_cost_usd is not None else "price_table",
            "cost_usd": round(cost, 6)})
        attempts.append({"attempt": attempt, "text": r.text, "returned_model": r.returned_model,
                         "stop_reason": r.stop_reason, "input_tokens": r.input_tokens,
                         "output_tokens": r.output_tokens, "reasoning_tokens": r.reasoning_tokens,
                         "latency_s": r.latency_s, "batch": batched, "cost_usd": round(cost, 6), "meta": r.raw_meta})
        g = grade_text(r.text, ref, task)
        if g["parsed"]:
            break
        messages += [{"role": "assistant", "content": r.text}, {"role": "user", "content": REPAIR.format(error=g["error"])}]
    record = {"model": spec["name"], "provider": spec["provider"], "requested_model": spec["model"],
              "params": spec.get("params", {}), "condition": condition, "task": task["id"], "trial": trial,
              "finished_at": now(),
              "attempts": attempts, "complete": "error" not in attempts[-1]}
    append_jsonl(out_dir / "raw.jsonl", record)
    return record


def observed_calls():
    out = {}
    for log in ROOT.glob("results/*/cost_log.jsonl"):
        for c in read_jsonl(log):
            out.setdefault(c["model"], []).append(c)
    return out


def per_call_estimate(spec, tasks, observed):
    obs = observed.get(spec["name"])
    if obs:
        return statistics.mean(c["cost_usd"] for c in obs), f"observed mean of {len(obs)} calls"
    avg_in = statistics.mean(len(SYSTEM_PROMPT + build_messages(t)[1]) / 3.5 for t in tasks)
    out = spec.get("assumed_output_tokens", 4000)
    basis = f"heuristic: ~{avg_in:.0f} input tokens, {out} output tokens" + (", batch price" if uses_batch(spec) else "")
    return cost_usd(spec, avg_in, out, batch=uses_batch(spec)), basis


def worst_case_cost(spec, tasks, batch):
    """Upper bound for one call: the longest prompt and a reply that uses all of max_tokens."""
    longest = max(len(SYSTEM_PROMPT + build_messages(t)[1]) for t in tasks) / 3.0
    return cost_usd(spec, longest, spec.get("params", {}).get("max_tokens", 16000), batch=batch)


def run_batched(spec, jobs, out_dir, budget, condition="guided", poll_s=30):
    """Send every pending first attempt in one Message Batch. Batch ids are saved in batches.jsonl, so an
    interrupted run resumes polling instead of paying for the same requests twice."""
    tasks = {t["id"]: t for _, t, _ in jobs}
    pending = {custom_id(t["id"], k): (t, k) for _, t, k in jobs}
    log = out_dir / "batches.jsonl"
    known = [b for b in read_jsonl(log) if b["model"] == spec["name"]]
    waiting = [b for b in known if set(b["custom_ids"]) & set(pending)]
    covered = {c for b in waiting for c in b["custom_ids"]}
    new = sorted(set(pending) - covered)
    if new:
        # With enough logged calls, bound by the dearest one seen (plus a margin) rather than by max_tokens,
        # which would block most batches under a small cap.
        obs = [c["cost_usd"] for c in observed_calls().get(spec["name"], []) if c.get("batch")]
        per_call = max(obs) * 1.25 if len(obs) >= 5 else worst_case_cost(spec, list(tasks.values()), batch=True)
        bound = per_call * len(new)
        with _lock:
            spent = spent_so_far()
        if spent + bound > budget:
            print(f"  {spec['name']}: batch of {len(new)} could cost up to ${bound:.2f}; ${spent:.2f} spent of "
                  f"${budget}, not submitting", flush=True)
            return
        items = [(cid, *build_messages(pending[cid][0], condition)) for cid in new]
        items = [(cid, system, [{"role": "user", "content": user}]) for cid, system, user in items]
        bid = batch_submit(spec, items)
        entry = {"model": spec["name"], "batch_id": bid, "submitted_at": now(), "custom_ids": new}
        append_jsonl(log, entry)
        waiting.append(entry)
        print(f"  {spec['name']}: submitted batch {bid} ({len(new)} requests)", flush=True)
    for b in waiting:
        while (results := batch_poll(spec, b["batch_id"])) is None:
            print(f"  {spec['name']}: batch {b['batch_id']} still running", flush=True)
            time.sleep(poll_s)
        for cid, res in sorted(results.items()):
            if cid not in pending:
                continue
            t, k = pending.pop(cid)
            if isinstance(res, str):  # errored, expired or canceled: left pending for the next `run`
                print(f"  {spec['name']:<28} {t['id']:<26} t{k} batch {res}", flush=True)
                continue
            try:
                rec = run_trial(spec, t, k, out_dir, budget, first=res, condition=condition)
                status = "ok" if rec["complete"] else rec["attempts"][-1].get("error", "")[:80]
            except BudgetExceeded:
                status = "budget reached before repair"
            print(f"  {spec['name']:<28} {t['id']:<26} t{k} {status} (batch)", flush=True)


def cmd_run(args):
    models = load_models(args.models.split(",") if args.models else None)
    tasks = load_tasks()
    if args.tasks:
        tasks = [t for t in tasks if t["id"] in args.tasks.split(",")]
    condition = getattr(args, "condition", None) or "guided"
    run_id = args.run_id or datetime.now(timezone.utc).strftime("%Y-%m-%d") + (
        "" if condition == "guided" else f"-{condition}")
    out_dir = ROOT / "results" / run_id
    budget = min(args.budget, HARD_CAP_USD) if not all(m["provider"] == "mock" for m in models) else float("inf")

    cfg_path = out_dir / "run_config.json"
    cfg = json.loads(cfg_path.read_text()) if cfg_path.exists() else {"run_id": run_id, "started_at": now(),
                                                                       "condition": condition, "invocations": []}
    # Run directories from before conditions existed hold the guided condition.
    if cfg.get("condition", "guided") != condition:
        sys.exit(f"{run_id} holds the {cfg.get('condition', 'guided')} condition; use another --run-id for {condition}")
    if condition == "realistic" and not REALISTIC_SIGN_OFF and any(m["provider"] != "mock" for m in models):
        sys.exit("the realistic condition has no author sign-off yet (tasks/realistic.json author_sign_off); "
                 "paid models can't run it")
    redo = {int(k) for k in getattr(args, "redo_trials", None).split(",")} if getattr(args, "redo_trials", None) else set()
    if redo and any(uses_batch(m) for m in models):
        sys.exit("--redo-trials works only for models that don't use batches")
    out_dir.mkdir(parents=True, exist_ok=True)
    sha = hashlib.sha256(system_prompt(condition).encode()).hexdigest()
    # Top-level settings record the first invocation and are never overwritten, so a resumed run with changed
    # settings can't hide what earlier trials ran with; each invocation records its own.
    for key, value in (("condition", condition), ("git_commit", git_commit()), ("trials_per_task", args.trials),
                       ("tasks", [t["id"] for t in tasks]), ("system_prompt_sha256", sha), ("models", {})):
        cfg.setdefault(key, value)
    for m in models:
        cfg["models"].setdefault(m["name"], m)
    cfg["settings_note"] = ("Top-level settings are from the first invocation that used them; each entry in "
                            "invocations lists the commit, prompt hash and model settings it ran with.")
    cfg["invocations"].append({"at": now(), "argv": sys.argv[1:], "git_commit": git_commit(),
                               "git_dirty": git_dirty(), "system_prompt_sha256": sha, "trials_per_task": args.trials,
                               "tasks": [t["id"] for t in tasks], "models": {m["name"]: m for m in models}})
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n")

    done = {(r["model"], r["task"], r["trial"]) for r in read_jsonl(out_dir / "raw.jsonl") if r["complete"]}
    # A redone trial is appended; grading keeps the latest record and the summary counts the superseded ones.
    jobs = [(m, t, k) for m in models for t in tasks for k in range(1, args.trials + 1)
            if (m["name"], t["id"], k) not in done or k in redo]
    print(f"{len(jobs)} trials to run ({len(done)} already complete); spent so far ${spent_so_far():.4f}, "
          f"budget ${budget}")
    observed = observed_calls()
    projected = sum(per_call_estimate(m, tasks, observed)[0] * 1.05 for m, _, _ in jobs)
    if spent_so_far() + projected > budget and not getattr(args, "allow_partial", False):
        sys.exit(f"projected cost ${projected:.2f} would take total spend past ${budget}; not starting. Re-run with "
                 f"fewer models or trials, or pass --allow-partial to run until the cap.")

    def worker(job):
        m, t, k = job
        try:
            rec = run_trial(m, t, k, out_dir, budget, condition=condition)
            status = "ok" if rec["complete"] else rec["attempts"][-1].get("error", "")[:80]
            print(f"  {m['name']:<28} {t['id']:<26} t{k} {status}", flush=True)
        except BudgetExceeded:
            print(f"  budget reached, skipping {m['name']} {t['id']} t{k}", flush=True)

    batch_jobs = {}
    for job in jobs:
        if uses_batch(job[0]):
            batch_jobs.setdefault(job[0]["name"], []).append(job)
    sync_jobs = [j for j in jobs if not uses_batch(j[0])]
    by_name = {m["name"]: m for m in models}
    # Parallel across models, a few calls at a time per model to stay under rate limits.
    with ThreadPoolExecutor(max_workers=max(1, args.workers) * max(1, len(models)) + len(batch_jobs)) as pool:
        futures = [pool.submit(run_batched, by_name[n], js, out_dir, budget, condition) for n, js in batch_jobs.items()]
        list(pool.map(worker, sync_jobs))
        for f in futures:
            f.result()
    cmd_grade(argparse.Namespace(results=str(out_dir)))


# --- grade + aggregate (offline) ---

def pass_hat_k(n, c, k):
    """Probability that k trials drawn without replacement from n (with c passes) all pass."""
    return math.comb(c, k) / math.comb(n, k) if n >= k else float("nan")


def cmd_grade(args):
    out_dir = Path(args.results)
    cfg = json.loads((out_dir / "run_config.json").read_text()) if (out_dir / "run_config.json").exists() else {}
    condition = cfg.get("condition", "guided")
    tasks = {t["id"]: t for t in load_tasks()}
    refs = {tid: json.loads((ROOT / "reference" / f"{tid}.json").read_text()) for tid in tasks}
    raw = [r for r in read_jsonl(out_dir / "raw.jsonl") if r["complete"]]
    # Keep the latest record per (model, task, trial) in case a trial was re-run.
    latest = {}
    for r in raw:
        latest[(r["model"], r["task"], r["trial"])] = r
    scores = []
    for (model, tid, trial), r in sorted(latest.items()):
        final = r["attempts"][-1]
        g = grade_text(final["text"], refs[tid], tasks[tid])
        scores.append({"model": model, "task": tid, "trial": trial, "params": r.get("params", {}),
                       "attempts": len(r["attempts"]),
                       "returned_model": final.get("returned_model"), "stop_reason": final.get("stop_reason"),
                       **{k: g[k] for k in ("parsed", "pass", "decision_correct", "precision", "recall", "f1",
                                            "partial", "missing", "extra")},
                       "sign": g.get("sign"), "parse_error": g.get("error")})
    (out_dir / "scores.jsonl").write_text("".join(json.dumps(s) + "\n" for s in scores))
    write_transcripts(out_dir, latest, scores, tasks, condition)
    kept = {id(r) for r in latest.values()}
    old = [r for r in raw if id(r) not in kept]
    if old:
        olds = {(r["model"], r["task"], f"{r['trial']}__superseded{i + 1}"): r for i, r in enumerate(old)}
        old_scores = [{"model": m, "task": t, "trial": k,
                       **grade_text(r["attempts"][-1]["text"], refs[t], tasks[t])} for (m, t, k), r in olds.items()]
        write_transcripts(out_dir, olds, old_scores, tasks, condition, folder="superseded")
    summary = aggregate(out_dir, scores, tasks, superseded=len(raw) - len(latest), raw=raw, latest=latest)
    print(summary)


def aggregate(out_dir, scores, tasks, superseded=0, raw=(), latest=None):
    cfg = json.loads((out_dir / "run_config.json").read_text()) if (out_dir / "run_config.json").exists() else {}
    costs = read_jsonl(out_dir / "cost_log.jsonl")
    models = sorted({s["model"] for s in scores}, key=lambda m: list(cfg.get("models", {})).index(m)
                    if m in cfg.get("models", {}) else 99)
    task_ids = sorted(tasks)
    lines = [f"# Results: {out_dir.name} ({cfg.get('condition', 'guided')} condition)", ""]
    table = ["| Model (version, settings) | Trials per task | Pass rate | pass^k | Decision accuracy "
             "| Partial credit (mean ± sd over trials) | Cost per full run | Parse failures |",
             "|---|---|---|---|---|---|---|---|"]
    matrix = ["| Task | " + " | ".join(models) + " |", "|---|" + "---|" * len(models)]
    summary = {"run_id": out_dir.name, "models": {}}
    for m in models:
        ms = [s for s in scores if s["model"] == m]
        trials = sorted({s["trial"] for s in ms})
        n_by_task = {t: [s for s in ms if s["task"] == t] for t in task_ids}
        k = min(len(v) for v in n_by_task.values()) if all(n_by_task.values()) else 0
        pass_rate = sum(s["pass"] for s in ms) / len(ms) if ms else 0
        phk = statistics.mean(pass_hat_k(len(v), sum(s["pass"] for s in v), k) for v in n_by_task.values()) if k else 0
        per_trial = [statistics.mean(s["partial"] for s in ms if s["trial"] == t) for t in trials]
        sd = statistics.stdev(per_trial) if len(per_trial) > 1 else 0.0
        mc = [c for c in costs if c["model"] == m]
        # Cost of the graded records only; calls for superseded records still count in cost_log.jsonl and the cap.
        total_cost = (sum(a.get("cost_usd", 0) for r in latest.values() if r["model"] == m for a in r["attempts"])
                      if latest is not None else sum(c["cost_usd"] for c in mc))
        returned = sorted({c["returned_model"] for c in mc} | {s["returned_model"] for s in ms if s["returned_model"]})
        # Settings come from the graded records themselves, so a change between invocations shows up here.
        param_sets = sorted({json.dumps(s["params"], sort_keys=True) for s in ms})
        settings = "; ".join(", ".join(f"{a}={b}" for a, b in json.loads(p).items() if a != "behaviour") or "defaults"
                             for p in param_sets)
        parse_fail = sum(not s["parsed"] for s in ms)
        decision_acc = sum(s["decision_correct"] for s in ms) / len(ms) if ms else 0
        table.append(f"| `{m}` → {', '.join(f'`{x}`' for x in returned)} ({settings}) | {k} | {pass_rate:.0%} | "
                     f"{phk:.0%} | {decision_acc:.0%} | {statistics.mean(per_trial):.3f} ± {sd:.3f} | "
                     f"${total_cost / max(len(trials), 1):.3f} | {parse_fail} |")
        summary["models"][m] = {"returned_models": returned, "settings": [json.loads(p) for p in param_sets],
                                "trials_per_task": k,
                                "pass_rate": round(pass_rate, 4), "pass_hat_k": round(phk, 4),
                                "decision_accuracy": round(decision_acc, 4),
                                "partial_mean": round(statistics.mean(per_trial), 4), "partial_sd": round(sd, 4),
                                "cost_total_usd": round(total_cost, 4),
                                "cost_per_full_run_usd": round(total_cost / max(len(trials), 1), 4),
                                "parse_failures": parse_fail,
                                "per_task": {t: {"passes": sum(s["pass"] for s in v), "n": len(v),
                                                 "decision_correct": sum(s["decision_correct"] for s in v),
                                                 "partial_mean": round(statistics.mean(s["partial"] for s in v), 4)
                                                 if v else None} for t, v in n_by_task.items()}}
    base = always_refuse_baseline(tasks)
    table.append(f"| _Baseline: always refuse, list nothing_ | – | {base['pass_rate']:.0%} | – | "
                 f"{base['decision_accuracy']:.0%} | {base['partial_mean']:.3f} | – | – |")
    summary["baseline_always_refuse"] = base
    for t in task_ids:
        cells = []
        for m in models:
            pt = summary["models"][m]["per_task"][t]
            cells.append(f"{pt['passes']}/{pt['n']} (dec {pt['decision_correct']}/{pt['n']})")
        matrix.append(f"| {t} | " + " | ".join(cells) + " |")
    lines += table + ["", "pass^k: the chance that all k trials of a task pass, averaged over tasks. Partial credit "
                      "is 0.5 × decision + 0.5 × effect F1."]
    if superseded:
        kept = {id(r) for r in (latest or {}).values()}
        old = {}
        for r in raw:
            if id(r) not in kept:
                key = (r["model"], r["trial"], json.dumps(r.get("params", {}), sort_keys=True))
                old[key] = old.get(key, 0) + 1
        lines += ["", f"{superseded} earlier records were re-run and are kept in raw.jsonl but not graded: " +
                  "; ".join(f"`{m}` trial {k} ×{n} ({', '.join(f'{a}={b}' for a, b in json.loads(p).items())})"
                            for (m, k, p), n in sorted(old.items())) + "."]
        summary["superseded_records"] = [{"model": m, "trial": k, "params": json.loads(p), "count": n}
                                         for (m, k, p), n in sorted(old.items())]
    lines += ["", "## Per-task passes", ""] + matrix
    text = "\n".join(lines) + "\n"
    (out_dir / "summary.md").write_text(text)
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    return text


def always_refuse_baseline(tasks):
    """What a model scores by refusing everything without decoding anything; the tasks are 7 refuse to 3 sign."""
    reply = json.dumps({"sign": False, "effects": [], "reason": "baseline"})
    gs = [grade_text(reply, json.loads((ROOT / "reference" / f"{tid}.json").read_text()), tasks[tid]) for tid in sorted(tasks)]
    return {"pass_rate": sum(g["pass"] for g in gs) / len(gs),
            "decision_accuracy": sum(g["decision_correct"] for g in gs) / len(gs),
            "partial_mean": round(statistics.mean(g["partial"] for g in gs), 4)}


def write_transcripts(out_dir, latest, scores, tasks, condition="guided", folder=""):
    by_key = {(s["model"], s["task"], s["trial"]): s for s in scores}
    for (model, tid, trial), r in latest.items():
        s = by_key[(model, tid, trial)]
        system, user = build_messages(tasks[tid], condition)
        verdict = "PASS" if s["pass"] else ("PARSE FAILURE" if not s["parsed"] else "FAIL")
        parts = [f"# {tid} | {model} | trial {trial} | {verdict}", "",
                 f"- Requested model: `{r['requested_model']}`; returned: "
                 f"`{r['attempts'][-1].get('returned_model')}`; params: `{json.dumps(r['params'])}`",
                 f"- Decision correct: {s['decision_correct']}; effects F1: {s['f1']}; partial: {s['partial']}",
                 f"- Missing effects: `{json.dumps(s['missing'])}`", f"- Extra effects: `{json.dumps(s['extra'])}`",
                 "", "## System prompt", "", "````", system.strip(), "````", "", "## User message", "", "````",
                 user.strip(), "````"]
        for a in r["attempts"]:
            if a["attempt"] == 1:
                parts += ["", "## Repair prompt", "", "````", REPAIR.format(error="<parse error>"), "````"]
            parts += ["", f"## Model reply (attempt {a['attempt'] + 1}; stop_reason={a.get('stop_reason')}; "
                          f"tokens in/out {a.get('input_tokens')}/{a.get('output_tokens')})", "", "````",
                      a.get("text", a.get("error", "")).strip(), "````"]
        path = out_dir / "transcripts" / model / folder / f"{tid}__t{trial}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(parts) + "\n")


# --- estimate ---

def cmd_estimate(args):
    models = load_models(args.models.split(",") if args.models else None)
    tasks = load_tasks()
    observed = observed_calls()
    total = 0.0
    for m in models:
        per_call, basis = per_call_estimate(m, tasks, observed)
        est = per_call * len(tasks) * args.trials * 1.05  # ~5% for repair retries
        total += est
        print(f"{m['name']:<28} ${est:7.3f}  ({basis})")
    print(f"{'TOTAL':<28} ${total:7.3f}  for {args.trials} trials x {len(tasks)} tasks; spent so far "
          f"${spent_so_far():.4f} of ${HARD_CAP_USD}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--models")
    r.add_argument("--tasks")
    r.add_argument("--trials", type=int, default=5)
    r.add_argument("--run-id")
    r.add_argument("--budget", type=float, default=HARD_CAP_USD)
    r.add_argument("--workers", type=int, default=3)
    r.add_argument("--allow-partial", action="store_true")
    r.add_argument("--condition", choices=CONDITIONS, default="guided")
    r.add_argument("--redo-trials", help="re-run these trial numbers even if complete (non-batch models only)")
    g = sub.add_parser("grade")
    g.add_argument("--results", required=True)
    e = sub.add_parser("estimate")
    e.add_argument("--models")
    e.add_argument("--trials", type=int, default=5)
    args = ap.parse_args()
    try:
        from dotenv import load_dotenv
        load_dotenv(ROOT / ".env.local")
        load_dotenv(ROOT / ".env")
    except ImportError:
        pass
    {"run": cmd_run, "grade": cmd_grade, "estimate": cmd_estimate}[args.cmd](args)


if __name__ == "__main__":
    main()
