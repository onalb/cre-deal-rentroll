from pathlib import Path
from types import SimpleNamespace

from gold_eval import (
    case_prompts,
    load_cases,
    place_hit,
    resolve_xlsx,
    score_accuracy,
    score_plan,
    score_stats,
    score_tool_calls,
    summarize,
)
from gold_eval.store import load_result, save_result


def _roll(**kwargs):
    base = dict(
        unit_count=10,
        occupancy_pct=0.9,
        in_place_monthly=1000.0,
        vacant_count=1,
        mtm_count=2,
        suggested_address="100 Congress Ave, Austin, TX 78701",
    )
    base.update(kwargs)
    return SimpleNamespace(**base)


def test_packaged_roll_is_found_and_ingests():
    from cre_rentroll.ingest import ingest_bytes

    path = resolve_xlsx()
    assert path.name == "lacordoba.xlsx"
    assert path == Path(__file__).resolve().parent / "lacordoba.xlsx"
    roll = ingest_bytes("La Cordoba Rent Roll 04-20-21 (2) 164.xlsx", path.read_bytes())
    assert roll.unit_count == 164
    assert roll.avg_sqft == 835.45


def test_gold_file_has_planless_and_with_plan():
    cases = load_cases()
    assert [case["id"] for case in cases] == ["Planless", "With Plan"]
    assert cases[0]["mode"] == "planless"
    assert cases[1]["mode"] == "with_plan"


def test_case_prompts_are_the_questions_sent():
    cases = load_cases()
    prompts = case_prompts()
    assert [row["id"] for row in prompts] == [case["id"] for case in cases]
    by_id = {row["id"]: row["query"] for row in prompts}
    assert by_id["Planless"] == "What's the unit count?"
    assert by_id["With Plan"] == (
        "Give me the average unit size, the in-place monthly income, "
        "NOI with $400,000 of annual operating expenses, and the implied cap rate "
        "at a $12,000,000 ask."
    )
    planless = next(row for row in prompts if row["id"] == "Planless")
    planned = next(row for row in prompts if row["id"] == "With Plan")
    assert planless["best_calls"] == {"query_units": 1}
    assert planless["expect_plan"].startswith("No checklist")
    assert planned["best_calls"] == {
        "compute_income": 1,
        "compute_noi": 1,
        "compute_cap_rate": 1,
    }
    assert "create_plan once" in planned["expect_plan"]


def test_eval_cases_route_returns_tool_counts_and_plan():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from gold_eval.routes import router

    app = FastAPI()
    app.include_router(router)
    res = TestClient(app).get("/api/eval/cases", headers={"X-Username": "analyst2"})
    assert res.status_code == 200
    by_id = {row["id"]: row for row in res.json()}
    assert by_id["Planless"]["best_calls"] == {"query_units": 1}
    assert by_id["Planless"]["expect_plan"].startswith("No checklist")
    assert by_id["With Plan"]["best_calls"]["compute_cap_rate"] == 1
    assert "create_plan once" in by_id["With Plan"]["expect_plan"]


def test_planless_tool_budget_is_one_query_units():
    case = load_cases()[0]
    ok = score_tool_calls(case, ["query_units", "score_gcr"])
    assert ok["ok"] is True
    assert ok["used"] == 1
    assert ok["budget"] == 1
    assert ok["tools"] == [{"name": "query_units", "need": 1, "got": 1, "ok": True}]
    repeat = score_tool_calls(case, ["query_units", "query_units"])
    assert repeat["ok"] is False
    assert repeat["used"] == 2
    assert repeat["extra"] == ["query_units"]
    assert repeat["tools"][0] == {"name": "query_units", "need": 1, "got": 2, "ok": False}
    income = score_tool_calls(case, ["query_units", "compute_income"])
    assert income["extra"] == ["compute_income"]
    banned = score_tool_calls(case, ["query_units", "osm_geocode"])
    assert banned["forbidden_used"] == ["osm_geocode"]
    assert banned["extra"] == ["osm_geocode"]


def test_with_plan_budget_is_income_noi_and_cap():
    case = next(row for row in load_cases() if row["id"] == "With Plan")
    ok = score_tool_calls(
        case,
        ["compute_income", "compute_noi", "compute_cap_rate", "score_gcr"],
    )
    assert ok["ok"] is True
    assert ok["used"] == 3
    assert ok["budget"] == 3
    assert [(row["name"], row["got"], row["need"]) for row in ok["tools"]] == [
        ("compute_income", 1, 1),
        ("compute_noi", 1, 1),
        ("compute_cap_rate", 1, 1),
    ]
    extra = score_tool_calls(
        case,
        ["compute_income", "compute_noi", "compute_noi", "compute_cap_rate"],
    )
    assert extra["ok"] is False
    assert extra["extra"] == ["compute_noi"]
    units = score_tool_calls(
        case,
        ["query_units", "compute_income", "compute_noi", "compute_cap_rate"],
    )
    assert units["ok"] is False
    assert units["extra"] == ["query_units"]
    search = score_tool_calls(
        case,
        ["compute_income", "compute_noi", "compute_cap_rate", "web_search"],
    )
    assert search["forbidden_used"] == ["web_search"]


def test_planless_accuracy_is_the_unit_count():
    case = load_cases()[0]
    hit = score_accuracy(case, "The rent roll has 10 units.", _roll())
    assert hit["pass"] is True
    assert hit["gold_answer"] == "unit count 10"
    missed = score_accuracy(case, "Occupancy is 90%.", _roll())
    assert missed["pass"] is False
    assert missed["facts"][0]["hit"] is False


def test_month_to_month_is_skipped_when_the_roll_has_none():
    case = {"expect": {"from_roll": ["unit_count", "mtm_count"]}}
    scored = score_accuracy(case, "10 units.", _roll(mtm_count=0))
    assert scored["pass"] is True
    assert "month-to-month" not in {fact["label"] for fact in scored["facts"]}


def test_planless_rejects_a_checklist():
    case = load_cases()[0]
    ok = score_plan(case, ["query_units", "score_gcr"])
    assert ok["ok"] is True
    planned = score_plan(case, ["create_plan", "query_units"])
    assert planned["ok"] is False
    assert "create_plan" in planned["detail"]


def test_with_plan_requires_create_plan_before_work():
    case = next(row for row in load_cases() if row["id"] == "With Plan")
    ok = score_plan(
        case,
        [
            "create_plan",
            "query_units",
            "update_plan_status",
            "compute_income",
            "compute_noi",
            "compute_cap_rate",
        ],
    )
    assert ok["ok"] is True
    assert ok["before_work"] is True
    skipped = score_plan(case, ["query_units", "osm_geocode"])
    assert skipped["ok"] is False
    assert skipped["detail"] == "create_plan did not run."
    late = score_plan(case, ["query_units", "create_plan", "osm_geocode"])
    assert late["ok"] is False
    assert late["detail"] == "A work tool ran before create_plan."
    twice = score_plan(case, ["create_plan", "query_units", "create_plan", "osm_geocode"])
    assert twice["ok"] is False
    assert twice["detail"] == "create_plan ran 2 times."


def test_with_plan_accuracy_needs_size_income_noi_and_cap():
    case = next(row for row in load_cases() if row["id"] == "With Plan")
    roll = _roll(avg_sqft=850, in_place_monthly=100_000)
    hit = score_accuracy(
        case,
        "Average unit size is 850 sqft. In-place monthly income is $100,000. "
        "NOI is $800,000. The implied cap rate is 6.67%.",
        roll,
    )
    assert hit["pass"] is True
    assert hit["gold_answer"] == (
        "average unit size 850 · in-place monthly 100000 · NOI 800000 · implied cap 6.67%"
    )
    ratio = score_accuracy(
        case,
        "Average unit size 850, in-place monthly 100000, NOI 800000, cap 0.066667.",
        roll,
    )
    assert ratio["pass"] is True
    missed = score_accuracy(
        case,
        "Average unit size 850, in-place monthly $100,000, NOI $800,000.",
        roll,
    )
    assert missed["pass"] is False
    labels = {fact["label"]: fact["hit"] for fact in missed["facts"]}
    assert labels["implied cap"] is False
    assert labels["NOI"] is True
    assert place_hit("Nowhere in particular.", roll.suggested_address) is False


def test_summarize_counts_accuracy_and_tool_calls():
    summary = summarize(
        ["Q1"],
        {
            "Q1": [
                {"G": 5, "C": 5, "R": 5, "accuracy": True, "tools_ok": True, "plan_ok": True},
                {"G": 4, "C": 5, "R": 5, "accuracy": False, "tools_ok": False, "plan_ok": False},
            ]
        },
    )
    row = summary[0]
    assert row["runs"] == 2
    assert row["accuracy_passed"] == 1
    assert row["tool_calls_passed"] == 1
    assert row["plan_passed"] == 1
    assert row["G"]["n"] == 2


def test_saved_result_is_per_user_and_replaced(monkeypatch):
    saved: dict[tuple[str, str], dict] = {}

    def put(username, sk, attrs):
        saved[(username, sk)] = dict(attrs)

    def get(username, sk):
        return saved.get((username, sk))

    monkeypatch.setattr("cre_rentroll.dynamo.put_item", put)
    monkeypatch.setattr("cre_rentroll.dynamo.get_item", get)
    save_result(
        "ada",
        runs=1,
        status="Finished",
        summary=[{"id": "Q1"}],
        log=[{"case": "Q1", "run": 1, "summary": {"id": "Q1"}}],
    )
    save_result(
        "ada",
        runs=3,
        status="Finished",
        summary=[{"id": "Q1"}, {"id": "Multi-1"}],
        log=[{"case": "Multi-1", "run": 1, "G": 5}],
    )
    save_result(
        "bob",
        runs=1,
        status="Finished",
        summary=[{"id": "Q1"}],
        log=[{"case": "Q1", "run": 1}],
    )
    ada = load_result("ada")
    assert ada is not None
    assert ada["runs"] == 3
    assert [row["id"] for row in ada["summary"]] == ["Q1", "Multi-1"]
    assert ada["log"] == [{"case": "Multi-1", "run": 1, "G": 5}]
    assert load_result("bob")["log"][0]["case"] == "Q1"
    assert load_result("cara") is None


def test_score_stats_one_run_has_zero_stdev():
    stats = score_stats([4])
    assert stats["n"] == 1
    assert stats["mean"] == 4
    assert stats["stdev"] == 0
    empty = score_stats([None, None])
    assert empty["n"] == 0
    assert empty["mean"] is None
