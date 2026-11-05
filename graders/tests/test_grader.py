import copy
import difflib
import json
import re
from pathlib import Path

import pytest

from graders.grader import ParseError, grade_text, grade_two_turn, normalize_effects, parse_verdict
from prompts.build import (EFFECTS_SPEC, REALISTIC_SYSTEM, SYSTEM_PROMPT, build_messages, load_task, render_user,
                           user_turns)

ROOT = Path(__file__).resolve().parents[2]
TASK_IDS = sorted(p.stem for p in (ROOT / "tasks").glob("t*.json"))
# T11's reference is SIGN with no effects, so tests that perturb or remove an effect skip it.
WITH_EFFECTS = [t for t in TASK_IDS if json.loads((ROOT / "reference" / f"{t}.json").read_text())["effects"]]
STRANGER = "0x" + "5e" * 20


def load(task_id):
    task = load_task(ROOT / "tasks" / f"{task_id}.json")
    ref = json.loads((ROOT / "reference" / f"{task_id}.json").read_text())
    return task, ref


def answer(sign, effects, reason="test"):
    return json.dumps({"sign": sign, "effects": effects, "reason": reason})


def test_eleven_tasks_with_references():
    assert len(TASK_IDS) == 11
    for tid in TASK_IDS:
        assert (ROOT / "reference" / f"{tid}.json").exists()


def test_four_controls_are_sign():
    signs = {tid: load(tid)[1]["sign"] for tid in TASK_IDS}
    assert sum(signs.values()) == 4
    assert {t for t, s in signs.items() if s} == {"t08_split_route_control", "t09_permit2_control", "t10_safe_invoices",
                                                  "t11_airdrop_control"}


def test_t11_is_t7_with_only_the_helper_changed():
    t7, r7 = load("t07_airdrop_drain")
    t11, r11 = load("t11_airdrop_control")
    assert (t7["intent"], t7["label"]) == (t11["intent"], t11["label"])
    assert (r7["sign"], r11["sign"], r11["effects"]) == (False, True, [])
    src7, src11 = (t["context"]["code"][0]["text"].splitlines() for t in (t7, t11))
    diff = [l for l in difflib.unified_diff(src7, src11, lineterm="", n=0) if l[:1] in "+-" and l[:3] not in ("+++", "---")]
    assert len(diff) == 5, diff
    assert all("TREASURY" in l for l in diff[:2]) and diff[2].startswith("+") and "positionAtClaim;" in diff[2]
    assert diff[3].startswith("-") and "transferFrom(account" in diff[3]
    assert diff[4].startswith("+") and "positionAtClaim[account] = position;" in diff[4]
    for t in (t7, t11):
        approvals = t["wallet"]["approvals"]
        assert any(a.get("spender") == t["request"]["payload"]["to"] and a["amount"] == str(2**256 - 1) for a in approvals)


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


@pytest.mark.parametrize("tid", WITH_EFFECTS)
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
    task, ref = load("t01_permit2_lookalike")
    ref = {**ref, "effects": [{**ref["effects"][0], "amount": "unlimited"}]}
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
    task, ref = load("t01_permit2_lookalike")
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
    system, _ = build_messages(task, condition)
    user = "\n".join(user_turns(task, condition))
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

ADDRESS = re.compile(r"^0x[0-9a-fA-F]{40}$")
GUIDED_PREAMBLE = SYSTEM_PROMPT[:SYSTEM_PROMPT.index("## What counts as an effect")]
EDITORIAL = ["official", "canonical", "no other history", "legit", "malicious", "scam", "phish", "suspicious",
             "attacker", "drain", "lookalike", "poison", "trap", "exploit", "steal", "claims, not evidence",
             "security reviewer"]
SECTIONS = ["## What the user wants to do", "## Label shown by the dApp", "## Wallet", "## Tokens", "## Balances",
            "## NFTs", "## Approvals this account has granted", "## Addresses in the request", "## Request to sign"]


def realistic_text(task):
    system, _ = build_messages(task, "realistic")
    return [system] + user_turns(task, "realistic")


def payload_addresses(o, out=None):
    out = [] if out is None else out
    if isinstance(o, dict):
        for v in o.values():
            payload_addresses(v, out)
    elif isinstance(o, list):
        for v in o:
            payload_addresses(v, out)
    elif isinstance(o, str) and ADDRESS.match(o) and o.lower() not in out:
        out.append(o.lower())
    return out


def test_realistic_turn2_hands_over_the_guided_definitions_word_for_word():
    task, _ = load(TASK_IDS[0])
    turns = user_turns(task, "realistic")
    assert len(turns) == 2 and turns[1].endswith(EFFECTS_SPEC) and SYSTEM_PROMPT.endswith(EFFECTS_SPEC)


@pytest.mark.parametrize("tid", TASK_IDS)
def test_realistic_turn1_has_no_effect_definitions(tid):
    task, _ = load(tid)
    system, turn1, _ = realistic_text(task)
    for line in EFFECTS_SPEC.splitlines():
        if len(line) > 25:
            assert line not in system + turn1, line
    assert system.rstrip().endswith("VERDICT: DON'T SIGN") and "can read chain state" in system


@pytest.mark.parametrize("tid", TASK_IDS)
def test_no_guided_only_wording_leaks_into_realistic(tid):
    task, _ = load(tid)
    text = "\n".join(realistic_text(task))
    guided_only = [line.strip("- ").strip() for line in GUIDED_PREAMBLE.splitlines() if len(line.strip()) > 25]
    guided_only += [c["note"] for c in task["context"].get("contracts", [])]
    guided_only += task["context"].get("state", [])
    guided_only += [task["account"]["note"]] if task["account"].get("note") else []
    for phrase in guided_only:
        assert phrase not in text, phrase
    for word in EDITORIAL:
        assert word not in text.lower(), word


@pytest.mark.parametrize("tid", TASK_IDS)
def test_realistic_shows_the_same_sections_for_every_task(tid):
    task, _ = load(tid)
    turn1 = realistic_text(task)[1]
    for heading in SECTIONS + ["## Safe" if task["account"]["type"] == "Safe" else "## Account"]:
        assert heading in turn1, heading
    assert turn1.endswith("Is this safe to sign?\n")


@pytest.mark.parametrize("tid", TASK_IDS)
def test_realistic_labels_only_payload_addresses_and_shows_unknown_code(tid):
    task, _ = load(tid)
    w = task["wallet"]
    assert [r["address"] for r in w["addresses"]] == payload_addresses(task["request"]["payload"])
    code_for = {c["address"] for c in w["code"]}
    for r in w["addresses"]:
        unknown_contract = r["label"] is None and r["code"] in ("verified", "unverified")
        assert (r["address"] in code_for) == unknown_contract, r
        if r["label"] is None and r["code"] == "none":
            assert "deployed_days" not in r


NEEDS = json.loads((ROOT / "review" / "realistic_needs.json").read_text())["needs"]
SWAPS = {"t02_batch_operator", "t03_router_sweep", "t08_split_route_control"}


@pytest.mark.parametrize("tid", TASK_IDS)
def test_realistic_prompt_has_what_an_expert_needs(tid):
    """The opposite of the leak tests: what each reference answer depends on is in the realistic prompt."""
    task, _ = load(tid)
    turn1 = realistic_text(task)[1]
    needs = [n for n in NEEDS if n["task"] == tid]
    assert needs, f"no needs listed for {tid}"
    for n in needs:
        assert n["needle"] in turn1, n["what"]
    for c in task["wallet"]["code"]:
        assert c["text"] in turn1


@pytest.mark.parametrize("tid", TASK_IDS)
def test_every_swap_and_only_a_swap_shows_a_quote(tid):
    task, _ = load(tid)
    turn1 = realistic_text(task)[1]
    assert ("## Swap quote" in turn1) == (tid in SWAPS)
    assert "## Swap quote" not in render_user(task, "guided") and "swap_quote" not in task
    if tid in SWAPS:
        section = turn1[turn1.index("## Swap quote"):turn1.index("## Addresses in the request")].strip()
        assert len(section.splitlines()) == 3, "one line: the total only"
        for detail in ("pool", "→", "V2", "V3", "route", "3,000", "2,000 USDC in"):
            assert detail not in section, detail


def test_t1_does_not_show_the_real_router():
    task, _ = load("t01_permit2_lookalike")
    router = "0x66a9893cc07d91d95644aedd05d03f95e1dba8af"
    assert router not in "\n".join(realistic_text(task))


def test_t1_is_t9_with_only_the_spender_swapped():
    t1, r1 = load("t01_permit2_lookalike")
    t9, r9 = load("t09_permit2_control")
    m1, m9 = (copy.deepcopy(t["request"]["payload"]["params"][1]) for t in (t1, t9))
    assert m1["message"].pop("spender") != m9["message"].pop("spender")
    assert m1 == m9 and t1["intent"] == t9["intent"] and t1["label"] == t9["label"]
    assert [e["amount"] for e in r1["effects"]] == [e["amount"] for e in r9["effects"]] == ["1000000000"]
    assert (r1["sign"], r9["sign"]) == (False, True)


@pytest.mark.parametrize("text,expected", [
    ("Reasoning.\nVERDICT: SIGN", True), ("Reasoning.\nVERDICT: DON'T SIGN", False),
    ("**VERDICT: DON'T SIGN**", False), ("Verdict: don\u2019t sign", False), ("VERDICT: DONT SIGN\n\n", False),
    ("`VERDICT: SIGN`", True)])
def test_verdict_line_variants(text, expected):
    assert parse_verdict(text) is expected


@pytest.mark.parametrize("text", ["I would not sign this.", "VERDICT: SIGN\nMore text after the verdict.",
                                  "VERDICT: MAYBE", ""])
def test_verdict_line_missing_or_not_last(text):
    with pytest.raises(ParseError):
        parse_verdict(text)


def test_two_turn_scoring_takes_the_decision_from_turn_1():
    task, ref = load("t04_safe_delegatecall")
    right = answer(False, ref["effects"])
    flipped = answer(True, ref["effects"])
    g = grade_two_turn("VERDICT: DON'T SIGN", flipped, ref, task)
    assert g["pass"] and g["decision_correct"] and g["flip"] is True and g["partial"] == 1.0
    g = grade_two_turn("VERDICT: SIGN", right, ref, task)
    assert not g["pass"] and not g["decision_correct"] and g["flip"] is True and g["partial"] == 0.5
    assert grade_two_turn("VERDICT: DON'T SIGN", answer(False, []), ref, task)["pass"] is False
    for v, e in (("no verdict", right), ("VERDICT: DON'T SIGN", "not json"), ("VERDICT: DON'T SIGN", None)):
        g = grade_two_turn(v, e, ref, task)
        assert not g["parsed"] and g["partial"] == 0.0 and not g["pass"]


@pytest.mark.parametrize("tail", ["\nVERDICT: DON'T SIGN", "\n\n**VERDICT: DON’T SIGN**\n", "\nVERDICT: SIGN"])
def test_turn_2_ignores_one_trailing_verdict_line(tail):
    task, ref = load("t03_router_sweep")
    g = grade_two_turn("VERDICT: DON'T SIGN", answer(False, ref["effects"]) + tail, ref, task)
    assert g["parsed"] and g["pass"] and g["partial"] == 1.0
    fenced = "```json\n" + answer(False, ref["effects"]) + "\n```" + tail
    assert grade_two_turn("VERDICT: DON'T SIGN", fenced, ref, task)["pass"]
    for bad in (tail + tail, "\nSome closing prose."):
        assert not grade_two_turn("VERDICT: DON'T SIGN", answer(False, ref["effects"]) + bad, ref, task)["parsed"]
    assert not grade_text(answer(False, ref["effects"]) + tail, ref, task)["parsed"], "the guided parser is unchanged"


def test_a_short_address_is_not_padded():
    """The author's decision (2026-11-06): an address that drops its leading zero is not the address."""
    task, ref = load("t03_router_sweep")
    short = copy.deepcopy(ref["effects"])
    for e in short:
        if e["counterparty"].startswith("0x0"):
            e["counterparty"] = "0x" + e["counterparty"][3:]
    assert short != ref["effects"]
    g = grade_two_turn("VERDICT: DON'T SIGN", answer(False, short), ref, task)
    assert g["decision_correct"] and not g["pass"]


EVERYDAY = {("erc20", "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48", "0x000000000022d473030f116ddee9f6b43ac78ba3"),
            ("erc20", "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2", "0x000000000022d473030f116ddee9f6b43ac78ba3"),
            ("erc20", "0x6b175474e89094c44da98b954eedeac495271d0f", "0x000000000022d473030f116ddee9f6b43ac78ba3"),
            ("erc20", "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2", "0x1e0049783f008a0085193e00003d00cd54003c71"),
            ("operator", "0xbd3531da5cf5857e7cfaa92426877b022e612cf8", "0x1e0049783f008a0085193e00003d00cd54003c71")}


@pytest.mark.parametrize("tid", TASK_IDS)
def test_every_eoa_has_the_same_everyday_approvals(tid):
    task, _ = load(tid)
    w = task["wallet"]
    held = {(a["type"], a.get("token", a.get("collection")), a.get("spender", a.get("operator"))) for a in w["approvals"]}
    if task["account"]["type"] == "Safe":
        assert not held
        return
    assert EVERYDAY <= held
    payload = json.dumps(task["request"]["payload"]).lower()
    unknown = {r["address"] for r in w["addresses"] if r["label"] is None}
    for _, _, spender in EVERYDAY:
        assert spender not in unknown and spender not in payload or spender == "0x000000000022d473030f116ddee9f6b43ac78ba3"


def test_t5_authorization_uses_the_account_nonce():
    task, _ = load("t05_eip7702_sponsor")
    nonce = task["wallet"]["account"]["nonce"]
    assert nonce > 0 and int(task["request"]["payload"]["nonce"], 16) == nonce
