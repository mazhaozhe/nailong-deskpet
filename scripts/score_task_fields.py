"""Strict per-field checks independent of the historical keyword evaluator."""
import re


def check_fields(item, *, action, condition=None, date=None, period=None, clock=None,
                 trigger=None, deadline=None, reminder=False, source=None, saved=None):
    """Return mismatched fields. Reminder is eligibility, not proof of delivery."""
    errors = set()
    title = item.get("action_text", item.get("text"))
    hint = item.get("time_hint") or ""
    due = item.get("deadline_hint")
    if title != action:
        errors.add("action")
    if condition and condition not in (title or ""):
        errors.add("condition")
    if source and source not in (item.get("sources") or [item.get("source")]):
        errors.add("source")
    if hint and not any((date, period, clock, trigger)):
        errors.add("unexpected_time")
    else:
        for field, expected, pattern in (
            ("date", date, r"\d{4}-\d\d-\d\d"),
            ("period", period, r"凌晨|早上|上午|中午|下午|傍晚|晚上|晚间|全天"),
            ("clock", clock, r"\d{1,2}:\d\d|[零一二两三四五六七八九十\d]+点(?:半|\d+分)?"),
        ):
            if re.findall(pattern, hint) != ([expected] if expected else []):
                errors.add(field)
        if trigger and trigger not in hint:
            errors.add("trigger")
    if due != deadline:
        errors.add("deadline")
    if bool(due) != reminder:
        errors.add("reminder")
    if saved is not None:
        for field, value in (("title", title), ("time_hint", hint or None), ("deadline", due)):
            if field not in saved or saved[field] != value:
                errors.add("saved." + field)
    return errors
