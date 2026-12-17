"""apps.deskpet.backend.api —— 前后端接口（实现版）

阶段 3：接模型层（方案 B，收敛的 ReAct）。已实现：待办 CRUD、补报、
        导出 docx、成长，以及 notice/parse、todo/from-voice、
        task/qa（模型可用走 LlmGateway，
        不可用一律降级规则版/静态兜底，degraded=true + 明确原因）。
会话 3：新增 POST /chat 自由闲聊（覆盖交接卡 §2.7「不做通用问答」，依据
        11/7 10:49 用户明确要求）。仍是单次 gateway.invoke() + 固定 schema
        + 工具表 0 + 不联网；短期记忆在 chat_memory 的进程内会话表，
        本机事实按需读取，明示偏好由本机命令维护（按 X-User-Id 隔离）。
会话 5：内置小游戏（前端 + 后端）整体下架，改为「桌宠拟人表现层」；
        游戏记忆表与闲聊里的游戏事实一并移除（代码层清理，数据层不动）。

安全硬约束（brief 第七节 · v6.1 单机 exe 口径）：
    - 前端只调本文件路由，永不直连模型 API
    - 普通聊天不注册工具。完整 Agent 由独立模式和审批链路控制。
    - 使用者自填 Key、safeStorage 加密存 userData（明文不进渲染进程/日志/exe 包）；
      三态开关（关/自动/开）全局生效，状态存用户数据目录 settings.json
    - 本地单次与每日成本上限（超限自动降级并显示原因）；
      不做公网三层限流 / 访问口令 / 团队 Key（旧公网口径已作废）
    - 服务不可用降级可运行（缓存 → ollama-local → 规则版/静态兜底）；
      托盘常驻 + 系统通知由 Electron 提供（阶段 5），补报按快照重算
"""

from __future__ import annotations

from contextlib import closing

from hashlib import sha256
import re
import tempfile
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, StreamingResponse
from starlette.background import BackgroundTask

from apps.deskpet.backend import capabilities, clock, cost, settings, storage
from apps.deskpet.backend import agent_runtime, chat_memory, chat_preferences, chat_rules
from apps.deskpet.backend import chat_delivery_v3 as delivery
from apps.deskpet.backend.deps import get_conn
from apps.deskpet.backend.growth import build_catchup
from apps.deskpet.backend.llm import gateway
from apps.deskpet.backend.models import (
    ChatReply,
    GrowthState,
    TaskQAAnswer,
    TodoStatus,
    VoiceParseResult,
)
from apps.deskpet.backend.prompts import (
    free_chat as prompt_free_chat,
    task_qa as prompt_task_qa,
    voice_to_todo,
)
from apps.deskpet.backend.schemas import (
    CatchupResponse,
    ChatRequest,
    ChatResponse,
    ChecklistConfirmRequest,
    ChecklistConfirmResponse,
    ExportDocxRequest,
    ExportDocxResponse,
    GrowthActionClaimResponse,
    GrowthResponse,
    GrowthSyncRequest,
    ModelSwitchRequest,
    NoticeParseRequest,
    NoticeParseResponse,
    TaskQARequest,
    TodoCreate,
    TodoListResponse,
    TodoResponse,
    TodoUpdate,
    TodoUpdateResponse,
    VoiceTodoRequest,
    VoiceTodoResponse,
)

router = APIRouter(prefix="/api", tags=["deskpet"])

_MAX_NOTICE_UPLOAD_BYTES = 50 * 1024 * 1024


def _uid(request: Request) -> str:
    """从 auth 中间件挂的 state 取 user_id；冒烟没挂中间件时兜底 anon。"""
    return getattr(request.state, "user_id", "anon-smoke")


# ===========================================================================
# 成长
# ===========================================================================
@router.get("/growth", response_model=GrowthResponse)
async def get_growth(request: Request,
                     conn=Depends(get_conn)) -> GrowthResponse:
    """认识天数/记忆条数/亲密度/形象阶段。不依赖模型。"""
    g = storage.get_growth(conn, _uid(request))
    return GrowthResponse(data=g)


@router.post("/growth/sync", response_model=GrowthResponse)
async def sync_growth(req: GrowthSyncRequest, request: Request,
                      conn=Depends(get_conn)) -> GrowthResponse:
    return GrowthResponse(data=storage.sync_growth(conn, _uid(request), panel_open=req.panel_open))


@router.post("/growth/actions/{event_id}/claim", response_model=GrowthActionClaimResponse)
async def claim_growth_action(event_id: str, request: Request,
                              conn=Depends(get_conn)) -> GrowthActionClaimResponse:
    return GrowthActionClaimResponse(claimed=storage.claim_growth_action(conn, _uid(request), event_id))


# ===========================================================================
# 待办 CRUD
# ===========================================================================
@router.get("/todos", response_model=TodoListResponse)
def list_todos(request: Request) -> TodoListResponse:
    """Run the whole read in one worker. Never retain results between requests."""
    state = request.app.state
    reader = getattr(state, "todo_reader", None)
    if reader is None:
        # ASGI clients without lifespan support still need schema initialization.
        with closing(storage.get_connection()) as conn:
            storage.init_schema(conn)
            return TodoListResponse(data=storage.list_todos(conn, _uid(request)))
    with state.todo_reader_lock:
        return TodoListResponse(data=storage.list_todos(reader, _uid(request)))


@router.post("/todos", response_model=TodoResponse)
async def create_todo(req: TodoCreate, request: Request,
                      conn=Depends(get_conn)) -> TodoResponse:
    try:
        item = storage.create_todo(
            conn, _uid(request), title=req.title, deadline=req.deadline, gap=req.gap,
            source=req.source, request_id=str(req.request_id) if req.request_id else None)
    except storage.ConfirmationConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    return TodoResponse(data=item)


@router.patch("/todos/{todo_id}", response_model=TodoUpdateResponse)
async def update_todo(todo_id: str, req: TodoUpdate, request: Request,
                      conn=Depends(get_conn)) -> TodoUpdateResponse:
    uid_ = _uid(request)
    fields = req.model_dump(exclude_unset=True)
    # status 字符串 → 枚举
    if "status" in fields and isinstance(fields["status"], str):
        fields["status"] = TodoStatus(fields["status"])
    item = storage.update_todo(conn, uid_, todo_id, **fields)
    if not item:
        raise HTTPException(404, "待办不存在")
    return TodoUpdateResponse(data=item, growth=storage.get_growth(conn, uid_))


@router.delete("/todos/{todo_id}")
async def delete_todo(todo_id: str, request: Request,
                      conn=Depends(get_conn)) -> dict:
    if not storage.delete_todo(conn, _uid(request), todo_id):
        raise HTTPException(404, "待办不存在")
    return {"deleted": todo_id}


# ===========================================================================
# 回来补报
# ===========================================================================
@router.get("/catchup", response_model=CatchupResponse)
async def get_catchup(request: Request,
                      conn=Depends(get_conn)) -> CatchupResponse:
    """打开页面时的补报快照。当前时间 vs deadline 重算。"""
    uid_ = _uid(request)
    todos = storage.list_todos(conn, uid_)
    g = storage.get_growth(conn, uid_)
    snap = build_catchup(
        user_id=uid_, days_known=g.days_known, todos=todos,
        now=g.as_of,
    )
    return CatchupResponse(data=snap)


# ===========================================================================
# 贴通知 → 抽清单（阶段 2 规则版，阶段 3 换模型，契约不变）
# ===========================================================================
# P0-2 / Step 0-1 拍板：deadline 只走前端单通道。
# parse 响应里的 deadline_hint 由前端存 window._deadlineHint（index.html），
# confirm 时显式回传 deadline_override —— 后端不再保留任何进程内 hint 兜底。
# 曾有模块级 _last_deadline_hint 字典：parse 返回 null 时不清空，上一条
# 通知的截止时间会被硬塞给不相关待办（陈旧 hint 污染 + 误报逾期），
# 且进程内存态在多进程/重启下行为不一致 —— 已整个移除。


@router.post("/notice/parse", response_model=NoticeParseResponse)
async def parse_notice(req: NoticeParseRequest,
                       request: Request) -> NoticeParseResponse:
    """贴通知 → 抽要求清单。阶段 3：模型抽取（方案 B 收敛版）。

    实现体换模型，路径、请求体、响应 schema 一律不动（v6.1 §4.1）：
      - 模型可用：LlmGateway + deepseek-flash 固定 JSON schema，
        use_v4_pro=True 走 deepseek-v4-pro（长通知复杂拆解手动档）；
      - 降级（开关=关 / 无 Key / 校验不过 / 超成本上限 / 网络失败）：
        回落 notice_rules 规则拆分，degraded=True + 明确 degrade_reason，
        前端不得渲染成报错。
    桌面端核对各事项的日期后，在确认请求中逐条回传。
    """
    from apps.deskpet.backend.notice_document_service import review_pasted_notice

    return await review_pasted_notice(req.notice_text, mode=req.mode,
                                      agent_enabled=req.mode == "agent" and agent_runtime.AgentRuntime.get_mode(),
                                      manual=req.use_v4_pro and req.mode == "standard")


@router.post("/notice/document")
async def parse_notice_document(request: Request, filename: str = Query(min_length=1, max_length=255),
                                mode: Literal["standard", "agent"] = "standard") -> StreamingResponse:
    from apps.deskpet.backend.notice_document_service import PageCache, document_events
    from apps.deskpet.backend.notice_documents import DOCUMENT_SUFFIXES, UNSUPPORTED_NOTICE_FILE

    if Path(filename).suffix.lower() not in DOCUMENT_SUFFIXES:
        raise HTTPException(415, UNSUPPORTED_NOTICE_FILE)

    limit_detail = "文件超过 50 MB，请缩小文件后重试。"
    try:
        declared_size = int(request.headers.get("content-length", "0"))
    except ValueError:
        declared_size = 0
    if declared_size > _MAX_NOTICE_UPLOAD_BYTES:
        raise HTTPException(413, limit_detail)

    file = tempfile.SpooledTemporaryFile(max_size=2 * 1024 * 1024, mode="w+b")
    try:
        size = 0
        digest = sha256()
        async for chunk in request.stream():
            size += len(chunk)
            if size > _MAX_NOTICE_UPLOAD_BYTES:
                raise HTTPException(413, limit_detail)
            digest.update(chunk)
            file.write(chunk)
        if not size:
            raise HTTPException(400, "文件是空的。")
        enabled = mode == "agent" and agent_runtime.AgentRuntime.get_mode()
        if not hasattr(request.app.state, "notice_pages"):
            request.app.state.notice_pages = PageCache()
        uid = _uid(request)
        events = document_events(file, filename, mode, agent_enabled=enabled,
                                 cache=request.app.state.notice_pages if uid != "anon-smoke" else None,
                                 cache_key=(uid, Path(filename).suffix.lower(), digest.digest()))
        return StreamingResponse(events,
                                 media_type="application/x-ndjson", background=BackgroundTask(file.close))
    except BaseException:
        file.close()
        raise


@router.post("/notice/bundle")
async def parse_notice_bundle(request: Request, mode: Literal["standard", "agent"] = "standard"):
    """One explicit selection, UTF-8 metadata line followed by the files in order."""
    import json
    from .notice_document_service import bundle_events
    from .notice_documents import DOCUMENT_SUFFIXES

    parts = []
    header = bytearray()
    started = clock.real_now()
    digest = sha256(f"v3.1/{clock.shanghai_date(started)}\n".encode())
    manifest = None
    received = 0
    remaining = 0
    stream = None

    def close_parts():
        for _, file in parts:
            file.close()

    try:
        async for chunk in request.stream():
            received += len(chunk)
            if received > _MAX_NOTICE_UPLOAD_BYTES:
                raise HTTPException(413, "本次材料超过 50 MB。")
            digest.update(chunk)
            if manifest is None:
                pos = chunk.find(b"\n")
                header.extend(chunk if pos < 0 else chunk[:pos])
                if pos < 0:
                    continue
                meta = json.loads(header)
                header.clear()
                text, manifest = meta["text"], meta["files"]
                if (meta["version"] != 1 or not isinstance(text, str) or not isinstance(manifest, list)
                        or not 1 <= len(manifest) <= 32):
                    raise ValueError
                for entry in manifest:
                    name, size = entry["name"], entry["size"]
                    if (not isinstance(name, str) or not 1 <= len(name) <= 255
                            or re.search(r"[\\/:\x00-\x1f]", name) or Path(name).suffix.lower() not in DOCUMENT_SUFFIXES
                            or type(size) is not int or size < 0 or size > _MAX_NOTICE_UPLOAD_BYTES):
                        raise ValueError
                chunk = memoryview(chunk)[pos + 1:]
            view = memoryview(chunk)
            while view or (not remaining and len(parts) < len(manifest)):
                if not remaining:
                    if len(parts) == len(manifest):
                        raise ValueError
                    entry = manifest[len(parts)]
                    remaining = entry["size"]
                    stream = tempfile.SpooledTemporaryFile(max_size=256 * 1024, mode="w+b")
                    parts.append((entry["name"], stream))
                take = min(remaining, len(view))
                if take:
                    stream.write(view[:take])
                    view = view[take:]
                    remaining -= take
                if not remaining:
                    stream.seek(0)
        if not manifest or remaining or len(parts) != len(manifest):
            raise ValueError
        enabled = mode == "agent" and agent_runtime.AgentRuntime.get_mode()
    except (KeyError, TypeError, ValueError, RecursionError) as exc:
        close_parts()
        raise HTTPException(400, "材料清单或大小不符，请重新选择。") from exc
    except BaseException:
        close_parts()
        raise

    async def events():
        try:
            async for value in bundle_events(text, parts, mode, enabled,
                                             received=started, digest=digest.hexdigest()):
                yield value
        finally:
            close_parts()

    return StreamingResponse(events(), media_type="application/x-ndjson", background=BackgroundTask(close_parts))


@router.post("/notice/confirm", response_model=ChecklistConfirmResponse)
async def confirm_checklist(req: ChecklistConfirmRequest, request: Request,
                            conn=Depends(get_conn)) -> ChecklistConfirmResponse:
    """用户对照卡确认后，把未勾选项落成 TodoItem。不用模型。

    桌面端逐条提交日期，deadline_override 用于兼容旧客户端。
    """
    try:
        created, duplicates = storage.confirm_notice(
            conn, _uid(request),
            items=[(item.text, req.deadline_override or item.deadline_hint, item.time_hint)
                   for item in req.items if not item.matched],
            confirmation_id=str(req.confirmation_id) if req.confirmation_id else None,
            notice_digest=req.notice_digest, duplicate_policy=req.duplicate_policy)
    except storage.ConfirmationConflict as error:
        raise HTTPException(409, str(error)) from error
    return ChecklistConfirmResponse(created=created, duplicates=duplicates)


# ===========================================================================
# 一句话变待办（阶段 3：模型口语解析 + 规则兜底，不留 500）
# ===========================================================================
@router.post("/todo/from-voice", response_model=VoiceTodoResponse)
async def todo_from_voice(req: VoiceTodoRequest,
                          request: Request) -> VoiceTodoResponse:
    """一句话 → 待办。模型可用走 deepseek-flash 口语解析（固定 schema）；
    不可用（关态/无 Key/校验不过）回落 notice_rules 规则兜底：
    本期不做语音识别，text 即转写文本或用户直接输入，degraded 如实标注。
    """
    from apps.deskpet.backend.notice_rules import parse_voice_by_rules
    out = await gateway.invoke(
        schema=VoiceParseResult,
        messages=voice_to_todo.build_messages(
            req.text, clock.to_iso(clock.real_now())),
        route="todo/from-voice", capability="from_voice")
    if out.data is not None:
        return VoiceTodoResponse(data=out.data, degraded=out.degraded, degrade_reason=out.degrade_reason)
    return VoiceTodoResponse(
        data=parse_voice_by_rules(req.text),
        degraded=True, degrade_reason=out.degrade_reason)


# ===========================================================================
# 任务内一问一答（阶段 3：只聊当前任务，降级给静态兜底不空白）
# ===========================================================================
@router.post("/task/qa")
async def task_qa(req: TaskQARequest, request: Request,
                  conn=Depends(get_conn)) -> dict:
    """任务内一问一答。锁定只聊当前任务（todo_id 上下文进 prompt）。

    响应 chunk 形态沿 TaskQAStreamChunk 契约（type/content/degraded）：
      - 模型可用：{"type": "done", "content": answer, "degraded": false}
      - 降级：{"type": "degrade", "content": 静态兜底文案, "degraded": true}
      - 任务不存在：{"type": "error", ...}，绝不 500、绝不空白。
    """
    todo = storage.get_todo(conn, _uid(request), req.todo_id)
    if todo is None:
        return {"type": "error", "content": "未找到关联任务，请核对任务 ID",
                "degraded": False}
    deadline = clock.format_local_deadline(todo.deadline) if todo.deadline else "未设置"
    timing = f"截止：{deadline}"
    if todo.time_hint:
        timing += f"；时间备注：{todo.time_hint}"
    ctx = (f"「{todo.title}」（状态：{'已完成' if todo.status == TodoStatus.DONE else '进行中'}"
           f"；{timing}"
           f"；还差：{todo.gap or '未填写'}）")
    out = await gateway.invoke(
        schema=TaskQAAnswer,
        messages=prompt_task_qa.build_messages(ctx, req.question),
        route="task/qa", capability="task_qa")
    if out.data is not None:
        return {"type": "done", "content": out.data.answer,
                "suggestions": out.data.suggestions, "degraded": out.degraded,
                "degrade_reason": out.degrade_reason}
    fallback = (f"模型暂不可用（{out.degrade_reason}）。"
                f"当前任务还差：{todo.gap or '未填写'}，"
                f"可先把「还差什么」补上，模型恢复后再细问。")
    return {"type": "degrade", "content": fallback, "degraded": True}


# ===========================================================================
# 自由闲聊（会话 3：单次结构化调用 + 记忆型智慧层）
# ===========================================================================
def _validate_chat_receipt(conn, user_id: str, text: str, request_id: str | None) -> None:
    try:
        storage.validate_chat_request(conn, user_id, text, request_id)
    except storage.ChatRequestConflict as exc:
        raise HTTPException(409, "聊天请求编号已用于另一条消息") from exc


def _record_chat_reply(conn, user_id: str, text: str | None, request_id: str | None,
                       *, digest: str | None = None) -> GrowthState:
    try:
        return storage.record_chat_reply(conn, user_id, text, request_id, digest=digest)
    except storage.ChatRequestConflict as exc:
        raise HTTPException(409, "聊天请求编号已用于另一条消息") from exc


@router.post("/chat", response_model=ChatResponse)
async def chat(req: ChatRequest, request: Request,
               conn=Depends(get_conn)) -> ChatResponse:
    return await delivery.deliver(conn, _uid(request), "chat", req, lambda: _chat_once(req, request, conn))


async def _chat_once(req, request, conn):
    """普通聊天通过 conversation 构造原话上下文，网关按 VisibleReply 读取回复和情绪。

    空输入、简单问候和本机偏好命令可直接返回。用户明示的偏好按用户与模式隔离。
    模型可返回带降级标记的有效答复。无可用回复时交给本地规则。
    """
    uid_ = _uid(request)
    session_id = (req.session_id or "").strip()
    text = (req.message or "").strip()
    request_id = str(req.request_id) if req.request_id else None
    from .chat_story import story_turn
    prior_story = chat_memory.chat_sessions.story_state(uid_, session_id)
    if (prior_story or "故事" in text or "接龙" in text) and settings.get_switch() == settings.SWITCH_OFF:
        scene = story_turn(text, prior_story)
        if scene:
            line, next_slot = scene
            _validate_chat_receipt(conn, uid_, text, request_id)
            growth = _record_chat_reply(conn, uid_, text, request_id)
            chat_memory.chat_sessions.append_exchange(uid_, session_id, text, line,
                                                      private=True, story=next_slot)
            return ChatResponse(data=ChatReply(reply=line, mood="playful" if next_slot else "calm"),
                                history_safe=False, story_active=bool(next_slot), growth=growth,
                                source="rule", source_detail="本机故事接龙")
    local = chat_preferences.handle(conn, uid_, "chat", session_id, text, request_id)
    if prior_story or local is not None:
        chat_memory.chat_sessions.interrupt(uid_, session_id)
    if local is not None:
        if chat_preferences._command(text)[0] in {"forget", "save", "clear"}:
            chat_memory.chat_sessions.invalidate(uid_)
        return ChatResponse(data=ChatReply(reply=local), source="rule", local_only=True,
                            source_detail="本机偏好，未调用模型")
    epoch, style = chat_preferences.context(conn, uid_, "chat")
    if text:
        _validate_chat_receipt(conn, uid_, text, request_id)

    # 短期记忆：该 session 首次出现时用前端回传的 history 播种，之后以本表为准
    history = chat_memory.chat_sessions.seed_if_new(
        uid_, session_id,
        list(chat_preferences.conversation_seed(req.history)) if epoch == 0 else [])

    if chat_rules.is_empty(text):
        return ChatResponse(
            data=chat_rules.empty_reply(text), degraded=False,
            source="rule", source_detail="空消息：规则提示，未调用模型")

    scope = ""
    simple = chat_rules.simple_reply(text)
    if simple:
        response = ChatResponse(
            data=simple, degraded=False,
            source="rule", source_detail="纯打招呼/道谢：规则回复，零模型调用")
    else:
        topic = chat_memory.chat_sessions.topic(uid_, session_id, text)
        turn = chat_memory.current_turn(text, history, topic)
        scope = turn.scope
        facts = chat_memory.collect_facts(conn, uid_, scope=scope, text=turn.query)
        facts_block = chat_memory.context_for(turn.query, facts, scope=scope)
        out = await gateway.invoke(
            schema=prompt_free_chat.VisibleReply,
            messages=prompt_free_chat.conversation(text, facts_block + style, turn.history, turn.older),
            route="chat", capability="free_chat")
        if epoch != chat_preferences.context(conn, uid_, "chat")[0]:
            return ChatResponse(data=ChatReply(reply="偏好已更新，旧回复已丢弃。"),
                                source="rule", local_only=True)
        if out.data is not None and out.data.reply.strip():
            response = ChatResponse(
                data=ChatReply(reply=out.data.reply, mood=out.data.mood), degraded=out.degraded,
                degrade_reason=out.degrade_reason, source="model",
                source_detail=("已降级本地 ollama-local，不是云端模型"
                               if out.degraded else ""))
        else:
            response = ChatResponse(
                data=chat_rules.fallback_reply(turn.query, facts, turn.previous, scope=scope,
                                               followup=turn.followup, history=turn.user_turns),
                degraded=True, degrade_reason=out.degrade_reason or "模型返回空回复，已使用本地规则",
                source="rule", source_detail="模型不可用：规则兜底，页面不空白")
        response.history_safe = not (facts_block or response.data.memory_hint)

    if response.data.reply.strip():
        response.growth = _record_chat_reply(conn, uid_, text, request_id)
    chat_memory.chat_sessions.append_exchange(uid_, session_id, text, response.data.reply,
                                              private=not response.history_safe, task_context=bool(scope),
                                              followup=response.data._followup)
    return response


# ===========================================================================
# 导出 docx（不用模型 · P0-5 方案 A：deskpet 内纯函数，apps.agent.tools.coding 不进进程）
# ===========================================================================
# P0-1 / Step 0-2：导出目录统一落用户数据目录（apps/deskpet/backend/paths.py），
# 绝不放在 apps/deskpet/desktop/renderer/ 下 —— static 整个被 mount，
# /static/exports/{fname} 会 200，旁路下载路由的三道闩。
# 下载走 /exports/{filename} 白名单路由。
# 文件名白名单：只放行本模块自己生成的名字，从构造上杜绝 ../ 路径穿越
_EXPORT_NAME_RE = re.compile(r"^deskpet_export_[0-9a-f]{8}\.docx$")
_DOCX_MIME = ("application/vnd.openxmlformats-officedocument"
              ".wordprocessingml.document")
_EXPORT_TTL = timedelta(hours=1)  # expires_at 的真实语义：文件只活 1 小时


def _exports_dir() -> Path:
    """导出目录（动态取：测试经 DESKPET_DATA_DIR 注入 tmp_path）。"""
    from apps.deskpet.backend import paths
    return paths.get_exports_dir()


def _purge_export(path: Path) -> None:
    """删一个导出文件，不存在/占用都静默（清理路径，非主流程）。"""
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def cleanup_expired_exports() -> int:
    """按过期时间删除导出文件（启动时调用；下载/导出时顺手兜底）。

    过期依据 = 文件 mtime + _EXPORT_TTL（文件名由本模块 uuid 生成，
    mtime 即生成时刻，与响应里的 expires_at 同源）。
    返回删除数。Step 0-2：expires_at 从此真清理，不再「假装过期」。
    """
    removed = 0
    d = _exports_dir()
    now = clock.real_now()
    for p in d.iterdir():
        if not _EXPORT_NAME_RE.fullmatch(p.name):
            continue
        try:
            mtime = datetime.fromtimestamp(p.stat().st_mtime, tz=now.tzinfo)
        except OSError:
            continue
        if now - mtime > _EXPORT_TTL:
            _purge_export(p)
            removed += 1
    return removed


@router.post("/export/docx", response_model=ExportDocxResponse)
async def export_docx(req: ExportDocxRequest, request: Request,
                      conn=Depends(get_conn)) -> ExportDocxResponse:
    """按用户确认的字段直接导出 docx。

    P0-5 方案 A：不从 apps.agent.tools.documents 导入（那会经 apps/agent/tools/__init__.py
    把 apps.agent.tools.coding/run_shell 拖进进程），docx 生成抽成 deskpet 内纯函数。
    导出文件落用户数据目录（Step 0-2），不随源码/exe 分发。
    """
    from .docx_gen import write_checklist
    from starlette.concurrency import run_in_threadpool

    uid_ = _uid(request)
    todos = storage.list_todos(conn, uid_)
    wanted = set(req.todo_ids)
    selected = [t for t in todos if t.id in wanted]
    if not selected:
        raise HTTPException(404, "没有匹配的待办可导出")

    cleanup_expired_exports()  # 顺手兜底：不堆积过期导出物

    fname = f"deskpet_export_{uuid.uuid4().hex[:8]}.docx"
    out = _exports_dir() / fname

    def publish():
        out.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=out.parent) as folder:
            part = Path(folder) / "checklist.part"
            with part.open("xb") as stream:
                write_checklist(stream, req.title, selected)
            if out.exists():
                raise FileExistsError("导出文件名冲突")
            part.rename(out)

    await run_in_threadpool(publish)

    return ExportDocxResponse(
        download_url=f"/exports/{fname}",
        expires_at=clock.real_now() + _EXPORT_TTL)


# 下载路由：挂在 app 根路径（/exports/...，不带 /api 前缀）。
# 单独一个 router，app.py 一并 include；smoke/test 同样挂。
download_router = APIRouter(tags=["deskpet"])


@download_router.get("/exports/{filename}")
async def download_export(filename: str):
    """下载导出的 docx。

    P0-1 安装三道闩：
      1) 文件名白名单 fullmatch：deskpet_export_[0-9a-f]{8}.docx，
         含 / \\ .. 空格等任何其它字符直接 404 —— 路径穿越构造不出来；
      2) 只从导出目录读，且 resolve 后父目录必须仍是导出目录
         （双保险，防软链/符号链接绕过）；
      3) 绝不 mount 整个导出目录，逐文件 FileResponse。

    Step 0-2 第四道闩：expires_at 真生效 —— 过期文件返回 410 并删除，
    字段与响应 schema 原样保留（schemas.py:153 属阶段 1 契约，不许改）。
    """
    if not _EXPORT_NAME_RE.fullmatch(filename):
        raise HTTPException(404, "文件名不合法")
    base = _exports_dir()
    path = (base / filename).resolve()
    if path.parent != base.resolve() or not path.is_file():
        raise HTTPException(404, "文件不存在")
    # 过期校验：mtime + 1h < 现在 → 410 + 删除（不假装还能下载）
    mtime = datetime.fromtimestamp(path.stat().st_mtime,
                                   tz=clock.real_now().tzinfo)
    if clock.real_now() - mtime > _EXPORT_TTL:
        _purge_export(path)
        raise HTTPException(410, "导出文件已过期，请重新导出")
    return FileResponse(str(path), media_type=_DOCX_MIME, filename=filename)


# ===========================================================================
# 三态开关 + 能力注册表 + 成本配额 + Key 管理
# （桌宠设置页 / 主进程 IPC 都直接调这些本地接口）
# ===========================================================================
@router.get("/settings/model-switch")
async def get_model_switch() -> dict:
    """读三态开关（off 关 / auto 自动 / on 开，默认 auto）。"""
    return {"state": settings.get_switch()}


@router.post("/settings/model-switch")
async def set_model_switch(req: ModelSwitchRequest) -> dict:
    """写三态开关，全局立即生效（改完立刻响应，无需重启）。"""
    try:
        state = settings.set_switch(req.state)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    gateway.reset()  # 懒加载态重置：切「关」后立刻零 import、零调用
    if state == settings.SWITCH_OFF:
        agent_runtime.get_runtime().revoke_access()
    delivery.invalidate_permissions("chat", "agent")
    chat_memory.chat_sessions.interrupt()
    return {"state": state, "changed": True}


@router.get("/capabilities")
async def list_capabilities() -> dict:
    """能力注册表 + 当前开关 + 成本配额（三态开关与配额查询走注册表）。"""
    caps = settings.get_cost_caps()
    try:
        usage = {"today_cost_yuan": cost.today_cost_yuan(), "today_calls": cost.today_calls()}
    except cost.LedgerError as exc:
        usage = {"today_cost_yuan": None, "today_calls": None, "error": str(exc)}
    return {
        "switch": settings.get_switch(),
        "capabilities": capabilities.describe(),
        "quota": {
            **usage,
            "per_call_cap_yuan": caps.get("per_call_yuan"),
            "daily_cap_yuan": caps.get("daily_yuan"),
        },
    }


@router.get("/key/status")
async def key_status() -> dict:
    """Key 脱敏状态：只回「已配置」+ 尾四位；明文绝不外泄。"""
    return gateway.key_status()


@router.delete("/key")
async def delete_key() -> dict:
    """删 Key：清掉本进程内注入的环境变量 + 重置懒加载态，立刻回规则版。

    userData 里的 safeStorage 加密份由 Electron 主进程同步删除，并在删完后
    重启 Python 子进程（旧 Key 只存在于子进程环境变量里，换进程才算彻底
    不残留）。所以本接口只是三步里的第一步，不是全部。
    """
    result = gateway.delete_key()
    agent_runtime.get_runtime().revoke_access()
    delivery.invalidate_permissions("chat", "agent")
    return result


@router.post("/key/check")
async def check_key() -> dict:
    """一键连通性检查：401 / 余额 / 网络分别返回，不吞异常。"""
    return await gateway.check_connectivity()


# ===========================================================================
# 调试：模型调用计数（硬闸门 2 的可读证据）
# ===========================================================================
@router.get("/debug/model-calls")
async def debug_model_calls() -> dict:
    """只读调试接口：关态 / 无 Key 时 total 必须为 0（v6.1 口径）。"""
    from apps.deskpet.backend import model_counter
    return {"total": model_counter.total(),
            "by_route": model_counter.by_route()}


# ===========================================================================
# 完整 Agent 第四态（会话 4 · C 全模式 + C 轻量审批）
# ===========================================================================
# 11/7 14:05 用户拍板 C 全模式：完整 Agent、全工具、联网；14:15 拍板 C 轻量审批：
# 仅 run_shell / write_file / edit_file 弹确认，其余自动执行；默认拒绝、超时拒绝。
# 本组路由全部委托 apps/deskpet/backend/agent_runtime.py（懒加载）：
# 只要不打这些路由，Agent / langchain 模块一个都不会进进程；
# off/auto/on 三态与 /chat 主线行为一字未动。
@router.post("/agent/mode")
async def agent_mode(req: agent_runtime.AgentModeRequest) -> dict:
    """打开/关闭第四态（叠加开关，不替换三态）。"""
    enabled = agent_runtime.AgentRuntime.set_mode(req.enabled)
    chat_memory.chat_sessions.interrupt()
    delivery.invalidate_permissions("agent")
    return {"agent_mode": enabled,
            "note": "已打开：聊天框内发出的消息将走完整 Agent（全工具、需审批、可联网）"
                    if enabled else "已关闭：回到三态主线，Agent 模块立即卸载"}


@router.post("/agent/chat")
async def agent_chat(req: agent_runtime.AgentChatRequest,
                     request: Request, conn=Depends(get_conn)) -> dict:
    return await delivery.deliver(conn, _uid(request), "agent", req, lambda: _agent_once(req, request, conn))


async def _agent_once(req, request, conn):
    """发一句给完整 Agent。status: ok | pending_approval | degraded。"""
    uid_ = _uid(request)
    request_id = str(req.request_id) if req.request_id else None
    message = req.message.strip()
    runtime = agent_runtime.get_runtime()
    local = chat_preferences.handle(conn, uid_, "agent", req.session_id, message, request_id)
    if local is not None:
        if chat_preferences._command(message)[0] in {"forget", "save", "clear"}:
            runtime.invalidate(uid_)
        return {"status": "ok", "reply": local, "source": "rule", "local_only": True}
    epoch, style = chat_preferences.context(conn, uid_, "agent")
    receipt = None
    if message:
        _validate_chat_receipt(conn, uid_, message, request_id)
        receipt = (storage.chat_message_digest(conn, uid_, message), request_id)
    result = await runtime.chat(uid_, req.session_id, req.message, receipt=receipt, style=style)
    if epoch != chat_preferences.context(conn, uid_, "agent")[0]:
        runtime.invalidate(uid_)
        return {"status": "degraded", "degrade_reason": "偏好已更新，旧回复已丢弃。"}
    return _settle_agent_reply(conn, uid_, result)


@router.post("/agent/approve")
async def agent_approve(req: agent_runtime.AgentApproveRequest,
                        request: Request, conn=Depends(get_conn)) -> dict:
    """审批决定。decisions 与 action_requests 按下标一一对应；approval_id 一次性。"""
    decisions = [d.type for d in req.decisions]
    uid_ = _uid(request)
    # Read only the current user's Agent-visible preferences. Never persist
    # preference text in the approval book or accept it from the client.
    epoch, style = chat_preferences.context(conn, uid_, "agent")
    if epoch is None:
        raise HTTPException(503, "无法核对审批上下文，未恢复执行。")
    runtime = agent_runtime.get_runtime()
    with agent_runtime.approval_style(style):
        result = await runtime.approve(uid_, req.approval_id, decisions)
    if epoch != chat_preferences.context(conn, uid_, "agent")[0]:
        return {"status": "degraded", "degrade_reason": "偏好已更新，旧回复已丢弃。"}
    result = _settle_agent_reply(conn, uid_, result)
    delivery.settle_approval(conn, uid_, req.approval_id, result)
    return result


def _settle_agent_reply(conn, user_id: str, result: dict) -> dict:
    receipt = result.pop("_growth_receipt", None)
    if receipt is not None and result["status"] == "ok":
        digest, request_id = receipt
        result["growth"] = _record_chat_reply(conn, user_id, None, request_id, digest=digest)
    return result


@router.get("/agent/status")
async def agent_status() -> dict:
    """调试视图：模式 / 工具清单 / 调用数与成本 / 待审批数。不回 Key 明文。"""
    return agent_runtime.get_runtime().status()


@router.post("/agent/session/reset")
async def agent_reset(req: agent_runtime.AgentResetRequest,
                      request: Request) -> dict:
    """清该 uid+session 的 Agent 会话（未决审批按默认拒绝清账）。"""
    delivery.forget(_uid(request), "agent", req.session_id)
    return await agent_runtime.get_runtime().reset_session(req.session_id, _uid(request))
