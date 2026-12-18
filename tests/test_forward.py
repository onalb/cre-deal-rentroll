"""The deal forwarder stamps hidden fields from the tools/list schema."""

from __future__ import annotations

import json

from cre_rentroll import turn_ctx
from cre_rentroll.forward import (
    deal_call,
    model_schema,
    normalize_plan_tasks,
    stamp_arguments,
    tool_function,
)


def _units() -> dict:
    return {
        "name": "query_units",
        "description": "Vault unit counts.",
        "input_schema": {
            "type": "object",
            "properties": {
                "occupancy": {"type": "string"},
                "username": {"type": "string"},
                "as_of": {"type": "string"},
                "route": {"type": "string"},
            },
            "required": ["username"],
        },
    }


def _plan() -> dict:
    return {
        "name": "create_plan",
        "description": "Store this turn's checklist.",
        "input_schema": {
            "type": "object",
            "properties": {
                "tasks": {"type": "string"},
                "checklist": {"type": "array"},
                "last_work_tool": {"type": "string"},
                "route": {"type": "string"},
            },
        },
    }


def test_model_schema_hides_session_fields():
    shown = model_schema(_units())
    assert list(shown["properties"]) == ["occupancy", "as_of"]
    assert "required" not in shown


def test_stamp_fills_route_username_and_as_of():
    stamped = stamp_arguments(
        _units(),
        {"occupancy": "all"},
        route="deal",
        username="ada",
        as_of="2024-06-01",
    )
    assert stamped["route"] == "deal"
    assert stamped["username"] == "ada"
    assert stamped["as_of"] == "2024-06-01"
    assert stamped["occupancy"] == "all"
    assert "checklist" not in stamped


def test_stamp_attaches_the_page_session_roll():
    from cre_rentroll import turn_ctx, vault
    from cre_rentroll.schemas import CanonicalRentRoll, UnitRow

    roll = CanonicalRentRoll(
        layout="one_row",
        property_name="Chambers",
        units=[UnitRow(unit_id="1")],
    )
    spec = _units()
    spec["input_schema"]["properties"]["roll"] = {"type": "object"}
    turn_ctx.set_chat_session("visit-a")
    try:
        vault.save_roll("ada", roll)
        stamped = stamp_arguments(spec, {"occupancy": "all"}, route="deal", username="ada")
    finally:
        turn_ctx.set_chat_session(None)
    assert stamped["roll"]["property_name"] == "Chambers"
    assert "roll" not in model_schema(spec)["properties"]


def test_stamp_attaches_checklist_only_when_the_schema_has_it():
    stamped = stamp_arguments(
        _plan(),
        {"tasks": "1. query_units"},
        route="deal",
        checklist=[{"text": "query_units", "status": "pending"}],
        work={"last_work_tool": "query_units", "last_work_status": "ok", "ran_ok": ["query_units"]},
    )
    assert stamped["checklist"] == [{"text": "query_units", "status": "pending"}]
    assert stamped["last_work_tool"] == "query_units"
    assert "username" not in stamped


def test_visible_signature_omits_hidden_arguments():
    fn = tool_function(_units(), lambda name, args: "")
    params = list(fn.__signature__.parameters)
    assert params == ["occupancy", "as_of"]


def test_deal_call_stores_the_returned_checklist(monkeypatch):
    turn_ctx.reset_turn("ada")
    turn_ctx.set_eval_query("how many units")

    def fake(name, arguments, timeout=180.0):
        assert arguments["route"] == "deal"
        assert arguments["checklist"] == []
        return json.dumps(
            {
                "ok": True,
                "text": "Plan stored.",
                "checklist": [{"text": "query_units", "status": "pending"}],
                "plan": "1. query_units",
            }
        )

    monkeypatch.setattr("cre_rentroll.capabilities_client.call_deal_tool", fake)
    text = deal_call("create_plan", {"tasks": "1. query_units"}, [_plan()])
    assert text == "Plan stored."
    assert turn_ctx.checklist() == [{"text": "query_units", "status": "pending"}]


def test_deal_call_rejects_create_plan_without_work_tool_tasks():
    turn_ctx.reset_turn("ada")
    text = deal_call(
        "create_plan",
        {"property_name": "X", "ask_price": 12_000_000},
        [_plan()],
    )
    assert "tasks" in text
    assert "osm_geocode" in text
    assert turn_ctx.checklist() == []


def _status_tool() -> dict:
    return {
        "name": "update_plan_status",
        "description": "Apply checklist statuses.",
        "input_schema": {
            "type": "object",
            "properties": {
                "tasks": {"type": "string"},
                "checklist": {"type": "array"},
                "last_work_tool": {"type": "string"},
                "last_work_status": {"type": "string"},
                "ran_ok": {"type": "array"},
                "ran_error": {"type": "array"},
                "status_since_work": {"type": "boolean"},
            },
            "required": ["tasks"],
        },
    }


def test_deal_call_omits_a_lock_refusal_from_ran_error(monkeypatch):
    import cre_rentroll.capabilities_client as client

    captured: dict = {}
    real = client.call_deal_tool

    def spy(name, arguments, timeout=180.0):
        if name == "update_plan_status":
            captured.update(arguments)
        return real(name, arguments, timeout=timeout)

    monkeypatch.setattr("cre_rentroll.capabilities_client.call_deal_tool", spy)
    turn_ctx.reset_turn("ada")
    turn_ctx.set_planless("osm_geocode")
    turn_ctx.record("osm_geocode", {}, {"ok": True, "label": "Las Vegas"})
    specs = [_units(), _status_tool()]
    blocked = json.loads(deal_call("query_units", {}, specs))
    assert blocked["rejected"] is True
    turn_ctx.set_checklist(
        [
            {"text": "osm_geocode", "status": "completed"},
            {"text": "query_units", "status": "pending"},
        ]
    )
    deal_call(
        "update_plan_status",
        {"tasks": "1. [completed] osm_geocode\n2. [pending] query_units"},
        specs,
    )
    assert "query_units" not in captured["ran_error"]
    assert captured["ran_ok"] == ["osm_geocode"]
    assert captured["last_work_tool"] == "osm_geocode"
    assert captured["last_work_status"] == "ok"
    statuses = {row["text"]: row["status"] for row in turn_ctx.checklist()}
    assert statuses["query_units"] == "pending"


def test_deal_call_locks_first_work_tool_until_update_plan(monkeypatch):
    turn_ctx.reset_turn("ada")
    calls: list[str] = []

    def fake(name, arguments, timeout=180.0):
        calls.append(name)
        return json.dumps({"ok": True, "unit_count": 1})

    monkeypatch.setattr("cre_rentroll.capabilities_client.call_deal_tool", fake)
    body = json.loads(deal_call("query_units", {}, [_units()]))
    assert body.get("rejected") is not True
    assert calls == ["query_units"]
    assert turn_ctx.planless() == "query_units"
    blocked = json.loads(deal_call("web_search", {"query": "cap rates"}, [_units()]))
    assert blocked["rejected"] is True
    assert "update_plan" in blocked["error"]
    assert calls == ["query_units"]


def test_normalize_plan_tasks_strips_mcp_and_coerces_list():
    assert (
        normalize_plan_tasks(
            [
                "1. [in_progress] osm_geocode (MCP)",
                "2. [pending] query_units (MCP)",
            ]
        )
        == "1. [in_progress] osm_geocode\n2. [pending] query_units"
    )
    assert "osm_geocode" in normalize_plan_tasks(
        "1. osm_geocode (MCP), 2. query_units (tool)"
    )


def test_work_tool_response_does_not_wipe_checklist(monkeypatch):
    turn_ctx.reset_turn("ada")
    turn_ctx.set_checklist(
        [
            {"text": "query_units", "status": "in_progress"},
            {"text": "compute_cap_rate", "status": "pending"},
        ]
    )

    def fake(name, arguments, timeout=180.0):
        return json.dumps({"ok": True, "unit_count": 164, "checklist": []})

    monkeypatch.setattr("cre_rentroll.capabilities_client.call_deal_tool", fake)
    deal_call("query_units", {}, [_units()])
    assert [row["text"] for row in turn_ctx.checklist()] == [
        "query_units",
        "compute_cap_rate",
    ]


def test_agentcore_deal_call_reads_the_page_roll(monkeypatch):
    from cre_rentroll.run_events import bind, reset
    from cre_rentroll.schemas import CanonicalRentRoll, UnitRow
    from cre_rentroll.vault import save_roll

    url = "https://credealrentroll.gateway.bedrock-agentcore.us-east-1.amazonaws.com/mcp"
    monkeypatch.setenv("MCP_URL", url)
    monkeypatch.setenv("AGENTCORE_GATEWAY_URL", url)

    def boom(*_a, **_k):
        raise AssertionError("query_units must not call the AgentCore gateway")

    monkeypatch.setattr("cre_rentroll.capabilities_client.call_deal_tool", boom)
    turn_ctx.reset_turn("ada")
    turn_ctx.set_chat_session("visit-bay")
    turn_ctx.set_checklist([{"text": "query_units", "status": "in_progress"}])
    save_roll(
        "ada",
        CanonicalRentRoll(
            property_name="Bay View",
            as_of="2021-09-30",
            layout="one_row",
            units=[
                UnitRow(unit_id="1", occupancy="Occupied", in_place_rent=1000, sqft=400, mtm=True),
                UnitRow(unit_id="2", occupancy="Occupied", in_place_rent=900, sqft=500),
            ],
        ),
    )
    seen: list[dict] = []
    token = bind(seen.append)
    try:
        text = deal_call("query_units", {}, [_units()])
    finally:
        reset(token)
    body = json.loads(text)
    assert body["unit_count"] == 2
    assert body["mtm_count"] == 1
    vault_lines = [row["message"] for row in seen if row["step"] == "vault"]
    assert vault_lines
    assert "in-process" in vault_lines[0]
    assert "roll=yes" in vault_lines[0]
    assert "units=2" in vault_lines[0]


def test_prediction_question_uses_the_file_building_name(monkeypatch):
    from cre_rentroll.forward import property_label, with_session_building
    from cre_rentroll.schemas import CanonicalRentRoll, UnitRow
    from cre_rentroll.vault import save_roll

    stem = "North Court-20240101-120000 - 10"
    assert property_label(stem) == "North Court"
    rentroll = "RentRoll-North Court-20240101-120000 - 10"
    assert property_label(rentroll) == "North Court"
    titled = "North Court Rent Roll 04-20-21 (2) 10"
    assert property_label(titled) == "North Court"
    assert (
        with_session_building(
            "What's the predicted vacancy for RentRoll-North Court?",
            rentroll,
        )
        == "What's the predicted vacancy for North Court?"
    )
    assert (
        with_session_building("What occupancy do you predict?", stem)
        == "What occupancy do you predict for North Court?"
    )
    assert with_session_building("1x1 B", stem) == "1x1 B"

    monkeypatch.setenv("MCP_URL", "https://example.test/mcp")
    turn_ctx.reset_turn("ada")
    turn_ctx.set_chat_session("visit-bay")
    turn_ctx.set_planless("ask_prediction_agent")
    save_roll(
        "ada",
        CanonicalRentRoll(
            property_name=stem,
            as_of="2021-09-30",
            layout="one_row",
            units=[UnitRow(unit_id="1", occupancy="Occupied", in_place_rent=1000)],
        ),
    )
    seen: dict = {}

    def fake(name, arguments, timeout=180.0):
        seen["question"] = arguments.get("question")
        return json.dumps({"ok": True, "answer": "73%", "awaiting_followup": False})

    monkeypatch.setattr("cre_rentroll.capabilities_client.call_deal_tool", fake)
    spec = {
        "name": "ask_prediction_agent",
        "input_schema": {
            "type": "object",
            "properties": {
                "question": {"type": "string"},
                "username": {"type": "string"},
                "route": {"type": "string"},
            },
        },
    }
    try:
        deal_call("ask_prediction_agent", {"question": "What occupancy do you predict?"}, [spec])
        assert seen["question"] == "What occupancy do you predict for North Court?"
    finally:
        turn_ctx.set_chat_session(None)
