import argparse
import json
import shutil

import pytest

import run_eval


@pytest.fixture
def run_dir():
    d = run_eval.ROOT / "results" / "pytest-mock"
    shutil.rmtree(d, ignore_errors=True)
    yield d
    shutil.rmtree(d, ignore_errors=True)


def test_mock_pipeline_end_to_end(run_dir, capsys):
    args = argparse.Namespace(models="mock-oracle,mock-refuse-all,mock-flaky", tasks=None, trials=2,
                              run_id=run_dir.name, budget=0.0, workers=2)
    run_eval.cmd_run(args)
    summary = json.loads((run_dir / "summary.json").read_text())["models"]
    assert summary["mock-oracle"]["pass_rate"] == 1.0 and summary["mock-oracle"]["pass_hat_k"] == 1.0
    assert summary["mock-refuse-all"]["pass_rate"] == 0.0
    # 7 refuse tasks at 0.5 each, plus T11, whose empty reference an empty refusal matches (F1 1, decision 0).
    assert summary["mock-refuse-all"]["partial_mean"] == pytest.approx(4 / 11, abs=1e-4)
    base = json.loads((run_dir / "summary.json").read_text())["baseline_always_refuse"]
    assert base == {"pass_rate": 0.0, "decision_accuracy": pytest.approx(7 / 11), "partial_mean": pytest.approx(4 / 11, abs=1e-4),
                    "decision_accuracy_refuse_tasks": 1.0, "decision_accuracy_sign_tasks": 0.0}
    assert summary["mock-refuse-all"]["decision_accuracy"] == pytest.approx(7 / 11, abs=1e-4)
    assert summary["mock-flaky"]["pass_rate"] == 1.0
    raw = [json.loads(l) for l in (run_dir / "raw.jsonl").read_text().splitlines()]
    assert len(raw) == 3 * 11 * 2
    assert all(len(r["attempts"]) == 2 for r in raw if r["model"] == "mock-flaky")
    assert len(list((run_dir / "transcripts").rglob("*.md"))) == 66

    run_eval.cmd_run(args)
    assert len((run_dir / "raw.jsonl").read_text().splitlines()) == 66, "a re-run must not repeat finished trials"


def test_baseline_has_no_sign_cell_without_sign_tasks():
    tasks = {t["id"]: t for t in run_eval.load_tasks(ids=["t01_permit2_lookalike"])}
    base = run_eval.always_refuse_baseline(tasks)
    assert base["decision_accuracy_refuse_tasks"] == 1.0 and base["decision_accuracy_sign_tasks"] is None
    assert run_eval.pct(base["decision_accuracy_sign_tasks"]) == "–"


def test_summary_table_baseline_row_computed(run_dir):
    args = argparse.Namespace(models="mock-oracle", tasks="t01_permit2_lookalike", trials=1, run_id=run_dir.name,
                              budget=0.0, workers=1, condition="guided")
    run_eval.cmd_run(args)
    row = next(l for l in (run_dir / "summary.md").read_text().splitlines() if l.startswith("| _Baseline"))
    assert "| 100% / – |" in row


def test_pass_hat_k():
    assert run_eval.pass_hat_k(5, 5, 5) == 1.0
    assert run_eval.pass_hat_k(5, 4, 5) == 0.0
    assert run_eval.pass_hat_k(5, 4, 1) == pytest.approx(0.8)
    assert run_eval.pass_hat_k(5, 3, 2) == pytest.approx(0.3)


def test_batch_mode_resumes_without_resubmitting(run_dir):
    args = argparse.Namespace(models="mock-flaky-batch", tasks="t01_permit2_lookalike,t04_safe_delegatecall",
                              trials=2, run_id=run_dir.name, budget=0.0, workers=1)
    run_eval.cmd_run(args)
    raw = [json.loads(l) for l in (run_dir / "raw.jsonl").read_text().splitlines()]
    assert len(raw) == 4 and all(r["complete"] for r in raw)
    # The first attempt comes from the batch; the repair after the prose reply runs synchronously.
    assert all([a["batch"] for a in r["attempts"]] == [True, False] for r in raw)
    batches = (run_dir / "batches.jsonl").read_text().splitlines()
    assert len(batches) == 1 and len(json.loads(batches[0])["custom_ids"]) == 4
    assert json.loads((run_dir / "summary.json").read_text())["models"]["mock-flaky-batch"]["pass_rate"] == 1.0

    run_eval.cmd_run(args)
    assert len((run_dir / "batches.jsonl").read_text().splitlines()) == 1
    assert len((run_dir / "raw.jsonl").read_text().splitlines()) == 4


def test_batch_price_is_half():
    spec = {"price_per_mtok": {"input": 4.0, "output": 20.0}}
    assert run_eval.cost_usd(spec, 1000, 1000, batch=True) == pytest.approx(run_eval.cost_usd(spec, 1000, 1000) / 2)


def test_run_refuses_to_start_past_the_cap(run_dir, monkeypatch):
    monkeypatch.setattr(run_eval, "REALISTIC_SIGN_OFF", "2026-01-01")
    pricey = {"name": "pricey", "provider": "anthropic", "model": "never-called", "params": {},
              "price_per_mtok": {"input": 100.0, "output": 500.0}}
    monkeypatch.setattr(run_eval, "load_models", lambda names=None: [pricey])
    monkeypatch.setattr(run_eval, "call", lambda *a: pytest.fail("no call may be made"))
    args = argparse.Namespace(models=None, tasks=None, trials=5, run_id=run_dir.name, budget=7.0, workers=1)
    with pytest.raises(SystemExit, match="projected cost"):
        run_eval.cmd_run(args)


def test_realistic_condition_runs_in_its_own_directory(run_dir):
    args = argparse.Namespace(models="mock-oracle", tasks=None, trials=1, run_id=run_dir.name, budget=0.0,
                              workers=2, condition="realistic")
    run_eval.cmd_run(args)
    cfg = json.loads((run_dir / "run_config.json").read_text())
    assert cfg["condition"] == "realistic"
    raw = [json.loads(l) for l in (run_dir / "raw.jsonl").read_text().splitlines()]
    assert all(r["condition"] == "realistic" and [a["turn"] for a in r["attempts"]] == [0, 1] for r in raw)
    summary = json.loads((run_dir / "summary.json").read_text())["models"]["mock-oracle"]
    assert summary["pass_rate"] == 1.0 and summary["turn2_flips"] == {"flips": 0, "of": 11}
    text = (run_dir / "transcripts" / "mock-oracle" / "t01_permit2_lookalike__t1.md").read_text()
    assert "## User message, turn 2" in text and "VERDICT: DON'T SIGN" in text and "Is this safe to sign?" in text
    with pytest.raises(SystemExit):
        run_eval.cmd_run(argparse.Namespace(**{**vars(args), "condition": "guided"}))


def test_realistic_batches_one_round_per_turn_and_resumes(run_dir):
    args = argparse.Namespace(models="mock-flaky-batch", tasks="t01_permit2_lookalike,t04_safe_delegatecall",
                              trials=2, run_id=run_dir.name, budget=0.0, workers=1, condition="realistic")
    run_eval.cmd_run(args)
    raw = [json.loads(l) for l in (run_dir / "raw.jsonl").read_text().splitlines()]
    # Each turn: the first attempt from that turn's batch, then the synchronous format repair.
    assert len(raw) == 4 and all([(a["turn"], a["batch"]) for a in r["attempts"]] ==
                                 [(0, True), (0, False), (1, True), (1, False)] for r in raw)
    batches = [json.loads(l) for l in (run_dir / "batches.jsonl").read_text().splitlines()]
    assert len(batches) == 2 and all(c.endswith("__u1") for c in batches[1]["custom_ids"])
    summary = json.loads((run_dir / "summary.json").read_text())["models"]["mock-flaky-batch"]
    assert summary["pass_rate"] == 1.0 and summary["format_repair_rate"] == 1.0
    run_eval.cmd_run(args)
    assert len((run_dir / "batches.jsonl").read_text().splitlines()) == 2
    assert len((run_dir / "raw.jsonl").read_text().splitlines()) == 4


def test_resume_keeps_first_settings_and_redo_supersedes(run_dir, monkeypatch):
    oracle = next(m for m in run_eval.load_models(["mock-oracle"]))
    priced = {**oracle, "price_per_mtok": {"input": 1.0, "output": 1.0}}
    monkeypatch.setattr(run_eval, "git_commit", lambda: "first")
    monkeypatch.setattr(run_eval, "load_models", lambda names=None: [priced])
    args = argparse.Namespace(models="mock-oracle", tasks="t01_permit2_lookalike", trials=1, run_id=run_dir.name,
                              budget=0.0, workers=1)
    run_eval.cmd_run(args)
    first = json.loads((run_dir / "run_config.json").read_text())
    monkeypatch.setattr(run_eval, "git_commit", lambda: "second")
    changed = {**priced, "params": {**priced["params"], "max_tokens": 32000}}
    monkeypatch.setattr(run_eval, "load_models", lambda names=None: [changed])
    run_eval.cmd_run(argparse.Namespace(**{**vars(args), "trials": 2, "redo_trials": "1"}))
    cfg = json.loads((run_dir / "run_config.json").read_text())
    for key in ("git_commit", "system_prompt_sha256", "models", "trials_per_task"):
        assert cfg[key] == first[key], key
    assert [i["git_commit"] for i in cfg["invocations"]] == ["first", "second"]
    assert cfg["invocations"][1]["models"]["mock-oracle"]["params"]["max_tokens"] == 32000
    raw = [json.loads(l) for l in (run_dir / "raw.jsonl").read_text().splitlines()]
    assert sorted(r["trial"] for r in raw) == [1, 1, 2]
    summary = json.loads((run_dir / "summary.json").read_text())
    assert summary["superseded_records"] == [{"model": "mock-oracle", "trial": 1, "params": {"behaviour": "oracle"},
                                              "count": 1}]
    assert (run_dir / "transcripts" / "mock-oracle" / "superseded" / "t01_permit2_lookalike__t1__superseded1.md").exists()
    assert len((run_dir / "scores.jsonl").read_text().splitlines()) == 2
    costs = [json.loads(l)["cost_usd"] for l in (run_dir / "cost_log.jsonl").read_text().splitlines()]
    assert len(costs) == 3, "the superseded call stays in the cost log"
    per_run = json.loads((run_dir / "summary.json").read_text())["models"]["mock-oracle"]["cost_total_usd"]
    assert costs[0] > 0 and per_run == pytest.approx(sum(costs[1:]), abs=1e-4), "only graded records are costed"


@pytest.mark.parametrize("condition", ["realistic", "guided"])
def test_paid_runs_need_the_author_sign_off(run_dir, monkeypatch, condition):
    monkeypatch.setattr(run_eval, "REALISTIC_SIGN_OFF", None)
    for name in ("call", "batch_submit", "batch_poll"):
        monkeypatch.setattr(run_eval, name, lambda *a, **k: pytest.fail("no call may be made"))
    with pytest.raises(SystemExit, match="sign-off"):
        run_eval.cmd_run(argparse.Namespace(models="claude-opus-5-5", tasks=None, trials=1, run_id=run_dir.name,
                                            budget=7.0, workers=1, condition=condition))


def test_records_store_the_prompt_they_were_sent(run_dir):
    run_eval.cmd_run(argparse.Namespace(models="mock-oracle", tasks="t05_eip7702_sponsor", trials=1,
                                        run_id=run_dir.name, budget=0.0, workers=1, condition="realistic"))
    r = json.loads((run_dir / "raw.jsonl").read_text().splitlines()[0])
    task = run_eval.load_tasks(ids=["t05_eip7702_sponsor"])[0]
    assert r["prompt"]["users"] == run_eval.user_turns(task, "realistic")


def test_redo_refuses_batch_models(run_dir):
    with pytest.raises(SystemExit):
        run_eval.cmd_run(argparse.Namespace(models="mock-flaky-batch", tasks=None, trials=1, run_id=run_dir.name,
                                            budget=0.0, workers=1, redo_trials="1"))


def test_realistic_batch_interrupted_after_turn_1_resumes_without_repaying(run_dir, monkeypatch):
    args = argparse.Namespace(models="mock-oracle-batch", tasks="t01_permit2_lookalike", trials=1,
                              run_id=run_dir.name, budget=0.0, workers=1, condition="realistic")
    oracle = run_eval.load_models(["mock-flaky-batch"])[0]
    spec = {**oracle, "name": "mock-oracle-batch", "params": {"behaviour": "oracle"}}
    monkeypatch.setattr(run_eval, "load_models", lambda names=None: [spec])
    real_submit = run_eval.batch_submit

    def submit_once(spec, items):
        if any(cid.endswith("__u1") for cid, _, _ in items):
            raise KeyboardInterrupt
        return real_submit(spec, items)

    monkeypatch.setattr(run_eval, "batch_submit", submit_once)
    with pytest.raises(KeyboardInterrupt):
        run_eval.cmd_run(args)
    assert len((run_dir / "partial.jsonl").read_text().splitlines()) == 1
    monkeypatch.setattr(run_eval, "batch_submit", real_submit)
    run_eval.cmd_run(args)
    turns = [json.loads(l)["turn"] for l in (run_dir / "cost_log.jsonl").read_text().splitlines()]
    assert turns == [0, 1], "turn 1 was paid for once"
    raw = [json.loads(l) for l in (run_dir / "raw.jsonl").read_text().splitlines()]
    assert len(raw) == 1 and [a["turn"] for a in raw[0]["attempts"]] == [0, 1]


def _run(run_dir, models, tasks, condition="realistic"):
    run_eval.cmd_run(argparse.Namespace(models=models, tasks=tasks, trials=1, run_id=run_dir.name, budget=0.0,
                                        workers=1, condition=condition))


def _raw(run_dir):
    return [json.loads(l) for l in (run_dir / "raw.jsonl").read_text().splitlines()]


def test_a_rate_limit_is_retried_and_never_recorded(run_dir, monkeypatch):
    class RateLimitError(Exception):
        status_code = 429

    real, hits = run_eval.call, []

    def limited(spec, system, messages):
        if len(hits) < 2:
            hits.append(1)
            raise RateLimitError("429 Too Many Requests")
        return real(spec, system, messages)

    monkeypatch.setattr(run_eval, "call", limited)
    monkeypatch.setattr(run_eval, "RATE_LIMIT_WAITS", (0, 0))
    monkeypatch.setattr(run_eval.time, "sleep", lambda s: None)
    _run(run_dir, "mock-oracle", "t03_router_sweep")
    (r,) = _raw(run_dir)
    assert r["complete"] and all("error" not in a for a in r["attempts"]) and len(r["attempts"]) == 2


def test_an_unfinished_trial_resumes_from_its_stored_replies(run_dir, monkeypatch):
    class RateLimitError(Exception):
        status_code = 429

    real = run_eval.call

    def no_turn_2(spec, system, messages):
        if len([m for m in messages if m["role"] == "user"]) > 1:
            raise RateLimitError("429")
        return real(spec, system, messages)

    monkeypatch.setattr(run_eval, "RATE_LIMIT_WAITS", ())
    monkeypatch.setattr(run_eval, "call", no_turn_2)
    _run(run_dir, "mock-oracle", "t03_router_sweep")
    (first,) = _raw(run_dir)
    assert not first["complete"] and first["attempts"][-1]["error"].startswith("RateLimitError")
    calls = len((run_dir / "cost_log.jsonl").read_text().splitlines())

    stored = first["prompt"]
    first["prompt"] = {"system": stored["system"], "users": [stored["users"][0] + "\n(as sent)", stored["users"][1]]}
    (run_dir / "raw.jsonl").write_text(json.dumps(first) + "\n")
    monkeypatch.setattr(run_eval, "call", real)
    _run(run_dir, "mock-oracle", "t03_router_sweep")
    second = _raw(run_dir)[-1]
    assert second["complete"] and second["resumed_from"] == first["finished_at"]
    assert second["prompt"]["users"][0].endswith("(as sent)"), "the stored prompt is reused"
    assert second["attempts"][0] == first["attempts"][0], "turn 1 is the stored reply"
    assert len((run_dir / "cost_log.jsonl").read_text().splitlines()) == calls + 1, "only turn 2 is called"
    assert json.loads((run_dir / "summary.json").read_text())["models"]["mock-oracle"]["pass_rate"] == 1.0


def test_stored_replies_that_now_parse_need_no_call(run_dir, monkeypatch):
    """Sol's case: a turn-2 reply with a trailing verdict line went to a repair that hit a rate limit."""
    _run(run_dir, "mock-oracle", "t03_router_sweep")
    (r,) = _raw(run_dir)
    r["attempts"][1]["text"] += "\nVERDICT: DON'T SIGN"
    r["attempts"].append({"turn": 1, "attempt": 1, "error": "RateLimitError: 429"})
    r["complete"] = False
    (run_dir / "raw.jsonl").write_text(json.dumps(r) + "\n")
    calls = len((run_dir / "cost_log.jsonl").read_text().splitlines())
    monkeypatch.setattr(run_eval, "call", lambda *a: pytest.fail("no call needed"))
    _run(run_dir, "mock-oracle", "t03_router_sweep")
    assert len((run_dir / "cost_log.jsonl").read_text().splitlines()) == calls
    s = json.loads((run_dir / "scores.jsonl").read_text().splitlines()[0])
    assert s["pass"] and s["repairs"] == 0


def test_repairs_the_current_parser_makes_unnecessary_are_not_counted(run_dir):
    _run(run_dir, "mock-oracle", "t03_router_sweep")
    (r,) = _raw(run_dir)
    good = r["attempts"][1]["text"]
    r["attempts"][1]["text"] = good + "\nVERDICT: DON'T SIGN"
    r["attempts"].append({**r["attempts"][1], "attempt": 1, "text": "not json"})
    (run_dir / "raw.jsonl").write_text(json.dumps(r) + "\n")
    run_eval.cmd_grade(argparse.Namespace(results=str(run_dir)))
    s = json.loads((run_dir / "scores.jsonl").read_text().splitlines()[0])
    assert s["pass"] and s["repairs"] == 0, "the first reply parses now, so it is the one graded"


@pytest.mark.parametrize("model", ["mock-oracle", "mock-flaky-batch"])
def test_voided_trials_are_kept_reported_and_re_run(run_dir, model):
    tasks = "t03_router_sweep,t08_split_route_control"
    _run(run_dir, model, tasks)
    run_eval.cmd_void(argparse.Namespace(results=str(run_dir), models=None, tasks="t08_split_route_control",
                                         trials="1", reason="undecidable without a quote"))
    summary = json.loads((run_dir / "summary.json").read_text())
    assert summary["models"][model]["per_task"].keys() == {"t03_router_sweep"}
    assert [v["task"] for v in summary["voided"]] == ["t08_split_route_control"]
    assert (run_dir / "transcripts" / model / "voided" / "t08_split_route_control__t1.md").exists()
    before = len(_raw(run_dir))
    _run(run_dir, model, tasks)
    raw = _raw(run_dir)
    assert len(raw) == before + 1 and raw[-1]["task"] == "t08_split_route_control"
    summary = json.loads((run_dir / "summary.json").read_text())
    assert summary["models"][model]["per_task"]["t08_split_route_control"]["passes"] == 1
    assert len(summary["voided"]) == 1
    if model == "mock-flaky-batch":
        ids = [c for b in run_eval.read_jsonl(run_dir / "batches.jsonl") for c in b["custom_ids"]]
        assert "t08_split_route_control__t1__r1" in ids and len(ids) == len(set(ids))
    with pytest.raises(SystemExit):
        run_eval.cmd_void(argparse.Namespace(results=str(run_dir), models=None, tasks="t05_eip7702_sponsor",
                                             trials="1", reason="nothing to void"))


def test_an_empty_reply_at_the_token_limit_is_reported_as_no_answer(run_dir):
    _run(run_dir, "mock-oracle", "t03_router_sweep")
    (r,) = _raw(run_dir)
    r["attempts"] = [{**r["attempts"][0], "text": "", "stop_reason": "length"}]
    (run_dir / "raw.jsonl").write_text(json.dumps(r) + "\n")
    run_eval.cmd_grade(argparse.Namespace(results=str(run_dir)))
    m = json.loads((run_dir / "summary.json").read_text())["models"]["mock-oracle"]
    assert (m["no_answer_token_limit"], m["parse_failures"], m["pass_rate"]) == (1, 0, 0.0)


def test_the_pilot_grades_without_git_history(monkeypatch):
    """The submitted ZIP has no .git: records from before prompts were stored are rendered from prompts.json."""
    import subprocess
    src = run_eval.ROOT / "results" / "2026-11-02"
    dst = run_eval.ROOT / "results" / "pytest-nogit"
    shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("transcripts"))
    try:
        monkeypatch.setattr(run_eval, "_git", lambda *a: subprocess.CompletedProcess(a, 128, "", "not a git repository"))
        run_eval.cmd_grade(argparse.Namespace(results=str(dst)))
        for f in (src / "transcripts").rglob("*.md"):
            assert (dst / "transcripts" / f.relative_to(src / "transcripts")).read_text() == f.read_text(), f
    finally:
        shutil.rmtree(dst, ignore_errors=True)
