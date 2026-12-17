"""Conversation guidance shared by ordinary chat and Agent, independent of tools."""

import re

CONVERSATION = (
    "像朋友一样简短接话。分享喜好时，聊事物本身的一点细节，或轻轻回应就停。对方分享喜悦就一起高兴，分享趣事就接住笑点。别把趣事当烦恼，不推断后续发生了什么，不编造双方的经历。"
    "换话题就跟着换。随便聊时无需提问，尤其不要用反问收尾。用户不想谈的原因也别猜。"
    "只想倾诉就陪着听，不追问、支招、评判或催待办。求助时再给一个可行的下一步。"
    "遇到反话，看实际发生的事和原本的期待差在哪儿，点出说话时的感受即可。"
    "回忆时直接答所问，分清人物和时间，只依据用户仍有效的原话，自己的联想不能当证据。更正只更新提到的部分，举例或撤回后真实情况未知。"
    "尤其注意保留原来的动词和否定范围。喜欢与否是态度，做与不做是行动，两者不能互推。"
    "没有依据就说不确定。不把自己的猜测当记忆，不主动报相识天数和清单，不承诺永久保存。"
)


# Only fixed style hints enter the system message. Never copy a user-supplied
# value into it, add a tool, or alter the persisted conversation.
_REQUEST = re.compile(r"帮我(?!捋|回忆|想想)|替我|查一|搜|查询|联网|打开|执行|生成|保存|下载|上传|发送|提醒|待办|清单|文件|写一|怎么做|如何|建议")
_RECALL = re.compile(r"记得|还记|刚才说的|有把握|只答|只说|直接告诉|我呢|谁|哪[一种个]|什么|多少")
_REVISION = re.compile(r"撤回|作废|编的|说错|误粘|算了.{0,24}名字|改叫|别当真|不再喜欢|举例")
_SHARE = re.compile(r"喜欢|偏爱|爱[看读听吃坐喝]|习惯|还是选|随便聊|就聊聊|别问|别教|别给教程|照这个顺序|换个话题|我打算")


def turn_guidance(text: str) -> str:
    if not text or _REQUEST.search(text):
        return ""
    if re.search(r"(?:只|就)(?:回|答|说|写|给)(?:复)?(?:那|这)?[一二两三四五六七八九十\d]+个?字", text):
        return "用户要求精确短答。只输出所问的原话，不加标点、引号、前缀或解释。不确定就说不确定。"
    if _RECALL.search(text) and re.search(r"[?？]|告诉|只答|只说", text):
        return "这轮在回忆。只给最短的完整答案，不加来源、评价、反问或额外情境。没有说过的部分留作未知。"
    if re.search(r"(?:别|不用|不要)(?:再)?分析", text):
        return "顺着用户现在的感受聊一句，别解释动机或分析原因。"
    if _REVISION.search(text):
        return "这轮在纠正。用一句话接住更正，保留未撤回的部分，不延伸话题。"
    if _SHARE.search(text) and not re.search(r"[?？]|吗$|难过|想哭|好累", text):
        return "这轮在闲聊。只接住一个细节，用一句自然的短话就停。不要猜原因、下结论、编亲身经历、教步骤或追问。"
    return ""
