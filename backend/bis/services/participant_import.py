"""Turn a portable BIS diagram into proposals for the existing reviewed project registry."""
from __future__ import annotations

import hashlib
import re
from collections import Counter
from typing import Literal

from pydantic import BaseModel, Field

from bis.models import Organization
from bis.services.project_participants import Role, Short, Title, _counterparties, proposal

ROLES = {
    'Заказчик': Role.developer, 'Застройщик': Role.developer, 'Застройщик (Заказчик)': Role.developer,
    'Технический заказчик': Role.technical_customer, 'Подрядчик': Role.contractor,
    'Генподрядчик': Role.general_contractor, 'Проектировщик': Role.designer,
    'Субподрядчик': Role.subcontractor, 'Строительный контроль': Role.construction_control,
    'Другое': Role.other,
}


class Block(BaseModel):
    id: str = Field(pattern=r'^[a-zA-Z0-9-]{1,100}$')
    parent: Short | None
    role: Short
    code: Short = ''
    name: str = Field(default='', max_length=1000)
    inn: Short = ''
    phone: Short = ''
    address: str = Field(default='', max_length=2000)
    representativeName: Title | None = None
    representativePosition: Title = ''
    contact: Title = ''


class Scheme(BaseModel):
    format: Literal['bis-project-v1']
    blocks: list[Block] = Field(min_length=1, max_length=200)


def normalized(value):
    return ' '.join((value or '').casefold().split())


def preview(db, project, scheme):
    by_id = {row.id: row for row in scheme.blocks}
    root = by_id.get('object')
    if not root or root.parent is not None or len(by_id) != len(scheme.blocks):
        raise ValueError('Нарушена структура схемы объекта')
    for block in scheme.blocks:
        seen = set()
        current = block
        while current is not root:
            if current.id in seen or current.parent not in by_id:
                raise ValueError('В схеме есть цикл или отсутствует родительский блок')
            seen.add(current.id)
            current = by_id[current.parent]
    # Portable files have no server identity. Require two matching project attributes.
    keys = [(normalized(getattr(root, k)), normalized(getattr(project, k))) for k in ('code', 'address')]
    if (not normalized(root.name) or normalized(root.name) != normalized(project.name)
            or any(a and b and a != b for a, b in keys) or not any(a and a == b for a, b in keys)):
        raise ValueError('Сверьте название и шифр или адрес объекта в схеме и карточке проекта')
    draft = proposal(db, project)
    parties = draft['parties']
    org = db.get(Organization, project.organization_id)
    known = [org, *_counterparties(db, project).values()]
    counts = Counter(b.inn for b in scheme.blocks if b is not root and b.inn)
    fingerprint = hashlib.sha256(scheme.model_dump_json().encode()).hexdigest()
    added = 0
    for block in scheme.blocks:
        if block is root or not block.name.strip():
            continue
        role = ROLES.get(block.role)
        name = normalized(block.name)
        if (not role or len(block.name) > 500 or not re.fullmatch(r'[0-9]{10}(?:[0-9]{2})?', block.inn)
                or counts[block.inn] != 1):
            draft['warnings'].append(f'Проверьте роль, название и уникальность ИНН для «{block.name}». Запись пропущена.')
            continue
        # Import is additive. A name alone must never merge legal entities or overwrite shared cards.
        if (any(p.get('inn') == block.inn or normalized(p.get('name')) == name for p in parties)
                or any(cp.inn == block.inn or normalized(cp.name) == name for cp in known)):
            draft['warnings'].append(f'«{block.name}» совпадает с карточкой по ИНН или названию. Сопоставьте вручную.')
            continue
        key = 'scheme:' + block.id
        parties.append(dict(key=key, role=role, name=block.name.strip(), inn=block.inn, phone=block.phone,
                            address=block.address, diagram={'digest': fingerprint, 'node': block.id, 'parent': block.parent},
                            sources=[], contracts=[]))
        full_name = block.representativeName if block.representativeName is not None else block.contact
        if full_name:
            draft['people'].append(dict(full_name=full_name, position=block.representativePosition, party_key=key,
                                        role='responsible', sources=[]))
        added += 1
    return {**draft, 'added': added}
