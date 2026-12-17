"""Source-bound schedules in documents and pasted messages."""
from datetime import date

import pytest

from apps.deskpet.backend.notice_actions import NoticeEvidence
from apps.deskpet.backend.notice_document_agent import ExtractedTask, _task_time


def schedule(text, action, time, proposed="上午"):
    task = ExtractedTask(text=action, category="other", evidence_ids=["1"],
                         action_evidence=action, time_hint=proposed, time_evidence=time)
    indexed = NoticeEvidence(text)
    return _task_time(task, [indexed], {"今天": date(2028, 2, 28), "明天": date(2028, 2, 29)}, deadline=None)


@pytest.mark.parametrize("period", ["早上", "下午", "傍晚", "晚上"])
def test_schedule_does_not_lose_part_of_day(period):
    action = "请把门牌递到后勤处"
    row = f"明天{period}，{action}"
    due, hint, _ = schedule(row, action, row)
    assert not due and hint and period in hint and ("明天" in hint or "2028-02-29" in hint)


@pytest.mark.parametrize("note", ["脚注乙", "注3", "备注A"])
def test_schedule_can_follow_an_explicit_unique_footnote_link(note):
    action = "把红色的餐盒交到回收处"
    when = "明天早上交餐盒即可"
    text = f"通知日期 2028年2月28日\n你 A-15 {action}。见{note}。\n店员 A-16 负责登记。\n{note}  {when}，不用清洗。"
    due, hint, _ = schedule(text, action, when)
    assert not due and hint == "2028-02-29 早上"
    for invalid in (text.replace("见"+note, "见注9"), text + f"\n{note} 明天下午再交。",
                    text.replace("见"+note, "另一个人的时间见"+note), text + f"\n店员也见{note}。"):
        assert schedule(invalid, action, when)[:2] == (None, None)


def test_schedule_cannot_be_assigned_to_the_neighboring_task():
    action = "你把座椅搬进大厅"
    when = "明天上午负责安装座椅"
    assert schedule(f"{action}。\n管理员{when}。", action, when)[:2] == (None, None)
    assert schedule(f"{action}。见注2。\n注2 管理员{when}。", action, when)[:2] == (None, None)
