import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "api"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
_GATEWAY_ROOT = Path(r"C:\Users\burak\capabilities-gateway")
if not _GATEWAY_ROOT.is_dir():
    _GATEWAY_ROOT = Path(__file__).resolve().parents[2] / "capabilities-gateway"
_GATEWAY_SKILLS = _GATEWAY_ROOT / "skills"
if _GATEWAY_ROOT.is_dir() and str(_GATEWAY_ROOT) not in sys.path:
    sys.path.insert(0, str(_GATEWAY_ROOT))

_PLAN_TOOLS = frozenset(
    {"create_plan", "update_plan", "update_plan_status", "reflection"}
)


@pytest.fixture(autouse=True)
def _mock_scope_agent_token(monkeypatch):
    """Tests inject IN_SCOPE by default. OOS tests override the token. No live OpenAI.

    Checklist tools run the real gateway engine in-process. Other capability
    tools still do not open a network connection unless a test replaces
    call_deal_tool. Skill GETs read the canonical files under
    capabilities-gateway/skills unless a test replaces httpx.get.
    """
    monkeypatch.delenv("CAPABILITIES_GATEWAY_URL", raising=False)
    monkeypatch.setenv("CAPABILITIES_GATEWAY_URL", "http://127.0.0.1:8010")
    # Tests that exercise the MCP set MCP_URL themselves. Keep ambient
    # shell env from leaking a live gateway into the rest of the suite.
    monkeypatch.delenv("MCP_URL", raising=False)
    monkeypatch.delenv("AGENTCORE_GATEWAY_URL", raising=False)
    monkeypatch.delenv("SCORE_GCR_LAMBDA_ARN", raising=False)
    monkeypatch.setenv("CRE_CYCLE_LOG", "0")
    monkeypatch.setattr(
        "cre_rentroll.scope._scope_agent_token",
        lambda message, history=None: "IN_SCOPE",
    )
    # Skill hop defaults to the book trio (no rr-predict). Predict tests
    # override _chooser_agent_token. No live OpenAI.
    monkeypatch.setattr(
        "cre_rentroll.skill_router._chooser_agent_token",
        lambda message, history=None, awaiting_predict_followup=False: (
            "rent-roll-abstract, citation-policy, underwriting"
        ),
    )
    import cre_rentroll.capabilities_client as client

    def routed(name, arguments, timeout=180.0):
        if name in _PLAN_TOOLS:
            from capabilities_gateway.checklist import apply_checklist

            return json.dumps(apply_checklist("deal", name, arguments or {}))
        raise RuntimeError(client.GATEWAY_REQUIRED)

    monkeypatch.setattr(client, "call_deal_tool", routed)

    import httpx

    real_get = httpx.get

    class _SkillResponse:
        def __init__(self, body: str) -> None:
            self.text = body
            self.status_code = 200

        def raise_for_status(self) -> None:
            return None

    def skill_get(url, **kwargs):
        text = str(url)
        if "/skills/" in text:
            name = text.rstrip("/").rsplit("/", 1)[-1]
            path = _GATEWAY_SKILLS / name / "SKILL.md"
            if path.is_file():
                return _SkillResponse(path.read_text(encoding="utf-8"))
        return real_get(url, **kwargs)

    monkeypatch.setattr(httpx, "get", skill_get)
