"""Find actionable clauses while retaining the nearby wording that supplies their constraints."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import timedelta

from apps.deskpet.backend.notice_handoffs import revised_handoffs
from apps.deskpet.backend.notice_layout import read_layout
from apps.deskpet.backend.notice_offsets import adjustment
from apps.deskpet.backend.notice_references import resolve_references
from apps.deskpet.backend.notice_bindings import Binding, SourceIndex
from functools import cached_property
from apps.deskpet.backend.notice_requests import channel_changes, is_prepared, prepared_request, response_binding, topic_request
from apps.deskpet.backend.notice_sequences import connect
from apps.deskpet.backend.notice_records import Records, assignment_fields, collect_records
from apps.deskpet.backend.notice_decisions import may_resolve, resolve as resolve_instructions


ACTION = re.compile(
    r"交(?!通|流|易|换|叉|接|谈|往|响)|(?<!出)发(?!烧|热|布会|布(?:[，,。]|$)|生|现|布于|票|展|言|放|车|起|动|表|热|消息是)|"
    r"清点|盘点|数一下|核数|告诉|告知|盖上|报给|还(?=.{1,12}(?:原定|，截止))|发车站|推迟|取货|留存|补付|关掉|关闭|缴|寄|还到|还一下|出示|退到|办退票|私聊|传到|转给|报编号|制作|审批|换证|接妈妈|询问|先问|拍照|"
    r"提交|上传|上交|改交|交(?:回|齐|付|表|稿|报告|作业|材料|名单|附件|文档|一份|毕业论文|论文)|"
    r"发送|发(?:到|给|送)|私发|补(?:全|齐|填|交|上)|回复|回群|答复|填(?:写|报|好)|更新|同步|录制|"
    r"核对|确认|阅读|查看|联系|登记|报名|缴费|付款|支付|取(?:件|回|走)|签收|归还|返还|退还|"
    r"签(?:字|名|到)|打印|印(?=[一二两三四五六七八九十\d]+[份张本])|带(?:上|好|齐|到)|携带|准备|备份|整理|保存|下载|扫码|授权|还给|"
    r"买(?!卖|家|主)|购买|预订|订(?:票|房|(?:室内|室外)?场地)|投票|到场|出席|参加|集合|乘(?:坐|生)?车|"
    r"看(?:诊|病)|复诊|体检|取(?:体检报告|报告|快递|药|票)|接(?:人|孩子|家人|儿子|女儿)|捎给|带给|传给|送(?:回|到|交|给|还)|办理|预约|检查|安装|更换|"
    r"贴到|张贴|传(?=[一二两三四五六七八九十\d]+(?:段|份|张|个))|放(?:到|在|回|进)|留在|递交|转交|领(?:取|布展物料|物料|资料|物资|(?=[^，。；,]{1,12}(?:证|牌|卡|票|单|章|件|书|表)))|归档|寄(?:出|回)|转账|开会|参会|"
    r"通知(?:各组|各部门|大家|各位|同学|相关人员|办公室|家人|负责人|对方|物业)|"
    r"\b(?:submit|upload|send|reply|return|bring|pay|register|pick up|attach|sign|complete|attend|book|print|deliver)\b",
    re.I,
)
_REMAINING = r"(?:尚)?未(?:提交|交|报名|缴费|登记|填写|上传)(?:者|的(?:同学|人员|成员|同事))"
_BREAK = re.compile(rf"[\r\n。；;！？!?]+|\.(?=\s+[A-Z])|[，,]\s*(?=(?:但|不过|但是)请|改交)|[，,]\s*(?={_REMAINING}(?:[，,]|请|务必|记得))")
_CHANGE = r"截止(?:时间|日期)?(?:延至|改为|调整到|提前至|更正为)"
_UNSET = re.compile(r"截止(?:时间|日期)?(?:待定|另行通知|暂未确定)")
_NEW_REQUEST = re.compile(
    r"[，,]\s*(?=(?:劳驾|帮我|(?:最终|这次|本次|现在)请|别忘了|不要忘记|另外(?![^，,。；]{1,16}留在?原[地处])|此外|接着|然后|另请|还请|再请|也请|请|麻烦|记得|"
    r"(?:因此|所以)我们(?:应该|需要)|现改为|改为|改成|最新要求|只需|改交|同时(?=\s*(?:在|于)?\s*\d{4})|"
    rf"{_CHANGE}|{_UNSET.pattern}|"
    r"签好(?:字)?的|盖好章的|(?:在|于)?(?:本|这|下)?(?:周|星期)[一二三四五六日天](?=\s*(?:去|到))|"
    r"(?:今天|明天|后天)\s*\d{1,2}[:：]\d{2}\s*前(?:交|缴|提交|上传|回复)|"
    r"实际本次|你(?:只负责|负责|只需|不需要|有空时|方便时|记得|务必|把|将|先)|大家(?:请|务必|需要)))"
)
_REQUEST = re.compile(
    r"^(?:(?:那就|那么)(?=请))?(?:(?:各位|大家)?(?:实际|这次|本次|本轮|最终|现在)(?:只)?(?=请|只需|仅需|需要))?"
    r"(?:(?:但|不过|但是|另外|此外|然后|接着|因此|所以|现改为|改为|改成|最新要求)[，,：:\s]*)?"
    r"(?:各(?:组|部门|班)请|(?:老师|通知|组长)(?:说|要求)|另请|还请|再请|也请|劳驾|帮我|请(?:你|大家|各位)?|麻烦(?:你|大家|各位)?|记得|务必|别忘了|不要忘记|只需|仅需|(?:需|须)(?=于|在)|"
    r"我们(?:应该|需要|得)|大家(?:请|务必|需要)|我(?:要|得|需要)|你(?:只负责|负责|有空时|方便时|记得|务必|需要|要|得)?|please\s+)\s*", re.I
)
_CONNECTOR = re.compile(r"^(?:另外|此外|然后|接着|同时|现改为|改为|改成|最新要求)[，,：:\s]*")
_PERSONAL = re.compile(r"^我(?=今天|明天|后天|下班后|下课后|(?:本|这|下)?(?:周|星期))")
CONDITION = re.compile(rf"^(?:(?:(?:[\u4e00-\u9fff]{{2,6}}要是|(?:你)?(?:如果|若|如遇|如需|要是))[^，,]+|(?:发现|遇到|收到|看到|查出|检测到)[^，,。；]{{1,24}}的话)[，,]|{_REMAINING}(?:[，,]|(?=请|务必|记得)))\s*")
_OUTDATED_START = re.compile(r"^(?:旧(?:版|的)?(?:通知|安排|要求|截图|路线)|原(?:来|定|先|通知|安排)|曾经|上次|之前约的)")
_OBSERVATION = re.compile(
    r"^(?:消息日期|通知日期|发布日期|发布时间|发于|我今天发消息|具体几点|具体时间|"
    r"(?:领|送|取|运)[^，,。]{1,15}的(?:车|快递|货车|班车)(?:改走|改从|会|已)|"
    r"(?:我|他|老师|助教|管理员|组长|前台|门卫)(?:(?!你|大家).){0,45}(?:我下课|会|已经|已|负责|只收|仍收))"
)
_NEGATED_DIRECTIVE = re.compile(
    r"^(?:请(?:大家|各位|你)?)?(?:先|暂时)?(?:勿|别(?!忘)|不用|无需|不必|不要(?!忘)|禁止|无须|不需要|暂不)"
)
_CLOSED = re.compile(r"(?:已(?:经)?|现已)(?:完成|结束|收齐|收回|提交|上传|保存|签字|交了|发了|作废|取消|失效)|不用(?:再|重新|回复|提交)|无需(?:再|重新|回复|提交)|不用了")
_INFORMATION = re.compile(r"仅供参考|只供参考|只是参考|看看就行|仅作参考|以.*为准|只是样张|是上次|是前年的|已整理好了")
_HEADERS = {"事项", "截止时间", "截止日期", "交付事项", "提交事项", "交付物", "任务", "待办", "task", "action", "deliverable"}
# A bare field-change label names the section, even if the field begins with
# an action verb. Do not match a revision value, a document object or a request.
_FIELD_CHANGE_HEADING = re.compile(
    r"[\u4e00-\u9fff]{0,16}(?:时间|日期|时段|地点|负责人|截止)(?:变更|调整|修订|更正|更新)[:：]?")
_TABLE_HEADER = re.compile(r"^(?:截止(?:日期|时间)?|提交截止|提交格式|演示时间|格式|地点|负责人|日期|deadline|due date)\s*$", re.I)
_NUMBERED = re.compile(r"^(?:[-•●▪]\s*|(?:\(?\d+\)?[、.)]|[一二三四五六七八九十]+、)\s*)")
_TITLE_PREFIX = re.compile(r"^【[^】\n]{1,30}】\s*")
_INACTIVE_LABEL = re.compile(r"^【(?:示例|样例|仅供参考|旧通知|中止)】")
_CANCEL_LABEL = re.compile(r"^【已?(?:取消|作废)】\s*")
_UPDATE_LABEL = re.compile(r"^(?:(?:最新|刚|刚刚)(?:收到)?通知|更正|修正|更新)[，,：:]\s*")
_DATE_START = re.compile(
    r"^(?:在|于|截至?|截止(?:时间)?(?:为|到|是)?[:：]?\s*)?\s*"
    r"(?P<date>今天|明天|次日|后天|[今明][早晨晚]|下班后|下课后|(?:本|这|下)?(?:[周凋]|星期)[一二三四五六日天]|(?:\d{4}\s*[-/年]\s*)?\d{1,2}\s*(?:[-/]|月)\s*\d{1,2}\s*[日号]?)"
    r"(?:\s*[（(](?:周|星期)[一二三四五六日天][）)])?"
    r"(?:\s*(?:凌晨|早上|上午|中午|下午|傍晚|晚上|晚间)?\s*(?:\d{1,2}[:：]\d{2}(?::\d{2})?(?:\s*(?:Z|UTC|GMT|[+-]\d{2}:?\d{2}))?|[一二两三四五六七八九十\d]{1,3}\s*[点时](?:半|[一三]刻|\d{1,2}分)?))?"
    r"\s*(?:之前|以前|前(?![台往]))?\s*[，,:：]?\s*",
    re.I,
)
_STANDALONE_TIME = re.compile(r"^(?:实际)?(?:截止(?:时间|日期)?(?:为)?|截至|最迟|不晚于|deadline|due(?: on)?)\s*[:：]?\s*(?=\d|本周|下周|这周|今天|明天|后天)", re.I)
_SCHEDULE_LABEL = re.compile(r"^(?:活动安排|活动时间|集合时间|到场时间)\s*[:：]\s*(?=\d|本周|下周|这周|今天|明天|后天)")
_DETAIL = re.compile(r"^(?:文件名(?:按|用|写|须|[:：])|(?:提交|文件)?格式(?:为|用|须|[:：])|模板(?:用|沿用|[:：]))")
TEMPLATE_REFERENCE = re.compile(r"模板以[^，,。；;]{1,45}为准$")
_REVISED_CUTOFF = re.compile(rf"^{_CHANGE}\s*[:：]?\s*(.+)$")
_CLOCK_START = re.compile(
    r"^(?:在)?(?:(?:凌晨|早上|上午|中午|下午|傍晚|晚上)\s*"
    r"(?:\d{1,2}\s*[:：]\s*\d{2}|[一二两三四五六七八九十\d]{1,3}\s*点(?:半|\d{1,2}分)?)"
    r"|\d{1,2}[:：]\d{2}(?![\d:])|\d{1,2}点(?:半|\d{1,2}分)?(?=\s*(?:之前|以前|前)))"
    r"\s*(?:(?:之前|以前|前(?![台往]))\s*)?"
)
_EXPLICIT_ZONE = re.compile(r"\d\s*(?:[+-]\d{2}:?\d{2}|(?:UTC|GMT|Z)(?![a-z]))", re.I)
_TIMED_SEPARATOR = re.compile(r"[，,]\s*(?P<additional>并(?:且)?\s*)?")
_DELIVERY = re.compile(r"提交|上传|上交|交付|交一份|发送|发到|发给|送交")
_DELIVERY_CHANNEL = re.compile(r"^(?:(?:提交|上传|传|发送|发|交|送)(?:到|给|至)|放到|放在|留在)")
_CANCELLED_ACTION = re.compile(
    r"^(?:最新通知[:：]\s*)?(?:取消(?:本次|原定)?|(?:不用|无需|不必|无须)(?:再|重新)?)\s*(.+)$"
    r"|^(.+?)(?:已(?:经)?|现已)?(?:取消|作废)$"
)
_CANCELLATION_CUTOFF = re.compile(r"[，,]\s*(?:截止(?:时间)?|截至|最迟|不晚于)\s*[:：]?\s*")
_RECEIPT_ACTION = re.compile(r"下课|取走|领取|来取|收走|会议(?:调整到|改到|定在|安排在)")
_FORM_SPEC = re.compile(r"^([^，,]{0,12}(?:登记单|申请表|回执单))(?:还是|仍然|仍|继续)?(?:要)?(?:用|沿用)([^，,]{2,35}(?:表|模板))$")
PAPER_COPY = re.compile(r"纸质版(?=(?:先|放|留|交|递交|带|送|保留|[，,。；;]|$))")
_JOINT_PLAN = re.compile(r"^(?:我(?:和|跟|与)[^，,。]{1,12}?|我们)(?:已(?:经)?)?(?:约定|约好|说好)了?\s*")
_VISIT_DESTINATION = re.compile(r"(?:去|到)\s*([^，,。]{1,28}?(?:公园|景区|博物馆|展馆|动物园|游乐园|图书馆))(?:游玩|参观|玩|现)?$")
_REVISED_RECEIPT = re.compile(
    r"^(?:(?:新版|最新|更新)(?:说明|通知)?把)?(?:收件|提交|交付|报名|缴费)(?:的)?时间"
    r"(?:挪到了?|改到了?|调整为|延至|提前到)([^，,]+)[，,]"
    r"([^，,]{1,20}?)(?:还是|仍然|仍需|仍要)?(?:交|提交|上传)(PDF|DOCX|PPTX|电子版|纸质版)(.*)$", re.I
)
_OBJECT_FIRST = re.compile(
    r"^(?:签好(?:字)?的|盖好章的|[A-Za-z]{2,5}|电子版|纸质版)[^，,|。]{0,24}?"
    r"(?:报告|作业|工单|名单|借用单|登记单|申请表|回执|通行单|票据|发票|证明|材料|那张)"
    r"(?=\s*(?:按(?:新时间|新要求|最新要求)|需要|须|应|请|交|在|放|留|上传|提交))"
)
_ACCEPTED_PAPER = re.compile(r"(?:仍收|只收)([^，,]{2,25}(?:表|单|卡|回执))")
_RESERVED_ITEM = re.compile(r"要留([一二两三四五六七八九十\d]+(?:支|份|台|套|张)[^，,]{1,18})")
_NAMED_FORMAT = re.compile(r"^稿件(?:用|采用)(PDF|DOCX|PPTX)\b", re.I | re.ASCII)


@dataclass(frozen=True)
class ActionClause:
    title: str
    evidence: str
    preceding: str = ""
    timing_evidence: str = ""
    shift: timedelta | None = None
    planned: str = ""
    needs_review: bool = False


_REQUIRED_OBJECT = re.compile(r"([\w·-]{1,26}?(?:表|单|材料|资料|文件|报告|作业|稿|照片|回执|清单|证明|申请|记录))(?:还是|仍然|仍)?(?:需要|要|得)(?:提交|上交|交)")
_CHANNEL_CONSTRAINT = re.compile(r"(?:只走|仅走|仅通过|只通过)[^。；，,]{1,32}(?:入口|平台|渠道|系统)(?:[，,][^。；，,]{0,10}(?:别|不要|不许)(?:发|传|交))?$")
_CHANNEL_ONLY = re.compile(r"(?:上传|提交|发送|发|交|寄|传)(?:到|给|至)[\w·]{1,16}")


def _required_object(text: str) -> str | None:
    match = _REQUIRED_OBJECT.fullmatch(text)
    if match and not re.search(r"不|别|无须|已经|取消|作废|示例|负责|由|是否|如果|假如|原定|以前|上次|他们|他|她|谁|哪个|什么|怎么|昨天|明天", text):
        return match[1]
    return None


_AFTER_STEP = re.compile(
    r"^(?!请|麻烦|如果|等|只有|不要|不用|已|曾)"
    r"(?P<event>(?:[\u4e00-\u9fff·]{2,30}(?:以后|之后)|"
    r"[\u4e00-\u9fff·]{1,12}完[\u4e00-\u9fff·]{1,16}后))[，,]\s*")


def _request_clauses(sentence: str) -> Iterator[str]:
    sentence = _NUMBERED.sub("", sentence.strip())
    if _INACTIVE_LABEL.match(sentence):
        return
    if _CANCEL_LABEL.match(sentence):
        yield _CANCEL_LABEL.sub("取消", sentence)
        return
    if re.match(r"^(?:请)?不要(?!忘)", sentence):
        # An explicit new addressee starts its own request, unlike a coordinated
        # object inside the negative directive.
        before, *after = re.split(r"[，,]\s*(?=(?:但|不过)?(?:请你|麻烦你|你只需|你负责))",
                                  sentence, maxsplit=1)
        yield before
        if after:
            yield from _request_clauses(after[0])
        return
    if CONDITION.match(sentence):
        yield sentence
        return
    if step := _AFTER_STEP.match(sentence):
        # The first comma separates a prerequisite from its dependent action,
        # not two requests. Later independent requests retain their own scope.
        first, *rest = _NEW_REQUEST.split(sentence[step.end():], maxsplit=1)
        head = re.split("[，,]", first, maxsplit=1)[0]
        if not (_NON_ORDER.search(head) or _is_background(head)) and (
                _REQUEST.match(head) or head.startswith(("把", "将")) or _action_title(head)):
            yield step[0] + first
        if rest:
            yield from _request_clauses(rest[0])
        return
    # A dated instruction after a handover belongs to the new assignee.
    if re.match(r"^(?:你|请你|麻烦你)(?:来)?(?:接手|接替|接一下)", sentence):
        head, *rest = re.split("[，,]", sentence, maxsplit=1)
        if rest and _DATE_START.match(rest[0]) and not _CLOSED.search(head):
            sentence = rest[0]
    # A requirement and a channel-only instruction specify one delivery.
    # Keep their original span for citations, including the intervening date.
    if "交" in sentence and _delivery_title(_HEADING.sub("", sentence)):
        yield sentence
        return
    for part in _NEW_REQUEST.split(sentence):
        # Scope each explicit delivery to its own recipient. Do not split
        # negative, conditional, or reported speech into new orders.
        if _REQUEST.match(part) and "再" in part and not _NEGATED_DIRECTIVE.match(part):
            chunks = re.split(r"[，,]\s*再(?=把|将)", part)
            if len(chunks) > 1:
                last = re.split(r"[，,]\s*别都(?:搁|放|送|发|交)", chunks[-1], maxsplit=1)[0]
                deliveries = [_REQUEST.sub("", chunks[0], count=1), *chunks[1:-1], last]
                if all(re.fullmatch(r"(?:把|将)[^，,。]{1,32}?(?:送|交|发|寄)给[\w·]{1,12}", c)
                       and not re.search(r"不|别|勿|取消|作废|已经|负责|撤回", c) for c in deliveries):
                    yield chunks[0]
                    yield from deliveries[1:]
                    continue
        start = 0
        for separator in _TIMED_SEPARATOR.finditer(part):
            previous_clause = part[start:separator.start()]
            if not ACTION.search(previous_clause):
                continue
            suffix = part[separator.end():]
            timing = _DATE_START.match(suffix) or _CLOCK_START.match(suffix)
            if not timing:
                continue
            action = re.split(r"[，,]", suffix[timing.end():], maxsplit=1)[0]
            if (not separator["additional"] and _DELIVERY_CHANNEL.match(action)
                    and (_DELIVERY.search(previous_clause) or re.search(r"整理|备份|核对|打印|签字|准备", previous_clause))):
                continue
            if ACTION.match(action) or ((action.startswith(("去", "到", "把", "将", "先", "请"))
                                         or _NEGATED_DIRECTIVE.match(action)) and ACTION.search(action)):
                yield part[start:separator.start()]
                start = separator.end()
        yield part[start:]


def action_key(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"\(站点请核对原图\)|^(?:请|麻烦|记得|务必|你|把)+", "", text)
    text = re.sub(r"提交|上传|上交", "提交", text)
    text = re.sub(r"^(?:只|仅)(?=带)", "", text)
    text = re.sub(r"买好|购买", "买", text)
    text = re.sub(r"乘(?:坐|生)?(?:火)?车", "乘车", text)
    return "".join(char for char in text.casefold() if char.isalnum())


def cancellation_identity(text: str) -> str:
    head = _CANCELLATION_CUTOFF.split(text, maxsplit=1)[0]
    head = re.sub(r"^你(?:也|还)?(?:需要|要|得|负责)", "", head)
    return action_key(_action_title(head) or head)


def _cancellation_target(clause: str) -> str | None:
    clause = _UPDATE_LABEL.sub("", clause.strip())
    match = _CANCELLED_ACTION.fullmatch(_CANCEL_LABEL.sub("取消", clause.strip()))
    if not match or re.search(r"通知.{1,12}取消$", clause):
        return None
    target = (match[1] or match[2]).strip(" ，,")
    return target if _action_title(target) or _physical_request(target) else None


def cancelled_request_key(clause: str) -> str | None:
    target = _cancellation_target(clause)
    # A cancellation naming a specific occurrence cannot remove all versions.
    if not target or _DATE_START.match(target) or CONDITION.match(target) or _CANCELLATION_CUTOFF.search(target):
        return None
    return cancellation_identity(target)


def cancellation_keys(text: str) -> set[str]:
    return {key for clause in _BREAK.split(text) if (key := cancelled_request_key(clause))}


def revised_cutoff(clause: str) -> str | None:
    if _UNSET.fullmatch(clause):
        return clause
    change = _REVISED_CUTOFF.fullmatch(clause)
    return change[1] if change and _DATE_START.fullmatch(change[1]) else None


def is_timing_line(text: str) -> bool:
    line = text.strip().rstrip("。；;")
    label = _STANDALONE_TIME.match(line) or _SCHEDULE_LABEL.match(line)
    return bool(adjustment(line) or _is_trailing_cutoff(line) or revised_cutoff(line) or (label and _DATE_START.fullmatch(line[label.end():])))


_HEADING = re.compile(
    r"^(?:\d{4}[-年]\d{1,2}[-月]\d{1,2}日?(?:[（(]周.[）)])?\s*)?"
    r"(?:[\u4e00-\u9fff]{0,10}(?:通知|提示|分工)|实际要求|补充(?:通知)?|(?:再次|最终|最新|第[一二三四五六七八九十0-9]+次)?(?:更新|更正|改期)|群主|组长|小.)\s*[:：]\s*"
    r"|^\d{4}[-年]\d{1,2}[-月]\d{1,2}日?(?:[（(]周.[）)])?\s*(?:[:：，,]|(?=今晚))\s*")
_EXAMPLE = re.compile(r"^(?:以下|[^，。；:：]{0,8}培训|教材|模板|填写示例).{0,18}(?:示例|样例|不用照做|不需要照做)|^(?:示例|样例|样本|例如)(?:要求)?[:：]")
_ACTUAL = re.compile(r"^(?:本轮|本次)?(?:实际|正式|本次要求|最新通知|更正)")
_RETRACTION = re.compile(r"^([^，,。]{1,28}?)(?:不用|不必|无需|无须)(?:再)?(?:提交|上传|交|发)了?$")
_WITHDRAW_PREVIOUS = re.compile(
    r"(?:(?:取消|撤回)(?:这件事|上一条|刚才那条)|"
    r"(?:这件事|上一条|刚才那条|后来|刚才|现在)?(?:已|已经)?(?:取消|撤回|作废)了?)"
)


_COMPLETED = re.compile(r"([^，,。]{2,20})已(?:经)?(提交|上传|发送|归还|交回|领取)(?:完毕|成功|了)?")


def closed_actions(texts: Iterator[str]) -> set[str]:
    """Resolve object-only closures against preceding requests, in source order."""
    active = {}
    closed = set()
    for text in texts:
        for sentence in _sentences(text):
            clause = _HEADING.sub("", sentence)
            done = _COMPLETED.fullmatch(clause)
            closure = done or _RETRACTION.fullmatch(clause)
            if closure:
                keys = [k for k, title in active.items()
                        if title.endswith(closure[1]) and (not done or done[2] in title)]
                if len(keys) == 1:
                    key = keys[0]
                    active.pop(key)
                    closed.add(key)
            elif title := _action_title(clause):
                key = cancellation_identity(title)
                closed.discard(key)
                active[key] = title
    return closed


_HISTORIC_QUOTE = re.compile(
    r'(?:旧(?:帖|版|通知|要求|公告)(?:写着|写的|说|中)?[：:]?\s*[“「"]|'
    r'[“「"](?=去年|上次|往年|原来|曾经))[^”」"\n]{1,500}[”」"]'
)


def _sentences(text: str):
    # Split historical quotations before sentence segmentation so inner
    # semicolons do not turn the second quoted action into a live request.
    if "演示" in text:
        text = re.sub(r"(?:演示稿|演示文本|演示样例)[^“「\n]{0,60}\s*[“「][^”」]{1,3000}[”」]", "。", text)
    if any(mark in text for mark in '“「"'):
        text = _HISTORIC_QUOTE.sub("。", text)
    example = False
    reader = _reader_name(text)
    participants = _participants(text) if reader else set()
    for sentence in _BREAK.split(text):
        sentence = sentence.strip()
        if sentence.startswith("你") and sentence.endswith(("吗", "么")):
            continue
        if reader:
            speaker = _speaker(sentence, participants)
            start = speaker.end() if speaker else 0
            body = sentence[start:]
            if speaker and speaker["name"] != reader and _OWN_COMMITMENT.match(body):
                # A comma alone doesn't transfer the speaker's promise to the reader.
                # Resume only when a new instruction is addressed explicitly.
                request = re.search(rf"[，,]\s*(?=(?:你|请|麻烦|劳驾|[@＠]|{reader}[，,]))", body)
                if not request:
                    continue
                body = body[request.end():]
                sentence = sentence[:start] + body
            mention = re.match(r"[@＠]([\w·]{1,16})[\s，,:：]+", body)
            addressed = mention or _CHAT_TO.match(body)
            if addressed:
                name = addressed[1]
                if name != reader and (mention or name in participants or re.fullmatch(_PERSON, name)):
                    continue
                if name == reader and (mention or not speaker):
                    sentence = sentence[:start] + body[addressed.end():]
        speech = re.match(r"^[^，,：:。]{1,6}[：:]\s*(?=(?:那就|那么)请)", sentence)
        if speech:
            sentence = sentence[speech.end():]
        if not sentence:
            continue
        if _ACTUAL.match(sentence):
            example = False
        if _EXAMPLE.search(sentence):
            example = '：' not in sentence and ':' not in sentence
            continue
        if not example and not re.match(r"^(?:旧版|旧|往年|上次)(?:通知|要求|示例)[:：]", sentence):
            yield sentence


_PERSON = r"(?:[小老阿][\u4e00-\u9fff]{1,2}|[\u4e00-\u9fff]{1,3}(?:老师|主任|经理|组长|师傅|同学|叔|姐|哥|工|导)|班长|组长)"
_CHAT_LINE = re.compile(r"^\s*(?P<name>[\u4e00-\u9fff]{2,4})[：:]\s*")
_CHAT_TO = re.compile(r"^([\u4e00-\u9fff]{2,4})[，,]\s*")
_SPEECH = re.compile(rf"^\s*(?P<name>{_PERSON})[：:]\s*")
_NAMED_ADDRESSEE = re.compile(rf"^({_PERSON})[，,]\s*(?=请|麻烦|你|把|将)")
_SALUTATION = re.compile(rf"^(?:{_PERSON}|[\u4e00-\u9fff]{{2}})[，,]\s*(?=请|麻烦|你|把|将)")
_FIRST_PERSON = re.compile(r"(?P<verb>私发|发送|转发|提交|递交|转交|交|发|寄|报|传|送)给我(?!们|的|方|司)|发我(?=一|两|[0-9])")
_NEGATIVE_WRAP = re.compile(r"(?:请勿|不要|别再|不必|不用|无需|无须|禁止)(?:再|重新)?$")
_SPEAKER_LINE = re.compile(r"^[^，,。；;：:\s]{1,8}[：:]")
_INTRO = re.compile(rf"^(?:{_PERSON}[，,]\s*)?我是(?:[^，,。；\n]{{1,12}}的)?({_PERSON})[。！\n]")


def attribute_handoff(text: str, sender: str, quote: str = "") -> str:
    """Only rewrite a third-person paraphrase when the speaker and whole request agree."""
    if text.endswith("发来") and "把" in text:
        return text.removeprefix("帮我")[:-2] + "发给" + sender
    if quote and ("给他" in text or "给她" in text):
        handoff = re.fullmatch(
            rf"(把|将)?{re.escape(sender)}(?:要|需要)的([^，。；给]{{2,32}}?(?:私发|发|交|寄))给[他她]([^，。；给]{{0,10}})[。！]?", text)
        if handoff:
            request = handoff[2] + "给我" + handoff[3]
            body = re.sub(r"^(?:[^，,：:]{1,6}[，,：:]\s*){0,2}", "", quote.strip())
            if action_key(request) == action_key(body):
                return (handoff[1] or "") + handoff[2] + "给" + sender + handoff[3]
    return _FIRST_PERSON.sub(lambda m: (m['verb'] or '发') + '给' + sender, text)


def resolve_recipient(source: str, quote: str, title: str) -> str:
    """Correct a salutation mistaken for the author, only on one exact handoff."""
    if "给我" not in quote or "给" not in title:
        return title
    # A direct first-person request may be reported as "给对方". Fix only
    # that argument; replacing the entire title would discard resolved objects.
    if ("给对方" in title and quote and source.count(quote) == 1
            and title.count("给") == quote.count("给") == 1
            and not re.search(r"[:：](?!\d)|转述|转发|说[，,]|对方|[“「]", source)):
        direct = re.search(r"(私发|发送|转交|提交|寄|交|发)给我(?=[，,。！!；;]|$)", quote)
        if direct:
            purpose = re.search(direct[1] + r"给对方((?:用来|用于|做)[\w·]{1,12})(?=[，,。！!；;]|$)", title)
            if purpose and purpose[1] in source:
                return title[:purpose.start()] + direct[1] + "给我" + title[purpose.end():]
            return re.sub(direct[1] + r"给对方(?=[，,。！!；;]|$)", direct[1] + "给我", title)
    greeting = re.match(rf"^\s*({_PERSON})[，,、]", source)
    if not greeting or source.count(quote) != 1 or re.search(r"[:：](?!\d)", source):
        return title
    handoff = re.search(r"(私发|发送|发|转交|交|提交|寄)给我(?:吧|哦)?[。.!！]?$", quote.strip())
    if not handoff or len(_FIRST_PERSON.findall(quote)) != 1:
        return title
    verb = handoff[1]
    wrong = verb + "给" + greeting[1]
    if title.count("给") != 1 or not title.rstrip("。.！!").endswith(wrong):
        return title
    # Do not borrow an object from another clause just because the recipient matches.
    body = re.sub(r"^(?:请|麻烦|你|有空时|帮我|把|将)+", "", title.partition(wrong)[0]).rstrip("，,并 ")
    if len(body) < 2 or body not in quote[:handoff.start()]:
        return title
    return title.replace(wrong, verb + "给我")


_OWN_COMMITMENT = re.compile(r"^(?:[\w·]{1,20}?(?:由|归)?)?我(?:负责|来|会|自己|这边负责)(?:做|交|发|寄|送|装|收|写|整理|处理|准备|提交|上传)")
_READER = re.compile(r"^【(?:[^】\n]{0,24}你是|你在群里叫|你的(?:群)?(?:昵称|名片)是)([\u4e00-\u9fff]{2,4})】")


def _reader_name(text: str) -> str:
    reader = _READER.match(text)
    return reader[1] if reader else ""


def _participants(text: str) -> set[str]:
    """Free-form nicknames are meaningful only in an explicitly addressed transcript."""
    labels = {label["name"] for line in text.splitlines() if (label := _CHAT_LINE.match(line))}
    return labels.difference({"示例", "样例", "通知", "要求", "举例", "例如", "模板", "提醒", "注意", "时间", "地点"})


def _speaker(sentence: str, participants):
    if participants and (label := _CHAT_LINE.match(sentence)) and label["name"] in participants:
        return label
    return _SPEECH.match(sentence)


def _addressed_body(sentence: str, reader: str, participants) -> str:
    label = _speaker(sentence, participants)
    if not label:
        return sentence
    body = sentence[label.end():]
    if reader and body.startswith((reader + "，", reader + ",")):
        return body[len(reader)+1:].lstrip()
    return _SALUTATION.sub("", body)


def normalize_pasted_prose(text: str, *, field_lines=None) -> str:
    """Rejoin Chinese prose split at the text column, preserving new tasks and lists."""
    if "\n" not in text:
        return text
    lines = text.splitlines(keepends=True)
    width = max(len(line.strip()) for line in lines)
    prose = width >= 24 and sum(len(line.strip()) >= width * 0.72 for line in lines) >= 2
    if not prose and not any(_NEGATIVE_WRAP.search(line.rstrip()) for line in lines[:-1]):
        return text
    # A flattened table can use spaces instead of visible separators. Preserve
    # physical row boundaries before the prose wrap heuristic loses them.
    if field_lines is None:
        field_lines = assignment_fields(text)
    result = [lines[0]]
    for left, right in zip(lines, lines[1:]):
        before, after = left.strip(), right.strip()
        if before.rstrip("。；;") in field_lines or after.rstrip("。；;") in field_lines:
            result.append(right)
            continue
        if (_NEGATIVE_WRAP.search(before) and ACTION.match(after) and
                not any(c in left + right for c in ("|", "\t"))):
            result[-1] = result[-1].rstrip()
            right = right.lstrip()
        elif (prose and len(before) >= width * 0.72 and re.search(r"[，。！？；]", before)
                and re.search(r"[\u4e00-\u9fff]$", before) and re.match(r"[\u4e00-\u9fff]", after)
                and not any(ch in left + right for ch in ("|", "\t"))
                and not (_SPEAKER_LINE.match(after) or _NUMBERED.match(after) or _REQUEST.match(after) or ACTION.match(after)
                         or _NEGATED_DIRECTIVE.match(after) or _HEADING.match(after)
                         or _DATE_START.match(after) or CONDITION.match(after))):
            result[-1] = result[-1].rstrip()
            right = right.lstrip()
        result.append(right)
    return "".join(result)


def _prepared_sentences(text: str) -> Iterator[str]:
    # Check the addressee before introducing any synthetic breaks. A second
    # dated clause or a "then" still belongs to the same recipient.
    if _reader_name(text):
        for sentence in _sentences(text):
            yield from (piece.strip() for piece in _BREAK.split(_prepare(sentence)) if piece.strip())
    else:
        yield from _sentences(_prepare(text))


def _prepare(text: str) -> str:
    if '\n' in text:
        text = re.sub(r"(?<=前)\s*\n\s*(?=上传|提交|归还|发送)", "", text)
        text = re.sub(r"(\d{4}-\d\d-\d\d)\s*\n\s*(?=归还|上传|提交)", r"\1 ", text)
    if '你只需' in text:
        text = re.sub(r'(?<![。；，,\n])(?=你只需)', '；', text)
    if '然后' in text:
        text = re.sub(r'(?<![。；，,\n])然后(?=[^，。；]{1,12}发给)', '；然后', text)
    if '号' in text:
        scope = re.search(r"[（(](?:都在)?(\d{4})年(?:(\d{1,2})月)?[）)]", text)
        if scope:
            text = text[:scope.start()] + text[scope.end():]
            if scope[2]:
                text = re.sub(r"(?<![\d月])(\d{1,2})号", rf"{scope[2]}月\g<1>号", text)
            text = re.sub(r"(?<![\d年])(\d{1,2}月\d{1,2}号)", rf"{scope[1]}年\1", text)
    if '，' in text or ',' in text:
        text = re.sub(r"[，,](?=(?:若|如果|如需|之后发|现在改成|实际仅需|(?:学生|志愿者|同学)请))", "；", text)
        text = re.sub(r"(?<=[，,])(\d{4}年\d{1,2}月\d{1,2}日\d{1,2}:\d{2}前)(?=[。；;]|$)", r"截止\1", text)
        def boundary(match):
            # Keep the date with its condition. Bound the look-back on long lists.
            prefix = text[max(0, match.start() - 80):match.end()]
            clause = re.split(r"[。；;！!\n]", prefix)[-1]
            return match[0] if CONDITION.fullmatch(clause) else "；"

        text = re.sub(r"[，,]\s*(?=你?\d{1,4}年?\d{1,2}月|现场志愿者|等.{1,14}再提交|.{1,10}确认后再|今晚|明晚|明天中午)", boundary, text)
    text = re.sub(r"(?<=见)(?=请在)|(?<=开幕)(?=现场)|(?<=回执)(?=我已)", "；", text)
    text = re.sub(r"(?<=[\u4e00-\u9fff])\.\s*(?=请)", "；", text)
    return text


_RESTRICTED_REQUEST = re.compile(
    r"^只有(?P<scope>[^，,。；]{2,36})才(?:需要|需|须|要)(?P<task>(?:上传|提交|补交|发送|交回)[^，,。；]{1,36})$"
)
_GROUP_HANDOFF = re.compile(
    r"^请(?:这部分人|这些人|上述人员|以上人员)(?P<when>[^，,。；]*?)(?P<to>(?:发给|交给|发送给)[^，,。；]{1,18})"
    r"(?:[，,](?:其余|其他)人等通知)?$"
)
_PAIRED = re.compile(
    r"^(?:请)?(?:把|将)([^，,。；和与及、]{2,24})[和与及、]([^，,。；和与及、]{2,24})分别"
    r"(发给|交给|寄给|发送给)([^，,。；和与及、]{1,12})[和与及、]([^，,。；和与及、]{1,12})$"
)


def delivery_pair(quote: str, title: str) -> tuple[str, str] | None:
    if "分别" not in quote:
        return None
    pair = _PAIRED.fullmatch(quote.strip().rstrip("。；;"))
    if not pair:
        return None
    return next(((obj, to) for obj, to, other in [(pair[1], pair[4], pair[2]), (pair[2], pair[5], pair[1])]
                 if obj in title and to in title and other not in title), None)


def _paired_deliveries(action: ActionClause, next_sentence: str) -> list[ActionClause]:
    pair = _PAIRED.fullmatch(action.evidence)
    if not pair or pair[1] == pair[2]:
        return [action]
    results = []
    for obj, other, recipient in [(pair[1], pair[2], pair[4]), (pair[2], pair[1], pair[5])]:
        title = f"把{obj}{pair[3]}{recipient}"
        timing = ""
        for detail in re.split("[，,]", next_sentence):
            label, _, body = detail.partition("的")
            if len(label) < 2 or not obj.startswith(label) or other.startswith(label):
                continue
            if re.fullmatch(r"等[^，,]{1,20}后再(?:交|发|寄|发送)", body):
                title = body.partition("再")[0] + "再" + title
            elif re.search(r"(?:点|分|时|:\d\d)前", body) and _DATE_START.match(body):
                timing = detail
        results.append(replace(action, title=title, timing_evidence=timing))
    return results


def _revised_object(text: str) -> str | None:
    # Only carry a single named object to an explicit replacement instruction.
    objects = re.findall(
        r"(?:^|[。；\n])([^，,。；\n]{2,24}?)原(?:要求|定于)[^，,。；\n]{1,30}(?:提交|上交|上传)", text)
    if re.search(r"(?:这项|该项|此项)(?:已经|已)?恢复", text):
        objects.extend(re.findall(
            r"(?:^|[。；\n])原定[^，,。；\n]{1,26}?(?:提交|交|上传)的([^，,。；\n]{2,24}?)(?:一度|已|后来)?取消", text))
    if len(objects) == 1 and not re.search(r"和|及|、|示例|仅供|负责|不用|不必|无需|取消", objects[0]):
        return objects[0]
    return None


_DISPATCH = re.compile(
    r"^(?:(?:这回|这次|本次)?(?:得|还得)?(?:请|麻烦)(?:你|大家)?)(?:分开|分别)(寄出?|发送|递送|邮寄)$")
_ALLOCATION = re.compile(
    r"给([^，,。；]{1,16})的是([一二两三四五六七八九十百\d]+(?:枚|卷|个|份|套|包|盒|张|箱|件|本|袋)[^，,。；]{1,22})")


def _distribution_rows(previous: str, sentence: str) -> list[ActionClause]:
    request = _DISPATCH.fullmatch(previous)
    if not request or re.search(r"取消|作废|不用|无需|不必|已[经寄]|[改换]成", sentence):
        return []
    rows = []
    for part in re.split(r"[，,]", sentence):
        match = _ALLOCATION.fullmatch(part.strip())
        if not match:
            break
        rows.append(ActionClause(f"{request[1]}给{match[1]}{match[2]}", part.strip()))
    return rows if len(rows) > 1 else []


_WITHDRAWN_VERSION = re.compile(
    r"(?:旧版|初版|原版)(?P<object>[^，,。；]{1,25}?)(?:别|不要|不用|不再|无需)(?:再|往外)?(?:发|交|寄|提交|发送|上传)")
_VERSION_CHANGE = re.compile(
    r"(?P<change>改用|换成|改成|改发|改交)[^，,。；]{0,20}?(?P<new>修订版|新版|定稿版|最终版|更新版)$")
_RESUMED_DELIVERY = re.compile(r"^(?:还是|仍然|仍旧|依然)(?P<verb>发给|交给|寄给|发送给|提交给)(?P<to>[^，,。；]{1,12})(?:[，,]|$)")
_FINAL_DATE = re.compile(r"(?:现在|最终|现已|现|最新)?(?:提前到|推迟到|调整到|延至|改为|改到)([^，,。；]+)$")
_COUNTED = re.compile(r"(?:数一下|清点|盘点)(?:一下)?([^，,。；]{1,16}?)吧?$")


def _replacement(previous: str, current: str) -> ActionClause | None:
    follow = _RESUMED_DELIVERY.match(current)
    if not follow or not (change := _VERSION_CHANGE.search(previous)):
        return None
    prior = _WITHDRAWN_VERSION.search(previous)
    if not prior or re.search(r"取消|撤销|作废|不用|不必|无需|示例|上次|不要", previous[change.start():] + current):
        return None
    latest = _FINAL_DATE.search(current)
    timing = latest[1] if latest and _DATE_START.fullmatch(latest[1]) else ""
    return ActionClause(f"把{change['new']}{prior['object']}{follow['verb']}{follow['to']}",
                        follow[0].rstrip("，,"), timing_evidence=timing)


_PRIOR_HANDOFF = re.compile(
    r"^(?:原本|原定|原来)([^，,。]{2,24}?)(最迟|最晚|不晚于)([^，,。]{6,32}?)"
    r"((?:交到|交给|提交到|发给)([^，,。]{1,18}))[，,](.+)$")


def _is_trailing_cutoff(text: str) -> bool:
    return text.endswith("截止") and bool(_DATE_START.fullmatch(text[:-2]))


def _shifted_handoff(sentence: str) -> ActionClause | None:
    """An old date is active only as the basis of an explicit revision."""
    prior = _PRIOR_HANDOFF.fullmatch(sentence)
    if not prior or not _DATE_START.fullmatch(prior[3]):
        return None
    change = prior[6].replace("现在" + prior[5] + "把", "现在把", 1)
    offset = adjustment(change)
    if not offset or re.search(r"不用|不要|取消|示例|不再|已交", prior[1]):
        return None
    return ActionClause("把" + prior[1] + prior[4], sentence,
                        timing_evidence=prior[2] + prior[3], shift=offset)


def has_deadline_shift(evidence: str) -> bool:
    if "期限" not in evidence and "截止" not in evidence:
        return False
    first, *later = evidence.split("。")
    return bool(_shifted_handoff(first) or any(adjustment(change) for change in later))


def _resolve_transfer(previous: str, title: str) -> str:
    # A single physically present item and one named collector are needed.
    collector = re.match(r"^([\u4e00-\u9fff]{2,6})要是[^，,]+[，,]", title)
    thing = re.fullmatch(r"[^，,。]{1,12}(?:放|摆|留)(?:着|了)一?[个只件袋箱本份包]([^，,。]{2,25})", previous)
    if not collector or not thing or re.search(r"和|或|及|、|不是|没有|别|不要|没放", previous):
        return title
    return re.sub(r"把它(交|递|送|转交)给[他她]$", lambda m: f"把{thing[1]}{m[1]}给{collector[1]}", title)


_INSPECTION = re.compile(r"(?:检查|核查|查看)(?:一下)?([^，,。；]{2,24}?)(?:有没有|是否有?)([^，,。；]{1,10})$")
_REPORT_ID = re.compile(r"对应的(编号|序列号|[\u4e00-\u9fff]号)")


def _inspection_report(previous: str, title: str) -> str:
    """Restore an implicit numbered object only when both the defect and ID agree."""
    report = _REPORT_ID.search(title)
    if not report or not (inspection := _INSPECTION.search(previous)):
        return title
    description, defect = inspection.groups()
    if not title.startswith(("发现" + defect + "的话", "如果发现" + defect, "若发现" + defect)):
        return title
    if re.search("和|或|及|与|以及|、", description):
        return title
    subject = description.rsplit("的", 1)[-1]
    if len(subject) < 2 or (report[1] not in ("编号", "序列号") and not subject.endswith(report[1][0])):
        return title
    return title[:report.start()] + f"对应{subject}的{report[1]}" + title[report.end():]


def _revisions(text: str, sentences: Iterator[str], records: Records | None = None):
    revised = "把" in text and re.search(r"说错|弄错|写错|更正", text) and re.search(r"锁|关闭|关掉|停用|失效|不能用", text)
    linked = re.search(r"这批一|这个数|数量|结果|别|不要|请勿|愿意|同意|改好的|第\s*\d|截止|分别|把它|将它|赶在|等.{1,32}后|参加|只在|语音转|每[轮趟场次批]", text)
    records = records if records is not None else collect_records([text])
    if records.origins and "改交" in text:
        for raw in text.splitlines():
            row = raw.strip().rstrip("。；;")
            if row in records.rows and records.rows[row] is None:
                for part in _BREAK.split(row):
                    if part and text.count(part) == 1:
                        records.rows.setdefault(part, None)
    dated = may_resolve(text)
    if not revised and not linked and not dated:
        return sentences, records.rows
    lines = list(sentences)
    changes = channel_changes(lines) if revised else {}
    changes.update(records.rows)
    if dated:
        resolve_instructions(lines, changes, ACTION)
    if linked:
        connect(lines, changes)
    return lines, changes


_HEAD_TIME = re.compile(r"^((?:今天|明天|后天|下周[一二三四五六日天]|周[一二三四五六日天])(?:早上|上午|下午|晚上|中午)?|明早|今晚)[，,]\s*")
_PRECONDITION = re.compile(r"^((?:如果|若|要是|只有|等到?)[^，,。]{3,36})[，,]\s*(?:你?[才再就])?")
_DISPOSAL_PREFIX = re.compile(r"^(?:麻烦你?|请你?|你(?:这边)?)(?:只(?:要|需)?|仅)?(?:帮我|负责|要|直接)?(?=把|将)")
_UNCHANGED = re.compile(r"[^，,。；]{1,24}留在?原[处地](?:不动)?$")
_PLACEMENT_LIMIT = re.compile(
    r"[^，,。；]{1,24}?(?:(?:仍然?|照旧|依旧|继续)(?:放|留|摆|搁)在[^，,。；]{1,18}|保持原位(?:不动)?)")
_OPEN_ARGUMENT = re.compile(
    r"(?:要|该|应该|需)?(?:[\u4e00-\u9fff]{1,4})(?:给|往|到|向)?"
    r"(?:谁|何处|什么(?:材料|东西)?|哪(?:里|儿|位|个|家|一位)(?:老师|部门|单位|地方|位置|人)?)$")
_EXEMPT_FOLLOWUP = re.compile(
    r"[^，,。；]{1,32}?(?:无需|无须|不需要?|不用|不必)(?:再(?:次)?|另(?:行|外)?|重新)?"
    r"(?:回复|答复|转发|上传|提交|补发|另交|回信|确认)(?:了)?$")
_DISPOSAL = re.compile(
    r"^(?:麻烦你?|请你?|你(?:帮我|负责|要|直接)?)?(把|将)([^，,。；]{2,44}?)"
    r"([\u4e00-\u9fff]{1,4}(?:到|给|进|回|成|出来|下来|上去|起来|一下))([^，,。；]{0,24})$")
_NON_ORDER = re.compile(r"取消|撤回|不用|无需|不必|不要|不再|没让|别再|作废|不需要|吗|是否|示例|举例|反例|模板|已(?:经|由)|转述|以前|上次|如果你|习惯|说的|说过")


def same_conditional_request(source: str, clause: str, title: str) -> bool:
    """Allow a named antecedent only for an immediate, single-party assignment."""
    original, proposed = _PRECONDITION.match(clause), _PRECONDITION.match(title)
    if not original or not proposed or not re.match(r"^(?:你)?才", clause.partition("，")[2] or clause.partition(",")[2]):
        return False
    body = compact_quote(clause[original.end():])
    if (not body or body != compact_quote(title[proposed.end():]) or _NON_ORDER.search(body.split(",")[0])
            or not (_new_request(clause) or _plain_title(clause))):
        return False
    if original[1] == proposed[1]:
        return True
    premise = re.fullmatch(r"(如果|若|只有|要是)(?:他|她)([^，,]+)", original[1])
    if not premise or source.count(clause) != 1:
        return False
    prefix = source.partition(clause)[0].rstrip("。；; \n")
    previous = re.split(r"[。；;！？!?\n]", prefix)[-1]
    actor = re.fullmatch(r"([\w·]{2,12})负责[\w·]{2,22}", previous)
    if not actor or re.search(r"和|及|与|或|不|没|由|曾|已|取消|示例|原来", previous):
        return False
    return proposed[1] == premise[1] + actor[1] + premise[2]


_MATERIAL_CHANGE = re.compile(
    r"^(?P<day>(?:今[天晚]|明[天早晚]|后天|(?:下|本)?周[一二三四五六日天])"
    r"(?:早上|上午|中午|下午|傍晚|晚上|凌晨)?)?"
    r"(?P<request>请你?|麻烦你?|你(?:先|只需)?|(?:本次|此次)(?:只|仅)?)?"
    r"(?P<body>把[^，,。；]{2,42}?(?:"
    r"[\u4e00-\u9fff]{1,3}(?:在|到|入|进|回|给|成|上)[\w·“”《》\- ]{1,28}|"
    r"[\u4e00-\u9fff]{1,3}(?:掉|完|齐|紧|好|干净|起来|下来|一遍)|"
    r"(?:涂|染|刷|改)(?:成)?[红橙黄绿青蓝紫黑白灰])"
    r"(?:[，,].{1,60})?)$"
)

# An event can be the subject of 等 but cannot become the person assigned the task.
_EVENT_THEN = re.compile(
    r"^(?:请你?|麻烦你?|你)?(?P<event>等(?:到)?[^，,。；]{2,32}?|只有在[^，,。；]{2,32}?)"
    r"[，,]?\s*你?(?:再|才)(?=把|将)"
)


def _event_request(clause: str) -> ActionClause | None:
    match = _EVENT_THEN.match(clause)
    if not match or re.search(r"已经|是否|怎么|为什么|说过|示例|转述|取消|撤回|作废|做完了", clause):
        return None
    if re.search(rf"(?:[他她我]们?|{_PERSON}|(?:让|叫|改由|交由|安排)[\w·]{{1,10}})$", match["event"]):
        return None
    body = clause[match.end():]
    if not (_physical_request(body) or _new_request("请" + body)):
        return None
    return ActionClause(body, clause, planned=match["event"])


def _physical_request(clause: str) -> ActionClause | None:
    """An imperative disposal construction with a destination or observable result."""
    match = _MATERIAL_CHANGE.fullmatch(clause)
    if not match:
        return None
    head = re.split("[，,]", match["body"], maxsplit=1)[0]
    if (_NON_ORDER.search(head) or _is_background(head)
            or re.search(r"不|没|已|是否|怎么|为什么|别人|负责|前者|后者|[吗呢了的着]$|取消|不用做|不必做|作废|示例|说过", head)
            or re.search(r"取消|作废|算了|不用做|已完成|这件事|不需要做|撤回", clause)):
        return None
    return ActionClause(match["body"], clause, timing_evidence=match["day"] or "")


def _new_request(clause: str) -> ActionClause | None:
    """Fill a lexical gap only at the point where a new request may begin.

    Calling this inside the ordered pass lets a later withdrawal remove the
    action. A rejected reference or a resolved edit must never reach this path.
    """
    trigger = _PRECONDITION.match(clause)
    body = clause[trigger.end():] if trigger else clause
    # A scoped content instruction can establish a bare imperative without 请.
    scoped = body.startswith(("把", "将")) and re.search(r"一下[，,]只(?:写|填|记|录入)", body)
    reader = _DISPOSAL_PREFIX.match(body)
    if reader:
        body = body[reader.end():]
    if not trigger and not scoped and not reader:
        return None
    head = re.split("[，,]", body, maxsplit=1)[0]
    if (_NON_ORDER.search(head) or _NEGATED_DIRECTIVE.match(head) or _is_background(head)
            or re.search(r"[，,](?:我|她|他|你)负责", body)
            or head.endswith(("了", "的", "着")) or re.search(r"曾经|已经|算是|好像|似乎|会不会", head)):
        return None
    match = _DISPOSAL.fullmatch(head)
    if match:
        if re.search(r"(?:把|将)(?:前者|后者|它|这份|那份|前一个|后一个)", head):
            return None
    elif not (trigger and head.startswith(("到", "去", "向", "找")) and len(head) >= 5):
        return None
    title = clause if trigger else body
    return ActionClause(title, clause, planned=trigger[1] if trigger else "")


def find_actions(text: str, *, records: Records | None = None) -> list[ActionClause]:
    if refs := resolve_references(text, _reader_name(text)):
        return [ActionClause(r.title, r.spans[0], timing_evidence="截止 " + r.timing if r.timing else "",
                             shift=r.shift) for r in refs]
    if handoffs := revised_handoffs(text):
        return [ActionClause(row.text, row.evidence, timing_evidence="截止 " + row.timing if row.timing else "")
                for row in handoffs]
    if layout := read_layout(text):
        return [ActionClause(item.text, item.action, timing_evidence="截止 " + item.timing, shift=item.shift)
                for item in layout]
    # OCR can split the date and verb across physical lines in a single request.
    text = re.sub(r"(之前|以前|点前|号前|日前)\s*\n\s*(?=买好|提交|上传|交回|把)", r"\1", text)
    actions: list[ActionClause] = []
    previous = ""
    form_spec = None
    intro = _INTRO.match(text)
    reader = _reader_name(text)
    participants = _participants(text) if reader else set()
    fields = assignment_fields(text)
    normalized = normalize_pasted_prose(text, field_lines=fields)
    sentences, changes = _revisions(text, _prepared_sentences(normalized), records)
    for sentence in sentences:
        # _sentences already scopes multi-line examples. A separate withdrawal
        # must reach the ordered cancellation pass without disabling its neighbours.
        recover = not re.search(r"示例|样例|反例|举例|取消|撤回", sentence)
        if fields.get(sentence) or sentence in changes:
            binding = fields[sentence].popleft() if fields.get(sentence) else changes[sentence]
            if binding:
                for when in binding.sittings or (binding.planned,):
                    actions.append(ActionClause(binding.title, binding.spans[0],
                                                timing_evidence="截止 " + binding.timing if binding.timing else "",
                                                planned=when, shift=binding.shift, needs_review=binding.needs_review))
            previous = ""
            continue
        label = _speaker(sentence, participants)
        sender = label["name"] if label else intro[1] if intro else ""
        if label:
            sentence = _addressed_body(sentence, reader, participants)
        sentence = _HEADING.sub("", sentence)
        if "期限" in sentence or "截止" in sentence:
            question = ("？" in text or "?" in text) and (sentence + "？" in text or sentence + "?" in text)
            if not question and (prior := _shifted_handoff(sentence)):
                actions.append(prior)
                previous = prior.evidence
                continue
            if not question and (offset := adjustment(sentence)):
                if len(actions) == 1 and actions[-1].evidence == previous:
                    last = actions[-1]
                    title = re.split(r"[，,]原定(?=\d)", last.title, maxsplit=1)[0]
                    actions[-1] = replace(last, title=title, evidence=last.evidence + "。" + sentence,
                                          timing_evidence=last.timing_evidence or last.evidence,
                                          shift=(last.shift or timedelta()) + offset)
                    previous = actions[-1].evidence
                continue
        if (actions and actions[-1].evidence == previous and len(sentence) <= 30
                and (delivery := re.fullmatch(r"(写|填|记|录入)(?:完|好)(?:后)?(?:放到|放进|交给|送到|交到)[\w·-]{2,20}", sentence))
                and "只" + delivery[1] in previous and not _NON_ORDER.search(sentence)
                and not any(sentence + q in text for q in ("？", "?"))):
            last = actions[-1]
            actions[-1] = replace(last, title=last.title + "，" + sentence, evidence=previous + "。" + sentence)
            previous = actions[-1].evidence
            continue
        if sentence.startswith("给") and (rows := _distribution_rows(previous, sentence)):
            if actions and actions[-1].evidence == previous:
                actions.pop()
            actions.extend(rows)
            previous = sentence
            continue
        if requirement := re.search(r"(?:门口|入口|现场)要求你(出示|提供|携带)([^，,。]+)$", sentence):
            sentence = "请" + requirement[1] + requirement[2]
        completed = _COMPLETED.fullmatch(sentence)
        if completed:
            matches = [i for i, action in enumerate(actions)
                       if completed[2] in action.title and action.title.endswith(completed[1])]
            if len(matches) == 1:
                actions.pop(matches[0])
            continue
        if sentence.startswith(("到底谁", "谁说", "是不是", "要不要")):
            continue
        # An unresolved recipient/object is a question, unless the task itself
        # is to find the answer. Never discard a preceding affirmative clause.
        if (_OPEN_ARGUMENT.fullmatch(sentence)
                and not re.search(r"请|核实|确认|询问|查明|问清|核对|查查|了解|调查", sentence)):
            previous = ""
            continue
        if _EXEMPT_FOLLOWUP.fullmatch(sentence) and not _REQUEST.match(sentence):
            previous = ""
            continue
        forward = re.search(r"仅(转给[^，,]+)[，,]不是让你", sentence)
        if forward and len(actions) == 1:
            actions[:] = [ActionClause(forward[1], sentence)]
            continue
        if negative := re.fullmatch(r"(?:请)?不要(?!忘)(.+)", sentence):
            actions = [a for a in actions if cancellation_identity(a.title) != cancellation_identity(negative[1])]
            continue
        if partial := re.fullmatch(r"(.+?)(?:和|及|、)([^，,]+)[，,]\2取消", sentence):
            sentence = partial[1]
        revision = re.fullmatch(r"(.+?)原定[^，,]+截止[，,]现改为(.+)", sentence)
        if revision:
            sentence = f"{revision[1]}，截止{revision[2]}"
        if _WITHDRAW_PREVIOUS.fullmatch(sentence):
            if actions and previous == actions[-1].evidence:
                actions.pop()
            previous = ""
            continue
        if re.search(r"这件事(?:就?算了|不用做了|不必做了)|不再需要前面那份", sentence):
            if len(actions) == 1:
                actions.clear()
            continue
        if re.search(r"提交流程取消|无须再交$", sentence):
            continue
        withdrawn = _RETRACTION.fullmatch(sentence)
        if withdrawn:
            actions = [a for a in actions if not a.title.endswith(withdrawn[1])]
            continue
        if re.search(r"截止(?:时间|日期)?取消", sentence):
            sentence = re.split(r"[，,](?:原定|原截止|截止)", sentence)[0] + "，截止时间待定"
        if actions and "只收" in sentence and (limit := re.fullmatch(r"([\w·]{2,16})只收[^。；]{1,42}", sentence)):
            matches = [i for i, row in enumerate(actions) if row.title.endswith("给" + limit[1])]
            if len(matches) == 1:
                pos = matches[0]
                actions[pos] = replace(actions[pos], title=actions[pos].title + "，" + sentence)
                continue
        previous_date = ""
        period = _HEAD_TIME.match(sentence)
        if (actions and previous == actions[-1].evidence
                and (_UNCHANGED.fullmatch(sentence)
                     or (_PLACEMENT_LIMIT.fullmatch(sentence)
                         and re.search(r"(?:把|将).{1,40}(?:到|进|入|放|移|收|拿|摆|装)", actions[-1].title)))
                and not _NON_ORDER.search(sentence.removeprefix("已经"))):
            last = actions[-1]
            actions[-1] = replace(last, title=last.title + "，" + sentence, evidence=previous + "。" + sentence)
            previous = actions[-1].evidence
            continue
        waiting = _PRECONDITION.match(sentence) if sentence.startswith("等") else None
        if _AFTER_STEP.match(sentence) and any(sentence + mark in text for mark in ("？", "?")):
            continue
        for clause in _request_clauses(sentence):
            cleaned = _NUMBERED.sub("", _TITLE_PREFIX.sub("", clause.strip())).strip("：:【】 ")
            if not cleaned:
                continue
            cancelled = cancelled_request_key(cleaned)
            if cancelled:
                actions = [action for action in actions if cancellation_identity(action.title) != cancelled]
                previous = cleaned
                previous_date = ""
                continue
            target = _cancellation_target(cleaned)
            cutoff = _CANCELLATION_CUTOFF.search(target) if target else None
            scoped_date = _DATE_START.match(target[cutoff.end():] if cutoff else target) if target else None
            if scoped_date:
                matching = [index for index, action in enumerate(actions)
                            if cancellation_identity(action.title) == cancellation_identity(target)
                            and action_key(scoped_date[0]) in action_key(action.timing_evidence or action.evidence)]
                if len(matching) == 1:
                    actions.pop(matching[0])
                previous = cleaned
                previous_date = ""
                continue
            amendment = revised_cutoff(cleaned)
            if amendment and actions and (previous == actions[-1].evidence or len(actions) == 1):
                last = actions[-1]
                actions[-1] = replace(last, evidence=f"{last.evidence}，{cleaned}",
                                      timing_evidence=amendment if _UNSET.fullmatch(amendment) else f"截止 {amendment}",
                                      shift=None)
                previous = actions[-1].evidence
                previous_date = ""
                continue
            revised = _REVISED_RECEIPT.fullmatch(cleaned)
            if revised and not _CLOSED.search(cleaned):
                title = f"提交{revised[3].upper()}格式的{revised[2]}{revised[4]}"
                actions.append(ActionClause(title, f"截止 {revised[1]}，{title}"))
                previous = actions[-1].evidence
                continue
            form = _FORM_SPEC.fullmatch(cleaned)
            if form:
                form_spec = form.groups()
            if actions and previous == actions[-1].evidence and (
                    _STANDALONE_TIME.match(cleaned) or _SCHEDULE_LABEL.match(cleaned) or _is_trailing_cutoff(cleaned)):
                last = actions[-1]
                actions[-1] = replace(last, evidence=f"{last.evidence}，{cleaned}")
                previous = actions[-1].evidence
                continue
            if actions and previous == actions[-1].evidence and (
                    TEMPLATE_REFERENCE.fullmatch(cleaned) or _CHANNEL_CONSTRAINT.fullmatch(cleaned)
                    or (_DETAIL.match(cleaned) and not _is_background(cleaned))):
                last = actions[-1]
                actions[-1] = replace(last, title=f"{last.title}，{cleaned}", evidence=f"{last.evidence}，{cleaned}")
                previous = actions[-1].evidence
                continue
            named_format = _NAMED_FORMAT.match(cleaned)
            if named_format and actions and "稿" in actions[-1].title:
                last = actions[-1]
                actions[-1] = replace(last, title=f"{last.title}，格式为 {named_format[1].upper()}")
                previous = cleaned
                continue
            handoff = _GROUP_HANDOFF.fullmatch(cleaned)
            if handoff and actions and actions[-1].evidence == previous and _RESTRICTED_REQUEST.fullmatch(previous):
                when = handoff["when"]
                if not when or _DATE_START.fullmatch(when):
                    actions[-1] = replace(actions[-1], title=actions[-1].title + "，" + handoff["to"],
                                          timing_evidence=cleaned)
                    previous = cleaned
                    continue
            if replacement := _replacement(previous, cleaned):
                actions.append(replacement)
                previous = cleaned
                continue
            # Resolved ordinals return before this loop. Without an antecedent
            # neither a container verb nor a handoff establishes an object.
            if re.match(r"^(?:请你?|麻烦你?|你)?(?:把|将)(?:前者|后者)", cleaned):
                continue
            binding = explicit_request(cleaned, previous)
            if binding and binding.sittings:
                actions.extend(ActionClause(binding.title, binding.spans[0], timing_evidence=when)
                               for when in binding.sittings)
                previous = cleaned
                continue
            title = binding.title if binding else _plain_title(cleaned)
            if not title and period and cleaned == sentence and recover:
                # A time followed by an explicit reader and a destination can
                # introduce a physical task without a known delivery verb.
                move = cleaned[period.end():]
                if (re.fullmatch(r"你[去到][\w·]{2,18}(?:挂|贴|搬|取|放|装|摆|换|铺|领|拿|找)[\w·]{2,32}", move)
                        and not _NON_ORDER.search(move) and not _is_background(move)
                        and not re.search(r"时候|了吗|怎么|为什么|去了|已经|的事|[吗呢了]$", move)
                        and not any(sentence + q in text for q in ("？", "?"))):
                    title = move[1:]
            if not title and not binding and recover and ("把" in cleaned or "将" in cleaned or _PRECONDITION.match(cleaned)):
                if (not any(sentence + q in text for q in ("？", "?"))
                        and (new := _event_request(cleaned) or _new_request(cleaned) or _physical_request(cleaned))):
                    actions.append(replace(new, timing_evidence=period[1] if period else new.timing_evidence))
                    period = None
            if title:
                if "把它" in title and CONDITION.match(cleaned):
                    title = _resolve_transfer(previous, title)
                if CONDITION.match(cleaned) and actions and previous == actions[-1].evidence:
                    title = _inspection_report(actions[-1].title, title)
                    counted = _COUNTED.search(actions[-1].title)
                    if counted and re.match(r"(?:要是|如果|若)(?:少了|缺了|不够|数量不对)", title):
                        title = re.sub(r"^(要是|如果|若)", lambda m: m[0] + counted[1], title, count=1)
                if actions and actions[-1].title.endswith("任务恢复") and title in {"提交", "上传", "交"}:
                    restored = actions.pop()
                    title = restored.title.removesuffix("任务恢复") + "并" + title + "成果"
                    if title.startswith("拍照"):
                        title = title.removesuffix("成果") + "照片"
                if title.endswith("再交") and (deferred := re.search(r"不用现在交([^，,。]+)", previous)):
                    title += deferred[1]
                paper = _ACCEPTED_PAPER.search(previous)
                if paper and "那张" in title:
                    title = title.replace("那张", paper[1], 1)
                reserved = _RESERVED_ITEM.search(previous)
                if reserved and title.endswith("领取"):
                    title += reserved[1]
                if "留在前台" in title and "从图书馆前台" in previous:
                    title = title.replace("留在前台", "留在图书馆前台")
                if form_spec:
                    form_name, template = form_spec
                    generic_form = re.search(r"纸质(登记单|申请表|回执单)", title)
                    implicit_form = PAPER_COPY.search(title) or (generic_form and form_name.endswith(generic_form[1]))
                    adjacent = _FORM_SPEC.fullmatch(previous) or _RECEIPT_ACTION.search(previous)
                    if form_name in title or (implicit_form and adjacent):
                        if form_name not in title:
                            title = PAPER_COPY.sub(lambda _: f"纸质{form_name}", title, count=1)
                        title = f"{title}（用{template}）"
                form_spec = None
                request = _REQUEST.match(cleaned) or _PERSONAL.match(cleaned)
                body = cleaned[request.end():] if request else _CONNECTOR.sub("", cleaned)
                date = _DATE_START.match(body)
                inherited = f"{previous_date.strip()} {body}" if previous_date and not date and _CLOCK_START.match(body) else ""
                if period and not date and not inherited and not _CLOCK_START.match(body):
                    inherited = period[1]
                period = None
                if sender:
                    title = attribute_handoff(title, sender)
                evidence = binding.spans[0] if binding else cleaned
                # Splitting at a new addressee can separate the event from
                # its request. Bind only the immediate continuation.
                planned = ""
                if waiting and sentence.startswith(clause.strip(), waiting.end()) and not inherited:
                    planned = waiting[1]
                    waiting = None
                actions.append(ActionClause(title, evidence, previous if _RECEIPT_ACTION.search(previous) else "",
                                            inherited, planned=planned))
                if date:
                    previous_date = "" if _EXPLICIT_ZONE.search(date[0]) else date["date"]
            previous = cleaned
    if len(actions) == 1 and re.fullmatch(r"(?:交到|交给|发给|提交给)[^，,。]{1,16}", actions[0].title):
        current = actions[0]
        if current.evidence.startswith(("最终请", "改为", "现改为")):
            before, sep, _ = text.partition(current.evidence)
            if sep and (obj := _revised_object(before)):
                actions[0] = replace(current, title="把" + obj + current.title)
    if "分别" in text:
        expanded = []
        for item in actions:
            after = text.partition(item.evidence)[2].lstrip("。；; \r\n")
            expanded.extend(_paired_deliveries(item, _BREAK.split(after, maxsplit=1)[0]))
        actions = expanded
    return _separate_deliveries(actions, text)


def _separate_deliveries(actions, text):
    if "纸件" not in text or "电子件" not in text:
        return actions
    routes = re.search(r"纸件(送[^，,。；]+)[，,]电子件(发[^，,。；]+)", text)
    if not routes:
        return actions
    result = []
    for item in actions:
        pair = re.search(r"(?:把|将)([^，。]+纸质[^和]+)和([^，。]+电子[^于]+)于.+前交([^，。]+)$", item.title)
        if not pair:
            result.append(item)
            continue
        for obj, channel in zip(pair.groups()[:2], routes.groups()):
            result.append(replace(item, title=f"{obj.strip()}交{pair[3]}，{channel}"))
    return result


def pending_cutoff(text: str) -> bool:
    return bool(_UNSET.fullmatch(text))


def compact_quote(text: str) -> str:
    text = _NUMBERED.sub("", text.strip())
    if text.endswith(("…", "...")):
        return text
    return "".join(unicodedata.normalize("NFKC", text).split()).rstrip("。.!?;")


def _join_wrapped_cutoffs(text: str) -> str:
    """Join only a date-only request prefix to the next physical line."""
    def join(match: re.Match) -> str:
        prefix = match[1].strip().removeprefix("请")
        if _DATE_START.fullmatch(prefix) or _CLOCK_START.fullmatch(prefix):
            return match[1]
        return match[0]

    return re.sub(r"(?m)^([^\r\n]{1,64}前)[ \t]*\r?\n[ \t]*(?=上传|提交|归还|发送)", join, text)


class NoticeEvidence:
    """Index each source once per request. Citations must stay inside their clause."""

    @cached_property
    def index(self) -> SourceIndex:
        return SourceIndex(self.source)

    def __init__(self, text: str, *, records: Records | None = None):
        self.source = text
        self.references = resolve_references(text, _reader_name(text))
        self.handoffs = revised_handoffs(text)
        self.layout = read_layout(text)
        if "\n" in text:
            text = _join_wrapped_cutoffs(text)
        self.clauses = []
        actions = []
        self.by_quote = {}
        self.triggers = set()
        self.requests: dict[str, Binding] = {}
        self.bound_clauses: set[str] = set()
        # Join a single layout wrap after an incomplete verb, never a second request.
        text = re.sub(r"(?<=请提交)[ \t]*\r?\n[ \t]*(?=[^，。；\n]{1,12}(?:表|单|材料|文件)[。；\n]?(?:$|\n))", "", text)
        reader = _reader_name(text)
        self.participants = _participants(text) if reader else set()
        self.replacements = []
        previous = ""
        sentences, changes = _revisions(text, _sentences(text), records)
        fields = assignment_fields(text)
        for sentence in sentences:
            if fields.get(sentence) or sentence in changes:
                self.bound_clauses.add(compact_quote(sentence))
                binding = fields[sentence].popleft() if fields.get(sentence) else changes[sentence]
                if binding:
                    for span in binding.spans:
                        self.requests[compact_quote(span)] = binding
                    actions.append(compact_quote(binding.spans[0]))
                previous = ""
                continue
            if replacement := _replacement(previous, sentence):
                self.replacements.append(replacement)
                self.clauses.append((compact_quote(sentence), sentence, True))
                actions.append(compact_quote(replacement.evidence))
                previous = sentence
                continue
            context, previous = previous, sentence
            for clause in _request_clauses(sentence):
                compact = compact_quote(clause)
                if not compact:
                    continue
                cleaned = _NUMBERED.sub("", _TITLE_PREFIX.sub("", clause.strip()))
                cleaned = _HEADING.sub("", _addressed_body(cleaned, reader, self.participants))
                request = explicit_request(cleaned, context)
                context = clause
                if request:
                    self.bound_clauses.add(compact_quote(cleaned))
                    for span in request.spans:
                        self.requests[compact_quote(span)] = request
                active = request is not None or _plain_title(cleaned) is not None or _shifted_handoff(cleaned) is not None or bool(
                    re.search(r"(?:得|必须|务必|请).{1,20}(?:桌上|手上|放好|备妥)", cleaned)
                    and not _NEGATED_DIRECTIVE.match(cleaned) and not _is_background(cleaned))
                if active:
                    actions.append(compact)
                    if condition := CONDITION.match(cleaned):
                        self.triggers.add(compact_quote(condition[0]).rstrip(","))
                self.clauses.append((compact, clause, active))
                self.by_quote.setdefault(compact, []).append(self.clauses[-1])
        self.actions = "\n".join(actions)

    def supports(self, quote: str) -> bool:
        compact = compact_quote(quote)
        if self.references:
            return any(compact_quote(r.spans[0]) == compact for r in self.references)
        if self.handoffs:
            return any(compact_quote(row.evidence) == compact for row in self.handoffs)
        if compact in self.by_quote:
            return any(row[2] for row in self.by_quote[compact])
        return bool(compact and compact in self.actions)

    def unrestricted(self, quote: str) -> bool:
        if "不限" not in self.source and "不限制" not in self.source:
            return False
        key = compact_quote(quote)
        clauses = [clause for compact, clause, active in self.by_quote.get(key, self.clauses)
                   if active and key in compact]
        return bool(clauses) and all(re.search(r"(?:时间|时段|期限)(?:不限|不限制)$", c) for c in clauses)

    def speaker_for(self, quote: str) -> str | None:
        if not (_FIRST_PERSON.search(quote) or quote.rstrip("。！?？").endswith("发来")) or self.source.count(quote) != 1:
            return None
        before = self.source.partition(quote)[0]
        prefix = re.split(r"[。；！？\n】]", before)[-1] + quote
        speaker = _speaker(prefix, self.participants)
        if speaker:
            return speaker["name"]
        intro = _INTRO.match(self.source)
        if intro and not re.search(r"[：:]", before[intro.end():]):
            return intro[1]
        return None

    def _direct_request(self, quote: str, title: str) -> bool:
        """Verify unfamiliar verbs from an explicit request without inventing a local task."""
        fragment = quote.strip().rstrip("。；;")
        if len(fragment) < 4 or self.source.count(fragment) != 1:
            return False
        before, _, after = self.source.partition(fragment)
        if re.match(r"\s*[?？]", after):
            return False
        for sentence in _sentences(self.source):
            if fragment not in sentence:
                continue
            if re.search(r"以前|上次|曾经|原定|去年|示例|举例|负责|安排给|已经|取消|作废|撤销|不用|不必|无需|不要|别再|禁止|暂不|不能|能否|是否|不需要|不许|请勿|勿再", sentence):
                return False
            if _is_background(sentence) or _NEGATED_DIRECTIVE.match(sentence):
                return False
            direct = re.search(
                r"(?:^|[，,：:])(?:劳驾|帮我|麻烦你|(?:得|还得|要)?请你?|给我(?:留|寄|带|发|拿)|"
                r"你(?:把|将|等|交到|发到|交给|发给)|(?:要是|如果|若)[^，,]+[，,]就)", sentence)
            allocation = (re.search(r"(?:麻烦|请)你?[^。；]{0,8}(?:寄|发送|交付)[。；]\s*[^。；]*$", before[-80:])
                          and re.match(r"给[^，,。]{1,18}的是", fragment))
            if not (direct or allocation):
                return False
            # Require lexical support beyond a shared politeness marker or date.
            body = re.sub(r"请你?|麻烦你?|帮我|给我|得请|[0-9]+[年月日]?", " ", fragment)
            return any(body[i:i+3] in title and re.fullmatch(r"[\u4e00-\u9fff]{3}", body[i:i+3])
                       for i in range(len(body) - 2))
        return False

    def _instruction(self, clause: str) -> str:
        body = _NUMBERED.sub("", _TITLE_PREFIX.sub("", clause.strip()))
        body = _addressed_body(body, _reader_name(self.source), self.participants)
        return compact_quote(CONDITION.sub("", _HEADING.sub("", body), count=1))

    def infer_quote(self, title: str) -> str | None:
        """An omitted citation is repairable only for one complete active instruction."""
        key = compact_quote(title)
        if (not key or self.layout or self.references or self.handoffs or self.replacements
                or self.bound_clauses or self.triggers or self.participants
                or re.search(r"取消|示例|举例|演示|免交|不用|不必|无需|作废|撤回|转述|已经|[?？]", self.source)):
            return None
        key = key.removeprefix("请")
        hits = [raw for _, raw, active in self.clauses
                if active and key == compact_quote(_action_title(raw) or "").removeprefix("请")]
        return hits[0] if len(hits) == 1 and self.source.count(hits[0]) == 1 else None

    def resolve_action(self, quote: str, title: str) -> str | None:
        """Recover a single complete request next to explicitly cancelled requests."""
        if self.references:
            if compact_quote(quote) not in compact_quote(self.source):
                return None
            matches = [r.spans[0] for r in self.references if r.matches(quote, title)]
            return matches[0] if len(matches) == 1 else None
        if self.handoffs:
            if quote.strip() in self.source:
                matches = [row.evidence for row in self.handoffs if row.matches(quote, title)]
                if len(matches) == 1:
                    return matches[0]
            return None
        if self.layout:
            if self.layout[0].number:
                matches = [row.action for row in self.layout if row.cites_numbered_row(quote, title)]
                return matches[0] if len(matches) == 1 else None
            for row in self.layout:
                if row.subject not in title or row.destination not in title:
                    continue
                if "\n" in row.action:
                    key = compact_quote(row.action)
                    verb = key.split(row.subject, 1)[1].removesuffix(row.destination)
                    cited = compact_quote(quote)
                    if (key.removeprefix("请你").removeprefix("请") == cited.removeprefix("请你").removeprefix("请")
                            and cited in compact_quote(self.source) and verb + row.destination in compact_quote(title)):
                        return row.action
                    continue
                if (quote.strip() in self.source and row.action in quote and
                        sum(other.action in quote for other in self.layout) == 1):
                    return row.action
            return None
        # A tail citation must retain the *same* premise, even when the
        # reader pronoun is implicit. Reject an action-only paraphrase.
        if re.match(r"^(?:你)?才", quote):
            matches = []
            for _, clause, _ in self.clauses:
                if not compact_quote(clause).endswith(compact_quote(quote)):
                    continue
                if same_conditional_request(self.source, clause, title):
                    matches.append(clause)
            return matches[0] if len(matches) == 1 else None
        if request := self.requests.get(compact_quote(quote)):
            if len(self.index.locate(quote)) != 1 or not request.matches(quote, title):
                return None
            return request.spans[0]
        if self.bound_clauses and any(compact_quote(quote) in clause for clause in self.bound_clauses):
            return None
        if self.replacements and quote.strip() in self.source:
            for replacement in self.replacements:
                if replacement.evidence in quote:
                    delivery = _RESUMED_DELIVERY.match(replacement.evidence)
                    if delivery:
                        target = delivery["verb"] + delivery["to"]
                        subject = replacement.title.removeprefix("把").removesuffix(target)
                        if target in title and subject in title:
                            return replacement.evidence
                    return None
        # Longer citations can include the reader name or the handover
        # explanation. Require the actual assigned action in both strings.
        reader = _reader_name(self.source)
        if (reader and not self.supports(quote) and not self.speaker_for(quote)
                and quote.strip().rstrip("。；;") in self.source):
            fragment = quote.strip().rstrip("。；;")
            body = re.sub(rf"^[@＠]?{re.escape(reader)}[\s，,:：]+", "", fragment)
            if re.match(r"^(?:你|请你|麻烦你)(?:来)?(?:接手|接替|接一下)", body):
                pieces = re.split("[，,]", body, maxsplit=1)
                if len(pieces) == 2 and _DATE_START.match(pieces[1]):
                    body = pieces[1]
            if body != fragment and self.supports(body):
                task = _DATE_START.sub("", body, count=1)
                task = re.sub(r"^(?:劳驾|请你?|麻烦你?)", "", task)
                if len(task) >= 4 and compact_quote(title).endswith(compact_quote(task)):
                    return body
                return None
        if self.triggers:
            key = compact_quote(quote).rstrip(",")
            if key and not CONDITION.match(title):
                owners = [clause for compact, clause, active in self.clauses if active and key in compact]
                if owners and all((cond := CONDITION.match(clause)) and _scoped_request(clause[cond.end():])
                                  for clause in owners):
                    return None
            if key and any(key in trigger for trigger in self.triggers):
                # A premise may contain an action verb. Require separate evidence
                # outside the premise before treating it as an instruction.
                if not any(active and key in self._instruction(clause)
                           for _, clause, active in self.clauses):
                    return None
        if "。" in quote and quote.strip() in self.source:
            request, _, detail = quote.strip().rstrip("。").rpartition("。")
            if request and _CHANNEL_CONSTRAINT.fullmatch(detail) and self.supports(request):
                return request
        if re.fullmatch(r"(?:你)?(?:那|这)份(?:最迟|截止|不晚于).{1,32}(?:交|发)[。]?", quote.strip()):
            return None
        if self.supports(quote) or self._direct_request(quote, title):
            return quote
        if "的是" in quote and quote.strip() in self.source:
            parts = _BREAK.split(quote.strip())
            if len(parts) == 2 and _DISPATCH.fullmatch(parts[0]) and (row := _ALLOCATION.fullmatch(parts[1])):
                if row[1] in title and row[2] in title and self._direct_request(parts[1], title):
                    return parts[1]
        restored = re.fullmatch(r"(?:这项|该项|此项|原安排)(?:已)?恢复[，,]\s*(改为[^，,；;。]+)[。]?", quote)
        if restored and quote in self.source and self.supports(restored[1]):
            action = _action_title(restored[1])
            main = re.split(r"[（(]", title, maxsplit=1)[0]
            if action and compact_quote(main).endswith(compact_quote(action)):
                return restored[1]
        parts = [part.strip() for part in _BREAK.split(quote) if part.strip()]
        if len(parts) < 2 or quote.strip() not in self.source:
            return None
        active = None
        cancelled = set()
        for part in parts:
            rows = self.by_quote.get(compact_quote(part))
            if not rows:
                return None
            if key := cancelled_request_key(part):
                cancelled.add(key)
            elif active is None and all(row[2] for row in rows):
                active = part
            else:
                return None
        if not active or action_key(title) in cancelled:
            return None
        extracted = _action_title(active)
        return active if extracted and compact_quote(extracted) == compact_quote(title) else None

    def links_note(self, action: str, timing: str) -> bool:
        """A one-to-one reference in this block can carry a soft schedule."""
        if not action or not timing or "见" not in self.source:
            return False
        positions = self.index.locate(action)
        if len(positions) != 1 or len(self.index.locate(timing)) != 1:
            return False
        tail = self.source[positions[0][1]:]
        link = re.match(r"[\s。；;，,]*见((?:脚注|备注|注)\s*[甲乙丙丁戊A-Za-z0-9一二三四五六七八九十]{1,4})(?=[\s。；;，,]|$)", tail)
        if not link:
            return False
        marker = compact_quote(link[1])
        if self.index.normalized.count(marker) != 2:
            return False
        for line in tail[link.end():].splitlines():
            linked = compact_quote(line)
            if not linked.startswith(marker):
                continue
            note = linked[len(marker):].lstrip(":")
            # Do not borrow an actor's schedule or use only the start of a correction.
            return (note.startswith(compact_quote(timing))
                    and not re.search(r"负责|改为|更正|另行|作废|取消|无需办理|不用交|别人|他们|管理员", note))
        return False

    def time_contexts(self, quote: str, action: str) -> Iterator[str]:
        quote, action = compact_quote(quote), compact_quote(action)
        if not quote:
            return
        if self.references:
            for r in self.references:
                if (r.timing and compact_quote(r.spans[0]) == action and compact_quote(r.timing) in quote
                        and quote in compact_quote(self.source) and not r.shift):
                    yield "截止 " + r.timing
            return
        if self.handoffs:
            for row in self.handoffs:
                if (row.timing and compact_quote(row.evidence) == action
                        and compact_quote(row.timing) in quote and quote in compact_quote(self.source)):
                    yield "截止 " + row.timing
            return
        if self.layout:
            for row in self.layout:
                if compact_quote(row.action) == action and compact_quote(row.timing) in quote and quote in compact_quote(self.source):
                    yield "截止 " + row.timing
            return
        for compact, clause, active in self.by_quote.get(quote, self.clauses):
            if quote not in compact:
                continue
            # A separate date label can qualify a request. Another request cannot.
            if not active and action and action not in compact and re.search(r"负责|统一|审核|审批|到场|不用|无需", clause):
                continue
            if active and action and action not in compact and not re.search(r"统一截止|均须|均需", clause):
                continue
            yield clause


def _is_background(text: str) -> bool:
    return bool(_OUTDATED_START.search(text) or _CLOSED.search(text) or _INFORMATION.search(text) or _OBSERVATION.search(text))


_ERRAND = re.compile(
    r"(?P<when>(?:出门|回家|回来|回去|到家|到校|下课|下班|放学|上学|上班|去[\w]{1,8})"
    r"(?:[\u4e00-\u9fff]{0,6}的时候|的?路上|途中|之后|后|时))"
    r"(?:还是|仍然)?(?:得|要)?(?:再|顺便)?(?P<request>劳驾|麻烦你?|帮我|请你?|把|将)(?P<body>[^，,。；]{2,45})"
    r"(?:[，,][^，,。；]{1,12}(?:不用|无需|不必)[^，,。；]*)?")


def _delivery_title(text: str) -> str | None:
    parts = re.split(r"[，,]\s*", text, maxsplit=1)
    if len(parts) == 2 and (subject := _required_object(parts[0])):
        channel = _DATE_START.sub("", _REQUEST.sub("", parts[1], count=1), count=1)
        if _CHANNEL_ONLY.fullmatch(channel) and not _CLOSED.search(channel):
            return f"把{subject}{channel}"
    return None


_CHANNEL_REPLY = re.compile(
    r"(?P<when>(?:请)?(?:在)?(?:\d{4}年\d{1,2}月\d{1,2}日|今天|明天|后天|(?:本|下)?周[一二三四五六日天])(?:上午|中午|下午|晚上|早上)?"
    r"(?:\d{1,2}[:：]\d{2}|[\d一二两三四五六七八九十]{1,3}点(?:半|\d{1,2}分)?)前)"
    r"(?P<action>在(?P<channel>[\w·]{1,20})(?:回个|回一句|回复|回)[“「](?P<message>[^”」\n]{1,24})[”」])"
    r"(?:[，,](?P<unless>[^，,]{1,12})就(?:不用|无需|不必)[^，,]{1,12})?")
_FRONT_REQUEST = re.compile(r"(?:(?:还有|另外|此外)[，,])?([\w·]{2,24}?)(?:也)?麻烦你([\w·]{2,22})")


_EXEMPT = re.compile(r"^(?:也|都|大家|各位|你们?|我们|任何人|所有人|同学们|再|暂时)*(?:不用|无需|无须|不必|不需要|不要(?!忘)|勿|别(?!忘))")
_STATEMENT = re.compile(r"因为|由于|显示|仍然|还在|尚未|还(?:挂|留|没|开着)|只是|仅供|已经|已满|未更新|没更新")


def exemption_only(text: str) -> bool:
    """A description followed only by exemptions cannot establish an obligation."""
    if not re.search("不|无|别|勿", text):
        return False
    head, *rest = re.split("[，,]", text)
    if not rest or not all(_EXEMPT.match(part.strip()) for part in rest):
        return False
    return bool(_EXEMPT.match(head) or (not _REQUEST.match(head) and _STATEMENT.search(head)))


def _scoped_request(text: str) -> Binding | None:
    """Bind a fronted object and an optional restriction to a single request."""
    if "帮我" not in text and not ("把" in text or "将" in text):
        return None
    body = re.sub(r"^(?:对了|另外|还有|此外)[，,]\s*", "", text)
    main, *tail = re.split("[，,]", body)
    if len(tail) > 1 or (tail and not re.fullmatch(
            r"[\w·]{1,20}(?:不要|别(?!忘)|请勿|不能|不许|禁止|无需|不用)[\w·]{1,16}", tail[0])):
        return None
    if direct := re.fullmatch(r"(请你?|麻烦你?|你|帮我|别忘了|不要忘记)?((?:把|将)[\w·-]{1,24}?[拿带送搬移放取领收寄][回到进出][\w·-]{1,18})", main):
        marker, action = direct.groups()
        if re.search(r"不|别|已|没|取消|负责|示例|[吗么了]$|说|转告", action):
            return None
        note = "，" + tail[0] if tail else ""
        core = re.sub(r"(?:就好|就行|即可)$", "", action)
        title = ("帮我" if marker == "帮我" else "") + core + note
        spans = tuple(dict.fromkeys((body, main, action, core, text)))
        pattern = (r"(?:帮我)?" if marker == "帮我" else "") + re.escape(compact_quote(core))
        if core != action:
            pattern += rf"(?:{action[len(core):]})?"
        if note:
            pattern += rf"(?:{re.escape(compact_quote(note))})?"
        return Binding(title, spans, pattern)
    if re.search(r"以前|上次|曾经|原定|昨天|示例|说|转告|问|如果|假如|要是|安排|负责|已经|已[经由]|取消|作废|撤回|不|别|勿|无需|[吗么了]$", main):
        return None
    match = re.fullmatch(r"([\w·-]{2,30}?)(?:也|再|就)?帮我([\w·]{2,28})", main)
    if not match:
        return None
    obj, predicate = match.groups()
    if (re.fullmatch(_PERSON, obj) or obj.startswith(("他", "她", "我", "你", "请", "麻烦", "由"))
            or not re.search(r"到|回|给|进|出|来|去|好|妥|完|一下", predicate)):
        return None
    note = "，" + tail[0] if tail else ""
    title = f"把{obj}帮我{predicate}{note}"
    obj_key, verb_key = map(re.escape, (compact_quote(obj), compact_quote(predicate)))
    pattern = rf"(?:帮我)?(?:把|将)?{obj_key}(?:也)?(?:帮我)?{verb_key}"
    if note:
        pattern += rf"(?:{re.escape(compact_quote(note))})?"
    return Binding(title, tuple(dict.fromkeys((body, main, text))), pattern)


def explicit_request(text: str, previous: str = "") -> Binding | None:
    """Resolve a whole instruction before classifying individual verbs."""
    if text.startswith("等") and (wait := re.fullmatch(
            r"(等[\w·]{2,32})再(?:请你|麻烦你)([\w·]{3,32})(?:[，,]([\w·]{1,16}(?:别(?!忘)|不要|请勿)[\w·]{1,12}))?", text)):
        trigger, action, restriction = wait.groups()
        if not re.search(r"不|别|取消|作废|已经|曾经|转述|说过|负责|无需|[吗么]$", trigger + action):
            title = trigger + "，再" + action
            pattern = re.escape(trigger) + r"(?:以?后)?,?(?:再)?(?:请你|麻烦你)?" + re.escape(action)
            if restriction:
                title += "，" + restriction
                pattern += rf"(?:,{restriction}|\({restriction}\))?"
            return Binding(title, (text, re.split("[，,]", text)[0]), pattern)
    if "各" in text and (repeat := re.fullmatch(
            r"((?:请你?|你|麻烦你)在\s*((?:[01]?\d|2[0-3]):[0-5]\d)\s*(?:和|、|及)\s*"
            r"((?:[01]?\d|2[0-3]):[0-5]\d)\s*各([\w·]{1,8}一次[\w·]{1,16}))"
            r"(?:[，,][\w·]{1,6}(?:管|负责)[\w·]{1,16})?", text)):
        core, one, two, action = repeat.groups()
        if not re.search(r"不|别|取消|作废|已经|负责|无需|[吗么]$", action):
            context = re.fullmatch(r"(今天|明天|后天|(?:本|下)?周[一二三四五六日天])的(《[^》]+》)是([\w·]{2,16})", previous)
            day = prefix = ""
            if context and not re.search("不|取消|改期|作废|延期|示例|转述", previous):
                day, subject, event = context.groups()
                prefix = rf"(?:(?:{day}的?)?{re.escape(compact_quote(subject))}(?:是?{event})?,)?"
            times = rf"(?:在?(?P<clock>{one}|{two})|(?:在?{one}(?:和|、|及){two})?各?)"
            pattern = rf"{prefix}(?:你)?{times}{action}"
            addressed = core[core.index("在"):]
            return Binding(action, (core, addressed, text), pattern, sittings=(day + one, day + two))
    if prepared := prepared_request(previous, text):
        return prepared
    if topic := topic_request(text):
        return topic
    if scoped := _scoped_request(text):
        return scoped
    # Contrastive exemption. The positive clause identifies what still has to be delivered.
    if "照" in text and (contrast := re.fullmatch(
            r"([\w·-]{1,16})(?:不用|无需|不必|无须)(?:再)?(?:提交|上传|交|寄|发)了?[，,]\s*"
            r"(([\w·-]{1,16})照(?:常|旧)?(提交|上传|交|寄|发))", text)):
        exempt, active, obj, verb = contrast.groups()
        if exempt != obj and not re.search(r"如果|要是|示例|说|问|负责|由|我|他|她|不|无需|取消|已", exempt + obj):
            action = "提交" if verb == "交" else verb
            return Binding(action + obj, (active, text), rf"(?:{action}{obj}|{obj}(?:照(?:常|旧)?)?{verb})")
    # The other item's future use is descriptive. Bind only the current
    # measured transfer and require the same recipient, verb and quantity.
    if (when := _DATE_START.match(text)) and not re.search(r"不|别|勿|无须|已经|取消|负责|示例|转述", text):
        parts = re.split("[，,]", text[when.end():])
        if (len(parts) == 2 and re.fullmatch(r"给[\w·]{1,10}(?:倒|盛|取|带|留|送|分)[\w·]{0,16}[一二两三四五六七八九十\d]+[小大]?[\w·]{2,10}", parts[0])
                and re.fullmatch(r"[\w·]{1,16}(?:今天|明天|后天|[今明][早晚]|(?:本|下)?周[一二三四五六日天])(?:再)?用", parts[1])):
            head = text[:when.end()] + parts[0]
            return Binding(parts[0], (head, parts[0], text), rf"(?:{re.escape(when[0])})?{re.escape(parts[0])}")
    if "麻烦你" in text and (match := _FRONT_REQUEST.fullmatch(text)):
        obj, predicate = match.groups()
        if (re.search(r"取消|作废|已经|之前|刚才|能否|是|说|问|通知|转告|如果|假如|建议|不|别|让|示例|负责|曾经|应该", text)
                or re.search(r"[吗么了]$", predicate) or re.search(r"^(?:我|他|她|你|请)", obj)):
            return None
        # A bare person before 麻烦你 can be the addressee, not an object.
        if re.fullmatch(_PERSON, obj) or re.fullmatch(r"(?:爸|妈|哥|姐|弟|妹){1,2}", obj) or predicate.startswith(("把", "将", "给我")):
            return None
        if not re.search(r"一下|再|干净|起来|完|好|妥", predicate):
            return None
        simple = re.escape(predicate).replace("一下", "(?:一下)?")
        form = rf"(?:(?:把|将)?{obj}{simple}|{simple}{obj})"
        return Binding(f"把{obj}{predicate}", (text,), form)
    condition = CONDITION.match(text)
    if not condition or not condition[0].startswith(("你要是", "你如果", "如果你", "若你", "若参加", "如果参加")):
        return None
    detail = text[condition.end():]
    if not (reply := _CHANNEL_REPLY.fullmatch(detail)):
        return None
    return response_binding(text, condition, reply, previous)


def _action_title(text: str, previous: str = "") -> str | None:
    if request := explicit_request(text, previous):
        return request.title
    return _plain_title(text)


def _plain_title(text: str) -> str | None:
    if _FIELD_CHANGE_HEADING.fullmatch(text) and not _REQUEST.match(text):
        return None
    if step := _AFTER_STEP.match(text):
        body = text[step.end():]
        if body.endswith(("吗", "么", "呢")) or _NEGATED_DIRECTIVE.match(body):
            return None
        clauses = re.split("[，,]", body, maxsplit=1)
        limit = ""
        if len(clauses) == 2 and _NEGATED_DIRECTIVE.match(clauses[1].strip()):
            body, limit = clauses
        title = _action_title(body)
        if not title and (physical := _new_request(body) or _physical_request(body)):
            title = physical.title
        if title:
            return step[0] + title + ("，" + limit if limit else "")
        return None
    if re.fullmatch(r"请(?:尽快|及时)?给[\w·]{1,10}回执", text) and not _NEGATED_DIRECTIVE.match(text):
        return text.removeprefix("请")
    if is_prepared(text) or exemption_only(text):
        return None
    if re.fullmatch(r"[^，,。]{2,36}的[\w·]{1,10}(?:由)?我(?:来|负责|自己|会)?[\w·]{1,10}", text) and not (
            _REQUEST.match(text) or re.search(r"给我|帮我|还我|交我|发我|寄我|替我|请|麻烦", text)):
        return None
    # A form name can start with an action verb (报名单、登记表).
    if re.fullmatch(r"(?:报名|登记|申请|提交|缴费)(?:表|单|清单)(?:有|分为)[\w·-]{1,16}[版型][和与、][\w·-]{1,16}[版型]", text):
        return None
    # These fragments can qualify a linked request, never stand alone as cards.
    if re.match(r"^(?:(?:请你?|麻烦你?|你)?把(?:前者|后者)(?:发给|寄给|送到|交给)|(?:你)?(?:那|这)份(?:截止|最迟|不晚于)[^，,]{1,32}(?:交|发)$|交的地方.{0,36}不变$)", text):
        return None
    if "交" in text:
        if delivery := _delivery_title(text):
            return delivery
        if subject := _required_object(text):
            return f"提交{subject}"
    if text.startswith("劳驾"):
        text = text[2:].removeprefix("你")
    if re.fullmatch(r"给[^，。；]{1,20}的[^，。；]{0,10}(?:提醒|通知|说明)", text):
        return None
    if re.match(rf"^(?:他|她|他们|她们|我(?:同事|同学|朋友|室友)|{_PERSON})(?:到|回|下|去)[^，,]{{1,12}}后再", text):
        return None
    if errand := _ERRAND.fullmatch(text):
        body = errand["body"]
        if re.search(r"不用|取消|已经|不必|不要|作废|还没|无需|负责|是否|了$|[吗么]$", body):
            return None
        if ACTION.search(body) or re.match(r"带(?!来|动|着)", body):
            request = errand["request"] if errand["request"] in ("帮我", "把", "将") else ""
            return errand["when"] + request + body
    if re.match(r"^(?:我)?(?:发给?你|给你发)(?:看|瞧|参考)", text):
        return None
    if not re.search(r"不|别|勿|无须|已经|取消|作废|免交|以前|原来|上次|负责|示例", text.split("，", 1)[0]):
        if move := re.fullmatch(r"(?:帮我[^，,。]{1,10}[，,]|请|麻烦你?)?((?:去|从)[^，,。]{1,18}(?:把|将)[^，,。]{1,24}(?:搬|移|运|送)到[^，,。]{1,22})", text):
            return move[1]
        if delivery := re.fullmatch(r"(?:要|需要|请)(上传到|提交到|发给|交给)([^，,。]{1,20})的是([^，,。]{1,25})(?:[，,][^。]*?(?:不用|不需|别|免交)[^。]*)?", text):
            return f"把{delivery[3]}{delivery[1]}{delivery[2]}"
        main, _, trailing = text.replace(",", "，").partition("，")
        if (not trailing or _is_trailing_cutoff(trailing)) and (
                resumed := re.fullmatch(r"([^，,。]{1,20})还是(?:需要|要|得)(交给|发给|送到|提交到)([^，,。]{1,18})", main)):
            return f"把{resumed[1]}{resumed[2]}{resumed[3]}"
        if polite := re.fullmatch(r"(?:你)?(?:可以|能否|能)(把[^，,。]{1,20}(?:发给|送给|交给|寄给)我)(?:吗|么|嘛)", text):
            return polite[1]
    if _WITHDRAWN_VERSION.search(text):
        return None
    if re.match(r"^给我(?:留|预留|寄|拿|带)(?!着|了|过|言)[^，,。]{2,30}", text) and not re.search(r"取消|作废|不用|无需|不必|已经", text):
        return text
    if re.fullmatch(r"[^，,。；：:]{1,18}(?:先|单独|另外)?发(?:给我|我一份)(?:看一下|哦|吧)?", text):
        if not _is_background(text) and not re.search(r"不|别|没|无需|勿|已|负责|取消|作废", text):
            return text
    restricted = _RESTRICTED_REQUEST.fullmatch(text)
    if restricted and not _is_background(restricted["task"]) and not re.search(r"取消|作废|不再", text):
        return text
    object_first = re.fullmatch(
        r"([^，,。；：:]{1,24})请(?:有空时|方便时)?((?:传到|上传|提交|发给|寄到|归还)[^，,。；]*)"
        r"(?:[，,][^，,。]{1,18}由[^，,。]+(?:[，,](?:不用|无需|不必)[^，,。]+)?)?", text)
    if object_first and not _is_background(text) and not _NEGATED_DIRECTIVE.match(text):
        return text.split("，", 1)[0].split(",", 1)[0]
    if re.match(r"^[^，,。；]{1,24}请(?:暂时|先)?(?:不要|不必|不用|无需|别(?!忘)|勿)", text):
        return None
    if re.fullmatch(r"(?:集合|开会|报到|领取|提交)(?:地点|时间|方式)(?:待定|另行通知)", text):
        return None
    if re.match(r"^.{1,22}(?:会|应该)在.{1,20}(?:桌上|手上|那里)吧?$", text):
        return None
    if re.match(r"^(?!你|请)[^，,。]{1,10}负责", text):
        return None
    if (text.endswith(("取消", "作废")) and not re.search(r"通知.{1,12}取消$", text)) or re.match(r"^(?:往年|上届|去年|示例|你不需要|你不用|你无需)", text):
        return None
    if re.search(r"^(?:你|请)?(?:不要|别)忘(?:了|记)(?:不要|别|不必)", text):
        return None
    condition = CONDITION.match(text)
    if condition:
        directive = text[condition.end():]
        directive = re.sub(r"^(?:你就|就|再)(?=把|将|给|请|再|拍|发|通知|不用|不要|不必)", "", directive)
        if re.match(r"^(?:不用|不必|不要|别|无需|不需要)", directive):
            return None
        directive = re.split(r"[，,][^，,。]{1,15}就(?:别|不用|无需|不必)", directive, maxsplit=1)[0]
        body = _action_title(directive)
        return condition[0] + body if body else None
    fields = [value.strip().casefold() for value in text.split("|")]
    if fields[0] in _HEADERS or (len(fields) > 1 and all(_TABLE_HEADER.fullmatch(value) for value in fields if value)):
        return None
    first_clause = re.split(r"[，,]", text, maxsplit=1)[0]
    verifying = bool(re.search(r"请[^，,]*(?:核对|检查|确认)(?:一下)?是否", first_clause))
    if _NEGATED_DIRECTIVE.search(text) or (_is_background(first_clause) and not verifying):
        return None
    joint_plan = _JOINT_PLAN.match(first_clause)
    if joint_plan and not _CLOSED.search(text):
        planned = first_clause[joint_plan.end():].strip()
        date = _DATE_START.match(planned)
        destination = _VISIT_DESTINATION.fullmatch(planned[date.end():].strip()) if date else None
        if destination:
            return f"去{destination[1]}"
    # End a request before an explanation rather than turning the explanation into another task.
    action_text = re.split(r"[，,](?:免得|省得|因为|好让|届时会|具体几点|时间另行通知|管理员还没说几点)", text, maxsplit=1)[0]
    request = _REQUEST.match(action_text) or _PERSONAL.match(action_text)
    body = action_text[request.end():] if request else _CONNECTOR.sub("", action_text)
    timed_body = _CLOCK_START.sub("", _DATE_START.sub("", body, count=1), count=1)
    if timed_body != body:
        timed_body = re.sub(r"^(?:上课|开课|上班|开会|出发)前(?=请|麻烦|你|把|将)", "", timed_body)
        timed_body = re.sub(r"^(?:早上|上午|中午|下午|傍晚|晚上)(?:之前|以前|前(?!台|往))?(?=请|麻烦|你|把|将|整理|提交|上传|补发)", "", timed_body)
        if re.search(r"(?:点|时|:\d\d)\s*左右", body):
            timed_body = timed_body.removeprefix("左右")
        timed_body = re.sub(r"^(?:都)?(?:得|需要|要|必须)\s*", "", timed_body)
        if (re.fullmatch(r"[\w·-]{3,32}[，,]只(?:用|能用|允许用)[\w·-]{2,32}", timed_body)
                and not re.search(r"不|取消|别|已|他|她|负责|曾|我来|我会|自己|示例", timed_body)):
            return timed_body
    if re.match(r"^(?:你|请)?(?:先|暂时)?(?:不必|不用|无需|不要|别)(?!忘)", action_text):
        return None
    if timed_body in {"交", "提交", "上交"} and not request and re.search(r"(?:要|得|需)(?:提交|上交|交)$", body):
        return None
    if timed_body == "开会" and timed_body != body and not request:
        return None
    if re.match(r"^给[^，,。]{1,20}盖上", timed_body):
        return timed_body
    if request and re.fullmatch(r"(?:只|仅)?带(?!来|给|动|有|着|走|头)[^，,。]{1,30}", timed_body):
        return timed_body
    if _NEGATED_DIRECTIVE.match(timed_body) or not ACTION.search(timed_body):
        # The patient and a resultative complement make an addressed 把 construction
        # actionable even when the main verb is outside the keyword recognizer.
        if (request and request[0].strip() in ("你", "请", "请你", "劳驾", "麻烦你", "帮我") and
                re.fullmatch(r"(?:把|将)[\w· -]{2,36}[\u4e00-\u9fff](?:(?:到|在|进|入)[\w· -]{1,28}"
                             r"|(?:出来|起来|回去|进去|上去|下来|好|牢|紧|齐|完|清楚)(?:就好)?)", timed_body)
                and not re.search(r"不|别|勿|无需|取消|已经|负责|示例|是否|[吗么了]$", timed_body)):
            return timed_body.removesuffix("就好")
        return None
    if re.match(r"^(?:无论|未交|等.{1,24}再|.{1,18}后再|恢复后|实际(?:本次|报名)|只缴|最迟|下单前|还.{1,12}原定|给.{1,12}[交发]|.{1,12}(?:组须|必须在|等整理完|请于)|纸质.+(?:交|送)|回执.+发给)", timed_body):
        return action_text
    if re.match(r"^(?:今晚|明晚|中午前|补发|开课前|之后发|实际仅需|学生请|现在改成|场请|带着|带取|还.{1,12}(?:原定|，截止)|给.{1,10}发|.{1,12}确认后再)", timed_body):
        return action_text
    if not (request or _REQUEST.match(timed_body) or ACTION.match(timed_body) or _OBJECT_FIRST.match(timed_body)
            or timed_body.startswith(("把", "将", "在", "到", "去", "先", "按", "现场", "自备", "携"))):
        return None
    if timed_body != body or body != action_text and not request:
        return timed_body.strip()
    if request and action_text.startswith(("请你把", "你", "我", "我们", "另外", "此外", "然后", "接着")):
        return body.strip()
    return action_text
