"""Offline, no generated model responses. Facts are scoped to genuine user statements."""
import pytest

from apps.deskpet.backend.chat_memory import MemoryFacts
from apps.deskpet.backend.chat_rules import fallback_reply


@pytest.mark.parametrize("history, ask, expected, forbidden", [
    (["我叫小宝。", "我叫你早点休息。"], "我的名字是什么？", ["小宝"], ["早点休息"]),
    (["我周三去南站。", "我表姐周五去书店。"], "我哪天去哪？", ["周三", "南站"], ["书店", "周五"]),
    (["我周日去公园。", "我表弟的行程取消了。"], "去哪？", ["公园"], ["没定"]),
    (["我喜欢烤红薯。"], "我不是说过不喜欢烤红薯了吗？", ["不喜欢"], ["说喜欢"]),
    (["我喜欢葡萄。", "我不是说过不喜欢葡萄了吗？"], "我喜欢什么？", ["不确定"], ["喜欢葡萄"]),
    (["我负责签到，阿兰负责调试。"], "我做到了！", ["终于"], ["你管"]),
    (["我喜欢喝牛奶。"], "明天还是后天去看电影？", [], ["牛奶", "更喜欢"]),
    (["我叫阿六。", "举个例子，假设我叫可可。", "那只是个例子。"], "我叫什么？", ["阿六"], ["可可"]),
    (["我周三去公园。", "我朋友周五去书店，我周日改去美术馆。"], "我去哪？", ["周日", "美术馆"], ["公园", "书店"]),
    (["假设我叫小江，我周五去机场。", "那是个例子。"], "我叫什么？", ["不确定"], ["小江"]),
    (["举个例子，假如我周日去图书馆。"], "我去哪？", [], ["图书馆", "周日"]),
    (["我叫阿冉。", "假如我叫可可。"], "我的名字是什么？", ["阿冉"], ["可可"]),
    (["我叫小陆。", "刚才是练台词，别当真。"], "我叫什么？", ["不确定"], ["小陆"]),
    (["朋友说我叫你早点休息。"], "我叫什么？", ["不确定"], ["早点"]),
    ([], "我以前跟你说过名字和假期计划吗？", ["名字", "计划"], ["从来", "没告诉"]),
    (["我负责接待，小姜负责签到。", "我和小姜的分工说反了，我管签到，小姜做接待。"],
     "我们分别负责什么？", ["你管签到", "小姜", "接待"], ["你管接待"]),
    (["我管开场，阿晶管收尾。"], "谁负责收尾？", ["阿晶"], ["我", "你"]),
    (["我负责灯光，小何负责海报。", "我不负责灯光了。"], "我负责什么？", ["不确定"], ["你负责灯光"]),
    (["我喜欢冰柠茶。", "我不是说过不喜欢热的吗？"], "冰的还是热的？", ["冰"], ["热"]),
    (["我更喜欢红色的。", "其实我更喜欢绿色。"], "我选红色还是绿色？只说选项。", ["绿色"], ["红色"]),
    (["我妹妹喜欢葡萄。"], "我喜欢苹果还是葡萄？", ["不确定"], ["你喜欢葡萄"]),
    (["我喜欢喝橙汁。", "不喜欢橙汁了。"], "我喜欢什么？", ["不确定"], ["你喜欢橙汁"]),
    (["我表姐喜欢徒步，我周末一般看书。", "她又说自己喜欢越野。"],
     "我说过自己喜欢什么运动吗？", ["表姐"], ["你喜欢越野", "你喜欢徒步"]),
    (["周五下午的讲座我不参加了。", "改主意了，我还是去，还是周五下午。"],
     "我要去吗，什么时候？", ["去", "周五下午", "讲座"], ["不去"]),
    (["周六晚上的舞会我不去了。", "我朋友还是决定参加。"], "我还去吗？", ["不去"], ["你去"]),
    (["只想吐槽，别支招。"], "打印到最后一页又卡住，真顺利啊。", ["听"], ["恭喜", "？", "建议"]),
    (["别给建议，听我讲就行。", "然后我又摔了一跤，真顺。"], "现在想想倒有点好笑。", ["笑"], ["生气", "？"]),
    (["不想听建议。"], "现在我想听建议了，先做哪个待办？", ["清单"], ["听着"]),
])
def test_recall_without_guessing(history, ask, expected, forbidden):
    response = fallback_reply(ask, MemoryFacts(), history=history, previous=history[-1] if history else "")
    assert all(x in response.reply for x in expected), response.reply
    assert not any(x in response.reply for x in forbidden), response.reply


@pytest.mark.parametrize("start, follow, expected", [
    ("周三去花店。", "不去花店了，改去书店。", "书店"),
    ("这次行程取消了，时间和地点都没定。", "现在我哪天去哪？", "没定"),
    ("我负责音响，小田负责灯光。", "说反了，我负责灯光，小田负责音响。", "灯光"),
])
def test_acknowledgement_then_followup_are_distinct(start, follow, expected):
    first = fallback_reply(start, MemoryFacts()).reply
    second = fallback_reply(follow, MemoryFacts(), history=[start], previous=start).reply
    assert expected in second
    assert second != first and second[:4] != first[:4]


def test_listening_responds_to_bad_timing_without_followup_question():
    first = "刚把被子晒出去就下雨，真会挑时候。只想吐槽，别问。"
    response = fallback_reply(first, MemoryFacts()).reply
    assert "下雨" in response and "？" not in response
    answer = fallback_reply("现在想想又挺好笑了。", MemoryFacts(), history=[first]).reply
    assert "笑" in answer and "？" not in answer and answer[-5:] != response[-5:]
