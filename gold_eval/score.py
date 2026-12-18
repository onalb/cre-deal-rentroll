"""Gold accuracy and best-case tool-call checks. The live judge still owns G, C, and R."""

from __future__ import annotations

import re
from typing import Any

_WORK_TOOLS = frozenset(
    {
        "query_units",
        "compute_income",
        "compute_noi",
        "compute_cap_rate",
        "ask_prediction_agent",
        "osm_geocode",
        "web_search",
    }
)

_LABELS = {
    "unit_count": "unit count",
    "occupancy_pct": "occupancy",
    "in_place_monthly": "in-place monthly",
    "vacant_count": "vacant count",
    "mtm_count": "month-to-month",
    "avg_sqft": "average unit size",
    "noi": "NOI",
    "implied_cap": "implied cap",
    "place": "place",
}

_STATE_ZIP = re.compile(r"\s+\b[A-Za-z]{2}\b(?:\s+\d{5}(?:-\d{4})?)?\s*$")
_ZIP = re.compile(r"\s+\d{5}(?:-\d{4})?\s*$")


_PLAN_TOOLS = frozenset({"create_plan", "update_plan", "update_plan_status"})


def work_tools() -> frozenset[str]:
    return _WORK_TOOLS


def _times(name: str, n: int) -> str:
    return name if n == 1 else f"{name} ×{n}"


def score_tool_calls(case: dict[str, Any], called: list[str]) -> dict[str, Any]:
    """Count work-tool calls against the case budget. ``score_gcr`` is ignored."""
    best = {str(name): int(n) for name, n in (case.get("best_calls") or {}).items()}
    forbidden = {str(name) for name in (case.get("forbidden_tools") or [])}
    counts: dict[str, int] = {}
    for name in called:
        tool = str(name)
        if tool not in _WORK_TOOLS:
            continue
        counts[tool] = counts.get(tool, 0) + 1
    missing: list[str] = []
    extra: list[str] = []
    for name, need in best.items():
        got = counts.get(name, 0)
        if got < need:
            missing.append(_times(name, need - got))
        elif got > need:
            extra.append(_times(name, got - need))
    for name, got in counts.items():
        if name not in best and got:
            extra.append(_times(name, got))
    banned = sorted(forbidden & set(counts))
    used = sum(counts.values())
    budget = sum(best.values())
    tools: list[dict[str, Any]] = []
    for name, need in best.items():
        got = counts.get(name, 0)
        tools.append({"name": name, "need": need, "got": got, "ok": got == need})
    for name, got in counts.items():
        if name not in best and got:
            tools.append({"name": name, "need": 0, "got": got, "ok": False})
    return {
        "ok": all(row["ok"] for row in tools) and not banned and not missing and not extra,
        "used": used,
        "budget": budget,
        "counts": counts,
        "tools": tools,
        "missing": missing,
        "extra": extra,
        "forbidden_used": banned,
    }


def score_plan(case: dict[str, Any], called: list[str]) -> dict[str, Any]:
    """Planless skips the checklist. With Plan calls create_plan once, first."""
    mode = str(case.get("mode") or "").strip()
    names = [str(name) for name in called if str(name)]
    plan_calls = [name for name in names if name in _PLAN_TOOLS]
    create_count = sum(1 for name in names if name == "create_plan")
    first_work = next((i for i, name in enumerate(names) if name in _WORK_TOOLS), None)
    first_create = next((i for i, name in enumerate(names) if name == "create_plan"), None)
    before_work = first_create is not None and (first_work is None or first_create < first_work)
    if mode == "planless":
        ok = not plan_calls
        detail = (
            "No checklist. The work tool ran on its own."
            if ok
            else f"Checklist tools ran: {', '.join(plan_calls)}."
        )
    elif mode == "with_plan":
        ok = create_count == 1 and before_work
        if ok:
            detail = "create_plan ran once, before the work tools."
        elif create_count == 0:
            detail = "create_plan did not run."
        elif not before_work:
            detail = "A work tool ran before create_plan."
        else:
            detail = f"create_plan ran {create_count} times."
    else:
        return {
            "ok": None,
            "mode": mode,
            "create_plan": create_count,
            "before_work": before_work,
            "detail": "",
        }
    return {
        "ok": ok,
        "mode": mode,
        "create_plan": create_count,
        "before_work": before_work,
        "detail": detail,
    }


def _answer_has_number(text: str, value: float) -> bool:
    from cre_rentroll.eval_service import _NUM_TOKEN, _date_spans, _in_date_span, _num_close

    target = float(value)
    spans = _date_spans(text or "")
    for match in _NUM_TOKEN.finditer(text or ""):
        if _in_date_span(match.start(), match.end(), spans):
            continue
        token = match.group(0).replace(",", "").rstrip("%")
        try:
            got = float(token)
        except ValueError:
            continue
        if _num_close(got, target):
            return True
    return False


def _phrase_in(hay: str, needle: str) -> bool:
    if not needle:
        return False
    return re.search(rf"(?<!\w){re.escape(needle.casefold())}(?!\w)", hay) is not None


def _city(segment: str) -> str:
    city = _STATE_ZIP.sub("", segment).strip()
    return _ZIP.sub("", city).strip()


def place_hit(answer: str, address: str | None) -> bool:
    """True when the answer names the roll street or the roll city."""
    raw = re.sub(r"\s+", " ", str(address or "")).strip()
    if not raw:
        return False
    hay = re.sub(r"\s+", " ", answer or "").casefold()
    if raw.casefold() in hay:
        return True
    parts = [part.strip() for part in raw.split(",") if part.strip()]
    street = parts[0] if parts else raw
    if len(street) >= 8 and _phrase_in(hay, street):
        return True
    for part in parts[1:]:
        city = _city(part)
        if len(city) >= 4 and not re.fullmatch(r"[A-Za-z]{2}", city) and _phrase_in(hay, city):
            return True
    return False


def _display_value(field: str, value: Any) -> str:
    if field == "place":
        text = re.sub(r"\s+", " ", str(value or "")).strip()
        return text or "—"
    if value is None:
        return "—"
    number = float(value)
    if field == "occupancy_pct":
        shown = number * 100.0 if 0 <= number <= 1.0000001 else number
        return f"{shown:.2f}%"
    if field == "implied_cap":
        return f"{number * 100:.2f}%"
    if abs(number - round(number)) < 1e-9:
        return str(int(round(number)))
    text = f"{number:.2f}".rstrip("0").rstrip(".")
    return text


def _fact(field: str, hit: bool, expected: str = "") -> dict[str, Any]:
    return {
        "id": field,
        "label": _LABELS.get(field, field),
        "hit": hit,
        "expected": expected,
    }


def _gold_answer(facts: list[dict[str, Any]]) -> str:
    parts = [f"{fact['label']} {fact['expected']}" for fact in facts if fact.get("expected")]
    return " · ".join(parts)


def _computed_value(roll: Any, name: str, spec: dict[str, Any]) -> float | None:
    """NOI and implied cap use the same formula as the deal tools."""
    if roll is None or not hasattr(roll, "in_place_monthly"):
        return None
    monthly = getattr(roll, "in_place_monthly")
    if monthly is None:
        return None
    annual = round(float(monthly) * 12, 2)
    opex = spec.get("opex")
    if name == "noi":
        if opex is None:
            return None
        return round(annual - float(opex), 2)
    if name == "implied_cap":
        ask = spec.get("ask")
        if opex is None or not ask:
            return None
        noi = round(annual - float(opex), 2)
        return round(noi / float(ask), 6)
    return None


def score_accuracy(case: dict[str, Any], answer: str, roll: Any) -> dict[str, Any]:
    """Pass only when every gold fact is in the answer. No 1–5 score."""
    expect = case.get("expect") or {}
    fields = [str(name) for name in (expect.get("from_roll") or [])]
    place_from = str(expect.get("place_from") or "").strip()
    computed = expect.get("computed") or {}
    if not isinstance(computed, dict):
        computed = {}
    if not fields and not place_from and not computed:
        return {"pass": None, "facts": [], "gold_answer": ""}
    facts: list[dict[str, Any]] = []
    for field in fields:
        if roll is None or not hasattr(roll, field):
            facts.append(_fact(field, False, "—"))
            continue
        value = getattr(roll, field)
        if field == "mtm_count" and not value:
            continue
        if value is None:
            facts.append(_fact(field, False, "—"))
            continue
        facts.append(_fact(field, _answer_has_number(answer, float(value)), _display_value(field, value)))
    if place_from:
        address = None if roll is None else getattr(roll, place_from, None)
        facts.append(_fact("place", place_hit(answer, address), _display_value("place", address)))
    for name, spec in computed.items():
        if not isinstance(spec, dict):
            continue
        value = _computed_value(roll, str(name), spec)
        if value is None:
            facts.append(_fact(str(name), False, "—"))
            continue
        hit = _answer_has_number(answer, value)
        if str(name) == "implied_cap" and not hit:
            hit = _answer_has_number(answer, value * 100.0)
        facts.append(_fact(str(name), hit, _display_value(str(name), value)))
    if not facts:
        return {"pass": None, "facts": [], "gold_answer": ""}
    return {
        "pass": all(bool(fact["hit"]) for fact in facts),
        "facts": facts,
        "gold_answer": _gold_answer(facts),
    }


def slim_work_trace(traces: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Work-tool calls in order, without the unit grid."""
    out: list[dict[str, Any]] = []
    for row in traces or []:
        name = str(row.get("name") or "")
        if name not in _WORK_TOOLS:
            continue
        out.append(
            {
                "name": name,
                "args": row.get("args") if isinstance(row.get("args"), dict) else {},
                "result": _slim_result(row.get("result")),
            }
        )
    return out


def _slim_result(result: Any) -> Any:
    if isinstance(result, dict):
        slim: dict[str, Any] = {}
        for key, value in result.items():
            if key == "units":
                slim["unit_rows"] = len(value) if isinstance(value, list) else 0
                continue
            if isinstance(value, str) and len(value) > 500:
                slim[key] = value[:499] + "…"
                continue
            slim[key] = value
        return slim
    if isinstance(result, str) and len(result) > 500:
        return result[:499] + "…"
    return result
