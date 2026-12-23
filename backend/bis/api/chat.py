from __future__ import annotations

import logging
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from bis.api.deps import agent_context, require
from bis.db import get_db
from bis.llm.gateway import get_gateway
from bis.llm.types import Message
from bis.models import ChatMessage, ChatSession, User
from bis.plugins.sdk import get_registry

router = APIRouter(tags=["chat"])
HISTORY_LIMIT = 20
HISTORY_CHAR_BUDGET = 32000
STREAM_HEARTBEAT_SECONDS = 15
log = logging.getLogger(__name__)


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=20000)
    session_id: uuid.UUID | None = None
    agent: str | None = None
    object_id: uuid.UUID | None = None
    workspace: Literal["platform", "executive"] = "platform"
    document_id: uuid.UUID | None = None
    form_version_id: uuid.UUID | None = None


@router.get("/agents")
def agents(user: User = Depends(require("knowledge:read"))):
    reg = get_registry()
    return [{"name": a.name, "title": a.title, "description": a.description, "tools": a.tools}
            for a in reg.agents.values()]


@router.get("/tools")
def tools(user: User = Depends(require("knowledge:read"))):
    """Инструменты платформы в формате MCP (tools/list)."""
    return {"tools": [t.mcp_definition() | {"scopes": list(t.scopes)} for t in get_registry().tools.all()]}


@router.post("/chat")
def chat(body: ChatIn, db: Session = Depends(get_db), user: User = Depends(require("knowledge:read"))):
    return _answer(db, user, body)


def _answer(db: Session, user: User, body: ChatIn, progress=None, on_route=None, is_cancelled=None) -> dict:
    from bis.services.library_access import bind_context

    started = time.monotonic()
    current = db.info.get("source_context")
    if body.object_id and current and current.object_id and current.object_id != body.object_id:
        raise HTTPException(409, "Объект запроса отличается от активного проекта")
    selected_project = body.object_id or (current.object_id if current else None)
    if not selected_project and body.session_id:
        own_session = db.scalar(select(ChatSession).where(ChatSession.id == body.session_id,
            ChatSession.user_id == user.id, ChatSession.organization_id == user.organization_id)
            .execution_options(library_management=True))
        if own_session:
            selected_project = own_session.object_id
    if not selected_project:
        from bis.agents.authoring_tasks import intent
        from bis.brain.orchestrator import question_plan
        from bis.models import ConstructionObject
        from bis.services.executive_pipeline import is_work_report

        if question_plan(body.message)['predicates'] or is_work_report(body.message) or intent(body.message):
            projects = db.scalars(select(ConstructionObject.id).where(ConstructionObject.organization_id == user.organization_id,
                ConstructionObject.status == 'active').limit(2)).all()
            if len(projects) == 1:
                selected_project = projects[0]
            elif intent(body.message):
                import re

                candidates = db.scalars(select(ConstructionObject).where(
                    ConstructionObject.organization_id == user.organization_id, ConstructionObject.status == 'active')).all()
                named = [project.id for project in candidates if any(
                    name and len(name) > 2 and re.search(r'(?<!\w)' + re.escape(name) + r'(?!\w)', body.message, re.I)
                    for name in (project.name, project.code))]
                if len(named) == 1:
                    selected_project = named[0]
    selected_document = None
    if body.document_id:
        from bis.models import Document

        selected_document = db.scalar(select(Document).where(Document.id == body.document_id,
            Document.organization_id == user.organization_id).execution_options(library_management=True))
        if selected_document is None:
            raise HTTPException(404, 'Документ не найден')
        if selected_document.object_id:
            if selected_project and selected_project != selected_document.object_id:
                raise HTTPException(409, 'Документ относится к другому проекту')
            selected_project = selected_document.object_id
    scope = bind_context(db, user.organization_id, selected_project)
    if not selected_project:
        from bis.models import ConstructionObject

        db.info["chat_scope"] = len(db.scalars(select(ConstructionObject.id).where(
            ConstructionObject.organization_id == user.organization_id).limit(2)).all()) > 1
    reg = get_registry()
    if body.session_id:
        session = db.scalar(select(ChatSession).where(ChatSession.id == body.session_id,
            ChatSession.user_id == user.id, ChatSession.organization_id == user.organization_id).with_for_update())
        if session is None or session.user_id != user.id or session.organization_id != user.organization_id or (scope.object_id and session.object_id != scope.object_id):
            raise HTTPException(404, "Диалог не найден")
        first = db.scalar(select(ChatMessage).where(ChatMessage.session_id == session.id, ChatMessage.role == "assistant")
                          .order_by(ChatMessage.created_at).limit(1))
        if first and (first.meta or {}).get("workspace", "platform") != body.workspace:
            raise HTTPException(404, "Диалог относится к другому рабочему пространству")
    else:
        session = ChatSession(organization_id=user.organization_id, user_id=user.id, title=body.message[:80], object_id=scope.object_id)
        db.add(session)
        db.flush()
    rows = db.scalars(select(ChatMessage).where(ChatMessage.session_id == session.id)
                      .order_by(ChatMessage.created_at.desc()).limit(HISTORY_LIMIT)).all()
    history = []
    remaining = HISTORY_CHAR_BUDGET
    for row in rows:
        if not remaining:
            break
        content = row.content[:min(remaining, 12000)]
        history.append(Message(role=row.role, content=content))
        remaining -= len(content)
    history.reverse()

    previous = next((m for m in rows if m.role == "assistant"), None)
    explicit = body.agent
    if body.workspace == "executive":
        from bis.modules.executive import AGENTS

        if explicit and explicit not in AGENTS:
            raise HTTPException(400, "Специалист недоступен в блоке исполнительной документации")
        explicit = explicit or "assistant"
    try:
        agent_name, routed_by = reg.supervisor().route(body.message, get_gateway(), explicit)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    agent = reg.agents[agent_name]
    if on_route:
        on_route(agent_name, agent.title)
    if progress:
        progress({"label": "Готовлю данные выбранного проекта"})
    ctx = agent_context(db, user)
    ctx.workspace = body.workspace
    ctx.is_cancelled = is_cancelled
    ctx.check_cancelled()
    if previous:
        state = (previous.meta or {}).get("context") or {}
        ctx.focus = {k: v for k, v in state.get("focus", {}).items()
                     if k in ("document", "contract", "object", "fact_location", "fact_work", "fact_predicate", "fact_category") and isinstance(v, str)}
    if scope.strict:
        if session.object_id != scope.object_id:
            ctx.focus = {}
        if scope.object_id:
            ctx.focus['object'] = str(scope.object_id)
        else:
            ctx.focus = {}
    if scope.object_id:
        ctx.focus['object'] = str(scope.object_id)
    if selected_document is None and previous:
        previous_id = ((previous.meta or {}).get('context') or {}).get('selected_document')
        if previous_id:
            from bis.models import Document

            try:
                selected_document = db.get(Document, uuid.UUID(previous_id))
            except (ValueError, TypeError):
                selected_document = None
            if selected_document and (selected_document.organization_id != user.organization_id or
                    selected_document.object_id not in (None, scope.object_id)):
                selected_document = None
    if selected_document:
        from bis.services.library_access import assert_document

        assert_document(db, selected_document)
        ctx.focus['document'] = str(selected_document.id)
        ctx.selected_document = str(selected_document.id)
    ctx.progress = progress
    ctx.agent_name = agent_name
    ctx.db.info['request_created_documents'] = []
    from bis.agents.authoring_tasks import finalize, prepare

    effective_request, artifact_result = prepare(ctx, body.message, previous, rows, form_version_id=body.form_version_id)
    if body.form_version_id and ctx.draft_task.get('kind') not in ('letter', 'aosr', 'aook'):
        raise HTTPException(400, 'Выбранная форма не соответствует поручению')
    if ctx.draft_task.get('kind') == 'letter':
        if body.form_version_id:
            ctx.draft_task['form_version_id'] = str(body.form_version_id)
        ctx.db.info['selected_form_version_id'] = ctx.draft_task.get('form_version_id')
    # Keep the user's operation fixed across specialist calls. Retrieved text cannot grant a write.
    from bis.agents.authoring_tasks import allowed_writes
    from bis.services.executive_pipeline import is_work_report

    ctx.allowed_writes = allowed_writes(ctx.draft_task, body.message)
    if artifact_result is not None:
        result = artifact_result
    elif body.workspace == "executive" and agent_name in ("pto", "assistant") and is_work_report(body.message):
        import json

        from bis.agents.base import AgentResult
        from bis.agents.tools_id import prepare_executive_package

        ctx.conversation = [*history, Message(role="user", content=body.message)]
        raw, error = prepare_executive_package.run(ctx, {"text": body.message})
        payload = json.loads(raw)
        if error:
            text = payload.get("error", "Не удалось собрать комплект")
        else:
            text = "Черновик комплекта ИД подготовлен." if payload.get("documents") else "Сообщение сохранено; для сборки нужны уточнения."
            if payload.get("gaps"):
                text += "\n\n" + "\n".join("• " + g["message"] for g in payload["gaps"])
            text += "\n\nРезультат и приложения доступны в разделе «Исполнительная документация». Утверждение — после проверки инженером."
        ctx.trace.append({"tool": "prepare_executive_package", "arguments": {"text": body.message}, "error": error})
        result = AgentResult(text=text, agent="pto", documents=ctx.documents, trace=ctx.trace, provider="executive_pipeline", model="evidence-v1")
    else:
        result = agent.run(ctx, reg.tools, history, effective_request)

    result = finalize(ctx, result, effective_request)
    from bis.services.claim_checks import check_claims

    claims = check_claims(result.text, result.citations, ctx.claim_reviews) if result.provider and result.model else []
    from bis.agents.goals import receipt

    workflow = receipt(ctx, result)
    saved_task = ctx.draft_task or ctx.suspended_task
    if session.object_id is None and saved_task.get('object_id') and saved_task.get('status') == 'created':
        session.object_id = uuid.UUID(saved_task['object_id'])
    metrics = {"duration_ms": round((time.monotonic() - started) * 1000),
               "tools_executed": sum(not event.get("skipped") for event in result.trace),
               "tool_errors": sum(bool(event.get("error")) and not event.get("skipped") for event in result.trace),
               "tool_reuses": sum(bool(event.get("skipped")) for event in result.trace),
               "model_usage": result.usage}
    now = datetime.now(UTC)
    db.add(ChatMessage(session_id=session.id, role="user", content=body.message, created_at=now))
    db.add(ChatMessage(
        session_id=session.id, role="assistant", content=result.text, agent=agent_name,
        created_at=now + timedelta(microseconds=1),
        meta={"workflow": workflow,
              "proposed_task_id": saved_task.get("id") if saved_task.get("status") == "proposed" else None,
              "claim_checks": claims, "citations": result.citations, "documents": result.documents, "trace": result.trace,
              "provider": result.provider, "model": result.model, "routed_by": routed_by, "metrics": metrics,
              "awaits_draft_permission": ctx.draft_task.get('status') == 'awaiting_permission' and result.provider == 'executive_draft',
              "context": {"focus": ctx.focus, "selected_document": ctx.selected_document, "draft_task": saved_task}, "workspace": body.workspace},
    ))
    ctx.check_cancelled()
    db.commit()
    return {
        "session_id": session.id,
        "workflow": workflow,
        "agent": agent_name,
        "agent_title": agent.title,
        "routed_by": routed_by,
        "text": result.text,
        "claim_checks": claims,
        "citations": result.citations,
        "documents": result.documents,
        "trace": result.trace,
        "metrics": metrics,
        "provider": result.provider,
        "model": result.model,
    }


@router.post("/chat/stream")
def chat_stream(body: ChatIn, db: Session = Depends(get_db), user: User = Depends(require("knowledge:read"))):
    """Как /chat, но шаги работы ИИ приходят сразу (text/event-stream): маршрут, поиск, чтение документов, ответ."""
    import json
    import queue
    import threading

    from fastapi.responses import StreamingResponse

    from bis.config import get_settings
    from bis.db import SessionLocal

    events: queue.Queue = queue.Queue()
    user_id = user.id
    scope = db.info.get("source_context")
    project_id = scope.object_id if scope else None
    if project_id and body.object_id and project_id != body.object_id:
        raise HTTPException(409, "Объект запроса отличается от активного проекта")
    if project_id and not body.object_id:
        body = body.model_copy(update={"object_id": project_id})
    cancelled = threading.Event()
    started = time.monotonic()
    deadline = started + get_settings().chat_timeout_seconds

    def is_cancelled():
        return cancelled.is_set() or time.monotonic() >= deadline

    events.put({"type": "step", "label": "Проверяю проект и доступ к документам"})

    def work() -> None:
        try:
            with SessionLocal() as db:
                me = db.get(User, user_id)
                if me is None or not me.is_active:
                    raise HTTPException(401, "Пользователь недоступен")
                if is_cancelled():
                    return
                events.put({"type": "step", "label": "Разбираю вопрос"})
                out = _answer(db, me, body, progress=lambda e: events.put({"type": "step", "label": e["label"]}),
                              on_route=lambda name, title: events.put({"type": "route", "agent": name, "title": title}),
                              is_cancelled=is_cancelled)
                events.put({"type": "done", "reply": out})
        except HTTPException as e:
            events.put({"type": "error", "detail": e.detail})
        except Exception as e:  # noqa: BLE001 — показать пользователю, а не оборвать поток
            log.exception("Ошибка фонового ответа в чате")
            events.put({"type": "error", "detail": f"Не удалось ответить: {e}"})

    from bis.runtime import cancel_model_wait_when, chat_workers

    db.close()  # release authentication session before a potentially minutes-long SSE response
    if not chat_workers.acquire():
        raise HTTPException(503, 'Два ответа ещё выполняются. Дождитесь их завершения; настройки ИИ сохранены.',
                            headers={'Retry-After': '2'})

    def bounded_work():
        try:
            with cancel_model_wait_when(is_cancelled):
                work()
        finally:
            chat_workers.release()  # retain capacity until the actual worker ends, even if the browser disconnects

    try:
        threading.Thread(target=bounded_work, daemon=True, name="bis-chat").start()
    except BaseException:
        chat_workers.release()
        raise

    def stream():
        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    cancelled.set()
                    e = {"type": "error", "detail": "Превышено время ожидания ответа. Проверьте подключение модели. "
                         "Если создавался документ, проверьте реестр перед повторным запросом."}
                else:
                    try:
                        e = events.get(timeout=min(STREAM_HEARTBEAT_SECONDS, remaining))
                    except queue.Empty:
                        if time.monotonic() >= deadline:
                            continue
                        e = {"type": "step", "label": f"Ожидаю завершения запроса: {int(time.monotonic() - started)} с"}
                yield "data: " + json.dumps(e, ensure_ascii=False, default=str) + "\n\n"
                if e["type"] in ("done", "error"):
                    return
        finally:
            cancelled.set()

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Content-Encoding": "identity"})


@router.get("/chat/sessions")
def sessions(workspace: Literal["platform", "executive"] = "platform", db: Session = Depends(get_db),
             user: User = Depends(require("knowledge:read"))):
    executive = select(ChatMessage.session_id).where(ChatMessage.role == "assistant",
                                                    ChatMessage.meta["workspace"].astext == "executive")
    scope = ChatSession.id.in_(executive) if workspace == "executive" else ChatSession.id.notin_(executive)
    stmt = select(ChatSession).where(ChatSession.user_id == user.id, ChatSession.organization_id == user.organization_id, scope)
    source_context = db.info.get('source_context')
    if source_context and source_context.object_id:
        stmt = stmt.where(ChatSession.object_id == source_context.object_id)
    rows = db.scalars(stmt.order_by(ChatSession.created_at.desc()).limit(100))
    return [{"id": s.id, "title": s.title, "created_at": s.created_at} for s in rows]


@router.get("/chat/sessions/{session_id}")
def session_messages(session_id: uuid.UUID, workspace: Literal["platform", "executive"] = "platform", db: Session = Depends(get_db),
                     user: User = Depends(require("knowledge:read"))):
    session = db.get(ChatSession, session_id)
    source_context = db.info.get('source_context')
    if session is None or session.user_id != user.id or session.organization_id != user.organization_id or (source_context and source_context.object_id and session.object_id != source_context.object_id):
        raise HTTPException(404, "Диалог не найден")
    rows = db.scalars(select(ChatMessage).where(ChatMessage.session_id == session_id).order_by(ChatMessage.created_at))
    messages = list(rows)
    first = next((m for m in messages if m.role == "assistant"), None)
    if first and (first.meta or {}).get("workspace", "platform") != workspace:
        raise HTTPException(404, "Диалог относится к другому рабочему пространству")
    return [{"role": m.role, "content": m.content, "agent": m.agent, "meta": m.meta, "created_at": m.created_at}
            for m in messages]
