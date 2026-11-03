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
    assert summary["mock-refuse-all"]["partial_mean"] == pytest.approx(0.35)
    base = json.loads((run_dir / "summary.json").read_text())["baseline_always_refuse"]
    assert base == {"pass_rate": 0.0, "decision_accuracy": 0.7, "partial_mean": 0.35}
    assert summary["mock-refuse-all"]["decision_accuracy"] == 0.7
    assert summary["mock-flaky"]["pass_rate"] == 1.0
    raw = [json.loads(l) for l in (run_dir / "raw.jsonl").read_text().splitlines()]
    assert len(raw) == 3 * 10 * 2
    assert all(len(r["attempts"]) == 2 for r in raw if r["model"] == "mock-flaky")
    assert len(list((run_dir / "transcripts").rglob("*.md"))) == 60

    run_eval.cmd_run(args)
    assert len((run_dir / "raw.jsonl").read_text().splitlines()) == 60, "a re-run must not repeat finished trials"


def test_pass_hat_k():
    assert run_eval.pass_hat_k(5, 5, 5) == 1.0
    assert run_eval.pass_hat_k(5, 4, 5) == 0.0
    assert run_eval.pass_hat_k(5, 4, 1) == pytest.approx(0.8)
    assert run_eval.pass_hat_k(5, 3, 2) == pytest.approx(0.3)


def test_batch_mode_resumes_without_resubmitting(run_dir):
    args = argparse.Namespace(models="mock-flaky-batch", tasks="t01_permit2_batch,t04_safe_delegatecall",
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
    assert all(json.loads(l)["condition"] == "realistic" for l in (run_dir / "raw.jsonl").read_text().splitlines())
    assert "Is this safe to sign?" in (run_dir / "transcripts" / "mock-oracle" / "t01_permit2_batch__t1.md").read_text()
    with pytest.raises(SystemExit):
        run_eval.cmd_run(argparse.Namespace(**{**vars(args), "condition": "guided"}))


def test_resume_keeps_first_settings_and_redo_supersedes(run_dir, monkeypatch):
    oracle = next(m for m in run_eval.load_models(["mock-oracle"]))
    priced = {**oracle, "price_per_mtok": {"input": 1.0, "output": 1.0}}
    monkeypatch.setattr(run_eval, "git_commit", lambda: "first")
    monkeypatch.setattr(run_eval, "load_models", lambda names=None: [priced])
    args = argparse.Namespace(models="mock-oracle", tasks="t01_permit2_batch", trials=1, run_id=run_dir.name,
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
    assert (run_dir / "transcripts" / "mock-oracle" / "superseded" / "t01_permit2_batch__t1__superseded1.md").exists()
    assert len((run_dir / "scores.jsonl").read_text().splitlines()) == 2
    costs = [json.loads(l)["cost_usd"] for l in (run_dir / "cost_log.jsonl").read_text().splitlines()]
    assert len(costs) == 3, "the superseded call stays in the cost log"
    per_run = json.loads((run_dir / "summary.json").read_text())["models"]["mock-oracle"]["cost_total_usd"]
    assert costs[0] > 0 and per_run == pytest.approx(sum(costs[1:]), abs=1e-4), "only graded records are costed"


def test_realistic_needs_sign_off_for_paid_models(run_dir, monkeypatch):
    monkeypatch.setattr(run_eval, "REALISTIC_SIGN_OFF", None)
    monkeypatch.setattr(run_eval, "call", lambda *a: pytest.fail("no call may be made"))
    with pytest.raises(SystemExit, match="sign-off"):
        run_eval.cmd_run(argparse.Namespace(models="claude-opus-5-5", tasks=None, trials=1, run_id=run_dir.name,
                                            budget=7.0, workers=1, condition="realistic"))


def test_redo_refuses_batch_models(run_dir):
    with pytest.raises(SystemExit):
        run_eval.cmd_run(argparse.Namespace(models="mock-flaky-batch", tasks=None, trials=1, run_id=run_dir.name,
                                            budget=0.0, workers=1, redo_trials="1"))
