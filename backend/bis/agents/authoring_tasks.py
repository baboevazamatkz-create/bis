"""Task memory and an artifact ledger: a draft request survives 'yes' and 'where is the file'."""
import io
import re
import uuid
from zipfile import BadZipFile, ZipFile

from lxml.etree import XMLSyntaxError

from bis.agents.base import ASK_ACT, AgentResult, claims_action, requests_write
from bis.models import Document
from bis.services.library_access import assert_document

DECLINE = re.compile(r'^\s*(?:нет\b|отмена\b|отмени\b|стоп\b|(?:пока\s+)?не\s+(?:создавай|создайте|подготавливай|оформляй|надо|нужно)\b)', re.I)
AFFIRM = re.compile(r'^(?:да|сделай|создай|подтверждаю|согласен|можно)[.! ]*$', re.I)
PARTIAL = re.compile(r'из\s+того,?\s+что\s+есть|(?:оставь|оставьте)\s+.*(?:пуст|пропуск)|(?:допускаю|согласен.{0,15}|создай.{0,25})\s+неполн|сам[аи]?\s+допиш', re.I)
EXECUTIVE = {
    'aosr': re.compile(r'\bаоср\b|акт\w*\s+(?:освидетельствования\s+)?скрытых\s+работ', re.I),
    'aook': re.compile(r'\bаоок\b|акт\w*\s+(?:освидетельствования\s+)?ответственных\s+конструкций', re.I),
}
CONTINUE = re.compile(r'^(да[.! ]*$|сделай[.! ]*$|созда[йт].*(?:из того|что есть)|.*(?:где|покажи|скачай|пришли|дай).*(?:файл|черновик|письм)|(?:продолж|додел|оформ|остальн|используй|по нашей форме))', re.I)
EDIT = re.compile(r'^\s*(?:добавь|добавьте|поменяй|поменяйте|исправь|исправьте|измени|измените|оформи\s+нормально)\b', re.I)
ORGANIZATION_FORM = re.compile(r'\bпо\s+(?:(?:нашей|нашему|утвержд[её]нной|утвержд[её]нному)\s+)*(?:форме|бланку|шаблону)\b', re.I)
CUSTOMER = re.compile(r'\bзаказчик(?:у|а|ом|е|ам|ов|ами|ах)?\b', re.I)


INCOMING = re.compile(r'^\s*(?:пожалуйста,?\s+)?(?:обработай(?:те)?|зарегистрируй(?:те)?)\s+входящ\w*\s+письм', re.I)


def read_only(text):
    # Neither a quoted imperative nor a request for advice grants permission to write.
    if '?' in text or DECLINE.search(text):
        return True
    action = ASK_ACT.search(text)
    if action:
        lead = text[:action.start()].strip()
        if lead and not re.fullmatch(r'(?:(?:пожалуйста|бис|bis|да|теперь|тогда|срочно|прошу)[,!. ]*)+', lead, re.I):
            return True
    return False


def intent(text):
    if read_only(text) or INCOMING.match(text):
        return None
    if re.search(r'\bответь\s+на\s+(?:письмо|претензию)\b', text, re.I):
        return 'letter'
    if not requests_write(text):
        return None
    from bis.services.document_authoring import TYPES

    task_text = text[ASK_ACT.search(text).end():]
    target = re.split(r'\b(?:на основании|на основе|используя)\b', task_text, maxsplit=1, flags=re.I)[0]
    typed_targets = {**EXECUTIVE, 'letter': re.compile(r'уведомлени\w*', re.I),
                     'scheme': re.compile(r'исполнительн\w+\s+схем', re.I),
                     'remarks': re.compile(r'ведомост\w*\s+замечан', re.I)}
    candidates = [(match.start(), kind) for kind, pattern in typed_targets.items() if (match := pattern.search(target))]
    for kind, words in TYPES.items():
        match = re.search(r'\b(?:' + '|'.join(re.escape(word) for word in words) + ')', target, re.I)
        if match:
            candidates.append((match.start(), kind))
    if candidates:
        return min(candidates)[1]
    return 'administrative' if re.search(r'записк|регламент|положени|инструкц|документ|акт\s+осмотра', task_text, re.I) else None


def prepare(ctx, user_text, previous, rows, form_version_id=None):
    state = dict(((previous.meta or {}).get('context') or {}).get('draft_task') or {}) if previous else {}
    scope = ctx.db.info.get('source_context')
    project = str(scope.object_id) if scope and scope.object_id else None
    incompatible_state = state and (state.get('organization_id') != str(ctx.org_id) or state.get('object_id') != project)
    if incompatible_state:
        state = {}
    kind = intent(user_text)
    if state and not kind and not (DECLINE.search(user_text) or EDIT.search(user_text)):
        from bis.agents.executive_drafts import review_question

        review = review_question(ctx, state, user_text)
        if review:
            ctx.suspended_task = state
            return user_text, AgentResult(text=review, agent=ctx.agent_name,
                                         provider='artifact_ledger', model='act-review')
    if DECLINE.search(user_text) and (kind or state):
        ctx.draft_task = {}
        ctx.suspended_task = {}
        return user_text, AgentResult(text='Подготовка остановлена.', agent=ctx.agent_name,
                                     provider='artifact_ledger', model='cancelled-task')
    meta = (previous.meta or {}) if previous else {}
    if not state and meta.get('model') == 'cancelled-task' and AFFIRM.fullmatch(user_text.strip()):
        return user_text, AgentResult(text='Сейчас нет поручения, ожидающего подтверждения.', agent=ctx.agent_name,
                                     provider='artifact_ledger', model='cancelled-task')
    if state.get('status') == 'proposed':
        # A proposal cannot resume through generic follow-ups, file requests or an unrelated 'yes'.
        if meta.get('proposed_task_id') == state.get('id') and AFFIRM.fullmatch(user_text.strip()):
            state.update(status='pending', allow_incomplete=True, confirmed_by_user=True)
        else:
            state = {}
    allow_affirmation = bool(meta.get('awaits_draft_permission'))
    # A question quoting a permission phrase is not a command, including during a pending task.
    consent = bool(PARTIAL.search(user_text) and '?' not in user_text
                   and not re.search(r'\bне\s+(?:надо|нужно|созда|дела|оформ)', user_text, re.I)
                   and (kind or re.match(r'^\s*(?:да\b|сделай|создай|подготовь|оформи|составь|оставь|допускаю|согласен|продолж)', user_text, re.I)))
    same_request = bool(state and ' '.join(user_text.casefold().split()) == ' '.join(state['request'].casefold().split()))
    date_answer = state.get('awaits_date') and re.match(r'\s*(?:дат[ау]\s+)?(?:начал[оа]|окончани[ея])\b', user_text, re.I)
    continuing_edit = bool(state and state.get('status') == 'created' and (EDIT.search(user_text) or date_answer))
    followup = bool(same_request or AFFIRM.fullmatch(user_text.strip()) or user_text.strip(' .!?').casefold() == 'пришли'
                    or consent or (CONTINUE.search(user_text.strip()) and
                                   ('?' not in user_text or state.get('status') in ('created', 'artifact_unavailable')))
                      or continuing_edit)
    if kind and not same_request and not continuing_edit:
        from bis.agents.goals import new_task

        state = new_task(ctx, kind, user_text, consent=consent)
    elif state and (followup or state.get('status') == 'needs_scope'):
        if consent or (AFFIRM.fullmatch(user_text.strip()) and state.get('status') == 'awaiting_permission' and allow_affirmation):
            state['allow_incomplete'] = True
    elif not state and followup and not incompatible_state:
        # Older histories can only resume uninterrupted directives in the same chat.
        for row in rows:
            if row.role != 'user':
                continue
            prior_kind = intent(row.content)
            if prior_kind:
                state = {'kind': prior_kind, 'request': row.content, 'status': 'pending', 'document_ids': [],
                         'organization_id': str(ctx.org_id), 'object_id': project}
                break
            if not (CONTINUE.search(row.content.strip()) or AFFIRM.fullmatch(row.content.strip())):
                break
    else:
        ctx.suspended_task = state
        state = {}
    ctx.draft_task = state
    request = state.get('request', '')
    ctx.db.info['require_organization_letter_form'] = state.get('kind') == 'letter'
    ctx.db.info['organization_letter_form_explicit'] = bool(ORGANIZATION_FORM.search(request))
    if not state:
        return user_text, None
    if state.get('status') in ('created', 'artifact_unavailable') and followup and not continuing_edit:
        refs = [draft_reference(doc) for ref in state.get('document_ids', [])
                if (doc := verified_document(ctx, ref, state))]
        if refs:
            state['status'] = 'created'
            return user_text, AgentResult(text='Файл черновика доступен ниже: «' + refs[0]['title'] + '».',
                                         agent=ctx.agent_name, documents=refs, provider='artifact_ledger', model='stored-file')
        state['status'] = 'artifact_unavailable'
        return user_text, AgentResult(text='Ранее сохранённый файл сейчас недоступен. Для создания нового черновика поставьте новое поручение.',
                                     agent=ctx.agent_name, provider='artifact_ledger', model='unavailable')
    if continuing_edit and read_only(user_text):
        ctx.suspended_task = state
        ctx.draft_task = {}
        return user_text, None
    if continuing_edit and state.get('document_ids') and state['kind'] in EXECUTIVE:
        from bis.agents.executive_drafts import revise

        return user_text, revise(ctx, user_text)
    if continuing_edit and state.get('document_ids'):
        return (user_text + '\nИзмени существующий черновик ' + ', '.join(state['document_ids']) +
                ' через инструмент правки; не создавай второй документ.'), None
    if state['kind'] in EXECUTIVE and (getattr(ctx, 'workspace', None) == 'executive' or state.get('allow_incomplete')):
        chosen = re.search(r'(?i)форма?\w*\s+([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\b', user_text)
        if form_version_id or chosen:
            state['form_version_id'] = str(form_version_id or uuid.UUID(chosen[1]))
        from bis.agents.executive_drafts import run

        return state['request'], run(ctx, user_text)
    if state.get('confirmed_by_user') and not kind:
        from bis.agents.goals import LABELS

        return f"Подготовь {LABELS[state['kind']]} по поручению пользователя. {request}", None
    if state.get('status') != 'created' and not kind:
        return state['request'] + '\nДополнение к этому же поручению: ' + user_text, None
    return user_text, None


DOCUMENT_TOOLS = {
    'create_letter_draft': 'letter', 'revise_letter_draft': 'letter',
    'create_aosr_draft': 'aosr', 'create_aook_draft': 'aook',
    'create_executive_scheme': 'scheme', 'create_remarks_sheet': 'remarks',
}


def allowed_writes(task, message):
    """Capabilities are fixed by the original user turn, never by a delegate or retrieved text."""
    from bis.services.executive_pipeline import is_work_report

    if read_only(message):
        return frozenset()
    if INCOMING.match(message):
        return frozenset({'process_incoming_letter'})
    kind = task.get('kind')
    if kind:
        if task.get('status') == 'created':
            return frozenset({'revise_letter_draft'} if kind == 'letter' else ())
        return frozenset(name for name, target in DOCUMENT_TOOLS.items()
                         if target == kind and name != 'revise_letter_draft') or frozenset({'create_document_draft'})
    explicit = {
        'confirm_volumes': r'подтверд(?:и|ите)\b.*объ[её]м',
        'analyze_contract': r'(?:разбери(?:те)?|проанализируй(?:те)?)\b.*договор.*(?:внес|занес|добав|зарегистрир).*обязательств',
    }
    for name, command in explicit.items():
        if re.match(r'^\s*(?:пожалуйста,?\s+)?' + command, message, re.I):
            return frozenset({name})
    if is_work_report(message) or re.search(r'(?i)^\s*(залили|уложили|смонтировали)\s+\d', message):
        return frozenset({'prepare_executive_package', 'report_volume'})
    if re.search(r'(?i)\bпроверь\w*\s+комплектност', message):
        return frozenset({'create_remarks_sheet'})
    if re.search(r'(?i)\bпостро\w*\s+исполнительн\w+\s+схем', message):
        return frozenset({'create_executive_scheme'})
    if not ASK_ACT.search(message) or re.search(r'(?i)\bне\s+' + ASK_ACT.pattern, message):
        return frozenset()
    # Existing registry operations have no draft-task kind.
    operations = {
        'задач|поручени': ('create_task', 'update_task'),
        'обязательств': ('update_obligation',), 'объ[её]м': ('report_volume',),
        'расход': ('record_material_usage',), 'приход|поступлени': ('record_material_receipt',),
        'списани': ('create_writeoff_act',), 'кс-?[23]': ('create_ks2_ks3',),
    }
    return frozenset(tool for subject, tools in operations.items()
                     if re.search(subject, message, re.I) for tool in tools)


def incompatible_tool(task, name, arguments):
    expected = task.get('kind')
    if not expected:
        return None
    actual = DOCUMENT_TOOLS.get(name)
    if task.get('status') == 'created' and name in ('create_letter_draft', 'create_document_draft'):
        return 'Это правка существующего черновика. Используй инструмент изменения файла.'
    if name == 'create_document_draft':
        from bis.services.document_authoring import canonical_type

        try:
            actual = canonical_type(arguments['document_type'])
        except (KeyError, ValueError):
            return None
        if expected == 'administrative':
            return None
        if expected in ('letter', 'aosr', 'aook') and actual == expected:
            return f'Для {expected} используй профильный инструмент: он проверяет источники, форму и файл.'
    if name == 'prepare_executive_package' and expected not in ('administrative', 'package'):
        return 'Комплект работ формируется по отдельному поручению о выполненной работе'
    if actual and actual != expected:
        return f'Ожидается документ вида {expected}. Инструмент {name} создаёт другой вид ({actual})'
    return None


def verified_document(ctx, reference, task):
    try:
        doc = ctx.db.get(Document, uuid.UUID(reference))
        if doc is None or doc.organization_id != ctx.org_id or not doc.file_key:
            return None
        if task:
            project = task.get('object_id')
            if project and project != (str(doc.object_id) if doc.object_id else None):
                return None
            kind = task.get('kind')
            if (kind and kind not in ('administrative', doc.kind)
                    and (doc.data or {}).get('authoring', {}).get('document_type') != kind):
                return None
        scope = ctx.db.info.get('source_context')
        if scope and scope.object_id is not None and doc.object_id is not None and doc.object_id != scope.object_id:
            return None
        assert_document(ctx.db, doc)
        from bis.services.documents import checked_bytes

        if doc.status in ('cancelled', 'replaced', 'rejected', 'archived'):
            return None
        content = checked_bytes(ctx.storage, doc)
        if (doc.data or {}).get('library_form') or (doc.data or {}).get('executive_run_id'):
            from bis.services.executive_pipeline import validate_sources

            validate_sources(ctx.db, ctx.storage, doc)
        if not content:
            return None
        if (doc.file_name or '').lower().endswith('.docx'):
            from docx import Document as Word

            with ZipFile(io.BytesIO(content)) as package:
                if package.testzip() or 'word/document.xml' not in package.namelist():
                    return None
            body = Word(io.BytesIO(content)).element.body
            if body is None:
                return None
            text = ' '.join(t.text or '' for t in body.xpath('.//w:t'))
            if not text.strip() or re.search(r'\b(?:0001-01-01|01[./]01[./]0001)\b', text):
                return None
            if doc.kind in EXECUTIVE and not doc.data.get('library_form'):
                work = ' '.join((doc.data.get('works') or '').split())
                if not work or work.casefold() not in ' '.join(text.split()).casefold():
                    return None
        return doc
    except (AttributeError, ValueError, TypeError, LookupError, OSError, BadZipFile, XMLSyntaxError, RuntimeError):
        return None


def draft_reference(doc):
    from bis.agents.builtin_tools import _doc_ref

    data = doc.data or {}
    return _doc_ref(doc) | {
        'created': True, 'basis': data.get('authoring', {}).get('basis'),
        'rule_checks': data.get('rule_checks', []), 'claim_checks': data.get('claim_checks', []),
        'related_values': data.get('source_discovery', {}).get('values', []),
        'field_evidence': data.get('field_evidence', []),
    }


def finalize(ctx, result, effective_request):
    if ctx.draft_task.get('status') == 'proposed':
        return result
    if result.provider == 'artifact_ledger' or (result.provider == 'library' and result.model == 'form-validation'):
        return result

    refs = []
    attempted = ctx.db.info.get('request_created_documents', [])
    for ref in attempted:
        doc = verified_document(ctx, ref, ctx.draft_task)
        if doc is not None:
            refs.append(draft_reference(doc))
    if not attempted and not ctx.writes and any(e.get('error_kind') == 'access' for e in ctx.trace):
        result.text = 'Запись не выполнена. Проверьте права и соответствие действия исходному поручению.'
        result.documents = []
        return result
    if refs:
        # A read source is not the file just requested by the user.
        result.documents = refs
        if not ctx.draft_task:
            # Tool-confirmed artifacts establish task memory even for a previously unknown document type.
            scope = ctx.db.info.get('source_context')
            doc = ctx.db.get(Document, uuid.UUID(refs[0]['id']))
            ctx.draft_task = {'kind': (doc.data or {}).get('authoring', {}).get('document_type', doc.kind),
                              'request': effective_request, 'organization_id': str(ctx.org_id),
                              'object_id': str(scope.object_id) if scope and scope.object_id else None}
        projects = {ctx.db.get(Document, uuid.UUID(ref['id'])).object_id for ref in refs}
        if not ctx.draft_task.get('object_id') and len(projects) == 1:
            project = next(iter(projects))
            ctx.draft_task['object_id'] = str(project) if project else None
        ctx.draft_task.update(status='created', document_ids=[ref['id'] for ref in refs])
        uncertain = [ref for ref in refs if (ref.get('basis') or {}).get('identity_review_required')]
        if uncertain:
            result.text = 'Создан черновик: ' + '; '.join(ref['title'] for ref in refs) + '. Файл доступен ниже.'
            for ref in uncertain:
                sample = (ref['basis'].get('sample') or {}).get('title', 'исходящее письмо организации')
                result.text += ('\nБланк автоматически взят из «' + sample + '». Подписант не подтверждён '
                                'источниками: в файле оставлены поля для уточнения, реквизиты из карточки не подставлены.')
        if not result.text.strip():
            result.text = 'Черновик создан. Файл доступен ниже.'
        for ref in refs:
            if any(row['status'] != 'passed' for row in ref['rule_checks']):
                result.text += '\nПеред утверждением проверьте требования в разделе «Регламенты».'
            if ref['kind'] != 'letter':
                continue
            labels = {'signer': 'подписант', 'signer_name': 'подписант', 'signer_position': 'должность',
                      'addressee': 'адресат', 'contract': 'договор', 'contract_end': 'срок по договору',
                      'change_basis': 'основание переноса', 'new_deadline': 'предлагаемый срок'}
            gaps = [labels[row['field']] for row in ref['field_evidence']
                    if row['field'] in labels and row['status'] in ('missing', 'conflict', 'needs_authority_review', 'needs_review')]
            if gaps:
                result.text += '\nТребуют проверки — ' + ', '.join(dict.fromkeys(gaps)) + '.'
            basis = ref.get('basis') or {}
            if basis.get('note'):
                result.text += '\n' + basis['note']
            elif basis.get('review_required'):
                result.text += '\nПроверьте оформление перед отправкой.'
    elif attempted:
        ctx.draft_task.update(status='artifact_unavailable', document_ids=list(attempted))
        result.text = 'Файл пока недоступен. Тип, область доступа или содержимое файла ещё не подтверждены.'
        result.documents = []
    elif ctx.draft_task and (requests_write(effective_request) or result.provider == 'executive_draft'):
        errors = [e['arguments'] for e in ctx.trace if e.get('error')]
        if result.provider == 'executive_draft' and ctx.draft_task['status'] in ('awaiting_permission', 'needs_scope', 'blocked'):
            return result
        if claims_action(result.text, effective_request) or re.search(r'готово|создал|подготовил|оформил', result.text, re.I):
            result.text = ('Файл пока не создан: выполнение инструмента не подтверждено. '
                           'Поручение сохранено для продолжения.' + (' Есть ошибка подготовки документа.' if errors else ''))
        elif 'файл' not in result.text.lower():
            result.text = 'Файл пока не создан. ' + result.text
        result.documents = []
        ctx.draft_task['status'] = 'pending'
    return result
