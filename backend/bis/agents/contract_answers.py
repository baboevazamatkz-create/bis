"""Quoted contract terms. A link alone is not proof that an amendment is effective."""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import date

from sqlalchemy import or_, select

from bis.models import Contract, Document
from bis.rag.search import SearchHit
from bis.security import has_scope
from bis.services.document_text import document_chunks, extraction_coverage
from bis.services.library_access import assert_document, document_predicate
from bis.services.project_participants import INACTIVE

PRICE = re.compile(r'\b(?:общая\s+(?:стоимость|сумма)|цена\s+договора|стоимость\s+(?:работ|договора)|сумма\s+договора)\b', re.I)
ADVANCE = re.compile(r'\b(?:аванс(?:а|овый\s+плат[её]ж|ового\s+платежа)?|предоплат[аы])\b', re.I)
VALUE = re.compile(r'\d[\d \u00a0\u202f]*(?:[.,]\d{1,2})?\s*(?:\([^)]{1,160}\)\s*)?'
                   r'(?:руб\w*\.?|₽|тенге|KZT|RUB|USD|доллар\w*|евро|%|процент\w*)', re.I)
# Conservative grammar for a direct assignment. Do not cross into a different clause,
# mistake a ceiling for a payment or interpret "увеличить на" as a new total.
ASSIGN = re.compile(r'\s*(?:по\s+договору\s*)?(?:(?:составляет|составит|равен|установить|установлен[ао]?|'
                    r'определ[её]н[ао]?|измен[её]н[ао]?\s+на)\s*)?(?:в\s+(?:размере|сумме)\s*)?[:–—=-]?\s*', re.I)
AMENDMENTS = ('addendum', 'amendment', 'supplementary_agreement')
REVIEW = 'Требуется проверка условий договора и связанных соглашений. '


@dataclass(frozen=True)
class Term:
    value: str
    quote: str
    hit: SearchHit

    def cited(self, ctx):
        page = f' (стр. {self.hit.page})' if self.hit.page else ''
        return f'{self.value}{page} [{ctx.add_citation(self.hit.to_dict())}]\n«{self.quote}»'


def _terms(ctx, doc, pattern):
    chunks = document_chunks(ctx.db, doc, include_vision=False)
    coverage = extraction_coverage(ctx.db, doc)
    uncertain = not chunks or coverage['complete'] is not True
    found = {}
    for hit in chunks:
        for anchor in pattern.finditer(hit.content):
            start = anchor.end()
            prefix = ASSIGN.match(hit.content, start)
            match = VALUE.match(hit.content, prefix.end())
            if not match:
                uncertain = True
                continue
            value = match.group().strip()
            left = hit.content[max(0, anchor.start() - 45):anchor.start()]
            tail = re.split(r'\n\s*\d+(?:\.\d+)+\.?\s', hit.content[match.end():match.end() + 160], maxsplit=1)[0]
            if (re.search(r'прежн|ранее|бывш|первоначальн|предельн|максимальн|минимальн|без\s*$', left, re.I)
                    or re.match(r'\s*(?:[-–—]|или\b|вместо|до\b)', tail, re.I)
                    or pattern is PRICE and re.search(r'%|процент', value, re.I)):
                uncertain = True
                continue
            quote = hit.content[anchor.start():match.end()] + tail
            key = re.sub(r'\s+', '', value).casefold()
            found.setdefault(key, Term(value, quote.strip(), hit))
    return list(found.values()), uncertain


def contract_number(request):
    match = re.search(r'(?:договор\w*|контракт\w*)\s*№\s*([\w/-]+(?:\.[\w/-]+)*)', request, re.I)
    return match[1] if match else None


def contract_amount_answer(ctx, question):
    if not has_scope(ctx.user.role, 'documents:read') or ctx.choices:
        return None
    if re.search(r'неустой|штраф|пен[яию]|остат|оплачен|доплат|без\s+ндс|размер\s+ндс|срок|когда|возврат|погаш', question, re.I):
        return None
    advance = bool(re.search(r'\bаванс|\bпредоплат', question, re.I))
    if not advance and not re.search(r'сумм|стоимост|цен[аыуе]|сколько.*стоит', question, re.I):
        return None
    scope = ctx.db.info.get('source_context')
    project = scope.object_id if scope else None
    number = contract_number(question)
    ref = ctx.selected_document or ctx.focus.get('document')
    if number and project:
        # Explicit reference replaces both inherited pointers, including a sticky selection.
        ref = None
        ctx.selected_document = None
        ctx.focus.pop('document', None)
        ctx.focus.pop('contract', None)
        if not has_scope(ctx.user.role, 'registry:read'):
            return REVIEW + 'Нет доступа к реестру договоров.'
    doc = None
    if ref:
        try:
            doc = ctx.db.get(Document, uuid.UUID(str(ref)))
        except (TypeError, ValueError):
            return None
        if doc is None or doc.organization_id != ctx.org_id or doc.kind != 'contract':
            return None
        assert_document(ctx.db, doc)
        if doc.status in INACTIVE:
            return REVIEW + 'Выбранная редакция недействительна.'
    if not doc and (not project or not advance and not re.search(r'договор|контракт', question, re.I)):
        return None
    contract = None
    if project and has_scope(ctx.user.role, 'registry:read'):
        cards = select(Contract).where(Contract.organization_id == ctx.org_id, Contract.object_id == project,
                                       Contract.status == 'active')
        if doc:
            cards = cards.where(or_(Contract.document_id == doc.id, Contract.id == doc.contract_id))
        if number:
            cards = cards.where(Contract.number.ilike(number.replace('_', r'\_')))
        options = ctx.db.scalars(cards.order_by(Contract.number, Contract.id).limit(9)).all()
        if len(options) > 1:
            return 'Уточните договор объекта — ' + ', '.join('№ ' + c.number for c in options) + '.'
        if not options and (number or doc and doc.object_id == project):
            return REVIEW + 'Действующая карточка для этого договора не найдена.'
        if options:
            contract = options[0]
            if doc and contract.document_id and doc.id != contract.document_id:
                return REVIEW + 'Выбранный файл отличается от оригинала в карточке договора.'
            if not doc and contract.document_id:
                doc = ctx.db.scalar(select(Document).where(Document.id == contract.document_id,
                    Document.kind == 'contract', document_predicate(scope), Document.status.notin_(INACTIVE)))
        if not doc:
            return REVIEW + 'У действующего договора не удалось установить доступный оригинал.' if advance else None
    if not doc:
        return None
    if doc.source == 'generated' and doc.status not in ('signed', 'approved', 'registered'):
        return REVIEW + 'Черновик не подтверждает условия.'
    pattern = ADVANCE if advance else PRICE
    terms, uncertain = _terms(ctx, doc, pattern)
    label = 'Аванс' if advance else 'Общая сумма по договору'
    if contract:
        if contract.date and contract.date > date.today():
            return REVIEW + 'Дата договора ещё не наступила.'
        ctx.focus['contract'] = str(contract.id)
        ctx.focus['document'] = str(doc.id)
        changes = ctx.db.scalars(select(Document).where(
            document_predicate(scope), Document.object_id == project, Document.id != doc.id,
            Document.status.notin_(INACTIVE), or_(Document.kind.in_(AMENDMENTS),
                Document.title.ilike('%дополнительн%соглашен%')),
            or_(Document.contract_id == contract.id, Document.contract_id.is_(None)))
            .order_by(Document.id).limit(17)).all()
        if len(changes) > 16:
            return REVIEW + 'Превышен предел проверки соглашений.'
        replacements = []
        for change in changes:
            ctx.check_cancelled()
            if change.contract_id != contract.id or change.status != 'signed' or (
                    change.date and change.date > date.today()):
                return REVIEW + f'Проверьте привязку, подписание и дату «{change.title}».'
            values, partial = _terms(ctx, change, pattern)
            # Even an amendment without a price/advance keyword can delete a referenced clause.
            if partial or not values:
                return REVIEW + f'Не удалось полностью проверить «{change.title}».'
            replacements.extend(values)
        if replacements:
            terms = replacements
        label += f' (договор № {contract.number})'
    if not terms or uncertain:
        excerpts = ''.join('\n' + t.cited(ctx) for t in terms[:5])
        return REVIEW + 'Нет полного однозначного основания. Сумма не подтверждена.' + excerpts
    if len(terms) != 1:
        return REVIEW + 'Найдены разные основания.\n' + '\n'.join(t.cited(ctx) for t in terms[:5])
    return label + ' — ' + terms[0].cited(ctx)
