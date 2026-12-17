from scripts.score_task_fields import check_fields


def test_time_in_title_cannot_substitute_for_schedule():
    item = {"text": "明早清洗器材", "time_hint": None, "deadline_hint": None}
    errors = check_fields(item, action="清洗器材", date="2027-01-01", period="早上")
    assert {"action", "date", "period"} <= errors


def test_condition_and_cutoff_round_trip_are_independent():
    item = {"text": "若到场，提交回执", "time_hint": "2027-01-01 上午",
            "deadline_hint": "2026-12-30T12:00:00+08:00", "source": "第 1 页"}
    saved = {"title": item["text"], "time_hint": item["time_hint"], "deadline": item["deadline_hint"]}
    spec = dict(action=item["text"], condition="若到场", date="2027-01-01", period="上午",
                deadline=item["deadline_hint"], reminder=True, source="第 1 页")
    assert not check_fields(item, saved=saved, **spec)
    assert check_fields(item, saved={**saved, "time_hint": None}, **spec) == {"saved.time_hint"}
    assert check_fields({**item, "time_hint": "2027-01-01 上午 08:00"}, **spec) == {"clock"}
    assert check_fields({**item, "deadline_hint": None}, **spec) == {"deadline", "reminder"}


def test_no_schedule_or_reminder_for_untimed_task():
    assert check_fields({"text": "整理资料", "time_hint": "明早"}, action="整理资料") == {"unexpected_time"}
    assert not check_fields({"text": "整理资料", "time_hint": "收到回执后"},
                            action="整理资料", trigger="收到回执后")
