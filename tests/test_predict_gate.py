"""Predict tool follows the skill chooser, not a forward-looking regex."""

from pathlib import Path

from cre_rentroll.skill_router import filter_tools_for_skills


_NAMES = ("query_units", "ask_prediction_agent", "web_search")


def test_filter_hides_predict_unless_rr_predict_skill():
    names = filter_tools_for_skills(_NAMES, ("rent-roll-abstract", "citation-policy"))
    assert "ask_prediction_agent" not in names
    assert "query_units" in names
    shown = filter_tools_for_skills(_NAMES, ("rr-predict",))
    assert "ask_prediction_agent" in shown


def test_predict_skill_does_not_name_chips():
    gateway = Path(__file__).resolve().parents[2] / "capabilities-gateway" / "skills"
    if not gateway.is_dir():
        # Sibling checkout optional in CI; skip content checks.
        return
    rr = (gateway / "rr-predict" / "SKILL.md").read_text(encoding="utf-8")
    cite = (gateway / "citation-policy" / "SKILL.md").read_text(encoding="utf-8")
    assert "chip" not in rr.lower()
    assert "complete answer for this user turn" in rr.lower()
    assert "stop react" in rr.lower()
    assert "did not write" in rr.lower()
    assert "query_units" in rr.lower()
    assert "clarifying question" in cite.lower()
    assert "occupancy_pct" in cite
    for banned in ("La Cordoba", "Bay View", "Chambers Hill", "1x1", "2x2", "80019"):
        assert banned not in rr
        assert banned not in cite
    assert "92.07" not in rr
    assert "92.07" not in cite
