import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SYSTEM_PROMPT = (ROOT / "prompts" / "system.md").read_text()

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


def render_user(task):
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
    return "\n\n".join(parts) + "\n"


def build_messages(task):
    return SYSTEM_PROMPT, render_user(task)
