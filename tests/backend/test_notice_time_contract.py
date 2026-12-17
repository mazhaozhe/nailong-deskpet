"""Only source text, a fixed business day and the real local storage path."""
from datetime import date, datetime

import pytest

from apps.deskpet.backend import notice_rules, storage


@pytest.mark.parametrize("message,action,planned,due", [
    ("明天整理明细，周五 17 点前发给财务。", "整理明细并发给财务", "2026-12-15", "2026-12-18T17:00:00+08:00"),
    ("明天上课前把讲义双面印十份。", "把讲义双面印十份", "2026-12-15 上课前", None),
    ("若参加周五晚排练，明天中午12点前在演出群回“去”。", "若参加排练，在演出群回“去”", "2026-12-18 晚上", "2026-12-15T12:00:00+08:00"),
    ("今晚给小贝倒蓝夹子封的那一小袋猫粮，红夹那袋明天用。", "给小贝倒蓝夹子封的那一小袋猫粮", "2026-12-14 晚上", None),
    ("请把报表发给主管，截止2027年1月6日16:30。", "把报表发给主管", None, "2027-01-06T16:30:00+08:00"),
    ("请整理周五班名单。", "请整理周五班名单", None, None),
    ("明天 18 点前把巡检表发给周老师。", "把巡检表发给周老师", None, "2026-12-15T18:00:00+08:00"),
    ("周五 19 点在展厅集合。", "在展厅集合", "2026-12-18 19:00", None),
    ("纸质版不用交了，电子版照交，截止另行通知。", "提交电子版", "截止另行通知", None),
    ("附件无需上传，正文照常上传。", "上传正文", None, None),
    ("明天中午前补发两页到评审邮箱。", "补发两页到评审邮箱", "2026-12-15 中午 之前", None),
    ("明天傍晚之前请把票发给小赵。", "把票发给小赵", "2026-12-15 傍晚 之前", None),
    ("次日请把图纸发给小林。", "把图纸发给小林", "2026-12-15", None),
    ("明天上午九点左右在教室集合。", "在教室集合", "2026-12-15 上午九点左右", None),
    ("明天上午整理账单，周五前发给财务。", "整理账单并发给财务", "2026-12-15 上午；2026-12-18 之前", None),
    ("请把五点镇的资料发给小林。", "把五点镇的资料发给小林", None, None),
])
def test_action_and_time_are_displayed_separately(message, action, planned, due):
    from apps.deskpet.backend.notice_projection import project
    from apps.deskpet.backend.schemas import NoticeParseResponse

    source = "通知日期2026年12月14日。" + message
    original = notice_rules.parse_notice_by_rules(source)
    preview = project(NoticeParseResponse(data=original, mode="rules"), source_text=source,
                      now=datetime.fromisoformat("2027-01-08T00:00:00+08:00"))
    meta, = preview.item_meta
    item, = preview.data.items
    assert meta.action_text == action
    assert item.time_hint == planned
    assert (item.deadline_hint.isoformat() if item.deadline_hint else None) == due
    assert [fact.value for fact in meta.time_facts] == [v for v in (planned, due) if v]


def test_unrelated_class_does_not_supply_clock():
    message = "消息日期2026年12月7日。明天傍晚六点我下课。你把联系人补全，赶在另一个班下课前私发给我。"
    item, = notice_rules.parse_notice_by_rules(message).items
    assert "私发给我" in item.text and item.deadline_hint is None


@pytest.mark.parametrize("source", [
    "周五晚上12点前请上传文件。", "明晚十二点前把表发给我。",
])
def test_ambiguous_midnight_requires_review(source):
    item, = notice_rules.parse_notice_by_rules(source, reference_date=date(2026, 12, 14)).items
    assert item.needs_review and not item.deadline_hint
    assert "晚上" in item.time_hint


def test_schedule_after_deadline_is_reported_to_the_reader():
    from apps.deskpet.backend.notice_projection import project
    from apps.deskpet.backend.schemas import NoticeParseResponse

    source = "通知日期2026年12月14日。后天整理账单，明天17点前发给财务。"
    response = project(NoticeParseResponse(data=notice_rules.parse_notice_by_rules(source), mode="rules"),
                       source_text=source, now=datetime.fromisoformat("2026-12-14T12:00:00+08:00"))
    item, = response.data.items
    meta, = response.item_meta
    assert item.needs_review
    assert "time_conflict" in meta.review_codes
    assert item.time_hint == "2026-12-16" and item.deadline_hint.date() == date(2026, 12, 15)


def test_different_activities_must_not_merge_just_by_title():
    from apps.deskpet.backend.notice_document_agent import DocumentCandidate, merge_document_locally
    items = [DocumentCandidate(str(i), "在前台签到", "other", "通知", "", time_hint=when)
             for i, when in enumerate(["2027-01-01 上午", "2027-01-01 下午"])]
    assert [row.time_hint for row in merge_document_locally(items)] == [i.time_hint for i in items]


@pytest.mark.parametrize("when,expected", [
    ("明早", "2028-02-29 早上"), ("后天", "2028-03-01"), ("今晚", "2028-02-28 晚上"),
    ("今晨", "2028-02-28 早上"), ("明天上课前", "2028-02-29 上课前"),
    ("本周五", "2028-03-03"), ("下周二", "2028-03-07"), ("周三晚上", "2028-03-01 晚上"),
])
def test_stable_calendar_day_and_no_invented_clock(when, expected):
    item, = notice_rules.parse_notice_by_rules(when + "请把样品放到前台。", reference_date=date(2028, 2, 28)).items
    assert (item.time_hint, item.deadline_hint) == (expected, None)


@pytest.mark.parametrize("source,actions", [
    ("明早在中心排练的人数我来统计。你要是也回来排练，2027年8月9日12点前在演出群回复“去”。"
     "咖啡机的清洁液我分装好了。明早清洗它的时候只用绿盖的那一瓶，黄盖那瓶是后天的。",
     [("排练", "2026-12-15 早上", "2027-08-09T12:00:00+08:00"), ("清洗", "2026-12-15 早上", None)]),
    ("明天上课前咱俩分头准备。我负责把教室的音响调好，你负责把讲义双面印十份，再把签到二维码投到教室大屏上。这两样都得在开课前弄好。",
     [("讲义", "2026-12-15 上课前", None), ("签到二维码", "2026-12-15 上课前", None)]),
    ("明天整理明细，周五17点前发给财务。", [("财务", "2026-12-15", "2026-12-18T17:00:00+08:00")]),
    ("明天把备用钥匙还给小林。", [("小林", "2026-12-15", None)]),
    ("请整理周五班名单。", [("周五班", None, None)]),
    ("明早清洗咖啡机，只用绿盖的那一瓶清洁液。", [("清洗", "2026-12-15 早上", None)]),
])
def test_time_belongs_to_the_action(source, actions):
    items = notice_rules.parse_notice_by_rules(source, reference_date=date(2026, 12, 14)).items
    assert len(items) == len(actions)
    for item, (fragment, hint, due) in zip(items, actions):
        assert fragment in item.text
        assert item.time_hint == hint
        assert (item.deadline_hint.isoformat() if item.deadline_hint else None) == due


@pytest.mark.parametrize("first,second", [
    ("2027-01-01 早上", "2027-01-01 晚上"),
    ("09:00", "12:30"),
    ("2027-01-01 清晨", "2027-01-01 下午"),
    ("2027-01-01 早上", "2027-01-02"),
    ("2027-01-01 午场散场时", "2027-01-01 夜场散场时"),
])
def test_separate_sittings_survive_skip_and_retries(tmp_path, first, second):
    with storage.get_connection(tmp_path / "tasks.db") as db:
        storage.init_schema(db)
        args = dict(notice_digest="b"*64)
        morning = ("在大厅集合", None, first)
        evening = ("在大厅集合", None, second)
        storage.confirm_notice(db, "test", items=[morning], confirmation_id="first", **args)
        for _ in range(2):
            created, duplicates = storage.confirm_notice(db, "test", items=[morning, evening],
                                                         confirmation_id="second", duplicate_policy="skip", **args)
            assert not duplicates
            assert [t.time_hint for t in created] == [evening[2]]
        assert db.execute("SELECT COUNT(*) FROM todos").fetchone()[0] == 2


@pytest.mark.parametrize("prior,new", [
    ("2027-01-01", "2027-01-01 早上"),
    ("2027-01-01 上午", "2027-01-01 09:00"),
    ("2027-01-01 晚间", "2027-01-01 晚上"),
    ("09:00", "2027-01-01 09:00"),
    ("2027-01-01 午场散场时", "2027-01-01 12:00"),
])
def test_more_precision_does_not_silently_create_a_second_todo(tmp_path, prior, new):
    with storage.get_connection(tmp_path / "tasks.db") as db:
        storage.init_schema(db)
        for i, hint in enumerate([prior, new]):
            created, conflicts = storage.confirm_notice(db, "test", items=[("大厅集合", None, hint)],
                                                        confirmation_id=str(i), notice_digest="a"*64)
            assert len(conflicts) == i and len(created) == 1 - i


def test_only_change_of_cutoff_still_needs_confirmation(tmp_path):
    with storage.get_connection(tmp_path / "tasks.db") as db:
        storage.init_schema(db)
        for i in [1, 2]:
            item = ("交样品", datetime.fromisoformat(f"2027-01-0{i}T13:00:00+08:00"), None)
            created, duplicates = storage.confirm_notice(db, "test", items=[item], confirmation_id=str(i),
                                                         notice_digest="c"*64)
            assert len(duplicates) == i - 1
            assert len(created) == 2 - i


def test_response_metadata_does_not_change_the_model_contract():
    from apps.deskpet.backend.models import NoticeParseResult
    from apps.deskpet.backend.schemas import NoticeParseResponse
    assert "item_meta" in NoticeParseResponse.model_fields
    assert "item_meta" not in NoticeParseResult.model_json_schema()["properties"]


def test_preview_edit_confirm_reopen_over_new_year(tmp_path, monkeypatch):
    from contextlib import closing
    from fastapi.testclient import TestClient
    from apps.deskpet.backend import clock
    from apps.deskpet.backend.app import create_app
    from scripts.benchmark_notice import parse_file

    monkeypatch.setenv("DESKPET_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "notice.db")
    now = datetime.fromisoformat("2026-12-31T23:59:00+08:00")
    monkeypatch.setattr(clock, "real_now", lambda: now)
    message = "明早请把展板放到西厅。"
    headers = {"X-User-Id": "19b51759-69b2-42dc-bd62-41ec94613a04"}
    with TestClient(create_app(), headers=headers) as client:
        client.post("/api/settings/model-switch", json={"state": "off"}).raise_for_status()
        client.post("/api/agent/mode", json={"enabled": False}).raise_for_status()
        for result in (client.post("/api/notice/parse", json={"notice_text": message}).raise_for_status().json(),
                       parse_file(client, "text.txt", message.encode())[-1]):
            item, = result["data"]["items"]
            meta, = result["item_meta"]
            assert item["time_hint"] == "2027-01-01 早上" and not item["deadline_hint"]
            assert meta["action_text"] == "把展板放到西厅"
            assert meta["item_id"] and meta["origin"] == "rules"
            assert meta["time_facts"][0]["role"] == "schedule"
            assert meta["time_facts"][0]["anchor_kind"] == "received"
        assert not client.get("/api/todos").json()["data"]
        now = datetime.fromisoformat("2027-01-01T00:01:00+08:00")
        edited = meta["action_text"].replace("西厅", "东厅")
        body = {"items": [{"text": edited, "time_hint": item["time_hint"]}],
                "confirmation_id": "9a7ddc62-42ea-478d-86cf-fd678215ab37"}
        client.post("/api/notice/confirm", json=body).raise_for_status()
    with TestClient(create_app(), headers=headers) as client:
        client.post("/api/notice/confirm", json=body).raise_for_status()
        todo, = client.get("/api/todos").json()["data"]
        assert (todo["title"], todo["time_hint"], todo["deadline"]) == (edited, "2027-01-01 早上", None)
        assert client.get("/api/debug/model-calls").json()["total"] == 0
    with closing(storage.get_connection()) as db:
        assert db.execute("SELECT count(*) FROM todos").fetchone()[0] == 1
