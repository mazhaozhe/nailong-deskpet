import pytest

from scripts.field_score import correct, independent


def test_independent_notifications():
    rows = list(independent())
    assert len(rows) >= 120
    assert len({r['input'] for r in rows}) == len(rows)
    assert not [r for r in rows if not r['pass']]


@pytest.mark.parametrize("fields", [
    [], [{"text":"交给小丁两份照片"}], [{"text":"交给小周两张照片"}],
    [{"text":"交给小周两份照片","deadline_hint":"2027-01-01T12:00:00+08:00"}],
    [{"text":"交给小周两份照片"}]*2,
])
def test_counterexamples(fields):
    assert not correct(fields, "交 小周 两份 照片")


def test_not_reused():
    assert not correct([{"text":"交作业和海报"},{"text":"错误"}], "作业/海报")


def test_agent_current_tools_only():
    from apps.deskpet.backend.agent_runtime import AgentRuntime
    from langchain_core.messages import ToolMessage, HumanMessage, AIMessage
    result = {"messages":[ToolMessage(name="search_web",tool_call_id="a",content="x"),
                          HumanMessage(content="别联网"), AIMessage(content="好的")]}
    assert AgentRuntime._tools_executed(result) == []


def test_followup_paste_cases():
    """Preserve the second field round, including its original three failures."""
    from pathlib import Path
    from apps.deskpet.backend.notice_rules import parse_notice_by_rules

    path = Path(__file__).parents[1] / "fixtures/deskpet_field/paste_followup.txt"
    cases = [line.split("|", 1) for line in path.read_text("utf8").splitlines()]
    assert len({text for text, _ in cases}) == len(cases) == 24
    for text, spec in cases:
        items = parse_notice_by_rules(text).model_dump(mode="json")["items"]
        assert correct(items, spec), (text, spec, items)
