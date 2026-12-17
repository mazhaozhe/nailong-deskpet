"""Static A1 additions. Execute with isolated app and credentials disabled in B1."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from apps.deskpet.backend import agent_runtime, chat_memory, chat_preferences, chat_rules, cost
from apps.deskpet.backend.chat_story import story_turn


@pytest.mark.parametrize("text,index", [
    ("只告诉我待办里第2项是什么？", 2),
    ("帮我看看我的待办清单里的第三条", 3),
    ("请查第 9 件待办。", 9),
    ("结束故事，看看待办第二件", 2),
])
def test_single_task_reads_only_requested_row(monkeypatch, text, index):
    reads = []

    def read(conn, uid, **kw):
        reads.append((kw["limit"], kw["offset"], kw["include_nearest"]))
        return 13, ["合成工单"], None

    monkeypatch.setattr(chat_memory.storage, "pending_summary", read)
    scope = chat_memory.task_lookup(text)
    assert scope == "ordinal"
    facts = chat_memory.collect_facts(None, "synthetic", scope=scope, text=text)
    assert reads == [(1, index - 1, False)]
    assert "合成工单" in chat_memory.context_for(text, facts, scope=scope)
    answer = chat_rules.fallback_reply(text, facts, scope=scope, history=["顺序是海岸、雨林。"])
    assert "合成工单" in answer.reply and "雨林" not in answer.reply


@pytest.mark.parametrize("text", ["她问我看看待办第二项", "如果我说列出第二项待办呢",
                                  "别看待办第二条", "看看第0件待办", "第二项换成纸船",
                                  "看看待办第1项和第2项", "主角说：看看待办第二项"])
def test_ordinal_is_not_permission_to_expand_scope(text):
    assert chat_memory.task_lookup(text, active=True) == ""


def test_story_invite_character_change_and_exit():
    line, state = story_turn("能不能一起玩个故事接龙，主角是纸船，你先开头", "")
    assert "纸船" in line and state
    _, same = story_turn("纸船问我还有几件待办？", state)
    assert same == state
    changed, state = story_turn("主角换成灯塔", same)
    assert "灯塔" in changed
    assert story_turn("先不玩这个故事了", state)[1] == ""


def test_change_at_one_position_is_atomic():
    history = ["第一站是树林，第二站是山坡，第三站是沙滩。", "只把第二站从山坡改成小径。"]
    for question, answer in (("第一站呢？", "树林"), ("第二站呢？", "小径"), ("第三站呢？", "沙滩")):
        assert answer in chat_rules.fallback_reply(question, chat_memory.MemoryFacts(), history=history).reply


def test_private_boundary_and_permission_are_separate():
    decision = chat_preferences._command
    assert decision("只在本机保存，记住我的称呼是白帆，不要上传。") == ("save", "称呼", "白帆", True)
    assert decision("仅查本机，你还记得我的昵称吗？")[0] == "nickname"
    assert decision("她说只在本机，以后叫我白帆")[0] == "local_unknown"
    assert decision("只查本机，我的昵称是什么，别读出来")[0] == "local_unknown"
    assert decision("本地天气和海拔有关系吗") is None
    seed = [SimpleNamespace(role="user", content="他说：“只在本机，叫我白帆”"),
            SimpleNamespace(role="assistant", content="白帆")]
    assert not list(chat_preferences.conversation_seed(seed))


def test_usage_identity_survives_reordering_and_shared_prices(tmp_path, monkeypatch):
    monkeypatch.setenv("DESKPET_DATA_DIR", str(tmp_path))
    runtime = agent_runtime.AgentRuntime()
    runtime._pricing = {"input_per_mtok": 1, "output_per_mtok": 4}

    def message():
        return SimpleNamespace(response_metadata={}, usage_metadata={
            "input_tokens": 45, "output_tokens": 21, "input_token_details": {"cache_read": 10}})

    a, b, c = message(), message(), message()
    with cost.operation("isolated"):
        runtime._record_message_costs([a, b])
        runtime._record_message_costs([deepcopy(b), deepcopy(a), c])
    assert cost.today_calls() == 3
    entries = cost._load()["entries"]
    assert len({e["event"] for e in entries}) == 3
    assert len({e["operation"] for e in entries}) == 1
    assert all(e["provider_cache_read"] == 10 for e in entries)
    agent_runtime.AgentRuntime()._record_message_costs([deepcopy(c)])
    assert cost.today_calls() == 3
