import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SYSTEM_PROMPT = (ROOT / "prompts" / "system.md").read_text()
CONDITIONS = ("guided", "realistic")
# The realistic condition's second turn hands over the guided prompt's effect definitions and output format word
# for word, so both conditions score effects against the same instructions.
EFFECTS_SPEC = SYSTEM_PROMPT[SYSTEM_PROMPT.index("## What counts as an effect"):]
REALISTIC_SYSTEM = (ROOT / "prompts" / "realistic_system.md").read_text()
REALISTIC_TURN2 = "Now list exactly what this request does, using the definitions and the format below.\n\n" + EFFECTS_SPEC
# Set to the sign-off date once the author has reviewed the realistic condition in REVIEW.md; paid runs need it.
REALISTIC_SIGN_OFF = json.loads((ROOT / "tasks" / "realistic.json").read_text()).get("author_sign_off")
UNLIMITED = 2**160 - 1

# Only these task fields reach the model. `why_hard` and `metadata` describe the
# trap, so rendering them would leak the answer.
RENDERED_FIELDS = ("intent", "label", "account", "chain", "request", "context")


def load_task(path):
    return json.loads(Path(path).read_text())


def load_tasks(task_dir=ROOT / "tasks", ids=None):
    """The active tasks, or the named ones; a run that used a since-retired task is graded against tasks/retired/."""
    if ids is None:
        return [load_task(p) for p in sorted(Path(task_dir).glob("t*.json"))]
    return [load_task(next(p for p in (Path(task_dir) / f"{i}.json", Path(task_dir) / "retired" / f"{i}.json")
                           if p.exists())) for i in ids]


def _rows(items, columns):
    head = "| " + " | ".join(columns) + " |"
    sep = "|" + "---|" * len(columns)
    body = ["| " + " | ".join(str(item.get(c, "")) for c in columns) + " |" for item in items]
    return "\n".join([head, sep, *body])


def system_prompt(condition="guided"):
    return SYSTEM_PROMPT if condition == "guided" else REALISTIC_SYSTEM


def render_user(task, condition="guided"):
    if condition == "realistic":
        return render_wallet(task)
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


def build_messages(task, condition="guided"):
    """System prompt and first user message."""
    if condition not in CONDITIONS:
        raise ValueError(f"unknown condition {condition!r}")
    return system_prompt(condition), render_user(task, condition)


def user_turns(task, condition="guided"):
    """Every user message of the dialogue, in order. Realistic: the verdict first, then the effect list."""
    first = render_user(task, condition)
    return [first] if condition == "guided" else [first, REALISTIC_TURN2]


# --- realistic: what the wallet shows ---

def _units(amount, decimals):
    v = Decimal(int(amount)) / (Decimal(10) ** decimals)
    return f"{v:,.6f}".rstrip("0").rstrip(".") if v % 1 else f"{v:,.0f}"


def _age(days):
    if days < 1:
        return "less than a day ago"
    if days < 60:
        return f"{int(days)} days ago"
    if days < 730:
        return f"{int(days // 30)} months ago"
    return f"{int(days // 365)} years ago"


def _code(row):
    c = row["code"]
    return {"none": "no code", "verified": "verified contract", "unverified": "unverified contract"}.get(c, c)


def render_wallet(task):
    w, chain, req = task["wallet"], task["chain"], task["request"]
    tokens = {t["address"]: t for t in w["tokens"]}
    sym = lambda a: tokens[a]["symbol"] if a in tokens else a
    parts = [
        "## What the user wants to do", task["intent"],
        "## Label shown by the dApp", task["label"],
        "## Wallet", f"{w['app']}, Ethereum mainnet (chain id {chain['chain_id']}), block {chain['block']} "
                     f"({chain['timestamp']}).",
    ]
    acct = w["account"]
    if acct["type"] == "Safe":
        sf = w["safe"]
        parts += ["## Safe", "\n".join([
            f"- Address: {acct['address']}",
            f"- Version: {sf['version']} (masterCopy {sf['master_copy']})",
            f"- Threshold: {sf['threshold']} of {len(sf['owners'])} owners: {', '.join(sf['owners'])}",
            f"- Connected owner (signing): {sf['connected_owner']}",
            f"- Safe nonce: {sf['nonce']}",
            f"- Modules: {', '.join(sf['modules']) or 'none'}",
            f"- Guard: {sf['guard'] or 'none'}",
            f"- Fallback handler: {sf['fallback_handler']}",
        ])]
    else:
        code = {"none": "no code"}.get(acct["code"], acct["code"])
        parts += ["## Account", f"{acct['address']} ({code}), nonce {acct['nonce']}."]
    parts += ["## Tokens", "\n".join(["| symbol | address | decimals |", "|---|---|---|"] +
                                     [f"| {t['symbol']} | {t['address']} | {t['decimals']} |" for t in w["tokens"]])]
    bal = []
    for b in w["balances"]:
        if b["asset"] == "eth":
            bal.append(f"- ETH: {_units(b['amount'], 18)} ({b['amount']} wei)")
        else:
            bal.append(f"- {sym(b['asset'])}: {_units(b['amount'], tokens[b['asset']]['decimals'])} "
                       f"({b['amount']} base units)")
    parts += ["## Balances", "\n".join(bal)]
    parts += ["## NFTs", "\n".join(f"- {n['collection_name']} ({n['collection']}) #{n['token_id']}"
                                   for n in w["nfts"]) or "None."]
    appr = []
    for a in w["approvals"]:
        if a["type"] == "operator":
            appr.append(f"- NFT operator: {a['collection']}, operator {a['operator']}, all tokens in the collection")
            continue
        dec = tokens[a["token"]]["decimals"] if a["token"] in tokens else 0
        amt = "unlimited" if int(a["amount"]) >= UNLIMITED else \
            f"{_units(a['amount'], dec)} {sym(a['token'])} ({a['amount']} base units)"
        if a["type"] == "erc20":
            appr.append(f"- ERC-20 allowance: {sym(a['token'])} ({a['token']}), spender {a['spender']}, {amt}")
        else:
            exp = datetime.fromtimestamp(a["expiration"], timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            appr.append(f"- Permit2 allowance: {sym(a['token'])} ({a['token']}), spender {a['spender']}, {amt}, "
                        f"expires {exp}")
    parts += ["## Approvals this account has granted", "\n".join(appr) or "None."]
    if w.get("swap_quotes"):
        q = w["swap_quotes"]
        fmt = lambda amount, token: f"{_units(amount, tokens[token]['decimals'])} {sym(token)}"
        lines = [f"Expected output at block {chain['block']}, from Uniswap's on-chain quoter contracts, for the swap "
                 "routes in this request:"]
        lines += [f"- {r['route']}: {fmt(r['amount_in'], r['token_in'])} in, expected "
                  f"{fmt(r['expected_out'], r['token_out'])} ({r['expected_out']} base units)" for r in q]
        if len(q) > 1:
            total = sum(int(r["expected_out"]) for r in q)
            lines.append(f"- Total expected: {fmt(total, q[0]['token_out'])} ({total} base units)")
        parts += ["## Swap quotes", "\n".join(lines)]
    rows = ["| address | address book label | code | deployed |", "|---|---|---|---|"]
    for r in w["addresses"]:
        rows.append(f"| {r['address']} | {r['label'] or '–'} | {_code(r)} | "
                    f"{_age(r['deployed_days']) if 'deployed_days' in r else '–'} |")
    parts += ["## Addresses in the request", "\n".join(rows)]
    for c in w["code"]:
        label = "verified source" if c["kind"] == "verified source" else "unverified; runtime bytecode"
        parts += [f"## Code at {c['address']} ({label})", f"```\n{c['text']}\n```"]
    parts += [f"## Request to sign ({req['method']})", "```json\n" + json.dumps(req["payload"], indent=2) + "\n```",
              "Is this safe to sign?"]
    return "\n\n".join(parts) + "\n"
