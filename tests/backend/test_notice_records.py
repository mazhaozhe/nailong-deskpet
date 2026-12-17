"""Source-bound assignment rows, versioned work orders and OCR instructions."""
from datetime import datetime

import pytest

from apps.deskpet.backend.notice_actions import NoticeEvidence
from apps.deskpet.backend.notice_document_agent import DocumentCandidate
from apps.deskpet.backend.notice_document_service import _local_items, _checklist
from apps.deskpet.backend.notice_projection import project
from apps.deskpet.backend.notice_rules import parse_notice_by_rules
from apps.deskpet.backend.schemas import NoticeParseResponse


def document(*texts):
    blocks = [DocumentCandidate(str(i), t, "other", f"第 {i} 页", t, ocr=i == 1)
              for i, t in enumerate(texts, 1)]
    items = _local_items(blocks, {}, None)
    return project(NoticeParseResponse(data=_checklist(items), mode="rules"), source_text="\n".join(texts),
                   now=datetime.fromisoformat("2027-12-31T23:40:00+08:00"))


@pytest.mark.parametrize("owner,material,variant", [
    ("经手人", "布料", "米白 19"), ("执行人", "样品", "青灰 23"), ("负责人", "纸张", "淡蓝 03"),
])
def test_header_is_scoped_to_the_readers_row(owner, material, variant):
    row = f"你 | {variant} | 正面向内叠好"
    text = f"明早 / 第一组\n{owner} | {material} | 处理方式\n{row}\n小青 | 米白 18 | 裁开\n"
    item, = document(text).data.items
    assert all(p in item.text for p in [variant, material, "正面向内叠好"])
    assert item.time_hint == "2028-01-01 早上" and item.needs_review
    ev = NoticeEvidence(text)
    assert ev.resolve_action(row, f"明早把{variant}正面向内叠好")
    assert not ev.resolve_action(row, f"明早把{variant}裁开")
    assert not ev.resolve_action(row, "明早把米白 18 正面向内叠好")
    for bad in [text.replace("你 |", "他 |"), text.replace("叠好", "不用叠好"), "示例：\n" + text]:
        assert not document(bad).data.items


def test_local_placement_constraint_in_image_is_not_a_second_order():
    text = "补充\n你负责\n另请把17 号书签放进蓝盒。\n不要放进白盒。"
    item, = document(text).data.items
    assert all(x in item.text for x in ["17", "书签", "蓝盒", "不要放进白盒"])
    assert not item.time_hint and not item.deadline_hint
    assert not document(text.replace("另请把", "不要把")).data.items
    assert not document(text.replace("你负责", "小夏负责")).data.items


@pytest.mark.parametrize("verb,obj", [("录制", "鸟鸣"), ("采集", "雨声"), ("拍摄", "海岸")])
def test_numeric_record_amendment_covers_both_fields_and_retires_other_id(verb, obj):
    first = f"给接班的你\nX-31 明天下午{verb}{obj} 25 分钟。\nX-32 明晚{verb}车流 8 分钟。"
    update = f"X-31 {obj}改到后天清晨，时长改为 40 分钟。"
    last = update + "\nX-32 车流取消，不用继续了。"
    item, = document(first, "补充说明", last).data.items
    assert all(v in item.text for v in ("X-31", verb, obj, "40"))
    assert "25" not in item.text and not item.deadline_hint
    assert item.time_hint == "2028-01-02 清晨"
    assert item.needs_review and set(item.sources) == {"第 1 页", "第 3 页"}
    ev = NoticeEvidence(first + "\n" + last)
    assert ev.resolve_action(update, f"X-31 后天清晨{verb}{obj} 40 分钟")
    assert not ev.resolve_action(update, f"X-31 后天清晨{verb}{obj} 25 分钟")
    assert not ev.resolve_action(first.splitlines()[2], f"{verb}车流 8 分钟")
    assert len(parse_notice_by_rules(first + "\n" + last).items) == 1


def test_update_must_match_id_and_object_and_not_reactivate_cancelled_records():
    first = "给接班的你\nA-18 明早录制泉水 15 分钟。"
    wrong = "A-18 雨声改到后天清晨，时长改为 23 分钟。"
    item, = document(first, wrong).data.items
    assert "15" in item.text and item.time_hint == "2028-01-01 早上"
    assert not document(first, "A-18 泉水取消。", wrong.replace("雨声", "泉水")).data.items
    assert not document(first.replace("给接班的你", "给小青")).data.items


def test_later_timing_change_keeps_the_revised_duration():
    first = "给接班的你\nA-18 明早录制泉水 15 分钟。"
    edit = "A-18 泉水改到后天上午，时长改为 23 分钟。"
    final = "A-18 泉水改到后天下午。"
    item, = document(first, edit, final).data.items
    assert item.time_hint == "2028-01-02 下午" and "23 分钟" in item.text
    assert len(item.sources) == 3


def test_sittings_with_no_day_remain_two_separate_times_without_reminders():
    items = document("你在09:00和12:30各读一次温度。").data.items
    assert [i.time_hint for i in items] == ["09:00", "12:30"]
    assert not any(i.deadline_hint for i in items)
