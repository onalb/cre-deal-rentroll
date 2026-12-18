from __future__ import annotations

import uuid
from typing import Any

from cre_rentroll import reflect, turn_ctx, vault
from cre_rentroll.agents import DEAL, Inventory, RateLimitedError, RATE_LIMIT_TEXT, is_rate_limited, run_agent
from cre_rentroll.skill_router import choose_skills, filter_tools_for_skills
from cre_rentroll.settings import openai_api_key
from cre_rentroll.eval_service import cited_locate_map_draft, format_eval_log, gate
from cre_rentroll.ingest import ack_text, as_of_from_message, ingest_bytes
from cre_rentroll.memory import facts_prompt, generate_from_roll
from cre_rentroll.planless import drop_unasked_carryover, this_roll_needs_file
from cre_rentroll.schemas import CanonicalRentRoll, ChatOutcome, EvalScores
from cre_rentroll.present import (
    answer_prose,
    is_operator_leak,
    last_scored_prose,
    quoted_prediction_clarification,
    scope_fail_chat,
    strip_operator_echo,
    user_visible,
)
from cre_rentroll.scope import NEED_FILE_TEXT, classify_scope
from cre_rentroll.run_events import emit, emit_stop_and_summary, emit_versions


def inventory_for(_message: str) -> list[Inventory]:
    """Book menu: one agent, all tools. Intent is create_plan, not this picker."""
    return [DEAL]


def inventories_from_intent(_intent: str) -> list[Inventory]:
    """One book agent — never used to pick a specialist."""
    return [DEAL]


def decompose(message: str, inventories: list[Inventory] | None = None) -> list[tuple[Inventory, str]]:
    """One book agent; create_plan / update_plan / update_plan_status inside Strands is the plan."""
    inv = (inventories or [DEAL])[0]
    return [(inv, message)]


# Start one Strands run and return the draft text.
def _invoke_react(inv: Inventory, prompt: str, facts: str) -> str:
    """One Strands run_agent. Empty drafts go to eval as-is."""
    from cre_rentroll.agentcore_platform import note_harness_react

    note_harness_react()
    emit("llm", "Harness starting ReAct (LLM)")
    before_agent = turn_ctx.llm_call_kinds().count("agent")
    # RUN Cycle Strands: STEP 4: Hand the prompt to the Strands agent.
    draft = run_agent(prompt, inv, facts)
    turn_ctx.add_llm_if_unchanged("agent", before_agent)
    emit(
        "llm",
        f"Harness finished ReAct — {len(draft or '')} characters (LLM)",
    )
    emit("draft", _draft_log("agent draft", draft), llm=True)
    return draft


def compact(text: str, limit: int = 8000) -> str:
    """Compact tool-ish payloads before summarization. Never FIFO the system prompt."""
    if len(text) <= limit:
        return text
    return text[: limit // 2] + "\n…[compacted]…\n" + text[-limit // 2 :]


SESSION_PROMPT_LIMIT = 8000
_SESSION_FOLLOW = (
    "Answer the last User message. Prior User/Assistant turns are this session's "
    "chat memory — use them for CRE follow-ups, pronouns, and 'the same as…'. "
    "The last User message wins: if they correct where this property is (wrong "
    "country or place, search the map again), that is still this deal's locate — "
    "web_search then osm_geocode using ingested roll FACT# (property_name, "
    "unit_count, as_of, address_hint) constrained by what they just said, not "
    "the previous OSM town. Never invent a street. When a rent roll is already "
    "in this session, never the need-file sentence for locate/map/country-correction "
    "follow-ups or because they said they already attached the file. "
    "Do not ignore the last message to re-dump an earlier occupancy or count answer. "
    "Do not re-run earlier map / MTM / income / NOI / cap tools just because those "
    "asks sit in session memory. Plan only the work THIS last message needs. "
    "If that last message is talking to the agent as a person or idle chat "
    "(identity, greetings, the agent's name, chitchat): no tools "
    "and no score_gcr; use the system-prompt refuse sentence. "
    "Idle weekend weather is OOS; facts about the property's area or market stay in scope. "
    "12-month occupancy / expirations / MTM waterfall / predicted occupancy / "
    "predicted vacancy for a named building → "
    "ask_prediction_agent (not query_units). "
)

_PLAN_MANDATE = (
    "In-scope (this property, the rent roll, the deal, or the area/market it sits in): "
    "you decide the first tool. If one work tool answers the whole last message, "
    "call that work tool, then score_gcr — do not call create_plan. "
    "If several work tools are needed, the first tool is create_plan. "
    "One numbered line per needed work tool — not per comma in the user sentence. "
    "A one-item list is fine when that one tool answers the whole last message "
    "(this-deal occupancy only → query_units; map-only → osm_geocode; a definition of "
    "a CRE term → web_search; average property "
    "value in that area / metro / comps / "
    "area/market facts → web_search; zip/city in the message is enough; in that area "
    "uses last geocode/address_hint; one web_search). "
    "Average unit size with in-place income, NOI, and an implied cap rate is "
    "compute_income, compute_noi, and compute_cap_rate. Do not add query_units. "
    "Average unit size on that ask is avg_sqft on the compute_income JSON. "
    "Only if THIS last message asks for map AND month-to-month AND cap: list "
    "osm_geocode, query_units, and compute_cap_rate. Never copy that three-item list "
    "onto a definition, occupancy-only, or other ask. Never osm_geocode / "
    "compute_cap_rate / compute_noi unless THIS last message asked. "
    "If you must call a work tool that is not on the checklist, update_plan with the missing items "
    "FIRST, then that tool. "
    "A second work tool only if THIS last message asks for it. "
    "A prior turn's ask price, cap rate, map pin, or NOI is not this message — "
    "do not call update_plan to add it. "
)


_OOS_FOLLOW = (
    "The last User message is out of scope. Reply with one short, friendly "
    "sentence in your own words — this agent answers questions about the "
    "property, the deal, or the area it sits in, not personal chat. Do not "
    "mention tools, plans, checklists, or create_plan. Do not copy a canned line."
)


def _session_follow(*, cre_ask: bool = True) -> str:
    """In-scope turns tell the model to choose one work tool or create_plan."""
    if not cre_ask:
        return _OOS_FOLLOW
    return _SESSION_FOLLOW + _PLAN_MANDATE


def session_prompt(
    message: str,
    history: list[dict[str, Any]] | None = None,
    planless: str | None = None,
    *,
    cre_ask: bool = True,
) -> str:
    """Stuff this page session's user+assistant turns into the ReAct user prompt.

    The transcript lives in process memory for the page session id. A refresh
    starts a new id. Newest prior turns are kept if the transcript would exceed the limit.
    The current user line is never dropped.
    """
    del planless
    current = f"User: {(message or '').strip()}\n\n{_session_follow(cre_ask=cre_ask)}"
    prior: list[str] = []
    for row in history or []:
        role = str(row.get("role") or "").strip().lower()
        content = str(row.get("content") or "").strip()
        if not content or role not in {"user", "assistant"}:
            continue
        label = "User" if role == "user" else "Assistant"
        prior.append(f"{label}: {content}")
    budget = SESSION_PROMPT_LIMIT - len(current) - 48
    kept: list[str] = []
    for line in reversed(prior):
        extra = 2 if kept else 0
        if budget >= 0 and sum(len(x) for x in kept) + len(line) + extra > budget:
            break
        kept.append(line)
    kept.reverse()
    omitted = len(prior) - len(kept)
    prefix = f"[earlier session turns omitted: {omitted}]\n\n" if omitted else ""
    body = "\n\n".join(kept)
    if body:
        text = f"{prefix}{body}\n\n{current}"
    else:
        text = f"{prefix}{current}" if prefix else current
    while kept and len(text) > SESSION_PROMPT_LIMIT:
        kept.pop(0)
        omitted += 1
        prefix = f"[earlier session turns omitted: {omitted}]\n\n"
        body = "\n\n".join(kept)
        text = f"{prefix}{body}\n\n{current}" if body else f"{prefix}{current}"
    return text


def measure_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def ingest_attachment(
    username: str,
    filename: str,
    raw: bytes,
    *,
    persist: bool = True,
    session_id: str = "",
) -> ChatOutcome:
    sid = (session_id or turn_ctx.chat_session() or "").strip()
    turn_ctx.set_chat_session(sid)
    roll = ingest_bytes(filename, raw)
    vault.save_roll(username, roll)
    generate_from_roll(username, roll)
    text = ack_text(roll)
    if persist:
        # File-only submit: the ingest pair is the whole exchange.
        # When a question rides along, main.py passes persist=False and the
        # ack is merged into run_task's single answer message instead.
        from cre_rentroll.chat_memory import load as load_chat
        from cre_rentroll.chat_memory import save as save_chat

        messages = load_chat(sid, username=username)
        messages += [
            {"role": "user", "content": f"[attached {filename}]"},
            {"role": "assistant", "content": text, "kind": "ingest_ack"},
        ]
        save_chat(sid, messages, username=username)
    emit(
        "ingest",
        f"{roll.property_name or filename}, {roll.unit_count} units, parser={roll.layout}",
        unit_count=roll.unit_count,
        layout=roll.layout,
        geo_confidence=roll.geo_confidence,
    )
    return ChatOutcome(
        kind="ingest_ack",
        text=text,
        stop_reason="ingest",
        ingest={
            "property_name": roll.property_name,
            "unit_count": roll.unit_count,
            "as_of": roll.as_of,
            "geo_confidence": roll.geo_confidence,
            "layout": roll.layout,
        },
    )


# Scope the message, build the prompt, run ReAct, and return the chat outcome.
def run_task(
    username: str,
    message: str,
    *,
    has_attachment: bool = False,
    skip_scope: bool = False,
    persist_as: str | None = None,
    ack_prefix: str = "",
    session_id: str = "",
) -> ChatOutcome:
    from cre_rentroll.agentcore_client import invoke_run_task, should_invoke_remote
    from cre_rentroll.trained_catalog import catalog_answer, catalog_kind

    # Removal and the trained-property list are the vacancy fit store.
    # Answer them before the scope model, which has no delete tool and was
    # filling both turns from chat memory.
    if catalog_kind(message):
        turn_ctx.set_chat_session(session_id)
        traces = turn_ctx.reset_turn(username)
        turn_ctx.set_eval_query(user_visible(message))
        text = catalog_answer(message) or "No properties are trained yet."
        outcome = ChatOutcome(
            kind="answer",
            text=text,
            stop_reason="trained_catalog",
            tools_called=["ask_prediction_agent"],
        )
        from cre_rentroll.chat_memory import load as load_chat

        _persist(
            username,
            load_chat(turn_ctx.chat_session(), username=username),
            user_visible(message),
            outcome,
            "",
            traces,
            record_trace=False,
        )
        return outcome

    turn_ctx.set_chat_session(session_id)
    if should_invoke_remote() and not skip_scope:
        # The agent runs in another process. The page reads this process's
        # transcript, so the returned turn has to be saved here too.
        turn_ctx.set_ack_prefix(ack_prefix)
        outcome = invoke_run_task(
            username,
            message,
            has_attachment=has_attachment,
            ack_prefix=ack_prefix,
            session_id=turn_ctx.chat_session(),
        )
        from cre_rentroll.chat_memory import load as load_chat

        _persist(
            username,
            load_chat(turn_ctx.chat_session(), username=username),
            persist_as or user_visible(message),
            outcome,
            "",
            [],
            record_trace=False,
        )
        return outcome
    _ = has_attachment
    run_id = str(uuid.uuid4())[:8]
    shown_user = persist_as or user_visible(message)
    llm_user = shown_user
    from cre_rentroll.mcp_gateway import reset_menu

    reset_menu()
    traces = turn_ctx.reset_turn(username, keep_run=skip_scope)
    turn_ctx.set_run_id(run_id)
    turn_ctx.set_ack_prefix(ack_prefix)
    emit_versions()
    asked_line = " ".join(shown_user.split())
    if asked_line:
        emit("query", asked_line)
    asked = as_of_from_message(shown_user)
    turn_ctx.set_asked_as_of(asked)
    turn_ctx.set_eval_query(shown_user)
    from cre_rentroll.chat_memory import load as load_chat

    messages = load_chat(turn_ctx.chat_session(), username=username)
    roll = vault.load_roll(username)
    has_vault = roll is not None
    from cre_rentroll.predict_followup import (
        is_followup_reply,
        session_awaiting_followup,
    )

    predict_followup = bool(
        username
        and session_awaiting_followup(username)
        and is_followup_reply(shown_user)
    )
    # A plan/variant pick after the vacancy agent asked is still this deal —
    # do not send a one-token reply ("0", "1x1") through the OOS hop.
    if predict_followup:
        cre_ask = True
    else:
        # Tool-less agent hop (IN_SCOPE vs OOS). Python does not lexicon-match CRE.
        try:
            cre_ask = classify_scope(shown_user, messages)
        except Exception as exc:
            if is_rate_limited(exc):
                emit_stop_and_summary(
                    "OpenAI rate limited (429)",
                    traces=traces,
                    retry_n=turn_ctx.retry_count(),
                    token_text=shown_user,
                    started=turn_ctx.run_started(),
                )
                outcome = ChatOutcome(
                    kind="error",
                    text=RATE_LIMIT_TEXT,
                    stop_reason="openai_rate_limited",
                )
                _persist(username, messages, shown_user, outcome, run_id, traces)
                return outcome
            cre_ask = False
        emit(
            "llm",
            f"scope hop (no tools) → {'IN_SCOPE' if cre_ask else 'OOS'} (LLM)",
            llm=True,
        )

    if cre_ask and this_roll_needs_file(shown_user, has_vault=has_vault):
        emit(
            "inventory",
            "no tools (need rent-roll file)",
            inventories=[],
        )
        return _scope_need_file(
            username, messages, shown_user, traces, run_id, text=NEED_FILE_TEXT
        )

    if cre_ask:
        try:
            from cre_rentroll.agentcore_platform import begin_turn

            begin_turn(username)
        except Exception:
            pass
        from cre_rentroll.mcp_gateway import list_tool_specs, mcp_url

        gateway_specs: tuple[dict, ...] = ()
        if mcp_url():
            # Gateway-driven menu: tools/list is the menu. cre_ping is not a
            # model tool. score_gcr stays local and is added beside the list.
            specs = [
                spec
                # PRE-RUN: Get tools list from the gateway. (tool definition)
                for spec in list_tool_specs()
                if spec.get("name") and spec["name"] != "cre_ping"
            ]
            gateway_specs = tuple(specs)
            names = tuple(str(spec["name"]) for spec in specs)
            if "score_gcr" not in names:
                names = (*names, "score_gcr")
        else:
            # No gateway configured: there is no local tool menu.
            names = ()
        # Skill hop: short catalog blurbs → which SKILL.md bodies to attach.
        try:
            skills = choose_skills(
                shown_user,
                messages,
                awaiting_predict_followup=predict_followup,
            )
        except Exception as exc:
            if is_rate_limited(exc):
                emit_stop_and_summary(
                    "OpenAI rate limited (429)",
                    traces=traces,
                    retry_n=turn_ctx.retry_count(),
                    token_text=shown_user,
                    started=turn_ctx.run_started(),
                )
                outcome = ChatOutcome(
                    kind="error",
                    text=RATE_LIMIT_TEXT,
                    stop_reason="openai_rate_limited",
                )
                _persist(username, messages, shown_user, outcome, run_id, traces)
                return outcome
            from cre_rentroll.skill_router import FALLBACK_SKILLS

            skills = FALLBACK_SKILLS
        emit(
            "llm",
            f"skill hop → {', '.join(skills) if skills else '(none)'} (LLM)",
            llm=True,
        )
        names = filter_tools_for_skills(names, skills)
        if predict_followup:
            from cre_rentroll.planless import without_create_plan

            names = tuple(without_create_plan(names))
            gateway_specs = tuple(without_create_plan(gateway_specs))
        inv = Inventory(DEAL.name, names, skills, specs=gateway_specs)
    else:
        # Prompt-only OOS was ignored by ReAct (always create_plan / web_search).
        # Offer no tools, skills, Gateway, or Memory so chitchat cannot MCP.
        inv = Inventory(DEAL.name, (), ())
    subgoals = decompose(message, [inv])
    turn_ctx.set_plan([inv.name], list(inv.skills))
    predict_on = cre_ask and "rr-predict" in inv.skills
    if not cre_ask:
        inventory_line = "no tools (non-CRE ask)"
    else:
        label = "full tool menu (book, predict)" if predict_on else "full tool menu (book)"
        listed = ", ".join(inv.tool_names)
        inventory_line = f"{label}: {listed}" if listed else label
    emit(
        "inventory",
        inventory_line,
        inventories=[inv.name],
    )
    if inv.skills:
        emit("skills", f"attached {', '.join(inv.skills)}", skills=list(inv.skills))
    if cre_ask:
        facts = _facts_for_agent(username, has_vault)
    elif has_vault:
        # Keep VAULT HAS in the prompt so OOS idle-chat cannot copy NEED_FILE_TEXT.
        facts = "VAULT HAS a rent roll for this session.\n"
    else:
        facts = ""
    _emit_llm_memory_context(facts, messages)
    drafts: list[str] = []
    tools_called: list[str] = []

    if not openai_api_key():
        emit("stop", "OPENAI_API_KEY missing")
        text = scope_fail_chat("missing key")
        outcome = ChatOutcome(kind="error", text=text, stop_reason="missing_openai_key")
        _persist(username, messages, shown_user, outcome, run_id, traces)
        return outcome

    for book_inv, _sub in subgoals:
        prompt = session_prompt(llm_user, messages, cre_ask=cre_ask)
        try:
            # RUN Cycle Strands: STEP 3: Call the agent and return its draft text.
            draft = _invoke_react(book_inv, prompt, facts)
        except RateLimitedError as exc:
            quoted = quoted_prediction_clarification(traces)
            emit_stop_and_summary(
                "OpenAI rate limited (429)",
                traces=traces,
                retry_n=turn_ctx.retry_count(),
                token_text=shown_user,
                skills=turn_ctx.plan_skills(),
                started=turn_ctx.run_started(),
            )
            outcome = ChatOutcome(
                kind="warning" if quoted else "error",
                text=quoted or str(exc) or RATE_LIMIT_TEXT,
                stop_reason="openai_rate_limited" if not quoted else "predict_clarify",
                tools_called=list(dict.fromkeys(tools_called)),
            )
            _persist(username, messages, shown_user, outcome, run_id, traces)
            return outcome
        except Exception as exc:
            if is_rate_limited(exc):
                quoted = quoted_prediction_clarification(traces)
                outcome = ChatOutcome(
                    kind="warning" if quoted else "error",
                    text=quoted or RATE_LIMIT_TEXT,
                    stop_reason="openai_rate_limited" if not quoted else "predict_clarify",
                    tools_called=list(dict.fromkeys(tools_called)),
                )
                _persist(username, messages, shown_user, outcome, run_id, traces)
                return outcome
            note = reflect.on_tool_error("agent", str(exc))
            emit("error", note)
            if "replan" in note.lower():
                emit("replan", note)
            draft = f"{note}\n{exc}"
        drafts.append(draft)
        tools_called.extend(t["name"] for t in traces)
        if cre_ask:
            _emit_if_reused_memory(draft, traces, facts, messages)

    raw_draft = "\n\n".join(drafts)
    tools_called.extend(t["name"] for t in traces)

    if not cre_ask:
        shown = strip_operator_echo(answer_prose(raw_draft))
        if not _oos_usable(shown, shown_user):
            try:
                raw_draft = _invoke_react(
                    inv,
                    session_prompt(llm_user, messages, cre_ask=False),
                    facts,
                )
            except RateLimitedError as exc:
                shown = str(exc) or RATE_LIMIT_TEXT
            except Exception as exc:
                if is_rate_limited(exc):
                    shown = RATE_LIMIT_TEXT
                else:
                    shown = strip_operator_echo(answer_prose(str(exc)))
            else:
                shown = strip_operator_echo(answer_prose(raw_draft))
        return _oos_chat(
            username, messages, shown_user, traces, run_id, text=shown
        )

    draft_text = drop_unasked_carryover(
        _user_facing_draft(raw_draft, traces),
        shown_user,
    )

    if _vault_need_file_hit(traces):
        return _scope_need_file(
            username, messages, shown_user, traces, run_id, text=draft_text
        )

    _ensure_score_gcr(draft_text)
    tools_called.extend(t["name"] for t in traces)

    return _eval_and_stop(
        username, message, draft_text, roll, traces, tools_called, run_id, messages,
        persist_as=shown_user,
    )


def _user_facing_draft(draft: str, traces: list[dict[str, Any]]) -> str:
    """Do not show ReAct operator hints / checklists / score_gcr JSON as the answer."""
    quoted = quoted_prediction_clarification(traces)
    if quoted:
        return quoted
    prose = answer_prose(draft)
    cleaned = strip_operator_echo(prose)
    if cleaned and not is_operator_leak(cleaned):
        return cleaned
    if (prose or "").strip() and not is_operator_leak(prose):
        return prose
    recovered = last_scored_prose(traces)
    if recovered:
        return recovered
    if not (prose or "").strip():
        return ""
    stored = turn_ctx.eval_scores()
    if stored is not None and getattr(stored, "judge", None) in {"empty", "not_run"}:
        turn_ctx.set_eval_scores(None)
    # Do not canned-answer a rent-roll definition. Model prose or this fallback.
    return (
        "I could not finish that answer this turn. "
        "Please send the question again."
    )


def _ensure_score_gcr(draft: str) -> None:
    """If ReAct stopped with prose and never called score_gcr, run that tool once."""
    from cre_rentroll.tools import score_gcr

    prose = strip_operator_echo(answer_prose(draft))
    if not (prose or "").strip() or is_operator_leak(prose):
        return
    if turn_ctx.eval_scores() is not None:
        return
    emit(
        "react",
        "score_gcr — required last tool after text-only stop (not a silent Python judge)",
        tools=["score_gcr"],
    )
    score_gcr(prose)


_CANNED_FINISH = (
    "I could not finish that answer this turn. "
    "Please send the question again."
)


def _last_tool_error(traces: list[dict[str, Any]]) -> str:
    """Last failed work-tool error that is safe to show in the chat bubble."""
    for row in reversed(traces or []):
        result = row.get("result")
        if not isinstance(result, dict) or result.get("ok") is not False:
            continue
        err = " ".join(str(result.get("error") or "").split())
        if not err or is_operator_leak(err):
            continue
        low = err.lower()
        if (
            "traceback" in low
            or "call update_plan" in low
            or low.startswith("planless turn")
            or low.startswith("the last user message did not ask")
        ):
            continue
        if len(err) > 400:
            err = err[:400].rstrip() + "…"
        return err
    return ""


def _failure_bubble(
    draft: str, traces: list[dict[str, Any]], scores: EvalScores
) -> str:
    """Why this turn failed, when a tool said so. Empty keeps the canned line.

    A judge that scored the draft (low G/C, off-topic) still hides that draft.
    A tool failure with no score shows the model's explanation, or the tool error.
    """
    if (scores.judge or "") == "llm":
        return ""
    tool_err = _last_tool_error(traces)
    if not tool_err:
        return ""
    explanation = strip_operator_echo(answer_prose(draft))
    low = (explanation or "").lower()
    canned = "i could not finish that answer this turn" in low or (
        "i could not produce a rent-roll answer this turn" in low
    )
    if explanation and not canned and not is_operator_leak(explanation):
        return explanation
    return tool_err


def _eval_and_stop(
    username: str,
    message: str,
    draft: str,
    roll: CanonicalRentRoll | None,
    traces: list[dict[str, Any]],
    tools_called: list[str],
    run_id: str,
    messages: list[dict[str, Any]],
    *,
    persist_as: str | None = None,
) -> ChatOutcome:
    asked_as_of = as_of_from_message(persist_as or message)
    emit("draft", _draft_log("Draft before eval", draft, as_of=asked_as_of))
    stored = turn_ctx.eval_scores()
    if stored is not None:
        scores = stored
        decision = gate(scores)
    else:
        scores = EvalScores(judge="not_run")
        decision = "error"
    uniq = list(dict.fromkeys(tools_called))
    judge = scores.judge or "not_run"
    eval_msg = format_eval_log(scores, decision)

    emit(
        "eval",
        eval_msg,
        llm=judge == "llm",
        G=scores.G,
        request_C=scores.request_C,
        R=scores.R,
        vault_calc_ok=scores.vault_calc_ok,
        judge=judge,
        gate=decision,
    )
    prose = _user_facing_draft(draft, traces)
    empty = not (prose or "").strip()
    if empty or is_operator_leak(prose):
        show = (
            "I could not produce a rent-roll answer this turn. "
            "Please send the question again."
        )
    else:
        show = prose
    query_text = persist_as or message or ""
    why = (scores.reason or "").lower()
    offtopic = "off-topic" in why or "not a rent-roll" in why
    if (
        decision == "error"
        and scores.judge == "llm"
        and offtopic
        and cited_locate_map_draft(query_text, show, traces)
    ):
        decision = "show"
    if decision == "error" and quoted_prediction_clarification(traces) and not empty:
        decision = "show"
        show = prose
    if decision == "error":
        stop = "eval_error"
        kind = "error"
        # A scored G/C/R fail stays canned. A tool failure shows its reason.
        show = _failure_bubble(draft, traces, scores) or _CANNED_FINISH
    elif decision == "warn":
        kind = "warning"
        stop = "eval_warn"
    else:
        kind = "answer"
        stop = "eval_ok"

    outcome = ChatOutcome(
        kind=kind,  # type: ignore[arg-type]
        text=show,
        eval=scores,
        stop_reason=stop,
        tools_called=uniq,
    )
    emit_stop_and_summary(
        stop,
        traces=traces,
        retry_n=turn_ctx.retry_count(),
        scores=scores,
        token_text=(persist_as or message or "") + (draft or "") + (show or ""),
        skills=turn_ctx.plan_skills(),
        started=turn_ctx.run_started(),
    )
    _persist(username, messages, persist_as or user_visible(message), outcome, run_id, traces)
    return outcome


def _persist(
    username: str,
    messages: list[dict[str, Any]],
    user_text: str,
    outcome: ChatOutcome,
    run_id: str,
    traces: list[dict[str, Any]],
    *,
    agentcore_boxes: bool = True,
    record_trace: bool = True,
) -> None:
    ack = (turn_ctx.ack_prefix() or "").strip()
    answer = (outcome.text or "").strip()
    if ack and ack not in answer:
        # One submit with file + question → one user turn and one assistant
        # turn: the ingest ack rides on top of the answer.
        answer = f"{ack}\n\n{answer}" if answer else ack
    messages = messages + [
        {"role": "user", "content": user_text},
        {"role": "assistant", "content": answer[:4000], "kind": outcome.kind},
    ]
    from cre_rentroll.chat_memory import save as save_chat

    save_chat(turn_ctx.chat_session(), messages, username=username)
    if not record_trace:
        return
    if agentcore_boxes:
        try:
            from cre_rentroll.agentcore_platform import end_turn

            end_turn(
                username,
                user_text=user_text,
                assistant_text=answer,
                traces=traces,
                scores=outcome.eval.model_dump() if outcome.eval else None,
            )
        except Exception:
            pass
    _ = measure_tokens(outcome.text)
    _ = traces


def _emit_llm_memory_context(facts: str, history: list[dict[str, Any]] | None) -> None:
    """Show the compact Run Log what Python stuffed in *before* Strands chose tools."""
    prior = 0
    for row in history or []:
        role = str(row.get("role") or "").strip().lower()
        if role in {"user", "assistant"} and str(row.get("content") or "").strip():
            prior += 1
    blob = " ".join((facts or "").split())
    if len(blob) > 900:
        blob = blob[:899] + "…"
    emit(
        "memory_context",
        f"LLM facts block ({prior} prior chat turns also in session_prompt): {blob or '(empty)'}",
    )


def _emit_if_reused_memory(
    draft: str,
    traces: list[dict[str, Any]],
    facts: str,
    history: list[dict[str, Any]] | None,
) -> None:
    """Heuristic: Python cannot read a hidden LLM thought. Log when vault tools were skipped."""
    names = {str(t.get("name") or "") for t in traces}
    if names & {
        "query_units",
        "compute_income",
        "compute_noi",
        "compute_cap_rate",
        "ask_prediction_agent",
    }:
        return
    low = (draft or "").lower()
    if not any(w in low for w in ("vacant", "occupanc", "in-place", "unit")):
        return
    emit(
        "memory_reuse",
        "No vault MCP tool this turn, but the draft used roll numbers. "
        "Python always auto-retrieves AgentCore Memory + this session's facts and prior chat; "
        "it does not regex the question. The LLM skipped query_units — it already had those values in context.",
    )


def _facts_for_agent(username: str, has_vault: bool) -> str:
    facts = facts_prompt(username)
    if has_vault:
        return (
            "VAULT HAS a rent roll for this session. Use vault MCP tools for numbers.\n"
            "FACT# in_place_monthly is occupied-only (same as compute_income.in_place_monthly). "
            "It is not 100% occupancy / all-units-occupied income. "
            "Locate / map / last-pin country or place correction: never the need-file "
            "sentence; last User message wins — web_search then osm_geocode from FACT# "
            "property_name, unit_count, as_of, address_hint constrained by what they "
            "said, not the previous OSM town.\n" + facts
        )
    return (
        "VAULT EMPTY: no rent roll is ingested for this session. "
        "Occupancy / income / units on THIS roll still use the need-file sentence "
        "when this session has no street yet — do not call query_units / compute_*. "
        "Average property value in that area / metro / comps / area/market facts "
        "(demographics, hazards, comps): web_search using the "
        "last map/geocode/address_hint or a street already in this session, or a "
        "zip/city in the message; never the need-file sentence. "
        "'In that area' uses last geocode/address_hint. Python does not write a canned "
        "area/market figure. Locate / map with a street already in session: "
        "osm_geocode, do not ask for a spreadsheet.\n" + facts
    )


def _vault_need_file_hit(traces: list[dict[str, Any]]) -> bool:
    from cre_rentroll.tools import VAULT_TOOL_NAMES

    for row in traces:
        if row.get("name") not in VAULT_TOOL_NAMES:
            continue
        result = row.get("result") or {}
        if isinstance(result, dict) and result.get("need_file"):
            return True
    return False


def _oos_usable(text: str, asked: str) -> bool:
    """True when OOS draft is a real user sentence, not planner leak or an echo."""
    shown = strip_operator_echo(answer_prose(text))
    if not (shown or "").strip() or is_operator_leak(shown):
        return False
    if shown.strip().lower() == (asked or "").strip().lower():
        return False
    return True


def _oos_chat(
    username: str,
    messages: list[dict[str, Any]],
    shown_user: str,
    traces: list[dict[str, Any]],
    run_id: str,
    *,
    text: str,
) -> ChatOutcome:
    """Keep the model wording. Do not swap in a canned refuse or run score_gcr / MCP."""
    shown = strip_operator_echo(answer_prose(text))
    if is_operator_leak(shown) or shown.strip().lower() == (shown_user or "").strip().lower():
        shown = ""
    scores = EvalScores(judge="not_run")
    emit_stop_and_summary(
        "out of scope",
        traces=traces,
        retry_n=turn_ctx.retry_count(),
        scores=None,
        token_text=shown_user + (shown or ""),
        skills=turn_ctx.plan_skills(),
        started=turn_ctx.run_started(),
    )
    outcome = ChatOutcome(
        kind="out_of_scope",
        text=shown,
        eval=scores,
        stop_reason="out_of_scope",
        tools_called=[],
    )
    _persist(
        username, messages, shown_user, outcome, run_id, traces, agentcore_boxes=False
    )
    return outcome


def _scope_need_file(
    username: str,
    messages: list[dict[str, Any]],
    shown_user: str,
    traces: list[dict[str, Any]],
    run_id: str,
    *,
    text: str,
) -> ChatOutcome:
    shown = (text or "").strip()
    emit("scope", "scope (agent) — need rent-roll file")
    emit_stop_and_summary(
        "need attachment — vault empty",
        traces=traces,
        retry_n=turn_ctx.retry_count(),
        token_text=shown_user + shown,
        started=turn_ctx.run_started(),
    )
    outcome = ChatOutcome(kind="warning", text=shown, stop_reason="need_attachment")
    _persist(username, messages, shown_user, outcome, run_id, traces)
    return outcome


def _draft_log(who: str, text: str, as_of: str | None = None) -> str:
    _ = as_of
    body = (text or "").strip()
    if not body:
        return f"{who} is empty (0 characters)."
    return f"{who}: {body}"
