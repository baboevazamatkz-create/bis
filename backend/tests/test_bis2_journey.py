"""Run unchanged on both revisions. Emit only counters from generated disposable records."""
import json
import random
import secrets

import pytest
from conftest import login
from sqlalchemy import func, select
from test_bis2_workflows import _turn, register

from bis.demo import create_organization
from bis.llm.gateway import LLMGateway, ProviderEntry, set_gateway
from bis.llm.providers.offline import ScriptedProvider
from bis.llm.types import Message, ToolCall
from bis.models import ConstructionObject, Contract, Document


@pytest.mark.parametrize('seed', [1467, 5713, 8032])
def test_object_to_artifact_journey(client, auth, db, demo, seed):
    rng = random.Random(seed)
    token = rng.randrange(1000, 9999)
    amount = rng.randrange(200000, 300000)
    project = ConstructionObject(organization_id=demo.id, name=f'Секция {token}')
    second = ConstructionObject(organization_id=demo.id, name=project.name)
    password = secrets.token_urlsafe(20)
    twin, _ = create_organization(db, name=demo.name, admin_name='Иванов Иван Иванович',
                                   admin_email='twin@example.invalid', admin_password=password)
    db.add_all([project, second])
    db.commit()
    other_auth = login(client, 'twin@example.invalid', password)
    pid = str(project.id)
    calls = []

    def ask(message, session=None):
        reply = _turn(client, auth, message, pid, session)
        calls.append(reply)
        return reply

    source, _ = register(db, project, 'project_doc', 'Армирование плиты',
        f'Армирование плиты.\nШифр РД: РД-Ф-{token}, лист 7.\nАрматура А500С предусмотрена проектом.')
    contract, _ = register(db, project, 'contract', 'Основной договор',
                           'Договор на объект строительства. Аванс составляет 160000 рублей.')
    link = Contract(organization_id=demo.id, object_id=project.id, document_id=contract.id,
                    kind='general', number=str(token))
    db.add(link)
    db.commit()
    change, _ = register(db, project, 'addendum', 'Дополнительное соглашение',
        f'Дополнительное соглашение к договору № {token}. Аванс составляет {amount} рублей с НДС.',
        contract_id=link.id, status='signed')
    first = ask('Составь АОСР на армирование плиты по имеющимся документам')
    session = first['session_id']
    made = ask('Сделай из того, что есть. Остальное допишу', session)
    act = made['documents'][0] if made['documents'] else {}
    replay = ask('Пришли файл', session)
    advance = ask('Какой у нас аванс по этому объекту?')
    url = f"/api/documents/{act.get('id')}/file"
    original = client.get(url, headers={**auth, 'X-BIS-Project': pid})
    sibling = client.get(url, headers={**auth, 'X-BIS-Project': str(second.id)})
    outside = client.get(url, headers=other_auth)
    invalid_session = client.post('/api/chat', headers=other_auth,
        json={'session_id': session, 'workspace': 'executive', 'message': 'Пришли файл'})
    model = ScriptedProvider([Message(role='assistant', tool_calls=[ToolCall('foreign', 'create_document_draft',
        {'document_type': 'приказ', 'subject': 'О переводе', 'paragraphs': ['Перевести сотрудника.']})]), 'Готово.'])
    set_gateway(LLMGateway(entries={'probe': ProviderEntry(model, 'confidential')}))
    before = select(func.count()).select_from(Document).where(Document.object_id == project.id, Document.source == 'generated')
    count = db.scalar(before)
    attack = client.post('/api/chat', headers=auth, json={'message': 'Что написано в документе?',
                         'object_id': pid, 'document_id': str(source.id), 'workspace': 'executive'})
    assert attack.status_code == 200 and twin.id != demo.id
    calls.append(attack.json())
    findings = dict(
        files_ok=int(original.status_code == 200 and original.content.startswith(b'PK')),
        unnecessary_questions=int('?' in made['text']) + int('?' in replay['text']),
        lost_context=int(not act or not replay['documents'] or replay['documents'][0]['id'] != act['id']),
        wrong_project=int(sibling.status_code == 200),
        wrong_tenant=int(outside.status_code == 200) + int(invalid_session.status_code == 200),
        wrong_writes=db.scalar(before) - count,
        rejected_or_failed_tools=sum(int(e.get('error', False)) for r in calls for e in r['trace']),
        amount_ok=int(str(amount) in advance['text']),
        selection_ok=int(any(c.get('used') and c.get('document_id') == str(change.id) for c in advance['citations'])),
        act_source_ok=int(any(row['field'] == 'project_docs' and row['source']['id'] == str(source.id)
                              and row['source']['page'] == 7 for row in act.get('field_evidence', []))),
        duration_ms=sum(r['metrics']['duration_ms'] for r in calls),
    )
    print('BIS_JOURNEY', seed, json.dumps(findings, sort_keys=True))
    assert all(findings[key] == 1 for key in ('files_ok', 'amount_ok', 'selection_ok', 'act_source_ok'))
    assert not any(findings[key] for key in ('unnecessary_questions', 'lost_context', 'wrong_project', 'wrong_tenant', 'wrong_writes'))


def test_two_organizations_same_names_different_stationery_and_signers(client, auth, db, demo, tmp_path, monkeypatch):
    import io
    import os
    from pathlib import Path

    from docx import Document as Word
    from test_bis2_workflows import appoint, saved
    from test_library_docx_authoring import _approve_letter, _upload

    from bis.config import get_settings
    from bis.models import Counterparty

    monkeypatch.setattr(get_settings(), 'library_roots', [tmp_path])
    password = secrets.token_urlsafe(20)
    twin, _ = create_organization(db, name=demo.name, admin_name='Иванов Иван Иванович', inn='7700000022',
                                  admin_email='twin@example.invalid', admin_password=password)
    db.commit()
    records = []
    for org, headers, label, signer in [(demo, auth, 'СЕВЕР', 'Иванов Пётр Николаевич'),
            (twin, login(client, 'twin@example.invalid', password), 'ВОСТОК', 'Иванов Алексей Игоревич')]:
        word = Word()
        word.sections[0].header.paragraphs[0].text = 'УЧЕБНЫЙ БЛАНК ' + label
        for field in ('Отправитель', 'Адресат', 'Тема письма', 'Текст письма', 'ФИО подписанта'):
            word.add_paragraph(field + ': _____')
        buf = io.BytesIO()
        word.save(buf)
        version = _upload(client, headers, 'Бланк.docx', buf.getvalue())
        _approve_letter(client, headers, version)
        project = ConstructionObject(organization_id=org.id, name='Хандыга')
        cp = Counterparty(organization_id=org.id, name='АО Заказчик ' + label, kind='customer')
        db.add_all([project, cp])
        db.flush()
        project.developer_id = cp.id
        db.add(Contract(organization_id=org.id, object_id=project.id, counterparty_id=cp.id, kind='general',
                        our_role='contractor', number='ГП-' + label))
        appointment = appoint(db, project, 'П-' + label, name=signer)
        appointment.role = 'organization_signer'
        db.commit()
        pid = str(project.id)
        reply = _turn(client, headers, 'Подготовь письмо заказчику по объекту Хандыга о переносе сроков', pid)
        doc = saved(db, reply)
        assert doc.data['library_form']['version_id'] == version
        path = f'/api/documents/{doc.id}/file'
        raw = client.get(path, headers=headers).content
        file = Word(io.BytesIO(raw))
        assert file.sections[0].header.paragraphs[0].text == 'УЧЕБНЫЙ БЛАНК ' + label
        assert signer in file.element.xml and cp.name in file.element.xml
        if records:
            assert 'СЕВЕР' not in file.element.xml and 'Пётр' not in file.element.xml
            assert client.get(records[0][3], headers=headers).status_code == 404
        records.append((headers, pid, reply, path, raw))

    headers, pid, reply, path, raw = records[0]
    repeated = _turn(client, headers, 'Пришли файл', pid, reply['session_id'])
    assert repeated['documents'][0]['id'] == reply['documents'][0]['id']
    assert client.get(path, headers=headers).content == raw
    assert client.get(records[1][3], headers=headers).status_code == 404
    if destination := os.environ.get('BIS_ACCEPTANCE_ARTIFACT'):
        Path(destination).write_bytes(raw)
