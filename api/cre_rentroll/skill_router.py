"""Pre-ReAct skill chooser. Loads only the skills the classify hop picks.

Uses short catalog blurbs (name + one-line description), not full SKILL.md.
Full markdown is fetched later via fetch_skills for the ReAct system prompt.
"""

from __future__ import annotations

import re
from typing import Any

# Deal book + predict. Vacancy's own skill is not on this menu.
SKILL_CATALOG: tuple[tuple[str, str], ...] = (
    (
        "rent-roll-abstract",
        "Current-book rent roll: unit counts, occupancy, vacant, MTM, "
        "in-place income, avg sqft, publish memo.",
    ),
    (
        "underwriting",
        "Annualize income, NOI, cap, buy/worth this deal, area/metro comps "
        "and market facts via web_search.",
    ),
    (
        "citation-policy",
        "How to cite vault spans, compute_* JSON, OSM, and search URLs.",
    ),
    (
        "rr-predict",
        "Forward occupancy, expirations, rollover, loss-to-lease, predicted "
        "vacancy, predicted income, or floor-plan vacancy probability via "
        "ask_prediction_agent.",
    ),
)

ALLOWED_SKILLS = frozenset(name for name, _ in SKILL_CATALOG)
# Safe fallback when the chooser hop fails: book skills, no predict.
FALLBACK_SKILLS = ("rent-roll-abstract", "citation-policy", "underwriting")

_CHOOSER_SYS = (
    "You pick which CRE deal-agent skills to attach for the LAST user message. "
    "Reply with a comma-separated list of skill names from the catalog only. "
    "No other words. Pick every skill that applies; there is no maximum. "
    "Pick none only if somehow nothing fits (then reply NONE). "
    "Do not invent names.\n"
    "rr-predict is for forward outlook / predicted occupancy / predicted vacancy / "
    "floor-plan vacancy probability for a named building or this property — not "
    "current-book unit counts. The building does not have to be the session rent roll. "
    "rent-roll-abstract is current-book roll figures. "
    "underwriting is NOI/cap/buy/worth/area comps. "
    "citation-policy when any book or predict skill will produce cited numbers. "
    "Locate/map-only can still take citation-policy if a map sentence will be cited; "
    "it does not need rent-roll-abstract."
)

_NAME_TOKEN = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*", re.I)


def parse_skill_names(raw: str) -> tuple[str, ...]:
    """Parse chooser output into allowlisted skill names (order preserved)."""
    text = (raw or "").strip()
    if not text:
        return ()
    upper = text.upper()
    if upper.startswith("NONE") and len(upper) <= 8:
        return ()
    found: list[str] = []
    seen: set[str] = set()
    for token in _NAME_TOKEN.findall(text.lower()):
        if token in ALLOWED_SKILLS and token not in seen:
            seen.add(token)
            found.append(token)
    return tuple(found)


def _catalog_block() -> str:
    lines = [f"- {name}: {desc}" for name, desc in SKILL_CATALOG]
    return "Skill catalog:\n" + "\n".join(lines)


def _chooser_user(
    message: str,
    history: list[dict[str, Any]] | None,
    *,
    awaiting_predict_followup: bool,
) -> str:
    bits: list[str] = []
    for row in (history or [])[-4:]:
        role = str(row.get("role") or "").strip().lower()
        content = " ".join(str(row.get("content") or "").split())
        if not content or role not in {"user", "assistant"}:
            continue
        bits.append(f"{role}: {content[:240]}")
    last = (message or "").strip()
    prior = "\n".join(bits)
    hint = ""
    if awaiting_predict_followup:
        hint = (
            "\nNote: the vacancy predictor asked a clarifying question; this "
            "user reply is likely that follow-up — include rr-predict.\n"
        )
    head = f"{_catalog_block()}\n{hint}"
    if prior:
        return (
            f"{head}\nSession (brief):\n{prior}\n\nLast user message:\n{last}\n\n"
            "Skill names:"
        )
    return f"{head}\nLast user message:\n{last}\n\nSkill names:"


def _chooser_agent_token(
    message: str,
    history: list[dict[str, Any]] | None,
    *,
    awaiting_predict_followup: bool,
) -> str:
    """Same OpenAI classify hop as scope — no tools. Tests patch this."""
    from openai import OpenAI

    from cre_rentroll.settings import openai_classify_model, openai_client_args

    client = OpenAI(**openai_client_args())
    resp = client.chat.completions.create(
        model=openai_classify_model(),
        messages=[
            {"role": "system", "content": _CHOOSER_SYS},
            {
                "role": "user",
                "content": _chooser_user(
                    message,
                    history,
                    awaiting_predict_followup=awaiting_predict_followup,
                ),
            },
        ],
        temperature=0,
        max_tokens=64,
    )
    try:
        from cre_rentroll.turn_ctx import add_llm_from_response

        add_llm_from_response("skills", resp)
    except Exception:
        pass
    return (resp.choices[0].message.content or "").strip()


def choose_skills(
    message: str,
    history: list[dict[str, Any]] | None = None,
    *,
    awaiting_predict_followup: bool = False,
) -> tuple[str, ...]:
    """Skill names to fetch for this turn. LLM chooses; Python only allowlists."""
    text = (message or "").strip()
    if not text:
        return FALLBACK_SKILLS
    try:
        raw = _chooser_agent_token(
            text,
            history,
            awaiting_predict_followup=awaiting_predict_followup,
        )
    except Exception as exc:
        err = str(exc).lower()
        if "429" in err or "rate limit" in err or "rate_limit" in err:
            raise
        return FALLBACK_SKILLS
    chosen = parse_skill_names(raw)
    if not chosen:
        return FALLBACK_SKILLS
    # Session continuity after vacancy clarifying ask — not keyword skill picking.
    if awaiting_predict_followup and "rr-predict" not in chosen:
        chosen = (*chosen, "rr-predict")
    return chosen


def filter_tools_for_skills(
    tool_names: tuple[str, ...],
    skills: tuple[str, ...],
) -> tuple[str, ...]:
    """Drop ask_prediction_agent unless rr-predict was chosen."""
    if "rr-predict" in skills:
        return tool_names
    return tuple(n for n in tool_names if n != "ask_prediction_agent")
