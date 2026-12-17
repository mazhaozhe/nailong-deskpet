"""Remember claims separately from usage and keep make-believe out of the record."""
import pytest

from apps.deskpet.backend.chat_memory import MemoryFacts
from apps.deskpet.backend.chat_rules import fallback_reply


def ask(*turns):
    return fallback_reply(turns[-1], MemoryFacts(), history=turns[:-1]).reply


@pytest.mark.parametrize("person,front,back", [("任溪", "松松", "纸伞"), ("黎安", "花生", "小井")])
def test_revision_changes_credit_not_ownership(person, front, back):
    a = f"我和{person}一起写了一篇游记，开头署的是我的笔名{front}，结尾署的是他的笔名{back}。先别帮我改。"
    b = f"等等，结尾说错了。他最后没用笔名，签的是{person}。前面没变。"
    c = f"{back}是谁的笔名？文章里用了吗？"
    d = "按顺序只发实际的两个署名，中间用斜杠分开。"
    assert "游记" in ask(a) and "？" not in ask(a)
    assert person in ask(a, b) and front in ask(a, b)
    assert person in ask(a, b, c) and "没" in ask(a, b, c)
    assert ask(a, b, c, d) == front + "/" + person
    assert ask(a, d) == front + "/" + back
    assert person not in ask(a, b, "刚才只是个例子。", c)
    assert person not in ask(a, b, "换个话题。", c)
    assert front not in ask(c, d)


def test_two_places_and_noun_only():
    a = "我把阳台上那盆薄荷转了半圈，想让它朝外长。先别说怎么养。"
    b = "结果薄荷还是歪的，倒是陶罐上的小鸟正对着对面窗户，像在跟人打招呼。"
    c = "刚才那个小鸟画在哪儿？只回一个名词。"
    assert "薄荷" in ask(a) and "？" not in ask(a)
    assert "小鸟" in ask(a, b) and "陶罐" in ask(a, b)
    assert ask(a, b, c) == "陶罐"
    assert ask(a, b, "换个话题。", c) != "陶罐"
    assert ask(a, b, "刚才那个蝴蝶画在哪儿？") != "陶罐"
    role = "假装你就是那盆薄荷，跟对面说句俏皮的早安。只要一句，不用表情。"
    answer = ask(a, b, c, role)
    assert "早" in answer and "薄荷" in answer and "我" in answer
    assert sum(answer.count(c) for c in "。？！") == 1
    assert "薄荷" not in ask(role, "我叫什么名字？")


def test_light_and_shadow_title_uses_the_contrast():
    turns = ("过道的灯一盏盏亮起来，我还以为后面有人。别猜，先听我说。",
             "仔细一看，是我的玩偶挂在后面，影子比我还高。真好玩。",
             "给这个故事起个俏皮标题，只要四个汉字。")
    value = ask(*turns)
    assert len(value) == 4 and ("影" in value or "玩偶" in value)
    assert value != "玩偶影子"


def test_completed_and_pending_choices_stay_separate():
    first = "我和小燕各选了一张照片做壁纸。我选的是小猫，她选的是白云。先别推荐。"
    correction = "等等，我说她选了白云，这句不算。她只是拍了白云，还没选壁纸。"
    question = "谁已经选好了？选了什么？"
    assert "小猫" in ask(first) and "白云" in ask(first)
    assert "没选" in ask(first, correction)
    assert "小猫" in ask(first, correction, question) and "白云" not in ask(first, correction, question)
    last = ask(first, correction, question, "她拍了什么，还有哪些事没定？只用一句话。")
    assert all(piece in last for piece in ("白云", "壁纸", "没选"))
    assert last.count("。") == 1
    assert "白云" not in ask(first, correction, "换个话题。", "她拍了什么？")
