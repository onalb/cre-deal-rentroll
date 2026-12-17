"""Off-list reject, status gate, trusted NOI, vault unit-claim contradictions."""

from __future__ import annotations

import json

from cre_rentroll.checklist_runtime import (
    auto_advance_after_work,
    needs_update_plan_status,
    trusted_cap_noi,
    update_plan_status_required_error,
    work_tool_checklist_error,
)
from cre_rentroll.eval_service import vault_calc_contradiction_hits, vault_calc_ok
from cre_rentroll.schemas import CanonicalRentRoll, UnitRow
from cre_rentroll.tools import create_plan, osm_geocode, query_units, web_search
from cre_rentroll.turn_ctx import checklist, record, reset_turn


def _roll() -> CanonicalRentRoll:
    units = [
        UnitRow(unit_id=str(i), in_place_rent=1000, vacant=(i > 150))
        for i in range(1, 165)
    ]
    return CanonicalRentRoll(
        layout="one_row",
        property_name="Hill",
        units=units,
    )


def test_off_list_work_tool_is_rejected(monkeypatch):
    reset_turn("tester")
    create_plan("1. [in_progress] osm_geocode\n2. [pending] query_units")
    assert work_tool_checklist_error("web_search")
    assert "update_plan" in (work_tool_checklist_error("web_search") or "")
    assert work_tool_checklist_error("osm_geocode") is None

    def boom(*_a, **_k):
        raise AssertionError("gateway must not be called for off-list web_search")

    monkeypatch.setattr("cre_rentroll.capabilities_client.call_deal_tool", boom)
    monkeypatch.setenv("CAPABILITIES_GATEWAY_URL", "http://127.0.0.1:8010")
    out = json.loads(web_search("La Cordoba location"))
    assert out["ok"] is False
    assert out["reason"] == "off_list"


def test_work_tool_error_does_not_auto_advance_and_requires_status(monkeypatch):
    reset_turn("tester")
    create_plan(
        "1. [in_progress] osm_geocode\n2. [pending] query_units\n3. [pending] compute_cap_rate"
    )

    def fake(name, arguments, timeout=180.0):
        assert name == "osm_geocode"
        return json.dumps({"ok": False, "error": "no OSM hits"})

    monkeypatch.setattr("cre_rentroll.capabilities_client.call_deal_tool", fake)
    monkeypatch.setenv("CAPABILITIES_GATEWAY_URL", "http://127.0.0.1:8010")
    osm_geocode("nowhere")
    rows = checklist()
    assert rows[0]["status"] == "in_progress"
    assert rows[1]["status"] == "pending"
    assert rows[2]["status"] == "pending"
    assert needs_update_plan_status() == ("osm_geocode", "error")
    err = update_plan_status_required_error("query_units")
    assert err is not None
    assert "update_plan_status" in err
    assert "osm_geocode" in err
    assert "[incomplete]" in err
    assert "[in_progress]" in err
    assert "create_plan" not in err
    bare = err.replace("update_plan_status", "")
    assert "update_plan" not in bare
    auto_advance_after_work("osm_geocode", {"ok": False, "error": "no OSM hits"})
    assert checklist()[0]["status"] == "in_progress"
    assert work_tool_checklist_error("osm_geocode") is None


def test_auto_advance_does_not_write_statuses_on_success(monkeypatch):
    reset_turn("tester")
    create_plan("1. [in_progress] query_units\n2. [pending] compute_cap_rate")
    monkeypatch.setattr(
        "cre_rentroll.tools._capability",
        lambda name, arguments: json.dumps(
            {"ok": True, "unit_count": 164, "occupied_count": 151, "vacant_count": 13}
        ),
    )
    auto_advance_after_work(
        "query_units",
        {"ok": True, "unit_count": 164, "occupied_count": 151, "vacant_count": 13},
    )
    rows = checklist()
    assert rows[0]["status"] == "in_progress"
    assert rows[1]["status"] == "pending"


def test_trusted_cap_noi_requires_compute_noi_trace():
    reset_turn("tester")
    assert trusted_cap_noi(800190) is None
    record("compute_noi", {}, {"noi": 885273.0, "noi_incomplete": False})
    assert trusted_cap_noi(800190) is None
    assert trusted_cap_noi(885273) == 885273.0


def test_monthly_units_zero_contradicts_unit_count():
    roll = _roll()
    traces = [
        {
            "name": "query_units",
            "result": {
                "unit_count": 164,
                "occupied_count": 151,
                "vacant_count": 13,
                "mtm_count": 0,
                "occupancy_pct": 0.9207,
            },
        }
    ]
    draft = (
        "Here are the details for the La Cordoba property:\n"
        "- Monthly Units: 0\n"
        "- Implied Cap Rate at a $12M Ask: 6.67%."
    )
    hits = vault_calc_contradiction_hits(draft, roll, traces)
    assert hits
    assert any(h["token"] == "0" for h in hits)
    assert vault_calc_ok(draft, roll, traces) is False
    # MTM 0 next to month-to-month is fine.
    assert (
        vault_calc_ok("There are 0 month-to-month tenancies.", roll, traces) is not False
    )
