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
