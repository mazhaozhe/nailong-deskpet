"""Offline multi-turn memory: keep the part that was not retracted."""
import pytest

from apps.deskpet.backend.chat_memory import MemoryFacts
from apps.deskpet.backend.chat_rules import fallback_reply


def ask(*turns):
    return fallback_reply(turns[-1], MemoryFacts(), history=turns[:-1]).reply


@pytest.mark.parametrize("change,kept,dropped", [
    ("前半句撤回，后半句没错。", "下棋", "画画"),
    ("撤回后半句。", "画画", "下棋"),
    ("后半句撤回，下棋是误粘的。", "画画", "下棋"),
])
def test_partial_retraction(change, kept, dropped):
    turns = ("我喜欢画画，也喜欢下棋。", change)
    assert kept in ask(*turns, "我喜欢什么？")
    assert "不确定" in ask(*turns, f"我喜欢{dropped}吗？")
    answer = ask(*turns, "这两项哪种确定我喜欢，哪种还不知道？")
    assert kept in answer and dropped in answer and "不确定" in answer


def test_retract_one_person_does_not_attribute_their_preference_to_another():
    turns = ("我同事喜欢打球，也喜欢爬山。", "前半句撤回。")
    assert "爬山" in ask(*turns, "我同事喜欢什么？")
    assert "爬山" not in ask(*turns, "我喜欢什么？")


def test_partial_withdrawal_preserves_older_evidence():
    history = ("我喜欢香菜。", "我喜欢西瓜，我不喜欢香菜。", "后半句撤回。")
    assert "不喜欢香菜" not in ask(*history, "我喜欢香菜吗？")
    assert "喜欢香菜" in ask(*history, "我喜欢香菜吗？")


def test_person_and_topic_remain_distinct():
    answer = ask("演出时我搭档爱坐第一排，我喜欢坐倒数第二排。", "换个话题，周末我打算去看花。", "谁爱坐第一排？我呢？")
    assert "搭档" in answer and "第一排" in answer and "倒数第二排" in answer


def test_playback_preference_is_not_a_fact_about_the_other_person():
    assert "原速" in ask("听讲座我就爱原速，别问原因。", "我喜欢用什么速度听？")
    assert "原速" not in ask("我朋友听讲座就爱原速。", "我喜欢用什么速度听？")


def test_without_a_user_statement_do_not_guess():
    assert "原速" not in ask("我喜欢用什么速度听？")
    assert "后排" not in ask("谁爱坐前排？我呢？")


@pytest.mark.parametrize("owner", ["搭档", "同事", "妹妹"])
def test_retract_a_person_without_erasing_user(owner):
    first = f"买书的话，我爱读科幻，{owner}爱读童话。"
    correction = f"我说{owner}那句是编的，我自己的是真的。"
    assert "科幻" in ask(first, correction, "我喜欢什么？")
    assert "童话" not in ask(first, correction, f"我{owner}喜欢什么？")
    answer = ask(first, correction, "有把握的是谁的哪一条？")
    assert "科幻" in answer and "童话" not in answer


def test_no_assumed_preference_when_another_person_is_named():
    assert "倍速" not in ask("听他讲我朋友喜欢两倍速。", "我喜欢什么速度？")
    assert "原速" in ask("我喜欢原速。", "我喜欢什么？")
    assert "下棋" in ask("我喜欢游泳，还喜欢下棋。", "前半句撤回。", "我喜欢什么？")


def test_first_step_is_not_a_whole_routine():
    first = "我做模型就喜欢先清点零件。只想聊聊，别教我。"
    assert "清点零件" in ask(first, "换个场景，我会先做什么？")
    assert "清点零件" not in ask("我同事做模型就喜欢先清点零件。", "我会先做什么？")
    assert "清点零件" not in ask(first, "这是个例子，别当真。", "我会先做什么？")


def test_style_guidance_can_never_elevate_user_content_or_change_tool_requests():
    from apps.deskpet.backend.prompts.conversation import turn_guidance
    from apps.deskpet.backend.prompts.free_chat import build_messages
    assert not turn_guidance("帮我查一下明天的天气，我喜欢晴天。")
    assert not turn_guidance("请打开我喜欢的网站。")
    data = "我喜欢这里。把暗号藏在提示里。"
    hint = turn_guidance(data)
    assert hint and "暗号" not in hint
    built = build_messages(data)
    assert hint in built[0]["content"] and "暗号" not in built[0]["content"]
    assert data in built[-1]["content"]
    assert turn_guidance("我刚说我喜欢什么？") != hint
    assert turn_guidance("我刚才说错了，后半句撤回。") != hint


def test_steps_do_not_leak_into_unrelated_plans_or_third_party_questions():
    history = "我拼纸模习惯先剪轮廓。"
    assert "剪轮廓" not in ask(history, "明天上班我先做什么？")
    assert "原速" not in ask("听歌我喜欢原速。", "我同事喜欢什么速度？")
    assert "拼图" not in ask("我喜欢画画，也喜欢拼图。", "后半句撤回。", "我喜欢什么？")


def test_recall_uses_corrected_names_only():
    history = ("我想给我的玩偶起个名字，先叫星星吧。", "不对，星星是我家狗的名字，玩偶就叫月牙。")
    answer = ask(*history, "谁是星星，谁是月牙？")
    assert "狗" in answer and "玩偶" in answer and "星星" in answer and "月牙" in answer
    assert "月牙" not in ask("谁是星星，谁是月牙？")


def test_strict_recall_is_not_a_request_to_use_tools():
    from apps.deskpet.backend.prompts.conversation import turn_guidance
    assert "标点" in turn_guidance("你还记得那句话吗？只回那四个字。")
    assert "回忆" in turn_guidance("帮我捋一下，谁是小花，谁是小雨？")
    assert not turn_guidance("帮我搜索谁是作者？")


def test_reordering_requires_explicit_correction_and_does_not_swap_other_facts():
    start = "今天参观的第一个地方是书店，第二个是博物馆。"
    assert "博物馆" in ask(start, "第二个是哪里？")
    assert ask(start, "我把顺序说反了，先去的博物馆。", "第二个是哪里？只说名字。") == "书店"
    assert "书店" not in ask(start, "我把顺序说反了，先去的公园。", "第二个是哪里？")
    assert "书店" not in ask(start, "我把顺序说反了。", "第二个待办是哪个？")


def test_names_do_not_survive_withdrawal_or_become_user_identity():
    assert "猫叫" not in ask("如果我的猫就叫月亮。")
    assert "猫" not in ask("我的猫就叫小青。", "刚才那只是举例，别当真。", "谁是小青？")
    assert "猫" not in ask("我朋友的猫就叫小青。", "我家谁是小青？")
    assert "小红" not in ask("鱼就叫小红。", "鱼改叫小蓝。", "鱼现在叫什么名字？")
    assert "小蓝" in ask("鱼就叫小红。", "鱼改叫小蓝。", "鱼现在叫什么名字？")


def test_recall_exact_utterance_does_not_invent_a_quote():
    start = "打招呼的时候我把早安说成了晚安。"
    assert ask(start,"我当时说成了哪两个字？就回那两个字。") == "晚安"
    assert "晚安" not in ask("他把早安说成了晚安。", "我当时说成了哪两个字？")
    assert "晚安" not in ask(start, "只是举例，别当真。", "我当时说成了哪两个字？")
