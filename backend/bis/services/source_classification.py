"""Suggest a purpose for one immutable source version; approval stays with a user."""

from __future__ import annotations

import json
import re

from bis.llm.types import Message

CATEGORIES = frozenset({'blank_form', 'filled_template', 'letter_example', 'organization_details',
                        'appointment_order', 'workflow_rule', 'contract', 'project_document', 'other'})


def suggest(text, filename, detected_kind, gateway=None):
    head = (text or '')[:2500]
    name = (filename or '').lower()
    probe = (name + '\n' + head).lower()
    category = None
    if re.search(r'бланк|letterhead', name) and re.search(r'письм|исх|адресат|шапк', probe):
        category = 'blank_form'
    elif re.search(r'шаблон|форм[аы]|template', name) and re.search(r'\{\{|_{3,}|…{2,}', head):
        category = 'filled_template'
    elif detected_kind == 'letter' and re.search(r'\bисх\.?\s*№|исходящ', probe):
        category = 'letter_example'
    elif detected_kind == 'contract':
        category = 'contract'
    elif detected_kind == 'order' and re.search(r'назнач|уполномоч|ответствен', head, re.I):
        category = 'appointment_order'
    elif re.search(r'реквизиты\s+организац|карточка\s+организац', probe):
        category = 'organization_details'
    elif re.search(r'регламент|правила\s+документооборот|инструкц', name):
        category = 'workflow_rule'
    elif detected_kind in ('project_doc', 'aosr', 'aook', 'scheme', 'ks2', 'ks3', 'work_journal'):
        category = 'project_document'
    if category:
        return {'category': category, 'method': 'rules', 'status': 'suggested', 'confidence': 0.85}
    try:
        if callable(gateway):
            gateway = gateway()
        if gateway and gateway.has_capability('text', 'route', 'confidential'):
            response = gateway.complete([
                Message(role='system', content='Классифицируй назначение документа. Верни JSON '
                        '{"category":"код","confidence":0..1}. Допустимые коды: ' + ', '.join(sorted(CATEGORIES)) +
                        '. Не утверждай, что документ является корпоративным стандартом.'),
                Message(role='user', content=f'Имя: {filename}\nНачало: {head}'),
            ], task='route', sensitivity='confidential', json_mode=True, max_tokens=100)
            answer = json.loads(response.message.content)
            if answer.get('category') in CATEGORIES:
                return {'category': answer['category'], 'method': 'model', 'status': 'suggested',
                        'confidence': max(0.0, min(1.0, float(answer.get('confidence', 0))))}
    except Exception:  # noqa: BLE001 — classification failure must not block indexing
        pass
    return {'category': 'other', 'method': 'unresolved', 'status': 'suggested', 'confidence': 0.0}
