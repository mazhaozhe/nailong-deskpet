"""apps.deskpet.backend.chat_memory —— 闲聊的短期 / 长期记忆（只读，不写库）

一、短期记忆（会话内上下文）
    实现取舍：**以后端会话表为准**，键是 (user_id, session_id)。
    - 为什么不选「前端每轮回传全量 history」：桌宠页面会 reload（保存 Key 后
      主进程会重启后端并 loadURL），前端内存里的消息一起没了；而且前端回传
      等于把「上下文真源」放在渲染进程，谁都能改，模型侧无法自证。
    - req.history 只在一个 session_id **第一次出现**时用来播种（后端刚重启、
      表里还没有记录时），之后一律以本表为准。
    - 限 6 轮（12 条）+ 总字符上限；只在进程内存里，不落盘、不写库、不进日志。
    - 进程重启即清空：这是「会话内」记忆，不是长期记忆。

二、长期记忆（本机真实数据，只读）
    growth（认识第几天 / 亲密度 / 阶段）、todos（未完成标题与最近截止）——
    全部按 X-User-Id 取，0 条就如实说 0 条。
    **模型不许写库、不许虚构、不许预置数据**：本模块只有读函数。

三、主动关心
    care_line() 是纯规则话术（零模型调用），给前端小气泡用；
    不新起后台 Tick，只复用现有的待办刷新 / hover 展开触发点。
"""

from __future__ import annotations

import threading
import re
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field

from apps.deskpet.backend import clock, storage
from apps.deskpet.backend.chat_context import (
    QUOTED, direct_request, duty_clauses, order_context, order_statement, reported_speech,
)
from apps.deskpet.backend.models import PersonaStage

# ---- 短期记忆上限（与 schemas._MAX_TURNS / _MAX_HISTORY_ITEMS 对齐） ----
MAX_TURNS = 6                 # 最多 6 轮（user + assistant 各一条 = 12 条）
MAX_TOTAL_CHARS = 1200        # 全部历史加起来的字符上限（从最新往前保留）
SESSION_TTL_SECONDS = 6 * 3600  # 6 小时没动过就丢（进程内存态，防无限增长）

_STAGE_CN = {
    PersonaStage.NEW: "初识",
    PersonaStage.FAMILIAR: "熟悉",
    PersonaStage.CLOSE: "老友",
}


# ===========================================================================
# 长期记忆：只读取本机真实数据
# ===========================================================================
@dataclass
class MemoryFacts:
    """一次闲聊要用到的全部真实事实（字段为空就表示「确实没有」，不许补）。"""
    days_known: int = 1
    intimacy: float = 75
    stage_cn: str = "初识"
    pending: list[str] = field(default_factory=list)
    nearest_deadline: str = ""
    pending_total: int = 0
    pending_times: list[str] = field(default_factory=list)
    offset: int = 0

    def item(self, number: int) -> tuple[str, str] | None:
        i = number - self.offset - 1
        if 0 <= i < len(self.pending):
            return self.pending[i], self.pending_times[i] if i < len(self.pending_times) else ""
        return None

    @property
    def pending_count(self) -> int:
        return max(self.pending_total, len(self.pending))


_DAYS = re.compile(r"(?:我们|咱们|和你|跟你).{0,4}认识.{0,3}(?:多久|几天|多少天)")
_SCORE = re.compile(r"亲密度(?:是|有|多少|几)")


def collect_facts(conn, user_id: str, *, scope: str | None = None, text: str = "") -> MemoryFacts:
    """读 growth / todos（全是只读查询，按 uid 隔离）。"""
    # No scope supplied is the legacy full snapshot. An empty scope is ordinary conversation.
    facts = MemoryFacts()
    if scope is None or _SCORE.search(text):
        facts.days_known, facts.intimacy = storage.chat_profile(conn, user_id)
    elif _DAYS.search(text):
        first = storage.get_first_seen(conn, user_id)
        if first:
            facts.days_known = clock.known_days(first, clock.real_now())
    facts.stage_cn = _STAGE_CN[clock.stage_for_days(facts.days_known)]
    if scope == "":
        return facts
    ordinal = task_index(text) if scope == "ordinal" else 0
    facts.offset = max(0, ordinal - 1)
    limit = {"count": 0, "ordinal": int(ordinal > 0), "priority": 1}.get(scope, 6)
    times = []
    facts.pending_total, facts.pending, first = storage.pending_summary(
        conn, user_id, limit=limit, times=times, offset=facts.offset,
        include_nearest=scope in (None, "priority", "list"))
    facts.pending_times = times
    if first:
        facts.nearest_deadline = f"「{first[0]}」在 {clock.format_local_deadline(first[1])} 前"
    return facts


def render_memory_block(facts: MemoryFacts) -> str:
    """把人话版记忆写进 system prompt（空的部分明确写「没有」）。"""
    lines = [
        f"- 认识这个人第 {facts.days_known} 天（关系阶段：{facts.stage_cn}，"
        f"亲密度 {facts.intimacy:g}）"
    ]
    if facts.pending_count:
        titles = "、".join(f"「{t}」" for t in facts.pending)
        subset = f"（仅列前 {len(facts.pending)} 件）" if facts.pending_count > len(facts.pending) else ""
        lines.append(f"- 目前 {facts.pending_count} 件待办没做完{subset}：{titles}")
        if facts.nearest_deadline:
            lines.append(f"- 最近的一件：{facts.nearest_deadline}")
    else:
        lines.append("- 目前一件待办也没有（空清单是正常的新朋友状态，"
                     "不许替他想出一件来）")
    return "\n".join(lines)


def count_question(text: str) -> bool:
    return bool(re.search(r"(?:待办|清单).{0,10}(?:几[项件条]|多少)|(?:几[项件条]|多少[项件条]?)(?:未完成的?)?待办", text))


_TASK_ORDER = re.compile(r"第\s*([一二三四五六七八九十]|\d{1,3})\s*(?:件|项|条|个)")
_LIST_OWNER = re.compile(r"(?:我的?)?(?:待办(?:事项|清单|列表)?|清单)(?:里|上|中)?(?:的)?")
_ASK = re.compile(r"(?:请|只|就|那|还有|帮我|给我|麻烦|再|想|我想|一下|看|查|告诉我|列出|读|念|显示|下|说|一说|仅){0,12}$")
_LOOKUP_END = re.compile(r"(?:呢|是什么|是啥|是哪一?[条项件个]|叫什么|的?内容|写的什么|要做什么|什么时候截止|的?截止时间(?:是什么)?|说的什么|给我看看|吧|啊|呀)?[？?。！!]*")
_OTHER_SCOPE = re.compile(r"(?:假设|假如|比如|举例|如果|扮演|台词|故事里|角色|示例|演示|他说|她说|他问|她问|(?:他们?|她们?|对方|别人)的(?:待办|清单))")
_OPT_OUT = re.compile(r"(?:别|不要|不用|不想)(?:再)?(?:帮我|给我)?(?:提|谈|说|听|看|查|聊|问|列)|只想(?:说|聊)")


def _ordinal_request(text: str, active: bool):
    # Parse the parts independently. An invalid/mixed index is never a list request.
    compact = re.sub(r"\s+", "", text)
    compact = re.sub(r"^(?:先)?(?:结束|退出|停下|暂停|不玩)(?:故事|接龙|游戏)*(?:了|吧)?[，,。；;]", "", compact)
    if not active and not _LIST_OWNER.search(compact):
        return None
    owners = list(_LIST_OWNER.finditer(compact))
    if len(owners) > 1:
        return None
    stripped = compact
    if owners:
        owner, = owners
        before = compact[:owner.start()]
        # In a request the same pronoun can complete the address ("告诉我")
        # or identify the owner of the list. Only accept a complete request.
        if owner[0].startswith("我") and _ASK.fullmatch(before + "我"):
            before += "我"
        stripped = before + compact[owner.end():]
    orders = list(_TASK_ORDER.finditer(stripped))
    if len(orders) != 1:
        return None
    order = orders[0]
    prefix = stripped[:order.start()].strip("，,：:")
    suffix = stripped[order.end():].lstrip("，,：:")
    if _ASK.fullmatch(prefix) and _LOOKUP_END.fullmatch(suffix):
        return order
    return None


def task_index(text: str) -> int:
    order = _ordinal_request(text, True)
    if order is None:
        return 0
    return int(order[1]) if order[1].isdecimal() else "一二三四五六七八九十".index(order[1]) + 1


def task_lookup(text: str, previous: str = "", *, active: bool = False) -> str:
    """What, if anything, to retrieve from the current user's live list."""
    if _OPT_OUT.search(QUOTED.sub("", text)):
        return ""
    text = direct_request(text)
    if _OPT_OUT.search(text) or _OTHER_SCOPE.search(text):
        return ""
    # Compatibility callers may supply a direct question. A bare ordinal never opens a chain.
    if previous:
        active = bool(task_lookup(previous))
    return _task_query(text, active)


def _task_query(text: str, active: bool) -> str:
    if re.search(r"第\s*(?:[一二三四五六七八九十百零两]|\d)", text):
        return "ordinal" if _ordinal_request(text, active) and task_index(text) else ""
    if count_question(text) or (active and re.fullmatch(r"还(?:有|剩)几件[呢啊？?]*", text)):
        return "count"
    if re.search(r"哪件(?:事|任务|待办)?(?:先做|最急|截止)|先(?:做|办|干)哪(?:件|项|个待办)|最急的?待办|(?:待办|清单).{0,6}(?:截止|最急|先做)", text):
        return "priority"
    if re.search(r"(?:清单|待办).{0,6}(?:有哪些|有什么|列出|是什么|看一下)|(?:查查|看看|列出|哪些|展示).{0,5}(?:待办|清单)", text):
        return "list"
    return ""


def model_history(history: list[dict]) -> list[dict]:
    """Visibility belongs to the exchange, not a fresh interpretation after trimming."""
    result = []
    omit_reply = False
    for row in history:
        if row["role"] == "user":
            omit_reply = bool(row.get("superseded") or row.get("private") or row.get("excerpt"))
            if row.get("private") or row.get("superseded"):
                continue
        elif omit_reply or row.get("private"):
            continue
        result.append({"role": row["role"], "content": row.get("excerpt", row["content"])})
    return result


@dataclass(frozen=True)
class ConversationTurn:
    scope: str
    query: str
    previous: str
    followup: str
    history: list[dict]
    older: list[str]

    @property
    def user_turns(self):
        return self.older + [r["content"] for r in self.history if r["role"] == "user"]


def current_turn(text: str, history: list[dict], older: list[str]) -> ConversationTurn:
    """The live scope is decided before a query. Summaries never grant read access."""
    last = next((row for row in reversed(history) if row["role"] == "user"), {})
    scope = task_lookup(text, active=bool(last.get("task_context")))
    query = direct_request(text) if scope else text
    visible = model_history(history)
    previous = "" if last.get("private") or last.get("superseded") else last.get("content", "")
    prompt = last.get("followup", "") if previous and not scope else ""
    return ConversationTurn(scope, query, previous, prompt, visible, older if not scope else [])


def _mark_legacy_snapshots(rows: list[dict]) -> None:
    """Old clients could answer even a quotation or an ungrounded ordinal from the list."""
    private = False
    for row in rows:
        if row["role"] == "user":
            text = row["content"].strip()
            # Assume a missing preceding turn could have authorized a follow-up.
            # Inspect the raw question, including quotes that older clients searched.
            private = bool(_task_query(text, active=True) or
                           (_TASK_ORDER.search(text) and _LIST_OWNER.search(text)))
        if private:
            row["private"] = True


def context_for(text: str, facts: MemoryFacts, previous: str = "", *, scope: str | None = None) -> str:
    """普通对话按本轮需要选取本机事实，未明示要查的标题留在本地。"""
    if _OPT_OUT.search(QUOTED.sub("", text)):
        return ""
    if scope is None:
        scope = task_lookup(text, previous)
    if scope == "count":
        return f"- 目前 {facts.pending_count} 件待办没做完"
    if _DAYS.search(text):
        return f"- 认识第 {facts.days_known} 天"
    if _SCORE.search(text):
        return f"- 亲密度 {facts.intimacy:g}"
    if scope == "ordinal":
        n = task_index(text)
        if entry := facts.item(n):
            return f"- 第 {n} 件待办「{entry[0]}」 {entry[1]}".rstrip()
        return f"- 总共 {facts.pending_count} 件待办，未提供第 {n} 件详情"
    if scope == "priority":
        if not facts.pending_count:
            return "- 目前一件待办也没有"
        if facts.nearest_deadline:
            return f"- 最近截止：{facts.nearest_deadline}"
        return f"- 未记录截止，排在第一件的是「{facts.pending[0]}」" if facts.pending else "- 未记录截止"
    if scope == "list":
        return render_memory_block(facts).split("\n", 1)[1]
    return ""


def memory_summary(facts: MemoryFacts) -> str:
    """规则回复用的一句短话（不调模型）。0 待办时明确说没有。"""
    if not facts.pending_count:
        return "你的清单还是空的"
    head = facts.pending[0]
    if facts.pending_count == 1:
        return f"你手上还有「{head}」这一件"
    return f"你手上还有 {facts.pending_count} 件，最前面是「{head}」"


# ===========================================================================
# 短期记忆：后端会话表（进程内存，按 uid + session 隔离）
# ===========================================================================
class ChatSessionMemory:
    """最近 ≤6 轮的会话记忆。线程安全、有 TTL、永不落盘。"""

    def __init__(self, *, timer: Callable[[], float] = time.monotonic) -> None:
        self._timer = timer
        self._lock = threading.RLock()
        self._turns: dict[tuple[str, str], list[dict]] = {}
        self._topics: dict[tuple[str, str], list[str]] = {}
        self._touched: OrderedDict[tuple[str, str], float] = OrderedDict()
        self._expired = OrderedDict()

    @staticmethod
    def _key(user_id: str, session_id: str) -> tuple[str, str]:
        return (str(user_id or "anon"), str(session_id or ""))

    def _trim(self, turns: list[dict]) -> list[dict]:
        """从最新往前保留：≤MAX_TURNS 轮（12 条）且总字符 ≤MAX_TOTAL_CHARS。"""
        kept: list[dict] = []
        budget = MAX_TOTAL_CHARS
        for turn in reversed(turns[-MAX_TURNS * 2:]):
            text = str(turn.get("content") or "")
            if len(text) > budget:
                break
            budget -= len(text)
            kept.append(turn)
        kept.reverse()
        if kept and kept[0]["role"] == "assistant":
            kept.pop(0)
        return kept

    def _expire(self) -> float:
        # Access under _lock. Writes move the key to the end in monotonic time order.
        now = self._timer()
        while self._touched:
            if now - next(iter(self._touched.values())) <= SESSION_TTL_SECONDS:
                break
            key, _ = self._touched.popitem(last=False)
            self._turns.pop(key, None)
            self._topics.pop(key, None)
            self._expired[key] = None
            if len(self._expired) > 1024:
                self._expired.popitem(last=False)
        return now

    def history(self, user_id: str, session_id: str) -> list[dict]:
        """取该会话最近几轮（返回副本，调用方改不到内部状态）。"""
        key = self._key(user_id, session_id)
        with self._lock:
            self._expire()
            return [dict(t) for t in self._turns.get(key, [])]

    def story_state(self, user_id: str, session_id: str) -> str:
        with self._lock:
            self._expire()
            turns = self._turns.get(self._key(user_id, session_id), ())
            return turns[-2].get("story", "") if len(turns) >= 2 else ""

    def interrupt(self, user_id: str | None = None, session_id: str = "") -> None:
        """End an outstanding prompt without adding a private command to history."""
        with self._lock:
            for key, turns in self._turns.items():
                if user_id is not None and key != self._key(user_id, session_id):
                    continue
                if len(turns) >= 2:
                    last = turns[-2]
                    last.pop("followup", None)
                    last.pop("task_context", None)
                    if "story" in last:
                        last["story"] = ""  # Keep the fiction marker for history filtering.

    def invalidate(self, user_id: str) -> None:
        with self._lock:
            for key in list(self._turns):
                if key[0] == user_id:
                    self._turns.pop(key, None)
                    self._topics.pop(key, None)
                    self._touched.pop(key, None)

    def topic(self, user_id: str, session_id: str, text: str) -> list[str]:
        """Relevant older user quotes, kept in memory only. Never turn guesses into facts."""
        with self._lock:
            self._expire()
            if _CORRECTION.search(text) or not re.search("记得|之前|刚才|前面|后来|刚刚|哪|什么|谁|多少|[？?]", text):
                return []
            words = {text[i:i+2] for i in range(len(text)-1)} - _GENERIC_WORDS
            older = self._topics.get(self._key(user_id, session_id), [])
            sequence = order_context(older, text)
            if sequence is not None:
                return sequence
            trip = re.search(r"去哪|哪天去|目的地|行程", text)
            return [quote for quote in older if (trip and _TRIP.search(quote)) or
                    any(word in quote for word in words)][-3:]

    def seed_if_new(self, user_id: str, session_id: str,
                    history: list[dict] | None) -> list[dict]:
        """该 session 没有记录时，用前端回传的 history 播种；有记录就完全忽略。"""
        key = self._key(user_id, session_id)
        with self._lock:
            now = self._expire()
            if key in self._turns or key in self._expired or not history:
                return [dict(t) for t in self._turns.get(key, [])]
            seeded = self._trim([
                {"role": t["role"], "content": str(t["content"])}
                for t in history if t.get("role") in ("user", "assistant")
            ])
            _mark_legacy_snapshots(seeded)
            self._turns[key] = seeded
            self._touched[key] = now
            return [dict(t) for t in seeded]

    def append(self, user_id: str, session_id: str, role: str,
               content: str) -> None:
        self._append(user_id, session_id, [(role, content)])

    def append_exchange(self, user_id: str, session_id: str, message: str, reply: str, *,
                        private=False, task_context=False, followup="", story=None) -> None:
        """同一请求的问答在同一把锁内写入，防止并发回复交错。"""
        self._append(user_id, session_id, [("user", message), ("assistant", reply)],
                     private=private, task_context=task_context, followup=followup, story=story)

    def _append(self, user_id: str, session_id: str, entries: list[tuple[str, str]], *,
                private=False, task_context=False, followup="", story=None) -> None:
        rows = [{"role": role, "content": text} for role, content in entries
                if (text := str(content or "").strip())]
        if private:
            for row in rows:
                row["private"] = True
                if task_context and row["role"] == "user":
                    row["task_context"] = True
        if not rows:
            return
        if followup and not private and len(rows) == 2:
            rows[0]["followup"] = followup
        if story is not None:
            rows[0]["story"] = story
        key = self._key(user_id, session_id)
        with self._lock:
            now = self._expire()
            turns = self._turns.get(key, [])
            for row in rows:
                if row["role"] != "user" or "story" in row or row.get("private"):
                    continue
                utterance = row["content"]
                if _RETRACT_LAST.search(utterance):
                    # A retrospective disclaimer belongs to its immediate predecessor.
                    row["superseded"] = True
                    for old in reversed(turns):
                        if old["role"] == "user":
                            old["superseded"] = True
                            break
                elif reported_speech(utterance) or _OTHER_SCOPE.search(utterance):
                    row["superseded"] = True
                    continue
                elif owners := duty_clauses(utterance):
                    # Trim only superseded clauses, both when sending the next
                    # question and when retaining older excerpts.
                    if key in self._topics:
                        self._topics[key] = [kept for t in self._topics[key]
                                             if (kept := _without_duties(t, owners))]
                    for old in turns:
                        if old["role"] == "user":
                            quote = old.get("excerpt", old["content"])
                            if revised := _without_duties(quote, owners):
                                if revised != quote:
                                    old["excerpt"] = revised
                            else:
                                old["superseded"] = True
                # A revision is a delta, not a retraction. In particular, a new
                # destination can still depend on the day from the prior turn.
                # Keep both source turns; the order and itinerary readers apply
                # only grounded changes and can reject questions or wrong values.
            turns.extend(rows)
            trimmed = self._trim(turns)
            for row in turns[:len(turns)-len(trimmed)]:
                quote = row.get("excerpt", row["content"])
                if (row["role"] == "user" and not row.get("superseded") and not row.get("private")
                        and len(quote) <= 200 and not _NO_SUMMARY.search(quote)
                        and (re.search(r"我|他|她|喜欢|负责|改为|改成", quote) or _TRIP.search(quote)
                             or order_statement(quote))):
                    older = self._topics.setdefault(key, [])
                    if quote in older and not order_statement(quote):
                        older.remove(quote)
                    older.append(quote)
                    del older[:-24]
            self._turns[key] = trimmed
            self._touched[key] = now
            self._touched.move_to_end(key)

    def reset(self) -> None:
        """测试用：清空全部会话记忆。"""
        with self._lock:
            self._turns.clear()
            self._topics.clear()
            self._expired.clear()
            self._touched.clear()


def _without_duties(text: str, owners: dict[str, str]) -> str:
    clauses = duty_clauses(text)
    removed = {clauses[who] for who in owners.keys() & clauses.keys()}
    if not removed:
        return text
    return "。".join(part.strip() for part in re.split(r"[，,；;。！!\n]", text)
                     if part.strip() and part.strip() not in removed)


# 模块级单例：构造零 import、零 I/O（关态下也不碰任何模型层）
_GENERIC_WORDS = {"我在", "我有", "我想", "我的", "你说", "我说", "之前", "今天", "刚刚", "什么", "怎么", "了吗"}
_NO_SUMMARY = re.compile(r"如果|假如|举例|假设|比如|反话|[？?]|密码|密钥|验证码|账号|身份证|银行卡|不要记|别记|别当真|只在本机|不要保存")
_RETRACT_LAST = re.compile(r"^(?:这|那|刚才|刚刚|前面|上句|上一句|撤回刚才).{0,16}(?:举例|例子|编的|别当真|不算|撤回|那句话|演示)")
_TRIP = re.compile(r"行程|目的地|地点|改去|不去|去[\w·]{1,14}(?:馆|厅|店|院|园|场|站|楼|门|码头|画廊)")
_CORRECTION = re.compile(r"改(?:成|为|到|口|去)|不去|不是|说错|纠正|忘掉|忘记|别记|撤回|作废|举例|反话|取消")
chat_sessions = ChatSessionMemory()


# ===========================================================================
# 主动关心（纯规则、零模型调用）
# ===========================================================================
def care_line(facts: MemoryFacts) -> str:
    """一句话关心话术。复用现有待办刷新/气泡展开触发点，不新起后台 Tick。

    确定性取值（同一状态同一句），方便验收复现；绝不调模型。
    """
    if not facts.pending_count:
        return "清单是空的，先歇一会儿吧，我在这儿。"
    if facts.nearest_deadline:
        return f"{facts.nearest_deadline}，要不先把它往前排？"
    if facts.pending_count == 1:
        return f"还剩「{facts.pending[0]}」这一件，慢慢来。"
    return f"还有 {facts.pending_count} 件没做完，一件件来，我陪你。"
