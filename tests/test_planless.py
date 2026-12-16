"""Keyword table for one-tool asks. The guard blocks a second distinct work
tool until update_plan seeds a checklist. The model chooses plan versus planless."""

from __future__ import annotations

import json

import pytest

from cre_rentroll import turn_ctx
from cre_rentroll.planless import (
    drop_unasked_carryover,
    off_ask_work_tool,
    single_tool_intent,
    this_roll_needs_file,
)
from cre_rentroll.tools import TOOL_IMPLS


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