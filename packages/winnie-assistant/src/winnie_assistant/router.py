"""HTTP API for the assistant, mounted under /api/v1."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, StreamingResponse

from winnie_chat import ChatEvent, SkillView
from winnie_core.auth.dependencies import get_user_id
from winnie_assistant.agent import AssistantModelError
from winnie_assistant.conversations import (
    ConversationNotFound,
    ConversationReadOnly,
    InvalidConversationId,
)
from winnie_assistant.index_client import IndexUnavailable
from winnie_assistant.schemas import (
    ChatRequest,
    ChatResponse,
    ConversationListRead,
    ConversationRead,
    ConversationSummaryRead,
    DistillRead,
    DocumentHitRead,
    DocumentSearchRead,
    MemoryFileRead,
    MemoryListRead,
    MemoryTidyRunRead,
    MemoryTidyStatusRead,
    MessageRead,
    SkillListRead,
    SkillToggleRequest,
    SkillViewRead,
    StatusRead,
    TaskListRead,
    TaskRead,
    TaskRunListRead,
    TaskRunRead,
    GoldCheckRead,
    GoldMoveRead,
    GoldStatusRead,
    WeatherCheckRead,
    WeatherStatusRead,
)
from winnie_assistant.service import AssistantService

router = APIRouter(prefix="/assistant", tags=["assistant"])

_UI = Path(__file__).with_name("web") / "chat.html"


def get_service(request: Request) -> AssistantService:
    service = getattr(request.app.state, "assistant_service", None)
    if service is None:
        error = getattr(request.app.state, "assistant_error", "")
        raise HTTPException(
            status_code=503,
            detail=error or "the assistant is disabled",
        )
    return service


def _memory(service: AssistantService):
    if service.memory is None:
        raise HTTPException(status_code=409, detail="memory is disabled")
    return service.memory


@router.get("/ui", response_class=HTMLResponse, include_in_schema=False)
async def chat_page() -> str:
    """A phone-sized chat page. Public: it asks for the token itself."""
    return _UI.read_text(encoding="utf-8")


@router.get("/status", response_model=StatusRead)
async def status(
    service: AssistantService = Depends(get_service),
    _: str = Depends(get_user_id),
) -> StatusRead:
    return StatusRead(**service.status())


@router.post("/chat", response_model=ChatResponse)
async def chat(
    payload: ChatRequest,
    service: AssistantService = Depends(get_service),
    _: str = Depends(get_user_id),
) -> ChatResponse | StreamingResponse:
    message = payload.message.strip()
    if not payload.stream:
        try:
            reply = await service.chat(
                message,
                conversation_id=payload.conversation_id,
                channel=payload.channel,
                modality=payload.input,
            )
        except (InvalidConversationId, ConversationNotFound) as exc:
            raise HTTPException(
                status_code=404, detail="conversation not found"
            ) from exc
        except ConversationReadOnly as exc:
            raise HTTPException(
                status_code=409,
                detail="a scheduled task run is read-only; start a new conversation",
            ) from exc
        except AssistantModelError as exc:
            raise HTTPException(
                status_code=502, detail=f"model call failed: {exc}"
            ) from exc
        return ChatResponse(
            conversation_id=reply.conversation_id,
            reply=reply.text,
            tools_used=reply.tools_used,
            usage_tokens=reply.usage_tokens,
        )

    # Streaming: the conversation is created and the user message recorded
    # before the response starts, so a missing or read-only conversation still
    # gets 404/409 rather than a 200 whose body contains an error event.
    try:
        prepared = await service.open_chat(
            message,
            conversation_id=payload.conversation_id,
            channel=payload.channel,
            modality=payload.input,
        )
    except (InvalidConversationId, ConversationNotFound) as exc:
        raise HTTPException(status_code=404, detail="conversation not found") from exc
    except ConversationReadOnly as exc:
        raise HTTPException(
            status_code=409,
            detail="a scheduled task run is read-only; start a new conversation",
        ) from exc

    async def events() -> AsyncIterator[str]:
        try:
            async for event in service.stream_chat(prepared):
                yield _sse(event)
        except AssistantModelError as exc:
            yield _sse({"type": "error", "message": str(exc)})
        except Exception as exc:  # noqa: BLE001 - the stream has already begun
            yield _sse({"type": "error", "message": f"{type(exc).__name__}: {exc}"})

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            # nginx buffers proxied responses by default, which would hold every
            # token until the turn ended and make the stream pointless.
            "X-Accel-Buffering": "no",
        },
    )


def _sse(payload: dict[str, object] | ChatEvent) -> str:
    """One server-sent event line. The client reads JSON, not positions."""
    if isinstance(payload, ChatEvent):
        data: dict[str, object] = {
            "type": payload.kind,
            "text": payload.text,
            "name": payload.name,
            "conversation_id": payload.conversation_id,
            "tools_used": list(payload.tools_used),
            "usage_tokens": payload.usage_tokens,
        }
    else:
        data = dict(payload)
    return f"data: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.get("/conversations", response_model=ConversationListRead)
async def list_conversations(
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    channel: str | None = Query(default=None, max_length=32),
    service: AssistantService = Depends(get_service),
    _: str = Depends(get_user_id),
) -> ConversationListRead:
    summaries = service.store.list(limit=limit, offset=offset, channel=channel)
    return ConversationListRead(
        items=[
            ConversationSummaryRead(
                id=summary.id,
                title=summary.title,
                created_at=summary.created_at,
                source=summary.source,
                channel=summary.channel,
                message_count=summary.message_count,
                preview=summary.preview,
            )
            for summary in summaries
        ],
        total=service.store.count(channel=channel),
    )


@router.get("/conversations/{conversation_id}", response_model=ConversationRead)
async def get_conversation(
    conversation_id: str,
    service: AssistantService = Depends(get_service),
    _: str = Depends(get_user_id),
) -> ConversationRead:
    try:
        conversation = service.store.get(conversation_id)
    except (InvalidConversationId, ConversationNotFound) as exc:
        raise HTTPException(status_code=404, detail="conversation not found") from exc
    return ConversationRead(
        id=conversation.id,
        title=conversation.title,
        created_at=conversation.created_at,
        source=conversation.source,
        channel=conversation.channel,
        messages=[
            MessageRead(role=message.role, name=message.name, text=message.text, at=message.at)
            for message in conversation.messages
        ],
    )


def _skill_view(view: SkillView) -> SkillViewRead:
    return SkillViewRead(
        name=view.name,
        title=view.title,
        description=view.description,
        instructions=view.instructions,
        tools=list(view.tools),
        permissions=list(view.permissions),
        enabled=view.enabled,
        available=view.available,
        unavailable_reason=view.unavailable_reason,
        toggleable=view.toggleable,
        scheduled_safe=view.scheduled_safe,
    )


@router.get("/skills", response_model=SkillListRead)
async def list_skills(
    service: AssistantService = Depends(get_service),
    _: str = Depends(get_user_id),
) -> SkillListRead:
    return SkillListRead(skills=[_skill_view(view) for view in service.skills()])


@router.put("/skills/{name}", response_model=SkillViewRead)
async def set_skill(
    name: str,
    payload: SkillToggleRequest,
    service: AssistantService = Depends(get_service),
    _: str = Depends(get_user_id),
) -> SkillViewRead:
    try:
        view = service.set_skill_enabled(name, payload.enabled)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"unknown skill: {name}") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _skill_view(view)


@router.get("/gold", response_model=GoldStatusRead)
async def gold_status(
    service: AssistantService = Depends(get_service),
    _: str = Depends(get_user_id),
) -> GoldStatusRead:
    return GoldStatusRead(**service.gold_status())


@router.post("/gold/check", response_model=GoldCheckRead)
async def check_gold(
    service: AssistantService = Depends(get_service),
    _: str = Depends(get_user_id),
) -> GoldCheckRead:
    """Sample the price now and report; a manual check never pushes.

    The watcher owns delivery so a test or a console refresh cannot train the
    owner to ignore real alerts.
    """
    try:
        run = await service.check_gold()
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    move = (
        GoldMoveRead(
            direction=run.move.direction,
            percent=run.move.percent,
            from_price=run.move.from_price,
            to_price=run.move.to_price,
            window_minutes=run.move.window_minutes,
            daily_percent=run.move.daily_percent,
        )
        if run.move is not None
        else None
    )
    return GoldCheckRead(
        status=run.status,
        message=run.message,
        price=run.price,
        move=move,
        checked_at=run.checked_at,
        error=run.error,
    )


@router.get("/weather", response_model=WeatherStatusRead)
async def weather_status(
    service: AssistantService = Depends(get_service),
    _: str = Depends(get_user_id),
) -> WeatherStatusRead:
    return WeatherStatusRead(**service.weather_status())


@router.post("/weather/check", response_model=WeatherCheckRead)
async def check_weather(
    service: AssistantService = Depends(get_service),
    _: str = Depends(get_user_id),
) -> WeatherCheckRead:
    """Run the check now, for the console or a manual test.

    The manual path does not move the daily schedule; it is an inspection, not
    a replacement for the scheduled run.
    """
    try:
        run = await service.check_weather(force=True)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return WeatherCheckRead(
        status=run.status,
        message=run.message,
        conversation_id=run.conversation_id,
        advisories=list(run.advisories),
        checked_at=run.checked_at,
        error=run.error,
    )


@router.get("/memory", response_model=MemoryListRead)
async def list_memory(
    service: AssistantService = Depends(get_service),
    _: str = Depends(get_user_id),
) -> MemoryListRead:
    memory = _memory(service)
    return MemoryListRead(
        files=[
            MemoryFileRead(
                path=file.relpath,
                category=file.category,
                title=file.title,
                entries=file.entries,
                pinned=file.pinned,
                updated=file.updated,
            )
            for file in memory.files()
        ],
        entries=len(memory.entries),
        digest=memory.digest(),
    )


@router.get("/documents/search", response_model=DocumentSearchRead)
async def search_documents(
    q: str = Query(min_length=1, max_length=200),
    limit: int = Query(default=8, ge=1, le=20),
    service: AssistantService = Depends(get_service),
    _: str = Depends(get_user_id),
) -> DocumentSearchRead:
    """Search the local index, which covers the assistant's own files too."""
    try:
        hits = await service.search_documents(q, limit=limit)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except IndexUnavailable as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return DocumentSearchRead(
        query=q,
        hits=[
            DocumentHitRead(
                path=hit.path,
                root=hit.root,
                heading=hit.heading,
                start_line=hit.start_line,
                end_line=hit.end_line,
                snippet=hit.snippet,
                mtime=hit.mtime,
                fresh=hit.fresh,
                also_at=list(hit.also_at),
            )
            for hit in hits
        ],
    )


@router.post("/memory/distill", response_model=DistillRead)
async def distill_memory(
    service: AssistantService = Depends(get_service),
    _: str = Depends(get_user_id),
) -> DistillRead:
    if service.builder is None:
        raise HTTPException(status_code=409, detail="memory is disabled")
    try:
        result = await service.distill()
    except AssistantModelError as exc:
        raise HTTPException(status_code=502, detail=f"model call failed: {exc}") from exc
    return DistillRead(
        conversations=result.conversations,
        facts=result.facts,
        empty=result.empty,
    )


@router.get("/memory/tidy", response_model=MemoryTidyStatusRead)
async def memory_tidy_status(
    service: AssistantService = Depends(get_service),
    _: str = Depends(get_user_id),
) -> MemoryTidyStatusRead:
    """When the merge-and-retire pass runs next, and what it did last time."""
    return MemoryTidyStatusRead(**service.memory_tidy_status())


@router.post("/memory/tidy", response_model=MemoryTidyRunRead)
async def tidy_memory(
    service: AssistantService = Depends(get_service),
    _: str = Depends(get_user_id),
) -> MemoryTidyRunRead:
    """Run the pass now, for the console or a manual test.

    A manual run does not move the daily schedule and leaves no notice, because
    the caller already has the result.
    """
    if service.memory_tidy is None:
        raise HTTPException(status_code=409, detail="memory is disabled")
    try:
        result = await service.tidy_memory()
    except AssistantModelError as exc:
        raise HTTPException(status_code=502, detail=f"model call failed: {exc}") from exc
    return MemoryTidyRunRead(
        status=result.status,
        merges=result.merges,
        retired=result.retired,
        files=list(result.files),
        message=result.message,
        conversation_id=result.conversation_id,
        checked_at=result.checked_at,
        error=result.error,
        rejected=result.rejected,
    )


@router.get("/tasks", response_model=TaskListRead)
async def list_tasks(
    service: AssistantService = Depends(get_service),
    _: str = Depends(get_user_id),
) -> TaskListRead:
    tasks: list[TaskRead] = []
    for task in service.scheduler.tasks:
        state = service.scheduler.state_for(task.id)
        tasks.append(
            TaskRead(
                id=task.id,
                title=task.title,
                schedule=task.schedule,
                prompt=task.prompt,
                enabled=task.enabled,
                webhook=task.webhook,
                next_run=state.get("next_run"),
                last_run=state.get("last_run"),
                last_status=state.get("last_status"),
                last_error=state.get("last_error"),
            )
        )
    return TaskListRead(tasks=tasks, errors=service.scheduler.errors)


@router.get("/tasks/runs", response_model=TaskRunListRead)
async def list_task_runs(
    task_id: str | None = Query(default=None, max_length=64),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=5000),
    service: AssistantService = Depends(get_service),
    _: str = Depends(get_user_id),
) -> TaskRunListRead:
    """Recorded task executions, newest first, optionally for one task."""
    page = service.task_runs(task_id=task_id or None, limit=limit, offset=offset)
    return TaskRunListRead(
        runs=[
            TaskRunRead(
                task_id=run.task_id,
                status=run.status,
                started_at=run.started_at,
                finished_at=run.finished_at,
                conversation_id=run.conversation_id,
                error=run.error,
                delivery_error=run.delivery_error,
            )
            for run in page.runs
        ],
        total=page.total,
        offset=offset,
        limit=limit,
        skipped=page.skipped,
    )


@router.post("/tasks/{task_id}/run", response_model=TaskRunRead)
async def run_task(
    task_id: str,
    service: AssistantService = Depends(get_service),
    _: str = Depends(get_user_id),
) -> TaskRunRead:
    try:
        record = await service.run_task(task_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"unknown task: {task_id}") from exc
    return TaskRunRead(
        task_id=record.task_id,
        status=record.status,
        started_at=record.started_at,
        finished_at=record.finished_at,
        conversation_id=record.conversation_id,
        error=record.error,
        delivery_error=record.delivery_error,
    )
