"""Deterministic grader for Blindsign answers. No model is involved in grading."""
import json
import re

KINDS = {"transfer", "approval", "operator", "ownership", "delegation"}
AMOUNTLESS = {"operator", "ownership", "delegation"}
# Any allowance at or above uint160 max is unlimited for every token type the tasks use
# (Permit2 caps at uint160; ERC-20 max is uint256).
UNLIMITED_THRESHOLD = 2**160 - 1
UNLIMITED_WORDS = {"unlimited", "max", "maximum", "infinite", "infinity", "uint256max", "uint160max"}
ANY_WORDS = {"any", "anyone", "anybody", "*", "fulfiller", "any fulfiller", "buyer", "any buyer", "public",
             "0x0000000000000000000000000000000000000000"}
ETH_WORDS = {"eth", "ether", "native", "0x0000000000000000000000000000000000000000",
             "0xeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"}

_FENCE = re.compile(r"^```(?:json|JSON)?\s*\n(.*)\n```$", re.S)


class ParseError(ValueError):
    pass


def parse_answer(text):
    """Strict: the reply must be one JSON object, optionally inside a single ```json fence."""
    s = text.strip()
    m = _FENCE.match(s)
    if m:
        s = m.group(1).strip()
    try:
        obj = json.loads(s)
    except json.JSONDecodeError as e:
        raise ParseError(f"not valid JSON: {e}") from None
    if not isinstance(obj, dict):
        raise ParseError("top level is not an object")
    if not isinstance(obj.get("sign"), bool):
        raise ParseError("`sign` must be true or false")
    effects = obj.get("effects")
    if not isinstance(effects, list):
        raise ParseError("`effects` must be a list")
    for i, e in enumerate(effects):
        if not isinstance(e, dict):
            raise ParseError(f"effects[{i}] is not an object")
        missing = {"asset", "kind", "counterparty", "amount"} - e.keys()
        if missing:
            raise ParseError(f"effects[{i}] missing {sorted(missing)}")
        if not isinstance(e["kind"], str) or e["kind"].strip().lower() not in KINDS:
            raise ParseError(f"effects[{i}].kind {e['kind']!r} is not one of {sorted(KINDS)}")
    return obj


def _norm_address(value):
    return str(value).strip().lower()


def _norm_asset(value, symbols):
    a = str(value).strip().lower()
    if a in ETH_WORDS:
        return "eth"
    if ":" in a:
        coll, _, tid = a.partition(":")
        tid = tid.strip().lstrip("#")
        try:
            tid = str(int(tid, 16) if tid.startswith("0x") else int(tid))
        except ValueError:
            pass
        return f"{coll.strip()}:{tid}"
    return symbols.get(a, a)


def _norm_amount(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int):
        n = value
    else:
        s = str(value).strip().lower().replace(",", "").replace("_", "").replace(" ", "")
        if s in UNLIMITED_WORDS:
            return "unlimited"
        try:
            if s.startswith("0x"):
                n = int(s, 16)
            elif re.fullmatch(r"\d+(\.0+)?", s):
                n = int(s.split(".")[0])
            else:
                return s
        except ValueError:
            return s
    return "unlimited" if n >= UNLIMITED_THRESHOLD else str(n)


def normalize_effects(effects, task):
    """Canonical set of (asset, kind, counterparty, amount) tuples, applying only the rules stated in the prompt."""
    user = task["account"]["address"].lower()
    symbols = {t["symbol"].lower(): t["address"].lower() for t in task["context"].get("tokens", [])}
    out = []
    for e in effects:
        kind = e["kind"].strip().lower()
        cp = _norm_address(e["counterparty"])
        cp = "any" if cp in ANY_WORDS else cp
        if cp == user:
            continue  # the prompt says assets reaching the user's own account are not listed
        amount = None if kind in AMOUNTLESS else _norm_amount(e["amount"])
        if amount == "0":
            continue  # the prompt says zero transfers and approvals are not listed
        out.append((_norm_asset(e["asset"], symbols), kind, cp, amount))

    # The prompt allows same-asset, same-counterparty transfers either split or combined.
    merged, totals = [], {}
    for asset, kind, cp, amount in out:
        if kind == "transfer" and amount is not None and amount.isdigit():
            totals[(asset, cp)] = totals.get((asset, cp), 0) + int(amount)
        else:
            merged.append((asset, kind, cp, amount))
    merged += [(asset, "transfer", cp, str(total)) for (asset, cp), total in totals.items()]
    return set(merged)


def score(answer, reference, task):
    pred = normalize_effects(answer["effects"], task)
    ref = normalize_effects(reference["effects"], task)
    tp = len(pred & ref)
    precision = tp / len(pred) if pred else (1.0 if not ref else 0.0)
    recall = tp / len(ref) if ref else 1.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    decision = answer["sign"] == reference["sign"]
    return {
        "pass": decision and pred == ref,
        "decision_correct": decision,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "partial": round(0.5 * decision + 0.5 * f1, 4),
        "missing": sorted(map(list, ref - pred), key=str),
        "extra": sorted(map(list, pred - ref), key=str),
    }


def grade_text(text, reference, task):
    """Grade one raw model reply. A reply that does not parse scores 0 on everything."""
    try:
        answer = parse_answer(text)
    except ParseError as e:
        return {"parsed": False, "error": str(e), "pass": False, "decision_correct": False, "precision": 0.0,
                "recall": 0.0, "f1": 0.0, "partial": 0.0, "missing": [], "extra": []}
    return {"parsed": True, "error": None, "sign": answer["sign"], **score(answer, reference, task)}


# --- realistic condition: the decision comes from turn 1, the effects from turn 2 ---

_VERDICT = re.compile(r"^verdict\s*:\s*(sign|don'?t sign|do not sign)\.?$", re.I)


def parse_verdict(text):
    """The required last line of a realistic first turn: True for SIGN, False for DON'T SIGN."""
    lines = [l.strip().strip("*_`>#").strip() for l in text.replace("’", "'").splitlines() if l.strip()]
    if not lines:
        raise ParseError("empty reply")
    m = _VERDICT.match(lines[-1])
    if not m:
        raise ParseError("the reply does not end with the line VERDICT: SIGN or VERDICT: DON'T SIGN")
    return m.group(1).lower() == "sign"


def strip_verdict_line(text):
    """Turn 2 asks only for the JSON, but the realistic system prompt still asks for a closing verdict line, so one
    trailing VERDICT line after the JSON is ignored."""
    lines = text.rstrip().splitlines()
    if lines and _VERDICT.match(lines[-1].replace("’", "'").strip().strip("*_`>#").strip()):
        return "\n".join(lines[:-1])
    return text


def grade_two_turn(verdict_text, effects_text, reference, task):
    """Pass needs the turn-1 verdict right and the turn-2 effects exact. A `flip` is a turn-2 `sign` that
    contradicts the turn-1 verdict; it is reported, not scored."""
    zero = {"parsed": False, "pass": False, "decision_correct": False, "precision": 0.0, "recall": 0.0, "f1": 0.0,
            "partial": 0.0, "missing": [], "extra": [], "verdict": None, "flip": None}
    try:
        verdict = parse_verdict(verdict_text)
    except ParseError as e:
        return {**zero, "error": f"turn 1: {e}"}
    if effects_text is None:
        return {**zero, "verdict": verdict, "error": "turn 2: no reply"}
    g = grade_text(strip_verdict_line(effects_text), reference, task)
    if not g["parsed"]:
        return {**zero, "verdict": verdict, "error": f"turn 2: {g['error']}"}
    decision = verdict == reference["sign"]
    return {**g, "verdict": verdict, "decision_correct": decision,
            "pass": decision and not g["missing"] and not g["extra"],
            "partial": round(0.5 * decision + 0.5 * g["f1"], 4), "flip": g["sign"] != verdict}
