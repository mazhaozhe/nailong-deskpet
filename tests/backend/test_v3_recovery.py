"""In-memory delivery state and synthetic approval book. No HTTP loop, tool or provider."""
from types import SimpleNamespace
from uuid import uuid4
import sqlite3
import time

import pytest
from fastapi import HTTPException

from apps.deskpet.backend import api, agent_runtime, storage, settings
from apps.deskpet.backend import chat_delivery_v3 as delivery, chat_preferences


def sync(coro):
    with pytest.raises(StopIteration) as finished:
        coro.send(None)
    return finished.value.value


@pytest.fixture
def case(tmp_path, monkeypatch):
    db = storage.get_connection(tmp_path / "fictional.db")
    storage.init_schema(db)
    runtime = agent_runtime.AgentRuntime()
    uid = str(uuid4())
    req = agent_runtime.AgentChatRequest(message="列出项目数量", session_id="fixture", request_id=uuid4())
    user = SimpleNamespace(state=SimpleNamespace(user_id=uid))
    monkeypatch.setattr(agent_runtime, "get_runtime", lambda: runtime)
    # Simulate the policy state only. No settings file, production key, tools or model.
    monkeypatch.setattr(settings, "get_switch", lambda: "auto")
    monkeypatch.setattr(runtime, "get_mode", lambda: True)
    token = str(uuid4())
    thread = runtime.thread_key(uid, req.session_id)
    calls = []
    async def chat(*args, **kwargs):
        calls.append("chat")
        actions = [{"name": "fictional_count", "args": {}, "description": "只计数"}]
        runtime._pending[token] = dict(uid=uid, thread_id=thread, approval_id=token,
            action_requests=actions, created_mono=time.monotonic(), growth_receipt=kwargs["receipt"])
        runtime._pending_by_thread[thread] = token
        return dict(status="pending_approval", approval_id=token, thread_id=thread, action_requests=actions)
    async def approve(owner, approval_id, decisions):
        assert owner == uid and approval_id == token
        calls.append("approve")
        book = runtime._pending.pop(token)
        runtime._pending_by_thread.pop(thread)
        return dict(status="ok", reply="虚构结果", _growth_receipt=book["growth_receipt"])
    monkeypatch.setattr(runtime, "chat", chat)
    monkeypatch.setattr(runtime, "approve", approve)
    approval = agent_runtime.AgentApproveRequest(approval_id=token, decisions=[{"type": "reject"}])
    yield SimpleNamespace(db=db, runtime=runtime, uid=uid, token=token, calls=calls, user=user,
                          send=lambda: sync(api.agent_chat(req, user, db)),
                          settle=lambda: sync(api.agent_approve(approval, user, db)))
    delivery.forget(uid, "agent")
    db.close()


def test_pending_disconnect_restores_only_the_live_prompt(case):
    first = case.send()
    again = case.send()
    assert again["approval_id"] == first["approval_id"]
    assert again["action_requests"] == first["action_requests"]
    case.runtime.invalidate(case.uid)
    with pytest.raises(HTTPException) as exc:
        case.send()
    assert exc.value.status_code == 409 and case.calls == ["chat"]


def test_completed_approval_is_delivered_without_resuming_twice(case):
    case.send()
    final = case.settle()
    assert case.send() == final
    assert case.calls == ["chat", "approve"]
    assert case.db.execute("SELECT COUNT(*) FROM chat_receipts").fetchone()[0] == 1
    delivery.invalidate_permissions("agent")
    with pytest.raises(HTTPException) as exc:
        case.send()
    assert exc.value.status_code == 409 and case.calls == ["chat", "approve"]


def test_timed_out_prompt_is_not_reissued(case):
    case.send()
    case.runtime._pending[case.token]["created_mono"] -= agent_runtime.APPROVAL_TTL_SECONDS + 2
    with pytest.raises(HTTPException) as exc:
        case.send()
    assert exc.value.status_code == 409 and case.calls == ["chat"]


def test_no_claim_until_preflight_succeeds(case, monkeypatch):
    with monkeypatch.context() as m:
        def broken(*args):
            raise sqlite3.OperationalError("synthetic lock")
        m.setattr(chat_preferences, "version", broken)
        with pytest.raises(HTTPException) as exc:
            case.send()
        assert exc.value.status_code == 503 and not case.calls
    assert case.send()["status"] == "pending_approval"
    assert case.calls == ["chat"]


@pytest.mark.parametrize("scenario", ["lost", "next", "uncertain", "revoked", "midflight", "key_removed"])
def test_approved_delivery_reentry(case, monkeypatch, scenario):
    """Exercise real approval consumption and settlement, substituting only the graph boundary and I/O."""
    runtime = case.runtime
    monkeypatch.delattr(runtime, "approve")
    monkeypatch.setattr(runtime, "_agent", object())
    monkeypatch.setattr(settings, "get_cost_caps", lambda: {})
    monkeypatch.setattr(agent_runtime, "_audit", lambda *args, **kwargs: None)
    monkeypatch.setattr(runtime, "_record_message_costs", lambda *args: None)
    first = case.send()
    thread = first["thread_id"]
    executions = []
    runtime.session_calls = 7
    runtime.session_cost_yuan = 0.102

    def cycle_permission():
        state = {"value": "auto"}
        monkeypatch.setattr(settings, "get_switch", lambda: state["value"])
        monkeypatch.setattr(settings, "set_switch", lambda value: state.update(value=value) or value)
        monkeypatch.setattr(api.gateway, "reset", lambda: None)
        for value in ("off", "auto"):
            sync(api.set_model_switch(api.ModelSwitchRequest(state=value)))

    class AIMessage:
        content = "虚构统计完成"

    async def resume(key, decisions):
        assert key == thread and decisions == [{"type": "approve"}]
        executions.append(key)
        if scenario == "uncertain":
            raise RuntimeError("synthetic failure after dispatch")
        if scenario == "midflight":
            cycle_permission()
        if scenario in ("next", "revoked") and len(executions) == 1:
            interrupt = SimpleNamespace(value={"action_requests": [
                dict(name="fictional_second", args={}, description="虚构第二步")]})
            return {"__interrupt__": [interrupt]}
        return {"messages": [AIMessage()]}

    async def immediate(coro, timeout):
        return await coro

    monkeypatch.setattr(runtime, "_resume", resume)
    monkeypatch.setattr(agent_runtime, "asyncio", SimpleNamespace(wait_for=immediate, TimeoutError=TimeoutError))

    def approve(token):
        request = agent_runtime.AgentApproveRequest(approval_id=token, decisions=[{"type": "approve"}])
        return sync(api.agent_approve(request, case.user, case.db))

    if scenario == "key_removed":
        monkeypatch.setattr(api.gateway, "delete_key", lambda: {"deleted": True})
        sync(api.delete_key())
        result = approve(case.token)
        assert result["status"] == "degraded" and not executions
    else:
        result = approve(case.token)
        assert approve(case.token)["status"] == "degraded"
    if scenario == "revoked":
        pending = case.send()
        cycle_permission()
        result = approve(pending["approval_id"])
    if scenario in ("uncertain", "revoked", "midflight", "key_removed"):
        assert result["status"] == "degraded"
        with pytest.raises(HTTPException) as exc:
            case.send()
        assert exc.value.status_code == 409 and executions == ([] if scenario == "key_removed" else [thread])
        assert case.db.execute("SELECT COUNT(*) FROM chat_receipts").fetchone()[0] == 0
    else:
        if scenario == "next":
            pending = case.send()
            assert pending["approval_id"] == result["approval_id"] != case.token
            assert pending["action_requests"][0]["name"] == "fictional_second"
            assert executions == [thread]
            result = approve(pending["approval_id"])
        assert result["status"] == "ok"
        assert case.send() == case.send() == result
        assert len(executions) == (2 if scenario == "next" else 1)
        assert case.db.execute("SELECT COUNT(*) FROM chat_receipts").fetchone()[0] == 1
    assert case.calls == ["chat"]
    assert runtime.session_calls == 7 and runtime.session_cost_yuan == 0.102


@pytest.mark.parametrize("transition", ["off", "reset", "unchanged"])
def test_build_permission(case, monkeypatch, transition):
    runtime = case.runtime
    monkeypatch.delattr(runtime, "chat")
    monkeypatch.setattr(agent_runtime, "importlib", SimpleNamespace(
        import_module=lambda name: SimpleNamespace(environ={agent_runtime.KEY_ENV: "fixture"})))
    monkeypatch.setattr(agent_runtime, "_audit", lambda *a, **kw: None)
    monkeypatch.setattr(settings, "get_cost_caps", lambda: {})
    sent = []

    async def invoke(*args, **kwargs):
        sent.append(1)
        return {"messages": []}

    async def build(fn):
        agent = runtime._agent = SimpleNamespace(ainvoke=invoke)
        if transition == "off":
            monkeypatch.setattr(settings, "get_switch", lambda: "off")
            runtime.revoke_access()
        if transition == "reset":
            runtime.invalidate(case.uid)
        return agent

    async def immediate(coro, timeout):
        return await coro

    monkeypatch.setattr(agent_runtime, "asyncio", SimpleNamespace(
        to_thread=build, wait_for=immediate, TimeoutError=TimeoutError))
    sync(runtime.chat(case.uid, "fixture", "虚构会话"))
    assert sent == ([1] if transition == "unchanged" else [])


@pytest.mark.parametrize("path", ["chat", "approve", "expire"])
@pytest.mark.parametrize("change", ["none", "off", "session", "cap", "mode"])
def test_dispatch_after_scheduling(case, monkeypatch, path, change):
    """Hand control to the scheduler between creating and entering a coroutine."""
    rt = case.runtime
    sent = []
    state = {"mode": True, "switch": "auto", "used": 0}
    monkeypatch.setattr(rt, "get_mode", lambda: state["mode"])
    monkeypatch.setattr(settings, "get_switch", lambda: state["switch"])
    monkeypatch.setattr(settings, "get_cost_caps", lambda: {"daily_yuan": 1})
    monkeypatch.setattr(agent_runtime.cost, "today_cost_yuan", lambda: state["used"])
    monkeypatch.setattr(agent_runtime, "importlib", SimpleNamespace(
        import_module=lambda name: SimpleNamespace(environ={agent_runtime.KEY_ENV: "fixture"})))
    monkeypatch.setattr(agent_runtime, "_audit", lambda *a, **kw: None)

    async def invoke(payload, config):
        sent.append("chat")
        return {"messages": []}

    async def resume(thread, decisions):
        sent.append(decisions[0]["type"])
        return {"messages": []}

    async def build(fn):
        return rt._agent

    async def scheduled(coro, timeout):
        if change == "session":
            rt.invalidate(case.uid, "fixture")
        if change == "off":
            state["switch"] = "off"
        if change == "cap":
            state["used"] = 1
        if change == "mode":
            state["mode"] = False
        return await coro

    monkeypatch.setattr(agent_runtime, "asyncio", SimpleNamespace(
        to_thread=build, wait_for=scheduled, TimeoutError=TimeoutError))
    monkeypatch.setattr(rt, "_agent", SimpleNamespace(ainvoke=invoke))
    monkeypatch.setattr(rt, "_resume", resume)
    if path == "chat":
        monkeypatch.delattr(rt, "chat")
        sync(rt.chat(case.uid, "fixture", "虚构会话"))
    else:
        case.send()
        monkeypatch.delattr(rt, "approve")
        if path == "expire":
            rt._pending[case.token]["created_mono"] -= agent_runtime.APPROVAL_TTL_SECONDS + 1
        sync(rt.approve(case.uid, case.token, ["approve"]))
        assert case.token not in rt._pending
    expected = {"chat": "chat", "approve": "approve", "expire": "reject"}
    assert sent == ([expected[path]] if change == "none" else [])
    assert rt.session_calls == int(change == "none" and path == "chat")
    assert not rt._busy.locked()


@pytest.mark.parametrize("elapsed", [0, agent_runtime.APPROVAL_TTL_SECONDS,
                                    agent_runtime.APPROVAL_TTL_SECONDS + 1])
def test_approval_expires_while_queued(case, monkeypatch, elapsed):
    rt = case.runtime
    now = [50.0]
    monkeypatch.setattr(agent_runtime, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(agent_runtime, "_audit", lambda *args, **kw: None)
    monkeypatch.setattr(settings, "get_cost_caps", lambda: {})
    monkeypatch.setattr(rt, "_agent", object())
    thread = case.send()["thread_id"]
    rt._pending[case.token]["created_mono"] = now[0]
    monkeypatch.delattr(rt, "approve")
    called = []

    async def scheduled(coro, timeout):
        now[0] += elapsed
        return await coro

    async def resume(key, decisions):
        called.append(key)
        return {"messages": []}

    monkeypatch.setattr(rt, "_resume", resume)
    monkeypatch.setattr(agent_runtime, "asyncio", SimpleNamespace(
        wait_for=scheduled, TimeoutError=TimeoutError))
    sync(rt.approve(case.uid, case.token, ["approve"]))
    assert called == ([thread] if elapsed == 0 else [])
    assert case.token not in rt._pending and thread not in rt._pending_by_thread
    if elapsed:
        # The interrupted graph cannot be reused after a consumed but unsent approval.
        assert rt.thread_key(case.uid, "fixture") != thread

