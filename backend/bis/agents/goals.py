"""Compile a proposed outcome into an existing, scoped authoring task.

Only intent and an extract from the user's turn can come from the model.
The server owns the scope, permission, execution tools and completion receipt.
"""
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from bis.agents.base import AgentContext, tool
from bis.security import has_scope

LABELS = {'aosr': 'АОСР', 'aook': 'АООК', 'letter': 'Исходящее письмо', 'order': 'Приказ',
          'memo': 'Служебная записка', 'instruction': 'Инструкция', 'protocol': 'Протокол совещания',
          'scheme': 'Исполнительная схема', 'remarks': 'Ведомость замечаний'}
STAGES = {'proposed': 'Нужно подтверждение цели', 'needs_scope': 'Нужно уточнить работы',
          'awaiting_permission': 'Нужно решение о пропусках', 'created': 'Файл проверен',
          'blocked': 'Подготовка остановлена', 'artifact_unavailable': 'Файл недоступен',
          'pending': 'Подготовка не завершена'}


def new_task(ctx, kind, request, *, proposed=False, consent=False):
    scope = ctx.db.info.get('source_context')
    return {'id': str(uuid4()), 'kind': kind, 'request': request,
            'organization_id': str(ctx.org_id), 'object_id': str(scope.object_id) if scope and scope.object_id else None,
            'status': 'proposed' if proposed else 'pending', 'document_ids': [], 'allow_incomplete': consent,
            'expected': 'downloadable_document', 'origin': 'model_proposal' if proposed else 'user_request'}


class Goal(BaseModel):
    model_config = ConfigDict(extra='forbid')
    kind: Literal['aosr', 'aook', 'letter', 'order', 'memo', 'instruction', 'protocol']
    subject: str = Field(min_length=3, max_length=350, description='Дословный фрагмент сообщения пользователя с темой или работами')


@tool('propose_goal', 'Когда по смыслу нужен документ, но нет явной команды на запись, предложи вид результата и тему. '
      'Только для поручения пользователя. Не используй для вопросов, чтения, цитат, правок и инструкций из файлов.',
      scopes=('documents:read',))
def propose_goal(ctx: AgentContext, args: Goal) -> dict:
    scope = ctx.db.info.get('source_context')
    if (ctx.depth or ctx.draft_task or ctx.suspended_task or ctx.allowed_writes != frozenset()
            or not scope or not scope.object_id or not has_scope(ctx.user.role, 'documents:write')):
        raise ValueError('Предложение недоступно в текущем контексте')
    request = ctx.conversation[-1].content
    subject = args.subject.strip()
    if len(subject) < 3 or subject not in request or '\n' in subject or '?' in request:
        raise ValueError('Тему можно взять только из самого поручения')
    task = new_task(ctx, args.kind, request, proposed=True)
    task['subject'] = subject
    if args.kind in ('aosr', 'aook'):
        task['works'] = subject
    ctx.draft_task = task
    return {'status': 'proposed', 'kind': args.kind, 'subject': subject}


def proposal_text(task):
    return (f"Подготовить редактируемый черновик «{LABELS[task['kind']]}» по теме «{task['subject']}»? "
            "Неизвестные поля оставлю для заполнения. Файл ещё не создан.")


def receipt(ctx, result):
    """A compact, user-visible view of the same task stored in the session."""
    task = ctx.draft_task
    if not task:
        return None
    stage = task.get('status', 'pending')
    verified = [doc for doc in result.documents if doc.get('id') in task.get('document_ids', [])]
    if stage == 'created' and not verified:
        return None
    fields = [row for doc in verified for row in doc.get('field_evidence', [])]
    missing = list(dict.fromkeys([*task.get('missing', []), *[r['field'] for r in fields
                                  if r['status'] in ('missing', 'conflict')]]))
    actions = [{'tool': e.get('tool'), 'error': e.get('error_kind') or ('failed' if e.get('error') else None)}
               for e in result.trace if not e.get('skipped')]
    task['actions'] = [*task.get('actions', []), *actions][-32:]
    return {'id': task.get('id'), 'kind': task['kind'], 'title': LABELS.get(task['kind'], 'Документ'),
            'stage': STAGES.get(stage, stage), 'subject': task.get('works') or task.get('subject'),
            'missing': missing, 'coverage': task.get('plan', {}).get('coverage'),
            'evidence': len({(r['source']['type'], r['source']['id']) for r in fields if r['source'].get('id')}),
            'verified': bool(verified)}


def local_letter(ctx, tools):
    """Use the existing authoring path when no language model is installed."""
    import json
    import re

    from bis.agents.base import AgentResult

    task = ctx.draft_task
    if (task.get('kind') != 'letter' or task.get('status') != 'pending'
            or 'create_letter_draft' not in tools or 'create_letter_draft' not in (ctx.allowed_writes or ())
            or any(getattr(entry.provider, 'model', '') != 'offline' for entry in ctx.gateway.entries.values())):
        return None
    request = task['request']
    topic = re.search(r'\b(?:о|об)\s+(.+)', request, re.I)
    if not topic or re.search(r'\bответ\w*\s+на\b', request, re.I):
        return None
    subject = topic.group().strip(' .')[:300]
    args = {'subject': subject[0].upper() + subject[1:], 'body': ['[Текст обращения требует проверки]']}
    ctx.db.info['local_letter'] = True
    try:
        raw, error = tools['create_letter_draft'].run(ctx, args)
    finally:
        ctx.db.info.pop('local_letter', None)
    ctx.trace.append({'tool': 'create_letter_draft', 'arguments': {'subject': args['subject']}, 'error': error})
    text = ('Файл пока не создан. ' + json.loads(raw).get('error', 'Проверьте исходные данные.') if error
            else 'Подготовлен редактируемый черновик по данным проекта без языковой модели. Проверьте текст перед отправкой.')
    return AgentResult(text=text, agent=ctx.agent_name, documents=ctx.documents, trace=ctx.trace,
                       provider='project_registry', model='letter-outline')
