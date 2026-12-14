import uuid
from datetime import date, timedelta

import pytest
from test_adaptive_authoring import context
from test_library_docx_authoring import _approve_letter, _upload, _word_form

from bis.agents.authoring_tasks import intent
from bis.agents.builtin_tools import LetterArgs, create_letter_draft
from bis.config import get_settings
from bis.models import Appointment, ConstructionObject, Contract, ContractObligation, Document, Person
from bis.services.documents import revise_letter
from bis.services.library_access import bind_context


@pytest.mark.parametrize('request_text', ['Ответь на письмо заказчика', 'Сделай уведомление о переносе сроков'])
def test_intent(request_text):
    assert intent(request_text) == 'letter'


def test_purpose(client, auth, db, demo, tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), 'library_roots', [tmp_path])
    versions = []
    for title in ['Общий бланк', 'Ответ на претензию']:
        version = _upload(client, auth, title + '.docx', _word_form(title, 'Текст письма: _____'))
        _approve_letter(client, auth, version)
        versions.append(version)
    ctx = context(db, demo)
    for subject, expected in zip(['О поставке', 'Ответ на претензию № 28'], versions, strict=True):
        ref = create_letter_draft.handler(ctx, LetterArgs(subject=subject, body=['Просим рассмотреть обращение.']))
        assert db.get(Document, uuid.UUID(ref['id'])).data['library_form']['version_id'] == expected


def test_future_order(db, demo):
    project = ConstructionObject(organization_id=demo.id, name='Север')
    person = Person(organization_id=demo.id, full_name='Будущий Директор')
    db.add_all([project, person])
    db.flush()
    db.add(Appointment(organization_id=demo.id, object_id=project.id, person_id=person.id,
        role='signer', order_number='90', order_date=date.today() + timedelta(days=20)))
    db.flush()
    ctx = context(db, demo)
    ctx.focus['object'] = str(project.id)
    ref = create_letter_draft.handler(ctx, LetterArgs(subject='О работах', body=['Текст.']))
    assert 'Будущий' not in db.get(Document, uuid.UUID(ref['id'])).data['signer_name']


def test_revision_origin(db, demo):
    ctx = context(db, demo)
    ref = create_letter_draft.handler(ctx, LetterArgs(subject='Тема', body=['Текст.']))
    doc = db.get(Document, uuid.UUID(ref['id']))
    revise_letter(db, ctx.storage, doc, {'subject': 'Тема', 'body': ['Правка.']}, actor='agent:assistant')
    assert doc.data['revisions'][-1]['changed_fields'] == ['body']
    assert all(row['status'] != 'user_confirmed' for row in doc.data['field_evidence'])


def test_contract_chain(db, demo):
    from bis.agents.builtin_tools import find_documents
    from bis.agents.grounding import authoring_sources
    from bis.agents.tools_control import get_document

    ctx = context(db, demo)
    project = ConstructionObject(organization_id=demo.id, name='Север')
    db.add(project)
    db.flush()
    bind_context(db, demo.id, project.id)
    for status in ('active', 'terminated'):
        contract = Contract(organization_id=demo.id, object_id=project.id, number=status, kind='general', status=status)
        db.add(contract)
        db.flush()
        db.add(ContractObligation(organization_id=demo.id, contract_id=contract.id, description='Этап ' + status,
            due_date=date(2030, 1, 15), source_clause='4.8'))
    db.flush()
    ctx.draft_task = {'kind': 'letter'}
    output = authoring_sources(ctx, {t.name: t for t in (find_documents, get_document)}, 'Письмо о сроках')
    assert 'Этап active' in output and '4.8' in output and 'Этап terminated' not in output


def test_chat_links_named_project_to_letter_and_download(client, auth, db, demo, tmp_path, monkeypatch):
    import io
    import os
    from pathlib import Path

    from docx import Document as Word

    from bis.llm.gateway import LLMGateway, ProviderEntry, set_gateway
    from bis.llm.providers.offline import ScriptedProvider
    from bis.llm.types import Message, ToolCall
    from bis.models import Counterparty

    monkeypatch.setattr(get_settings(), 'library_roots', [tmp_path])
    letterhead = Word()
    header = letterhead.sections[0].header.paragraphs[0]
    header.add_run('СЕВЕРНЫЕ ПРОЕКТЫ    /    УЧЕБНЫЙ БЛАНК').bold = True
    letterhead.sections[0].footer.paragraphs[0].text = 'Учебный документ · для проверки BIS'
    for label in ('Отправитель', 'Адресат', 'Тема письма', 'Текст письма', 'ФИО подписанта'):
        letterhead.add_paragraph(label + ': ______')
    buf = io.BytesIO()
    letterhead.save(buf)
    version = _upload(client, auth, 'Письмо дирекции.docx', buf.getvalue())
    _approve_letter(client, auth, version)
    cp = Counterparty(organization_id=demo.id, name='ООО «Полярная долина»')
    db.add(cp)
    db.flush()
    project = ConstructionObject(organization_id=demo.id, name='Хандыга', developer_id=cp.id)
    db.add_all([project, ConstructionObject(organization_id=demo.id, name='Дальний')])
    db.flush()
    contract = Contract(organization_id=demo.id, object_id=project.id, counterparty_id=cp.id,
                        number='71-С', kind='general')
    db.add(contract)
    db.flush()
    db.add(ContractObligation(organization_id=demo.id, contract_id=contract.id, description='Сдать первый этап',
                              due_date=date(2030, 8, 17), source_clause='п. 7.3'))
    db.commit()
    provider = ScriptedProvider([Message(role='assistant', tool_calls=[ToolCall('create', 'create_letter_draft',
        {'subject': 'О продлении сроков работ', 'addressee': ['Неверный адресат'],
         'body': ['Просим рассмотреть возможность продления срока работ по договору № 71-С.',
                  'Предлагаем согласовать новый график выполнения первого этапа.']})]), 'Черновик создан.'])
    set_gateway(LLMGateway(entries={'test': ProviderEntry(provider, 'confidential')}))
    response = client.post('/api/chat', headers=auth, json={'workspace': 'executive',
        'message': 'Подготовь письмо заказчику по объекту Хандыга о необходимости продления сроков работ'})
    assert response.status_code == 200, response.text
    reply = response.json()
    ref = reply['documents'][0]
    assert ref['kind'] == 'letter' and ref['basis']['library_form']['version_id'] == version
    assert any('Сдать первый этап' in m.content and 'п. 7.3' in m.content for m in provider.calls[0]['messages'])
    assert any(v['field'] == 'obligation' and v['value']['due'] == '2030-08-17' for v in ref['related_values'])
    result = client.get('/api/documents/' + ref['id'] + '/file', headers={**auth, 'X-BIS-Project': str(project.id)})
    assert result.status_code == 200
    word = Word(io.BytesIO(result.content))
    assert word.sections[0].header.paragraphs[0].runs[0].bold
    assert word.sections[0].footer.paragraphs[0].text == 'Учебный документ · для проверки BIS'
    text = '\n'.join(p.text for p in word.paragraphs)
    assert cp.name in text and 'Неверный адресат' not in text and '71-С' in text and 'новый график' in text
    if path := os.environ.get('BIS_CHAT_LETTER'):
        Path(path).write_bytes(result.content)


def test_confirmed_purpose_overrides_filename_and_is_reused(client, auth, db, demo, tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), 'library_roots', [tmp_path])
    first = _upload(client, auth, 'Серия А.docx', _word_form('Дирекция А', 'Текст письма: _____'))
    second = _upload(client, auth, 'Серия Б.docx', _word_form('Дирекция Б', 'Текст письма: _____'))
    for version in [first, second]:
        _approve_letter(client, auth, version)
    path = f'/api/libraries/versions/{second}/letter-purpose'
    assert client.patch(path, headers=auth, json={'purpose': 'claim_reply'}).status_code == 200
    for request_text, expected in [('Ответь на претензию заказчика', second), ('Составь письмо', first)]:
        ctx = context(db, demo)
        ctx.draft_task = {'kind': 'letter', 'request': request_text}
        ref = create_letter_draft.handler(ctx, LetterArgs(subject='О поставке', body=['Текст ответа.']))
        assert ref['basis']['library_form']['version_id'] == expected


def test_linked_correspondence_excludes_replaced_and_foreign_sources(db, demo):
    from bis.models import DocumentLink
    from bis.services.authoring_context import linked_values

    ctx = context(db, demo)
    project = ConstructionObject(organization_id=demo.id, name='Участок А')
    other = ConstructionObject(organization_id=demo.id, name='Участок Б')
    db.add_all([project, other])
    db.flush()
    docs = [Document(organization_id=demo.id, object_id=p.id, kind='incoming_letter', source='uploaded',
                     title=str(i), status=status) for i, (p, status) in enumerate([
                         (project, 'signed'), (project, 'signed'), (project, 'replaced'), (other, 'signed')])]
    db.add_all(docs)
    db.flush()
    for doc in docs[1:]:
        db.add(DocumentLink(organization_id=demo.id, from_document_id=docs[0].id,
                            to_document_id=doc.id, relation='letter', ref_number=doc.title))
    db.flush()
    ctx.selected_document = str(docs[0].id)
    rows, sources = linked_values(ctx, bind_context(db, demo.id, project.id), 'Подготовь ответ')
    assert sources == [docs[0].id, docs[1].id]
    assert len(rows) == 1 and rows[0]['value']['to'] == str(docs[1].id)


def test_withdrawn_contract_cannot_supply_customer(db, demo):
    from bis.models import Counterparty

    ctx = context(db, demo)
    project = ConstructionObject(organization_id=demo.id, name='Площадка № 9')
    customer = Counterparty(organization_id=demo.id, name='Прежний заказчик')
    db.add_all([project, customer])
    db.flush()
    old = Document(organization_id=demo.id, object_id=project.id, title='Старая редакция',
                   kind='contract', status='replaced', source='uploaded')
    db.add(old)
    db.flush()
    contract = Contract(organization_id=demo.id, object_id=project.id, number='88', document_id=old.id,
                        kind='general', counterparty_id=customer.id)
    db.add(contract)
    db.flush()
    bind_context(db, demo.id, project.id)
    ctx.draft_task = {'kind': 'letter', 'request': 'Подготовь письмо заказчику'}
    args = LetterArgs(subject='Об изменениях', body=['Просим уточнить график.'], addressee=['Выдуманный'])
    ref = create_letter_draft.handler(ctx, args)
    doc = db.get(Document, uuid.UUID(ref['id']))
    assert doc.contract_id is None and doc.data['addressee'] == ['[Адресат: уточнить по договору]']
    with pytest.raises(ValueError, match='отозван'):
        create_letter_draft.handler(ctx, args.model_copy(update={'contract_id': str(contract.id)}))


def test_conflicting_contracts_expose_numbers_without_selecting_first(db, demo):
    from bis.models import Counterparty

    ctx = context(db, demo)
    customer = Counterparty(organization_id=demo.id, name='Север')
    db.add(customer)
    db.flush()
    project = ConstructionObject(organization_id=demo.id, name='Речной', developer_id=customer.id)
    db.add(project)
    db.flush()
    for number in ['41', '82']:
        db.add(Contract(organization_id=demo.id, object_id=project.id, number=number,
                        kind='general', counterparty_id=customer.id))
    db.flush()
    bind_context(db, demo.id, project.id)
    ctx.draft_task = {'kind': 'letter', 'request': 'Составь письмо заказчику'}
    ref = create_letter_draft.handler(ctx, LetterArgs(subject='О сроках', body=['Уточните сроки.']))
    doc = db.get(Document, uuid.UUID(ref['id']))
    assert doc.contract_id is None
    row = next(r for r in doc.data['field_evidence'] if r['field'] == 'contract')
    assert row['status'] == 'conflict' and len(row['conflicts']) == 2
