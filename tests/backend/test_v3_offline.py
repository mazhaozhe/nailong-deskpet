"""Only the local path. Novel actions and matched non-orders."""
import pytest
from apps.deskpet.backend.notice_rules import parse_notice_by_rules


@pytest.mark.parametrize("source,needed,period", [
    ("明天傍晚把晾衣架推到侧门，挂钩朝外。", ("晾衣架", "侧门", "挂钩朝外"), "傍晚"),
    ("今天早上把雨布系在车尾，松紧别改。", ("雨布", "车尾", "松紧别改"), "早上"),
    ("请把背板的旧漆刮掉，在原地涂两层新漆。", ("刮掉", "两层"), None),
    ("把灰色垫片暂时嵌入凹槽，不要压紧。", ("垫片", "不要压紧"), None),
    ("请把底边涂白，花纹别动。", ("涂白", "花纹别动"), None),
    ("把那张表格的漏项补齐，附上编号 A-7。", ("表格", "A-7"), None),
])
def test_physical_request(source, needed, period):
    item, = parse_notice_by_rules(source).items
    assert all(word in item.text for word in needed)
    assert not item.deadline_hint
    if period:
        assert period in item.time_hint


@pytest.mark.parametrize("source", [
    "她明天傍晚把晾衣架推到侧门。", "你把雨布系在车尾了吗？", "不要把垫片嵌入凹槽。",
    "明天把灯移到桌上这事取消。", "示例：请把底边涂白。", "我已经把旧漆刮掉。",
    "如果把雨布系在车尾会怎样？", "据说他把新款发给部门了。", "不需另行回复。",
    "请把这个问题留到以后再说吗？", "把台灯移到窗口。算了，这件事不用做了。",
])
def test_no_duty(source):
    assert not parse_notice_by_rules(source).items


def test_date_in_object_is_not_a_schedule():
    item, = parse_notice_by_rules("把这个编号记进今天的登记簿。").items
    assert "今天的登记簿" in item.text and item.time_hint is None

