"""End-to-end synthetic acceptance for a requested letter without template instructions."""

import io
import os
import uuid
from pathlib import Path

from docx import Document as Word
from test_adaptive_authoring import context
from test_library_docx_authoring import _approve_letter, _upload

from bis.agents.builtin_tools import LetterArgs, create_letter_draft
from bis.config import get_settings
from bis.models import ConstructionObject, Contract, Counterparty, Document


def test_requested_customer_letter_uses_org_form_and_project_context(client, auth, db, demo, tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), 'library_roots', [tmp_path])
    letterhead = Word()
    letterhead.sections[0].header.paragraphs[0].text = 'УЧЕБНЫЙ ФИРМЕННЫЙ БЛАНК'
    letterhead.add_paragraph('Отправитель: _____')
    letterhead.add_paragraph('Адресат: _____')
    letterhead.add_paragraph('Тема письма: _____')
    letterhead.add_paragraph('Текст письма: _____')
    letterhead.add_paragraph('ФИО подписанта: _____')
    original = io.BytesIO()
    letterhead.save(original)
    version = _upload(client, auth, 'Фирменный бланк письма.docx', original.getvalue())
    _approve_letter(client, auth, version)

    customer = Counterparty(organization_id=demo.id, name='ООО Учебный заказчик', inn='7700000001')
    project = ConstructionObject(organization_id=demo.id, name='Учебный объект Хандыга')
    db.add_all([customer, project])
    db.flush()
    project.developer_id = customer.id
    contract = Contract(organization_id=demo.id, object_id=project.id, counterparty_id=customer.id,
                        number='15', kind='general', our_role='contractor')
    db.add(contract)
    db.flush()
    ctx = context(db, demo)
    ctx.focus['object'] = str(project.id)
    ctx.draft_task = {'kind': 'letter', 'request': 'Подготовь письмо заказчику по объекту Хандыга о продлении сроков'}
    result = create_letter_draft.handler(ctx, LetterArgs(subject='О продлении сроков работ',
        body=['Просим рассмотреть продление сроков работ по договору № 15.']))
    created = db.get(Document, uuid.UUID(result['id']))
    assert created.contract_id == contract.id
    assert created.data['library_form']['version_id'] == version
    assert created.data['addressee'] == ['ООО Учебный заказчик']
    content = ctx.storage.get(created.file_key)
    output = Word(io.BytesIO(content))
    assert output.sections[0].header.paragraphs[0].text == 'УЧЕБНЫЙ ФИРМЕННЫЙ БЛАНК'
    assert any(p.text.startswith('Отправитель: ') and demo.name in p.text for p in output.paragraphs)
    assert 'Адресат: ООО Учебный заказчик' in [p.text for p in output.paragraphs]
    assert 'Тема письма: О продлении сроков работ' in [p.text for p in output.paragraphs]
    assert 'Текст письма: Просим рассмотреть продление сроков работ по договору № 15.' in [p.text for p in output.paragraphs]
    assert 'ФИО подписанта: [Подписант: уточнить]' in [p.text for p in output.paragraphs]
    signer = next(row for row in created.data['field_evidence'] if row['field'] == 'signer')
    assert signer['status'] == 'missing'
    if destination := os.environ.get('BIS_ACCEPTANCE_ARTIFACT'):
        Path(destination).write_bytes(content)
