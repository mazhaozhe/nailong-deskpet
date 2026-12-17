from types import SimpleNamespace
from apps.deskpet.backend import agent_runtime, cost, llm


def test_usage_history(tmp_path, monkeypatch):
    monkeypatch.setenv("DESKPET_DATA_DIR", str(tmp_path))
    runtime = agent_runtime.AgentRuntime()
    runtime._pricing = {"input_per_mtok": 1, "output_per_mtok": 4}
    history = []
    for index, (incoming, outgoing) in enumerate([(2066,45),(2114,16),(2151,76)]):
        history.append(SimpleNamespace(id=str(index), usage_metadata={"input_tokens":incoming, "output_tokens":outgoing}))
        runtime._record_message_costs(history)
    assert cost.today_calls() == 3
    assert round(cost.today_cost_yuan(), 6) == 0.006879
    runtime._record_message_costs(history + [SimpleNamespace(id="new", usage_metadata=history[0].usage_metadata)])
    assert cost.today_calls() == 4


def test_conflicting_objects():
    assert llm._decode_first_json('{"items": []} {"items":[1]}') is None
    assert llm._decode_first_json('{"items": []}}') == {"items":[]}



def test_multiple_payloads_cannot_be_silently_truncated():
    from apps.deskpet.backend.models import NoticeParseResult
    calls = [{"args": '{"items":[]}}'}] * 2
    for msg in [SimpleNamespace(invalid_tool_calls=calls,content=''),
                SimpleNamespace(content='```json\n{"items":[]}\n```\n```json\n{"items":[{}]}\n```'),
                SimpleNamespace(content='[{"items":[]}'),
                SimpleNamespace(content='{"items":[],"items":[]}')]:
        assert llm._recover_structure({"raw":msg},NoticeParseResult) is None
    good = SimpleNamespace(content='```json\n{"items":[]}\n```')
    assert llm._recover_structure({"raw":good},NoticeParseResult) is not None


def test_expired_approval_never_bypasses_budget_and_bills_resume(tmp_path, monkeypatch):
    import asyncio
    import time
    monkeypatch.setenv('DESKPET_DATA_DIR', str(tmp_path))
    monkeypatch.setattr(agent_runtime, '_audit', lambda *a, **kw: None)
    runtime = agent_runtime.AgentRuntime()
    runtime._pricing = {'input_per_mtok': 1, 'output_per_mtok': 4}
    calls = []

    async def resume(thread, decisions):
        calls.append((thread, decisions, agent_runtime._allow_search.get()))
        message = SimpleNamespace(id='fresh',usage_metadata={'input_tokens':10,'output_tokens':4})
        return {'messages':[message]}

    monkeypatch.setattr(runtime,'_resume',resume)
    for key, cap in [('expired',0),('second',1)]:
        runtime._pending[key] = dict(uid='a',thread_id='a:test',created_mono=time.monotonic()-10000,
                                     action_requests=[{}], allow_search=False)
        runtime._pending_by_thread['a:test'] = key
        monkeypatch.setattr(agent_runtime.settings,'get_cost_caps',lambda: {'daily_yuan':cap})
        response = asyncio.run(runtime.approve('a',key,['approve']))
        assert response['status'] == 'rejected_timeout'
        assert key not in runtime._pending
        assert len(calls) == cap
    assert calls == [('a:test',[{'type':'reject'}],False)]
    assert cost.today_calls() == 1


def test_denied_search_is_not_network_activity():
    from langchain_core.messages import ToolMessage
    assert agent_runtime._NO_SEARCH.search('接下来不联网')
    msg = ToolMessage(name='search_web',tool_call_id='a',content='本轮未授权联网，未执行查询。')
    assert agent_runtime.AgentRuntime._tools_executed({'messages':[msg]}) == []
