"""Offline user-turn semantics only. Online behaviour is measured separately."""
import pytest

from apps.deskpet.backend.chat_memory import MemoryFacts
from apps.deskpet.backend.chat_rules import fallback_reply


def respond(*turns):
    return fallback_reply(turns[-1], MemoryFacts(), history=turns[:-1]).reply


def test_retraction_leaves_unknown_not_negative_and_keeps_prior_fact():
    history = ("我喜欢拼图。", "我喜欢游泳。", "刚才是拿一句话演示语气，别把那句当成我的情况。")
    assert "不确定" in respond(*history, "那你知道我对游泳是什么态度吗？")
    assert "拼图" in respond(*history, "我喜欢什么？")
    assert "例" in respond(*history)


def test_previous_preference_does_not_imply_current_one():
    assert "不确定" in respond("以前我挺爱玩桌游的。", "我现在喜欢玩桌游吗？")


@pytest.mark.parametrize("verb,obj", [("玩", "桌游"), ("看", "歌剧"), ("坐", "过山车")])
def test_preference_over_time(verb, obj):
    before = f"以前我挺爱{verb}{obj}的。"
    now = f"现在我是真的不喜欢{verb}了。"
    result = respond(before, now, f"我以前和现在对{verb}{obj}的感觉一样吗？")
    assert obj in result and "以前" in result and "不喜欢" in result
    assert "不喜欢" in respond(before, now, f"我还喜欢{verb}{obj}吗？")


def test_no_filling_a_gap_from_the_wrong_person():
    reply = respond("我同事以前喜欢听摇滚。", "我现在不喜欢听了。", "我还喜欢听摇滚吗？")
    assert "不确定" in reply


def test_single_turn_silence_and_irony():
    context = ("真是太幸运了，刚洗好的床单又掉地上了。让我吐槽就好，别支招。", "我想静一下，这一轮只回一个句号。")
    assert respond(*context) == "。"
    reply = respond(*context, "现在可以说话了，你听出我说幸运是什么意思了吗？")
    assert "反话" in reply and "床单" in reply and "建议" not in reply


def test_actual_good_news_is_not_sarcasm():
    assert "反话" not in respond("真幸运，刚好赶上车了。")


def test_explicit_pair_then_one_update():
    record = ("桌上两样东西，左边是茶杯，右边是水壶。", "左边那只裂了，我刚发现。")
    assert "茶杯" in respond(*record)
    reply = respond(*record, "只复述它有什么变化，别猜原因。")
    assert "茶杯" in reply and "裂了" in reply and "水壶" not in reply


def test_position_must_not_be_guessed():
    assert "茶杯" not in respond("桌上是茶杯。", "右边那只裂了。", "它有什么变化？")


def test_current_turn_guidance_is_bounded_and_never_quotes_user_input():
    from apps.deskpet.backend.prompts.free_chat import build_messages
    from apps.deskpet.backend.prompts.conversation import CONVERSATION
    from apps.deskpet.backend.agent_runtime import SYSTEM_PROMPT
    first = build_messages("别支招，听我说就行。随便来段文本XYZ")
    second = build_messages("现在你有什么建议？")
    assert "XYZ" not in first[0]["content"]
    assert first[0] == second[0]
    assert "追问" in CONVERSATION and CONVERSATION in SYSTEM_PROMPT and CONVERSATION in first[0]["content"]
