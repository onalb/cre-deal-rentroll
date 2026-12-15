"""Harness rules for checklist honesty during work-tool calls.

Off-list work tools are rejected when a checklist exists. After a work tool
returns, matching open rows auto-advance (ok→completed, error→incomplete) and
the next open row becomes in_progress.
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


def auto_advance_after_work(name: str, result: Any) -> None:
    """Mark the matching open row completed/incomplete; promote the next open row."""
    tool = str(name or "").strip()
    if tool not in _WORK_TOOLS:
        return
    rows = turn_ctx.checklist()
    if not rows:
        return
    ok = result_ok(result)
    terminal = "completed" if ok else "incomplete"
    changed = False
    for index, row in _open_rows(rows):
        if tool_label(str(row.get("text") or "")) != tool:
            continue
        rows[index] = {"text": str(row.get("text") or ""), "status": terminal}
        changed = True
        for j in range(index + 1, len(rows)):
            if str(rows[j].get("status") or "") in _TERMINAL:
                continue
            rows[j] = {
                "text": str(rows[j].get("text") or ""),
                "status": "in_progress",
            }
            break
        break
    if changed:
        turn_ctx.set_checklist(rows)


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
