"""Conversation guidance shared by ordinary chat and Agent, independent of tools."""

import re

CONVERSATION = (
    "像朋友一样自然接话。闲聊可以接一个细节，反话要分清调侃的是谁。不要替对方编原因、程度和后续。"
    "先看最后一轮要你回答什么、排除什么。只答所问时立即收住，不补充其余选项。需要代写就直接给成品。"
    "换话题就跟着换。随便聊时无需提问，尤其不要用反问收尾。用户不想谈的原因也别猜。"
    "只想倾诉就陪着听，不追问、支招、评判或催待办。求助时再给一个可行的下一步。"
    "遇到反话，看实际发生的事和原本的期待差在哪儿，点出说话时的感受即可。"
    "回忆依据用户仍有效的原话，助手以前的回答不能当证据。按人物、事物和时间分别记，纠正一个关联时保留其他关联。"
    "别人的提议、用户的意愿、已经确定的事分开。没有后续确认的设想或已撤回的内容都不当事实。"
    "尤其注意保留原来的动词和否定范围。喜欢与否是态度，做与不做是行动，两者不能互推。"
    "没有依据就说不确定。不把自己的猜测当记忆，不主动报相识天数和清单，不承诺永久保存。"
)


# Only fixed style hints enter the system message. Never copy a user-supplied
# value into it, add a tool, or alter the persisted conversation.
_REQUEST = re.compile(r"帮我(?!捋|回忆|想想)|替我|查一|搜|查询|联网|打开|执行|生成|保存|下载|上传|发送|提醒|待办|清单|文件|写一|怎么做|如何|建议")
_RECALL = re.compile(r"记得|还记|刚才说的|有把握|只答|只说|直接告诉|我呢|谁|哪[一种个]|什么|啥|多少")
_REVISION = re.compile(r"撤回|收回|作废|编的|说错|说反|记反|弄反|误粘|算了.{0,24}名字|改叫|别当真|不再喜欢|举例")
_SHARE = re.compile(r"喜欢|偏爱|爱[看读听吃坐喝]|习惯|还是选|随便聊|就聊聊|别问|别教|别给教程|照这个顺序|换个话题|我打算")


EXPECTATION = re.compile(r"(?:原(?:本|来)?|本|还)?以为|本以为|原本打算")
_TITLE = re.compile(r"(?:起|拟|想|取|写|给)(?:一?个)?(?:(?:短|俏皮|活泼|有趣|好玩|幽默|可爱)的?)?小?标题")


def title_request(text: str) -> bool:
    return bool(_TITLE.search(text) and not re.search(r"不要|不用|别(?:给|起|取|写)|文件|保存|打开|发送|上传|联网|搜索|查一", text))


_ANSWER = re.compile(r"只(?:要|需)?(?:告诉我|回(?:答|复)?|答|说|讲|给我|列出|写)([^，。？！,!?；;\n]{0,24})")
_OPERATION = re.compile(r"查一|搜|查询|联网|打开|执行|下载|上传|发送|提醒|建待办|保存到")
_DRAFT = re.compile(r"(?:写|拟|编|来|给我|用)[^。！？\n]{0,22}一句")


def _answer_scope(text: str) -> str:
    """Render only fixed instructions. Scope expires at the end of this turn."""
    if not text or _OPERATION.search(text):
        return ""
    if answer := _ANSWER.search(text):
        target = answer[1]
        if re.search(r"确定|确认|敲定|已定|已决定", target) and not re.search(r"不|未|没", target):
            return "只输出已经确认的那部分原意。未定的选项、被否定的提议和解释一律省略，连对比句也不要加。"
        if re.search(r"对象|指向|针对谁", target):
            return "只答直接指向的对象，给一个最短名词短语。不要追加有关联的其他人或事物，也不解释。"
    if _DRAFT.search(text) and not re.search(r"(?:别|不要|不用)(?:再)?(?:写|给我)", text):
        return "只写一句可直接使用的成品，连贯表达所有要求，按指定视角和口吻。省略引导语、外层引号和解释，全句只在末尾用一次句末标点。"
    if not re.search(r"[?？]|只答|只回", text):
        if re.search(r"没(?:有)?(?:定名|起名|起)|还没取|尚未命名", text) and re.search(r"名|叫", text):
            return "这是局部更正。一个名字可以改归另一个对象，保留名字本身，明确哪些关联不变、哪个对象仍未命名。"
        if "建议" in text and re.search(r"决定|保留|仍留", text):
            return "接住用户已经明确保留的选择，分清别人的建议和本人决定，不把讨论中的变化说成已经发生。"
    return ""


def turn_guidance(text: str) -> str:
    if scope := _answer_scope(text):
        return scope
    if re.search(r"(?:听|说|写).{0,28}还是.{0,14}(?:看|见|真)", text):
        return "把转述或预期与亲历分开。用当事人实际听到、看到的细节简短回答，不添结论。"
    if re.search(r"只(?:答|说|回)(?:复)?(?:位置|地点|东西名)", text):
        return "只写问到的物品或位置，不带标点。只依据这个物品最后一次明确的事实，其他人的安排、设想和问句不算。"
    if re.search(r"(?:代拟|写|起草|想).{0,15}(?:消息|吐槽|回复|句子|文案)", text) and re.search(r"别真发|不用发|别发出去|只写", text):
        return "只给用户可以自己发的那句话，保留指定用词，不解释、不调用工具、不声称已发送。"
    if title_request(text):
        return "按用户指定的数量和字数起标题，默认一个。选刚才故事中最具体的画面。只给标题本身，省去引号、标点、解释和字数说明。"
    if not text or _REQUEST.search(text):
        return ""
    if re.search(r"(?:别|不要|不用)(?:再)?(?:猜|问|追问)|先听我说", text) and not re.search(r"[?？]|只答|只回", text):
        return ("接住这次更正，保留其余细节。" if _REVISION.search(text) else "") + "从这次刚讲的画面里挑一个细节，像坐在旁边听故事那样接句话。别猜结局或原因，不追问。"
    if re.search(r"(?:只|用)(?:回|答|说|写|给)?(?:一个)?(?:阿拉伯)?数字", text):
        return "只输出用户所问的阿拉伯数字，省略标点和单位。只统计明确发生且归属正确的结果，不能补猜缺失的次数。"
    if re.search(r"只(?:答|说|写|回|给)(?:复)?(?:[\w·]{0,4}名(?:字|称)?|原词|原话)", text):
        return "按更正后的人物和动作回答，只给所问名称或原词，不加标点、引号或解释。"
    if re.search(r"(?:只|就)(?:回|答|说|写|给)(?:复)?(?:那|这)?[一二两三四五六七八九十\d]+个?字", text):
        return "用户要求精确短答。只输出所问的原话，不加标点、引号、前缀或解释。不确定就说不确定。"
    if re.search(r"不带标点|只回一个.{1,4}字词", text):
        return "按约定的规则作答，只给所需内容，不加标点、引号或解释。"
    if re.search(r"比如|举个例|举例", text) and re.search(r"我说|你接|轮到|你就|你可以", text):
        return "这轮是用户举的示例。简短表示明白，等对方正式开始，别抢走发起权。"
    if re.search(r"有变动|改了没|变了没|有变化", text):
        return "在回忆安排。分清对象，如果用户已经核实自己的安排仍照旧，就明确回答没变并给出已知细节；只说以为则不能确定。"
    if _RECALL.search(text) and re.search(r"[?？]|告诉|只答|只说", text):
        return "这轮在回忆，按最新有效的用户原话回答。问到几件事就答全几件，区分谁做了什么、什么只是假设或仍然未知。"
    if re.search(r"(?:别|不用|不要)(?:再)?分析", text):
        return "顺着用户现在的感受聊一句，别解释动机或分析原因。"
    if _REVISION.search(text):
        return "这轮在纠正。用一句话接住更正，保留未撤回的部分，不延伸话题。"
    if re.search(r"我.{0,12}一起|一起.{0,15}我|我(?:刚|今天)?试着|第[一二三\d]+[场局轮]|头一局|让我先", text) and not re.search(r"吗|[?？]|求助|难过|伤心", text):
        return "对方在分享经历。用一句话接住刚说的细节，不猜是不是头一回、水平如何、输赢原因或后来怎么做，不教学、不追问。"
    if EXPECTATION.search(text) and not re.search(r"[?？]|结果|后来|却|难过|失望", text):
        return "对方还没说完。这轮只用一句简短的接话邀请对方继续讲，像“嗯嗯，后来呢？” 不复述、不评价，不替对方讲下文。"
    if re.search(r"结果|后来|看见|看到|瞧见|第一次|还惦记|才买到|今天.{1,18}了", text) and not re.search(
            r"[?？]|吗$|怎么回事|难过|想哭|好累|生气|难受|不想|别问|伤心|烦|疼|失望", text):
        return "这轮像朋友发语音，用一句短话回应刚发生的事，点出反差或有趣之处即可。回味某事与它还在发生是两回事。只用用户明说的细节，哪怕开玩笑也不添动作、程度、原因或后续。"
    if _SHARE.search(text) and not re.search(r"[?？]|吗$|难过|想哭|好累", text):
        return "这轮在闲聊。只接住一个细节，用一句自然的短话就停。不要猜原因、下结论、编亲身经历、教步骤或追问。"
    return ""
