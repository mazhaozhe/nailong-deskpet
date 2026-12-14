"""Run the offline session path using only user statements."""
import pytest

from apps.deskpet.backend.chat_memory import MemoryFacts
from apps.deskpet.backend.chat_rules import fallback_reply


def answer(ask, *history):
    return fallback_reply(ask, MemoryFacts(), previous=history[-1] if history else "", history=history).reply


@pytest.mark.parametrize("history,ask,needed,forbidden", [
    (["我很喜欢奶茶。", "我不喜欢洋葱。"], "你还记得我喜欢什么吗？", ["奶茶"], ["洋葱"]),
    (["我喜欢泡茶。", "我表弟喜欢露营。"], "我表弟喜欢什么？", ["露营"], ["泡茶"]),
    (["我喜欢泡茶。", "我表弟喜欢露营。", "我表弟喜欢什么？"], "我自己呢？", ["泡茶"], ["露营"]),
    (["我同桌喜欢滑板。", "我室友喜欢曲奇。"], "我同桌喜欢什么", ["滑板"], ["曲奇"]),
    (["我喜欢龙眼。", "我不再喜欢龙眼了。"], "我还喜欢龙眼吗？", ["不", "龙眼"], ["当然"]),
    (["我不喜欢芒果。", "我现在喜欢芒果了。"], "我喜欢芒果吗？", ["喜欢芒果"], ["不喜欢"]),
    (["我喜欢爬山。"], "我朋友喜欢什么？", ["不确定"], ["爬山"]),
    (["我喜欢咖啡。", "我朋友不喜欢咖啡。"], "我还喜欢咖啡吗？", ["喜欢咖啡"], ["不喜欢"]),
    (["我喜欢蓝莓。", "我也喜欢杨桃。", "我不喜欢杨桃了。"], "我喜欢什么？", ["蓝莓"], ["杨桃"]),
    (["我喜欢咖啡。", "我喜欢什么", "我喜欢榛子吗？"], "我喜欢什么？", ["咖啡"], ["榛子", "喜欢什么"]),
    (["我喜欢香蕉。", "我室友喜欢榴莲。"], "我室友喜欢香蕉吗？", ["不确定"], ["你室友喜欢香蕉"]),
    (["我喜欢榛子。", "我不喜欢橙子。"], "我不喜欢什么？", ["橙子"], ["榛子"]),
    (["我堂姐喜欢排球。", "她现在不喜欢排球了。"], "我堂姐还喜欢排球吗？", ["不", "排球"], ["当然"]),
    (["我喜欢乌梅。", "假设我喜欢糯米。"], "我喜欢什么？", ["乌梅"], ["糯米"]),
    (["我喜欢乌梅。", "我喜欢糯米。", "刚才只是个例子。"], "我喜欢什么？", ["乌梅"], ["糯米"]),
])
def test_question_targets_the_right_person_and_fact(history, ask, needed, forbidden):
    reply = answer(ask, *history)
    assert all(w in reply for w in needed) and not any(w in reply for w in forbidden), reply


def test_no_assumption_without_a_topic():
    assert "喜欢" not in answer("我自己呢？", "我同事负责演讲。")


def test_refusal_does_not_become_positive():
    reply = answer("我不喜欢喝果汁。")
    assert "不喜欢" in reply and "果汁" in reply


@pytest.mark.parametrize("first,second", [
    ("我喜欢下棋。", "我表妹喜欢唱歌。"),
    ("我喜欢喝牛奶。", "我同事喜欢滑雪。"),
    ("我朋友喜欢露营。", "我同桌喜欢音乐。"),
])
def test_two_people_get_distinct_acknowledgements(first, second):
    one = answer(first)
    two = answer(second, first)
    assert one[:3] != two[:3]
    assert not any(x in two for x in ("不一样", "肯定", "一定", "你们都", "记住了"))


def test_unknown_person_in_question_does_not_default_to_user():
    assert "不确定" in answer("我姑姑喜欢什么？", "我喜欢蛋糕。")


def test_unspecified_subject_does_not_update_others():
    reply = answer("我朋友还喜欢冰球吗？", "我朋友喜欢冰球。", "不喜欢冰球了。")
    assert "不喜欢" not in reply


def test_question_without_punctuation_is_not_a_quoted_fact():
    reply = answer("我还喜欢什么？", "我喜欢网球。", "我是不是喜欢篮球", "我喜欢什么")
    assert "网球" in reply and "篮球" not in reply


def test_retraction_of_an_example_in_same_turn_keeps_previous_facts():
    answer_now = answer("我喜欢什么？", "我喜欢气泡水。", "举个例子，我喜欢抹茶，别当真。")
    assert "气泡水" in answer_now and "抹茶" not in answer_now


@pytest.mark.parametrize("clarification", [
    "我只是在举例，别当真。", "刚才是练台词，别当真。", "我在举个例子呢，别当真。",
    "那只是个假设。", "只是举个例子而已，别当我的资料。",
])
def test_followup_example_disclaimer_retracts_previous_fact(clarification):
    reply = answer("我喜欢什么？", "我喜欢栗子。", "我喜欢滑冰。", clarification)
    assert "栗子" in reply and "滑冰" not in reply


@pytest.mark.parametrize("example", [
    "假设我喜欢滑冰，别当真。", "举个例子，我喜欢滑冰，别当真。",
    "我举个例子说我喜欢滑冰，别当真。"
])
def test_current_example_does_not_clear_unrelated_prior_fact(example):
    assert "栗子" in answer("我喜欢什么？", "我喜欢栗子。", example)
