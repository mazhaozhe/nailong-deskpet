"""Short-lived conversation facts are scoped to the user's current story."""
import pytest

from apps.deskpet.backend.chat_memory import MemoryFacts
from apps.deskpet.backend.chat_rules import fallback_reply


def say(*turns):
    return fallback_reply(turns[-1], MemoryFacts(), history=turns[:-1]).reply


@pytest.mark.parametrize("a,b,x,y,z", [
    ("护照", "钥匙", "鞋柜上", "抽屉里", "蓝包里"),
    ("雨伞", "相机", "门后", "桌上", "柜子里"),
    ("门票", "耳机", "床头", "背包里", "书架上"),
])
def test_storage_updates_only_one_fact_and_resolves_unique_reference(a,b,x,y,z):
    intro = f"我把{a}放在{x}，把{b}放在{y}。先别提醒我。"
    update = f"刚才说错了，{a}其实在{z}。"
    assert x in say(intro, f"我把{a}放哪了？")
    assert say(intro, update, f"{a}现在在哪儿？只说位置。") == z
    assert say(intro, update, f"{b}呢？只回地点。") == y
    assert say(intro, update, f"{z}放着什么？只说东西名。") == a
    assert x not in say(intro, update, f"{a}在哪？")
    assert say(intro, update, f"{b}拿走了。", f"{a}在哪？只说位置。") == z
    assert y not in say(intro, update, f"{b}拿走了。", f"{b}在哪？")
    assert z not in say(intro, update, "换个话题。", f"{a}在哪？")


def test_a_plan_a_question_and_a_story_are_not_location_updates():
    a = "我把水杯放在厨房里。"
    q = "水杯放哪了？只答位置。"
    for aside in ("比如我把水杯放在车里。", "假如我把水杯放在车里。", "我把水杯放在车里了吗？",
                  "我准备把水杯放在车里。", "同事把水杯放在车里。"):
        assert say(a, aside, q) == "厨房里"
    assert "厨房里" not in say(a, "刚才只是个例子。", q)
    assert "厨房里" not in say(q)


def test_ambiguous_pronouns_and_shared_places_do_not_select_an_arbitrary_object():
    intro = "我把旧卡放在书包里，把新卡也放在书包里。"
    assert "书包里" not in say(intro, "它放在哪？")
    assert say(intro, "书包里放了什么？只说名字。") not in {"新卡", "旧卡"}
    assert say("我把火车票放进了钱包里。", "后来把它挪到抽屉里了。", "火车票在哪？只说位置。") == "抽屉里"


@pytest.mark.parametrize("claim,thing,actual,keyword", [
    ("前方有座雪山", "雪山", "一张雪山的海报", "雪景"),
    ("请欣赏花海", "花海", "一块印着花海的布", "花海"),
    ("对面就是大象", "大象", "一个大象气球", "大象"),
])
def test_reported_words_and_observation_do_not_merge(claim,thing,actual,keyword):
    intro = f"车上的广播说“{claim}”，我赶紧往外看。先别猜，别问。"
    reveal = f"结果看到的是{actual}！我都笑了。"
    heard = f"我是听到了{thing}，还是看见了真的{thing}？"
    request = f"用上“{keyword}”写一句吐槽，发给朋友看的，别真发。"
    assert "？" not in say(intro)
    assert actual in say(intro, reveal)
    answer = say(intro, reveal, heard)
    assert "听" in answer and actual in answer and "看见了真的" not in answer
    quip = say(intro, reveal, heard, request)
    assert keyword in quip and actual in quip and "发了" not in quip and quip.count("。") == 1
    assert actual not in say(intro, reveal, "不聊这个了。", request)
    assert actual not in say(intro, "假如" + reveal, heard)
