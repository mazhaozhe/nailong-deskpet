"""Capture ordinary chat delivery at the transport boundary, independently of old replay."""
import json
import os
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from apps.deskpet.backend import api, chat_memory, chat_delivery_v3, storage
from apps.deskpet.backend.llm import Outcome
from apps.deskpet.backend.prompts import free_chat
from apps.deskpet.backend.schemas import ChatRequest


def save(case, data):
    if path := os.environ.get("T21_OUT"):
        Path(path, case + ".json").write_text(json.dumps(data, ensure_ascii=False, sort_keys=True), encoding="utf8")


def test_legacy_prompt_and_explicit_format():
    text = "只答地点，照片在哪里？"
    history = [{"role": "system", "content": "丢弃"}, {"role": "user", "content": "在长廊拍的。"}]
    legacy = free_chat.build_messages(text, "虚构事实", history)
    assert legacy[1:-1] == history[1:] and legacy[-1]["content"].startswith(text)
    assert legacy[-1]["content"] != text and "虚构事实" in legacy[0]["content"]
    assert legacy[0]["content"].startswith(free_chat.build_system_prompt("虚构事实"))
    save("legacy", legacy)


@pytest.mark.parametrize("state", ["model", "downgrade", "offline"])
def test_live_chat_boundary(tmp_path, monkeypatch, state):
    db = storage.get_connection(tmp_path / "isolated.db")
    storage.init_schema(db)
    ids = [str(uuid4()) for _ in range(2)]
    sent = []
    async def invoke(**kw):
        assert kw["schema"] is free_chat.VisibleReply
        assert kw["route"] == "chat" and kw["capability"] == "free_chat"
        sent.append(kw["messages"])
        if state == "offline":
            return Outcome(None, True, "模拟离线")
        answer = kw["schema"](reply="晴天", mood="cheer")
        return Outcome(answer, state == "downgrade", "备用模型" if state == "downgrade" else "")

    def forbidden(*args, **kwargs):
        pytest.fail("ordinary chat called the historical format")

    monkeypatch.setattr(api.gateway, "invoke", invoke)
    monkeypatch.setattr(free_chat, "build_messages", forbidden)
    try:
        for i, uid in enumerate(ids):
            storage.create_todo(db, uid, title=f"虚构敏感标题{i}", deadline=None, gap="", source="manual")
        def send(i, text):
            user = SimpleNamespace(state=SimpleNamespace(user_id=ids[i]))
            req = ChatRequest(message=text, session_id="same", request_id=uuid4())
            def once():
                with pytest.raises(StopIteration) as done:
                    api.chat(req, user, db).send(None)
                return done.value.value
            previous = len(sent)
            result = once()
            assert once() == result and len(sent) == previous + 1
            assert sent[-1][-1] == {"role": "user", "content": text}
            assert result.degraded == (state != "model")
            assert result.source == ("rule" if state == "offline" else "model")
            if state != "offline":
                assert result.data.reply == "晴天" and result.data.mood == "cheer"
            return [result.data.reply, result.source, result.degraded, result.history_safe]
        results = [send(0, "我在山顶看到了紫色云朵，先听我说。"), send(0, "还有几件待办？")]
        assert not results[-1][-1] and "1 件" in sent[-1][0]["content"]
        results.append(send(1, "只答地点，照片在哪里？"))
        assert "紫色云朵" not in str(sent[-1]) and "虚构敏感标题" not in str(sent)
        assert db.execute("SELECT count(*) FROM chat_receipts").fetchone()[0] == 3
        save(state, [sent, results])
    finally:
        for uid in ids:
            chat_delivery_v3.forget(uid, "chat")
            chat_memory.chat_sessions.invalidate(uid)
        db.close()

