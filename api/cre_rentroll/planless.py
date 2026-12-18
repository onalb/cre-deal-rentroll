"""Keyword table for one-tool asks, and the shared work-tool gate.

The harness keeps create_plan on the menu except for a one-token predictor
plan reply ("0", "Plan A") while a follow-up is awaiting. single_tool_intent
remains the keyword table (tests and callers). is_current_book still marks
a current-book follow-up. Stay a one-tool match only when a second *tool family*
is absent, not because the ask lists several this-roll figures with "and":
- this-roll figure lists (units, occupancy, vacant, MTM, in-place income) → query_units
- income-only this-roll → compute_income
- map + occupancy / cap + NOI / locate corrections → plan
- forecast / predicted occupancy or vacancy → ask_prediction_agent
- plan/variant reply after the predictor asked which group → ask_prediction_agent
- current rent-roll vacancy, occupancy, or income stays query_units even if that reply is still pending
- vault-empty this-roll occupancy/income asks → need-file (no tools, no plan)

reject_unplanned_work_tool is the one gate for a work tool with no checklist.
A one-tool ask may start with that tool. A question that needs several work
tools is rejected until create_plan, and that rejection does not lock the turn.

model_tool_menu is the same condition applied before the model call. When the
checklist is empty and the last message needs several work tools, the specs
sent on that turn keep create_plan and drop work tools. After create_plan
stores a checklist, later calls in the same run see the full menu again.

When a checklist exists and a work tool has finished since the last
update_plan_status, the same menu keeps update_plan_status and drops work
tools and score_gcr. needs_update_plan_status is that condition.
"""

from __future__ import annotations

import re
from typing import Any

# One work tool per category. The turn is planless only when exactly one
# category fires and no second-family marker appears.
_OCCUPANCY_RE = re.compile(
    r"\b(occupanc\w*|vacan\w+|how many units?|unit count|"
    r"month[\s-]*to[\s-]*month|mtm|avg\.?\s*sqft|average\s+sqft|square\s+feet|"
    r"typical\s+unit\s+size)\b",
    re.I,
)
_MAP_ONLY_RE = re.compile(
    r"\b(where is (this|the)|locate|map\b|pin|show me (it|the map))\b",
    re.I,
)
_DEFINITION_RE = re.compile(
    r"\b(what('| i)?s|define|definition of|meaning of|how do you calculat\w+)\b",
    re.I,
)
_AREA_FACTS_RE = re.compile(
    r"\b(average (property )?value|comps?|comparable\w*|demographics?)\b",
    re.I,
)
_THIS_ROLL_INCOME_RE = re.compile(
    r"\b(in[\s-]*place|income)\b",
    re.I,
)
_FORWARD_RE = re.compile(
    r"\b(forecast|predict\w*|outlook|waterfall|"
    r"next\s+\d+\s+months?|over the next|12[\s-]*month)\b",
    re.I,
)

# A second *tool family* — not a second this-roll figure — keeps the plan.
_MUST_PLAN_RE = re.compile(
    r"\b("
    r"cap[\s-]*rate|noi|net\s+operating\s+income|"
    r"buy|worth|acquire|underwrit\w*|"
    # Locate corrections are web_search THEN osm_geocode — two tools.
    r"wrong (country|place|town|city)|actually|search the map again|"
    r"correct(?:ed|ion)?"
    r")\b",
    re.I,
)


def is_current_book(message: str) -> bool:
    """Current rent-roll figures: occupancy, vacant count, units, income, sqft, MTM.

    A forecast that also says occupancy or vacancy is not current book.
    """
    text = (message or "").strip()
    if not text or _FORWARD_RE.search(text):
        return False
    return bool(_OCCUPANCY_RE.search(text) or _THIS_ROLL_INCOME_RE.search(text))


def single_tool_intent(
    message: str,
    *,
    has_vault: bool,
    predict_followup: bool = False,
) -> str | None:
    """One of query_units / compute_income / osm_geocode / web_search /
    ask_prediction_agent, or None.

    Categories, not conjunctions, decide the plan. Several this-roll figures
    joined by "and" are still one tool. A prediction is one tool
    (ask_prediction_agent) even when it also says occupancy or vacancy.
    A short plan-name reply after the predictor asked which group is the
    same tool. A current-book ask (vacant count, occupancy, in-place income)
    stays query_units or compute_income even when that reply is still pending.
    Map + occupancy or income + NOI stay planned. Occupancy with
    no vault returns None so it lands on the need-file path, never web_search.
    """
    text = (message or "").strip()
    must_plan = bool(_MUST_PLAN_RE.search(text)) if text else False
    from cre_rentroll.trained_catalog import catalog_kind

    if text and catalog_kind(text) and not must_plan:
        return "ask_prediction_agent"
    forward = bool(_FORWARD_RE.search(text)) if text else False
    if predict_followup and not is_current_book(text):
        forward = True
    occ = bool(_OCCUPANCY_RE.search(text)) if text else False
    income = bool(_THIS_ROLL_INCOME_RE.search(text)) if text else False
    this_roll = occ or income
    map_hit = bool(_MAP_ONLY_RE.search(text)) if text else False
    definition = bool(_DEFINITION_RE.search(text)) if text else False
    area = bool(_AREA_FACTS_RE.search(text)) if text else False
    # "What's the occupancy" matches definition — ignore that when this-roll.
    search = (definition or area) and not this_roll and not map_hit and not forward
    cats: list[str] = []
    if forward:
        cats.append("predict")
    elif this_roll:
        cats.append("this_roll")
    if map_hit:
        cats.append("map")
    if search:
        cats.append("search")
    result: str | None = None
    if text and not must_plan and len(cats) == 1:
        if cats[0] == "predict":
            result = "ask_prediction_agent"
        elif cats[0] == "this_roll":
            if has_vault and occ:
                result = "query_units"
            elif has_vault:
                result = "compute_income"
        elif cats[0] == "map":
            result = "osm_geocode"
        else:
            result = "web_search"
    return result


_BUY_RE = re.compile(r"\b(buy|worth|acquire|underwrit\w*)\b", re.I)
_NOI_RE = re.compile(
    r"\b(noi|net\s+operating\s+income|opex|operating\s+expenses?)\b",
    re.I,
)
_CAP_RE = re.compile(
    r"\b(cap[\s-]*rates?|implied\s+cap|ask\s+price)\b|\$\s?\d",
    re.I,
)
_MEMO_RE = re.compile(r"\b(memo|publish)\b", re.I)


def off_ask_work_tool(
    name: str,
    message: str,
    *,
    predict_followup: bool = False,
) -> str | None:
    """Reject a work tool the last user message did not ask for.

    Prior turns stay in the prompt as memory. They do not authorize another
    map pin, ask price, cap rate, or NOI. An empty message does not reject,
    so a caller with no current question leaves the tool alone.
    """
    text = (message or "").strip()
    if not text:
        return None
    if _message_asks_for(name, text, predict_followup=predict_followup):
        return None
    return (
        f"The last user message did not ask for {name}. "
        "Do not carry a prior turn's map, ask price, cap rate, or NOI into this answer. "
        "Do not call update_plan to add it. Answer this message only."
    )


def _message_asks_for(name: str, text: str, *, predict_followup: bool) -> bool:
    occ = bool(_OCCUPANCY_RE.search(text))
    income = bool(_THIS_ROLL_INCOME_RE.search(text))
    this_roll = occ or income
    forward = bool(_FORWARD_RE.search(text))
    map_hit = bool(_MAP_ONLY_RE.search(text))
    locate_fix = bool(
        re.search(
            r"\b(wrong (country|place|town|city)|search the map again|correct(?:ed|ion)?)\b",
            text,
            re.I,
        )
    )
    definition = bool(_DEFINITION_RE.search(text))
    area = bool(_AREA_FACTS_RE.search(text))
    buy = bool(_BUY_RE.search(text))
    if name == "query_units":
        return this_roll and not forward
    if name == "compute_income":
        return (income or buy) and not forward
    if name == "compute_noi":
        return bool(_NOI_RE.search(text)) or buy
    if name == "compute_cap_rate":
        return bool(_CAP_RE.search(text)) or buy
    if name == "osm_geocode":
        return map_hit or locate_fix
    if name == "web_search":
        if map_hit or locate_fix or area:
            return True
        return definition and not this_roll
    if name == "ask_prediction_agent":
        from cre_rentroll.trained_catalog import catalog_kind

        return (
            forward
            or catalog_kind(text) is not None
            or (predict_followup and not is_current_book(text))
        )
    if name == "publish_memo":
        return bool(_MEMO_RE.search(text))
    return True


_CAP_LINE_RE = re.compile(
    r"cap[\s-]*rate|implied\s+cap|\bask\s+price\b",
    re.I,
)


def drop_unasked_carryover(text: str, message: str) -> str:
    """Drop cap-rate sentences the last message did not ask for."""
    body = (text or "").strip()
    if not body or off_ask_work_tool("compute_cap_rate", message) is None:
        return body
    kept: list[str] = []
    for piece in re.split(r"\n|(?<=[.!?])\s+", body):
        if piece.strip() and not _CAP_LINE_RE.search(piece):
            kept.append(piece.strip())
    return "\n".join(kept).strip()


# Tools the category table can authorize. Unknown names are not counted:
# _message_asks_for returns True for anything it does not recognize.
_CATEGORY_WORK_TOOLS = (
    "query_units",
    "compute_income",
    "compute_noi",
    "compute_cap_rate",
    "osm_geocode",
    "web_search",
    "ask_prediction_agent",
    "publish_memo",
)
_WORK_MENU_HIDDEN = frozenset(_CATEGORY_WORK_TOOLS)


def asked_work_tools(message: str, *, predict_followup: bool = False) -> list[str]:
    """Work tools the last message would let through off_ask_work_tool.

    An empty message authorizes nothing here. off_ask_work_tool itself
    declines to reject an empty message, which would otherwise look like
    every tool was asked.
    """
    text = (message or "").strip()
    if not text:
        return []
    return [
        name
        for name in _CATEGORY_WORK_TOOLS
        if off_ask_work_tool(name, text, predict_followup=predict_followup) is None
    ]


def needs_create_plan_first(
    message: str,
    *,
    has_vault: bool,
    predict_followup: bool = False,
) -> bool:
    """True when the checklist is empty and the first call must be create_plan.

    One-tool asks stay planless. Idle chat, an empty message, and a
    vault-empty this-roll ask (the need-file reply) do not require a plan.
    """
    text = (message or "").strip()
    if not text:
        return False
    if this_roll_needs_file(text, has_vault=has_vault):
        return False
    if single_tool_intent(text, has_vault=has_vault, predict_followup=predict_followup):
        return False
    return len(asked_work_tools(text, predict_followup=predict_followup)) >= 2


def _session_has_vault() -> bool:
    from cre_rentroll import turn_ctx
    from cre_rentroll.vault import load_roll

    user = turn_ctx.username() or ""
    if not user:
        return False
    try:
        return load_roll(user) is not None
    except Exception:
        return False


def _predict_followup(message: str) -> bool:
    from cre_rentroll import turn_ctx
    from cre_rentroll.predict_followup import (
        is_followup_reply,
        session_awaiting_followup,
    )

    return bool(
        session_awaiting_followup(turn_ctx.username() or "")
        and is_followup_reply(message)
    )


def work_tools_wait_for_plan() -> bool:
    """True when this model call must not be offered work tools.

    Same condition reject_unplanned_work_tool uses to reject: the checklist
    is empty and the last user message needs several work tools. One-tool
    asks, idle chat, an empty message, and a vault-empty need-file ask stay
    false so those menus are left alone.
    """
    from cre_rentroll import turn_ctx

    if turn_ctx.checklist():
        return False
    message = turn_ctx.eval_query() or ""
    return needs_create_plan_first(
        message,
        has_vault=_session_has_vault(),
        predict_followup=_predict_followup(message),
    )


def _menu_tool_name(item: Any) -> str:
    """Name on an OpenAI function spec, a gateway spec, or a Strands tool."""
    if isinstance(item, str):
        return item
    if isinstance(item, dict):
        named = item.get("name")
        if named:
            return str(named)
        function = item.get("function")
        if isinstance(function, dict) and function.get("name"):
            return str(function["name"])
        return ""
    spec = getattr(item, "tool_spec", None)
    if isinstance(spec, dict) and spec.get("name"):
        return str(spec["name"])
    named = getattr(item, "name", None)
    if isinstance(named, str):
        return named
    return ""


def predict_reply_hides_create_plan() -> bool:
    """True when this turn is only a plan reply to the vacancy predictor.

    "0" and "Plan A" while a follow-up is awaiting are ask_prediction_agent,
    not a create_plan turn. A current-book ask stays on the normal menu.
    """
    from cre_rentroll import turn_ctx

    return _predict_followup(turn_ctx.eval_query() or "")


def without_create_plan(items: Any) -> list[Any]:
    """Drop create_plan. Work tools and score_gcr stay."""
    return [item for item in list(items or []) if _menu_tool_name(item) != "create_plan"]


def model_tool_menu(items: Any) -> list[Any]:
    """Specs for this model call.

    When work_tools_wait_for_plan() is true, drop work tools
    (query_units, compute_income, compute_noi, compute_cap_rate, osm_geocode,
    web_search, ask_prediction_agent, publish_memo) and keep create_plan and
    every other non-work tool. A predictor plan reply drops create_plan and
    keeps the work tools. When needs_update_plan_status() is set, drop those
    work tools and score_gcr and keep update_plan_status. Otherwise return
    the same items. Callers pass the full menu each turn so a checklist
    stored by create_plan, or a status call after a work tool, brings work
    tools back on the next call in the same run.
    """
    seq = list(items or [])
    if predict_reply_hides_create_plan():
        seq = without_create_plan(seq)
    if work_tools_wait_for_plan():
        seq = [item for item in seq if _menu_tool_name(item) not in _WORK_MENU_HIDDEN]
        return seq
    from cre_rentroll.checklist_runtime import needs_update_plan_status

    if needs_update_plan_status():
        hidden = _WORK_MENU_HIDDEN | {"score_gcr"}
        seq = [item for item in seq if _menu_tool_name(item) not in hidden]
    return seq


def create_plan_first_error(name: str) -> str:
    """Rejection when a multi-tool question starts with a work tool."""
    return (
        f"{name} cannot run yet. There is no checklist and this question "
        "needs several work tools. Call create_plan first with the full "
        "numbered list of needed work tools. Do not start with a calculator. "
        "Do not call update_plan."
    )


def reject_unplanned_work_tool(name: str) -> str | None:
    """Shared gate for tools._planless_guard and forward.deal_call.

    No checklist and several work tools: reject this call and do not lock
    the turn. A one-tool ask keeps today's planless path (the first work
    tool runs; a different one waits for update_plan). Off-ask tools are
    still rejected. A checklist already in place is left to the checklist
    runtime after the off-ask check.
    """
    from cre_rentroll import turn_ctx

    message = turn_ctx.eval_query() or ""
    follow = _predict_followup(message)
    if work_tools_wait_for_plan():
        return create_plan_first_error(name)
    off_ask = off_ask_work_tool(name, message, predict_followup=follow)
    if off_ask:
        return off_ask
    if turn_ctx.checklist():
        return None
    return turn_ctx.reject_extra_work_tool(name)


def this_roll_needs_file(message: str, *, has_vault: bool) -> bool:
    """True when THIS-roll figures are asked and there is no ingested roll.

    Map-only and area/market facts can proceed without a vault. Occupancy /
    units / in-place income cannot — skip ReAct so the model cannot burn a
    create_plan + query_units round-trip just to hit need_file.
    """
    if has_vault:
        return False
    text = (message or "").strip()
    if not text:
        return False
    # Predictions go through ask_prediction_agent; they do not need the vault
    # on this hop (the vacancy agent may ask for a floor plan).
    if _FORWARD_RE.search(text):
        return False
    occ = bool(_OCCUPANCY_RE.search(text))
    income = bool(_THIS_ROLL_INCOME_RE.search(text))
    if not (occ or income):
        return False
    return True