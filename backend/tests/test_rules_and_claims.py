
from test_adaptive_authoring import context
from test_library_docx_authoring import _upload, _word_form

from bis.agents.builtin_tools import LetterArgs, create_letter_draft
from bis.config import get_settings
from bis.models import ConstructionObject, Document, DocumentLink
from bis.services.authoring_context import linked_values
from bis.services.claim_checks import check_claims, model_reviews
from bis.services.library_access import bind_context


def test_claim_verification():
    sources = [{'content': 'Договор заключен на 14 дней. Оплата произведена?'}]
    text = 'Договор заключен на 14 дней [1]. Договор заключен на 23 дня [1]. Оплата произведена. Нет [2]. Договор не заключен [1].'
    reviews = model_reviews(text, sources, [
        dict(index=5, ref=1, verdict='contradicts', quote='Договор заключен на 14 дней.'),
        dict(index=5, ref=1, verdict='supports', quote='Договор не заключен.')])
    rows = check_claims(text, sources, reviews)
    assert [r['status'] for r in rows] == ['quoted', 'number_mismatch', 'review', 'invalid_reference', 'conflict']
    assert len(rows[-1]['interpretations']) == 1
    sources[0]['status'] = 'replaced'
    assert check_claims(text, sources)[0]['status'] == 'invalid_reference'


def test_deep_path(db, demo):
    ctx = context(db, demo)
    project = ConstructionObject(organization_id=demo.id, name='Площадка')
    db.add(project)
    db.flush()
    docs = [Document(organization_id=demo.id, object_id=project.id, kind='incoming_letter', source='uploaded',
                     title=str(i), status='signed') for i in range(7)]
    docs[5].status = 'replaced'
    db.add_all(docs)
    db.flush()
    for a, b in [(0, 1), (2, 1), (2, 3), (3, 4), (4, 5), (0, 5), (5, 6)]:
        db.add(DocumentLink(organization_id=demo.id, from_document_id=docs[a].id,
                            to_document_id=docs[b].id, relation='letter', ref_number=str(b)))
    db.flush()
    ctx.selected_document = str(docs[0].id)
    rows, sources = linked_values(ctx, bind_context(db, demo.id, project.id), 'Ответ')
    assert rows[-1]['value']['titles'] == ['0', '1', '2', '3', '4']
    assert docs[4].id in sources and docs[6].id not in sources


def test_regulation(client, auth, db, demo, tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), 'library_roots', [tmp_path])
    quote = 'В письмах обязательно указание номера.'
    version = _upload(client, auth, 'Регламент.docx', _word_form(quote))
    url = f'/api/libraries/versions/{version}'
    response = client.patch(url + '/classification', headers=auth, json={'category': 'workflow_rule'})
    assert response.status_code == 200, response.text
    def submit(items=None):
        return client.post(url + '/rules', headers=auth, json={'items': items} if items is not None else None)
    proposal = submit()
    assert proposal.status_code == 200, proposal.text
    assert proposal.json()['items'][0]['quote'] == quote
    assert submit([{'quote': 'Несуществующее требование'}]).status_code == 422
    item = {'quote': quote, 'kind': 'letter'}
    assert submit([item]).status_code == 200
    ctx = context(db, demo)
    ref = create_letter_draft.handler(ctx, LetterArgs(subject='О работах', body=['Текст.']))
    db.commit()
    path = '/api/documents/' + ref['id']
    def approve():
        return client.post(path + '/approve', headers=auth)
    assert 'ручную' in approve().text
    current = client.get(path + '/rule-checks', headers=auth).json()
    assert current['checks'][0]['status'] == 'manual'
    assert client.post(path + '/review-rules', headers=auth, json=current).status_code == 200
    edit = client.patch(path + '/letter-draft', headers=auth, json={'body': ['Новая редакция.']})
    assert edit.status_code == 200, edit.text
    assert 'ручную' in approve().text
    assert client.post(path + '/review-rules', headers=auth, json=current).status_code == 409
    current = client.get(path + '/rule-checks', headers=auth).json()
    assert submit([{**item, 'check': 'contains', 'target': '1234'}]).status_code == 200
    assert 'Нарушены' in approve().text
    assert client.post(path + '/review-rules', headers=auth, json=current).status_code == 409
    assert submit([]).status_code == 200
    assert client.get(path + '/rule-checks', headers=auth).json()['checks'] == []


def test_semantic_checks_are_advisory():
    from bis.llm.gateway import LLMGateway, ProviderEntry
    from bis.llm.providers.offline import ScriptedProvider
    from bis.services.corporate_rules import interpret, proposals

    quote = 'При отсрочке свыше месяца получить согласие дирекции.'
    provider = ScriptedProvider([
        '{"rules":[{"quote":"' + quote + '","kind":"letter"},{"quote":"Выдуманная обязанность"}]}',
        '{"items":[{"index":0,"field":"body","quote":"перенос на два месяца","verdict":"unclear"},'
        '{"index":0,"field":"body","quote":"согласовано","verdict":"supports"}]}'])
    gateway = LLMGateway(entries={'test': ProviderEntry(provider, 'confidential')})
    result = proposals([(quote, 7)], gateway)
    assert len(result['items']) == 1, result
    assert result['items'][0]['page'] == 7
    checks = [{**result['items'][0], 'status': 'manual'}]
    advice = interpret(checks, {'body': ['Предлагаем перенос на два месяца.']}, gateway)
    assert len(advice) == 1 and advice[0]['verdict'] == 'unclear'
    assert checks[0]['status'] == 'manual'


def test_draft_references_keep_original_number():
    from bis.services.claim_checks import draft_checks

    data = {'works': 'Армирование плиты [7]. Монтаж окон [1].',
            'source_discovery': {'documents': [{'document': {
                'found': [{'n': 7, 'text': 'Армирование плиты.', 'page': 8}]}}]}}
    rows = draft_checks(data)
    assert rows[0]['page'] == 8 and rows[0]['status'] == 'quoted'
    assert rows[1]['status'] == 'invalid_reference'
