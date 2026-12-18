"""Skill chooser: parse + allowlist + tool filter. LLM hop is patched."""

from __future__ import annotations

from cre_rentroll.skill_router import (
    FALLBACK_SKILLS,
    choose_skills,
    filter_tools_for_skills,
    parse_skill_names,
)


def test_chooser_prompt_sends_predicted_vacancy_to_rr_predict():
    from cre_rentroll.skill_router import _CHOOSER_SYS

    blob = _CHOOSER_SYS.lower()
    assert "predicted vacancy" in blob
    assert "named building" in blob
    assert "does not have to be the session rent roll" in blob


def test_parse_skill_names_allowlist_and_order():
    assert parse_skill_names("rent-roll-abstract, citation-policy") == (
        "rent-roll-abstract",
        "citation-policy",
    )
    assert parse_skill_names("rr-predict and underwriting please") == (
        "rr-predict",
        "underwriting",
    )
    assert parse_skill_names("NONE") == ()
    assert parse_skill_names("not-a-real-skill, rent-roll-abstract") == (
        "rent-roll-abstract",
    )


def test_filter_tools_follows_rr_predict_skill():
    names = ("query_units", "ask_prediction_agent", "web_search")
    assert "ask_prediction_agent" not in filter_tools_for_skills(
        names, ("rent-roll-abstract",)
    )
    assert "ask_prediction_agent" in filter_tools_for_skills(
        names, ("rr-predict", "citation-policy")
    )


def test_choose_skills_uses_chooser_output(monkeypatch):
    monkeypatch.setattr(
        "cre_rentroll.skill_router._chooser_agent_token",
        lambda *a, **k: "underwriting, citation-policy",
    )
    assert choose_skills("implied cap at 12m ask") == (
        "underwriting",
        "citation-policy",
    )


def test_choose_skills_fallback_on_empty_or_garbage(monkeypatch):
    monkeypatch.setattr(
        "cre_rentroll.skill_router._chooser_agent_token",
        lambda *a, **k: "NONE",
    )
    assert choose_skills("something") == FALLBACK_SKILLS
    monkeypatch.setattr(
        "cre_rentroll.skill_router._chooser_agent_token",
        lambda *a, **k: "totally-unknown",
    )
    assert choose_skills("something") == FALLBACK_SKILLS


def test_choose_skills_adds_rr_predict_on_awaiting_followup(monkeypatch):
    monkeypatch.setattr(
        "cre_rentroll.skill_router._chooser_agent_token",
        lambda *a, **k: "citation-policy",
    )
    assert choose_skills("Plan A", awaiting_predict_followup=True) == (
        "citation-policy",
        "rr-predict",
    )


def test_choose_skills_can_pick_rr_predict_without_keywords(monkeypatch):
    monkeypatch.setattr(
        "cre_rentroll.skill_router._chooser_agent_token",
        lambda *a, **k: "rr-predict, citation-policy",
    )
    # No forecast/predict regex — chooser alone attaches predict.
    assert choose_skills("what happens to leases later") == (
        "rr-predict",
        "citation-policy",
    )
