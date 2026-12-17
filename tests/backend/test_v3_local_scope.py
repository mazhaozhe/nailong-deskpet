"""Local scope at both chat entry points. Gateway and Agent execution are intercepted."""
from types import SimpleNamespace
from uuid import uuid4

import pytest

from apps.deskpet.backend import agent_runtime, api, chat_memory, chat_preferences, storage
from apps.deskpet.backend.llm import Outcome
from apps.deskpet.backend.schemas import ChatRequest


def complete(work):
    with pytest.raises(StopIteration) as done:
        work.send(None)
    return done.value.value


@pytest.fixture
def local_chat(tmp_path, monkeypatch):
    path = tmp_path / "scope.db"
    uid = str(uuid4())
    owner = SimpleNamespace(state=SimpleNamespace(user_id=uid))
    calls = []

    async def outbound(*args, **kwargs):
        calls.append((args, kwargs))
        if args:
            return {"status": "degraded", "degrade_reason": "隔离"}
        return Outcome(None, True, "隔离")

    runtime = SimpleNamespace(chat=outbound, invalidate=lambda user: None)
    monkeypatch.setattr(agent_runtime, "get_runtime", lambda: runtime)
    monkeypatch.setattr(api.gateway, "invoke", outbound)

    def send(mode, message, history=()):
        db = storage.get_connection(path)
        try:
            storage.init_schema(db)
            args = dict(message=message, session_id="local", request_id=uuid4())
            if mode == "agent":
                return complete(api.agent_chat(agent_runtime.AgentChatRequest(**args), owner, db))
            req = ChatRequest(**args, history=history)
            return complete(api.chat(req, owner, db)).model_dump()
        finally:
            db.close()

    yield send, calls, uid
    chat_memory.chat_sessions.invalidate(uid)


@pytest.mark.parametrize("mode", ["agent", "chat"])
@pytest.mark.parametrize("message", [
    "仅在本地，记住我的昵称是松露", "只限本机，记住我的昵称是松露",
    "记住我的昵称是松露，仅限本地", "只在本机记住我的昵称是松露",
])
def test_private_request_and_next_prompt_stay_local(local_chat, mode, message):
    send, calls, _ = local_chat
    saved = send(mode, message)
    assert not calls and saved["local_only"]
    assert "松露" in str(send(mode, "你记得我什么"))
    send(mode, "我想聊听雨的感觉")
    assert len(calls) == 1 and "松露" not in str(calls)
    assert send(mode, "忘记我的称呼")["local_only"]
    assert "松露" not in str(send(mode, "你记得我什么")) and len(calls) == 1


@pytest.mark.parametrize("message", ["仅在本地，记住我的昵称是松露", "你记得我什么", "只在本机记住我的昵称是松露"])
def test_imported_local_exchange_never_becomes_conversation_history(local_chat, message):
    send, calls, uid = local_chat
    history = [dict(role="user", content=message), dict(role="assistant", content="你的本机称呼是松露。"),
               dict(role="user", content="我喜欢海风"), dict(role="assistant", content="听起来很惬意。")]
    send("chat", "说说今天的天气", history)
    assert len(calls) == 1 and "海风" in str(calls)
    assert "松露" not in str(calls) and "松露" not in str(chat_memory.chat_sessions.history(uid, "local"))
    assert "松露" not in str(send("chat", "你记得我什么"))


def test_mention_is_not_a_command(local_chat):
    send, calls, _ = local_chat
    send("chat", "我在想，本地和本机的意思一样吗？")
    assert len(calls) == 1 and "本地和本机" in str(calls)
    assert "还没有保存" in str(send("chat", "你记得我什么"))


@pytest.mark.parametrize("mode", ["agent", "chat"])
@pytest.mark.parametrize("question,disclose", [
    ("本机保存了我的哪些偏好？", True),
    ("请只查本地，之前把我的昵称记成什么了？", True),
    ("只看本机记录，我上次说喜欢什么颜色？", False),
    ("不要联网，查一下我的本机偏好", True),
    ("我只想知道本机保存了什么，不要显示具体内容", False),
])
def test_scoped_query_never_enters_model_history(local_chat, mode, question, disclose):
    send, calls, uid = local_chat
    send(mode, "仅本机，记住我的昵称是竹笛")
    result = send(mode, question)
    assert not calls and result["local_only"]
    assert ("竹笛" in str(result)) == disclose
    send(mode, "我在公园散步")
    assert len(calls) == 1 and question not in str(calls) and "竹笛" not in str(calls)
    assert question not in str(chat_memory.chat_sessions.history(uid, "local"))


@pytest.mark.parametrize("message", ["我在本地公园看到一只鸟", "本机和远程机器的区别是什么？",
                                    "举例说“本机保存了我的哪些偏好？”这句话通顺吗？"])
def test_local_word_does_not_authorize_readout(local_chat, message):
    send, calls, _ = local_chat
    send("chat", "仅本机，记住我的昵称是竹笛")
    result = send("chat", message)
    assert len(calls) == 1 and "竹笛" not in str(result) + str(calls)


@pytest.mark.parametrize("text", ["从本机查查我以前的设置", "请帮我在本地找一下我记下的偏好", "只看本机记录，不要说出昵称"])
def test_ambiguous_read_stays_private_including_legacy_seed(local_chat, text):
    send, calls, _ = local_chat
    seed = [dict(role="user", content=text), dict(role="assistant", content="曾经的代称")]
    send("chat", "今天有风", seed)
    assert "曾经的代称" not in str(calls)
    calls.clear()
    assert send("chat", text)["local_only"] and not calls


@pytest.mark.parametrize("mode", ["chat", "agent"])
@pytest.mark.parametrize("question,disclose", [
    ("只在本机，我的称呼是什么？", True),
    ("我的昵称是什么，仅限本地。", True),
    ("只查本机，我叫什么？", True),
    ("本地保存的我的昵称是什么？", True),
    ("只查本机，你叫我什么？", True),
    ("只看本地，我的昵称是什么，别说出来", False),
    ("只查本机，她的昵称是什么？", False),
    ("只在本机，举个例子：我的昵称是什么？", False),
])
def test_local_scope_is_independent_of_exact_read_intent(local_chat, mode, question, disclose):
    send, calls, uid = local_chat
    send(mode, "仅在本机，记住我的昵称是石榴")
    send(mode, "只在本机，记住我喜欢先说结论")
    result = send(mode, question)
    print(mode, question, result.get("reply") or result.get("data"))
    assert result["local_only"] and not calls
    assert ("石榴" in str(result)) == disclose
    assert "先说结论" not in str(result)
    assert "石榴" not in str(send("agent" if mode == "chat" else "chat", question))
    send(mode, "窗外有彩虹")
    assert len(calls) == 1 and question not in str(calls) and "石榴" not in str(calls)
    send(mode, "忘掉我的昵称")
    assert "石榴" not in str(send(mode, question))
    assert question not in str(chat_memory.chat_sessions.history(uid, "local"))



@pytest.mark.parametrize("mode", ["chat", "agent"])
@pytest.mark.parametrize("line,save", [
    ("只在这台电脑上，记住我的称呼是铃兰。", True),
    ("以后叫我铃兰，只保存在本机。", True),
    ("请在本机记住我的昵称是铃兰", True),
    ("以后叫我铃兰，不要发给模型。", True),
    ("这台电脑上可以暂时叫我铃兰吗？不要上传。", False),
    ("请别把下面的话发给模型：我叫铃兰", False),
    ("我希望只在本机保留，称呼可能是铃兰", False),
    ("只存在本地：如果以后叫我铃兰呢？", False),
    ("她说只保存在本机，以后叫我铃兰", False),
    ("本机限定，别记住我的昵称铃兰", False),
])
def test_scope_precedes_authorization(local_chat, mode, line, save):
    send, calls, uid = local_chat
    reply = send(mode, line)
    print(mode, line, len(calls), reply.get("local_only"))
    assert not calls and reply["local_only"]
    assert ("铃兰" in str(send(mode, "只看本机记录，我的称呼是什么？"))) == save
    assert "铃兰" not in str(send(mode, "只在本机，我的称呼是什么，别显示"))
    send(mode, "窗台上的薄荷长大了")
    assert len(calls) == 1 and "铃兰" not in str(calls)
    assert "铃兰" not in str(chat_memory.chat_sessions.history(uid, "local"))
    send(mode, "忘掉我的称呼")
    assert "铃兰" not in str(send(mode, "你记得我什么？"))


@pytest.mark.parametrize("line", [
    "这里的本地人说什么方言？", "我在这台电脑上看电影。", "你能解释“只存在本地”吗？",
    "本地天气为什么变化这么快？", "她在本地公园见到了我。",
])
def test_device_mention_is_not_a_boundary(local_chat, line):
    send, calls, _ = local_chat
    send("chat", line)
    assert len(calls) == 1 and line in str(calls)


def test_legacy_seed_drops_both_sides_and_never_summarizes_private_scope(local_chat):
    send, calls, uid = local_chat
    seed = [dict(role="user", content="只存在本地，我喜欢竹蜻蜓"),
            dict(role="assistant", content="我知道了，竹蜻蜓。"),
            dict(role="user", content="我喜欢紫罗兰"), dict(role="assistant", content="嗯。")]
    send("chat", "聊聊天吧", seed)
    assert "紫罗兰" in str(calls)
    for _ in range(8):
        send("chat", "嗯")
    send("chat", "我喜欢什么？")
    assert "竹蜻蜓" not in str(calls) + str(chat_memory.chat_sessions.topic(uid, "local", "我喜欢什么？"))



@pytest.mark.parametrize("mode", ["agent","chat"])
@pytest.mark.parametrize("line,save", [
    ("仅在本机，记住我的昵称是鸣沙吗？", False),
    ("只在本机，以后叫我鸣沙？", False),
    ("只在本地，忘掉我的昵称？", False),
    ("只在本机，把我的称呼记为鸣沙。", True),
    ("请把我的昵称保存为鸣沙，仅限本地", True),
    ("只保存在这台电脑上，以后叫我「鸣沙」", True),
    ("只在本机，记住我的昵称是鸣沙，不要保存", False),
])
def test_question_does_not_authorize_a_mutation(local_chat, mode, line, save):
    send, calls, _ = local_chat
    send(mode, "仅本机，以后叫我蓝石")
    assert send(mode, line)["local_only"] and not calls
    answer = str(send(mode, "我叫什么？"))
    assert ("鸣沙" if save else "蓝石") in answer
    assert not calls
    send(mode, "讲讲窗外的月亮")
    assert len(calls) == 1 and "蓝石" not in str(calls) and "鸣沙" not in str(calls)

