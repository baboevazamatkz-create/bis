"""Use the existing fact investigator and document writers for a requested draft.

A request for an act is not a production report and never publishes work facts.
"""
import re
from datetime import date

from sqlalchemy import select

from bis.agents.base import AgentResult
from bis.agents.resolve import obj_row
from bis.documents.aook import AOOKData
from bis.documents.aosr import AOSRData
from bis.documents.common import Party
from bis.models import Document, KnowledgeChunk, KnowledgeSource
from bis.models.facts import FactDecision, FactSnapshot, ProjectFact
from bis.security import has_scope
from bis.services import documents, exec_docs, project_facts
from bis.services.executive_pipeline import _LOC, norm
from bis.services.library_access import bind_context

KINDS = {'aosr': 'АОСР', 'aook': 'АООК'}
PREDICATES = ('project_ref', 'work_start', 'work_end', 'material')
WORK_PREFIX = re.compile(
    r'^.*?(?:аоср|аоок|акт\w*\s+(?:освидетельствования\s+)?(?:скрытых\s+работ|ответственных\s+конструкций))'
    r'(?:\s+по\s+(?:(?:загруженным|имеющимся|исходным)\s+)?документам)?'
    r'[\s,:–—-]*(?:(?:на|для|по)\s+)?', re.I | re.S)


def _signature(ctx, project_id):
    docs = project_facts.source_documents(ctx, project_id).with_only_columns(
        Document.id, Document.file_key, Document.updated_at, Document.status)
    decisions = select(FactDecision.id).where(FactDecision.organization_id == ctx.org_id,
                                               FactDecision.object_id == project_id)
    indexes = select(KnowledgeSource.id, KnowledgeSource.status).where(
        KnowledgeSource.organization_id == ctx.org_id,
        KnowledgeSource.document_id.in_(docs.with_only_columns(Document.id)))
    snapshots = select(FactSnapshot.id, FactSnapshot.state).where(
        FactSnapshot.organization_id == ctx.org_id, FactSnapshot.object_id == project_id,
        FactSnapshot.state.in_(['active', 'partial', 'unread', 'stale']))
    return project_facts.digest(['drawing-context-v1', project_facts.extractor_signature(ctx),
                                 ctx.db.execute(indexes.order_by(KnowledgeSource.id)).all(),
                                 ctx.db.execute(snapshots.order_by(FactSnapshot.id)).all(),
                                 ctx.db.execute(docs.order_by(Document.id)).all(),
                                 ctx.db.scalars(decisions.order_by(FactDecision.id)).all()])


def _matches(works, text):
    words = [word[:max(4, len(word) - 2)] for word in re.findall(r'[а-яёa-z0-9-]{4,}', norm(works))]
    return bool(words) and all(re.search(r'\b' + re.escape(word), norm(text)) for word in words)


_REFERENCE = re.compile(r'^(?:шифр\s+)?рд\s*:', re.I)
_WITHDRAWN = re.compile(
    r'\b(?:отмен\w*|замен[её]н\w*|аннулир\w*|утратил\w*|исключ[её]н\w*|недействител\w*|'
    r'не\s+(?:примен\w*|использ\w*|действ\w*|предусмотр\w*))\b', re.I)


def _drawing_context(ctx, project_id, facts, works):
    """Read only the chunks that supplied drawing references, in one scoped query."""
    ids = [f['id'] for f in facts if f['predicate'] == 'project_ref' and f['document_id']]
    if not ids:
        return {}
    stmt = (project_facts.current_query(ctx, project_id)
        .join_from(ProjectFact, KnowledgeChunk, ProjectFact.chunk_id == KnowledgeChunk.id)
        .join_from(KnowledgeChunk, KnowledgeSource, KnowledgeChunk.source_id == KnowledgeSource.id)
        .where(ProjectFact.id.in_(ids), FactSnapshot.kind == 'project_doc',
               KnowledgeChunk.organization_id == ctx.org_id, KnowledgeSource.organization_id == ctx.org_id,
               KnowledgeSource.document_id == FactSnapshot.document_id, KnowledgeSource.status == 'active',
               KnowledgeChunk.page.is_not_distinct_from(ProjectFact.page))
        .with_only_columns(ProjectFact.id, ProjectFact.quote, KnowledgeChunk.content))
    matched = {}
    for identifier, quote, content in ctx.db.execute(stmt):
        lines = content.splitlines()
        positions = [i for i, line in enumerate(lines) if line.strip() == quote.strip()]
        if len(positions) != 1:
            continue
        i = positions[0]
        # Use one labelled row or its immediate heading. A mention in the value
        # or the filename is not evidence for the work to which the sheet belongs.
        if i and _REFERENCE.match(lines[i].strip()):
            heading, excerpt = lines[i - 1], '\n'.join(lines[i - 1:i + 1])
        else:
            parts = re.split(r'[;|]', lines[i])
            if len(parts) != 2 or not _REFERENCE.match(parts[1].strip()):
                continue
            heading, excerpt = parts[0], lines[i]
        heading = re.sub(r'^(?:вид работ|работ[аы])\s*:\s*', '', norm(heading)).rstrip(' .:')
        if heading == norm(works).rstrip(' .:'):
            # A withdrawal may appear outside the quoted row. Withhold the
            # reference when the scope of a warning in this chunk is unclear.
            matched[str(identifier)] = (excerpt, bool(_WITHDRAWN.search(content)))
    return matched


def _collect(ctx, obj, works, location):
    from bis.brain.orchestrator import investigate

    criteria = {'predicates': PREDICATES, 'category': None, 'location': location, 'work_key': '',
                'source_kinds': ['project_doc', 'work_journal'],
                'steps': ['Проверить документы проекта', 'Сверить основания и подготовить черновик']}
    result = investigate(ctx, works, obj.id, plan=criteria)
    ids = {fact['document_id'] for fact in result['facts'] if fact['document_id']}
    kinds = {str(identifier): kind for identifier, kind in ctx.db.execute(
        select(Document.id, Document.kind).where(Document.organization_id == ctx.org_id,
                                                  Document.object_id == obj.id, Document.id.in_(ids)))}
    conflicting_ids = {fact['id'] for conflict in result['conflicts'] if conflict['state'] == 'open'
                       for fact in conflict['facts']}
    drawing_quotes = _drawing_context(ctx, obj.id, result['facts'], works)
    rejected, evidence = set(), {}
    for fact in result['facts']:
        field = fact['predicate']
        if field not in PREDICATES or not fact['document_id']:
            continue
        if field == 'project_ref':
            if kinds.get(fact['document_id']) != 'project_doc' or fact['id'] not in drawing_quotes:
                continue
            excerpt, warning = drawing_quotes[fact['id']]
            if warning:
                rejected.add(field)
                continue
            fact = {**fact, 'quote': excerpt}
        elif not (location and kinds.get(fact['document_id']) == 'work_journal' and fact['category'] == 'actual'
                  and _matches(works, fact['quote'])):
            continue
        if field in ('work_start', 'work_end') and not date.min < date.fromisoformat(fact['value']) <= date.today():
            continue
        if fact['id'] in conflicting_ids or fact['state'] != 'active':
            rejected.add(field)
        else:
            evidence.setdefault(field, []).append(fact)
    plan, used, gaps = {}, [], []
    for field in PREDICATES:
        candidates = evidence.get(field, [])
        values = sorted({fact['value'] for fact in candidates})
        if field in rejected:
            gaps.append((field, 'Основание содержит конфликт или ещё не подтверждено: ' + project_facts.LABELS[field]))
        elif len(values) == 1:
            plan[field] = values[0]
            used.extend(candidates)
        elif len(values) > 1:
            gaps.append((field, 'Источники расходятся: ' + ', '.join(values[:5])))
    if plan.get('work_start') and plan.get('work_end') and plan['work_start'] > plan['work_end']:
        gaps.append(('period', 'Подтверждённые источники содержат несовместимые даты работ'))
        plan.pop('work_start')
        plan.pop('work_end')
        used = [fact for fact in used if fact['predicate'] not in ('work_start', 'work_end')]
    if any(result['coverage'][key] for key in ('remaining', 'failed', 'truncated_facts')):
        gaps.append(('coverage', 'Часть подходящих источников ещё не проверена'))
    for key, reason in (('unread', 'Не прочитан'), ('partial', 'Частично прочитан')):
        for source in result['coverage'][key]:
            gaps.append(('coverage', reason + ' источник «' + source['title'] + '». Нужна проверка оригинала.'))
    return {'fields': plan, 'evidence': used, 'gaps': gaps, 'remaining': result['coverage']['remaining'],
            'investigation_id': result['id'], 'coverage': result['coverage'], 'steps': criteria['steps']}


def run(ctx, user_text):
    task = ctx.draft_task
    kind = task['kind']
    label = KINDS[kind]

    def result(text):
        return AgentResult(text=text, agent=ctx.agent_name, citations=ctx.citations, trace=ctx.trace,
                           provider='executive_draft', model='scoped-facts')

    if not has_scope(ctx.user.role, 'documents:write'):
        task['status'] = 'blocked'
        return result('Недостаточно прав для создания черновика.')
    scope = ctx.db.info.get('source_context')
    if not scope or not scope.object_id:
        task['status'] = 'blocked'
        return result('Выберите проект в верхней панели и откройте поручение в выбранном проекте.')
    from bis.agents.authoring_tasks import AFFIRM, PARTIAL

    request = task['request']
    raw_work = WORK_PREFIX.sub('', request)
    consent = PARTIAL.search(raw_work)
    if consent:
        raw_work = raw_work[:consent.start()]
    raw_work = re.sub(r'\s+по\s+(?:загруженным|имеющимся|исходным)\s+документам[ .,!?]*$', '', raw_work, flags=re.I)
    works = task.get('works') or raw_work.strip(' ,:;.?!')
    if not works or works == request:
        if (user_text != request and not PARTIAL.search(user_text)
                and not AFFIRM.fullmatch(user_text.strip()) and '?' not in user_text):
            works = user_text.strip(' .!?')
        else:
            task['status'] = 'needs_scope'
            return result(f'Укажите работы для {label}.')
    task['works'] = works
    obj = obj_row(ctx, str(scope.object_id))
    place = _LOC.search(works)
    location = place[0] if place else None
    signature = _signature(ctx, obj.id)
    if (task.get('source_signature') != signature
            or (task.get('allow_incomplete') and task.get('plan', {}).get('remaining'))):
        task['plan'] = _collect(ctx, obj, works, location)
        task['source_signature'] = _signature(ctx, obj.id)
    prepared = task['plan']
    from bis.brain.orchestrator import cite

    refs = [cite(ctx, fact) for fact in prepared['evidence']]
    for citation in ctx.citations:
        citation['used'] = True
    if not task.get('allow_incomplete'):
        task['status'] = 'awaiting_permission'
        sources = (' Найдены основания ' + ' '.join(dict.fromkeys(refs)) + '.') if refs else ''
        return result(f'Факт выполнения работ требует проверки.{sources} Создать редактируемый черновик {label} с пропусками?')
    fields = prepared['fields']
    if ctx.progress:
        ctx.progress({'label': f'Сохраняю черновик {label}'})
    p = documents.object_participants(ctx.db, ctx.org_id, obj.id, for_act=True)
    data = (AOSRData if kind == 'aosr' else AOOKData)(
        **({'permit': None} if kind == 'aook' else {}),
        # The legacy renderer defaults an absent performer to the builder. An act request
        # cannot establish who did the work or whether our organization is the contractor.
        object_name=p['object_name'], developer=p['developer'] or Party(name=''),
        builder=p['builder'] if p['party_ids'].get('builder') else Party(name=''),
        designer=p['designer'], performer=p['performer'] or Party(name=''), representatives=p['representatives'],
        other_representatives=p['other_representatives'], works=works, project_docs=fields.get('project_ref', ''),
        work_start=fields.get('work_start'), work_end=fields.get('work_end'),
        materials=[fields['material']] if fields.get('material') else [],
        additional_info='Факт выполнения работ требует проверки. Неустановленные сведения оставлены для заполнения.')
    # Keep the source binding and the existing template policy through the real writer.
    bind_context(ctx.db, ctx.org_id, obj.id)
    writer = documents.create_aosr if kind == 'aosr' else exec_docs.create_aook
    try:
        ctx.db.info['library_form_format'] = 'docx'
        if task.get('form_version_id'):
            ctx.db.info['library_form_id'] = task['form_version_id']
        with ctx.db.begin_nested():
            doc = writer(ctx.db, ctx.storage, org_id=ctx.org_id, data=data,
                         created_by=f'agent:{ctx.agent_name}', object_id=obj.id)
    except (LookupError, ValueError, OSError) as exc:
        task['status'] = 'blocked'
        task['last_error'] = str(exc)
        return result('Файл пока не создан. ' + str(exc))
    finally:
        ctx.db.info.pop('library_form_id', None)
        ctx.db.info.pop('library_form_format', None)
    party_gaps = [(role, message) for role, message in (
        ('developer', 'Уточните застройщика (заказчика) в структуре проекта.'),
        ('performer', 'Уточните исполнителя этих работ. Подрядчик и исполнитель могут различаться.'))
        if not p['party_ids'].get(role)]
    doc.issues = [*(doc.issues or []), {'field': 'completion', 'level': 'error',
                 'message': 'Факт выполнения работ требует проверки.'},
                 *({'field': field, 'level': 'error', 'message': message} for field, message in [*party_gaps, *prepared['gaps']])]
    from bis.documents.templates import default_template
    from bis.services.source_values import aosr_evidence

    renderer = 'library' if doc.data.get('library_form') else (
        'organization' if default_template(ctx.db, ctx.org_id, kind) else 'builtin')
    doc.data = {**doc.data, 'act_renderer': renderer, 'authoring_facts': prepared['evidence'],
                'investigation_id': prepared['investigation_id'], 'reading_coverage': prepared['coverage'],
                'field_evidence': aosr_evidence(obj, data, form=doc.data.get('library_form'),
                                                participants=p, facts=prepared['evidence'])}
    task['missing'] = list(dict.fromkeys(issue.get('field') for issue in doc.issues if issue.get('field')))
    task.pop('last_error', None)
    gaps = list(dict.fromkeys(issue['message'] for issue in doc.issues))
    return result(f'Черновик {label} сохранён, файл доступен ниже.\n\n' +
                  '\n'.join('• ' + item for item in gaps[:10]))


def review_question(ctx, task, message):
    """Inspect the active act without granting permission to create or change anything."""
    from bis.agents.authoring_tasks import verified_document
    from bis.documents.aosr import REPRESENTATIVE_ROLES
    from bis.services.executive_pipeline import validate_sources

    if not (task.get('kind') in KINDS and task.get('status') == 'created' and len(task['document_ids']) == 1):
        return None
    signers = re.search(r'\bкто\b.*подпис|кто\s+подписант|чьи\s+подписи', message, re.I)
    gaps = re.search(r'комплектност|чего\s+(?:ещ[её]\s+)?не\s*хватает|что.*не\s*хватает|что.*не\s*доста[её]т', message, re.I)
    if not (signers or gaps) or not has_scope(ctx.user.role, 'documents:read'):
        return None
    if ctx.selected_document and ctx.selected_document not in task['document_ids']:
        return None
    doc = verified_document(ctx, task['document_ids'][0], task)
    if not doc or not doc.object_id:
        return 'Файл акта недоступен для проверки.'
    lines = [f'{doc.title}. Проверка по выбранному проекту.']
    if signers and has_scope(ctx.user.role, 'registry:read'):
        as_of = doc.date or date.today()
        parties = documents.object_participants(ctx.db, ctx.org_id, doc.object_id, as_of, for_act=True)
        lines.append(f'Назначения по реестру на {as_of:%d.%m.%Y}. Сверьте полномочия с оригиналами приказов.')
        for role, spec in REPRESENTATIVE_ROLES.items():
            representative = parties['representatives'].get(role)
            if representative:
                value = ', '.join(filter(None, [representative.position, representative.full_name,
                                                representative.organization, representative.order]))
            elif role in parties['ambiguous_representative_roles']:
                value = 'несколько действующих назначений, требуется выбор'
            elif spec['required']:
                value = 'полномочия не подтверждены'
            else:
                continue
            lines.append(f"• {spec['title']} — {value}")
        if (doc.data or {}).get('representatives', {}) != {
                role: person.model_dump() for role, person in parties['representatives'].items()}:
            lines.append('Состав представителей отличается от черновика. Нужна повторная проверка.')
    if gaps:
        lines.append('Проверка ограничена текущим актом и реестром ИД. Непрочитанные документы могут содержать недостающие сведения.')
        issues = [*(doc.issues or []), *exec_docs.id_registry(ctx.db, ctx.org_id, doc.object_id)['issues']]
        lines.extend('• ' + text for text in dict.fromkeys(i['message'] for i in issues))
        if task.get('source_signature') and task['source_signature'] != _signature(ctx, doc.object_id):
            lines.append('После подготовки акта изменились источники. Сверьте комплект заново.')
        try:
            validate_sources(ctx.db, ctx.storage, doc)
        except (ValueError, OSError):
            lines.append('Не удалось подтвердить актуальность оснований или формы. Требуется повторная сборка.')
    return '\n'.join(lines)


def revise(ctx, text):
    """Accept explicit, unambiguous corrections from the user's turn only."""
    import uuid
    from datetime import datetime

    from bis.agents.authoring_tasks import draft_reference, verified_document

    task = ctx.draft_task

    def reply(message, doc=None):
        return AgentResult(text=message, agent=ctx.agent_name, provider='artifact_ledger', model='act-revision',
                           documents=[draft_reference(doc)] if doc else [])

    if not has_scope(ctx.user.role, 'documents:write') or len(task['document_ids']) != 1:
        return reply('Для правки нужен один доступный черновик и права на изменение.')
    ref = task['document_ids'][0]
    if ctx.selected_document and ctx.selected_document != ref:
        return reply('Открыт другой документ. Правка не применена.')
    pattern = (r'\s*(?:(?:исправь|исправьте|измени|измените|поменяй|поменяйте|добавь|добавьте)\s+)?'
               r'(?:дат[ау]\s+)?(начал[оа]|окончани[ея])(?:\s+работ)?\s*(?:на|—|:|-)?\s*(\d{2}\.\d{2}\.\d{4})[. !]*')
    matched = re.fullmatch(pattern, text, re.I)
    if not matched:
        task['awaits_date'] = bool(re.search('дат', text, re.I))
        return reply('Акт не изменён. Укажите отдельно дату начала или окончания работ, например «Дата начала работ 15.04.2025».')
    try:
        value = datetime.strptime(matched[2], '%d.%m.%Y').date()
    except ValueError:
        return reply('Такой календарной даты нет. Акт не изменён.')
    field = 'work_start' if matched[1].casefold().startswith('начал') else 'work_end'
    with ctx.db.begin_nested() as transaction:
        locked = ctx.db.scalar(select(Document).where(Document.organization_id == ctx.org_id,
            Document.id == uuid.UUID(ref), Document.object_id == uuid.UUID(task['object_id']))
            .with_for_update().execution_options(populate_existing=True))
        if not locked or not verified_document(ctx, ref, task):
            return reply('Исходная версия акта недоступна. Акт не изменён.')
        try:
            changed = documents.revise_act_dates(ctx.db, ctx.storage, locked, {field: value}, ctx.user.id)
            if not verified_document(ctx, ref, task):
                raise ValueError('Не удалось проверить новую версию файла.')
        except (ValueError, LookupError, OSError) as exc:
            transaction.rollback()
            return reply(f'Акт не изменён. {exc}')
    task.pop('awaits_date', None)
    task['missing'] = list(dict.fromkeys(i['field'] for i in locked.issues))
    return reply('Дата исправлена в том же черновике. Журнал работ не менялся.' if changed
                 else 'Эта дата уже указана. Сохранён прежний файл.', locked)
