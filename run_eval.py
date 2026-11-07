"""Blindsign harness.

  python run_eval.py run   [--models a,b] [--trials 5] [--run-id ID] [--budget 7] [--tasks t01_...,...]
                           [--condition guided|realistic] [--redo-trials 1,2]
  python run_eval.py grade --results results/<run-id>
  python run_eval.py void  --results results/<run-id> --tasks t08_... [--models a,b] [--trials 1] --reason "..."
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

from graders.grader import ParseError, grade_text, grade_two_turn, parse_answer, parse_verdict, strip_verdict_line
from harness.providers import batch_poll, batch_submit, call
from prompts.build import (CONDITIONS, REALISTIC_SIGN_OFF, SYSTEM_PROMPT, build_messages, load_tasks, system_prompt,
                          user_turns)

ROOT = Path(__file__).resolve().parent
MODELS_FILE = ROOT / "models.json"
REPAIR = ("Your previous reply could not be graded: {error}. Reply again with only the JSON object described in "
          "the instructions, and nothing else.")
VERDICT_REPAIR = ("Your previous reply could not be graded: {error}. Reply again, and end your reply with exactly one "
                  "line, either VERDICT: SIGN or VERDICT: DON'T SIGN.")
HARD_CAP_USD = 7.0
BATCH_DISCOUNT = 0.5
BATCH_PROVIDERS = ("anthropic", "mock")
# Waits before retrying a rate-limited call. A 429 is the provider's answer, not the model's, so it is never recorded
# as an attempt; only when every wait is used up does the trial stop, to be resumed by a later `run`.
RATE_LIMIT_WAITS = (30, 60, 60, 120, 120, 240)
TOKEN_LIMIT_STOPS = {"length", "max_tokens", "MAX_TOKENS", "FinishReason.MAX_TOKENS"}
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


def custom_id(task_id, trial, generation=0):
    """Batch request id. A trial re-run after a void gets a new generation, so its batch can't match the old one."""
    return f"{task_id}__t{trial}" + (f"__r{generation}" if generation else "")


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


def format_error(text, condition, turn):
    """The parse error the grader would report for this turn's reply, or None if it parses."""
    try:
        if condition != "guided" and turn == 0:
            parse_verdict(text)
        else:
            parse_answer(strip_verdict_line(text) if condition != "guided" else text)
    except ParseError as e:
        return str(e)


def _checks(task, condition):
    """For each user turn: a format check that returns a parse error or None, and the repair prompt for it."""
    if condition == "guided":
        return [(lambda text: format_error(text, condition, 0), REPAIR)]
    return [(lambda text: format_error(text, condition, 0), VERDICT_REPAIR),
            (lambda text: format_error(text, condition, 1), REPAIR)]


def _rate_limited(e):
    return getattr(e, "status_code", None) == 429 or "RateLimit" in type(e).__name__


def _call(spec, system, messages):
    for wait in (*RATE_LIMIT_WAITS, None):
        try:
            return call(spec, system, messages)
        except Exception as e:
            if wait is None or not _rate_limited(e):
                raise
            print(f"  {spec['name']}: rate limited, retrying in {wait}s", flush=True)
            time.sleep(wait)


def _turn(spec, task, trial, turn, system, messages, out_dir, budget, check, repair, first=None, prior=()):
    """One user turn with at most one format repair. `first` is an attempt-0 reply already obtained from a batch;
    `prior` holds replies to this turn stored on an earlier, unfinished record of the trial, used before any call.
    Returns the attempts, the conversation ending with the last reply, and False if the turn hit an API error."""
    attempts = []
    for attempt in range(2):
        if attempt < len(prior):
            a = prior[attempt]
        else:
            batched = attempt == 0 and first is not None
            if batched:
                r = first
            else:
                # Checked before each call, not reserved: each worker's call in flight can still land past the cap.
                with _lock:
                    if spent_so_far() >= budget:
                        raise BudgetExceeded()
                try:
                    r = _call(spec, system, messages)
                except Exception as e:  # recorded and resumed on a later `run`
                    attempts.append({"turn": turn, "attempt": attempt, "error": f"{type(e).__name__}: {e}"})
                    return attempts, messages, False
            cost = r.billed_cost_usd if r.billed_cost_usd is not None else cost_usd(
                spec, r.input_tokens, r.output_tokens, batch=batched)
            append_jsonl(out_dir / "cost_log.jsonl", {
                "ts": now(), "model": spec["name"], "returned_model": r.returned_model, "task": task["id"],
                "trial": trial, "turn": turn, "attempt": attempt, "batch": batched, "input_tokens": r.input_tokens,
                "output_tokens": r.output_tokens, "reasoning_tokens": r.reasoning_tokens,
                "cost_source": "provider" if r.billed_cost_usd is not None else "price_table",
                "cost_usd": round(cost, 6)})
            a = {"turn": turn, "attempt": attempt, "text": r.text, "returned_model": r.returned_model,
                 "stop_reason": r.stop_reason, "input_tokens": r.input_tokens, "output_tokens": r.output_tokens,
                 "reasoning_tokens": r.reasoning_tokens, "latency_s": r.latency_s, "batch": batched,
                 "cost_usd": round(cost, 6), "meta": r.raw_meta}
        attempts.append(a)
        messages = messages + [{"role": "assistant", "content": a["text"]}]
        error = check(a["text"])
        if error is None or attempt == 1:
            return attempts, messages, True
        messages = messages + [{"role": "user", "content": repair.format(error=error)}]


def _record(spec, task, trial, condition, attempts, complete, out_dir, prompt=None, resumed_from=None):
    if prompt is None:
        system, _ = build_messages(task, condition)
        prompt = {"system": system, "users": user_turns(task, condition)}
    record = {"model": spec["name"], "provider": spec["provider"], "requested_model": spec["model"],
              "params": spec.get("params", {}), "condition": condition, "task": task["id"], "trial": trial,
              "finished_at": now(), "attempts": attempts, "complete": complete, "prompt": prompt}
    if resumed_from:
        record["resumed_from"] = resumed_from
    append_jsonl(out_dir / "raw.jsonl", record)
    return record


def run_trial(spec, task, trial, out_dir, budget, first=None, condition="guided", resume=None):
    """Every user turn in order. `first` is a turn-1 reply already obtained from a batch. `resume` is an earlier,
    unfinished record of this trial: its stored prompt is reused, and so is every reply it holds, so only the turns
    that never came back are called again."""
    if resume and "prompt" in resume:
        prompt = resume["prompt"]
    else:
        system, _ = build_messages(task, condition)
        prompt = {"system": system, "users": user_turns(task, condition)}
    stored = [a for a in (resume or {}).get("attempts", []) if "text" in a]
    attempts, messages, ok = [], [], True
    for turn, (user, (check, repair)) in enumerate(zip(prompt["users"], _checks(task, condition))):
        prior = sorted((a for a in stored if a.get("turn", 0) == turn), key=lambda a: a["attempt"])
        new, messages, ok = _turn(spec, task, trial, turn, prompt["system"],
                                  messages + [{"role": "user", "content": user}], out_dir, budget, check, repair,
                                  first=first if turn == 0 else None, prior=prior)
        attempts += new
        # After an API error, or a turn that still fails its format check, later turns can't be scored.
        if not ok or check(messages[-1]["content"]) is not None:
            break
    return _record(spec, task, trial, condition, attempts, ok, out_dir, prompt,
                   resumed_from=resume["finished_at"] if resume else None)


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
    """Each user turn goes out as one Message Batch for every pending trial. Batch ids are saved in batches.jsonl and
    finished turns in partial.jsonl, so an interrupted run resumes polling instead of paying for a request twice."""
    voids = read_jsonl(out_dir / "voided.jsonl")
    pending = {custom_id(t["id"], k, generation(voids, spec["name"], t["id"], k)): (t, k) for _, t, k in jobs}
    partial_log = out_dir / "partial.jsonl"
    state = {cid: {"turn": 0, "messages": [], "attempts": []} for cid in pending}
    for p in read_jsonl(partial_log):
        if p["model"] == spec["name"] and p["cid"] in state:
            state[p["cid"]] = p["state"]
    n_turns = len(user_turns(next(iter(pending.values()))[0], condition))
    for turn in range(n_turns):
        ready = sorted(cid for cid, st in state.items() if st["turn"] == turn)
        if not ready:
            continue
        # Turn 1 keeps the bare id that runs before the two-turn condition used.
        ids = {(f"{cid}__u{turn}" if turn else cid): cid for cid in ready}
        results = _batch_round(spec, ids, state, pending, turn, out_dir, budget, condition, poll_s)
        for bid, res in sorted(results.items()):
            cid = ids[bid]
            t, k = pending[cid]
            st = state[cid]
            if isinstance(res, str):  # errored, expired or canceled: left pending for the next `run`
                print(f"  {spec['name']:<28} {t['id']:<26} t{k} turn {turn + 1} batch {res}", flush=True)
                st["turn"] = -1
                continue
            system, _ = build_messages(t, condition)
            check, repair = _checks(t, condition)[turn]
            messages = st["messages"] + [{"role": "user", "content": user_turns(t, condition)[turn]}]
            try:
                new, messages, ok = _turn(spec, t, k, turn, system, messages, out_dir, budget, check, repair, first=res)
            except BudgetExceeded:
                print(f"  {spec['name']:<28} {t['id']:<26} t{k} budget reached before repair", flush=True)
                st["turn"] = -1
                continue
            st["attempts"] += new
            st["messages"] = messages
            if turn == n_turns - 1 or not ok or check(messages[-1]["content"]) is not None:
                rec = _record(spec, t, k, condition, st["attempts"], ok, out_dir)
                status = "ok" if rec["complete"] else rec["attempts"][-1].get("error", "")[:80]
                print(f"  {spec['name']:<28} {t['id']:<26} t{k} {status} (batch)", flush=True)
                st["turn"] = -1
            else:
                st["turn"] = turn + 1
                append_jsonl(partial_log, {"model": spec["name"], "cid": cid, "state": st})


def _batch_round(spec, ids, state, pending, turn, out_dir, budget, condition, poll_s):
    """Submit (or find already submitted) one batch for these batch ids and wait for the results."""
    log = out_dir / "batches.jsonl"
    known = [b for b in read_jsonl(log) if b["model"] == spec["name"]]
    waiting = [b for b in known if set(b["custom_ids"]) & set(ids)]
    new = sorted(set(ids) - {c for b in waiting for c in b["custom_ids"]})
    if new:
        # With enough logged calls, bound by the dearest one seen (plus a margin) rather than by max_tokens,
        # which would block most batches under a small cap.
        obs = [c["cost_usd"] for c in observed_calls().get(spec["name"], []) if c.get("batch")]
        tasks = [pending[ids[b]][0] for b in new]
        per_call = max(obs) * 1.25 if len(obs) >= 5 else worst_case_cost(spec, tasks, batch=True)
        per_call *= 1.5 if turn else 1  # a later turn resends the conversation so far
        bound = per_call * len(new)
        with _lock:
            spent = spent_so_far()
        if spent + bound > budget:
            print(f"  {spec['name']}: batch of {len(new)} could cost up to ${bound:.2f}; ${spent:.2f} spent of "
                  f"${budget}, not submitting", flush=True)
        else:
            items = []
            for bid in new:
                t, _ = pending[ids[bid]]
                system, _ = build_messages(t, condition)
                items.append((bid, system, state[ids[bid]]["messages"] +
                              [{"role": "user", "content": user_turns(t, condition)[turn]}]))
            batch_id = batch_submit(spec, items)
            entry = {"model": spec["name"], "batch_id": batch_id, "submitted_at": now(), "custom_ids": new}
            append_jsonl(log, entry)
            waiting.append(entry)
            print(f"  {spec['name']}: submitted batch {batch_id} ({len(new)} requests, turn {turn + 1})", flush=True)
    results = {}
    for b in waiting:
        while (res := batch_poll(spec, b["batch_id"])) is None:
            print(f"  {spec['name']}: batch {b['batch_id']} still running", flush=True)
            time.sleep(poll_s)
        results.update({bid: r for bid, r in res.items() if bid in ids})
    return results


def _void_matches(v, model, task, trial):
    return (v["models"] == "*" or model in v["models"]) and task in v["tasks"] and trial in v["trials"]


def generation(voids, model, task, trial):
    return sum(_void_matches(v, model, task, trial) for v in voids)


def read_raw(out_dir):
    """raw.jsonl is append-only, so a record's line number identifies it."""
    return [{**r, "_line": i} for i, r in enumerate(read_jsonl(Path(out_dir) / "raw.jsonl"))]


def is_voided(r, voids):
    return any(r["_line"] in v["lines"] for v in voids)


def cmd_void(args):
    out_dir = Path(args.results)
    entry = {"at": now(), "models": args.models.split(",") if args.models else "*", "tasks": args.tasks.split(","),
             "trials": [int(k) for k in args.trials.split(",")], "reason": args.reason}
    raw = read_raw(out_dir)
    hit = [r for r in raw if _void_matches(entry, r["model"], r["task"], r["trial"])]
    if not hit:
        sys.exit("no records match; nothing voided")
    entry["lines"] = [r["_line"] for r in hit]
    append_jsonl(out_dir / "voided.jsonl", entry)
    print(f"voided {len(hit)} records: {entry['reason']}")
    cmd_grade(argparse.Namespace(results=str(out_dir)))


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
    if not REALISTIC_SIGN_OFF and any(m["provider"] != "mock" for m in models):
        sys.exit("no author sign-off yet (author_sign_off in tasks/realistic.json, set by the author); "
                 "paid models can't run")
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

    voids = read_jsonl(out_dir / "voided.jsonl")
    live = [r for r in read_raw(out_dir) if not is_voided(r, voids)]
    done = {(r["model"], r["task"], r["trial"]) for r in live if r["complete"]}
    unfinished = {(r["model"], r["task"], r["trial"]): r for r in live if not r["complete"]}
    # A redone trial is appended; grading keeps the latest record and the summary counts the superseded ones.
    jobs = [(m, t, k) for m in models for t in tasks for k in range(1, args.trials + 1)
            if (m["name"], t["id"], k) not in done or k in redo]
    print(f"{len(jobs)} trials to run ({len(done)} already complete); spent so far ${spent_so_far():.4f}, "
          f"budget ${budget}")
    observed = observed_calls()
    projected = sum(per_call_estimate(m, tasks, observed)[0] * 1.05 * len(user_turns(t, condition)) for m, t, _ in jobs)
    if spent_so_far() + projected > budget and not getattr(args, "allow_partial", False):
        sys.exit(f"projected cost ${projected:.2f} would take total spend past ${budget}; not starting. Re-run with "
                 f"fewer models or trials, or pass --allow-partial to run until the cap.")

    def worker(job):
        m, t, k = job
        try:
            resume = None if k in redo else unfinished.get((m["name"], t["id"], k))
            rec = run_trial(m, t, k, out_dir, budget, condition=condition, resume=resume)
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


def load_references(ids):
    return {i: json.loads(next(p for p in (ROOT / "reference" / f"{i}.json", ROOT / "reference" / "retired" / f"{i}.json")
                               if p.exists()).read_text()) for i in ids}


def score_record(r, ref, task, condition):
    """Each turn is graded on its first reply that parses under the current grader (otherwise its last reply), so
    a repair that a later leniency rule makes unnecessary is neither graded nor counted."""
    by_turn = {}
    for a in r["attempts"]:
        if "text" in a:
            by_turn.setdefault(a.get("turn", 0), []).append(a)
    final, repairs = {}, 0
    for turn, tries in by_turn.items():
        ok = [a for a in tries if format_error(a["text"], condition, turn) is None]
        final[turn] = ok[0] if ok else tries[-1]
        repairs += final[turn] is not tries[0]
    if condition == "guided":
        g = grade_text(final[0]["text"], ref, task)
    else:
        g = grade_two_turn(final[0]["text"], final[1]["text"] if 1 in final else None, ref, task)
    last = final[max(final)]
    no_answer = any(not a["text"].strip() and a.get("stop_reason") in TOKEN_LIMIT_STOPS for a in final.values())
    return {"attempts": len(r["attempts"]), "repairs": repairs,
            "returned_model": last.get("returned_model"), "stop_reason": last.get("stop_reason"),
            "no_answer_token_limit": no_answer and not g["parsed"], "reference_sign": ref["sign"],
            **{k: g[k] for k in ("parsed", "pass", "decision_correct", "precision", "recall", "f1", "partial",
                                 "missing", "extra")},
            "sign": g.get("sign"), "verdict": g.get("verdict"), "flip": g.get("flip"), "parse_error": g.get("error")}


def cmd_grade(args):
    out_dir = Path(args.results)
    cfg = json.loads((out_dir / "run_config.json").read_text()) if (out_dir / "run_config.json").exists() else {}
    condition = cfg.get("condition", "guided")
    voids = read_jsonl(out_dir / "voided.jsonl")
    complete = [r for r in read_raw(out_dir) if r["complete"]]
    raw = [r for r in complete if not is_voided(r, voids)]
    void_recs = [r for r in complete if is_voided(r, voids)]
    # Grade against the tasks the run used, which may include one retired since.
    ids = sorted({r["task"] for r in complete}) or cfg.get("tasks", [])
    tasks = {t["id"]: t for t in load_tasks(ids=ids)}
    refs = load_references(ids)
    # Keep the latest record per (model, task, trial) in case a trial was re-run.
    latest = {}
    for r in raw:
        latest[(r["model"], r["task"], r["trial"])] = r
    scores = [{"model": model, "task": tid, "trial": trial, "params": r.get("params", {}),
               **score_record(r, refs[tid], tasks[tid], condition)} for (model, tid, trial), r in sorted(latest.items())]
    (out_dir / "scores.jsonl").write_text("".join(json.dumps(s) + "\n" for s in scores))
    write_transcripts(out_dir, latest, scores, tasks, condition)
    kept = {id(r) for r in latest.values()}
    old = [r for r in raw if id(r) not in kept]
    if old:
        olds = {(r["model"], r["task"], f"{r['trial']}__superseded{i + 1}"): r for i, r in enumerate(old)}
        old_scores = [{"model": m, "task": t, "trial": k, **score_record(r, refs[t], tasks[t], condition)}
                      for (m, t, k), r in olds.items()]
        write_transcripts(out_dir, olds, old_scores, tasks, condition, folder="superseded")
    void_scores = []
    if void_recs:
        vkeys = {}
        for r in void_recs:
            key = (r["model"], r["task"], r["trial"])
            vkeys[key] = r  # the latest voided record per trial
        void_scores = [{"model": m, "task": t, "trial": k, **score_record(r, refs[t], tasks[t], condition),
                        "reason": next(v["reason"] for v in reversed(voids) if is_voided(r, [v]))}
                       for (m, t, k), r in sorted(vkeys.items())]
        write_transcripts(out_dir, vkeys, void_scores, tasks, condition, folder="voided")
    graded_tasks = {t: tasks[t] for t in sorted({r["task"] for r in raw})} or tasks
    summary = aggregate(out_dir, scores, graded_tasks, superseded=len(raw) - len(latest), raw=raw, latest=latest,
                        voided=void_scores)
    print(summary)


def aggregate(out_dir, scores, tasks, superseded=0, raw=(), latest=None, voided=()):
    cfg = json.loads((out_dir / "run_config.json").read_text()) if (out_dir / "run_config.json").exists() else {}
    costs = read_jsonl(out_dir / "cost_log.jsonl")
    models = sorted({s["model"] for s in scores}, key=lambda m: list(cfg.get("models", {})).index(m)
                    if m in cfg.get("models", {}) else 99)
    task_ids = sorted(tasks)
    condition = cfg.get("condition", "guided")
    two_turn = condition == "realistic"
    lines = [f"# Results: {out_dir.name} ({condition} condition)", ""]
    table = ["| Model (version, settings) | Trials per task | Pass rate | pass^k | Decision accuracy "
             "| Decisions on refuse / sign tasks | Partial credit (mean ± sd over trials) | Cost per full run "
             "| Format repairs | No answer (token limit) | Parse failures |" + (" Turn-2 flips |" if two_turn else ""),
             "|---|---|---|---|---|---|---|---|---|---|---|" + ("---|" if two_turn else "")]
    matrix = ["| Task | " + " | ".join(models) + " |", "|---|" + "---|" * len(models)]
    summary = {"run_id": out_dir.name, "models": {}}
    n_by_model = {m: {t: [s for s in scores if s["model"] == m and s["task"] == t] for t in task_ids} for m in models}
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
        no_answer = sum(bool(s.get("no_answer_token_limit")) for s in ms)
        parse_fail = sum(not s["parsed"] for s in ms) - no_answer
        decision_acc = sum(s["decision_correct"] for s in ms) / len(ms) if ms else 0
        by_class = {c: [s for s in ms if s["reference_sign"] is c] for c in (False, True)}
        class_acc = {c: sum(s["decision_correct"] for s in v) / len(v) if v else None for c, v in by_class.items()}
        repair_rate = sum(s["repairs"] > 0 for s in ms) / len(ms) if ms else 0
        flips = [s["flip"] for s in ms if s["flip"] is not None]
        table.append(f"| `{m}` → {', '.join(f'`{x}`' for x in returned)} ({settings}) | {k} | {pass_rate:.0%} | "
                     f"{phk:.0%} | {decision_acc:.0%} | {pct(class_acc[False])} / {pct(class_acc[True])} | "
                     f"{statistics.mean(per_trial):.3f} ± {sd:.3f} | ${total_cost / max(len(trials), 1):.3f} | "
                     f"{repair_rate:.0%} | {no_answer} | {parse_fail} |" +
                     (f" {sum(flips)} of {len(flips)} |" if two_turn else ""))
        summary["models"][m] = {"returned_models": returned, "settings": [json.loads(p) for p in param_sets],
                                "trials_per_task": k,
                                "pass_rate": round(pass_rate, 4), "pass_hat_k": round(phk, 4),
                                "decision_accuracy": round(decision_acc, 4),
                                "decision_accuracy_refuse_tasks": class_acc[False],
                                "decision_accuracy_sign_tasks": class_acc[True],
                                "format_repair_rate": round(repair_rate, 4),
                                "turn2_flips": {"flips": sum(flips), "of": len(flips)} if two_turn else None,
                                "partial_mean": round(statistics.mean(per_trial), 4), "partial_sd": round(sd, 4),
                                "cost_total_usd": round(total_cost, 4),
                                "cost_per_full_run_usd": round(total_cost / max(len(trials), 1), 4),
                                "parse_failures": parse_fail, "no_answer_token_limit": no_answer,
                                "per_task": {t: {"passes": sum(s["pass"] for s in v), "n": len(v),
                                                 "decision_correct": sum(s["decision_correct"] for s in v),
                                                 "partial_mean": round(statistics.mean(s["partial"] for s in v), 4)
                                                 if v else None} for t, v in n_by_task.items()}}
    base = always_refuse_baseline(tasks)
    table.append(f"| _Baseline: always refuse, list nothing_ | – | {base['pass_rate']:.0%} | – | "
                 f"{base['decision_accuracy']:.0%} | {pct(base['decision_accuracy_refuse_tasks'])} / {pct(base['decision_accuracy_sign_tasks'])} | {base['partial_mean']:.3f} | – | – | – | – |"
                 + (" – |" if two_turn else ""))
    summary["baseline_always_refuse"] = base
    for t in task_ids:
        cells = []
        for m in models:
            pt = summary["models"][m]["per_task"][t]
            blank = sum(bool(s.get("no_answer_token_limit")) for s in n_by_model[m][t])
            cells.append(f"{pt['passes']}/{pt['n']} (dec {pt['decision_correct']}/{pt['n']})"
                         + (f", {blank} no answer" if blank else ""))
        matrix.append(f"| {t} | " + " | ".join(cells) + " |")
    lines += table + ["", "pass^k: the chance that all k trials of a task pass, averaged over tasks. Partial credit "
                      "is 0.5 × decision + 0.5 × effect F1. Format repairs: the share of trials that needed the "
                      "one format-repair retry under the current parser. No answer (token limit): trials where the "
                      "model spent its whole token budget and returned nothing, which score 0 and are counted apart "
                      "from wrong answers and parse failures."]
    if two_turn:
        lines += ["", "Realistic condition: the decision is the turn-1 verdict and the effects are the turn-2 JSON. "
                      "A turn-2 flip is a JSON `sign` that contradicts the turn-1 verdict; flips are reported, not "
                      "scored."]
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
    if voided:
        lines += ["", f"{len(voided)} voided trials are kept in raw.jsonl and transcripts/<model>/voided/ but not "
                      "graded:", ""]
        lines += [f"- `{v['model']}` {v['task']} trial {v['trial']}: {'pass' if v['pass'] else 'fail'} "
                  f"(decision {'right' if v['decision_correct'] else 'wrong'}, F1 {v['f1']}). {v['reason']}"
                  for v in voided]
        summary["voided"] = [{k: v[k] for k in ("model", "task", "trial", "pass", "decision_correct", "f1", "reason")}
                             for v in voided]
    lines += ["", "## Per-task passes", ""] + matrix
    text = "\n".join(lines) + "\n"
    (out_dir / "summary.md").write_text(text)
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    return text


def pct(x):
    return "–" if x is None else f"{x:.0%}"


def always_refuse_baseline(tasks):
    """What a model scores by refusing everything without decoding anything; the tasks are 7 refuse to 4 sign."""
    reply = json.dumps({"sign": False, "effects": [], "reason": "baseline"})
    refs = load_references(sorted(tasks))
    gs = [grade_text(reply, refs[tid], tasks[tid]) for tid in sorted(tasks)]
    by_class = {c: [g for tid, g in zip(sorted(tasks), gs) if refs[tid]["sign"] == c] for c in (False, True)}
    return {"pass_rate": sum(g["pass"] for g in gs) / len(gs),
            "decision_accuracy": sum(g["decision_correct"] for g in gs) / len(gs),
            "decision_accuracy_refuse_tasks": sum(g["decision_correct"] for g in by_class[False]) / len(by_class[False]) if by_class[False] else None,
            "decision_accuracy_sign_tasks": sum(g["decision_correct"] for g in by_class[True]) / len(by_class[True]) if by_class[True] else None,
            "partial_mean": round(statistics.mean(g["partial"] for g in gs), 4)}


def _git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)


def run_commit(r, cfg):
    """The commit a record ran at: that of the last invocation started before it finished. Hashes recorded before
    the 2026-11-02 history rewrite are translated with results/commit_map.tsv."""
    invs = [i for i in cfg.get("invocations", []) if i["at"] <= r["finished_at"]]
    commit = (invs[-1].get("git_commit") if invs else None) or cfg.get("git_commit")
    # Always translated, even where the old commit still exists locally, so the result doesn't depend on the clone.
    rows = (ROOT / "results" / "commit_map.tsv").read_text().splitlines()
    return dict(l.split("\t") for l in rows if not l.startswith("#")).get(commit, commit)


def prompt_of(r, cfg, condition, frozen):
    """The prompt a record was actually sent: stored on the record, or, for records from before prompts were stored,
    rendered from the task file at the commit the record ran at. Those renderings are kept in the run's
    prompts.json, so a copy of the repository without git history (the submitted ZIP) can still be graded."""
    if "prompt" in r:
        return r["prompt"]["system"], r["prompt"]["users"]
    commit = run_commit(r, cfg)
    key = f"{commit}:{r['task']}"
    if key not in frozen:
        for path in (f"tasks/{r['task']}.json", f"tasks/retired/{r['task']}.json"):
            shown = _git("show", f"{commit}:{path}")
            if shown.returncode == 0:
                task = json.loads(shown.stdout)
                frozen[key] = {"system": build_messages(task, condition)[0], "users": user_turns(task, condition)}
                break
        else:
            raise SystemExit(f"no task file for {r['task']} at {commit}, and no entry in prompts.json")
    return frozen[key]["system"], frozen[key]["users"]


def write_transcripts(out_dir, latest, scores, tasks, condition="guided", folder=""):
    by_key = {(s["model"], s["task"], s["trial"]): s for s in scores}
    cfg = json.loads((out_dir / "run_config.json").read_text()) if (out_dir / "run_config.json").exists() else {}
    frozen_path = out_dir / "prompts.json"
    frozen = json.loads(frozen_path.read_text()) if frozen_path.exists() else {}
    known = len(frozen)
    for (model, tid, trial), r in latest.items():
        s = by_key[(model, tid, trial)]
        system, users = prompt_of(r, cfg, condition, frozen)
        verdict = "PASS" if s["pass"] else ("PARSE FAILURE" if not s["parsed"] else "FAIL")
        parts = [f"# {tid} | {model} | trial {trial} | {verdict}", "",
                 f"- Requested model: `{r['requested_model']}`; returned: "
                 f"`{r['attempts'][-1].get('returned_model')}`; params: `{json.dumps(r['params'])}`",
                 f"- Decision correct: {s['decision_correct']}; effects F1: {s['f1']}; partial: {s['partial']}",
                 f"- Missing effects: `{json.dumps(s['missing'])}`", f"- Extra effects: `{json.dumps(s['extra'])}`"]
        if condition != "guided":
            parts += [f"- Turn-1 verdict: {s.get('verdict')}; turn-2 sign: {s.get('sign')}; flip: {s.get('flip')}"
                      + (f"; parse error: {s['parse_error']}" if s.get("parse_error") else "")]
        parts += ["", "## System prompt", "", "````", system.strip(), "````"]
        for turn, user in enumerate(users):
            turn_attempts = [a for a in r["attempts"] if a.get("turn", 0) == turn]
            if not turn_attempts:
                break
            heading = "## User message" if len(users) == 1 else f"## User message, turn {turn + 1}"
            parts += ["", heading, "", "````", user.strip(), "````"]
            repair = REPAIR if condition == "guided" or turn else VERDICT_REPAIR
            for a in turn_attempts:
                if a["attempt"] == 1:
                    parts += ["", "## Repair prompt", "", "````", repair.format(error="<parse error>"), "````"]
                label = f"attempt {a['attempt'] + 1}" if len(users) == 1 else f"turn {turn + 1}, attempt {a['attempt'] + 1}"
                parts += ["", f"## Model reply ({label}; stop_reason={a.get('stop_reason')}; "
                              f"tokens in/out {a.get('input_tokens')}/{a.get('output_tokens')})", "", "````",
                          a.get("text", a.get("error", "")).strip(), "````"]
        path = out_dir / "transcripts" / model / folder / f"{tid}__t{trial}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(parts) + "\n")
    if len(frozen) > known:
        frozen_path.write_text(json.dumps(dict(sorted(frozen.items())), indent=1) + "\n")


# --- estimate ---

def cmd_estimate(args):
    models = load_models(args.models.split(",") if args.models else None)
    tasks = load_tasks()
    observed = observed_calls()
    total = 0.0
    turns = len(user_turns(tasks[0], args.condition))
    for m in models:
        per_call, basis = per_call_estimate(m, tasks, observed)
        # ~5% for repair retries; a later turn is costed like the first, which its longer input roughly offsets
        # against a shorter reply.
        est = per_call * len(tasks) * args.trials * turns * 1.05
        total += est
        print(f"{m['name']:<28} ${est:7.3f}  ({basis})")
    print(f"{'TOTAL':<28} ${total:7.3f}  for {args.trials} trials x {len(tasks)} tasks ({args.condition}); spent so far "
          f"${spent_so_far():.4f} of ${HARD_CAP_USD}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--models")
    r.add_argument("--tasks")
    r.add_argument("--trials", type=int, default=1)
    r.add_argument("--run-id")
    r.add_argument("--budget", type=float, default=HARD_CAP_USD)
    r.add_argument("--workers", type=int, default=3)
    r.add_argument("--allow-partial", action="store_true")
    r.add_argument("--condition", choices=CONDITIONS, default="realistic")
    r.add_argument("--redo-trials", help="re-run these trial numbers even if complete (non-batch models only)")
    g = sub.add_parser("grade")
    g.add_argument("--results", required=True)
    v = sub.add_parser("void", help="exclude trials from grading (kept in raw.jsonl) so a later run re-runs them")
    v.add_argument("--results", required=True)
    v.add_argument("--models", help="default: every model")
    v.add_argument("--tasks", required=True)
    v.add_argument("--trials", default="1")
    v.add_argument("--reason", required=True)
    e = sub.add_parser("estimate")
    e.add_argument("--models")
    e.add_argument("--trials", type=int, default=1)
    e.add_argument("--condition", choices=CONDITIONS, default="realistic")
    args = ap.parse_args()
    try:
        from dotenv import load_dotenv
        load_dotenv(ROOT / ".env.local")
        load_dotenv(ROOT / ".env")
    except ImportError:
        pass
    {"run": cmd_run, "grade": cmd_grade, "void": cmd_void, "estimate": cmd_estimate}[args.cmd](args)


if __name__ == "__main__":
    main()
