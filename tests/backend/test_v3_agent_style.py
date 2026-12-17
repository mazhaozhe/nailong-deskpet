"""Capture the registered prompt callback with a synthetic graph and no provider or tools."""
import sys
from types import SimpleNamespace as NS
from uuid import uuid4

import pytest

from apps.deskpet.backend import agent_runtime as agent, api, chat_preferences, settings, storage
from apps.deskpet.backend import chat_delivery_v3 as delivery


def sync(work):
    with pytest.raises(StopIteration) as done:
        work.send(None)
    assert agent._style.get() == ""
    return done.value.value


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    rt = agent.AgentRuntime()
    db = storage.get_connection(tmp_path / "fake.db")
    storage.init_schema(db)
    uid = str(uuid4())
    owner = NS(state=NS(user_id=uid))
    prompts = []
    requested = []
    text = "只答地点，野餐垫在哪里？"
    monkeypatch.setattr(agent, "get_runtime", lambda: rt)
    monkeypatch.setattr(agent, "_audit", lambda *a, **kw: None)
    monkeypatch.setattr(settings, "get_switch", lambda: "auto")
    monkeypatch.setattr(settings, "get_cost_caps", lambda: {})
    monkeypatch.setattr(rt, "get_mode", lambda: True)
    monkeypatch.setattr(rt, "_collect_tools", lambda: [])
    def pricing():
        rt._model_name, rt._base_url = "fixture", "offline"
    monkeypatch.setattr(rt, "_load_pricing", pricing)
    monkeypatch.setattr(agent, "importlib", NS(import_module=lambda name: NS(environ={agent.KEY_ENV:"fixture"})))

    class AIMessage:
        content = "虚构结论"

    def build(**kwargs):
        style, *_, approval = kwargs["middleware"]
        assert set(approval["interrupt_on"]) == set(agent.APPROVAL_TOOLS)
        assert not kwargs["tools"]
        async def invoke(payload, config):
            if isinstance(payload, dict):
                human = NS(type="human", content=payload["messages"][-1]["content"])
                prompts.append(style(NS(messages=[human])))
                return {"__interrupt__":[NS(value={"action_requests":[dict(
                    name="synthetic", args={}, description="虚构占位")]})]}
            requested.append(payload.resume["decisions"][0]["type"])
            # Untrusted output must not be interpreted as a new human instruction.
            prompts.append(style(NS(messages=[NS(type="tool", content=text)])))
            return {"messages":[AIMessage()]}
        return NS(ainvoke=invoke)

    def fake(**kwargs):
        return kwargs

    modules = {
        "langchain.agents": NS(create_agent=build),
        "langchain.agents.middleware": NS(dynamic_prompt=lambda f:f, HumanInTheLoopMiddleware=fake,
            ModelCallLimitMiddleware=fake, ToolCallLimitMiddleware=fake, ToolErrorMiddleware=lambda f:f,
            ToolRetryMiddleware=fake),
        "langchain_deepseek": NS(ChatDeepSeek=fake),
        "langgraph.checkpoint.memory": NS(InMemorySaver=NS),
        "langgraph.types": NS(Command=NS)}
    for key, mod in modules.items():
        monkeypatch.setitem(sys.modules, key, mod)

    async def inline(fn):
        return fn()

    async def immediate(coro, timeout):
        return await coro
    monkeypatch.setattr(agent, "asyncio", NS(to_thread=inline, wait_for=immediate, TimeoutError=TimeoutError))
    def send(message):
        req = agent.AgentChatRequest(message=message, session_id="synthetic", request_id=uuid4())
        return sync(api.agent_chat(req, owner, db))

    def decide(token, choice):
        req = agent.AgentApproveRequest(approval_id=token, decisions=[dict(type=choice)])
        return sync(api.agent_approve(req, owner, db))

    try:
        yield NS(send=send, decide=decide, prompts=prompts, requested=requested, text=text, db=db, uid=uid)
    finally:
        delivery.forget(uid, "agent")
        db.close()


@pytest.mark.parametrize("choice", ["approve", "reject"])
@pytest.mark.parametrize("private", [False, True])
def test_approval_reply_uses_only_authorized_style(runtime, choice, private):
    r = runtime
    chat_preferences.handle(r.db, r.uid, "chat", "synthetic", "以后叫我晨光", str(uuid4()))
    local = r.send(("仅在本机，" if private else "") + "记住我喜欢简短回答")
    assert local["local_only"] and not r.prompts
    token = r.send(r.text)["approval_id"]
    assert r.decide(token, choice)["status"] == "ok"
    assert r.decide(token, choice)["status"] == "degraded"
    assert r.requested == [choice]
    first, second = r.prompts
    hint = agent.turn_guidance(r.text)
    assert hint and first.endswith(hint) and not second.endswith(hint)
    assert "晨光" not in first + second
    assert ("回答偏好为简短回答" in first) == (not private)
    assert ("回答偏好为简短回答" in second) == (not private)


def test_forgetting_invalidates_old_decision(runtime):
    r = runtime
    r.send("记住我喜欢少用表情")
    token = r.send(r.text)["approval_id"]
    assert r.send("忘记我的回答偏好")["local_only"]
    assert r.decide(token, "approve")["status"] == "degraded"
    assert not r.requested


def test_preferences_unavailable_before_resume_keep_decision_pending(runtime, monkeypatch):
    r = runtime
    token = r.send(r.text)["approval_id"]
    with monkeypatch.context() as m:
        m.setattr(chat_preferences, "context", lambda *args: (None, ""))
        with pytest.raises(api.HTTPException) as exc:
            r.decide(token, "approve")
        assert exc.value.status_code == 503 and not r.requested
    assert r.decide(token, "reject")["status"] == "ok"
    assert r.requested == ["reject"]


def test_preference_changed_before_delivery_does_not_replay(runtime, monkeypatch):
    r = runtime
    r.send("记住我喜欢少用表情")
    token = r.send(r.text)["approval_id"]
    rt = agent.get_runtime()
    original = rt._resume

    async def change(thread, decisions):
        response = await original(thread, decisions)
        chat_preferences.handle(r.db, r.uid, "agent", "synthetic", "忘记我的回答偏好", str(uuid4()))
        return response

    monkeypatch.setattr(rt, "_resume", change)
    assert r.decide(token, "approve")["status"] == "degraded"
    assert r.decide(token, "approve")["status"] == "degraded"
    assert r.requested == ["approve"]
    assert r.db.execute("SELECT COUNT(*) FROM chat_receipts").fetchone()[0] == 0

