"""Deal asks about the vacancy trained set. They go to that store, not chat memory.

Same phrases as vacancy_agent.trained_turns. The deal model has no delete tool,
and ask_prediction_agent is refused unless the message looks like a forecast,
so it was inventing both the removal and the two building names.
"""

from __future__ import annotations

import json
import re

_REMOVE_ALL = (
    "remove all properties trained",
    "remove all trained properties",
    "remove every trained property",
    "remove every property trained",
    "delete all trained properties",
    "delete all properties trained",
    "delete every trained property",
    "clear all trained properties",
    "remove all properties you are trained on",
)
_LIST = (
    "what properties are you trained on",
    "which properties are you trained on",
    "which properties are trained",
    "what are you trained on",
    "list trained properties",
    "list the trained properties",
    "which buildings are trained",
    "what buildings are you trained on",
    "which properties have you been trained on",
)


def user_line(message: str) -> str:
    text = (message or "").strip()
    text = re.split(r"\?", text, maxsplit=1)[0]
    text = re.sub(r"^(please|kindly)\s+", "", text.strip(), flags=re.I)
    text = re.sub(r"[.!,]+$", "", text).strip()
    return re.sub(r"\s+", " ", text).casefold()


def catalog_kind(message: str) -> str | None:
    """``remove`` or ``list`` when this message is about the trained set."""
    line = user_line(message)
    if not line:
        return None
    if any(phrase in line for phrase in _REMOVE_ALL):
        return "remove"
    if any(phrase in line for phrase in _LIST):
        return "list"
    return None


def catalog_answer(message: str) -> str | None:
    """Forward the raw ask to the vacancy store. None when it is not a catalog ask."""
    if catalog_kind(message) is None:
        return None
    from cre_rentroll.tools import ask_prediction_agent

    raw = ask_prediction_agent(question=(message or "").strip())
    try:
        body = json.loads(raw)
    except json.JSONDecodeError:
        return (raw or "").strip() or "No properties are trained yet."
    if not isinstance(body, dict):
        return (raw or "").strip() or "No properties are trained yet."
    if body.get("ok") is False:
        return str(body.get("error") or body.get("text") or "The trained properties could not be read.")
    answer = str(body.get("answer") or "").strip()
    return answer or "No properties are trained yet."
