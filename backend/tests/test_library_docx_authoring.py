"""Review, learn and fill unfamiliar Word forms using the library workflow."""
import io

from docx import Document as Word

from bis.config import get_settings
from bis.models import Organization


def _word_form(*labels):
    doc = Word()
    for label in labels:
        doc.add_paragraph(label)
    dest = io.BytesIO()
    doc.save(dest)
    return dest.getvalue()


def _upload(client, auth, name, raw):
    upload = client.post('/api/libraries/upload', headers=auth, data={'level': 'organization'},
                         files={'files': (name, raw)})
    assert upload.status_code == 201, upload.text
    connection = upload.json()['id']
    return client.get(f'/api/libraries/{connection}/files', headers=auth).json()[0]['active_version_id']


def _approve_letter(client, auth, version):
    path = f'/api/libraries/versions/{version}'
    prepared = client.post(path + '/prepare?kind=letter', headers=auth)
    assert prepared.status_code == 200, prepared.text
    proposal = prepared.json()
    body = {'kind': 'letter', 'mapping': {key: proposal[key] for key in ('format', 'entries', 'profile')}}
    preview = client.post(path + '/preview', headers=auth, json=body)
    assert preview.status_code == 200, preview.text[:300]
    body['preview_token'] = preview.headers['X-BIS-Form-Preview']
    approved = client.post(path + '/approve', headers=auth, json=body)
    assert approved.status_code == 200, approved.text


def test_approved_organization_letter_is_used_without_form_words(client, auth, db, demo, tmp_path, monkeypatch):
    from test_adaptive_authoring import context

    from bis.agents.builtin_tools import LetterArgs, create_letter_draft

    monkeypatch.setattr(get_settings(), 'library_roots', [tmp_path])
    version = _upload(client, auth, 'Фирменный бланк.docx',
                      _word_form('ФИРМЕННЫЙ БЛАНК', 'Тема письма: ______', 'Текст письма: ______'))
    _approve_letter(client, auth, version)
    ctx = context(db, demo)
    result = create_letter_draft.handler(ctx, LetterArgs(subject='О переносе сроков', body=['Просим продлить сроки.']))
    assert result['basis']['mode'] == 'approved_library_form'
    import uuid

    from bis.models import Document

    created = db.get(Document, uuid.UUID(result['id']))
    assert created.data['library_form']['version_id'] == version
    output = Word(io.BytesIO(ctx.storage.get(created.file_key)))
    lines = [p.text for p in output.paragraphs]
    assert 'ФИРМЕННЫЙ БЛАНК' in lines
    assert 'Тема письма: О переносе сроков' in lines
    assert 'Текст письма: Просим продлить сроки.' in lines


def test_selected_form_is_not_replaced_and_ambiguous_forms_are_reported(client, auth, db, demo, tmp_path, monkeypatch):
    from test_adaptive_authoring import context

    from bis.agents.builtin_tools import LetterArgs, create_letter_draft

    monkeypatch.setattr(get_settings(), 'library_roots', [tmp_path])
    first = _upload(client, auth, 'Обычный бланк.docx', _word_form('ОБЫЧНЫЙ', 'Тема письма: _____', 'Текст письма: _____'))
    second = _upload(client, auth, 'Специальный бланк.docx', _word_form('СПЕЦИАЛЬНЫЙ', 'Тема письма: _____', 'Текст письма: _____'))
    _approve_letter(client, auth, first)
    _approve_letter(client, auth, second)
    ctx = context(db, demo)
    args = {'subject': 'О сроках', 'body': ['Просим продлить срок.']}
    message, error = create_letter_draft.run(ctx, args)
    assert error and 'несколько подтверждённых форм' in message
    result = create_letter_draft.handler(ctx, LetterArgs(**args, form_version_id=second))
    assert result['basis']['library_form']['version_id'] == second
    import uuid

    from bis.models import Document

    created = db.get(Document, uuid.UUID(result['id']))
    text = '\n'.join(p.text for p in Word(io.BytesIO(ctx.storage.get(created.file_key))).paragraphs)
    assert 'СПЕЦИАЛЬНЫЙ' in text and 'ОБЫЧНЫЙ' not in text


def test_confirmed_preferred_letter_form_is_reused_and_rechecked(client, auth, db, demo, tmp_path, monkeypatch):
    from test_adaptive_authoring import context

    from bis.agents.builtin_tools import create_letter_draft

    monkeypatch.setattr(get_settings(), 'library_roots', [tmp_path])
    first = _upload(client, auth, 'Первый бланк.docx', _word_form('Тема письма: _____', 'Текст письма: _____'))
    second = _upload(client, auth, 'Второй бланк.docx', _word_form('Тема письма: _____', 'Текст письма: _____'))
    _approve_letter(client, auth, first)
    _approve_letter(client, auth, second)
    selected = client.post('/api/documents/forms/preference', headers=auth,
                           json={'kind': 'letter', 'version_id': second})
    assert selected.status_code == 200, selected.text
    db.expire(demo)
    ctx = context(db, demo)
    for _ in range(2):
        result, error = create_letter_draft.run(ctx, {'subject': 'О сроках', 'body': ['Текст.']})
        assert not error and second in result, result
    assert client.post(f'/api/libraries/versions/{second}/revoke', headers=auth).status_code == 200
    result, error = create_letter_draft.run(ctx, {'subject': 'О сроках', 'body': ['Текст.']})
    assert error and 'предпочтительная форма' in result


def test_explicit_chat_form_overrides_model_choice(client, auth, db, demo, tmp_path, monkeypatch):
    from bis.llm.gateway import LLMGateway, ProviderEntry, set_gateway
    from bis.llm.providers.offline import ScriptedProvider
    from bis.llm.types import Message, ToolCall

    monkeypatch.setattr(get_settings(), 'library_roots', [tmp_path])
    first = _upload(client, auth, 'Первый бланк.docx', _word_form('Тема письма: _____', 'Текст письма: _____'))
    second = _upload(client, auth, 'Второй бланк.docx', _word_form('Тема письма: _____', 'Текст письма: _____'))
    _approve_letter(client, auth, first)
    _approve_letter(client, auth, second)
    provider = ScriptedProvider([Message(role='assistant', tool_calls=[ToolCall('letter', 'create_letter_draft',
        {'subject': 'О сроках', 'body': ['Текст письма.'], 'form_version_id': first,
         'sample_id': 'несовместимый выбор модели'})]), 'Письмо создано.'])
    set_gateway(LLMGateway(entries={'test': ProviderEntry(provider, 'confidential')}))
    response = client.post('/api/chat', headers=auth, json={'workspace': 'executive',
        'message': 'Подготовь письмо о сроках', 'form_version_id': second})
    assert response.status_code == 200, response.text
    assert response.json()['documents'][0]['basis']['library_form']['version_id'] == second


def test_other_organization_cannot_use_approved_letter_form(client, auth, db, demo, tmp_path, monkeypatch):
    from test_adaptive_authoring import context

    from bis.agents.builtin_tools import create_letter_draft
    from bis.models import Organization

    monkeypatch.setattr(get_settings(), 'library_roots', [tmp_path])
    version = _upload(client, auth, 'Наш бланк.docx', _word_form('Тема письма: _____', 'Текст письма: _____'))
    _approve_letter(client, auth, version)
    other = Organization(name='Другая организация')
    db.add(other)
    db.flush()
    result, error = create_letter_draft.run(context(db, other), {
        'subject': 'О сроках', 'body': ['Текст.'], 'form_version_id': version})
    assert error and 'недоступна' in result


def test_broken_approved_form_does_not_silently_fall_back(client, auth, db, demo, tmp_path, monkeypatch):
    from test_adaptive_authoring import context

    from bis.agents.builtin_tools import create_letter_draft
    from bis.models.libraries import LibraryVersion

    monkeypatch.setattr(get_settings(), 'library_roots', [tmp_path])
    version = _upload(client, auth, 'Бланк.docx', _word_form('Тема письма: _____', 'Текст письма: _____'))
    _approve_letter(client, auth, version)
    db.get(LibraryVersion, __import__('uuid').UUID(version)).sha256 = '0' * 64
    db.flush()
    result, error = create_letter_draft.run(context(db, demo), {'subject': 'О сроках', 'body': ['Текст.']})
    assert error and 'оригинал формы изменился' in result


def test_library_classification_is_reviewable_without_approving_a_form(client, auth, db, demo, tmp_path, monkeypatch):
    import uuid

    from bis.models.libraries import LibraryVersion

    monkeypatch.setattr(get_settings(), 'library_roots', [tmp_path])
    version = _upload(client, auth, 'Фирменный бланк письма.docx',
                      _word_form('ООО Учебная организация', 'Тема письма: ____', 'Текст письма: ____'))
    item = db.get(LibraryVersion, uuid.UUID(version))
    assert item.mapping['classification']['category'] == 'blank_form'
    assert item.mapping['classification']['status'] == 'suggested'
    result = client.patch(f'/api/libraries/versions/{version}/classification', headers=auth,
                          json={'category': 'filled_template'})
    assert result.status_code == 200, result.text
    assert result.json()['status'] == 'confirmed'
    db.refresh(item)
    assert item.mapping['classification']['category'] == 'filled_template'
    assert item.approved_at is None


def test_ambiguous_document_classification_uses_only_confidential_capable_model():
    from types import SimpleNamespace

    from bis.services.source_classification import suggest

    class NoConfidentialModel:
        def has_capability(self, capability, task, sensitivity):
            assert (capability, task, sensitivity) == ('text', 'route', 'confidential')
            return []

        def complete(self, *args, **kwargs):
            raise AssertionError('Нельзя отправлять документ неподходящей модели')

    assert suggest('Неоднозначный текст', 'scan-01.docx', 'unknown', NoConfidentialModel())['category'] == 'other'

    class CapableModel(NoConfidentialModel):
        def has_capability(self, capability, task, sensitivity):
            return ['test']

        def complete(self, messages, **kwargs):
            assert kwargs['sensitivity'] == 'confidential'
            assert len(messages[1].content) < 3000
            return SimpleNamespace(message=SimpleNamespace(content='{"category":"workflow_rule","confidence":0.6}'))

    proposed = suggest('Неоднозначный текст', 'scan-01.docx', 'unknown', CapableModel())
    assert proposed == {'category': 'workflow_rule', 'method': 'model', 'status': 'suggested', 'confidence': 0.6}


def test_unfamiliar_letter_is_reviewed_saved_generated_and_learned(client, auth, db, demo, tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), 'library_roots', [tmp_path])
    db.get(Organization, demo.id).inn = '7701234567'
    db.commit()
    original = _word_form('Тема письма: ______', 'Текст письма: ______', 'ИНН нашей организации: ______')
    first = _upload(client, auth, 'Новое письмо.docx', original)
    path = f'/api/libraries/versions/{first}'
    prepared = client.post(path + '/prepare?kind=letter', headers=auth)
    assert prepared.status_code == 200, prepared.text
    prepared = prepared.json()
    assert prepared['layout'][0]['text'] == 'Тема письма: ______'
    assert {entry['field'] for entry in prepared['entries']} >= {'body', 'subject'}
    mapping = {key: prepared[key] for key in ('format', 'entries', 'profile')}
    body = {'kind': 'letter', 'mapping': mapping}
    assert client.post(path + '/approve', headers=auth, json=body).status_code == 400
    preview = client.post(path + '/preview', headers=auth, json=body)
    assert preview.status_code == 200, preview.text[:300]
    body['preview_token'] = preview.headers['X-BIS-Form-Preview']
    assert client.post(path + '/approve', headers=auth, json=body).status_code == 200
    assert client.get(path + '/review', headers=auth).json()['kind'] == 'letter'
    blank = client.post(path + '/generate', headers=auth, json={})
    assert blank.status_code == 200, blank.text[:300]
    blank_id = blank.headers['X-BIS-Document-Id']
    rejected = client.post(f'/api/documents/{blank_id}/approve', headers=auth)
    assert rejected.status_code == 400 and 'Нет данных' in rejected.text
    values = {entry['target']: 'Учебное сообщение' for entry in mapping['entries'] if entry['field'] == 'body'}
    result = client.post(path + '/generate', headers=auth, json={'values': values})
    assert result.status_code == 200, result.text[:300]
    paragraphs = [p.text for p in Word(io.BytesIO(result.content)).paragraphs]
    assert 'Текст письма: Учебное сообщение' in paragraphs
    assert 'ИНН нашей организации: 7701234567' in paragraphs
    fresh = client.post(path + '/generate', headers=auth, json={'values': values})
    assert fresh.status_code == 200
    fresh_id = fresh.headers['X-BIS-Document-Id']
    approved = client.post(f'/api/documents/{fresh_id}/approve', headers=auth)
    assert approved.status_code == 200, approved.text
    db.get(Organization, demo.id).inn = '7701234568'
    db.commit()
    stale_id = result.headers['X-BIS-Document-Id']
    stale = client.post(f'/api/documents/{stale_id}/approve', headers=auth)
    assert stale.status_code == 400 and 'Источники заполнения изменились' in stale.text
    second = _upload(client, auth, 'Похожее письмо.docx',
                     _word_form('Тема письма: __________', 'Текст письма: ______', 'ИНН нашей организации: ______'))
    learned = client.post(f'/api/libraries/versions/{second}/prepare?kind=letter', headers=auth).json()
    assert 'learned' in learned['origins'].values()
    third = _upload(client, auth, 'Изменённое письмо.docx', _word_form('Тема письма: ______', 'Текст письма: ______',
                                                                        'Другая структура документа'))
    changed = client.post(f'/api/libraries/versions/{third}/prepare?kind=letter', headers=auth).json()
    assert 'learned' not in changed['origins'].values()


def test_aook_preserves_merged_cells_and_shows_missing_fields(client, auth, tmp_path, monkeypatch):
    from bis.services import library_forms

    monkeypatch.setattr(get_settings(), 'library_roots', [tmp_path])
    doc = Word()
    doc.add_heading('Акт ответственных конструкций', level=1)
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).merge(table.cell(0, 1)).text = 'Разрешение на нагружение: ______'
    for name in sorted(library_forms.REQUIRED['aook'] - {'permit'}):
        doc.add_paragraph(library_forms.FIELDS[name] + ': ______')
    stream = io.BytesIO()
    doc.save(stream)
    version = _upload(client, auth, 'Учебный АООК.docx', stream.getvalue())
    path = f'/api/libraries/versions/{version}'
    prepared = client.post(path + '/prepare?kind=aook', headers=auth)
    assert prepared.status_code == 200, prepared.text
    payload = prepared.json()
    assert payload['layout'][1]['type'] == 'table'
    assert {entry['field'] for entry in payload['entries']} == library_forms.REQUIRED['aook']
    body = {'kind': 'aook', 'mapping': {key: payload[key] for key in ('format', 'entries', 'profile')}}
    preview = client.post(path + '/preview', headers=auth, json=body)
    assert preview.status_code == 200, preview.text[:300]
    expect = Word(io.BytesIO(preview.content)).tables[0]
    assert expect.cell(0, 0)._tc is expect.cell(0, 1)._tc
    body['preview_token'] = preview.headers['X-BIS-Form-Preview']
    assert client.post(path + '/approve', headers=auth, json=body).status_code == 200
    source_values = client.post(path + '/resolve', headers=auth, json=body)
    assert source_values.status_code == 200, source_values.text
    fields = source_values.json()['fields']
    assert any(row['field'] == 'permit' and row['state'] == 'missing' for row in fields.values())
