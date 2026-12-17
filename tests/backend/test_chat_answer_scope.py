"""Shared turn instructions. Verify the contract without inventing a model reply."""
import pytest

from apps.deskpet.backend.prompts.conversation import turn_guidance
from apps.deskpet.backend.prompts.free_chat import build_messages


@pytest.mark.parametrize("message,part", [
    ("去海边还是去爬山，哪件定了？只告诉我敲定的部分。", "未定"),
    ("别给建议，只说已经确认的安排。", "未定"),
    ("想好的是调座位还是换场？只答确定的。", "未定"),
    ("这话是在笑谁？只答对象，别帮我分析。", "对象"),
    ("这段话影射的是什么？只回答指向，不用建议。", "对象"),
    ("用我的口气写一句给同事的吐槽，要提小火车。", "引导语"),
    ("给我一句不含建议的总结，要带上没决定的部分。", "一句"),
    ("名字现在归队徽，开头那张依然没定名，另一张照旧。", "更正"),
    ("她建议撤掉前奏，我决定保留结尾，别把两件事混了。", "决定"),
])
def test_requested_answer_has_priority_over_background(message, part):
    tip = turn_guidance(message)
    assert part in tip
    assert len(tip) <= 160
    assert tip in build_messages(message)[0]["content"]


@pytest.mark.parametrize("message", [
    "帮我搜索这件事，只告诉我确定的部分。",
    "请发送一句总结给小李。",
    "查询文件，只回答名字。",
    "打开我写的那条消息。",
])
def test_actual_operations_dont_inherit_style_only_contracts(message):
    assert not turn_guidance(message)


def test_scope_is_per_turn_and_not_a_channel_for_user_text():
    first = "只说确认的那一件。蓝湾2029x。"
    one = build_messages(first)
    assert "蓝湾2029x" not in one[0]["content"]
    assert "未定" in turn_guidance(first)
    next_turn = build_messages("这回都说说。", history=[{"role": "user", "content": first}])
    assert next_turn[0] == build_messages("这回都说说。")[0]
