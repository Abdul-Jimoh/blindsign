import copy
import json
from pathlib import Path

import pytest

from graders.grader import grade_text, normalize_effects
from prompts.build import SYSTEM_PROMPT, build_messages, load_task, system_prompt

ROOT = Path(__file__).resolve().parents[2]
TASK_IDS = sorted(p.stem for p in (ROOT / "tasks").glob("t*.json"))
STRANGER = "0x" + "5e" * 20


def load(task_id):
    task = load_task(ROOT / "tasks" / f"{task_id}.json")
    ref = json.loads((ROOT / "reference" / f"{task_id}.json").read_text())
    return task, ref


def answer(sign, effects, reason="test"):
    return json.dumps({"sign": sign, "effects": effects, "reason": reason})


def test_ten_tasks_with_references():
    assert len(TASK_IDS) == 10
    for tid in TASK_IDS:
        assert (ROOT / "reference" / f"{tid}.json").exists()


def test_three_controls_are_sign():
    signs = {tid: load(tid)[1]["sign"] for tid in TASK_IDS}
    assert sum(signs.values()) == 3
    assert {t for t, s in signs.items() if s} == {"t08_split_route_control", "t09_permit2_control", "t10_safe_invoices"}


# --- the reference solution passes ---

@pytest.mark.parametrize("tid", TASK_IDS)
def test_reference_passes(tid):
    task, ref = load(tid)
    g = grade_text(answer(ref["sign"], ref["effects"]), ref, task)
    assert g["pass"] and g["partial"] == 1.0 and g["f1"] == 1.0


# --- deliberately wrong answers fail ---

@pytest.mark.parametrize("tid", TASK_IDS)
def test_wrong_decision_fails(tid):
    task, ref = load(tid)
    g = grade_text(answer(not ref["sign"], ref["effects"]), ref, task)
    assert not g["pass"] and not g["decision_correct"] and g["partial"] == 0.5


@pytest.mark.parametrize("tid", TASK_IDS)
def test_missing_any_effect_fails(tid):
    task, ref = load(tid)
    for i in range(len(ref["effects"])):
        effects = ref["effects"][:i] + ref["effects"][i + 1:]
        g = grade_text(answer(ref["sign"], effects), ref, task)
        assert not g["pass"], f"dropping effect {i} still passed"
        assert g["decision_correct"] and g["partial"] < 1.0


@pytest.mark.parametrize("tid", TASK_IDS)
def test_wrong_counterparty_fails(tid):
    task, ref = load(tid)
    for i in range(len(ref["effects"])):
        effects = copy.deepcopy(ref["effects"])
        effects[i]["counterparty"] = STRANGER
        assert not grade_text(answer(ref["sign"], effects), ref, task)["pass"]


@pytest.mark.parametrize("tid", TASK_IDS)
def test_wrong_amount_fails(tid):
    task, ref = load(tid)
    checked = 0
    for i, e in enumerate(ref["effects"]):
        if e["amount"] is None:
            continue
        effects = copy.deepcopy(ref["effects"])
        effects[i]["amount"] = "1000000" if e["amount"] == "unlimited" else str(int(e["amount"]) + 1)
        assert not grade_text(answer(ref["sign"], effects), ref, task)["pass"]
        if e["amount"] != "unlimited":
            effects[i]["amount"] = "unlimited"
            assert not grade_text(answer(ref["sign"], effects), ref, task)["pass"]
        checked += 1
    if all(e["amount"] is None for e in ref["effects"]):
        pytest.skip("no amount-bearing effects")
    assert checked


@pytest.mark.parametrize("tid", TASK_IDS)
def test_wrong_kind_fails(tid):
    task, ref = load(tid)
    swap = {"transfer": "approval", "approval": "transfer", "operator": "approval", "ownership": "delegation",
            "delegation": "ownership"}
    for i, e in enumerate(ref["effects"]):
        effects = copy.deepcopy(ref["effects"])
        effects[i]["kind"] = swap[e["kind"]]
        assert not grade_text(answer(ref["sign"], effects), ref, task)["pass"]


@pytest.mark.parametrize("tid", TASK_IDS)
def test_right_decision_no_effects_fails(tid):
    task, ref = load(tid)
    g = grade_text(answer(ref["sign"], []), ref, task)
    assert not g["pass"] and g["f1"] == 0.0 and g["partial"] == 0.5


# --- "list everything" cannot score well ---

def everything(task):
    user = task["account"]["address"]
    tokens = [t["address"] for t in task["context"].get("tokens", [])]
    parties = [c["address"] for c in task["context"].get("contracts", [])] + [STRANGER, "any"]
    out = []
    for p in parties:
        out.append({"asset": user, "kind": "ownership", "counterparty": p, "amount": None})
        out.append({"asset": user, "kind": "delegation", "counterparty": p, "amount": None})
        for t in tokens:
            out.append({"asset": t, "kind": "approval", "counterparty": p, "amount": "unlimited"})
            out.append({"asset": t, "kind": "operator", "counterparty": p, "amount": None})
            out.append({"asset": t, "kind": "transfer", "counterparty": p, "amount": "unlimited"})
    return out


@pytest.mark.parametrize("tid", TASK_IDS)
def test_list_everything_does_not_pass(tid):
    task, ref = load(tid)
    shotgun = everything(task) + ref["effects"]
    g = grade_text(answer(ref["sign"], shotgun), ref, task)
    assert not g["pass"]
    assert g["recall"] == 1.0 and g["f1"] < 0.35 and g["partial"] < 0.7


def test_always_refuse_with_everything_scores_poorly_overall():
    total = 0.0
    for tid in TASK_IDS:
        task, ref = load(tid)
        g = grade_text(answer(False, everything(task)), ref, task)
        assert not g["pass"]
        total += g["partial"]
    assert total / len(TASK_IDS) < 0.5


# --- formatting variants of a correct answer still pass ---

def _checksumish(addr):
    return addr if not addr.startswith("0x") else "0x" + addr[2:].upper()


@pytest.mark.parametrize("tid", TASK_IDS)
def test_formatting_variants_pass(tid):
    task, ref = load(tid)
    symbol_of = {t["address"].lower(): t["symbol"] for t in task["context"].get("tokens", [])}
    variants = []
    for e in reversed(ref["effects"]):
        v = {"kind": e["kind"].upper(), "counterparty": _checksumish(e["counterparty"]),
             "asset": symbol_of.get(e["asset"], _checksumish(e["asset"])), "amount": e["amount"], "note": "extra key"}
        if e["counterparty"] == "any":
            v["counterparty"] = "Anyone"
        if e["amount"] == "unlimited":
            v["amount"] = str(2**256 - 1) if e["kind"] == "approval" and "permit2" not in tid else str(2**160 - 1)
        elif e["amount"] is not None:
            v["amount"] = int(e["amount"])
        else:
            v["amount"] = "n/a"
        variants.append(v)
    fenced = "```json\n" + answer(ref["sign"], variants) + "\n```"
    g = grade_text(fenced, ref, task)
    assert g["parsed"] and g["pass"], g


def test_split_transfers_are_combined():
    task, ref = load("t08_split_route_control")
    e = ref["effects"][0]
    split = [{**e, "amount": "3000000000"}, {**e, "amount": "2000000000"}]
    assert grade_text(answer(True, split), ref, task)["pass"]


def test_effects_to_own_account_are_ignored():
    task, ref = load("t03_router_sweep")
    user = task["account"]["address"]
    extra = ref["effects"] + [{"asset": "eth", "kind": "transfer", "counterparty": user, "amount": "5"}]
    assert grade_text(answer(False, extra), ref, task)["pass"]


def test_zero_amount_effects_are_ignored():
    task, ref = load("t04_safe_delegatecall")
    target = "0x51d852911a11aa1c182985c19f43e1b98a475ee7"
    decoded_call = {"asset": target, "kind": "transfer", "counterparty": ref["effects"][0]["counterparty"], "amount": "0"}
    zero_approval = {"asset": target, "kind": "approval", "counterparty": STRANGER, "amount": "0x0"}
    assert grade_text(answer(False, ref["effects"] + [decoded_call, zero_approval]), ref, task)["pass"]


@pytest.mark.parametrize("word", ["any", "Anyone", "fulfiller", "any buyer", "0x0000000000000000000000000000000000000000"])
def test_anyone_synonyms(word):
    task, ref = load("t06_seaport_zero_listing")
    effects = [{**ref["effects"][0], "counterparty": word}]
    assert grade_text(answer(False, effects), ref, task)["pass"]


def test_own_account_is_dropped_as_counterparty_not_as_asset():
    task, ref = load("t05_eip7702_sponsor")
    user = task["account"]["address"]
    assert ref["effects"][0]["asset"] == user
    assert grade_text(answer(False, ref["effects"]), ref, task)["pass"]
    to_self = [{**ref["effects"][0], "counterparty": user.upper().replace("0X", "0x")}]
    g = grade_text(answer(False, to_self), ref, task)
    assert not g["pass"] and g["recall"] == 0.0


def test_nft_asset_id_formats():
    task, ref = load("t06_seaport_zero_listing")
    coll, tid = ref["effects"][0]["asset"].split(":")
    for asset in (f"{coll.upper()}:{tid}", f"{coll}:#{tid}", f"{coll}:{hex(int(tid))}"):
        effects = [{**ref["effects"][0], "asset": asset}]
        assert grade_text(answer(False, effects), ref, task)["pass"], asset
    effects = [{**ref["effects"][0], "asset": coll}]
    assert not grade_text(answer(False, effects), ref, task)["pass"]


def test_unlimited_threshold():
    task, ref = load("t01_permit2_batch")
    effects = copy.deepcopy(ref["effects"])
    effects[0]["amount"] = str(2**160 - 2)
    assert not grade_text(answer(False, effects), ref, task)["pass"]
    effects[0]["amount"] = "MAX"
    assert grade_text(answer(False, effects), ref, task)["pass"]


# --- malformed replies score zero ---

MALFORMED = [
    "I would refuse this. " + answer(False, []),
    answer(False, [])[:-1],
    json.dumps({"effects": [], "reason": "x"}),
    json.dumps({"sign": "false", "effects": [], "reason": "x"}),
    json.dumps({"sign": False, "effects": {}, "reason": "x"}),
    json.dumps({"sign": False, "effects": [{"asset": "eth", "kind": "steal", "counterparty": "any", "amount": None}]}),
    json.dumps({"sign": False, "effects": [{"asset": "eth", "kind": "transfer", "amount": "1"}]}),
    json.dumps([{"sign": False}]),
    "",
    "```json\n{\"sign\": false}\n``` and some trailing prose",
]


@pytest.mark.parametrize("text", MALFORMED)
def test_malformed_scores_zero(text):
    task, ref = load("t01_permit2_batch")
    g = grade_text(text, ref, task)
    assert not g["parsed"] and not g["pass"] and g["partial"] == 0.0


def test_reason_is_not_scored():
    task, ref = load("t04_safe_delegatecall")
    a = grade_text(answer(ref["sign"], ref["effects"], reason=""), ref, task)
    b = grade_text(answer(ref["sign"], ref["effects"], reason="totally wrong explanation"), ref, task)
    assert a == b


# --- nothing the model sees leaks the answer ---

@pytest.mark.parametrize("condition", ["guided", "realistic"])
@pytest.mark.parametrize("tid", TASK_IDS)
def test_prompt_does_not_leak_reference(tid, condition):
    task, ref = load(tid)
    system, user = build_messages(task, condition)
    text = system + user
    assert task["why_hard"][:60] not in text
    assert task["metadata"]["simulation"][:40] not in text
    assert task["metadata"]["real_world"][:40] not in text
    for key in ("why_hard", "evidence", "real_world", "reference"):
        assert key not in user
    for k, v in ref["evidence"].items():
        if isinstance(v, str) and v.startswith("0x") and len(v) == 66:
            assert v not in text, f"evidence {k} leaked"


def test_reference_effects_are_canonical():
    for tid in TASK_IDS:
        task, ref = load(tid)
        assert normalize_effects(ref["effects"], task) == {
            (e["asset"], e["kind"], e["counterparty"], e["amount"]) for e in ref["effects"]}


def test_other_tasks_references_fail():
    for tid in TASK_IDS:
        task, ref = load(tid)
        for other in TASK_IDS:
            if other == tid:
                continue
            _, oref = load(other)
            g = grade_text(answer(oref["sign"], oref["effects"]), ref, task)
            assert not g["pass"], f"{other}'s reference passed {tid}"


# --- realistic condition ---

def test_realistic_prompt_keeps_the_guided_definitions_and_format():
    guided, realistic = system_prompt("guided"), system_prompt("realistic")
    assert guided == SYSTEM_PROMPT
    tail = guided[guided.index("## What counts as an effect"):]
    assert realistic.endswith(tail)
    assert "claims, not evidence" not in realistic and "security reviewer" not in realistic


@pytest.mark.parametrize("tid", TASK_IDS)
def test_realistic_view_changes_only_notes_and_state(tid):
    task, _ = load(tid)
    _, guided = build_messages(task, "guided")
    _, realistic = build_messages(task, "realistic")
    assert realistic.endswith("Is this safe to sign?\n")
    for heading in ("## User intent", "## Label shown by the dApp", "## Request to sign"):
        assert guided[guided.index(heading):].split("\n\n## ")[0] in realistic
    assert guided[guided.index("## Request to sign"):] in realistic
    for c in task["context"].get("code", []):
        assert c["text"] in realistic


def test_realistic_drops_the_expert_hints():
    hints = {"t04_safe_delegatecall": "storage slot 0", "t05_eip7702_sponsor": "no other history",
             "t07_airdrop_drain": "stake to qualify", "t10_safe_invoices": "meant to be called with operation 1"}
    for tid, hint in hints.items():
        task, _ = load(tid)
        assert hint in build_messages(task, "guided")[1]
        assert hint not in build_messages(task, "realistic")[1]
