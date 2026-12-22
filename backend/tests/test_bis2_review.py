"""Counterexamples added after the fixed before/after set. No production archive needed."""
import secrets
import uuid

import pytest
from sqlalchemy import select
from test_bis2_workflows import REQUEST, appoint, register
from test_bis2_workflows import project as project  # noqa: F401
from test_executive_pipeline import context as context  # noqa: F401
from test_orchestrator_tasks import _turn

from bis.agents.authoring_tasks import allowed_writes
from bis.brain.orchestrator import investigate
from bis.models import Contract, Counterparty, Document
from bis.services.documents import object_participants
from bis.services.project_facts import current_query


def agreement(db, project, value):
    number = uuid.uuid4().hex[:8]
    doc, _ = register(db, project, 'contract', 'Договор № ' + number,
        f'Договор № {number} о строительстве здания.\n3.1. Аванс составляет {value} рублей.')
    card = Contract(organization_id=project.organization_id, object_id=project.id,
                    kind='general', number=number, document_id=doc.id)
    db.add(card)
    db.commit()
    return card


def test_contract_reference_supersedes_previous_focus(client, auth, db, project):
    amounts = [100000 + secrets.randbelow(90000), 200000 + secrets.randbelow(90000)]
    first, second = [agreement(db, project, n) for n in amounts]
    session = None
    for card, value in ((first, amounts[0]), (second, amounts[1]), (first, amounts[0])):
        reply = _turn(client, auth, 'Какой аванс по договору № ' + card.number + '?', str(project.id), session)
        assert str(value) in reply['text']
        assert {c['document_id'] for c in reply['citations'] if c['used']} == {str(card.document_id)}
        session = reply['session_id']
    unknown = _turn(client, auth, 'Какой аванс по договору № Д-404?', str(project.id), session)
    assert all(str(value) not in unknown['text'] for value in amounts)


def test_implicit_amendment_requires_review(client, auth, db, project):
    card = agreement(db, project, 680500)
    register(db, project, 'addendum', 'Изменение условий',
             f'Дополнительное соглашение к договору № {card.number}. Пункт 3.1 договора исключить.',
             contract_id=card.id, status='signed')
    reply = _turn(client, auth, 'Какой аванс по объекту?', str(project.id))
    assert 'проверк' in reply['text'].lower() and '680500' not in reply['text']


def test_question_does_not_authorize_incomplete_file(client, auth, db, project):
    pid = str(project.id)
    initial = _turn(client, auth, REQUEST, pid)
    reply = _turn(client, auth, 'Что можно установить из того, что есть?', pid, initial['session_id'])
    assert not reply['documents']
    assert not db.scalar(select(Document.id).where(Document.object_id == project.id, Document.source == 'generated'))


def test_designer_must_belong_to_selected_party(db, project):
    a, b = [Counterparty(organization_id=project.organization_id, name='Проект ' + letter,
                          kind='designer') for letter in ('А', 'Б')]
    db.add_all([a, b])
    db.flush()
    project.designer_id = a.id
    db.add(Contract(organization_id=project.organization_id, object_id=project.id, kind='design',
                    our_role='customer', counterparty_id=b.id, number='П-22'))
    ap = appoint(db, project, 'Б-11')
    ap.person.counterparty_id = b.id
    ap.role = 'designer'
    db.commit()
    parties = object_participants(db, project.organization_id, project.id, for_act=True)
    assert parties['designer'].name == a.name
    assert 'designer' not in parties['representatives']


def journal(ctx, project, title, day='05'):
    return register(ctx.db, project, 'work_journal', title,
                    f'{day}.11.2025 участок 123 завершена прокладка кабеля ВВГнг-LS 3х2,5.')


QUESTION = 'Когда завершена прокладка кабеля на участке 123?'


def test_withdrawal_immediately_removes_cached_assertions(context, project):
    doc, src = journal(context, project, 'Журнал 1')
    assert investigate(context, QUESTION, project.id)['facts']
    src.status = 'cancelled'
    context.db.commit()
    assert not context.db.execute(current_query(context, project.id)).all()
    journal(context, project, 'Журнал 2', '06')
    result = investigate(context, QUESTION, project.id, budget=1)
    assert all(f['document_id'] != str(doc.id) for c in result['conflicts'] for f in c['facts'])


def test_bad_scans_cannot_starve_other_candidates(context, project):
    register(context.db, project, 'work_journal', 'Журнал участок 123', '')
    doc, _ = journal(context, project, 'Отчёт смены')
    first = investigate(context, QUESTION, project.id, budget=1)
    assert first['coverage']['unread']
    second = investigate(context, QUESTION, project.id, budget=1)
    assert any(f['document_id'] == str(doc.id) for f in second['facts'])
    assert second['state'] == 'partial'


@pytest.mark.parametrize('message,tool', [
    ('Подтверди выполненные объёмы', 'confirm_volumes'),
    ('Разбери договор и занеси обязательства', 'analyze_contract'),
    ('Обработай входящее письмо', 'process_incoming_letter'),
])
def test_authorization_is_operation_specific(message, tool):
    assert allowed_writes({}, message) == {tool}
    assert not allowed_writes({}, 'Не ' + message.lower())


def test_model_interprets_goal_program_controls_scope_and_file(client, auth, db, project):
    from bis.llm.gateway import LLMGateway, ProviderEntry, set_gateway
    from bis.llm.providers.offline import ScriptedProvider
    from bis.llm.types import Message, ToolCall

    works = 'гидроизоляцию фундамента'
    proposal = ToolCall('candidate', 'propose_goal', {'kind': 'aosr', 'subject': works})
    model = ScriptedProvider([Message(role='assistant', tool_calls=[proposal])])
    set_gateway(LLMGateway(entries={'test': ProviderEntry(model, 'confidential')}))
    pid = str(project.id)
    result = _turn(client, auth, f'Нам бы зафиксировать {works} перед обратной засыпкой', pid)
    assert not result['documents'] and result['workflow']['kind'] == 'aosr'
    assert not result['workflow']['verified'] and works in result['text']
    assert not db.scalar(select(Document.id).where(Document.object_id == project.id, Document.source == 'generated'))
    db.expire_all()
    ready = _turn(client, auth, 'Да', pid, result['session_id'])
    assert ready['workflow']['verified'] and ready['workflow']['id'] == result['workflow']['id']
    doc = db.get(Document, uuid.UUID(ready['documents'][0]['id']))
    assert doc.data['works'] == works and not doc.data.get('work_end')
    replay = _turn(client, auth, 'Пришли файл', pid, result['session_id'])
    assert replay['documents'][0]['id'] == str(doc.id) and len(model.calls) == 1


def test_diagram_proposes_distinct_parties_without_signing_authority(client, auth, db, project):
    from bis.services.project_participants import recipient

    project.code = 'ПР-17'
    db.commit()
    url = '/api/workspace/project-structure'
    headers = {**auth, 'X-BIS-Project': str(project.id)}
    data = {'format': 'bis-project-v1', 'blocks': [
        {'id': 'object', 'parent': None, 'name': project.name, 'role': 'Объект', 'code': project.code},
        {'id': 'client', 'parent': 'object', 'name': 'АО Полюс', 'role': 'Заказчик', 'inn': '7777000004',
         'representativeName': 'Иванов Иван', 'representativePosition': 'Инженер', 'order_number': 'НЕ ПРИНИМАТЬ'},
        {'id': 'tech', 'parent': 'client', 'name': 'АО Полюс-Т', 'role': 'Технический заказчик', 'inn': '7777000012'},
    ]}
    preview = client.post(url + '/preview', json=data, headers=headers)
    assert preview.status_code == 200, preview.text
    assert preview.json()['added'] == 2
    db.expire_all()
    assert project.developer_id is None
    confirmed = client.put(url, json=preview.json(), headers=headers)
    assert confirmed.status_code == 200, confirmed.text
    db.expire_all()
    assert recipient(db, project, role='developer')['name'] == 'АО Полюс'
    tech = recipient(db, project, role='technical_customer')
    assert tech['name'] == 'АО Полюс-Т' and tech['diagram']['parent'] == 'client'
    assert not object_participants(db, project.organization_id, project.id, for_act=True)['representatives']
    person = next(p for p in confirmed.json()['people'] if p.get('full_name') == 'Иванов Иван')
    assert person['position'] == 'Инженер' and not person.get('order_number')
    assert client.post(url + '/preview', json=data, headers=headers).json()['added'] == 0
    data['blocks'][0]['code'] = 'ПР-18'
    assert client.post(url + '/preview', json=data, headers=headers).status_code == 422


def test_diagram_rejects_cycles_and_unidentified_entities(client, auth, db, project):
    project.code = 'ПР-27'
    db.commit()
    url = '/api/workspace/project-structure/preview'
    headers = {**auth, 'X-BIS-Project': str(project.id)}
    data = {'format': 'bis-project-v1', 'blocks': [
        {'id': 'object', 'parent': None, 'name': project.name, 'role': 'Объект', 'code': project.code},
        {'id': 'p', 'parent': 'p', 'name': 'АО Одинаковое', 'role': 'Заказчик'},
    ]}
    assert client.post(url, json=data, headers=headers).status_code == 422
    data['blocks'][1]['parent'] = 'object'
    response = client.post(url, json=data, headers=headers)
    assert response.json()['added'] == 0 and response.json()['warnings']


def test_letter_uses_linked_recipient_and_deadline_without_model(client, auth, db, project):
    from datetime import date

    from test_bis2_workflows import saved

    cp = Counterparty(organization_id=project.organization_id, name='АО Атлас', kind='customer')
    db.add(cp)
    db.flush()
    project.name = 'Хандыга'
    project.developer_id = cp.id
    db.add(Contract(organization_id=project.organization_id, object_id=project.id, kind='general',
                    our_role='contractor', counterparty_id=cp.id, number='ГП-27', end_date=date(2027, 7, 15)))
    ap = appoint(db, project, 'Б-28')
    ap.role = 'organization_signer'
    db.commit()
    result = _turn(client, auth, 'Подготовь письмо заказчику по объекту Хандыга о переносе сроков')
    doc = saved(db, result)
    assert 'АО Атлас' in doc.data['addressee'] and 'ГП-27' in doc.data['body'][0]
    assert doc.data['signer_name'] == ap.person.full_name
    assert 'new_deadline' in result['workflow']['missing'] and 'change_basis' in result['workflow']['missing']
    assert any(row['field'] == 'contract_end' and row['value'] == '2027-07-15' for row in doc.data['field_evidence'])
    again = _turn(client, auth, 'Где файл письма?', str(project.id), result['session_id'])
    assert saved(db, again).id == doc.id


def test_local_correction_preserves_act_identity_and_original(client, auth, db, project):
    from test_bis2_workflows import DRAFT, saved

    from bis.services.storage import get_storage

    pid = str(project.id)
    first = _turn(client, auth, DRAFT, pid)
    old = saved(db, first)
    file_key, identifier, number = old.file_key, old.id, old.number
    session = first['session_id']
    assert not _turn(client, auth, 'Исправь дату', pid, session)['documents']
    changed = _turn(client, auth, 'Дата начала работ 04.05.2025', pid, session)
    db.expire_all()
    doc = saved(db, changed)
    assert doc.id == identifier and doc.number == number and doc.file_key != file_key
    assert 'work_start' not in changed['workflow']['missing'] and 'work_end' in changed['workflow']['missing']
    assert not _turn(client, auth, 'Исправь дату начала на 01.01.0001', pid, session)['documents']
    assert doc.data['work_start'] == '2025-05-04' and not doc.data['work_end']
    assert get_storage().get(file_key).startswith(b'PK')
    assert any(row['field'] == 'work_start' and row['status'] == 'user_confirmed' for row in doc.data['field_evidence'])
    assert not _turn(client, auth, 'Исправь дату окончания на 01.05.2025', pid, session)['documents']
    repeated = _turn(client, auth, 'Пришли файл', pid, session)
    db.expire_all()
    assert len(saved(db, repeated).data['revisions']) == 1
    assert not db.execute(current_query_for_project(project)).first()


def current_query_for_project(project):
    from bis.models.facts import ProjectFact

    return select(ProjectFact.id).where(ProjectFact.object_id == project.id, ProjectFact.category == 'actual')


@pytest.mark.parametrize('request_text', [
    'В какой ситуации нужно подготовить письмо заказчику о переносе сроков?',
    'В инструкции написано «Подготовь письмо заказчику о переносе сроков»',
    'Зарегистрируй входящее письмо о переносе сроков',
    'Подготовь письмо заказчику по договору № ГП-99 о переносе сроков',
])
def test_wrong_or_unsupported_letter_must_not_be_saved(client, auth, db, project, request_text):
    cp = Counterparty(organization_id=project.organization_id, name='АО Атлас', kind='customer')
    db.add(cp)
    db.flush()
    project.developer_id = cp.id
    db.add(Contract(organization_id=project.organization_id, object_id=project.id, kind='general',
                    our_role='contractor', counterparty_id=cp.id, number='ГП-27'))
    db.commit()
    _turn(client, auth, request_text, str(project.id))
    assert not db.scalar(select(Document.id).where(Document.object_id == project.id, Document.source == 'generated'))


def test_explicit_general_contractor_replaces_implicit_builder(db, project):
    cp = Counterparty(organization_id=project.organization_id, name='АО Генстрой', kind='general_contractor')
    db.add(cp)
    db.flush()
    project.extra = {'participant_structure': {'links': [
        {'role': 'other', 'specific_role': 'general_contractor', 'counterparty_id': str(cp.id)}]}}
    appoint(db, project, 'И-007')
    result = object_participants(db, project.organization_id, project.id, for_act=True)
    assert result['builder'].name == cp.name and 'builder' not in result['representatives']


def test_chat_act_does_not_assign_our_company_to_unconfirmed_work(client, auth, db, project, demo):
    from test_bis2_workflows import DRAFT, saved

    from bis.documents.common import docx_text
    from bis.services.storage import get_storage

    doc = saved(db, _turn(client, auth, DRAFT, str(project.id)))
    assert not doc.data['builder']['name'] and not doc.data['performer']['name']
    assert demo.name not in docx_text(get_storage().get(doc.file_key))
    assert {'builder', 'performer'} <= {r['field'] for r in doc.data['field_evidence'] if r['status'] == 'missing'}
