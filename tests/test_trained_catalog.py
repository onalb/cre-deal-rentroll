"""The deal agent sends trained-set asks to the vacancy store."""

from __future__ import annotations

import json

from cre_rentroll.harness import run_task
from cre_rentroll.planless import off_ask_work_tool, single_tool_intent
from cre_rentroll.trained_catalog import catalog_answer, catalog_kind


def test_catalog_phrases_are_the_prediction_tool():
    assert catalog_kind("remove all properties trained") == "remove"
    assert catalog_kind("What properties are you trained on?") == "list"
    assert catalog_kind("What's the predicted vacancy for La Cordoba?") is None
    assert (
        single_tool_intent("remove all properties trained", has_vault=False)
        == "ask_prediction_agent"
    )
    assert (
        single_tool_intent("What properties are you trained on?", has_vault=True)
        == "ask_prediction_agent"
    )
    assert off_ask_work_tool("ask_prediction_agent", "remove all properties trained") is None
    assert off_ask_work_tool("ask_prediction_agent", "What properties are you trained on?") is None


def test_catalog_answer_quotes_the_store_and_does_not_invent_names(monkeypatch):
    seen: list[str] = []

    def fake(horizon_months: int = 12, question: str = "") -> str:
        seen.append(question)
        return json.dumps(
            {
                "ok": True,
                "answer": "No properties are trained yet.",
                "source": "vacancy-prediction-agent",
            }
        )

    monkeypatch.setattr("cre_rentroll.tools.ask_prediction_agent", fake)
    assert catalog_answer("What properties are you trained on?") == "No properties are trained yet."
    assert seen == ["What properties are you trained on?"]
    removed = catalog_answer("remove all properties trained")
    assert removed == "No properties are trained yet."
    assert "Chambers Hill" not in removed
    assert seen[-1] == "remove all properties trained"


def test_run_task_does_not_let_the_model_answer_the_trained_list(monkeypatch):
    def boom(*_args, **_kwargs):
        raise AssertionError("scope model must not answer the trained list")

    monkeypatch.setattr("cre_rentroll.harness.classify_scope", boom)
    monkeypatch.setattr(
        "cre_rentroll.tools.ask_prediction_agent",
        lambda horizon_months=12, question="": json.dumps(
            {"ok": True, "answer": "No properties are trained yet."}
        ),
    )
    out = run_task("analyst", "What properties are you trained on?")
    assert out.stop_reason == "trained_catalog"
    assert out.text == "No properties are trained yet."
    assert out.tools_called == ["ask_prediction_agent"]
    assert "Chambers Hill" not in out.text
    assert "La Cordoba" not in out.text
