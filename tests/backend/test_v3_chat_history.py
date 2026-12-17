"""Inspect the actual conversation assembled by the route, with no transport."""
from types import SimpleNamespace
from uuid import uuid4

import pytest

from apps.deskpet.backend import api, chat_memory, storage
from apps.deskpet.backend.llm import Outcome
from apps.deskpet.backend.schemas import ChatRequest


@pytest.fixture
def talk(tmp_path, monkeypatch):
    uid = str(uuid4())
    db = storage.get_connection(tmp_path / "chats.db")
    storage.init_schema(db)
    for title in ("送虚构蓝卡", "还虚构黄卡", "寄虚构绿卡"):
        storage.create_todo(db, uid, title=title, deadline=None, gap="", source="manual")
    request = SimpleNamespace(state=SimpleNamespace(user_id=uid))
    seen = []
    async def inspect(**kwargs):
        from apps.deskpet.backend.prompts.free_chat import VisibleReply
        assert kwargs["route"] == "chat" and kwargs["schema"] is VisibleReply
        seen.append(kwargs["messages"])
        if send.success:
            return Outcome(VisibleReply(reply="收到原话。"), False, "")
        return Outcome(None, True, "隔离离线")
    monkeypatch.setattr(api.gateway, "invoke", inspect)
    def send(text, session="synthetic", history=()):
        before = len(seen)
        req = ChatRequest(session_id=session, message=text, history=history, request_id=uuid4())
        work = api.chat(req, request, db)
        with pytest.raises(StopIteration) as result:
            work.send(None)
        assert len(seen) == before + 1 and seen[-1][-1]["content"] == text
        return result.value.value, str(seen[-1])
    send.success = False
    yield send
    chat_memory.chat_sessions.invalidate(uid)
    db.close()


def test_only_current_facts_in_context_and_no_stale_assistant_echo(talk):
    talk("我在等晚霞")
    result, sent = talk("看看我的待办")
    assert "蓝卡" in result.data.reply and "蓝卡" in sent
    count, sent = talk("还有几件待办？")
    assert "3 件" in count.data.reply and "3 件" in sent
    assert "虚构" not in sent and "晚霞" in sent
    _, sent = talk("今天不想再提待办，我只想说说话")
    assert "虚构" not in sent
    assert result.history_safe is False


def test_ordinal_chain_reads_one_title_then_expires_on_topic_change(talk):
    talk("还有几件待办？")
    for n, title in [("第二件呢？","黄卡"), ("第三件呢？","绿卡")]:
        result, sent = talk(n)
        assert title in result.data.reply and title in sent and sent.count("虚构") == 1
    talk("我去买外套了")
    result, sent = talk("第二件呢？")
    assert "虚构" not in sent and "虚构" not in result.data.reply


def test_old_client_seed_does_not_resend_list(talk):
    _, sent = talk("今天聊聊音乐", history=[{"role":"user","content":"看看待办"},
        {"role":"assistant","content":"之前的虚构旧卡"}])
    assert "虚构旧卡" not in sent


@pytest.mark.parametrize("message", ["做饭先做哪道菜？", "还剩多少饼干？", "哪件衣服最急着洗？", "待办压得我很难过"])
def test_similar_phrasing_is_not_a_request_for_todos(talk, message):
    result, sent = talk(message)
    assert "虚构" not in sent and "虚构" not in result.data.reply


def test_expired_renderer_history_cannot_seed_old_session():
    now = [0.]
    session = chat_memory.ChatSessionMemory(timer=lambda: now[0])
    session.append_exchange("u", "s", "今天养了只猫", "猫猫好")
    old = session.history("u", "s")
    now[0] += chat_memory.SESSION_TTL_SECONDS + 1
    assert not session.history("u", "s")
    assert session.seed_if_new("u", "s", old) == []
    assert session.seed_if_new("u", "new", old) == old


@pytest.mark.parametrize("change", ["这只是举例。", "刚才是我随便编的，别当真。", "撤回刚才那句话。"])
def test_retired_example_does_not_remove_neighbouring_fact(change):
    session = chat_memory.ChatSessionMemory()
    for msg in ["我喜欢陶艺。", "我喜欢网球。", change, *(["天色渐暗"]*8)]:
        session.append_exchange("u", "s", msg, "嗯")
    quotes = session.topic("u", "s", "我喜欢什么？")
    assert quotes == ["我喜欢陶艺。"]


def test_topics_do_not_promote_secrets_or_similar_noise():
    session = chat_memory.ChatSessionMemory()
    for msg in ["我喜欢读诗。", "我喜欢用的验证码是123456。", "我喜欢的账号是测试号。", *(["越来越晚了"]*40)]:
        session.append_exchange("u", "s", msg, "嗯")
    assert session.topic("u", "s", "我喜欢什么？") == ["我喜欢读诗。"]
    assert not session.topic("u", "s", "你觉得天色怎么样？")


@pytest.mark.parametrize("success", [False, True])
@pytest.mark.parametrize("start", [
    "先不聊待办了", "我在整理野餐清单", "还有几件外套没洗", "待办太多了，我只是想倾诉一下",
])
def test_only_actual_lookup_can_open_a_followup(talk, start, success):
    talk.success = success
    talk(start)
    for question in ("第二件呢？", "第三件呢？"):
        result, sent = talk(question)
        assert result.degraded is not success and result.source == ("model" if success else "rule")
        assert "虚构" not in sent and "虚构" not in result.data.reply
        assert result.history_safe


@pytest.mark.parametrize("text", ["她问我“看看我的待办”，这话有点奇怪。", "我只是举个例子：“列出待办”。",
                                  "待办里有哪些我自己知道，不要帮我查。"])
def test_report_or_decline_does_not_attach_local_titles(talk, text):
    result, sent = talk(text)
    assert text in sent and "虚构" not in sent and "虚构" not in result.data.reply


def test_explicit_reopening_survives_trimming_and_ends_with_a_pivot(talk):
    talk("先别提待办")
    result, sent = talk("现在帮我看看待办")
    assert not result.history_safe and "蓝卡" in sent
    for i in range(chat_memory.MAX_TURNS + 2):
        number = i % 3 + 1
        answer, sent = talk(f"第{number}件呢？")
        title = "蓝黄绿"[number - 1] + "卡"
        assert sent.count("虚构") == 1 and title in sent and title in answer.data.reply
    talk("说说今天的穿搭吧")
    for question in ("第一件呢？", "第二件呢？"):
        answer, sent = talk(question)
        assert "虚构" not in sent and "虚构" not in answer.data.reply


def test_renderer_seed_cannot_open_live_task_access(talk):
    seed = [{"role": "user", "content": "看看待办"}, {"role": "assistant", "content": "旧标题"}]
    answer, sent = talk("第一件呢？", history=seed)
    assert "旧标题" not in sent and "虚构" not in sent and "虚构" not in answer.data.reply


@pytest.mark.parametrize("old", ["她说“列出待办”", "还剩几件？", "第二件呢？"])
def test_old_client_overdisclosure_is_not_replayed(talk, old):
    seed = [{"role": "user", "content": "我在看晚霞"}, {"role": "assistant", "content": "云彩很漂亮"},
            {"role": "user", "content": old}, {"role": "assistant", "content": "旧快照里的标题"}]
    _, sent = talk("说说天气吧", history=seed)
    assert "旧快照" not in sent and "云彩很漂亮" in sent


def test_live_non_task_ordinals_stay_in_the_conversation(talk):
    talk("去商场试了几件大衣")
    talk("第二件呢？")
    _, sent = talk("刚才我问的是哪件？")
    assert "第二件呢" in sent and "虚构" not in sent


def test_count_needs_a_task_subject_or_active_scope(talk):
    talk("我在整理外套")
    reply, sent = talk("还剩几件？")
    assert "3 件" not in sent and "3 件" not in reply.data.reply
    talk("看看我的待办")
    reply, sent = talk("还剩几件？")
    assert "3 件" in sent and "3 件" in reply.data.reply and "虚构" not in sent


def test_seeded_pause_is_not_a_private_task_snapshot(talk):
    seed = [{"role": "user", "content": "暂时不想聊待办了"},
            {"role": "assistant", "content": "好，先歇会儿。"}]
    result, sent = talk("我还是很难过", history=seed)
    assert "暂时不想聊待办了" in sent and "虚构" not in sent
    assert "？" not in result.data.reply


@pytest.mark.parametrize("unit,values,attribute", [
    ("条", ("松林步道", "溪畔小径"), "安静"),
    ("种", ("毛毡", "软木", "细砂纸"), "耐用"),
    ("台", ("北斗", "极光"), "轻便"),
])
def test_current_order_survives_a_question_without_inventing_a_ranking(talk, unit, values, attribute):
    talk("还有几件待办？")
    labels = "，".join(f"第{n}{unit}是{value}" for n, value in zip("一二三", values))
    message = f"我们换个话题。{labels}。你觉得哪{unit}更{attribute}？"
    response, sent = talk(message)
    assert "虚构" not in sent and response.degraded
    assert all(value in response.data.reply for value in values)
    assert any(word in response.data.reply for word in ("还没法", "不确定", "判断不了"))
    for index in range(len(values), 0, -1):
        answer, sent = talk(f"第{index}项呢？")
        assert "虚构" not in sent and values[index-1] in answer.data.reply
        assert all(value not in answer.data.reply for i, value in enumerate(values, 1) if i != index)


@pytest.mark.parametrize("gap", ["这只是个例子。", "算了，先不说了", "来聊聊昨晚的月亮吧。"])
def test_bare_order_reference_expires(talk, gap):
    talk("第一件是羽绒服，第二件是风衣。")
    talk(gap)
    answer, sent = talk("第二件呢？")
    assert "风衣" not in answer.data.reply and "虚构" not in sent


def test_order_changes_apply_only_to_the_named_slot(talk):
    talk("第一组是珊瑚，第二组是松柏，第三组是海星。")
    talk("第二组改为白桦。")
    for question, expected in [("第一组呢？", "珊瑚"), ("第二项呢？", "白桦"), ("第三组呢？", "海星")]:
        answer, sent = talk(question)
        assert expected in answer.data.reply and "松柏" not in answer.data.reply and "虚构" not in sent


@pytest.mark.parametrize("text", [
    "假设第一件是风灯，第二件是铜铃。",
    "第一件是风灯，第三件是铜铃。",
    "第一件是风灯，第二件是铜铃吗？",
    "第一件是风灯，第二张是铜铃。",
])
def test_incomplete_or_hypothetical_order_does_not_bind(talk, text):
    talk(text)
    answer, sent = talk("第一项呢？")
    assert "风灯" not in answer.data.reply and "虚构" not in sent


def test_offline_order_resolution_cannot_rewrite_success(talk):
    talk.success = True
    talk("第一台是南星，第二台是云杉。")
    answer, sent = talk("第二项呢？")
    assert "云杉" in sent and answer.source == "model" and not answer.degraded
    assert answer.data.reply == "收到原话。"


@pytest.mark.parametrize("intro", [
    "第一项不是柳木，第二项是松木。", "第一项是柳木，第二项是松木，第三项还没定。",
    "第一项是柳木，第二项是松木。换个话题，我们说说穿搭吧。",
])
def test_conflicts_or_new_topic_cannot_form_an_unqualified_order(talk, intro):
    talk(intro)
    result, _ = talk("第一项呢？")
    assert "柳木" not in result.data.reply


def test_same_message_can_ask_for_an_entry_instead_of_a_comparison(talk):
    response, _ = talk("第一款是砂岩，第二款是花岗岩。第二款是什么？只说名字。")
    assert response.data.reply == "花岗岩"


def test_unrelated_object_ends_followups(talk):
    talk("第一组是银杏，第二组是木槿。")
    talk("第二台呢？")
    answer, _ = talk("第一项呢？")
    assert "银杏" not in answer.data.reply

