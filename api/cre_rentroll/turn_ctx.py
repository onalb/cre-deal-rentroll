from __future__ import annotations

import time
from contextvars import ContextVar
from typing import Any

_traces: ContextVar[list[dict[str, Any]] | None] = ContextVar("cre_traces", default=None)
_username: ContextVar[str | None] = ContextVar("cre_username", default=None)
_asked_as_of: ContextVar[str | None] = ContextVar("cre_asked_as_of", default=None)
_run_t0: ContextVar[float | None] = ContextVar("cre_run_t0", default=None)
_retry_n: ContextVar[int] = ContextVar("cre_retry_n", default=0)
_plan_skills: ContextVar[list[str]] = ContextVar("cre_plan_skills", default=[])
_plan_inventories: ContextVar[list[str]] = ContextVar("cre_plan_inventories", default=[])
_llm_kinds: ContextVar[list[str]] = ContextVar("cre_llm_kinds", default=[])
# Mutable box so copy_context() tool threads share plan text updates.
_llm_plan: ContextVar[dict[str, str | None] | None] = ContextVar(
    "cre_llm_plan", default=None
)
_planless: ContextVar[str | None] = ContextVar("cre_planless", default=None)
_llm_calls: ContextVar[list[str]] = ContextVar("cre_llm_calls", default=[])
_llm_usage: ContextVar[list[tuple[int | None, int | None]]] = ContextVar("cre_llm_usage", default=[])
_checklist: ContextVar[list[dict[str, str]]] = ContextVar("cre_checklist", default=[])
_eval_scores: ContextVar[Any] = ContextVar("cre_eval_scores", default=None)
_eval_query: ContextVar[str | None] = ContextVar("cre_eval_query", default=None)
_ack_prefix: ContextVar[str | None] = ContextVar("cre_ack_prefix", default=None)
_chat_session: ContextVar[str | None] = ContextVar("cre_chat_session", default=None)
_react_turn: ContextVar[int] = ContextVar("cre_react_turn", default=0)
_run_id: ContextVar[str] = ContextVar("cre_run_id", default="")

# Strands agent() and the OpenAI fallback both stop after this many model turns.
REACT_TURN_LIMIT = 12


def reset_turn(
    username: str,
    *,
    keep_run: bool = False,
) -> list[dict[str, Any]]:
    traces: list[dict[str, Any]] = []
    _traces.set(traces)
    _username.set(username)
    _asked_as_of.set(None)
    _llm_kinds.set([])
    _llm_plan.set({"value": None})
    _checklist.set([])
    _planless.set(None)
    _eval_scores.set({"value": None})
    _eval_query.set(None)
    _ack_prefix.set(None)
    _react_turn.set(0)
    if not keep_run:
        _run_id.set("")
        _run_t0.set(time.time())
        _retry_n.set(0)
        _plan_skills.set([])
        _plan_inventories.set([])
        _llm_calls.set([])
        _llm_usage.set([])
    return traces


def bump_retry() -> None:
    _retry_n.set(int(_retry_n.get() or 0) + 1)


def retry_count() -> int:
    return int(_retry_n.get() or 0)


def run_started() -> float | None:
    return _run_t0.get()


def set_plan(inventories: list[str], skills: list[str]) -> None:
    _plan_inventories.set(list(inventories))
    _plan_skills.set(list(skills))


def plan_skills() -> list[str]:
    return list(_plan_skills.get() or [])


def plan_inventories() -> list[str]:
    return list(_plan_inventories.get() or [])


def parse_openai_usage(resp: Any) -> tuple[int | None, int | None]:
    """Read prompt/input and completion/output tokens from a Chat Completions result."""
    usage = getattr(resp, "usage", None)
    if usage is None and isinstance(resp, dict):
        usage = resp.get("usage")
    if usage is None:
        return None, None

    def _as_int(value: Any) -> int | None:
        if value is None:
            return None
        try:
            n = int(value)
        except (TypeError, ValueError):
            return None
        return n if n >= 0 else None

    if isinstance(usage, dict):
        prompt = usage.get("prompt_tokens", usage.get("input_tokens"))
        completion = usage.get("completion_tokens", usage.get("output_tokens"))
    else:
        prompt = getattr(usage, "prompt_tokens", None)
        if prompt is None:
            prompt = getattr(usage, "input_tokens", None)
        completion = getattr(usage, "completion_tokens", None)
        if completion is None:
            completion = getattr(usage, "output_tokens", None)
    return _as_int(prompt), _as_int(completion)


def add_llm(
    kind: str,
    *,
    prompt_tokens: int | None = None,
    completion_tokens: int | None = None,
) -> None:
    """Record one real model API round (scope / agent ReAct / judge)."""
    # Append in place so ThreadPoolExecutor copy_context() still sees counts.
    bucket = _llm_calls.get()
    if bucket is None:
        bucket = []
        _llm_calls.set(bucket)
    bucket.append(kind)
    usage = _llm_usage.get()
    if usage is None:
        usage = []
        _llm_usage.set(usage)
    usage.append((prompt_tokens, completion_tokens))


def add_llm_from_response(kind: str, resp: Any) -> None:
    pin, pout = parse_openai_usage(resp)
    add_llm(kind, prompt_tokens=pin, completion_tokens=pout)


def add_llm_if_unchanged(kind: str, before: int) -> None:
    """Mocks skip inner completions.create — still count this kind.

    ``before`` is the count of this kind (not the total LLM count), so a
    judge round inside agent() does not suppress the agent round.
    """
    if llm_call_kinds().count(kind) == before:
        add_llm(kind)


def set_run_id(value: str) -> None:
    """Id for this question. Each think-act cycle log for the question carries it."""
    _run_id.set((value or "").strip())


def current_run_id() -> str:
    return _run_id.get() or ""


def note_react_turn(n: int) -> None:
    """Last numbered ReAct model turn this user message (not the judge call)."""
    _react_turn.set(int(n))


def react_turn() -> int:
    return int(_react_turn.get() or 0)


def llm_call_count() -> int:
    return len(_llm_calls.get() or [])


def llm_call_kinds() -> list[str]:
    return list(_llm_calls.get() or [])


def llm_usage() -> list[tuple[int | None, int | None]]:
    return list(_llm_usage.get() or [])


def llm_token_summary() -> tuple[str, int | None, int | None]:
    """Operator bit plus totals. Unknown when any counted call lacks usage."""
    kinds = llm_call_kinds()
    usages = llm_usage()
    if not kinds:
        return "in 0 tok · out 0 tok", 0, 0
    if len(usages) != len(kinds):
        return "in/out unknown", None, None
    pins: list[int] = []
    pouts: list[int] = []
    for pin, pout in usages:
        if pin is None or pout is None:
            return "in/out unknown", None, None
        pins.append(pin)
        pouts.append(pout)
    total_in = sum(pins)
    total_out = sum(pouts)
    return f"in {total_in} tok · out {total_out} tok", total_in, total_out


def note_llm_kind(kind: str) -> None:
    bucket = list(_llm_kinds.get() or [])
    bucket.append(kind)
    _llm_kinds.set(bucket)


def llm_kinds() -> list[str]:
    return list(_llm_kinds.get() or [])


def llm_kind_ran(kind: str) -> bool:
    return kind in (_llm_kinds.get() or [])


def set_llm_plan(text: str) -> None:
    box = _llm_plan.get()
    if isinstance(box, dict):
        box["value"] = text
        return
    _llm_plan.set({"value": text})


def llm_plan() -> str | None:
    box = _llm_plan.get()
    if isinstance(box, dict):
        return box.get("value")
    return box if isinstance(box, str) else None


def set_planless(tool: str | None) -> None:
    """Lock this turn to one work tool until update_plan seeds a checklist."""
    _planless.set(str(tool) if tool else None)


def planless() -> str | None:
    return _planless.get()


def reject_extra_work_tool(name: str) -> str | None:
    """No checklist yet: the first work tool is the model's choice.

    A different work tool before update_plan seeds a checklist is rejected.
    """
    if checklist():
        return None
    routed = planless()
    if not routed:
        set_planless(name)
        return None
    if name == routed:
        return None
    return (
        f"This turn started with {routed} and no checklist. "
        f"{name} is extra work: call update_plan with the NEW "
        "numbered remaining list first, then this tool."
    )


def checklist() -> list[dict[str, str]]:
    return list(_checklist.get() or [])


def set_checklist(items: list[dict[str, str]]) -> None:
    """Replace checklist rows in place.

    Tool calls run inside copy_context(); ContextVar.set() there would not
    propagate. Mutate the list object installed in reset_turn so every
    snapshot sees the same checklist.
    """
    rows = [
        {
            "text": str(i.get("text") or ""),
            "status": str(i.get("status") or "pending"),
        }
        for i in items
    ]
    current = _checklist.get()
    if current is None:
        _checklist.set(rows)
        return
    current.clear()
    current.extend(rows)


def set_eval_query(query: str | None) -> None:
    _eval_query.set(query)


def eval_query() -> str | None:
    return _eval_query.get()


def set_eval_scores(scores: Any) -> None:
    box = _eval_scores.get()
    if isinstance(box, dict) and "value" in box:
        box["value"] = scores
        return
    _eval_scores.set({"value": scores})


def eval_scores() -> Any:
    box = _eval_scores.get()
    if isinstance(box, dict) and "value" in box:
        return box["value"]
    return box


def set_asked_as_of(value: str | None) -> None:
    _asked_as_of.set(value)


def asked_as_of() -> str | None:
    return _asked_as_of.get()


def set_ack_prefix(value: str | None) -> None:
    """Ingest ack to merge into this turn's single assistant message.

    Set when a rent-roll file and a question arrive in the same request so
    history keeps ONE user turn and ONE assistant turn (ack + answer).
    """
    _ack_prefix.set(str(value).strip() if value else None)


def ack_prefix() -> str | None:
    return _ack_prefix.get()


def set_chat_session(value: str | None) -> None:
    """Page session that holds this visit's transcript. A refresh sends a new id."""
    _chat_session.set(str(value).strip() if value else None)


def chat_session() -> str:
    return _chat_session.get() or ""


def traces() -> list[dict[str, Any]]:
    return _traces.get() or []


def last_tool_name() -> str | None:
    bucket = _traces.get() or []
    if not bucket:
        return None
    name = str(bucket[-1].get("name") or "").strip()
    return name or None


def username() -> str | None:
    return _username.get()


def record(name: str, args: dict[str, Any], result: Any) -> None:
    bucket = _traces.get()
    if bucket is None:
        return
    followup = any(str(row.get("name") or "") == name for row in bucket)
    row: dict[str, Any] = {"name": name, "args": args, "result": result}
    rejected = isinstance(result, dict) and bool(result.get("rejected"))
    # A planless finish must not demand update_plan_status after a later seed.
    if checklist() and not rejected:
        row["under_checklist"] = True
    bucket.append(row)
    from cre_rentroll.reflect import on_tool_error
    from cre_rentroll.run_events import emit, tool_message

    from_model = name in {
        "create_plan",
        "update_plan",
        "update_plan_status",
        "reflection",
        "score_gcr",
    }
    line = tool_message(name, args, result, followup=followup)
    emit("tool", line, tool=name, llm=from_model, followup=followup or None)
    if name in {"create_plan", "update_plan", "update_plan_status"}:
        note_llm_kind(name)
        changed = True
        log = ""
        if isinstance(result, dict):
            changed = result.get("changed", True)
            log = str(result.get("log") or "")
        if changed or log:
            emit("plan", log or line, tool=name, llm=True)
    elif name == "reflection":
        note_llm_kind("reflection")
        emit("reflect", line, tool=name, llm=True)
        need = bool((args or {}).get("need_replan"))
        if isinstance(result, dict):
            need = need or bool(result.get("need_replan"))
        if need:
            emit(
                "replan",
                "need_replan — call update_plan with NEW remaining work; "
                "completed rows stay (agent, not inventory)",
            )
    if isinstance(result, dict) and result.get("ok") is False and not result.get("rejected"):
        note = on_tool_error(name, str(result.get("error") or "failed"))
        emit("error", note)
        if name in ("web_search", "osm_geocode") or "replan" in note.lower():
            emit("replan", note)
