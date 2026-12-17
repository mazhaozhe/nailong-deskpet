from apps.deskpet.backend.chat_memory import MemoryFacts
from apps.deskpet.backend.chat_rules import fallback_reply


def test_correction():
    history = ["明天想去美术馆。", "不去美术馆了，改去游泳馆。", "要后天，不是明天。"]
    reply = fallback_reply("所以哪一天，去哪里？", MemoryFacts(), history=history).reply
    assert "游泳馆" in reply and "后天" in reply and "明天" not in reply
    assert "游泳馆" not in fallback_reply("去哪？", MemoryFacts()).reply


def test_no_fake_action():
    assert "？" not in fallback_reply("我有点烦，只想有人听。", MemoryFacts()).reply
    assert "困" in fallback_reply("我不是不开心，只是困。", MemoryFacts()).reply
    assert "待办" not in fallback_reply("别一直提待办。", MemoryFacts()).reply

def test_destination_without_place_suffix():
    history = ['周五去西站。','不去西站了，改去花鸟市场旁边。']
    reply = fallback_reply("我决定去哪？", MemoryFacts(), history=history).reply
    assert "花鸟市场旁边" in reply and "西站" not in reply


import pytest


@pytest.mark.parametrize('first,second,ask,want,avoid', [
    ('我叫小康。','别叫我小康，叫我小岚。','我叫什么？','小岚','小康'),
    ('我叫小池。','不再叫我小池。','还记得我的称呼吗？','不确定','小池'),
    ('周六去美术馆。','周六改成周日，地点改成图书馆。','哪天去哪？','周日去图书馆','美术馆'),
    ('明天去花店。','我不去花店了。','我要去哪？','不确定','花店'),
    ('我周五去体育馆。','我朋友周日去图书馆。','我哪天去哪？','周五去体育馆','周日'),
    ('我周三去博物馆。','周四去图书馆吗？','我哪天去哪？','周三去博物馆','周四'),
    ('我好困。','只想有人听。','现在还是有点紧张。','听','？'),
    ('本周六去咖啡馆。','地点改到南站。','去哪？','南站','咖啡馆'),
    ('改叫我小雨。','今天真热。','你还记得我的名字吗？','小雨','没太听明白'),
    ('周日去电影院。','周六，不是周日。','哪天去？','周六','周日'),
    ('我有点难过。','我不用建议。','真好，又排了三个小时。','反话','恭喜'),
    ('考试没通过。','成绩更正了。','其实我通过了！','终于','失落')
])
def test_dialogues(first,second,ask,want,avoid):
    reply = fallback_reply(ask,MemoryFacts(),previous=second,history=[first,second]).reply
    assert want in reply and avoid not in reply


@pytest.mark.parametrize('history,ask,want,avoid', [
    (['周四去水族馆，今天有点累。'], '哪天去哪？', '周四去水族馆', '今天'),
    (['周三去咖啡馆。', '不是周三，具体哪天还没定。'], '哪天去？', '没定', '周三'),
    (['我周二去科技馆，朋友周三去南站。'], '我去哪？', '周二去科技馆', '南站'),
    (['明天去南站。','不是明天了，时间待定。'], '什么时候去？', '没定', '明天'),
    (['刚才只是想倾诉。'], '太棒了，排了两小时刚好关门。别给建议。', '两小时', '？'),
    (['周六去美术馆。'], '今天不是很开心。', '听', '美术馆'),
    (['周一去北站。'], '改到周四。', '周四去北站', '周一'),
    (['周二去东站。'], '别问我问题，我只想说说。', '陪', '？'),
])
def test_conversation_scope(history, ask, want, avoid):
    reply = fallback_reply(ask, MemoryFacts(), previous=history[-1], history=history).reply
    assert want in reply and avoid not in reply


@pytest.mark.parametrize("history, question, required, excluded", [
    (["叫我小芹。我周三去展览馆，室友周日去西站。", "我不去展览馆了，换成科技馆，周四去。"],
     "我叫什么？哪天去哪？", ("小芹", "科技馆", "周四"), ("周日", "展览馆", "西站")),
    (["我周三去书店。", "之前的行程取消了，新日期和地点都没定。"],
     "哪天去哪？", ("没定",), ("周三", "书店")),
    (["我周二去公园。", "我的行程取消了。", "我周日去电影院。"],
     "哪天去哪？", ("周日", "电影院"), ("周二", "公园")),
    (["我周二去公园。", "室友的行程取消了。"], "哪天去哪？", ("公园", "周二"), ("没定",)),
    (["我周二去公园。", "行程取消了吗？"], "哪天去哪？", ("公园", "周二"), ("没定",)),
    (["我周二去公园。", "行程没有取消。"], "哪天去哪？", ("公园", "周二"), ("没定",)),
    (["我周二去公园。", "要不改去西站吗？"], "哪天去哪？", ("公园", "周二"), ("西站",)),
    (["周一去体育馆。", "鞋换成蓝色。"], "什么时候去？", ("体育馆", "周一"), ("蓝色",)),
    (["我周一去花店。", "地点还没定。"], "哪天去哪？", ("周一", "没定"), ("花店",)),
    (["我周日去书店。", "行程取消了。"], "明天会下雨吗？", ("天气",), ("书店",)),
    (["只听我说就好。"], "我还在生气。", ("听",), ("？", "建议")),
    (["我很生气。"], "刚才的气已经消了。", ("松",), ("？", "怎么了")),
    (["我很生气。"], "现在不生气了。", ("松",), ("？", "怎么了")),
    (["我很生气。"], "气还没消，别追问。", ("听",), ("松了", "？")),
])
def test_plan_and_emotion_updates(history, question, required, excluded):
    answer = fallback_reply(question, MemoryFacts(), previous=history[-1], history=history).reply
    assert all(word in answer for word in required), answer
    assert all(word not in answer for word in excluded), answer
