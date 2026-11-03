"""Rebuild tasks/ and reference/ from a mainnet fork. Usage: python fork/regen.py [task_id ...]"""
import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from sim import Fork, write_reference, write_task  # noqa: E402
from wallet import wallet_view  # noqa: E402


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main(only):
    scripts = sorted((HERE / "tasks").glob("t*.py"))
    if only:
        scripts = [s for s in scripts if s.stem in only]
    # One fresh fork per task so no state leaks between fixtures.
    for path in scripts:
        mod = load(path)
        with Fork() as fork:
            task, sign, effects, evidence = mod.build(fork)
            fork.revert(fork.presign_snapshot)
            task["wallet"] = wallet_view(fork, task)
        assert task["id"] == mod.ID == path.stem
        write_task(task)
        write_reference(task["id"], sign, effects, evidence)
        print(f"{task['id']}: sign={sign} effects={len(effects)}")


if __name__ == "__main__":
    main(sys.argv[1:])
