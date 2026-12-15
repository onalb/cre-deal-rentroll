"""Checklist must survive copy_context() tool threads (AgentCore/Strands)."""

from __future__ import annotations

from contextvars import copy_context

from cre_rentroll import turn_ctx


def test_set_checklist_visible_across_copy_context():
    turn_ctx.reset_turn("ada")
    assert turn_ctx.checklist() == []

    def tool_side() -> None:
        turn_ctx.set_checklist(
            [
                {"text": "osm_geocode", "status": "in_progress"},
                {"text": "query_units", "status": "pending"},
            ]
        )

    copy_context().run(tool_side)
    assert [row["text"] for row in turn_ctx.checklist()] == [
        "osm_geocode",
        "query_units",
    ]

    def later_tool() -> list[str]:
        return [row["text"] for row in turn_ctx.checklist()]

    assert copy_context().run(later_tool) == ["osm_geocode", "query_units"]


def test_narrow_plan_tool_spec_exposes_only_tasks():
    from cre_rentroll.forward import narrow_plan_tool_spec, visible_properties

    bloated = {
        "name": "create_plan",
        "description": "plan",
        "input_schema": {
            "type": "object",
            "properties": {
                "tasks": {"type": "string"},
                "property_name": {"type": "string"},
                "ask_price": {"type": "number"},
                "checklist": {"type": "array"},
                "route": {"type": "string"},
            },
            "required": ["tasks"],
        },
    }
    narrow = narrow_plan_tool_spec(bloated)
    visible = visible_properties(narrow)
    assert list(visible) == ["tasks"]
    assert "property_name" not in visible
    assert "ask_price" not in visible
