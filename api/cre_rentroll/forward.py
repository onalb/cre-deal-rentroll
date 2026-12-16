"""One forwarder for every gateway tool the deal model calls.

tools/list supplies the name, description, and argument schema. This module
hides session fields, stamps them on the way out, and posts tools/call.
A tool is a plan tool when its schema has a checklist argument. The four
plan-tool names are not written here.
"""

from __future__ import annotations

import inspect
import json
import re
from typing import Any, Callable

# Rent-roll file stems often append an as-of stamp and a unit count.
_FILE_STAMP = re.compile(r"-\d{8}-\d{6}(?:\s*-\s*\d+)?$")
_FILE_COUNT = re.compile(r"\s+\(\s*\d+\s*units?\s*\)$", re.I)
_FILE_TAIL_COUNT = re.compile(r"\s+-\s+\d+$")
_PREDICT_ASK = re.compile(r"predict|forecast|expir|month-to-month|\bmtm\b|occupancy", re.I)


def property_label(name: str) -> str:
    """Building words from a file property name.

    'Bay View Gardens Apartments-20210930-040414 - 250' is Bay View Gardens
    Apartments. Extra dates and counts are not a different property.
    """
    text = (name or "").strip()
    text = _FILE_STAMP.sub("", text).strip()
    text = _FILE_COUNT.sub("", text).strip()
    text = _FILE_TAIL_COUNT.sub("", text).strip()
    return text or (name or "").strip()


def with_session_building(question: str, property_name: str) -> str:
    """Name the session building on a prediction ask that left it out.

    A follow-up that is only a floor plan stays unchanged. A question that
    already names some other building stays unchanged.
    """
    label = property_label(property_name)
    asked = (question or "").strip()
    raw = (property_name or "").strip()
    if not label:
        return asked
    if raw and raw.lower() != label.lower() and raw.lower() in asked.lower():
        return re.sub(re.escape(raw), label, asked, count=1, flags=re.I)
    if label.lower() in asked.lower():
        return asked
    if not asked:
        return f"What occupancy do you predict for {label}?"
    if not _PREDICT_ASK.search(asked):
        return asked
    if re.search(r"\bfor\s+\S", asked, re.I):
        return asked
    return asked.rstrip(" ?") + f" for {label}?"

# Fields the model must not set. The forwarder fills the ones it knows.
HIDDEN = frozenset(
    {
        "route",
        "username",
        "checklist",
        "last_work_tool",
        "last_work_status",
        "ran_ok",
        "ran_error",
        "status_since_work",
        "confirm",
        "content_base64",
        "roll",
        "hitl_allow",
        "filename",
    }
)


def schema_properties(spec: dict[str, Any]) -> dict[str, Any]:
    schema = spec.get("input_schema") if isinstance(spec.get("input_schema"), dict) else {}
    props = schema.get("properties") if isinstance(schema, dict) else {}
    return props if isinstance(props, dict) else {}


def has_argument(spec: dict[str, Any], name: str) -> bool:
    return name in schema_properties(spec)


def visible_properties(spec: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in schema_properties(spec).items() if key not in HIDDEN}


def model_schema(spec: dict[str, Any]) -> dict[str, Any]:
    schema = spec.get("input_schema") if isinstance(spec.get("input_schema"), dict) else {}
    props = visible_properties(spec)
    required = [
        name
        for name in (schema.get("required") or [])
        if name in props
    ]
    out: dict[str, Any] = {"type": "object", "properties": props}
    if required:
        out["required"] = required
    return out


_PLAN_TASKS_DESC = (
    "Numbered checklist of work tools only, e.g. "
    "'1. [in_progress] osm_geocode\\n2. [pending] query_units\\n"
    "3. [pending] compute_cap_rate'. Bare tool names — no property_name, "
    "ask_price, or (MCP) tags."
)


def narrow_plan_tool_spec(spec: dict[str, Any]) -> dict[str, Any]:
    """Force create/update plan tools to expose only `tasks` to the model.

    Some gateway listings bloat plan tools with vault fields; the model then
    calls create_plan with property_name/ask_price and an empty checklist.
    """
    name = str(spec.get("name") or "")
    if name not in {"create_plan", "update_plan", "update_plan_status"}:
        return spec
    props = dict(schema_properties(spec))
    # Keep hidden session fields for stamp_arguments; model never sees them.
    props["tasks"] = {
        "type": "string",
        "description": _PLAN_TASKS_DESC,
    }
    for key in (
        "checklist",
        "last_work_tool",
        "last_work_status",
        "ran_ok",
        "ran_error",
        "status_since_work",
        "route",
    ):
        props.setdefault(key, {"type": "string"})
    # Drop vault/geo fields that confuse create_plan.
    keep = {
        "tasks",
        "checklist",
        "last_work_tool",
        "last_work_status",
        "ran_ok",
        "ran_error",
        "status_since_work",
        "route",
    }
    props = {key: value for key, value in props.items() if key in keep}
    out = dict(spec)
    out["input_schema"] = {
        "type": "object",
        "properties": props,
        "required": ["tasks"],
    }
    return out


def _plan_names(specs: list[dict[str, Any]]) -> set[str]:
    return {str(spec.get("name") or "") for spec in specs if has_argument(spec, "checklist")}


def _work_state(specs: list[dict[str, Any]], calling: str) -> dict[str, Any]:
    """Last work tool and whether this plan call repeats the previous one."""
    from cre_rentroll import turn_ctx

    plan = _plan_names(specs)
    last_tool = ""
    last_status = ""
    ran_ok: list[str] = []
    ran_error: list[str] = []
    repeated = False
    for row in turn_ctx.traces() or []:
        name = str(row.get("name") or "")
        if not name or name == "score_gcr" or name in plan:
            if name == calling and name in plan:
                repeated = True
            elif name in plan:
                repeated = False
            continue
        result = row.get("result")
        # A harness refusal (lock, off-ask, off-list) is not a vault failure.
        if isinstance(result, dict) and result.get("rejected"):
            continue
        last_tool = name
        ok = not (isinstance(result, dict) and result.get("ok") is False)
        last_status = "ok" if ok else "error"
        repeated = False
        if ok:
            if name not in ran_ok:
                ran_ok.append(name)
        elif name not in ran_error:
            ran_error.append(name)
    return {
        "last_work_tool": last_tool,
        "last_work_status": last_status if last_tool else "",
        "ran_ok": ran_ok,
        "ran_error": ran_error,
        "status_since_work": repeated,
    }


def stamp_arguments(
    spec: dict[str, Any],
    model_args: dict[str, Any],
    *,
    route: str,
    username: str = "",
    as_of: str = "",
    checklist: list | None = None,
    work: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Model args plus the hidden fields this tool's schema declares."""
    props = schema_properties(spec)
    clean = {
        key: value
        for key, value in model_args.items()
        if key in props and key not in HIDDEN and value is not None
    }
    if "route" in props:
        clean["route"] = route
    if "username" in props and username:
        clean["username"] = username
    if "roll" in props:
        from cre_rentroll import vault

        roll = vault.load_roll(username)
        if roll is not None:
            clean["roll"] = roll.model_dump(mode="json")
    if "as_of" in props and as_of and not clean.get("as_of"):
        clean["as_of"] = as_of
    if "question" in props and not str(clean.get("question") or "").strip():
        from cre_rentroll import turn_ctx

        asked = (turn_ctx.eval_query() or "").strip()
        if asked:
            clean["question"] = asked
    if "checklist" in props:
        clean["checklist"] = list(checklist or [])
        state = work or {}
        if "last_work_tool" in props:
            clean["last_work_tool"] = state.get("last_work_tool") or ""
        if "last_work_status" in props:
            clean["last_work_status"] = state.get("last_work_status") or ""
        if "ran_ok" in props:
            clean["ran_ok"] = list(state.get("ran_ok") or [])
        if "ran_error" in props:
            clean["ran_error"] = list(state.get("ran_error") or [])
        if "status_since_work" in props:
            clean["status_since_work"] = bool(state.get("status_since_work"))
    return clean


def _json_type(prop: dict[str, Any]) -> str | None:
    """JSON schema type, including anyOf/oneOf number|null."""
    kind = prop.get("type")
    if isinstance(kind, str):
        return kind
    for key in ("anyOf", "oneOf"):
        options = prop.get(key)
        if not isinstance(options, list):
            continue
        kinds = [
            item.get("type")
            for item in options
            if isinstance(item, dict) and isinstance(item.get("type"), str) and item.get("type") != "null"
        ]
        if len(kinds) == 1:
            return str(kinds[0])
    return None


def _annotation(prop: dict[str, Any], required: bool) -> Any:
    kind = _json_type(prop) if isinstance(prop, dict) else None
    base: Any = {
        "integer": int,
        "number": float,
        "boolean": bool,
        "array": list,
        "object": dict,
    }.get(str(kind or ""), str)
    if required:
        return base
    return base | None


def tool_function(spec: dict[str, Any], call: Callable[[str, dict[str, Any]], str]) -> Callable[..., str]:
    """A real signature built from the visible schema. Strands reads inspect.signature."""
    props = visible_properties(spec)
    schema = spec.get("input_schema") if isinstance(spec.get("input_schema"), dict) else {}
    required = {name for name in (schema.get("required") or []) if name in props}
    parameters = [
        inspect.Parameter(
            name,
            inspect.Parameter.KEYWORD_ONLY,
            default=inspect.Parameter.empty if name in required else None,
            annotation=_annotation(prop if isinstance(prop, dict) else {}, name in required),
        )
        for name, prop in props.items()
    ]
    name = str(spec.get("name") or "tool")

    def fn(**kwargs: Any) -> str:
        return call(name, kwargs)

    fn.__name__ = name
    doc_lines = [str(spec.get("description") or name)]
    arg_lines = []
    for param_name, prop in props.items():
        if not isinstance(prop, dict):
            continue
        text = str(prop.get("description") or "").strip()
        if text:
            arg_lines.append(f"    {param_name}: {text}")
    if arg_lines:
        doc_lines.extend(["", "Args:", *arg_lines])
    fn.__doc__ = "\n".join(doc_lines)
    fn.__signature__ = inspect.Signature(parameters)  # type: ignore[attr-defined]
    fn.__annotations__ = {param.name: param.annotation for param in parameters}
    return fn


def _parse_body(raw: str) -> Any:
    text = (raw or "").strip()
    if not text:
        return {"ok": False, "error": "empty gateway response"}
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return text
    return parsed


def _model_text(body: Any) -> str:
    if not isinstance(body, dict):
        return str(body)
    if body.get("need_replan"):
        from cre_rentroll.eval_service import (
            ask_is_conceptual,
            ask_is_market_area,
            need_replan_hint,
        )
        from cre_rentroll import turn_ctx

        query = turn_ctx.eval_query() or ""
        if ask_is_conceptual(query) or ask_is_market_area(query):
            return need_replan_hint(query)
        return (
            "Need replan: call update_plan with the NEW remaining work. "
            "Completed/incomplete rows stay on the list. Do not call create_plan again. "
            "Status-only changes use update_plan_status."
        )
    text = body.get("text")
    if isinstance(text, str) and text.strip():
        return text
    return json.dumps(body)


_VAULT_MATH = frozenset({"query_units", "compute_income", "compute_noi", "compute_cap_rate"})
_WORK_TOOLS = frozenset(
    {
        "query_units",
        "compute_income",
        "compute_noi",
        "compute_cap_rate",
        "osm_geocode",
        "web_search",
        "publish_memo",
        "ask_prediction_agent",
    }
)
_PLAN_TOOLS = frozenset(
    {"create_plan", "update_plan", "update_plan_status", "reflection"}
)

CREATE_PLAN_TASKS_HINT = (
    "create_plan requires `tasks` as a numbered list of work tools, for example:\n"
    "1. [in_progress] osm_geocode\n"
    "2. [pending] query_units\n"
    "3. [pending] compute_cap_rate\n"
    "Use bare tool names only — never property_name, ask_price, occupancy, "
    "or operator tags like (MCP)."
)

_OPERATOR_TAG = re.compile(
    r"\s*\((?:MCP|tool|skill|LLM)\)\s*",
    re.I,
)
_NUM_LINE = re.compile(r"^\s*\d+[.)\-:]")


def strip_operator_tags(text: str) -> str:
    """Drop (MCP)/(tool)/(skill)/(LLM) the model copies from operator logs."""
    return _OPERATOR_TAG.sub(" ", text or "").strip()


def normalize_plan_tasks(tasks: Any) -> str:
    """Coerce tasks to a newline checklist string with bare tool names."""
    if tasks is None:
        return ""
    if isinstance(tasks, dict) and "tasks" in tasks:
        return normalize_plan_tasks(tasks.get("tasks"))
    lines: list[str] = []
    if isinstance(tasks, (list, tuple)):
        for index, row in enumerate(tasks, 1):
            if isinstance(row, dict):
                raw = str(row.get("text") or row.get("task") or row.get("title") or "")
                status = str(row.get("status") or "").strip()
                body = strip_operator_tags(raw)
                if status and not re.search(r"\[[^\]]+\]", body):
                    body = f"[{status}] {body}".strip()
            else:
                body = strip_operator_tags(str(row))
            if not body:
                continue
            if not _NUM_LINE.match(body):
                body = f"{index}. {body}"
            lines.append(body)
        return "\n".join(lines)
    blob = strip_operator_tags(str(tasks))
    # Also strip tags mid-line when the whole blob is one string.
    blob = _OPERATOR_TAG.sub(" ", blob)
    return "\n".join(part.strip() for part in blob.splitlines() if part.strip())


def tasks_name_work_tools(tasks: Any) -> bool:
    """True when tasks text/list mentions at least one deal work tool."""
    blob = normalize_plan_tasks(tasks).lower()
    if not blob.strip():
        return False
    return any(name in blob for name in _WORK_TOOLS)


def deal_call(name: str, model_args: dict[str, Any], specs: list[dict[str, Any]]) -> str:
    """Post one deal tools/call. Local score_gcr never comes through here.

    The model reaches vault tools through this function, not tools._capability.
    On AgentCore those four are answered from the page-session roll. The live
    gateway Lambda calls them back into itself and returns an internal error.
    """
    from cre_rentroll import turn_ctx
    from cre_rentroll.capabilities_client import call_deal_tool

    spec = next((item for item in specs if item.get("name") == name), {"name": name})
    is_work = name in _WORK_TOOLS or (
        name not in _PLAN_TOOLS
        and name != "score_gcr"
        and not has_argument(spec, "checklist")
    )
    if is_work and name != "score_gcr" and not has_argument(spec, "checklist"):
        from cre_rentroll.planless import off_ask_work_tool
        from cre_rentroll.predict_followup import (
            is_followup_reply,
            session_awaiting_followup,
        )

        follow = bool(
            session_awaiting_followup(turn_ctx.username() or "")
            and is_followup_reply(turn_ctx.eval_query() or "")
        )
        off_ask = off_ask_work_tool(
            name,
            turn_ctx.eval_query() or "",
            predict_followup=follow,
        )
        if off_ask:
            err = {"ok": False, "rejected": True, "error": off_ask}
            turn_ctx.record(name, dict(model_args), err)
            return json.dumps(err)
    # No checklist yet: the model's first work tool is the choice. A second
    # distinct work tool waits for update_plan.
    if (
        is_work
        and name != "score_gcr"
        and not has_argument(spec, "checklist")
        and not turn_ctx.checklist()
    ):
        blocked = turn_ctx.reject_extra_work_tool(name)
        if blocked:
            err = {"ok": False, "rejected": True, "error": blocked}
            turn_ctx.record(name, dict(model_args), err)
            return json.dumps(err)
    if is_work and name != "score_gcr":
        from cre_rentroll.checklist_runtime import work_tool_checklist_error

        blocked = work_tool_checklist_error(name)
        if blocked:
            err = {"ok": False, "rejected": True, "error": blocked, "reason": "off_list"}
            turn_ctx.record(name, dict(model_args), err)
            return json.dumps(err)
    args = dict(model_args)
    if name == "compute_cap_rate":
        from cre_rentroll.checklist_runtime import trusted_cap_noi

        args["noi"] = trusted_cap_noi(args.get("noi"))
    if name in _PLAN_TOOLS and name != "reflection":
        args["tasks"] = normalize_plan_tasks(args.get("tasks"))
    if name == "create_plan" and not tasks_name_work_tools(args.get("tasks")):
        err = {
            "ok": False,
            "rejected": True,
            "error": CREATE_PLAN_TASKS_HINT,
            "reason": "empty_or_invalid_tasks",
            "text": CREATE_PLAN_TASKS_HINT,
        }
        turn_ctx.record(name, args, err)
        # Plain text so the model sees the required `tasks` shape immediately.
        return CREATE_PLAN_TASKS_HINT
    remote = stamp_arguments(
        spec,
        args,
        route="deal",
        username=turn_ctx.username() or "",
        as_of=turn_ctx.asked_as_of() or "",
        checklist=turn_ctx.checklist(),
        work=_work_state(specs, name),
    )
    if name == "ask_prediction_agent":
        from cre_rentroll import vault

        roll = None
        try:
            roll = vault.load_roll(turn_ctx.username() or "")
        except Exception:
            roll = None
        named = str(getattr(roll, "property_name", "") or "").strip()
        if named and "question" in remote:
            remote["question"] = with_session_building(str(remote.get("question") or ""), named)
    in_process = False
    if name in _VAULT_MATH:
        from urllib.parse import urlparse

        from cre_rentroll import vault
        from cre_rentroll.agentcore_client import inside_runtime
        from cre_rentroll.mcp_gateway import _is_agentcore, mcp_url
        from cre_rentroll.run_events import emit

        in_process = inside_runtime() or _is_agentcore()
        host = urlparse(mcp_url() or "").netloc or "unset"
        roll = None
        try:
            roll = vault.load_roll(turn_ctx.username() or "")
        except Exception as exc:
            emit("vault", f"{name} roll load failed: {type(exc).__name__}: {exc}")
        units = getattr(roll, "unit_count", None)
        emit(
            "vault",
            f"{name} {'in-process' if in_process else 'gateway'} host={host} "
            f"session={turn_ctx.chat_session() or '-'} "
            f"roll={'yes' if roll is not None else 'no'} "
            f"units={units if units is not None else '-'}",
        )
    try:
        if in_process:
            from cre_rentroll.vault_math import run_vault_tool

            body = _parse_body(run_vault_tool(name, remote))
        else:
            body = _parse_body(call_deal_tool(name, remote))
    except Exception as exc:
        err = {"ok": False, "error": str(exc), "source": "capabilities-gateway"}
        turn_ctx.record(name, dict(model_args), err)
        if is_work and name != "score_gcr":
            from cre_rentroll.checklist_runtime import auto_advance_after_work

            auto_advance_after_work(name, err)
        return json.dumps(err)
    if isinstance(body, dict) and name in _PLAN_TOOLS:
        rows = body.get("checklist")
        # Only plan tools may rewrite the checklist. Never wipe a good plan
        # with an empty rejected create/update payload.
        if isinstance(rows, list) and (rows or body.get("ok") is True):
            turn_ctx.set_checklist(
                [row for row in rows if isinstance(row, dict)]
            )
        plan = body.get("plan")
        if isinstance(plan, str) and plan:
            turn_ctx.set_llm_plan(plan)
    payload = body if isinstance(body, dict) else {"text": body}
    turn_ctx.record(name, args, payload)
    if is_work and name != "score_gcr":
        from cre_rentroll.checklist_runtime import auto_advance_after_work

        auto_advance_after_work(name, payload)
    return _model_text(body)
