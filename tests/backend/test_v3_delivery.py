"""T23 deterministic gateway and delivery contracts. No remote provider."""
import json
from uuid import uuid4
from unittest.mock import patch

import pytest

from tests.backend.test_deskpet_llm import (
    env, _client, _cost_entries, _primary_specs, _inject_key, _patch_model_layer,
)
from apps.deskpet.backend import model_counter, storage, settings
from apps.deskpet.backend.llm import Outcome
from apps.deskpet.backend.notice_model import FirstPass


def notice(env, monkeypatch, text, rows, *, manual=False, usage=1000, malformed=False):
    _inject_key(monkeypatch)
    payload = dict(items=rows, covered_ids=["1"])
    behavior = {"usage": None if usage is None else {"input_tokens": usage, "output_tokens": usage},
                "parsed_for": {"FirstPass": FirstPass.model_validate(payload)}}
    if malformed:
        from langchain_core.messages import AIMessage
        behavior["invalid_recoverable"] = AIMessage(content="", invalid_tool_calls=[{
            "type": "invalid_tool_call", "id": "a", "name": "FirstPass", "error": "Extra data",
            "args": json.dumps(payload) + "}"}])
    manager = _patch_model_layer(monkeypatch, _primary_specs(behavior))
    data = _client().post("/api/notice/parse", json={"notice_text": text, "use_v4_pro": manual}).raise_for_status().json()
    assert model_counter.total() == 1
    if manual:
        from apps.deskpet.backend.llm import MANUAL_ID
        assert MANUAL_ID in manager.switched_to
    return data


@pytest.mark.parametrize("manual,usage", [(False, 1000), (True, 10), (False, None), (False, 1000000)])
def test_gateway_routing_cost_and_limits(env, monkeypatch, manual, usage):
    body = notice(env, monkeypatch, "11/8 23:59 前提交博客，含合照", [
        dict(text="提交博客", evidence_ids=["1"], action_evidence="提交博客，含合照")],
        manual=manual, usage=usage)
    entry, = _cost_entries()
    if usage == 1000000:
        assert body["degraded"] and "单次成本" in body["degrade_reason"] and entry["cost_yuan"] == 5
    else:
        assert not body["degraded"] and body["data"]["items"][0]["text"] == "提交博客"
        if usage is None:
            assert entry["cost_yuan"] is None and "用量未知" in entry["note"]
        elif not manual:
            assert entry["cost_yuan"] == pytest.approx(0.005)


def test_recovered_object_still_checks_source(env, monkeypatch):
    data = notice(env, monkeypatch, "例会通知", [dict(text="交周报", evidence_ids=["1"])], malformed=True)
    assert data["degraded"] and not data["data"]["items"]
    assert data["extraction_stats"]["invalid"] == 1


@pytest.mark.parametrize("mode", ["auto", "on"])
def test_same_date_different_clocks_with_citations(env, monkeypatch, mode):
    settings.set_switch(mode)
    body = notice(env, monkeypatch, "通知日期2027年1月4日。请在明天上午九点前上传回执，19:30前缴费。请在周五之前不要上传旧材料。", [
        dict(text="上传回执", evidence_ids=["1"], time_evidence="明天上午九点前", deadline="2027-01-05T09:00:00+08:00"),
        dict(text="缴费", evidence_ids=["1"], time_evidence="明天上午九点前上传回执，19:30前缴费", deadline="2027-01-05T19:30:00+08:00", clock_evidence="19:30前")])
    assert body["mode"] == "model" and body["extraction_stats"]["rules_added"] == 0
    assert [i["deadline_hint"] for i in body["data"]["items"]] == [
        "2027-01-05T09:00:00+08:00", "2027-01-05T19:30:00+08:00"]


@pytest.fixture
def client(env, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", env / "user.db")
    conn = storage.get_connection()
    storage.init_schema(conn)
    conn.close()
    return _client()


def test_same_request_lost_reply_and_new_intent(client):
    payload = {"message": "我想聊聊这幅画", "session_id": "s", "request_id": str(uuid4())}
    with patch("apps.deskpet.backend.api.gateway.invoke", return_value=Outcome(None,True,"离线")) as stub:
        first = client.post("/api/chat", json=payload).raise_for_status().json()
        again = client.post("/api/chat", json=payload).raise_for_status().json()
        assert first == again and stub.await_count == 1
        for diff in ({"message": "换一句"}, {"session_id":"different"}):
            assert client.post("/api/chat", json={**payload, **diff}).status_code == 409
        client.post("/api/chat", json={**payload,"request_id":str(uuid4())}).raise_for_status()
        assert stub.await_count == 2


def test_unknown_restart_and_changed_mode_do_not_reenter(client):
    from apps.deskpet.backend import chat_delivery_v3 as delivery
    data = dict(message="聊聊路上的风景", session_id="q", request_id=str(uuid4()))
    with patch("apps.deskpet.backend.api.gateway.invoke", side_effect=RuntimeError("lost")) as call:
        assert client.post("/api/chat", json=data).status_code == 500
        assert client.post("/api/chat", json=data).status_code == 409
        assert client.post("/api/agent/chat", json=data).status_code == 409
        assert call.await_count == 1
    data["request_id"] = str(uuid4())
    with patch("apps.deskpet.backend.api.gateway.invoke", return_value=Outcome(None,True,"离线")) as call:
        client.post("/api/chat", json=data).raise_for_status()
        delivery._answers.clear()
        assert client.post("/api/chat", json=data).status_code == 409
        assert call.await_count == 1


def test_concurrent_delivery_claim(client):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    signal = Barrier(3)
    data = dict(message="聊聊窗外", session_id="s", request_id=str(uuid4()))
    def send(_):
        signal.wait()
        return _client().post("/api/chat", json=data).status_code
    with patch("apps.deskpet.backend.api.gateway.invoke", return_value=Outcome(None,True,"离线")) as call:
        with ThreadPoolExecutor(max_workers=3) as pool:
            codes = list(pool.map(send, range(3)))
        assert 200 in codes and set(codes) <= {409,200}
        assert call.await_count == 1


@pytest.mark.parametrize("pending", [True, False])
def test_agent_delivery_after_permission_change_or_pending(client, pending):
    from apps.deskpet.backend import agent_runtime
    payload = dict(message="聊聊画展", session_id="s", request_id=str(uuid4()))
    result = (dict(status="pending_approval", approval_id="synthetic")
              if pending else dict(status="ok", reply="聊聊颜色吧。"))
    with patch.object(agent_runtime.get_runtime(), "chat", return_value=result) as call:
        first = client.post("/api/agent/chat", json=payload).raise_for_status()
        if not pending:
            assert client.post("/api/agent/chat", json=payload).json() == first.json()
            with patch.object(agent_runtime.AgentRuntime, "set_mode", return_value=False):
                client.post("/api/agent/mode", json={"enabled": False}).raise_for_status()
        assert client.post("/api/agent/chat", json=payload).status_code == 409
        assert call.await_count == 1

