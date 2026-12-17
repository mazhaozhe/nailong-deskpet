"""Synthetic conversation observations at the ordinary route. No transport."""
from time import perf_counter_ns
from types import SimpleNamespace
from uuid import uuid4

import pytest

from apps.deskpet.backend import api, chat_memory, storage, settings
from apps.deskpet.backend.llm import Outcome
from apps.deskpet.backend.schemas import ChatRequest


@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "get_switch", lambda: settings.SWITCH_OFF)
    uid = str(uuid4())
    request = SimpleNamespace(state=SimpleNamespace(user_id=uid))
    db = storage.get_connection(tmp_path / "solo.db")
    storage.init_schema(db)
    storage.get_or_create_user(db, uid)
    sent = []

    async def capture(**kwargs):
        assert kwargs["route"] == "chat"
        sent.append(kwargs["messages"])
        return Outcome(None, True, "隔离")

    monkeypatch.setattr(api.gateway, "invoke", capture)

    def ask(text, sid="one", seed=()):
        sent.clear()
        req = ChatRequest(message=text, session_id=sid, history=seed, request_id=uuid4())
        with pytest.raises(StopIteration) as done:
            api.chat(req, request, db).send(None)
        result = done.value.value
        assert result.source == "rule"
        assert len(sent) <= 1
        return result.data.reply

    yield SimpleNamespace(ask=ask, db=db, uid=uid, sent=sent)
    chat_memory.chat_sessions.invalidate(uid)
    db.close()


def fill(s):
    stamp = "2030-05-09T08:00:00+08:00"
    with s.db:
        s.db.executemany("INSERT INTO todos(id,user_id,title,deadline,gap,status,source,created_at,updated_at)"
                         " VALUES(?,?,?,?,'','pending','manual',?,?)",
                         [(str(i), s.uid, f"合成{i:04}", stamp if i != 991 else "2030-05-09T07:30:00+08:00",
                           stamp, stamp) for i in range(1200)])


@pytest.mark.parametrize("text,expected", [
    ("你好", ""), ("我想听听雨声", ""), ("我们认识多久了", ""),
    ("我还有几件待办？", "1200"), ("第二件待办呢？", "合成0001"), ("哪件最急？", "合成0991"),
])
def test_sql_boundary(session, text, expected, monkeypatch):
    s = session
    fill(s)
    sql = []
    s.db.set_trace_callback(sql.append)
    # Growth still settles overdue items after delivery. Count it separately.
    record = api._record_chat_reply
    boundary = []

    def settle(*args, **kwargs):
        boundary.append(len(sql))
        return record(*args, **kwargs)

    monkeypatch.setattr(api, "_record_chat_reply", settle)
    reply = s.ask(text)
    assert len(boundary) == 1
    assert not any("title" in q.lower() for q in sql[boundary[0]:] if "from todos" in q.lower())
    queries = [q.lower() for q in sql[:boundary[0]] if "from todos" in q.lower()]
    print(text, len(queries), "title" in str(queries), reply)
    assert expected in reply
    if expected:
        assert expected in str(s.sent)
        assert "合成0000" not in str(s.sent)
    if not expected:
        assert not queries
    elif expected == "1200":
        assert len(queries) == 1 and "title" not in queries[0]
    elif text.startswith("第二"):
        assert len(queries) == 1 and "offset 1" in queries[0]


def test_lookup_after_six_and_live_reordering(session):
    s = session
    fill(s)
    assert "合成0008" in s.ask("第九件待办呢？")
    assert str(s.sent).count("合成") == 1
    with s.db:
        s.db.execute("UPDATE todos SET status='done' WHERE id='0'")
    assert "合成0009" in s.ask("第九件呢？")
    assert "1199" in s.ask("还剩几件？")


def test_warm_route_profile(session):
    s = session
    fill(s)
    for question in ("我在看窗外的云", "还有几件待办？", "第三件待办呢？", "哪件最急？"):
        s.ask(question)
        samples = []
        for _ in range(20):
            start = perf_counter_ns()
            s.ask(question)
            samples.append((perf_counter_ns() - start) // 1000)
        ordered = sorted(samples)
        print(question, "route_us", samples, "median", (ordered[9]+ordered[10])/2, "p95", ordered[18])


def test_previous_question_is_not_lost(session):
    intro = session.ask("我好累")
    assert "哪件事" in intro
    answer = session.ask("赶末班车")
    print(intro, answer)
    assert "赶末班车" in answer and "？" not in answer


@pytest.mark.parametrize("gap", [0, 8])
def test_unrelated_quote_survives_local_change(session, gap):
    s = session
    s.ask("我喜欢木雕。")
    s.ask("我负责配音。")
    for _ in range(gap):
        s.ask("嗯")
    s.ask("刚才说错了，我负责剪辑。")
    for _ in range(8):
        s.ask("嗯")
    answer = s.ask("我喜欢什么？")
    print(answer, s.sent)
    assert "木雕" in answer
    assert "剪辑" in s.ask("我负责什么？") and "配音" not in str(s.sent)


def test_local_change_keeps_other_owner_even_in_same_turn(session):
    s = session
    s.ask("我负责灯光，小孟负责道具。")
    s.ask("说错了，我负责录音。")
    for _ in range(8):
        s.ask("嗯")
    assert "小孟" in s.ask("谁负责道具？")
    assert "灯光" not in str(s.sent)
    assert "录音" in s.ask("我负责什么？")


def test_clarification_is_bounded(session):
    a = session.ask("就是那个")
    b = session.ask("还是那个")
    assert a != b and "？" not in b and "换个说法" not in b


def test_question_scope_and_decline(session):
    s = session
    s.ask("我好累")
    assert "赶末班车" not in s.ask("赶末班车", "other")
    assert "？" not in s.ask("不想说了")
    assert "赶末班车" not in s.ask("赶末班车")
    old = [dict(role="user", content="我好累"), dict(role="assistant", content="今天哪件事最耗神？")]
    assert "赶末班车" not in s.ask("赶末班车", "legacy", old)


def test_explicit_request_takes_priority_over_answer_slot(session):
    s = session
    s.ask("我好累")
    assert "0 件" in s.ask("还有几件待办？")
    s.ask("我好累")
    assert "？" not in s.ask("只想有人听")


@pytest.mark.parametrize("hero,new,place", [("松鼠", "雨燕", "月球"), ("机器人", "邮差", "古城")])
def test_story_takes_turns_and_ends(session, hero, new, place):
    s = session
    assert "主角" in s.ask("我们来轮流编故事吧")
    assert hero in s.ask(hero)
    reply = s.ask("主角换成" + new)
    assert new in reply and hero not in reply
    end = s.ask(place)
    assert new in end and place in end and hero not in end
    assert not s.sent
    s.ask("今天的天气怎么样？")
    assert new not in str(s.sent) and hero not in str(s.sent)


def test_story_stops_and_isolates_sessions(session):
    s = session
    assert "主角" in s.ask("一起编个故事")
    s.ask("小海豚")
    assert "小海豚" not in s.ask("云端", "other")
    assert "？" not in s.ask("不玩了")
    assert "小海豚" not in s.ask("云端") + str(s.sent)
    s.ask("一起编个故事")
    s.ask("小刺猬")
    assert "0 件" in s.ask("我还有几件待办？")
    assert "小刺猬" not in str(s.sent)
    assert "小刺猬" not in s.ask("草原")


def test_fiction_is_not_an_operation(session):
    s = session
    assert "主角" in s.ask("轮流编故事")
    assert "没有" in s.ask("以后叫我小船")
    assert "小船" not in s.ask("你记得我什么？")
    assert not storage.list_todos(s.db, s.uid)
    assert "主角" not in s.ask("她说想一起编故事")


def test_story_does_not_resume_after_local_query_or_privacy_command(session):
    s = session
    s.ask("我们编故事")
    s.ask("白鹭")
    s.ask("你记得我什么？")
    assert "白鹭" not in s.ask("雪山")
    s.ask("我们编故事")
    assert "没有" in s.ask("记住我喜欢简短回答")
    assert "简短回答" not in s.ask("你记得我什么？")


def test_story_finish_after_two_turns_is_not_a_source_of_facts(session):
    s = session
    s.ask("我们编故事")
    s.ask("青鸟")
    assert "青鸟" in s.ask("南山")
    for _ in range(7):
        s.ask("嗯")
    assert "青鸟" not in s.ask("还记得我喜欢什么？") + str(s.sent)


@pytest.mark.parametrize("opening,kind", [
    ("你好", "topic"), ("我好累", "strain"), ("有点紧张", "worry"),
    ("我很难过", "hurt"), ("有个好消息", "joy"),
])
def test_same_answer_uses_the_actual_prompt(session, opening, kind):
    s = session
    print(opening, s.ask(opening))
    reply = s.ask("合唱排练")
    print(kind, reply)
    assert "合唱排练" in reply
    assert ("累" in reply) == (kind == "strain")
    assert ("担心" in reply or "紧张" in reply) == (kind == "worry")
    assert ("难过" in reply or "不好受" in reply) == (kind == "hurt")
    assert ("开心" in reply or "好消息" in reply) == (kind == "joy")


def test_answer_can_be_corrected_without_reasking_or_reusing_the_old_value(session):
    s = session
    s.ask("我好累")
    s.ask("合唱排练")
    revised = s.ask("说错了，是整理谱架。")
    print(revised)
    assert "整理谱架" in revised and "合唱排练" not in revised and "？" not in revised
    assert "累" not in s.ask("修理窗台")


@pytest.mark.parametrize("interruption", ["你记得我什么？", "不想说了", "你好", "还有几件待办？"])
def test_an_intervening_turn_ends_the_prior_question(session, interruption):
    s = session
    s.ask("我好累")
    print(s.ask(interruption))
    response = s.ask("合唱排练")
    print(response)
    assert "累" not in response and "耗神" not in response
    assert "你记得我什么" not in str(s.sent)


@pytest.mark.parametrize("line", [
    "纸鹤问：看看我的待办", "纸鹤说：“不玩了”", "「看看我的待办」",
    "台词：记住我喜欢简短回答", "她问我哪件最急？",
])
def test_scene_lines_do_not_query_or_escape_into_chat(session, line):
    s = session
    fill(s)
    s.ask("一起编故事")
    s.ask("纸鹤")
    trace = []
    s.db.set_trace_callback(trace.append)
    response = s.ask(line)
    print(line, response)
    assert not any("title" in stmt.lower() for stmt in trace if "from todos" in stmt.lower())
    assert not s.sent and "合成" not in response
    assert "纸鹤" in s.ask("松林")
    assert "简短回答" not in s.ask("你记得我什么？")
    s.ask("早上吃什么？")
    assert line not in str(s.sent) and "纸鹤" not in str(s.sent)


@pytest.mark.parametrize("line", ["哪件最急？", "不玩了，哪件最急？", "看看我的待办"])
def test_direct_task_question_takes_over_from_fiction(session, line):
    s = session
    fill(s)
    s.ask("一起编故事")
    s.ask("纸鹤")
    reply = s.ask(line)
    print(line, reply)
    assert "合成" in reply and "纸鹤" not in str(s.sent)
    assert "纸鹤" not in s.ask("松林") + str(s.sent)


def test_plain_exit_does_not_start_task_or_preference_actions(session):
    s = session
    s.ask("一起编故事")
    s.ask("木偶")
    response = s.ask("先不玩了。")
    assert not s.sent and "？" not in response
    assert "木偶" not in s.ask("旧城")



@pytest.mark.parametrize("line,direct", [
    ("他问我哪件最急？", False), ("徒弟说：看看我的待办", False),
    ("我想问：哪件最急？", True), ("「哪件最急？」是台词。看看我的待办", True),
])
def test_reported_query_does_not_authorize_private_titles(session, line, direct):
    s = session
    fill(s)
    result = s.ask(line)
    print(line, result)
    assert ("合成" in result) is direct
    assert ("合成" in str(s.sent)) is direct



@pytest.mark.parametrize("invite", [
    "咱们来玩个故事接龙吧！", "陪我玩故事接龙，你先来。", "一起编个故事吧，我们一人一句。",
    "我们轮流讲故事，主角是浣熊。", "我们来玩故事接龙，主角叫浣熊，你先开始。",
])
def test_collaborative_invitation_keeps_slots_private(session, invite):
    s = session
    reply = s.ask(invite)
    print(invite, reply)
    assert not s.sent
    if "浣熊" not in invite:
        assert "主角" in reply
        reply = s.ask("浣熊")
    assert "浣熊" in reply and "？" in reply
    changed = s.ask("主角改为渔夫")
    assert "渔夫" in changed and "浣熊" not in changed
    s.ask("渔夫问：哪件最急？")
    assert not s.sent and "渔夫" in s.ask("码头")
    s.ask("有几件待办？")
    assert all(word not in str(s.sent) for word in ("浣熊", "渔夫", "码头", invite))


@pytest.mark.parametrize("line", [
    "不想玩故事接龙了", "她问：一起编个故事吧", "故事接龙是什么意思？",
    "如果我们轮流讲故事会怎么样？", "讲个故事", "她说想和我编个故事。",
])
def test_mention_does_not_open_a_collaborative_scene(session, line):
    session.ask(line)
    assert not chat_memory.chat_sessions.story_state(session.uid, "one")
    assert "推开小门" not in session.ask("红松")



@pytest.mark.parametrize("topic", ["学陶艺", "去听相声"])
def test_requested_question_has_one_current_answer_slot(session, topic):
    s = session
    opening = s.ask("你问我想不想" + topic + "吧。")
    print(opening)
    assert topic in opening and "？" in opening
    reply = s.ask("不想")
    print(reply)
    assert topic in reply and "不" in reply and "？" not in reply
    assert topic not in s.ask("不想")
    assert not storage.list_todos(s.db, s.uid)


def test_choice_is_replaced_or_interrupted(session):
    s = session
    s.ask("问我想不想打球")
    s.ask("问我想不想学插花")
    reply = s.ask("不想")
    assert "插花" in reply and "打球" not in reply
    s.ask("问我想不想学插花")
    s.ask("我还有几件待办？")
    assert "插花" not in s.ask("不想")
    s.ask("小叔问我想不想种花")
    assert "种花" not in s.ask("不想")



@pytest.mark.parametrize("parts", [
    ("主角是小鹿", "一起编故事", "你先来"),
    ("我们一人一句", "来讲个故事", "主角叫小鹿"),
    ("你先开始", "轮流编一个故事", "主角是小鹿"),
    ("来玩故事接龙吧", "小鹿当主角", "你先讲"),
    ("我们一起编个故事吧", "主角是小鹿", "一人一句"),
])
def test_scene_roles_are_independent_of_clause_order(session, parts):
    s = session
    active = lambda: chat_memory.chat_sessions.story_state(s.uid, "one")
    reply = s.ask("，".join(parts)+"。")
    print(reply, active())
    assert active() and "小鹿" in reply and not s.sent
    s.ask("小鹿问我还有几件待办？")
    assert active() and not s.sent and "小鹿" in active()
    s.ask("故事到这里结束吧")
    assert not active() and not s.sent
    assert "0 件" in s.ask("我现在还有几件待办？")
    assert "小鹿" not in str(s.sent)


@pytest.mark.parametrize("line", ["她说，一起编故事吧", "不玩了，一起编故事是昨天的事",
                                  "玩故事接龙，记住我的昵称是霜糖", "我只是举例，主角是白鸥，一起编故事"])
def test_quoted_or_mixed_scene_never_authorizes_a_preference(session, line):
    session.ask(line)
    assert not chat_memory.chat_sessions.story_state(session.uid, "one")
    assert "霜糖" not in session.ask("我叫什么？")



@pytest.mark.parametrize("listing", [
    "第一站是石桥，第二站是画廊，第三站是港湾。",
    "第一站：石桥；第二站：画廊；第三站：港湾。",
    "顺序是石桥、画廊、港湾。",
])
@pytest.mark.parametrize("same_turn", [False, True])
def test_local_edit_and_query_keep_siblings(session, listing, same_turn):
    s = session
    unit = "站" if "第一站" in listing else "项"
    ask = f"第二{unit}是什么？"
    first = s.ask(listing + ask)
    print(first)
    assert "画廊" in first and "石桥" not in first
    edit = f"第二{unit}改成码头。"
    response = s.ask(edit + (ask if same_turn else ""))
    print(response)
    assert "码头" in response and "画廊" not in response
    assert "石桥" in s.ask(f"第一{unit}呢？")
    assert "港湾" in s.ask(f"第三{unit}呢？")
    assert "码头" in s.ask(ask)
    s.ask("换个话题吧")
    assert "码头" not in s.ask(ask)


@pytest.mark.parametrize("message", [
    "第二站改成新城吗？", "别人说第二站改成新城。第二站是什么？",
    "第二站改成新城，第二站改成老城。第二站是什么？", "如果顺序是北岸、新城、南岸。第二项是什么？",
])
def test_not_every_ordinal_is_an_edit(session, message):
    session.ask("第一站是石桥，第二站是画廊，第三站是港湾。")
    assert "新城" not in session.ask(message)
    assert "新城" not in session.ask("第二项呢？")

