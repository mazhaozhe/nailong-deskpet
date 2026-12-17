"""Synthetic boundary checks. No model, network, file or account access."""
import pytest

from apps.deskpet.backend.notice_rules import parse_notice_by_rules


def tasks(text):
    return parse_notice_by_rules(text).items


@pytest.mark.parametrize("label", [
    "交给哪位", "归还给谁", "发给谁", "传到哪里", "提交什么", "交给哪个部门", "寄往何处",
])
def test_interrogative_arguments_are_not_tasks(label):
    row, = tasks(f"请归还蓝色印章。\n{label}\n服务处")
    assert "归还蓝色印章" in row.text


@pytest.mark.parametrize("text", [
    "请确认包裹应该交给谁。", "请核对要提交什么材料。", "请把邮件转发给谁都可以联系的公共邮箱。",
])
def test_request_to_resolve_uncertainty_is_a_task(text):
    row, = tasks(text)
    assert "谁" in row.text or "什么" in row.text


@pytest.mark.parametrize("negative", ["不需另行回复", "不需要再提交", "无需补发", "不用另交", "无须再次上传"])
def test_description_of_an_exempt_followup(negative):
    assert not tasks("群里的图片" + negative + "。")


@pytest.mark.parametrize("tail", ["样张仍留在柜内", "标签照旧放在抽屉里", "其他花盆保持原位"])
def test_local_exception_never_becomes_a_second_item(tail):
    row, = tasks("你把白瓷杯放进纸箱。" + tail + "。")
    assert "白瓷杯" in row.text and tail in row.text
    assert tail in row.action_evidence


@pytest.mark.parametrize("tail", ["店员把账册留在柜台", "上回的备份已经放在楼上", "以前的包装是放在柜子里"])
def test_background_is_not_an_instruction(tail):
    row, = tasks("请上交记录表。" + tail + "。")
    assert row.text.endswith("上交记录表")


def test_first_action_with_unneeded_followup():
    row, = tasks("请提交读数，不需另行回复。")
    assert "提交读数" in row.text


@pytest.mark.parametrize("text", [
    "传过来的地图不需另外提交。", "寄来的书签不需另行回复。",
    "发来的参考图不用再上传。", "交过来的清单无须再次回复。",
])
def test_completed_transfer_is_not_a_new_request(text):
    assert not tasks(text)


def test_metadata_is_not_appended_to_an_unrelated_upload():
    row, = tasks("请提交报名表。水杯仍留在架上。")
    assert "水杯" not in row.text


def test_directed_handoff_with_question_inside_title():
    row, = tasks("请提交《交给谁》读书笔记。")
    assert "《交给谁》" in row.text

