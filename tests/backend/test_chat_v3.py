"""Local-only, synthetic SQLite state. No interactive desktop or cloud."""
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest

from apps.deskpet.backend import storage, chat_memory, agent_runtime


def test_scoped_context_including_local_count():
    from apps.deskpet.backend import chat_rules
    facts = chat_memory.MemoryFacts(pending=["交虚构绿单"], pending_total=9, days_known=17)
    for text in ("不想聊待办，只想说说话", "待办让我好累", "刚认识了新朋友", "哪件衣服好看"):
        assert not chat_memory.context_for(text, facts)
    assert "交虚构绿单" in chat_memory.context_for("待办里有哪些？", facts)
    assert "交虚构绿单" not in chat_memory.context_for("我们认识多久了", facts)
    count = "我的待办还有多少件？"
    for reply in (chat_memory.context_for(count, facts), chat_rules.fallback_reply(count, facts).reply):
        assert "9" in reply and "绿单" not in reply and "17" not in reply


def test_listening_boundary_and_reopening():
    from apps.deskpet.backend import chat_rules
    def ask(text, *history):
        return chat_rules.fallback_reply(text, chat_memory.MemoryFacts(pending=["绿单"]), history=history)
    quiet = "先不想聊了"
    assert "？" not in ask(quiet, "心情不好").reply
    assert "？" not in ask("还是有点委屈", quiet).reply
    assert ask("现在可以给我点建议吗", quiet, "还是有点委屈").mood == "encourage"
    assert "绿单" not in ask("待办压得我好累").reply
    assert "她" in ask("我姐姐说她最近很难过").reply
    assert "？" not in ask("先不聊待办了").reply


def test_minimal_facts_differ_by_user(db):
    from apps.deskpet.backend import storage
    for uid in ("a","b"):
        storage.get_or_create_user(db, uid)
    storage.create_todo(db, "a", title="交虚构蓝单", deadline=None, gap="", source="manual")
    def for_user(uid, text):
        return chat_memory.context_for(text, chat_memory.collect_facts(db, uid))
    question = "我今天该先做哪件？"
    assert "蓝单" in for_user("a", question)
    assert "一件待办也没有" in for_user("b", question)
    assert "蓝单" not in for_user("a", "我还有几件待办？")
    assert "蓝单" in for_user("a", question)


@pytest.fixture
def db(tmp_path):
    conn = storage.get_connection(tmp_path / "synthetic.db")
    storage.init_schema(conn)
    yield conn
    conn.close()


def command(db, text, *, uid="u", mode="chat", event=None, session="s"):
    from apps.deskpet.backend import chat_preferences as prefs
    return prefs.handle(db, uid, mode, session, text, event or str(uuid4()))


def test_preference_restart_change_forget_and_replay(db):
    event = str(uuid4())
    command(db, "以后叫我小禾", event=event)
    command(db, "记住我喜欢简短回答")
    path = db.execute("PRAGMA database_list").fetchone()[2]
    other = storage.get_connection(type(storage.DB_PATH)(path))
    try:
        storage.init_schema(other)
        assert "小禾" in command(other, "你记得我什么")
        assert "小禾" not in command(other, "你记得我什么", uid="v")
        assert "小禾" not in command(other, "你记得我什么", mode="agent")
        command(other, "以后改叫小米")
        command(other, "以后叫我小禾", event=event)
        assert "小米" in command(other, "你记得我什么")
        command(other, "忘掉刚才的称呼")
        assert "小米" not in command(db, "你记得我什么")
        assert "简短" in command(db, "你记得我什么")
    finally:
        other.close()


@pytest.mark.parametrize("text", ["我姐说以后叫我小米", "假如以后叫我小米", "别记住我喜欢简短回答",
                                  "今天叫我小米", "记住我的密码是abc", "以后叫我身份证", "以后叫我小米，只是举例"])
def test_no_implicit_or_sensitive_storage(db, text):
    command(db, text)
    assert "还没有" in command(db, "你记得我什么")


def test_confirm_all_is_bound_to_version_and_session(db):
    command(db, "以后叫我小米")
    command(db, "清空你记住的偏好")
    command(db, "确认清空偏好", session="other")
    command(db, "取消清空偏好")
    command(db, "确认清空偏好")
    assert "小米" in command(db, "你记得我什么")
    command(db, "清空你记住的偏好")
    command(db, "以后改叫小林")
    command(db, "确认清空偏好")
    assert "小林" in command(db, "你记得我什么")
    command(db, "清空你记住的偏好")
    command(db, "确认清空偏好")
    assert "还没有" in command(db, "你记得我什么")


def test_concurrent_same_event_and_readonly(db):
    path = db.execute("PRAGMA database_list").fetchone()[2]
    event = str(uuid4())
    def save(_):
        conn = storage.get_connection(type(storage.DB_PATH)(path))
        try:
            return command(conn, "以后叫我夏夏", event=event)
        finally:
            conn.close()
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(save, range(3)))
    assert db.execute("select count(*) from chat_preference_events").fetchone()[0] == 1
    db.execute("pragma query_only=on")
    assert "未保存" in command(db, "以后改叫小冬")
    assert "夏夏" in command(db, "你记得我什么")


def test_no_half_exchange():
    memory = chat_memory.ChatSessionMemory()
    memory.append_exchange("u", "s", "甲" * 400, "没决定")
    memory.append_exchange("u", "s", "乙" * 410, "丙" * 400)
    assert memory.history("u", "s")[0]["role"] == "user"


def test_reset_invalidates_approval_and_checkpoint():
    runtime = agent_runtime.AgentRuntime()
    runtime._pending["a"] = dict(uid="u", thread_id="u:s", created_mono=10**12)
    runtime._pending_by_thread["u:s"] = "a"
    with pytest.raises(StopIteration):
        runtime.reset_session("s", "u").send(None)
    assert "a" not in runtime._pending
    assert runtime.thread_key("u","s") != "u:s"

