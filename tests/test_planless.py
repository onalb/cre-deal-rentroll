"""Keyword table for one-tool asks. A one-tool ask may start on that work
tool. A question that needs several work tools is rejected until create_plan,
and that rejection does not lock the turn."""

from __future__ import annotations

import json

import pytest

from cre_rentroll import turn_ctx, vault
from cre_rentroll.forward import deal_call
from cre_rentroll.agents import _run_openai_tools_loop, _wrap_completions_create
from cre_rentroll.planless import (
    create_plan_first_error,
    drop_unasked_carryover,
    model_tool_menu,
    needs_create_plan_first,
    off_ask_work_tool,
    single_tool_intent,
    this_roll_needs_file,
    work_tools_wait_for_plan,
)
from cre_rentroll.schemas import CanonicalRentRoll, UnitRow
from cre_rentroll.tools import TOOL_IMPLS

_FOUR_TOOL = (
    "Give me the average unit size, the in-place monthly income, "
    "NOI with $400,000 of annual operating expenses, and the implied cap rate "
    "at a $12,000,000 ask."
)
_MAP_MTM_CAP = (
    "Where is this property? Can you put it on a map, "
    "how many units are month-to-month, and what cap rate at a $12M ask?"
)
_PLAN_FIRST = "Call create_plan first with the full numbered list"


def _work_spec(name: str) -> dict:
    return {
        "name": name,
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
        },
    }


def _with_roll(message: str) -> None:
    turn_ctx.reset_turn("ada")
    turn_ctx.set_chat_session("visit-plan-gate")
    turn_ctx.set_eval_query(message)
    vault.save_roll(
        "ada",
        CanonicalRentRoll(
            property_name="Bay View",
            as_of="2021-09-30",
            layout="one_row",
            units=[
                UnitRow(
                    unit_id="1",
                    occupancy="Occupied",
                    in_place_rent=1000,
                    sqft=400,
                    mtm=True,
                )
            ],
        ),
    )


def test_single_tool_routing_table():
    cases = [
        # (message, has_vault, expected)
        ("what is the occupancy right now", True, "query_units"),
        ("whats the occupancy", True, "query_units"),
        ("how many units are vacant", True, "query_units"),
        ("whats the mtm count", True, "query_units"),
        ("whats the typical unit size", True, "query_units"),
        (
            "What's the unit count, occupancy, in-place monthly income, vacant count, average unit sqft, and any month-to-month on this rent roll?",
            True,
            "query_units",
        ),
        ("whats the occupancy and income", True, "query_units"),
        ("whats our in-place monthly income", True, "compute_income"),
        ("What's the annualized in-place income?", True, "compute_income"),
        ("show me the map", True, "osm_geocode"),
        ("where is this property", True, "osm_geocode"),
        ("what is a rent roll", False, "web_search"),
        ("average property value in that area", True, "web_search"),
        ("comps in that metro", True, "web_search"),
        ("What occupancy do you predict for Bay View Gardens Apartments?", True, "ask_prediction_agent"),
        ("What is the predicted vacancy for Bay View Gardens Apartments?", True, "ask_prediction_agent"),
        ("predict occupancy for 12 months", True, "ask_prediction_agent"),
        ("mtm waterfall for next year", True, "ask_prediction_agent"),
    ]
    for message, has_vault, expected in cases:
        assert single_tool_intent(message, has_vault=has_vault) == expected
    assert (
        single_tool_intent("1x1 (renovated)", has_vault=True, predict_followup=True)
        == "ask_prediction_agent"
    )
    assert (
        single_tool_intent("0", has_vault=True, predict_followup=True)
        == "ask_prediction_agent"
    )
    assert single_tool_intent("1x1 (renovated)", has_vault=True) is None
    book = (
        "What's the unit count, occupancy, in-place monthly income, vacant count, "
        "average unit sqft, and any month-to-month on this rent roll?"
    )
    assert single_tool_intent(book, has_vault=True, predict_followup=True) == "query_units"
    assert (
        single_tool_intent("how many units are vacant", has_vault=True, predict_followup=True)
        == "query_units"
    )
    assert (
        single_tool_intent(
            "What occupancy do you predict for Bay View Gardens Apartments?",
            has_vault=True,
            predict_followup=True,
        )
        == "ask_prediction_agent"
    )


def test_empty_vault_this_roll_needs_file():
    assert this_roll_needs_file("whats the occupancy", has_vault=False) is True
    assert this_roll_needs_file(
        "What's the unit count, occupancy, in-place monthly income, vacant count",
        has_vault=False,
    ) is True
    assert this_roll_needs_file("whats the occupancy", has_vault=True) is False
    assert this_roll_needs_file("what is a rent roll", has_vault=False) is False
    assert this_roll_needs_file("show me the map", has_vault=False) is False
    assert this_roll_needs_file("average property value in that area", has_vault=False) is False
    assert this_roll_needs_file("What occupancy do you predict?", has_vault=False) is False


def test_ambiguous_asks_stay_planned():
    cases = [
        ("show me the map and the cap rate", True),
        ("Where is this property? Can you put it on a map, and how many units are vacant, and what is occupancy?", True),
        ("What is in-place monthly income, and what would annualized NOI be if opex is 35% of EGI?", True),
        ("no actually its in the wrong country", True),
        ("whats the occupancy", False),  # need-file path, not web_search
        ("define cap rate", True),
        ("how are you", True),
    ]
    for message, has_vault in cases:
        assert single_tool_intent(message, has_vault=has_vault) is None


_HEADLINE = (
    "What's the unit count, occupancy, in-place monthly income, vacant count, "
    "average unit sqft, and any month-to-month on this rent roll?"
)


def test_headline_roll_question_rejects_prior_turn_cap_rate_and_map():
    assert off_ask_work_tool("query_units", _HEADLINE) is None
    assert off_ask_work_tool("compute_income", _HEADLINE) is None
    for name in ("compute_cap_rate", "compute_noi", "osm_geocode", "web_search"):
        err = off_ask_work_tool(name, _HEADLINE)
        assert err is not None
        assert "did not ask" in err
        assert "update_plan" in err
    turn_ctx.reset_turn("ada")
    turn_ctx.set_eval_query(_HEADLINE)
    turn_ctx.set_checklist([{"text": "compute_cap_rate", "status": "in_progress"}])
    blocked = json.loads(TOOL_IMPLS["compute_cap_rate"](ask_price=12_000_000))
    assert blocked["rejected"] is True
    assert "did not ask" in blocked["error"]


def test_headline_answer_drops_carried_cap_rate_line():
    prose = (
        "Unit count: 164\n"
        "Occupancy: 92.07%\n"
        "Implied Cap Rate at $12M Ask: 8.00%"
    )
    cleaned = drop_unasked_carryover(prose, _HEADLINE)
    assert "164" in cleaned
    assert "92.07%" in cleaned
    assert "Cap Rate" not in cleaned
    assert "8.00%" not in cleaned


def test_map_mtm_and_cap_message_allows_those_tools():
    asked = (
        "Where is this property? Can you put it on a map, "
        "how many units are month-to-month, and what cap rate at a $12M ask?"
    )
    assert off_ask_work_tool("osm_geocode", asked) is None
    assert off_ask_work_tool("query_units", asked) is None
    assert off_ask_work_tool("compute_cap_rate", asked) is None
    assert off_ask_work_tool("web_search", "what is a rent roll") is None
    assert off_ask_work_tool("compute_cap_rate", "") is None


def test_guard_blocks_second_distinct_work_tool():
    turn_ctx.reset_turn("ada")
    turn_ctx.set_planless("query_units")
    blocked = json.loads(TOOL_IMPLS["web_search"](query="cap rates"))
    assert blocked["ok"] is False
    assert blocked["rejected"] is True
    assert "update_plan" in blocked["error"]


def test_guard_allows_routed_tool_and_unblocks_after_seed():
    turn_ctx.reset_turn("ada")
    turn_ctx.set_planless("web_search")
    # Routed tool passes the guard; it then raises the gateway-unset error
    # (web_search's contract), NOT the planless rejection.
    with pytest.raises(RuntimeError) as exc:
        TOOL_IMPLS["web_search"](query="cap rates")
    assert "Planless" not in str(exc.value)
    # After update_plan seeds a checklist, any work tool passes the guard
    # (query_units returns the gateway-unset error JSON, not a rejection).
    turn_ctx.set_checklist([{"text": "query_units", "status": "in_progress"}])
    err = json.loads(TOOL_IMPLS["query_units"]())
    assert err.get("rejected") is not True


def test_first_work_tool_locks_until_update_plan():
    turn_ctx.reset_turn("ada")
    with pytest.raises(RuntimeError) as exc:
        TOOL_IMPLS["web_search"](query="cap rates")
    assert "No checklist yet" not in str(exc.value)
    assert turn_ctx.planless() == "web_search"
    blocked = json.loads(TOOL_IMPLS["query_units"]())
    assert blocked["ok"] is False
    assert blocked["rejected"] is True
    assert "update_plan" in blocked["error"]
    turn_ctx.set_checklist([{"text": "query_units", "status": "in_progress"}])
    err = json.loads(TOOL_IMPLS["query_units"]())
    assert err.get("rejected") is not True


def test_prompt_lets_the_model_choose_plan_or_one_tool():
    from cre_rentroll.harness import session_prompt
    from cre_rentroll.agents import system_prompt, Inventory

    prompt = session_prompt("whats the occupancy")
    assert "you decide the first tool" in prompt.lower()
    assert "do not call create_plan" in prompt.lower()
    assert "several work tools" in prompt.lower()
    assert "first tool is always create_plan" not in prompt.lower()
    oos = session_prompt("0", cre_ask=False)
    assert "you decide the first tool" not in oos.lower()

    full = system_prompt(
        Inventory(
            "DealRentroll",
            ("create_plan", "update_plan", "score_gcr", "query_units"),
            (),
        ),
        "",
    )
    assert "you decide this turn" in full.lower()
    assert "do not call create_plan" in full.lower()
    assert "several work tools" in full.lower()

    no_create = Inventory("DealRentroll", ("update_plan", "reflection", "score_gcr", "query_units"), ())
    text = system_prompt(no_create, "")
    assert "create_plan is not on this menu" in text.lower()
    assert "first create_plan checklist" not in text

    oos_inv = Inventory("DealRentroll", (), ())
    oos_text = system_prompt(oos_inv, "")
    assert "you decide this turn" not in oos_text.lower()
    assert "always call create_plan" not in oos_text.lower()
    assert "own words" in oos_text.lower()


def _assert_create_plan_first(body: dict, name: str) -> None:
    assert body["ok"] is False
    assert body["rejected"] is True
    assert body["error"] == create_plan_first_error(name)
    assert _PLAN_FIRST in body["error"]
    assert "Do not start with a calculator." in body["error"]
    assert "Do not call update_plan." in body["error"]
    assert "update_plan with" not in body["error"]
    assert turn_ctx.planless() is None
    assert turn_ctx.checklist() == []


def test_four_tool_question_rejects_compute_income_before_plan():
    _with_roll(_FOUR_TOOL)
    assert single_tool_intent(_FOUR_TOOL, has_vault=True) is None
    assert needs_create_plan_first(_FOUR_TOOL, has_vault=True) is True
    blocked = json.loads(TOOL_IMPLS["compute_income"]())
    _assert_create_plan_first(blocked, "compute_income")
    again = json.loads(TOOL_IMPLS["compute_cap_rate"](ask_price=12_000_000))
    _assert_create_plan_first(again, "compute_cap_rate")

    _with_roll(_FOUR_TOOL)
    forwarded = json.loads(deal_call("compute_income", {}, [_work_spec("compute_income")]))
    _assert_create_plan_first(forwarded, "compute_income")


def test_unit_count_stays_planless():
    message = "What's the unit count?"
    _with_roll(message)
    assert single_tool_intent(message, has_vault=True) == "query_units"
    assert needs_create_plan_first(message, has_vault=True) is False
    local = json.loads(TOOL_IMPLS["query_units"]())
    assert local.get("rejected") is not True
    assert "create_plan first" not in str(local.get("error") or "")
    assert turn_ctx.planless() == "query_units"

    _with_roll(message)
    forwarded = json.loads(deal_call("query_units", {}, [_work_spec("query_units")]))
    assert forwarded.get("rejected") is not True
    assert "create_plan first" not in str(forwarded.get("error") or "")
    assert turn_ctx.planless() == "query_units"


def test_map_mtm_cap_rejects_geocode_before_plan():
    _with_roll(_MAP_MTM_CAP)
    assert single_tool_intent(_MAP_MTM_CAP, has_vault=True) is None
    assert needs_create_plan_first(_MAP_MTM_CAP, has_vault=True) is True
    blocked = json.loads(TOOL_IMPLS["osm_geocode"](query="Bay View"))
    _assert_create_plan_first(blocked, "osm_geocode")

    _with_roll(_MAP_MTM_CAP)
    forwarded = json.loads(
        deal_call("osm_geocode", {"query": "Bay View"}, [_work_spec("osm_geocode")])
    )
    _assert_create_plan_first(forwarded, "osm_geocode")


def test_need_file_idle_and_empty_do_not_require_create_plan():
    headline = (
        "What's the unit count, occupancy, in-place monthly income, "
        "vacant count, average unit sqft, and any month-to-month on this rent roll?"
    )
    assert needs_create_plan_first(headline, has_vault=False) is False
    assert needs_create_plan_first("whats the occupancy", has_vault=False) is False
    assert needs_create_plan_first("how are you", has_vault=True) is False
    assert needs_create_plan_first("", has_vault=True) is False
    assert needs_create_plan_first("What's the unit count?", has_vault=True) is False

    turn_ctx.reset_turn("ada")
    turn_ctx.set_eval_query("whats the occupancy")
    allowed = json.loads(TOOL_IMPLS["query_units"]())
    assert allowed.get("rejected") is not True
    assert turn_ctx.planless() == "query_units"

    turn_ctx.reset_turn("ada")
    turn_ctx.set_eval_query("how are you")
    idle = json.loads(TOOL_IMPLS["query_units"]())
    assert idle["rejected"] is True
    assert "did not ask" in idle["error"]
    assert "create_plan first" not in idle["error"]
    assert turn_ctx.planless() is None


_MENU_NAMES = (
    "create_plan",
    "update_plan",
    "update_plan_status",
    "score_gcr",
    "query_units",
    "compute_income",
    "compute_noi",
    "compute_cap_rate",
    "osm_geocode",
    "web_search",
    "ask_prediction_agent",
    "publish_memo",
)


def _openai_menu() -> list[dict]:
    return [
        {
            "type": "function",
            "function": {"name": name, "parameters": {"type": "object", "properties": {}}},
        }
        for name in _MENU_NAMES
    ]


def _fn_names(menu: list) -> list[str]:
    return [item["function"]["name"] for item in menu]


def test_four_tool_question_menu_is_create_plan_without_work_tools():
    _with_roll(_FOUR_TOOL)
    assert work_tools_wait_for_plan() is True
    names = _fn_names(model_tool_menu(_openai_menu()))
    assert "create_plan" in names
    assert "update_plan" in names
    assert "score_gcr" in names
    for hidden in (
        "query_units",
        "compute_income",
        "compute_noi",
        "compute_cap_rate",
        "osm_geocode",
        "web_search",
        "ask_prediction_agent",
        "publish_memo",
    ):
        assert hidden not in names

    gateway = [{"name": "create_plan", "description": "plan"}, {"name": "compute_income"}]
    gateway_names = [item["name"] for item in model_tool_menu(gateway)]
    assert gateway_names == ["create_plan"]


def test_predict_plan_reply_menu_omits_create_plan():
    from cre_rentroll.predict_followup import note_awaiting_followup, reset_predict_state

    reset_predict_state()
    try:
        for reply in ("0", "Plan A"):
            turn_ctx.reset_turn("ada")
            turn_ctx.set_eval_query(reply)
            note_awaiting_followup("ada", True)
            names = _fn_names(model_tool_menu(_openai_menu()))
            assert "create_plan" not in names
            assert "ask_prediction_agent" in names
            assert "query_units" in names
    finally:
        reset_predict_state()


def test_unit_count_menu_keeps_query_units():
    message = "What's the unit count?"
    _with_roll(message)
    assert needs_create_plan_first(message, has_vault=True) is False
    assert work_tools_wait_for_plan() is False
    names = _fn_names(model_tool_menu(_openai_menu()))
    assert "query_units" in names
    assert "compute_income" in names
    assert "create_plan" in names


def test_checklist_puts_compute_income_back_on_the_four_tool_menu():
    _with_roll(_FOUR_TOOL)
    assert "compute_income" not in _fn_names(model_tool_menu(_openai_menu()))
    turn_ctx.set_checklist([{"text": "compute_income", "status": "in_progress"}])
    assert work_tools_wait_for_plan() is False
    names = _fn_names(model_tool_menu(_openai_menu()))
    assert "create_plan" in names
    assert "compute_income" in names
    assert "query_units" in names


def test_idle_empty_and_need_file_keep_the_work_tool_menu():
    menu = _openai_menu()
    turn_ctx.reset_turn("ada")
    turn_ctx.set_eval_query("how are you")
    assert "compute_income" in _fn_names(model_tool_menu(menu))
    turn_ctx.set_eval_query("")
    assert "query_units" in _fn_names(model_tool_menu(menu))
    turn_ctx.reset_turn("nobody")
    turn_ctx.set_eval_query("whats the occupancy")
    assert work_tools_wait_for_plan() is False
    assert "query_units" in _fn_names(model_tool_menu(menu))


class _Fn:
    def __init__(self, name: str, arguments: str = "{}") -> None:
        self.name = name
        self.arguments = arguments


class _ToolCall:
    def __init__(self, name: str, arguments: str = "{}") -> None:
        self.id = "call-1"
        self.function = _Fn(name, arguments)

    def model_dump(self) -> dict:
        return {
            "id": self.id,
            "type": "function",
            "function": {"name": self.function.name, "arguments": self.function.arguments},
        }


class _Msg:
    def __init__(self, content: str | None = None, tool_calls: list | None = None) -> None:
        self.content = content
        self.tool_calls = tool_calls


class _Resp:
    def __init__(self, msg: _Msg, finish_reason: str = "stop") -> None:
        self.choices = [type("C", (), {"message": msg, "finish_reason": finish_reason})()]


def _client(create):
    class Completions:
        def create(self, **kwargs):
            return create(**kwargs)

    class Chat:
        def __init__(self) -> None:
            self.completions = Completions()

    class Client:
        def __init__(self) -> None:
            self.chat = Chat()

    return Client()


def test_openai_loop_hides_work_tools_until_create_plan_then_restores_them():
    seen: list[list[str]] = []

    class Completions:
        def __init__(self) -> None:
            self.n = 0

        def create(self, **kwargs):
            self.n += 1
            seen.append(_fn_names(kwargs.get("tools") or []))
            if self.n == 1:
                return _Resp(
                    _Msg(content="", tool_calls=[_ToolCall("create_plan", '{"tasks":"1. compute_income"}')]),
                    "tool_calls",
                )
            return _Resp(_Msg(content="done"), "stop")

    def create_plan(tasks: str = "") -> str:
        turn_ctx.set_checklist(
            [
                {"text": "compute_income", "status": "in_progress"},
                {"text": "compute_noi", "status": "pending"},
            ]
        )
        return json.dumps({"ok": True, "plan": tasks})

    _with_roll(_FOUR_TOOL)
    _run_openai_tools_loop(
        _client(Completions().create),
        "gpt-4o-mini",
        _openai_menu(),
        [{"role": "user", "content": _FOUR_TOOL}],
        {"create_plan": create_plan},
    )
    assert seen[0].count("create_plan") == 1
    assert "compute_income" not in seen[0]
    assert "compute_income" in seen[1]
    assert "query_units" in seen[1]

    seen.clear()

    def unit_count_create(**kwargs):
        seen.append(_fn_names(kwargs.get("tools") or []))
        return _Resp(_Msg("ok"))

    _with_roll("What's the unit count?")
    _run_openai_tools_loop(
        _client(unit_count_create),
        "gpt-4o-mini",
        _openai_menu(),
        [{"role": "user", "content": "What's the unit count?"}],
        {},
    )
    assert "query_units" in seen[0]
    assert "compute_income" in seen[0]


def test_strands_model_call_hides_work_tools_until_checklist():
    seen: list[list[str]] = []

    def create(**kwargs):
        seen.append(_fn_names(kwargs.get("tools") or []))
        return {"choices": []}

    _with_roll(_FOUR_TOOL)
    client = _client(create)
    assert _wrap_completions_create(client, "agent") is True
    menu = _openai_menu()
    client.chat.completions.create(model="gpt-4o-mini", tools=menu, tool_choice="auto")
    assert "create_plan" in seen[0]
    assert "compute_income" not in seen[0]
    assert "publish_memo" not in seen[0]
    assert "compute_income" in _fn_names(menu)

    turn_ctx.set_checklist([{"text": "compute_income", "status": "pending"}])
    client.chat.completions.create(model="gpt-4o-mini", tools=menu, tool_choice="auto")
    assert "compute_income" in seen[1]

    _with_roll("What's the unit count?")
    client.chat.completions.create(model="gpt-4o-mini", tools=menu, tool_choice="auto")
    assert "query_units" in seen[2]
    assert "compute_income" in seen[2]


def _income_noi_checklist() -> None:
    turn_ctx.set_checklist(
        [
            {"text": "compute_income", "status": "in_progress"},
            {"text": "compute_noi", "status": "pending"},
        ]
    )


def _route_income_and_plan(monkeypatch) -> None:
    import cre_rentroll.capabilities_client as client

    def routed(name, arguments, timeout=180.0):
        if name == "compute_income":
            return json.dumps({"ok": True, "in_place_monthly": 1000})
        if name == "compute_noi":
            return json.dumps({"ok": True, "noi": 500000})
        if name in {"create_plan", "update_plan", "update_plan_status", "reflection"}:
            from capabilities_gateway.checklist import apply_checklist

            return json.dumps(apply_checklist("deal", name, arguments or {}))
        raise RuntimeError(client.GATEWAY_REQUIRED)

    monkeypatch.setattr(client, "call_deal_tool", routed)


def _assert_status_required(body: dict, name: str, finished: str, mark: str) -> None:
    assert body["ok"] is False
    assert body["rejected"] is True
    error = body["error"]
    assert error.startswith(f"{name} cannot run yet.")
    assert "Call update_plan_status with the same items" in error
    assert f"marking {finished} [{mark}]" in error
    assert "the next [in_progress]" in error
    assert "create_plan" not in error
    bare = error.replace("update_plan_status", "")
    assert "update_plan" not in bare


def test_after_compute_income_next_work_and_score_wait_for_status(monkeypatch):
    from cre_rentroll.checklist_runtime import needs_update_plan_status

    _route_income_and_plan(monkeypatch)
    _with_roll(_FOUR_TOOL)
    _income_noi_checklist()
    ran = json.loads(TOOL_IMPLS["compute_income"]())
    assert ran.get("ok") is True
    assert [row["status"] for row in turn_ctx.checklist()] == ["in_progress", "pending"]
    assert needs_update_plan_status() == ("compute_income", "ok")

    noi = json.loads(TOOL_IMPLS["compute_noi"](operating_expenses=400_000))
    _assert_status_required(noi, "compute_noi", "compute_income", "completed")
    forwarded = json.loads(
        deal_call(
            "compute_noi",
            {"operating_expenses": 400_000},
            [_work_spec("compute_noi")],
        )
    )
    _assert_status_required(forwarded, "compute_noi", "compute_income", "completed")
    scored = json.loads(TOOL_IMPLS["score_gcr"]("In-place income is 1000."))
    _assert_status_required(scored, "score_gcr", "compute_income", "completed")

    names = _fn_names(model_tool_menu(_openai_menu()))
    assert "update_plan_status" in names
    assert "compute_noi" not in names
    assert "compute_income" not in names
    assert "score_gcr" not in names
    assert "compute_noi" in _fn_names(_openai_menu())

    seen: list[list[str]] = []

    def create(**kwargs):
        seen.append(_fn_names(kwargs.get("tools") or []))
        return _Resp(_Msg("hold"))

    _run_openai_tools_loop(
        _client(create),
        "gpt-4o-mini",
        _openai_menu(),
        [{"role": "user", "content": _FOUR_TOOL}],
        {},
    )
    assert "update_plan_status" in seen[0]
    assert "compute_noi" not in seen[0]
    assert "score_gcr" not in seen[0]

    seen.clear()

    def wrapped(**kwargs):
        seen.append(_fn_names(kwargs.get("tools") or []))
        return {"choices": []}

    client = _client(wrapped)
    assert _wrap_completions_create(client, "agent") is True
    client.chat.completions.create(model="gpt-4o-mini", tools=_openai_menu(), tool_choice="auto")
    assert "update_plan_status" in seen[0]
    assert "compute_noi" not in seen[0]
    assert "score_gcr" not in seen[0]


def test_update_plan_status_allows_compute_noi_again(monkeypatch):
    from cre_rentroll.checklist_runtime import needs_update_plan_status

    _route_income_and_plan(monkeypatch)
    _with_roll(_FOUR_TOOL)
    _income_noi_checklist()
    assert json.loads(TOOL_IMPLS["compute_income"]()).get("ok") is True
    status = TOOL_IMPLS["update_plan_status"](
        "1. [completed] compute_income\n2. [in_progress] compute_noi"
    )
    assert "Plan updated:" in status
    assert [row["status"] for row in turn_ctx.checklist()] == ["completed", "in_progress"]
    assert needs_update_plan_status() is None
    names = _fn_names(model_tool_menu(_openai_menu()))
    assert "compute_noi" in names
    assert "score_gcr" in names
    noi = json.loads(TOOL_IMPLS["compute_noi"](operating_expenses=400_000))
    assert noi.get("rejected") is not True
    assert noi.get("ok") is True
    assert "update_plan_status" not in str(noi.get("error") or "")

    _with_roll(_FOUR_TOOL)
    _income_noi_checklist()
    turn_ctx.record("compute_income", {}, {"ok": True, "in_place_monthly": 1000})
    TOOL_IMPLS["update_plan_status"](
        "1. [completed] compute_income\n2. [in_progress] compute_noi"
    )
    forwarded = json.loads(
        deal_call(
            "compute_noi",
            {"operating_expenses": 400_000},
            [_work_spec("compute_noi")],
        )
    )
    assert forwarded.get("rejected") is not True
    assert forwarded.get("ok") is True
    again = json.loads(TOOL_IMPLS["score_gcr"]("NOI is 500000."))
    _assert_status_required(again, "score_gcr", "compute_noi", "completed")


def test_unit_count_does_not_require_update_plan_status(monkeypatch):
    from cre_rentroll.checklist_runtime import needs_update_plan_status
    from cre_rentroll.schemas import EvalScores

    monkeypatch.setattr(
        "cre_rentroll.eval_service.live_judge",
        lambda *args, **kwargs: EvalScores(
            R=5, G=5, request_C=5, vault_calc_ok=True, judge="llm"
        ),
    )
    message = "What's the unit count?"
    _with_roll(message)
    assert needs_update_plan_status() is None
    local = json.loads(TOOL_IMPLS["query_units"]())
    assert local.get("rejected") is not True
    assert "update_plan_status" not in str(local.get("error") or "")
    assert turn_ctx.checklist() == []
    assert needs_update_plan_status() is None
    names = _fn_names(model_tool_menu(_openai_menu()))
    assert "query_units" in names
    assert "score_gcr" in names
    assert "compute_noi" in names
    scored = json.loads(TOOL_IMPLS["score_gcr"]("Bay View has 1 unit."))
    assert scored.get("rejected") is not True
    assert "update_plan_status" not in str(scored.get("error") or "")

    _with_roll(message)
    forwarded = json.loads(deal_call("query_units", {}, [_work_spec("query_units")]))
    assert forwarded.get("rejected") is not True
    assert needs_update_plan_status() is None


def test_create_plan_does_not_demand_immediate_status():
    from cre_rentroll.checklist_runtime import needs_update_plan_status

    _with_roll(_FOUR_TOOL)
    stored = TOOL_IMPLS["create_plan"](
        "1. [in_progress] compute_income\n2. [pending] compute_noi"
    )
    assert "initial checklist" in stored.lower()
    assert [row["status"] for row in turn_ctx.checklist()] == ["in_progress", "pending"]
    assert needs_update_plan_status() is None
    names = _fn_names(model_tool_menu(_openai_menu()))
    assert "compute_income" in names
    assert "compute_noi" in names
    assert "update_plan_status" in names
    premature = TOOL_IMPLS["update_plan_status"](
        "1. [completed] compute_income\n2. [in_progress] compute_noi"
    )
    assert "no work tool has run" in premature.lower()
    assert needs_update_plan_status() is None
    local = json.loads(TOOL_IMPLS["compute_income"]())
    assert local.get("rejected") is not True
    assert "cannot run yet" not in str(local.get("error") or "")

    _with_roll(_FOUR_TOOL)
    TOOL_IMPLS["create_plan"](
        "1. [in_progress] compute_income\n2. [pending] compute_noi"
    )
    forwarded = json.loads(deal_call("compute_income", {}, [_work_spec("compute_income")]))
    assert forwarded.get("rejected") is not True
    assert "cannot run yet" not in str(forwarded.get("error") or "")