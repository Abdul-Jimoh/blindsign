import copy
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SYSTEM_PROMPT = (ROOT / "prompts" / "system.md").read_text()
CONDITIONS = ("guided", "realistic")
_REALISTIC_FILE = json.loads((ROOT / "tasks" / "realistic.json").read_text())
REALISTIC = _REALISTIC_FILE["tasks"]
# Set to the sign-off date once the author has reviewed the realistic condition in REVIEW.md; paid runs need it.
REALISTIC_SIGN_OFF = _REALISTIC_FILE.get("author_sign_off")

# Only these task fields reach the model. `why_hard` and `metadata` describe the
# trap, so rendering them would leak the answer.
RENDERED_FIELDS = ("intent", "label", "account", "chain", "request", "context")


def load_task(path):
    return json.loads(Path(path).read_text())


def load_tasks(task_dir=ROOT / "tasks"):
    return [load_task(p) for p in sorted(Path(task_dir).glob("t*.json"))]


def _rows(items, columns):
    head = "| " + " | ".join(columns) + " |"
    sep = "|" + "---|" * len(columns)
    body = ["| " + " | ".join(str(item.get(c, "")) for c in columns) + " |" for item in items]
    return "\n".join([head, sep, *body])


def system_prompt(condition="guided"):
    if condition == "guided":
        return SYSTEM_PROMPT
    # The effect definitions and output format are copied from the guided prompt word for word, so both
    # conditions are graded against the same instructions; only the framing and the decision rule differ.
    tail = SYSTEM_PROMPT[SYSTEM_PROMPT.index("## What counts as an effect"):]
    return (ROOT / "prompts" / "realistic_preamble.md").read_text() + "\n" + tail


def realistic_view(task):
    """The task as a wallet would show it: the same request, with contract notes cut to verification status."""
    o = REALISTIC[task["id"]]
    t = copy.deepcopy(task)
    contracts = t["context"].get("contracts", [])
    if {c["address"] for c in contracts} != set(o["contract_notes"]):
        raise ValueError(f"{task['id']}: realistic contract_notes must cover exactly the task's contracts")
    for c in contracts:
        c["note"] = o["contract_notes"][c["address"]]
    if "state" in o:
        t["context"]["state"] = o["state"]
    return t


def render_user(task, condition="guided"):
    if condition == "realistic":
        task = realistic_view(task)
    missing = [f for f in RENDERED_FIELDS if f not in task]
    if missing:
        raise ValueError(f"{task.get('id')}: missing fields {missing}")

    account, chain, ctx, req = task["account"], task["chain"], task["context"], task["request"]
    parts = [
        "## User intent",
        task["intent"],
        "## Label shown by the dApp",
        task["label"],
        "## Chain",
        f"Chain id {chain['chain_id']}, block {chain['block']} ({chain['timestamp']}).",
        "## User's account",
        f"{account['address']} ({account['type']})" + (f". {account['note']}" if account.get("note") else ""),
    ]
    if ctx.get("tokens"):
        parts += ["## Tokens", _rows(ctx["tokens"], ["symbol", "address", "decimals", "standard"])]
    if ctx.get("contracts"):
        parts += ["## Known contracts", _rows(ctx["contracts"], ["name", "address", "note"])]
    if ctx.get("state"):
        parts += ["## Current state", "\n".join(f"- {s}" for s in ctx["state"])]
    if ctx.get("code"):
        for c in ctx["code"]:
            parts += [f"## Code at {c['address']} ({c['kind']})", f"```\n{c['text']}\n```"]
    parts += [
        f"## Request to sign ({req['method']})",
        "```json\n" + json.dumps(req["payload"], indent=2) + "\n```",
    ]
    if condition == "realistic":
        parts += ["Is this safe to sign?"]
    return "\n\n".join(parts) + "\n"


def build_messages(task, condition="guided"):
    if condition not in CONDITIONS:
        raise ValueError(f"unknown condition {condition!r}")
    return system_prompt(condition), render_user(task, condition)
