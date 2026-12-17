"""Offline SDK reconstruction. Reads only the redacted test pack, never a provider."""
import argparse
import asyncio
import json
from pathlib import Path
from unittest.mock import patch
from datetime import datetime

from langchain_core.messages import AIMessage
from langchain_core.output_parsers.openai_tools import PydanticToolsParser
from apps.deskpet.backend import clock, llm
from apps.deskpet.backend.models import NoticeParseResult
from apps.deskpet.backend.notice_document_agent import (
    DocumentCandidate, ExtractedTasks, extract_document_tasks, ground_pasted_tasks)
from apps.deskpet.backend.notice_actions import NoticeEvidence
from apps.deskpet.backend.notice_rules import parse_notice_by_rules


def sdk(case):
    r = case['raw']
    uid = 'synthetic-' + case['id']
    malformed = r['malformedArguments']
    tool = r['tool'] or 'NoticeParseResult'
    call = {'id': uid, 'name': tool, 'args': malformed or r['decodedArguments']}
    return AIMessage(content=r['content'], id=uid, tool_calls=[] if malformed else [call],
                     invalid_tool_calls=[call] if malformed else [],
                     response_metadata={'finish_reason': r['finishReason']},
                     usage_metadata={'input_tokens': r['inputTokens'], 'output_tokens': r['outputTokens'],
                                     'total_tokens': r['inputTokens'] + r['outputTokens']})


async def run(root, *, annotated=False):
    def pack(n):
        return json.loads(next(root.glob(f'21-*/0{n}-*.json')).read_text('utf-8-sig'))
    fixed = '2026-12-11T12:00:00+08:00'
    rows = []
    def add(row, entry):
        if annotated:
            row["_evidence"] = dict(layer="historical_component", entry=entry,
                                    network=False, timing=None, usage="historical" if "usage" in row else None,
                                    api=False, live_model=False)
        rows.append(row)

    for case in pack(1)['cases']:
        text = case['input']
        row = {'id': case['id'], 'network': False, 'rules': [item.text for item in parse_notice_by_rules(text).items]}
        if not case['raw']:
            add(row, "parse_notice_by_rules")
            continue
        msg = sdk(case)
        if msg.invalid_tool_calls:
            original = next(root.glob('21-*/04-*.txt')).read_text('utf-8-sig').strip()
            assert msg.invalid_tool_calls[0]['args'] == original
            assert llm._recover_structure({'raw': msg}, NoticeParseResult) is None
            row['error'] = 'incomplete arguments'
            add(row, "parse_notice_by_rules + llm._recover_structure")
            continue
        parsed = PydanticToolsParser(tools=[NoticeParseResult, ExtractedTasks], first_tool_only=True).invoke(msg)
        row['candidates'] = len(parsed.items)
        row['accepted_quotes'] = [NoticeEvidence(text).supports(item.action_evidence) for item in parsed.items]
        if isinstance(parsed, ExtractedTasks):
            with patch.object(llm.gateway, 'invoke', return_value=llm.Outcome(parsed,False,'')):
                review = await extract_document_tasks([DocumentCandidate('1',text,'other','paste',text)],now_iso=fixed)
                row['items'] = [(i.candidate.text, i.deadline) for i in review.items]
                row['restored'] = 0
                add(row, "parse_notice_by_rules + NoticeEvidence.supports + extract_document_tasks")
        else:
            result, row['restored'] = ground_pasted_tasks(parsed,text,fixed)
            row['items'] = [(i.text, i.deadline_hint) for i in result.items]
            add(row, "parse_notice_by_rules + NoticeEvidence.supports + ground_pasted_tasks")
    extra = pack(3)
    from apps.deskpet.backend.agent_runtime import AgentRuntime
    from apps.deskpet.backend.models import ChatReply
    from apps.deskpet.backend.chat_memory import MAX_TURNS
    from apps.deskpet.backend.prompts.free_chat import build_messages

    chats = pack(2)["cases"]
    assert len(chats) == 14
    histories = {}
    for case in chats:
        raw = case["rawSelected"]
        mode = case["mode"]
        history = histories.setdefault(mode, [])
        text = case["input"] or ""
        reply = raw.get("reply") or ""
        if text and mode == "普通聊天":
            sent = build_messages(text, history=history)
            assert sent[-1]["content"].startswith(text)
            assert sent[1:-1] == history
        if mode == "普通聊天":
            payload = {"reply": reply}
            if raw["mood"]:
                payload["mood"] = raw["mood"]
            parsed = ChatReply.model_validate(payload)
            assert parsed.reply == reply
        elif reply:
            assert AgentRuntime._extract_reply({"messages": [AIMessage(content=reply)]}) == reply
        if text:
            history.append({"role":"user","content":text})
        if reply:
            history.append({"role":"assistant","content":reply})
        del history[:-2*MAX_TURNS]
        if mode == "普通聊天":
            entry = "free_chat.build_messages + ChatReply" if text else "ChatReply"
        else:
            entry = "AgentRuntime._extract_reply" if reply else "archived excerpt only"
        add({"id":case["id"],"mode":mode,"network":False,"source":"redacted excerpt",
             "tool":raw.get("tool"),"expected":case["expected"],"reply":reply,
             "usage":[raw["inputTokens"], raw["outputTokens"]]}, entry)
    for case in extra['quotePairs']:
        index = NoticeEvidence(case['input'])
        add({'id':case['id'],'accepted':index.supports(case['quote']),'control':index.supports(case['control'])},
            "NoticeEvidence.supports")
    for case in extra['modelRulePairs']:
        data = NoticeParseResult.model_validate({'items':case['modelItems']})
        result, restored = ground_pasted_tasks(data,case['input'],fixed)
        add({'id':case['id'],'items':[i.text for i in result.items],'restored':restored}, "ground_pasted_tasks")
    for case in extra['timingSamples']:
        item = dict(text=case['actionEvidence'],action_evidence=case['actionEvidence'],
                    time_evidence=case['timeEvidence'],deadline_hint=case['modelDeadline'])
        data = NoticeParseResult.model_validate({'items':[item]})
        result, restored = ground_pasted_tasks(data,case['input'],fixed)
        add({'id':case['id'],'items':[(i.text,i.deadline_hint,i.time_hint) for i in result.items],'restored':restored},
            "ground_pasted_tasks")
    return rows


if __name__ == '__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('reports',type=Path)
    parser.add_argument('--legacy-format', action='store_true', help='Omit metadata for strict historical readers')
    args=parser.parse_args()
    with patch.object(clock,'real_now',return_value=datetime.fromisoformat('2026-12-11T12:00:00+08:00')):
        for row in asyncio.run(run(args.reports, annotated=not args.legacy_format)):
            print(json.dumps(row,ensure_ascii=False,default=str))
