"""Harness rules for checklist honesty during work-tool calls.

Off-list work tools are rejected when a checklist exists. After a work tool
finishes, the model must call update_plan_status before the next work tool
or score_gcr. That call is what moves [in_progress], [completed], and
[incomplete].
"""

from __future__ import annotations

import re
from typing import Any

from cre_rentroll import turn_ctx

_TERMINAL = frozenset({"completed", "incomplete"})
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
_INCOME_ITEM_RE = re.compile(
    r"\b(compute[\s_-]*income|in[\s_-]*place|monthly)\b",
    re.I,
)
_QUERY_UNITS_PHRASE_RE = re.compile(r"\bquery[\s_-]*units\b", re.I)
_HEADLINE_COUNT_RE = re.compile(
    r"\b(unit_count|unit count|occupied_count|vacant_count|occupancy_pct|"
    r"occupancy|occupied|vacant|units|mtm_count|mtm|month[\s-]*to[\s-]*month|"
    r"avg_sqft|average\s+sqft|typical unit size|square footage|\bsqft\b)\b",
    re.I,
)
_LIST_UNITS_RE = re.compile(
    r"\b(list|enumerat\w*|unit rows|unit ids?|row-by-row|names of)\b",
    re.I,
)
_NON_HEADLINE_RE = re.compile(
    r"\b(compute_income|compute_noi|compute_cap_rate|ask_vacancy|"
    r"ask_prediction_agent|osm_geocode|web_search|score_gcr|reflection)\b",
    re.I,
)


def _norm(text: str) -> str:
    s = re.sub(r"\s+", " ", str(text or "").strip()).strip(" -:;—–,")
    s = re.sub(r"\s*\(\s*MCP\s*\)", "", s, flags=re.I)
    return s.strip(" -:;—–,")


def _is_headline_count_intent(text: str) -> bool:
    blob = _norm(text)
    lower = blob.lower()
    if not lower or _NON_HEADLINE_RE.search(lower):
        return False
    if _LIST_UNITS_RE.search(lower):
        return False
    if re.search(r"\bquery_units\b", lower):
        return True
    return bool(_HEADLINE_COUNT_RE.search(lower))


def tool_label(text: str) -> str:
    blob = _norm(text)
    lower = blob.lower()
    for name in sorted(_WORK_TOOLS, key=len, reverse=True):
        if re.search(rf"(?<![a-z0-9_]){re.escape(name)}(?![a-z0-9_])", lower):
            return name
    if _INCOME_ITEM_RE.search(lower):
        return "compute_income"
    if _is_headline_count_intent(text) or _QUERY_UNITS_PHRASE_RE.search(lower):
        return "query_units"
    return blob


def result_ok(result: Any) -> bool:
    if isinstance(result, dict):
        if result.get("ok") is False:
            return False
        err = result.get("error")
        if isinstance(err, str) and err.strip():
            return False
        if err not in (None, "", False):
            return False
    return True


def _open_rows(rows: list[dict[str, str]]) -> list[tuple[int, dict[str, str]]]:
    out: list[tuple[int, dict[str, str]]] = []
    for index, row in enumerate(rows):
        if str(row.get("status") or "") in _TERMINAL:
            continue
        out.append((index, row))
    return out


def work_tool_checklist_error(name: str) -> str | None:
    """Reject work tools that are not an open checklist row."""
    tool = str(name or "").strip()
    if tool not in _WORK_TOOLS:
        return None
    rows = turn_ctx.checklist()
    if not rows:
        return None
    for _index, row in _open_rows(rows):
        if tool_label(str(row.get("text") or "")) == tool:
            return None
    for row in rows:
        if tool_label(str(row.get("text") or "")) != tool:
            continue
        status = str(row.get("status") or "pending")
        if status == "incomplete":
            return (
                f"{tool} is [incomplete] on the checklist. Do not retry it — "
                "call update_plan if different remaining work is needed, then "
                "that tool; otherwise score_gcr."
            )
        if status == "completed":
            return (
                f"{tool} is already [completed]. Call the next pending/"
                "in_progress work tool, or score_gcr when the checklist is done."
            )
    return (
        f"{tool} is not on the open checklist. Call update_plan with the NEW "
        f"remaining work (add {tool}) first, then {tool}."
    )


_STATUS_GATE = _WORK_TOOLS | {"score_gcr"}
_STATUS_REQUIRED = (
    "{tool} cannot run yet. Call update_plan_status with the same items, "
    "marking {finished} [{mark}] and the next [in_progress]."
)


def _trace_rejected(result: Any) -> bool:
    return isinstance(result, dict) and bool(result.get("rejected"))


def needs_update_plan_status() -> tuple[str, str] | None:
    """Work tool that just finished and still needs update_plan_status.

    Returns (tool_name, "ok" or "error") when a checklist exists and a work
    tool has finished since the last update_plan_status. The work tool counts
    only when a checklist was already stored as it finished (turn_ctx.record
    sets under_checklist). A planless finish does not demand a status call
    after update_plan seeds a checklist. None immediately after create_plan,
    and after a status call with no later checklist work tool. A rejected
    call is not a finished work tool. Any update_plan_status in the trace,
    accepted or rejected, is the status call, so a second one is not required
    until another checklist work tool finishes.
    """
    if not turn_ctx.checklist():
        return None
    for row in reversed(turn_ctx.traces() or []):
        name = str(row.get("name") or "")
        result = row.get("result")
        if name == "update_plan_status":
            return None
        if (
            name in _WORK_TOOLS
            and row.get("under_checklist")
            and not _trace_rejected(result)
        ):
            outcome = "ok" if result_ok(result) else "error"
            return name, outcome
    return None


def update_plan_status_required_error(name: str) -> str | None:
    """Reject a work tool or score_gcr until update_plan_status runs.

    The local tool path and forward.deal_call both call this. The model menu
    calls needs_update_plan_status for the same condition.
    """
    pending = needs_update_plan_status()
    if pending is None:
        return None
    tool = str(name or "").strip()
    if tool not in _STATUS_GATE:
        return None
    finished, outcome = pending
    mark = "completed" if outcome == "ok" else "incomplete"
    return _STATUS_REQUIRED.format(tool=tool, finished=finished, mark=mark)


def auto_advance_after_work(name: str, result: Any) -> None:
    """Do not write checklist statuses.

    update_plan_status is the only writer of [in_progress], [completed], and
    [incomplete] after a work tool. Writing them here makes that call report
    "Plan unchanged".
    """
    del name, result


def trusted_cap_noi(noi: Any) -> float | None:
    """Accept model noi only when it matches this turn's compute_noi result."""
    if noi is None or noi == "":
        return None
    try:
        offered = float(noi)
    except (TypeError, ValueError):
        return None
    for row in reversed(turn_ctx.traces() or []):
        if str(row.get("name") or "") != "compute_noi":
            continue
        result = row.get("result")
        if not isinstance(result, dict):
            continue
        if result.get("noi") is None:
            continue
        try:
            got = float(result["noi"])
        except (TypeError, ValueError):
            continue
        if abs(got - offered) < 0.02:
            return offered
        return None
    return None
