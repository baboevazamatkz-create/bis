"""A drawing name can be just its code. Match the work on the actual sheet."""
import io

import pytest
from docx import Document as Word
from test_bis2_workflows import DRAFT, REQUEST, register, saved
from test_bis2_workflows import project as project
from test_orchestrator_tasks import _turn

from bis.config import get_settings
from bis.rag.embeddings import get_embedder
from bis.rag.ingest import index_pages
from bis.rag.parsers import Page
from bis.services.storage import get_storage


def test_library_upload_to_act_without_work_in_filename(client, auth, db, project, tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), 'library_roots', [tmp_path])
    pid = str(project.id)
    quote = 'Армирование плиты.\nШифр РД: РД-Ф-327, лист 5.'
    text = f'Рабочая документация\nОбъект учебный\n{quote}\nАрматура А500С предусмотрена проектом.'
    upload = client.post('/api/libraries/upload', headers=auth, data={'level': 'project', 'object_id': pid},
                         files={'files': ('РД-Ф-327.txt', text.encode(), 'text/plain')})
    assert upload.status_code == 201
    first = _turn(client, auth, REQUEST, pid)
    reply = _turn(client, auth, 'Сделай из того, что есть. Остальное допишу', pid, first['session_id'])
    doc = saved(db, reply)
    assert 'РД-Ф-327, лист 5' in doc.data['project_docs']
    assert not doc.data['materials'] and not doc.data['work_start'] and not doc.data['work_end']
    proof = next(r for r in reply['documents'][0]['field_evidence'] if r['field'] == 'project_docs')
    assert proof['source']['fragment'] == quote and proof['source']['version']
    word = Word(io.BytesIO(get_storage().get(doc.file_key)))
    assert 'РД-Ф-327, лист 5' in word.element.xml


@pytest.mark.parametrize('heading', ['Армирование плиты не предусмотрено', 'Армирование стены',
                                      'Армирование плиты.\nМонтаж колонн', 'Армирование плиты участка 17'])
def test_no_association_across_work_or_page(client, auth, db, project, heading):
    _, src = register(db, project, 'project_doc', 'Армирование плиты', 'Рабочая документация')
    index_pages(db, get_embedder(), src, [Page(1, 'Рабочая документация. Листы раздела конструкций.\nАрмирование плиты.'),
        Page(2, 'Шифр РД: РД-Ф-900, лист 1.\nПлан расположения конструкций.'),
        Page(3, f'Рабочая документация. Конструкции здания.\n{heading}\nШифр РД: РД-Ф-901, лист 3.')])
    db.commit()
    doc = saved(db, _turn(client, auth, DRAFT, str(project.id)))
    assert not doc.data['project_docs'] and not doc.data['reading_coverage']['partial']


def test_choose_only_reference_below_requested_work(client, auth, db, project):
    _, src = register(db, project, 'project_doc', 'КЖ-25', 'Рабочая документация')
    index_pages(db, get_embedder(), src, [
        Page(4, 'Рабочая документация\nАрмирование стены.\nШифр РД: КЖ-25, лист 4.'),
        Page(5, 'Рабочая документация\nВид работ: Армирование плиты\nШифр РД: КЖ-25, лист 5.')])
    db.commit()
    doc = saved(db, _turn(client, auth, DRAFT, str(project.id)))
    assert doc.data['project_docs'] == 'КЖ-25, лист 5.'
    row, = doc.data['authoring_facts']
    assert row['page'] == 5 and row['quote'].startswith('Вид работ: Армирование плиты')


def test_cancelled_sheet_is_not_a_basis_for_an_act(client, auth, db, project):
    register(db, project, 'project_doc', 'Армирование плиты',
             'Рабочая документация\nАрмирование плиты.\nШифр РД: РД-Ф-420, лист 5 отменён.')
    doc = saved(db, _turn(client, auth, DRAFT, str(project.id)))
    assert not doc.data['project_docs'] and any(i['field'] == 'project_ref' for i in doc.issues)


def test_sparse_page_blocks_otherwise_matching_drawing(client, auth, db, project):
    _, src = register(db, project, 'project_doc', 'КЖ-25', 'Рабочая документация')
    index_pages(db, get_embedder(), src, [
        Page(4, 'Армирование стены.\nШифр РД: КЖ-25, лист 4.'),
        Page(5, 'Вид работ: Армирование плиты\nШифр РД: КЖ-25, лист 5.')])
    db.commit()
    doc = saved(db, _turn(client, auth, DRAFT, str(project.id)))
    assert not doc.data['project_docs'] and doc.data['reading_coverage']['partial']


@pytest.mark.parametrize('body', [
    'Армирование стены.\nШифр РД: КЖ-25, лист 4. См. также армирование плиты.',
    'Армирование плиты.\nШифр РД: КЖ-25, лист 5.\nЛист 5 отменён.',
    'Лист аннулирован.\nАрмирование плиты.\nШифр РД: КЖ-25, лист 7.',
    'Армирование плиты.\nШифр РД: КЖ-25, лист 5.\nАрмирование стены.\nШифр РД: КЖ-25, лист 5.',
])
def test_mentions_withdrawals_and_repeated_labels_are_not_unique_bindings(client, auth, db, project, body):
    register(db, project, 'project_doc', 'Армирование плиты', 'Рабочая документация\n' + body)
    doc = saved(db, _turn(client, auth, DRAFT, str(project.id)))
    assert not doc.data['reading_coverage']['partial'] and not doc.data['project_docs']


def test_direct_work_and_reference_on_one_line(client, auth, db, project):
    register(db, project, 'project_doc', 'КЖ-56',
             'Рабочая документация\nВид работ: Армирование плиты; Шифр РД: КЖ-56, лист 3.')
    doc = saved(db, _turn(client, auth, DRAFT, str(project.id)))
    assert doc.data['project_docs'] == 'КЖ-56, лист 3.'
