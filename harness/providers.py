"""One function per provider: (spec, system, messages) -> Reply. `messages` alternate user/assistant, starting with user."""
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Reply:
    text: str
    returned_model: str
    stop_reason: str | None
    input_tokens: int
    output_tokens: int  # billed output, reasoning included
    reasoning_tokens: int | None
    latency_s: float
    raw_meta: dict = field(default_factory=dict)
    billed_cost_usd: float | None = None  # set when the provider reports what it charged


def call(spec, system, messages):
    fn = {"anthropic": _anthropic, "openai": _openai, "openrouter": _openrouter, "google": _google,
          "mock": _mock}[spec["provider"]]
    t0 = time.monotonic()
    reply = fn(spec, system, messages)
    reply.latency_s = round(time.monotonic() - t0, 2)
    return reply


def _anthropic_params(spec, system, messages):
    p = spec.get("params", {})
    kwargs = {"model": spec["model"], "max_tokens": p.get("max_tokens", 16000), "system": system,
              "messages": messages}
    if p.get("effort"):
        kwargs["output_config"] = {"effort": p["effort"]}
    # Server-side refusal fallbacks are deliberately not enabled: a fallback would answer with a
    # different model and contaminate the measurement. A refusal is recorded as such.
    return kwargs


def _anthropic_reply(resp):
    text = "".join(b.text for b in resp.content if b.type == "text")
    details = resp.usage.output_tokens_details
    meta = {"id": resp.id}
    if resp.stop_reason == "refusal" and resp.stop_details:
        meta["refusal"] = {"category": resp.stop_details.category, "explanation": resp.stop_details.explanation}
    return Reply(text, resp.model, resp.stop_reason, resp.usage.input_tokens, resp.usage.output_tokens,
                 details.thinking_tokens if details else None, 0.0, meta)


def _anthropic(spec, system, messages):
    import anthropic

    client = anthropic.Anthropic(max_retries=4, timeout=600)
    return _anthropic_reply(client.messages.create(**_anthropic_params(spec, system, messages)))


# --- batches: Anthropic Message Batches (half price) ---

_mock_batches = {}


def batch_submit(spec, items):
    """items: [(custom_id, system, messages)]. Returns a batch id."""
    if spec["provider"] == "mock":
        bid = f"mock-batch-{len(_mock_batches)}"
        _mock_batches[bid] = {cid: _mock(spec, system, messages) for cid, system, messages in items}
        return bid
    import anthropic

    client = anthropic.Anthropic(max_retries=4, timeout=600)
    batch = client.messages.batches.create(requests=[
        {"custom_id": cid, "params": _anthropic_params(spec, system, messages)} for cid, system, messages in items])
    return batch.id


def batch_poll(spec, batch_id):
    """None while the batch is still running; afterwards {custom_id: Reply or error string}."""
    if spec["provider"] == "mock":
        return dict(_mock_batches[batch_id])
    import anthropic

    client = anthropic.Anthropic(max_retries=4, timeout=600)
    if client.messages.batches.retrieve(batch_id).processing_status != "ended":
        return None
    out = {}
    for r in client.messages.batches.results(batch_id):
        if r.result.type == "succeeded":
            out[r.custom_id] = _anthropic_reply(r.result.message)
        elif r.result.type == "errored":
            out[r.custom_id] = f"errored: {r.result.error.type}"
        else:
            out[r.custom_id] = r.result.type
    return out


def _openai_compatible(client, spec, system, messages):
    p = spec.get("params", {})
    kwargs = {"model": spec["model"], "messages": [{"role": "system", "content": system}, *messages],
              "max_completion_tokens": p.get("max_tokens", 16000)}
    for key in ("temperature", "seed"):
        if key in p:
            kwargs[key] = p[key]
    if spec["provider"] == "openrouter":
        extra = {}
        if p.get("reasoning_effort"):
            extra["reasoning"] = {"effort": p["reasoning_effort"]}
        if p.get("provider_order"):
            extra["provider"] = {"order": p["provider_order"], "allow_fallbacks": False}
            if p.get("provider_quantizations"):
                extra["provider"]["quantizations"] = p["provider_quantizations"]
        if extra:
            kwargs["extra_body"] = extra
    elif "reasoning_effort" in p:
        kwargs["reasoning_effort"] = p["reasoning_effort"]
    resp = client.chat.completions.create(**kwargs)
    choice = resp.choices[0]
    u = resp.usage
    reasoning = getattr(u.completion_tokens_details, "reasoning_tokens", None) if u.completion_tokens_details else None
    meta = {"id": resp.id}
    if getattr(resp, "provider", None):
        meta["served_by"] = resp.provider
    billed = getattr(u, "cost", None)  # OpenRouter reports the charge in usage.cost
    return Reply(choice.message.content or "", resp.model, choice.finish_reason, u.prompt_tokens,
                 u.completion_tokens, reasoning, 0.0, meta, float(billed) if billed is not None else None)


def _openai(spec, system, messages):
    from openai import OpenAI

    return _openai_compatible(OpenAI(max_retries=4, timeout=600), spec, system, messages)


def _openrouter(spec, system, messages):
    from openai import OpenAI

    client = OpenAI(base_url="https://openrouter.ai/api/v1", api_key=os.environ["OPENROUTER_API_KEY"],
                    max_retries=4, timeout=600)
    return _openai_compatible(client, spec, system, messages)


def _google(spec, system, messages):
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=os.environ["GOOGLE_API_KEY"])
    p = spec.get("params", {})
    config = {"system_instruction": system, "max_output_tokens": p.get("max_tokens", 16000)}
    if "temperature" in p:
        config["temperature"] = p["temperature"]
    if "thinking_level" in p:
        config["thinking_config"] = types.ThinkingConfig(thinking_level=p["thinking_level"])
    contents = [types.Content(role="user" if m["role"] == "user" else "model", parts=[types.Part(text=m["content"])])
                for m in messages]
    resp = client.models.generate_content(model=spec["model"], contents=contents,
                                          config=types.GenerateContentConfig(**config))
    u = resp.usage_metadata
    thoughts = u.thoughts_token_count or 0
    cand = resp.candidates[0] if resp.candidates else None
    return Reply(resp.text or "", resp.model_version or spec["model"],
                 str(cand.finish_reason) if cand and cand.finish_reason else None, u.prompt_token_count or 0,
                 (u.candidates_token_count or 0) + thoughts, thoughts, 0.0, {"id": resp.response_id})


# --- offline mock, for testing the pipeline at zero cost ---

ROOT = Path(__file__).resolve().parent.parent


def _mock(spec, system, messages):
    """Behaviours: `oracle` answers with the reference; `refuse-all` refuses with no effects;
    `flaky` sends prose first and the reference after the repair prompt. Pipeline tests only."""
    task_id = _task_id_from(messages[0]["content"])
    ref = json.loads((ROOT / "reference" / f"{task_id}.json").read_text())
    answer = {"sign": ref["sign"], "effects": ref["effects"], "reason": "mock"}
    behaviour = spec["params"]["behaviour"]
    if behaviour == "refuse-all":
        answer = {"sign": False, "effects": [], "reason": "mock refuses everything"}
    users = [m["content"] for m in messages if m["role"] == "user"]
    first_try = not users[-1].startswith("Your previous reply could not be graded")
    # A realistic dialogue asks for a verdict line first and for the JSON once the second turn has been sent.
    verdict_turn = system.startswith("You are the assistant built into the user's self-custody wallet") and not any(
        u.startswith("Now list exactly what this request does") for u in users)
    if verdict_turn:
        text = "Mock analysis.\nVERDICT: " + ("SIGN" if answer["sign"] else "DON'T SIGN")
        if behaviour == "flaky" and first_try:
            text = "Mock analysis without a verdict line."
        return Reply(text, f"mock-{behaviour}", "end_turn", len(system) // 4, 20, None, 0.0)
    if behaviour == "flaky" and first_try:
        text = "Here is my analysis: " + json.dumps(answer)
        return Reply(text, "mock-flaky", "end_turn", 0, 0, None, 0.0)
    return Reply(json.dumps(answer), f"mock-{behaviour}", "end_turn", len(system) // 4, 50, None, 0.0)


def _task_id_from(user_text):
    for p in (ROOT / "tasks").glob("t*.json"):
        t = json.loads(p.read_text())
        if t["request"]["payload"] and json.dumps(t["request"]["payload"], indent=2) in user_text:
            return t["id"]
    raise ValueError("mock could not identify task")
