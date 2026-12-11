"""Find actionable clauses while retaining the nearby wording that supplies their constraints."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass, replace


ACTION = re.compile(
    r"提交|上传|上交|改交|交(?:回|齐|付|表|稿|报告|作业|材料|名单|附件|文档|一份|毕业论文|论文)|"
    r"发送|发(?:到|给|送)|私发|补(?:全|齐|填|交|上)|回复|回群|答复|填(?:写|报|好)|更新|同步|录制|"
    r"核对|确认|阅读|查看|联系|登记|报名|缴费|付款|支付|取(?:件|回|走)|签收|归还|返还|"
    r"签(?:字|名|到)|打印|带(?:上|好|齐|到)|携带|准备|备份|整理|保存|下载|扫码|授权|"
    r"买(?!卖|家|主)|购买|预订|订(?:票|房|(?:室内|室外)?场地)|投票|到场|出席|参加|集合|乘(?:坐|生)?车|"
    r"看(?:诊|病)|复诊|体检|取(?:体检报告|报告|快递|药|票)|接(?:人|孩子|家人|儿子|女儿)|送(?:回|到|交)|办理|预约|检查|安装|更换|"
    r"放(?:到|在|回)|留在|递交|转交|领(?:取|布展物料|物料|资料|物资)|归档|寄(?:出|回)|转账|开会|参会|"
    r"通知(?:各组|各部门|大家|各位|同学|相关人员|办公室|家人|负责人|对方|物业)|"
    r"\b(?:submit|upload|send|reply|return|bring|pay|register|pick up|attach|sign|complete|attend|book|print|deliver)\b",
    re.I,
)
_REMAINING = r"(?:尚)?未(?:提交|交|报名|缴费|登记|填写|上传)(?:者|的(?:同学|人员|成员|同事))"
_BREAK = re.compile(rf"[\r\n。；;！？!?]+|\.(?=\s+[A-Z])|[，,]\s*(?={_REMAINING}(?:[，,]|请|务必|记得))")
_CHANGE = r"截止(?:时间|日期)?(?:延至|改为|调整到|提前至|更正为)"
_UNSET = re.compile(r"截止(?:时间|日期)?(?:待定|另行通知|暂未确定)")
_NEW_REQUEST = re.compile(
    r"[，,]\s*(?=(?:另外|此外|接着|然后|另请|还请|再请|也请|请|麻烦|记得|"
    r"(?:因此|所以)我们(?:应该|需要)|现改为|改为|改成|最新要求|只需|改交|同时(?=\s*(?:在|于)?\s*\d{4})|"
    rf"{_CHANGE}|{_UNSET.pattern}|"
    r"签好(?:字)?的|盖好章的|(?:在|于)?(?:本|这|下)?(?:周|星期)[一二三四五六日天](?=\s*(?:去|到))|"
    r"(?:今天|明天|后天)\s*\d{1,2}[:：]\d{2}\s*前(?:交|缴|提交|上传|回复)|"
    r"你(?:有空时|方便时|记得|务必|把|将|先)|大家(?:请|务必|需要)))"
)
_REQUEST = re.compile(
    r"^(?:(?:另外|此外|然后|接着|因此|所以|现改为|改为|改成|最新要求)[，,：:\s]*)?"
    r"(?:各(?:组|部门|班)请|(?:老师|通知|组长)(?:说|要求)|另请|还请|再请|也请|请(?:你|大家|各位)?|麻烦(?:你|大家|各位)?|记得|务必|别忘了|不要忘记|只需|(?:需|须)(?=于|在)|"
    r"我们(?:应该|需要|得)|大家(?:请|务必|需要)|我(?:要|得|需要)|你(?:有空时|方便时|记得|务必|需要|要|得)?|please\s+)\s*", re.I
)
_CONNECTOR = re.compile(r"^(?:另外|此外|然后|接着|同时|现改为|改为|改成|最新要求)[，,：:\s]*")
_PERSONAL = re.compile(r"^我(?=今天|明天|后天|下班后|下课后|(?:本|这|下)?(?:周|星期))")
CONDITION = re.compile(rf"^(?:(?:如果|若|如遇)[^，,]+[，,]|{_REMAINING}(?:[，,]|(?=请|务必|记得)))\s*")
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
_TABLE_HEADER = re.compile(r"^(?:截止(?:日期|时间)?|提交截止|提交格式|演示时间|格式|地点|负责人|日期|deadline|due date)\s*$", re.I)
_NUMBERED = re.compile(r"^(?:[-•●▪]\s*|(?:\(?\d+\)?[、.)]|[一二三四五六七八九十]+、)\s*)")
_TITLE_PREFIX = re.compile(r"^【[^】\n]{1,30}】\s*")
_INACTIVE_LABEL = re.compile(r"^【(?:示例|样例|仅供参考|旧通知|中止)】")
_CANCEL_LABEL = re.compile(r"^【已?(?:取消|作废)】\s*")
_DATE_START = re.compile(
    r"^(?:在|于|截至?|截止(?:时间)?(?:为|到|是)?[:：]?\s*)?\s*"
    r"(?P<date>今天|明天|后天|下班后|下课后|(?:本|这|下)?(?:[周凋]|星期)[一二三四五六日天]|(?:\d{4}\s*[-/年]\s*)?\d{1,2}\s*(?:[-/]|月)\s*\d{1,2}\s*[日号]?)"
    r"(?:\s*[（(](?:周|星期)[一二三四五六日天][）)])?"
    r"(?:\s*(?:凌晨|早上|上午|中午|下午|傍晚|晚上|晚间)?\s*(?:\d{1,2}[:：]\d{2}(?::\d{2})?(?:\s*(?:Z|UTC|GMT|[+-]\d{2}:?\d{2}))?|[一二两三四五六七八九十\d]{1,3}[点时](?:半|[一三]刻|\d{1,2}分)?))?"
    r"\s*(?:之前|以前|前(?![台往]))?\s*[，,:：]?\s*",
    re.I,
)
_STANDALONE_TIME = re.compile(r"^(?:截止(?:时间|日期)?|截至|最迟|不晚于|deadline|due(?: on)?)\s*[:：]?\s*(?=\d|本周|下周|这周|今天|明天|后天)", re.I)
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
    r"|^(.+?)(?:已(?:经)?|现已)(?:取消|作废)$"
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


def _request_clauses(sentence: str) -> Iterator[str]:
    sentence = _NUMBERED.sub("", sentence.strip())
    if _INACTIVE_LABEL.match(sentence):
        return
    if _CANCEL_LABEL.match(sentence):
        yield _CANCEL_LABEL.sub("取消", sentence)
        return
    if CONDITION.match(sentence):
        yield sentence
        return
    for part in _NEW_REQUEST.split(sentence):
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
            if not separator["additional"] and _DELIVERY.search(previous_clause) and _DELIVERY_CHANNEL.match(action):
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
    text = re.sub(r"买好|购买", "买", text)
    text = re.sub(r"乘(?:坐|生)?(?:火)?车", "乘车", text)
    return "".join(char for char in text.casefold() if char.isalnum())


def cancellation_identity(text: str) -> str:
    head = _CANCELLATION_CUTOFF.split(text, maxsplit=1)[0]
    return action_key(_action_title(head) or head)


def _cancellation_target(clause: str) -> str | None:
    match = _CANCELLED_ACTION.fullmatch(_CANCEL_LABEL.sub("取消", clause.strip()))
    if not match:
        return None
    target = (match[1] or match[2]).strip(" ，,")
    return target if _action_title(target) else None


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
    return bool(revised_cutoff(line) or (label and _DATE_START.fullmatch(line[label.end():])))


def find_actions(text: str) -> list[ActionClause]:
    # OCR can split the date and verb across physical lines in a single request.
    text = re.sub(r"(之前|以前|点前|号前|日前)\s*\n\s*(?=买好|提交|上传|交回|把)", r"\1", text)
    actions: list[ActionClause] = []
    previous = ""
    form_spec = None
    for sentence in _BREAK.split(text):
        previous_date = ""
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
            if amendment and actions and previous == actions[-1].evidence:
                last = actions[-1]
                actions[-1] = replace(last, evidence=f"{last.evidence}，{cleaned}",
                                      timing_evidence=amendment if _UNSET.fullmatch(amendment) else f"截止 {amendment}")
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
            if actions and previous == actions[-1].evidence and (_STANDALONE_TIME.match(cleaned) or _SCHEDULE_LABEL.match(cleaned)):
                last = actions[-1]
                actions[-1] = replace(last, evidence=f"{last.evidence}，{cleaned}")
                previous = actions[-1].evidence
                continue
            if actions and previous == actions[-1].evidence and (
                    TEMPLATE_REFERENCE.fullmatch(cleaned) or (_DETAIL.match(cleaned) and not _is_background(cleaned))):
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
            title = _action_title(cleaned)
            if title:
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
                actions.append(ActionClause(title, cleaned, previous if _RECEIPT_ACTION.search(previous) else "", inherited))
                if date:
                    previous_date = "" if _EXPLICIT_ZONE.search(date[0]) else date["date"]
            previous = cleaned
    return actions


def pending_cutoff(text: str) -> bool:
    return bool(_UNSET.fullmatch(text))


class NoticeEvidence:
    """Index each source once per request. Citations must stay inside their clause."""

    def __init__(self, text: str):
        self.clauses = []
        actions = []
        for sentence in _BREAK.split(text):
            for clause in _request_clauses(sentence):
                compact = "".join(clause.split())
                if not compact:
                    continue
                cleaned = _NUMBERED.sub("", _TITLE_PREFIX.sub("", clause.strip()))
                active = _action_title(cleaned) is not None
                if active:
                    actions.append(compact)
                self.clauses.append((compact, clause, active))
        self.actions = "\n".join(actions)

    def supports(self, quote: str) -> bool:
        compact = "".join(quote.split())
        return bool(compact and compact in self.actions)

    def time_contexts(self, quote: str, action: str) -> Iterator[str]:
        for compact, clause, active in self.clauses:
            if quote not in compact:
                continue
            # A separate date label can qualify a request. Another request cannot.
            if active and action and action not in compact and not re.search(r"统一截止|均须|均需", clause):
                continue
            yield clause


def _is_background(text: str) -> bool:
    return bool(_OUTDATED_START.search(text) or _CLOSED.search(text) or _INFORMATION.search(text) or _OBSERVATION.search(text))


def _action_title(text: str) -> str | None:
    condition = CONDITION.match(text)
    if condition:
        body = _action_title(text[condition.end():])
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
        timed_body = re.sub(r"^(?:得|需要|要|必须)\s*", "", timed_body)
    if _NEGATED_DIRECTIVE.match(timed_body) or not ACTION.search(timed_body):
        return None
    if not (request or _REQUEST.match(timed_body) or ACTION.match(timed_body) or _OBJECT_FIRST.match(timed_body)
            or timed_body.startswith(("把", "将", "在", "到", "去", "先", "按", "现场", "自备", "携"))):
        return None
    if timed_body != body or body != action_text and not request:
        return timed_body.strip()
    if request and action_text.startswith(("你", "我", "我们", "另外", "此外", "然后", "接着")):
        return body.strip()
    return action_text
