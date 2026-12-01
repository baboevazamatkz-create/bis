"""Organization-independent authoring, real DOCX artifacts and continuity across turns."""
import io
import uuid
from types import SimpleNamespace
from zipfile import ZipFile

from docx import Document as Word

from bis.agents.base import AgentContext
from bis.llm.gateway import LLMGateway, ProviderEntry, set_gateway
from bis.llm.providers.offline import ScriptedProvider
from bis.llm.types import Message, ToolCall
from bis.models import Document, Organization
from bis.rag.embeddings import get_embedder
from bis.services import document_authoring as authoring
from bis.services.storage import get_storage


def sample(db, org, kind='letter', brand=''):
    word = Word()
    word.styles['Normal'].font.name = 'Arial'
    word.sections[0].header.paragraphs[0].text = org.name + ' ' + brand
    word.add_paragraph('OLD RECIPIENT, OLD SECRET BODY, OLD SIGNER 01.01.2000 № 999')
    out = io.BytesIO()
    word.save(out)
    storage = get_storage()
    doc = Document(organization_id=org.id, kind=kind, title='Письмо образец' if kind == 'letter' else 'Приказ образец',
        source='uploaded', status='signed', file_name=f'example-{kind}.docx',
        file_key=storage.put(out.getvalue(), f'example-{kind}.docx', prefix='authoring-test'), data={'library_scope': 'organization'})
    db.add(doc)
    db.flush()
    return doc


def context(db, org):
    from bis.services.library_access import bind_context
    bind_context(db, org.id)
    return AgentContext(db=db, org_id=org.id, user=SimpleNamespace(id=uuid.uuid4(), role='admin', full_name='Инженер', position=None),
        storage=get_storage(), gateway=LLMGateway(entries={}), embedder=get_embedder(), agent_name='assistant')


def test_layout_tracks_organization_and_source_changes_without_old_content(db):
    first = Organization(name='ООО Организация Альфа', inn='1234567890', settings={'libraries_strict': True})
    second = Organization(name='ООО Организация Бета', inn='9876543210', settings={'libraries_strict': True})
    db.add_all([first, second])
    db.flush()
    a, b = sample(db, first, brand='ALPHA BRAND'), sample(db, second, brand='BETA BRAND')
    for org, expected, brand in ((first, a, 'ALPHA BRAND'), (second, b, 'BETA BRAND'), (first, a, 'ALPHA BRAND')):
        ctx = context(db, org)
        fresh = authoring.render_administrative(org, 'Приказ', 'NEW SUBJECT', ['NEW CONTENT'], '', '', {})
        content, basis = authoring.adapt_layout(db, ctx.storage, org.id, 'letter', fresh)
        assert basis['sample']['id'] == str(expected.id)
        with ZipFile(io.BytesIO(content)) as package:
            xml = '\n'.join(package.read(name).decode() for name in package.namelist() if name.endswith('.xml'))
        assert brand in xml and 'NEW CONTENT' in xml
        assert 'OLD RECIPIENT' not in xml and 'OLD SECRET BODY' not in xml and 'OLD SIGNER' not in xml
        assert ('BETA BRAND' if org is first else 'ALPHA BRAND') not in xml
    old_hash = basis['sha256']
    revised = Word()
    revised.sections[0].header.paragraphs[0].text = first.name + ' REVISED BRAND'
    buffer = io.BytesIO()
    revised.save(buffer)
    a.file_key = get_storage().put(buffer.getvalue(), 'revised.docx', prefix='authoring-test')
    db.flush()
    _, changed = authoring.adapt_layout(db, get_storage(), first.id, 'letter', fresh)
    assert changed['sha256'] != old_hash


def test_order_uses_same_discovery_and_creates_real_file(db, demo):
    from bis.agents.tools_authoring import DraftArgs, create_document_draft
    original = sample(db, demo, 'order', 'ORDER BRAND')
    ctx = context(db, demo)
    doc = create_document_draft.handler(ctx, DraftArgs(document_type='приказ', subject='О назначении работника',
        paragraphs=['Назначить Петрова ответственным за входной контроль.']))
    assert doc['created'] and doc['basis']['sample']['id'] == str(original.id)
    created = db.get(Document, uuid.UUID(doc['id']))
    assert created.file_key and created.kind == 'order' and created.status == 'draft'
    word = Word(io.BytesIO(ctx.storage.get(created.file_key)))
    assert 'Петрова' in '\n'.join(p.text for p in word.paragraphs)
    assert created.data['library_scope'] == 'organization'


def test_letter_in_strict_mode_adapts_existing_document_without_template_registration(client, auth, db, demo):
    from bis.agents.builtin_tools import LetterArgs, create_letter_draft
    demo.settings = {**(demo.settings or {}), 'libraries_strict': True}
    db.flush()
    original = sample(db, demo)
    ctx = context(db, demo)
    result = create_letter_draft.handler(ctx, LetterArgs(subject='О прекращении работ', body=['Уведомляем о прекращении работ.']))
    assert result['created'] and result['basis']['sample']['id'] == str(original.id)
    document = db.get(Document, uuid.UUID(result['id']))
    assert document.file_key and 'уточнить' in document.data['addressee'][0]
    db.commit()
    response = client.get(f'/api/documents/{document.id}/file', headers=auth)
    assert response.status_code == 200 and response.content.startswith(b'PK')


def test_false_created_claim_does_not_turn_into_a_file_and_yes_continues_task(client, auth, db):
    llm = ScriptedProvider(['Письмо подготовлено.'] * 3 + [Message(role='assistant', tool_calls=[
        ToolCall('letter', 'create_letter_draft', {'subject': 'О прекращении работ', 'body': ['Уведомляем о прекращении работ.']})]),
        'Черновик создан.'])
    set_gateway(LLMGateway(entries={'test': ProviderEntry(llm, 'confidential')}))
    first = client.post('/api/chat', headers=auth, json={'message': 'Подготовь письмо о прекращении работ', 'workspace': 'executive'})
    assert first.status_code == 200, first.text
    assert 'Файл пока не создан' in first.json()['text'] and not first.json()['documents']
    session = first.json()['session_id']
    # The failed first turn must retain the task; 'да' must not become a new contract search.
    second = client.post('/api/chat', headers=auth, json={'message': 'да', 'session_id': session, 'workspace': 'executive'})
    assert second.status_code == 200, second.text
    assert second.json()['documents'] and second.json()['documents'][0]['kind'] == 'letter'
    created_id = second.json()['documents'][0]['id']
    calls = len(llm.calls)
    third = client.post('/api/chat', headers=auth, json={'message': 'где файл письма?', 'session_id': session, 'workspace': 'executive'})
    assert third.status_code == 200 and third.json()['documents'][0]['id'] == created_id
    assert third.json()['provider'] == 'artifact_ledger' and len(llm.calls) == calls
    assert client.get(f'/api/documents/{created_id}/file', headers=auth).status_code == 200


def test_required_organization_letter_form_automatically_uses_archive(client, auth, db, demo):
    sample(db, demo)
    db.commit()
    llm = ScriptedProvider([Message(role='assistant', tool_calls=[
        ToolCall('letter', 'create_letter_draft', {'subject': 'О проверке', 'body': ['Новый текст.']})]),
        'Черновик создан.'])
    set_gateway(LLMGateway(entries={'test': ProviderEntry(llm, 'confidential')}))
    response = client.post('/api/chat', headers=auth, json={
        'message': 'Сделай письмо по форме, которая есть в базе организации',
        'workspace': 'executive',
    })
    assert response.status_code == 200
    result = response.json()
    assert result['documents']
    assert result['documents'][0]['kind'] == 'letter'


def test_customer_letter_requires_organization_form_by_default():
    from bis.agents.authoring_tasks import prepare
    ctx = SimpleNamespace(db=SimpleNamespace(info={}), org_id='org', draft_task={})
    prepare(ctx, 'Напиши письмо заказчику о выполненных работах', None, [])
    assert ctx.db.info['require_organization_letter_form']


def test_official_letter_without_form_words_still_looks_for_approved_form():
    from bis.agents.authoring_tasks import prepare

    ctx = SimpleNamespace(db=SimpleNamespace(info={}), org_id='org', draft_task={})
    prepare(ctx, 'Подготовь официальное письмо о переносе сроков', None, [])
    assert ctx.draft_task['kind'] == 'letter'
    assert ctx.db.info['require_organization_letter_form']


def test_aosr_request_cannot_be_replaced_by_order(db, demo):
    from bis.agents.authoring_tasks import prepare
    from bis.agents.tools_authoring import create_document_draft

    ctx = context(db, demo)
    prepare(ctx, 'Подготовь АОСР по загруженным документам на армирование плиты', None, [])
    assert ctx.draft_task['kind'] == 'aosr'
    result, error = create_document_draft.run(ctx, {
        'document_type': 'приказ', 'subject': 'Назначение представителей для подготовки АОСР',
        'paragraphs': ['Назначить ответственных лиц.'],
    })
    assert error and 'aosr' in result and 'order' in result
    assert not db.info.get('request_created_documents')


def test_letter_cannot_bypass_form_selection_with_generic_document_tool(db, demo):
    from bis.agents.authoring_tasks import prepare
    from bis.agents.tools_authoring import create_document_draft

    ctx = context(db, demo)
    prepare(ctx, 'Подготовь письмо заказчику', None, [])
    result, error = create_document_draft.run(ctx, {
        'document_type': 'письмо', 'subject': 'О сроках', 'paragraphs': ['Просим продлить срок.'],
    })
    assert error and 'профильный инструмент' in result
    assert not db.info.get('request_created_documents')


def test_switching_project_drops_previous_letter_task(db, demo):
    from bis.agents.authoring_tasks import prepare
    from bis.models import ConstructionObject
    from bis.services.library_access import bind_context

    first = ConstructionObject(organization_id=demo.id, name='Первый объект')
    second = ConstructionObject(organization_id=demo.id, name='Второй объект')
    db.add_all([first, second])
    db.flush()
    ctx = context(db, demo)
    bind_context(db, demo.id, second.id)
    previous = SimpleNamespace(meta={'context': {'draft_task': {
        'kind': 'letter', 'request': 'Письмо заказчику первого объекта', 'status': 'created',
        'organization_id': str(demo.id), 'object_id': str(first.id), 'document_ids': [str(uuid.uuid4())]}}})
    effective, result = prepare(ctx, 'Добавь договор', previous, [])
    assert result is None
    assert effective == 'Добавь договор'
    assert ctx.draft_task == {}


def test_letter_joins_project_customer_contract_and_sender_with_sources(db, demo):
    from bis.agents.builtin_tools import LetterArgs, create_letter_draft
    from bis.models import ConstructionObject, Contract, Counterparty
    from bis.services.library_access import bind_context

    customer = Counterparty(organization_id=demo.id, name='ООО Заказчик', inn='7700000000')
    project = ConstructionObject(organization_id=demo.id, name='Учебный объект', developer_id=None)
    db.add_all([customer, project])
    db.flush()
    project.developer_id = customer.id
    contract = Contract(organization_id=demo.id, object_id=project.id, counterparty_id=customer.id,
                        kind='general', our_role='contractor', number='15')
    db.add(contract)
    db.flush()
    bind_context(db, demo.id, project.id)
    ctx = context(db, demo)
    ctx.focus['object'] = str(project.id)
    ctx.draft_task = {'kind': 'letter', 'request': 'Подготовь письмо заказчику об изменении сроков'}
    result = create_letter_draft.handler(ctx, LetterArgs(subject='О сроках', body=['Просим рассмотреть продление.']))
    created = db.get(Document, uuid.UUID(result['id']))
    assert created.contract_id == contract.id
    assert 'ООО Заказчик' in created.data['addressee']
    fields = {item['field']: item for item in created.data['field_evidence']}
    assert fields['sender']['source']['id'] == str(demo.id)
    assert fields['addressee']['source']['id'] == str(customer.id)
    assert fields['contract']['source']['id'] == str(contract.id)
    assert fields['signer']['status'] in ('missing', 'needs_authority_review')
    mistaken = create_letter_draft.handler(ctx, LetterArgs(subject='О сроках', body=['Просим продлить срок.'],
        addressee=['ООО Неизвестный адресат']))
    corrected = db.get(Document, uuid.UUID(mistaken['id']))
    assert corrected.data['addressee'] == ['ООО Заказчик']
    assert next(row for row in corrected.data['field_evidence'] if row['field'] == 'addressee')['source']['id'] == str(customer.id)


def test_confirmed_project_card_correction_is_reused_by_next_letter(client, auth, db, demo):
    from bis.agents.builtin_tools import LetterArgs, create_letter_draft
    from bis.models import ConstructionObject, Counterparty
    from bis.services.library_access import bind_context

    old = Counterparty(organization_id=demo.id, name='Старый адресат')
    correct = Counterparty(organization_id=demo.id, name='Подтверждённый заказчик')
    project = ConstructionObject(organization_id=demo.id, name='Учебный проект')
    db.add_all([old, correct, project])
    db.flush()
    project.developer_id = old.id
    db.commit()
    bind_context(db, demo.id, project.id)
    ctx = context(db, demo)
    ctx.focus['object'] = str(project.id)
    ctx.draft_task = {'kind': 'letter', 'request': 'Подготовь письмо заказчику'}
    first = create_letter_draft.handler(ctx, LetterArgs(subject='О сроках', body=['Первый текст.']))
    assert db.get(Document, uuid.UUID(first['id'])).data['addressee'] == ['Старый адресат']

    updated = client.patch(f'/api/objects/{project.id}', headers=auth, json={'developer_id': str(correct.id)})
    assert updated.status_code == 200, updated.text
    db.expire_all()  # A new chat request opens a fresh session and re-reads the confirmed card.
    second = create_letter_draft.handler(ctx, LetterArgs(subject='О сроках', body=['Второй текст.']))
    saved = db.get(Document, uuid.UUID(second['id']))
    assert saved.data['addressee'] == ['Подтверждённый заказчик']
    assert next(row for row in saved.data['field_evidence'] if row['field'] == 'addressee')['source']['id'] == str(correct.id)


def test_missing_recipient_is_explicit_in_draft_and_evidence(db, demo):
    from bis.agents.builtin_tools import LetterArgs, create_letter_draft

    ctx = context(db, demo)
    result = create_letter_draft.handler(ctx, LetterArgs(subject='О сроках', body=['Текст без выдуманных данных.']))
    created = db.get(Document, uuid.UUID(result['id']))
    assert created.data['addressee'] == ['[Адресат: уточнить по договору]']
    recipient = next(item for item in created.data['field_evidence'] if item['field'] == 'addressee')
    assert recipient['status'] == 'missing'


def test_new_valid_signing_appointment_replaces_expired_one(db, demo):
    from datetime import date

    from bis.agents.builtin_tools import LetterArgs, create_letter_draft
    from bis.models import Appointment, ConstructionObject, Person

    project = ConstructionObject(organization_id=demo.id, name='Учебная площадка')
    old = Person(organization_id=demo.id, full_name='Старый Подписант', position='Директор')
    current = Person(organization_id=demo.id, full_name='Новый Подписант', position='Руководитель')
    db.add_all([project, old, current])
    db.flush()
    db.add_all([
        Appointment(organization_id=demo.id, object_id=project.id, person_id=old.id, role='organization_signer',
                    order_number='1', valid_to=date(2024, 12, 31)),
        Appointment(organization_id=demo.id, object_id=project.id, person_id=current.id, role='organization_signer',
                    order_number='2', valid_from=date(2025, 1, 1)),
    ])
    db.flush()
    ctx = context(db, demo)
    ctx.focus['object'] = str(project.id)
    result = create_letter_draft.handler(ctx, LetterArgs(subject='О ходе работ', body=['Текст.']))
    created = db.get(Document, uuid.UUID(result['id']))
    assert created.data['signer_name'] == 'Новый Подписант'
    signer = next(item for item in created.data['field_evidence'] if item['field'] == 'signer')
    assert signer['status'] == 'confirmed_authority' and signer['source']['version'] == '2'


def test_conflicting_signing_appointments_leave_placeholder(db, demo):
    from bis.agents.builtin_tools import LetterArgs, create_letter_draft
    from bis.models import Appointment, ConstructionObject, Person

    project = ConstructionObject(organization_id=demo.id, name='Объект с конфликтом')
    people = [Person(organization_id=demo.id, full_name=name, position='Директор')
              for name in ('Первый Подписант', 'Второй Подписант')]
    db.add_all([project, *people])
    db.flush()
    for number, person in enumerate(people, 1):
        db.add(Appointment(organization_id=demo.id, object_id=project.id, person_id=person.id,
                           role='organization_signer', order_number=str(number)))
    db.flush()
    ctx = context(db, demo)
    ctx.focus['object'] = str(project.id)
    result = create_letter_draft.handler(ctx, LetterArgs(subject='О работах', body=['Текст.']))
    created = db.get(Document, uuid.UUID(result['id']))
    assert created.data['signer_name'] == '[Подписант: уточнить]'
    signer = next(item for item in created.data['field_evidence'] if item['field'] == 'signer')
    assert signer['status'] == 'conflict' and len(signer['conflicts']) == 2


def test_followup_edits_same_letter_and_retains_its_form(db, demo):
    from sqlalchemy import func, select

    from bis.agents.builtin_tools import LetterArgs, create_letter_draft, revise_letter_draft

    sample(db, demo, brand='BRAND')
    ctx = context(db, demo)
    first = create_letter_draft.handler(ctx, LetterArgs(subject='О сроках', body=['Первоначальный текст.']))
    document = db.get(Document, uuid.UUID(first['id']))
    old_key, number = document.file_key, document.number
    ctx.draft_task = {'kind': 'letter', 'status': 'created', 'document_ids': [str(document.id)]}
    count = db.scalar(select(func.count()).select_from(Document).where(Document.organization_id == demo.id))
    revised, error = revise_letter_draft.run(ctx, {'add_attachments': ['График работ на 2 л.']})
    assert not error, revised
    db.refresh(document)
    assert document.file_key != old_key and document.number == number
    assert db.scalar(select(func.count()).select_from(Document).where(Document.organization_id == demo.id)) == count
    word = Word(io.BytesIO(ctx.storage.get(document.file_key)))
    assert 'График работ на 2 л.' in '\n'.join(p.text for p in word.paragraphs)
    with ZipFile(io.BytesIO(ctx.storage.get(document.file_key))) as package:
        xml = '\n'.join(package.read(name).decode() for name in package.namelist() if name.endswith('.xml'))
    assert 'BRAND' in xml
    assert document.data['revisions'][-1]['changed_fields'] == ['attachments']


def test_chat_add_attachments_then_send_file_reuses_draft(client, auth, db, demo):
    sample(db, demo, brand='BRAND')
    db.commit()
    llm = ScriptedProvider([
        Message(role='assistant', tool_calls=[ToolCall('create', 'create_letter_draft',
            {'subject': 'О сроках', 'body': ['Просим продлить срок.']})]),
        'Письмо создано.',
        Message(role='assistant', tool_calls=[ToolCall('revise', 'revise_letter_draft',
            {'add_attachments': ['График работ на 2 л.']})]),
        'Приложение добавлено.',
    ])
    set_gateway(LLMGateway(entries={'test': ProviderEntry(llm, 'confidential')}))
    first = client.post('/api/chat', headers=auth, json={'workspace': 'executive', 'message': 'Подготовь письмо о сроках'})
    assert first.status_code == 200, first.text
    session = first.json()['session_id']
    created = first.json()['documents'][0]['id']
    second = client.post('/api/chat', headers=auth, json={
        'workspace': 'executive', 'session_id': session, 'message': 'добавь приложения'})
    assert second.status_code == 200, second.text
    assert second.json()['documents'], (second.json()['text'], second.json()['trace'][-1])
    assert second.json()['documents'][0]['id'] == created
    third = client.post('/api/chat', headers=auth, json={
        'workspace': 'executive', 'session_id': session, 'message': 'пришли готовое письмо'})
    assert third.status_code == 200 and third.json()['documents'], (
        third.json()['text'], third.json()['provider'], third.json()['trace'][-1:] )
    assert third.json()['documents'][0]['id'] == created
    assert len(llm.calls) == 4
    assert client.get(f'/api/documents/{created}/file', headers=auth).status_code == 200


def test_user_can_correct_letter_fields_in_bis_and_keep_same_file_id(client, auth, db, demo):
    from bis.agents.builtin_tools import LetterArgs, create_letter_draft

    ctx = context(db, demo)
    result = create_letter_draft.handler(ctx, LetterArgs(subject='О сроках', body=['Первоначальный текст.']))
    doc_id = result['id']
    db.commit()
    changed = client.patch(f'/api/documents/{doc_id}/letter-draft', headers=auth, json={
        'addressee': ['ООО Заказчик'], 'signer_name': 'Иванов И.И.'})
    assert changed.status_code == 200, changed.text
    assert changed.json()['id'] == doc_id
    doc = db.get(Document, uuid.UUID(doc_id))
    db.refresh(doc)
    assert doc.data['addressee'] == ['ООО Заказчик']
    assert next(item for item in doc.data['field_evidence'] if item['field'] == 'addressee')['status'] == 'user_confirmed'
    assert client.get(f'/api/documents/{doc_id}/file', headers=auth).content.startswith(b'PK')


def test_example_discovery_does_not_expand_project_access(db, demo):
    from bis.models import ConstructionObject
    from bis.services.library_access import bind_context
    own = sample(db, demo)
    other = ConstructionObject(organization_id=demo.id, name='Другой проект')
    db.add(other)
    db.flush()
    hidden = sample(db, demo)
    hidden.object_id = other.id
    hidden.title = 'Письмо другого проекта'
    db.flush()
    bind_context(db, demo.id)
    found = authoring.examples(db, demo.id, 'letter')
    assert str(own.id) in {item['id'] for item in found} and str(hidden.id) not in {item['id'] for item in found}


def test_full_document_search_prioritizes_rare_terms_over_boilerplate():
    from bis.services.document_text import query_windows
    chunks = [SimpleNamespace(content='Договор стороны работы общие условия ' * 100) for _ in range(70)]
    chunks.append(SimpleNamespace(content='Договор. ' * 400 + 'Авансовый платёж составляет 30 процентов стоимости.'))
    ranked, coverage = query_windows(chunks, 'какой аванс по договору')
    assert '30 процентов' in ranked[0][1] and coverage['searched_chunks'] == 71


def test_new_administrative_type_needs_no_new_template_code(db, demo):
    from bis.agents.tools_authoring import DraftArgs, create_document_draft
    ctx = context(db, demo)
    ctx.db.info['request_created_documents'] = []
    draft = create_document_draft.handler(ctx, DraftArgs(document_type='Служебное заключение',
        subject='О выполненной проверке', paragraphs=['Результат проверки: [уточнить по фактическим данным].']))
    document = db.get(Document, uuid.UUID(draft['id']))
    assert document.kind == 'administrative' and document.file_key
    assert document.data['authoring']['document_type'] == 'Служебное заключение'
    assert draft['basis']['mode'] == 'fresh_draft' and draft['basis']['review_required']
    from bis.agents.authoring_tasks import finalize
    from bis.agents.base import AgentResult
    finalize(ctx, AgentResult(text='Готово', agent='assistant'), 'Создай служебное заключение')
    assert ctx.draft_task['document_ids'] == [str(document.id)]
    assert ctx.draft_task['kind'] == 'Служебное заключение'


def test_generic_draft_does_not_promote_default_signer_or_model_values(db, demo):
    from bis.agents.tools_authoring import DraftArgs, create_document_draft

    demo.settings = {**(demo.settings or {}), 'default_signer': {'name': 'Устаревший подписант',
                                                                  'position': 'Директор'}}
    db.flush()
    ctx = context(db, demo)
    result = create_document_draft.handler(ctx, DraftArgs(document_type='служебная записка',
        subject='Проверка полномочий', paragraphs=['Проверить проектный договор.']))
    created = db.get(Document, uuid.UUID(result['id']))
    word = Word(io.BytesIO(ctx.storage.get(created.file_key)))
    content = '\n'.join(paragraph.text for paragraph in word.paragraphs)
    assert 'Устаревший подписант' not in content
    assert '[Подписант: уточнить]' in content
    records = {row['field']: row for row in created.data['field_evidence']}
    assert records['sender']['status'] == 'registry'
    assert records['subject']['status'] == 'needs_review'
    assert records['body']['status'] == 'needs_review'
    assert records['signer_name']['status'] == 'missing'
    assert any('Полномочия' in issue['message'] for issue in created.issues)


def test_proposed_administrative_signer_requires_review(db, demo):
    from bis.agents.tools_authoring import DraftArgs, create_document_draft

    ctx = context(db, demo)
    result = create_document_draft.handler(ctx, DraftArgs(document_type='приказ',
        subject='О работах', paragraphs=['Начать работы.'], signer_name='Иванов И.И.',
        signer_position='Директор'))
    created = db.get(Document, uuid.UUID(result['id']))
    records = {row['field']: row for row in created.data['field_evidence']}
    assert records['signer_name']['status'] == 'needs_authority_review'
    assert records['signer_position']['status'] == 'needs_authority_review'


def test_examples_are_discovered_in_indexed_text_even_with_arbitrary_file_names(db, demo):
    from bis.rag.ingest import ingest_text
    original = sample(db, demo)
    original.kind, original.title, original.file_name = 'other', 'scan_0017', 'scan_0017.docx'
    db.flush()
    ingest_text(db, get_embedder(), org_id=demo.id, document_id=original.id,
                title=original.title, kind='org_document', text='Уважаемый коллега! Направляем исходящее письмо.')
    context(db, demo)
    assert str(original.id) in {item['id'] for item in authoring.examples(db, demo.id, 'letter')}


def test_confirmed_non_letter_document_is_not_treated_as_letter_template(db, demo):
    document = sample(db, demo, brand='NOT A LETTER')
    document.data = {**document.data, 'classification': {'category': 'contract', 'status': 'confirmed'}}
    db.flush()
    context(db, demo)
    assert str(document.id) not in {item['id'] for item in authoring.examples(db, demo.id, 'letter')}


def test_unconfirmed_classification_does_not_hide_letter_example(db, demo):
    document = sample(db, demo, brand='POSSIBLE LETTER')
    document.data = {**document.data, 'classification': {'category': 'other', 'status': 'suggested'}}
    db.flush()
    context(db, demo)
    assert str(document.id) in {item['id'] for item in authoring.examples(db, demo.id, 'letter')}


def test_brand_logo_is_copied_but_old_signature_image_is_not(db, demo):
    from PIL import Image
    original = sample(db, demo)
    word = Word(io.BytesIO(get_storage().get(original.file_key)))
    logo, signature = io.BytesIO(), io.BytesIO()
    Image.new('RGB', (16, 16), 'red').save(logo, format='PNG')
    Image.new('RGB', (16, 16), 'blue').save(signature, format='PNG')
    word.sections[0].header.paragraphs[0].add_run().add_picture(io.BytesIO(logo.getvalue()))
    word.add_paragraph().add_run().add_picture(io.BytesIO(signature.getvalue()))
    buffer = io.BytesIO()
    word.save(buffer)
    original.file_key = get_storage().put(buffer.getvalue(), 'with-logo.docx', prefix='authoring-test')
    db.flush()
    context(db, demo)
    fresh = authoring.render_administrative(demo, 'Письмо', 'Новая тема', ['Новый текст'], '', '', {})
    content, basis = authoring.adapt_layout(db, get_storage(), demo.id, 'letter', fresh)
    with ZipFile(io.BytesIO(content)) as package:
        media = [package.read(name) for name in package.namelist() if name.startswith('word/media/')]
    assert basis['mode'] == 'sender_brand_and_styles'
    assert logo.getvalue() in media and signature.getvalue() not in media


def test_disabled_base_is_not_used_as_an_example_even_outside_strict_mode(db, demo, tmp_path):
    import hashlib

    from bis.models.libraries import LibraryConnection, LibraryFile, LibraryVersion
    original = sample(db, demo)
    base = LibraryConnection(organization_id=demo.id, name='Примеры', path=str(tmp_path), level='organization', enabled=True)
    db.add(base)
    db.flush()
    item = LibraryFile(connection_id=base.id, relative_path='example.docx', state='ready')
    db.add(item)
    db.flush()
    version = LibraryVersion(file_id=item.id, document_id=original.id, revision=1, state='ready',
        file_key=original.file_key, sha256=hashlib.sha256(get_storage().get(original.file_key)).hexdigest(), mapping={})
    db.add(version)
    db.flush()
    item.active_version_id = version.id
    original.data = {**original.data, 'library_version_id': str(version.id)}
    db.flush()
    context(db, demo)
    assert str(original.id) in {item['id'] for item in authoring.examples(db, demo.id, 'letter')}
    base.enabled = False
    db.flush()
    assert str(original.id) not in {item['id'] for item in authoring.examples(db, demo.id, 'letter')}


def test_whole_available_text_does_not_mean_complete_original_extraction(db, demo):
    from bis.agents.tools_control import GetDocumentArgs, get_document
    from bis.rag.ingest import ingest_pages
    from bis.rag.parsers import Page
    doc = sample(db, demo)
    indexed = ingest_pages(db, get_embedder(), org_id=demo.id,
        pages=[Page(1, 'Читаемая страница договора. Цена договора составляет 40 485 945 рублей.'), Page(2, '', 'OCR не подключён')],
        kind='contract', title=doc.title, document_id=doc.id)
    ctx = context(db, demo)
    result = get_document.handler(ctx, GetDocumentArgs(document_id=str(doc.id)))
    assert result['complete'] is True and result['extraction_complete'] is False
    assert indexed.meta['reading']['unread_segments'] == [2]
    assert 'отсутствие' in result['extraction_note']


def test_cancelled_index_is_not_reused_as_current_document_text(db, demo):
    from bis.rag.ingest import ingest_text
    from bis.services.document_text import document_chunks
    doc = sample(db, demo)
    old = ingest_text(db, get_embedder(), org_id=demo.id, kind='contract', title='Старая редакция',
        text='Устаревшая сумма 999 рублей', document_id=doc.id)
    old.status = 'replaced'
    ingest_text(db, get_embedder(), org_id=demo.id, kind='contract', title='Текущая редакция',
        text='Текущая сумма 200 рублей', document_id=doc.id)
    chunks = document_chunks(db, doc)
    assert chunks and all('999' not in chunk.content for chunk in chunks)
