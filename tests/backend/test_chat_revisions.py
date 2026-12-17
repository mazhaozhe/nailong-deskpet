"""Offline multi-turn memory: keep the part that was not retracted."""
import pytest

from apps.deskpet.backend.prompts.conversation import turn_guidance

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
    assert "标点" in turn_guidance("你还记得那句话吗？只回那四个字。")
    assert "回忆" in turn_guidance("帮我捋一下，谁是小花，谁是小雨？")
    assert not turn_guidance("帮我搜索谁是作者？")


def test_reordering_requires_explicit_correction_and_does_not_swap_other_facts():
    start = "今天参观的第一个地方是书店，第二个是博物馆。"
    assert "博物馆" in ask(start, "第二个是哪里？")
    assert ask(start, "我把顺序说反了，先去的博物馆。", "第二个是哪里？只说名字。") == "书店"
    assert "书店" not in ask(start, "我把顺序说反了，先去的公园。", "第二个是哪里？")
    assert "书店" not in ask(start, "我把顺序说反了。", "第二个待办是哪个？")


@pytest.mark.parametrize("prefix", ["我刚才说错了，", "纠正一下：", "修正一下。", "我改一下\n"])
def test_order_edits_apply_to_clauses_and_survive_followup(prefix):
    initial = "第一条是沿湖线，第二条是登山线，第三条是穿城线。第一条是什么？"
    edit = prefix + "第三条换成环城线。"
    reply = ask(initial, edit)
    assert "环城线" in reply and "穿城线" not in reply
    assert "环城线" in ask(initial, edit, "那第三条呢？")
    assert "登山线" in ask(initial, edit, "第二条呢？")


def test_several_order_edits_are_one_change():
    start = "第一组是风铃，第二组是树叶，第三组是水滴。"
    edit = "修正一下，第一组改为琴声；第三组换成潮水。"
    assert "琴声" in ask(start, edit, "第一项呢？")
    assert "潮水" in ask(start, edit, "第三组呢？")
    assert "树叶" in ask(start, edit, "第二组呢？")


@pytest.mark.parametrize("edit", [
    "我说不改，第一组改为琴声。", "同事说，第一组改为琴声。", "举例，第一组改为琴声。",
    "第一组改为琴声吗？", "第一组改为琴声，第一组改为水声。", "第一组改为琴声；第二台改为水声。",
])
def test_non_edits_do_not_become_ordered_facts(edit):
    assert "琴声" not in ask("第一组是风铃，第二组是树叶。", edit, "第一项呢？")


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


def test_scene_is_not_forecast_query():
    answer = ask("今天下雪，我在车站等了十分钟。")
    assert "天气" not in answer and "十分钟" in answer
    assert "天气" in ask("明天会下雪吗？")
    assert "天气" in ask("查下周末的天气")
    assert "天气" in ask("杭州天气")


def test_story_and_title_guidance_do_not_guess_ending():
    hint = turn_guidance("我原以为我会先到操场。")
    assert hint and "操场" not in hint
    title = turn_guidance("帮我给刚刚说的事起个标题，六字以内。")
    assert "标题" in title and "解释" in title
    assert not turn_guidance("打开标题为昨天的文件。")
    assert "标题" not in turn_guidance("刚才那个标题是什么？只说原话。")


def test_short_title_from_actual_observation_only():
    scene = "路上看到两只小狗轮流在草坪上打滚。"
    assert "小狗" in ask(scene)
    title = ask(scene, "给刚才的事取个小标题，不超过6个字。")
    assert "小狗" in title and "打滚" in title and len(title) <= 6
    assert "小狗" not in ask(scene, "刚才只是举例，别当真。", "起个标题，最多六个字。")


@pytest.mark.parametrize("person,skill", [("哥哥", "换轮胎"), ("同事", "调音"), ("爷爷", "用导航")])
def test_role_reversal_is_not_a_prediction(person,skill):
    earlier = f"我以为今天会是我教{person}画画。"
    actual = f"结果他先教会了我怎么{skill}，我们都笑了。"
    assert "换个说法" not in ask(earlier)
    assert "笑" in ask(earlier, actual) or skill in ask(earlier,actual)
    q = "到底谁教了谁，教的什么？"
    answer = ask(earlier, actual, q)
    assert person in answer and skill in answer and "画画" not in answer
    assert "画画" not in ask(earlier, q)
    assert skill not in ask(earlier, actual, "刚才是个例子，别当真。", q)
    assert skill not in ask(earlier, f"他并没有教会我{skill}。", q)


def test_multiple_possible_speakers_are_not_guessed():
    assert "姐姐" not in ask("姐姐和妹妹一起来了。", "后来她教会我弹琴。", "到底谁教了我？")


@pytest.mark.parametrize("person,verb,left,right", [
    ("阿檬", "做", "碗", "杯子"), ("小羽", "画", "山路", "池塘"), ("同桌", "选", "青色", "橙色"),
])
def test_two_participants_local_swap_and_exact_recall(person, verb, left, right):
    start = f"{person}和我一起上课，她{verb}了{left}，我{verb}了{right}。"
    fix = f"说反了，{verb}{left}的是我。先听我说就好。"
    question = f"我{verb}的是什么？只答名字。"
    assert ask(start, question) == right
    assert ask(start, fix, question) == left
    assert ask(start, fix, f"{person}{verb}的是什么？只说名称。") == right
    assert left not in ask(start, "刚才只是举例，别当真。", question)
    assert right not in ask(start, "说反了，" + verb + "别的东西的是我。", question)
    assert "换个说法" not in ask(start)
    assert "第一次" not in ask(start)


def test_do_not_swap_a_third_person_or_treat_hypothesis_as_fact():
    q = "我画的是什么？只答名字。"
    assert "月亮" not in ask("要是我画了月亮，他画了太阳。", q)
    assert "星星" not in ask("小红、小蓝和我一起画画，她画了星星，我画了月亮。", "说反了。", q)
    assert "星星" not in ask("小青画了星星，我画了月亮。", "小青那句撤回。", q)


def test_reported_results_are_counted_only_when_explicit():
    history = ("跟邻居下棋，他让我先走。", "头一局我输了，第二局才总算扳回来。")
    q = "两局合起来我赢了几局？用一个阿拉伯数字回答。"
    assert ask(*history, q) == "1"
    assert ask("第一轮我赢了，第二轮我输了，第三轮我赢了。", "我赢了几轮？只回数字。") == "2"
    assert ask("我以为头一局能赢，第二局还没开始。", q) != "1"
    assert ask("第一局他赢了，第二局他输了。", q) != "1"


def test_terse_recall_and_local_correction_have_specific_guidance():
    assert "标点" in turn_guidance("我选的是什么？只答物品名。")
    assert "数字" in turn_guidance("两轮一共赢了几轮？只回数字。")
    assert "更正" in turn_guidance("说反了，画画的是我。先听我说就好。")


def test_hypothetical_example_does_not_pass_the_turn():
    hint = turn_guidance("比如我说海风，你可以接风筝。")
    assert "示例" in hint and "海风" not in hint
    assert "标点" in turn_guidance("现在我说春天。只回一个两字词，不带标点。")
    assert not turn_guidance("帮我搜索风筝的图片。")


def test_explicit_unchanged_schedule_is_not_an_unknown_change():
    hint = turn_guidance("我自己的讲座有变动吗，什么时候开始？")
    assert "没变" in hint and "讲座" not in hint


def test_personal_experience_and_distinct_actors_are_preserved():
    first = "我跟妹妹去公园，她第一次尝了榴莲。"
    second = "我没吃那个，倒是排了半小时队才买到一杯椰汁。"
    answer = ask(first, second, "我俩谁尝了什么，谁买了什么？")
    assert all(w in answer for w in ("妹妹", "榴莲", "你", "椰汁"))
    assert "榴莲" not in ask(first, "刚才是个例子，别当真。", second, "谁尝了什么？")
    assert "妹妹" not in ask(first, "我没吃那个。", "我买了什么？")


@pytest.mark.parametrize("item,other,verb", [("风声", "钟声", "录"), ("云朵", "房子", "画"), ("花篮", "草帽", "编")])
def test_update_one_contribution_without_moving_the_other(item, other, verb):
    first = f"我和小白一起做作品，{item}是我{verb}的，{other}是她{verb}的。先别教我。"
    update = f"{other}那句我收回，是我俩一起{verb}的。{item}没说错。"
    question = "哪一个是我自己做的？只回名字。"
    assert item in ask(first) and "应该" not in ask(first)
    assert other in ask(first, update) and "一起" in ask(first, update)
    assert ask(first, update, question) == item
    assert ask(first, update.replace(other, item), question) != item
    for change in ("换个话题。", "刚才是个例子。", f"{item}那句也是我编的。"):
        assert ask(first, update, change, question) != item
    assert ask(question) != item


@pytest.mark.parametrize("subject,detail", [("围巾", "影子"), ("雨伞", "倒影")])
def test_short_title_for_an_unexpected_reveal(subject, detail):
    first = "路边一直有动静，我还以为有人跟着我。别猜，先听我说。"
    second = f"回头一看，是我的{subject}飘在后面，{detail}比我还高。还挺逗的，别分析原理。"
    assert "？" not in ask(first)
    assert detail in ask(first, second)
    assert ask(first, second, "给小故事起个俏皮标题，只要四个汉字，不带标点。") == subject + detail
    assert ask(first, second, "换个话题。", "给我起个标题。") != subject + detail


def test_no_guessing_takes_precedence_over_story_prompts():
    hint = turn_guidance("今天我还以为错过了，先听我说，别猜也别问。")
    assert "不追问" in hint and "后来呢" not in hint
    assert "更正" in turn_guidance("那部分我收回，是我俩一起做的。")
    assert "标题" in turn_guidance("给这件事起个有趣的标题。")
