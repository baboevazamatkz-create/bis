"""Сервис документов: нумерация, черновики, утверждение, сборка данных из реестров."""

from __future__ import annotations

import hashlib
import uuid
from collections import defaultdict
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from bis.documents import AOSRData, LetterData, render_aosr, render_letter, validate_aosr
from bis.documents.aosr import REPRESENTATIVE_ROLES, Representative
from bis.documents.common import Party, fmt_date
from bis.documents.templates import render_with_org_template
from bis.models import (
    Appointment,
    ConstructionObject,
    Counter,
    Counterparty,
    Document,
    Organization,
    OrgMemory,
    Person,
    User,
)
from bis.services.audit import audit
from bis.services.storage import Storage

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def next_number(db: Session, org_id: uuid.UUID, key: str) -> int:
    counter = db.scalar(
        select(Counter).where(Counter.organization_id == org_id, Counter.key == key).with_for_update()
    )
    if counter is None:
        counter = Counter(organization_id=org_id, key=key, value=0)
        db.add(counter)
        db.flush()
    counter.value += 1
    db.flush()
    return counter.value


def party_from_org(org: Organization) -> Party:
    return Party(name=org.name, ogrn=org.ogrn, inn=org.inn, kpp=org.kpp, address=org.address,
                 phone=org.phone, email=org.email, sro=org.sro)


def party_from_counterparty(cp: Counterparty) -> Party:
    return Party(name=cp.name, ogrn=cp.ogrn, inn=cp.inn, kpp=cp.kpp, address=cp.address,
                 phone=cp.phone, email=cp.email, sro=cp.sro)


def object_participants(db: Session, org_id: uuid.UUID, object_id: uuid.UUID, on_date: date | None = None,
                        *, performer_id: uuid.UUID | None = None, for_act: bool = False) -> dict[str, Any]:
    """Участники объекта и действующие представители по приказам — для заполнения ИД."""
    from bis.services.project_participants import Role, appointment_current, registered_parties

    obj = db.get(ConstructionObject, object_id)
    if obj is None or obj.organization_id != org_id:
        raise LookupError("Объект не найден")
    org = db.get(Organization, org_id)
    on_date = on_date or date.today()
    parties = registered_parties(db, obj)
    subcontractors = {p['counterparty_id']: p for p in parties if p['role'] == Role.subcontractor and p['name']}
    if performer_id and str(performer_id) not in subcontractors:
        raise ValueError("Указанный исполнитель отсутствует среди субподрядчиков проекта")
    candidates = defaultdict(dict)
    appointments = {}
    # Contacts are useful in the registry even without a mandate. Do not put them in signature slots.
    def selected_party(role, preferred_id=None):
        matching = [p for p in parties if p['role'] == role and p['name']]
        if preferred_id:
            return next((p for p in matching if p['counterparty_id'] == str(preferred_id)), None)
        return matching[0] if len(matching) == 1 else None

    developer = selected_party(Role.developer, obj.developer_id)
    designer = selected_party(Role.designer, obj.designer_id)
    builders = [p for p in parties if p['role'] in (Role.contractor, Role.general_contractor) and p['name']]
    builder = builders[0] if len(builders) == 1 else None
    has_builder = bool(builders)
    builder_ids = {builder['counterparty_id']} if builder else (set() if has_builder else {None})
    eligible = {
        'developer_control': {developer['counterparty_id']} if developer else set(),
        'designer': {designer['counterparty_id']} if designer else set(),
        'builder': builder_ids, 'builder_control': builder_ids,
        'performer': {str(performer_id)} if performer_id else set(subcontractors) | builder_ids,
    }
    others: list[Representative] = []
    performers = set()
    rows = db.scalars(select(Appointment).where(Appointment.organization_id == org_id, Appointment.object_id == object_id)
                      .order_by(Appointment.order_date.desc().nulls_last(), Appointment.id))
    for ap in rows:
        if not appointment_current(ap, on_date):
            continue
        person: Person = ap.person
        if not person or person.organization_id != org_id or not person.full_name:
            continue
        if for_act:
            if ap.role not in REPRESENTATIVE_ROLES or not (ap.order_number or '').strip():
                continue
            identity = str(person.counterparty_id) if person.counterparty_id else None
            if identity not in eligible.get(ap.role, ()):
                continue
        if ap.role == 'performer':
            if performer_id and person.counterparty_id != performer_id:
                continue
            performers.add(person.counterparty_id)
        cp = db.get(Counterparty, person.counterparty_id) if person.counterparty_id else None
        org_name = cp.name if cp and cp.organization_id == org_id else None
        order = None
        if ap.order_number:
            order = f"приказ № {ap.order_number}" + (f" от {fmt_date(ap.order_date)}" if ap.order_date else "")
        rep = Representative(position=person.position or "", full_name=person.full_name, nrs_id=person.nrs_id,
                             order=order, organization=org_name)
        if ap.role in REPRESENTATIVE_ROLES:
            candidates[ap.role][ap.id] = rep
            appointments[ap.id] = ap
        else:
            others.append(rep)

    contractor = Party.model_validate(builder) if builder else (Party(name="") if has_builder else party_from_org(org))
    inferred_performer = next(iter(performers)) if len(performers) == 1 else None
    performer = subcontractors.get(str(performer_id or inferred_performer))
    party_ids = {role: row['counterparty_id'] or str(org_id) for role, row in (
        ('developer', developer), ('builder', builder), ('designer', designer), ('performer', performer)) if row}
    return {
        "object": obj,
        "object_name": obj.name + (f", {obj.address}" if obj.address else ""),
        "builder": contractor,
        "developer": Party.model_validate(developer) if developer else None,
        "designer": Party.model_validate(designer) if designer else None,
        "performer": Party.model_validate(performer) if performer else None,
        **({"party_ids": party_ids, "appointments": {role: appointments[next(iter(reps))] for role, reps in candidates.items()
                             if len(reps) == 1}} if for_act else {}),
        "representatives": {role: next(iter(reps.values())) for role, reps in candidates.items() if len(reps) == 1},
        "ambiguous_representative_roles": [role for role, reps in candidates.items() if len(reps) > 1],
        "other_representatives": others,
    }


def review_content(db, org_id, object_id, contract_id, kind, data):
    from bis.services.claim_checks import draft_checks
    from bis.services.corporate_rules import applicable, evaluate

    rules = applicable(db, org_id, object_id, kind, data.get('subject'))
    return {**data, 'rule_checks': evaluate(rules, data, contract_id), 'claim_checks': draft_checks(data)}


def artifact_metadata(kind: str, content: bytes) -> dict:
    return {'kind': kind, 'sha256': hashlib.sha256(content).hexdigest(), 'size': len(content)}


def checked_bytes(storage: Storage, doc: Document) -> bytes:
    """Validate exactly the bytes returned to the caller. Legacy originals have no BIS digest."""
    content = storage.get(doc.file_key)
    expected = (doc.data or {}).get('artifact')
    if expected is not None and (not content or expected != artifact_metadata(doc.kind, content)):
        raise ValueError('Файл не соответствует сохранённой версии документа. Проверьте источник.')
    return content


def save_document(
    db: Session,
    storage: Storage,
    *,
    org_id: uuid.UUID,
    kind: str,
    title: str,
    data: dict[str, Any],
    file_bytes: bytes,
    file_name: str,
    created_by: str,
    number: str | None = None,
    doc_date: date | None = None,
    object_id: uuid.UUID | None = None,
    contract_id: uuid.UUID | None = None,
    issues: list[dict[str, Any]] | None = None,
    mime: str = DOCX_MIME,
) -> Document:
    used_form = db.info.pop("used_library_form", None)
    if used_form:
        from pathlib import Path

        data = {**data, "library_form": used_form}
        file_name = Path(file_name).stem + Path(used_form["file_name"]).suffix
        mime = used_form["mime"] or mime
    if object_id is None and kind in ('letter', 'order', 'memo', 'instruction', 'protocol', 'administrative'):
        data = {**data, 'library_scope': 'organization'}
    discovery = db.info.get('authoring_source_report')
    if (discovery and discovery['organization_id'] == str(org_id)
            and discovery['object_id'] == (str(object_id) if object_id else None)):
        data = {**data, 'source_discovery': discovery}
    if created_by.startswith('agent:') or data.get('authoring'):
        data = review_content(db, org_id, object_id, contract_id, kind, data)
        data = {**data, 'artifact': artifact_metadata(kind, file_bytes)}
    key = storage.put(file_bytes, file_name, prefix=f"documents/{org_id}")
    doc = Document(
        organization_id=org_id, kind=kind, title=title, number=number, date=doc_date, status="draft",
        source="generated", object_id=object_id, contract_id=contract_id, file_key=key, file_name=file_name,
        mime=mime, data=data, issues=issues or [], created_by=created_by,
    )
    db.add(doc)
    db.flush()
    if 'request_created_documents' in db.info:
        db.info['request_created_documents'].append(str(doc.id))
    actor_type, _, actor = created_by.partition(":")
    audit(db, org_id, actor_type=actor_type or "system", actor=actor or created_by, action="document.create",
          entity_type="document", entity_id=doc.id, details={"kind": kind, "title": title})
    return doc


def create_aosr(
    db: Session, storage: Storage, *, org_id: uuid.UUID, data: AOSRData, created_by: str,
    object_id: uuid.UUID | None = None, contract_id: uuid.UUID | None = None,
) -> Document:
    if not data.number:
        key = f"aosr:{object_id or 'none'}"
        data.number = str(next_number(db, org_id, key))
    data.date = data.date or date.today()
    issues = [i.model_dump() for i in validate_aosr(data)]
    from bis.services.library_access import bind_context

    bind_context(db, org_id, object_id)
    file_bytes = render_with_org_template(db, storage, org_id, "aosr", data) or render_aosr(data)
    title = f"АОСР № {data.number}: {data.works[:150]}"
    return save_document(
        db, storage, org_id=org_id, kind="aosr", title=title, data=data.model_dump(mode="json"),
        file_bytes=file_bytes, file_name=f"АОСР_{data.number}.docx", created_by=created_by,
        number=data.number, doc_date=data.date, object_id=object_id, contract_id=contract_id, issues=issues,
    )


def render_letter_content(db: Session, storage: Storage, *, org_id: uuid.UUID, data: LetterData,
                          object_id: uuid.UUID | None = None, sample_id: str | None = None,
                          require_organization_form: bool = False, form_version_id: str | None = None,
                          organization_only: bool = False, locked_basis: dict | None = None, purpose=None):
    """Render from the chosen source, including revisions of the same draft."""
    from bis.documents.templates import default_template, render_template, template_context
    from bis.services.document_authoring import adapt_layout, reconcile_archive_identity
    from bis.services.library_forms import MissingFormError
    from bis.services.library_forms import render as render_library_form

    if locked_basis is not None:
        mode = locked_basis.get('mode')
        if mode == 'approved_library_form':
            form_version_id = (locked_basis.get('library_form') or {}).get('version_id')
            if not form_version_id:
                raise ValueError('Версия исходной формы письма не сохранена')
        elif mode == 'approved_template':
            from bis.models import DocumentTemplate

            template_id = locked_basis.get('template_id')
            template = db.get(DocumentTemplate, uuid.UUID(template_id)) if template_id else None
            if template is None or template.organization_id != org_id:
                raise ValueError('Исходный шаблон письма недоступен; выберите форму заново')
            rendered = render_template(storage.get(template.file_key), template_context(data))
            rendered = _complete_default_letter_template(rendered, data)
            _verify_letter_file(rendered, data)
            return rendered, locked_basis, data
        elif mode == 'fresh_draft':
            rendered = render_letter(data)
            _verify_letter_file(rendered, data)
            return rendered, locked_basis, data
        else:
            sample_id = (locked_basis.get('sample') or {}).get('id')
            if not sample_id:
                raise ValueError('Исходный образец письма недоступен; выберите форму заново')
    if sample_id and form_version_id:
        raise ValueError('Выберите одну форму или один образец')
    basis = {'mode': 'approved_template', 'review_required': True}
    file_bytes = None
    if not sample_id:
        try:
            file_bytes = render_library_form(db, storage, org_id, 'letter', data, object_id,
                organization_only=organization_only, version_id=form_version_id, purpose=purpose)
            basis['library_form'] = db.info['used_library_form']
            basis['mode'] = 'approved_library_form'
        except MissingFormError:
            if form_version_id:
                raise
    if file_bytes is None:
        default = default_template(db, org_id, 'letter')
        if default is not None and not sample_id:
            file_bytes = render_template(storage.get(default.file_key), template_context(data))
            file_bytes = _complete_default_letter_template(file_bytes, data)
            basis['template_id'] = str(default.id)
        else:
            file_bytes, basis = adapt_layout(db, storage, org_id, 'letter', render_letter(data), data.subject, sample_id,
                                            organization_only=organization_only)
            if locked_basis is not None and basis.get('sha256') != locked_basis.get('sha256'):
                raise ValueError('Исходный образец письма изменился; проверьте форму заново')
            if organization_only and basis.get('sample') and basis['mode'] != 'sender_brand_and_styles':
                raise ValueError('Не удалось перенести бланк из доступных писем организации. ' + basis['note'])
            revised = reconcile_archive_identity(data, basis)
            if revised is not data:
                data = revised
                file_bytes, rendered_basis = adapt_layout(db, storage, org_id, 'letter', render_letter(data),
                    data.subject, basis['sample']['id'], organization_only=organization_only)
                if rendered_basis['mode'] != 'sender_brand_and_styles':
                    raise ValueError('Повторное заполнение архивного бланка не выполнено')
    _verify_letter_file(file_bytes, data)
    return file_bytes, basis, data


def _complete_default_letter_template(content: bytes, data: LetterData) -> bytes:
    """Keep older DOCX templates usable when they omit a body placeholder."""
    import io

    from docx import Document as Word

    from bis.documents.common import docx_text

    current = docx_text(content).casefold()
    if not data.body or any(part[:20].casefold() in current for part in data.body if part.strip()):
        return content
    document = Word(io.BytesIO(content))
    for paragraph in data.body:
        document.add_paragraph(paragraph)
    output = io.BytesIO()
    document.save(output)
    return output.getvalue()


def _verify_letter_file(content: bytes, data: LetterData) -> None:
    """Reject a broken DOCX or a template that silently dropped the letter body."""
    import io
    import re
    from zipfile import BadZipFile, ZipFile

    from bis.documents.common import docx_text

    try:
        with ZipFile(io.BytesIO(content)) as package:
            if package.testzip() is not None:
                raise ValueError('Созданный DOCX повреждён')
        text = re.sub(r'\s+', ' ', docx_text(content)).casefold()
    except BadZipFile as exc:
        raise ValueError('Созданный DOCX повреждён') from exc
    if not text.strip():
        raise ValueError('Созданный DOCX пуст')
    sentences = [re.sub(r'\s+', ' ', part).strip().casefold() for part in data.body if part.strip()]
    if sentences and not all(sentence in text for sentence in sentences):
        raise ValueError('Форма не заполнила текст письма; проверьте карту полей')


def create_letter(
    db: Session, storage: Storage, *, org_id: uuid.UUID, data: LetterData, created_by: str,
    object_id: uuid.UUID | None = None, contract_id: uuid.UUID | None = None, sample_id: str | None = None,
    require_organization_form: bool = False, form_version_id: str | None = None,
    organization_only: bool = False, purpose: str | None = None,
) -> Document:
    data.date = data.date or date.today()
    if not data.number:
        seq = next_number(db, org_id, f"letter:{data.date.year}")
        org = db.get(Organization, org_id)
        pattern = (org.settings or {}).get("letter_number_format", "{seq}/{yy}") if org else "{seq}/{yy}"
        data.number = pattern.format(seq=seq, yy=f"{data.date.year % 100:02d}", yyyy=data.date.year)
    file_bytes, basis, data = render_letter_content(db, storage, org_id=org_id, data=data, object_id=object_id,
        sample_id=sample_id, require_organization_form=require_organization_form,
        form_version_id=form_version_id, organization_only=organization_only, purpose=purpose)

    title = f"Исх. № {data.number}: {data.subject[:200]}"
    return save_document(
        db, storage, org_id=org_id, kind="letter", title=title, data={**data.model_dump(mode="json"), "authoring": {"document_type": "letter", "basis": basis}},
        file_bytes=file_bytes, file_name=f"Письмо_{data.number.replace('/', '-')}.docx", created_by=created_by,
        number=data.number, doc_date=data.date, object_id=object_id, contract_id=contract_id,
    )


def revise_letter(db: Session, storage: Storage, doc: Document, changes: dict[str, Any], *, actor: str) -> Document:
    """Re-render one existing draft; keep its identity, number, source choice and audit history."""
    if doc.kind != 'letter' or doc.status != 'draft' or doc.source != 'generated':
        raise ValueError('Редактировать можно только созданный черновик письма')
    original = doc.data or {}
    basis = (original.get('authoring') or {}).get('basis')
    if not basis:
        raise ValueError('Неизвестно происхождение формы письма; автоматическое изменение невозможно')
    data = LetterData.model_validate(original)
    allowed = {'subject', 'body', 'attachments', 'addressee', 'signer_name', 'signer_position', 'greeting', 'in_reply_to'}
    if not changes or not set(changes) <= allowed:
        raise ValueError('Нет допустимых изменений письма')
    changes = {k: v for k, v in changes.items() if getattr(data, k) != v}
    if not changes:
        return doc
    data = LetterData.model_validate({**data.model_dump(mode='python'), **changes})
    content, revised_basis, data = render_letter_content(db, storage, org_id=doc.organization_id, data=data,
        object_id=doc.object_id, locked_basis=basis)
    import hashlib

    old_digest = hashlib.sha256(checked_bytes(storage, doc)).hexdigest()
    previous = list(original.get('revisions') or [])
    from datetime import UTC, datetime

    previous.append({'sha256': old_digest, 'changed_fields': sorted(changes), 'actor': actor,
                     'changed_at': datetime.now(UTC).isoformat(),
                     'previous_values': {key: original.get(key) for key in changes}})
    evidence = list(original.get('field_evidence') or [])
    user_edit = actor.startswith('user:')
    if changes.keys() & {'signer_name', 'signer_position'}:
        evidence = [row for row in evidence if row.get('field') != 'signer']
    for field, value in changes.items():
        evidence = [row for row in evidence if row.get('field') != field]
        from bis.services.source_values import value_record

        evidence.append(value_record(field, value, 'document', source_type='user_correction' if user_edit else 'model_proposal',
                                     status='needs_authority_review' if field in {'signer_name', 'signer_position'}
                                            else 'user_confirmed' if user_edit else 'needs_review', method='user' if user_edit else 'model'))
    doc.file_key = storage.put(content, doc.file_name or 'Письмо.docx', prefix=f'documents/{doc.organization_id}')
    doc.title = f'Исх. № {data.number}: {data.subject[:200]}'
    doc.data = {**original, **data.model_dump(mode='json'), 'artifact': artifact_metadata(doc.kind, content),
                'authoring': {**(original.get('authoring') or {}), 'basis': revised_basis},
                'field_evidence': evidence, 'revisions': previous}
    used = db.info.pop('used_library_form', None)
    if used:
        doc.data = {**doc.data, 'library_form': used}
    doc.data.pop('reviewed_rules', None)
    doc.data = review_content(db, doc.organization_id, doc.object_id, doc.contract_id, doc.kind, doc.data)
    audit(db, doc.organization_id, actor_type='user' if actor.startswith('user:') else 'agent', actor=actor,
          action='document.revise', entity_type='document', entity_id=doc.id,
          details={'changed_fields': sorted(changes), 'old_sha256': old_digest})
    db.flush()
    return doc


def rule_review(db, doc):
    import hashlib

    from bis.services.corporate_rules import applicable, evaluate
    from bis.services.storage import get_storage

    rules = applicable(db, doc.organization_id, doc.object_id, doc.kind, doc.data.get('subject'))
    checks = evaluate(rules, doc.data, doc.contract_id)
    digest = hashlib.sha256(get_storage().get(doc.file_key)).hexdigest() if checks else None
    return {'checks': checks, 'sha256': digest}


def approve_document(db: Session, doc: Document, user: User) -> Document:
    if (doc.data or {}).get('artifact'):
        from bis.services.storage import get_storage

        checked_bytes(get_storage(), doc)
    if doc.status not in ("draft", "on_approval", "rejected"):
        raise ValueError(f"Документ в статусе «{doc.status}» нельзя утвердить")
    if doc.source == 'generated':
        review = rule_review(db, doc)
        checks = review['checks']
        failed = [r['quote'] for r in checks if r['status'] == 'failed']
        if failed:
            raise ValueError('Нарушены требования регламента — ' + ' / '.join(failed[:5]))
        if any(r['status'] == 'manual' for r in checks) and review != doc.data.get('reviewed_rules'):
            raise ValueError('Подтвердите ручную проверку действующих требований регламента')
    blocking = [i for i in doc.issues or [] if i.get("level") == "error"]
    if blocking:
        raise ValueError("Есть ошибки заполнения: " + "; ".join(i["message"] for i in blocking[:5]))
    if (doc.data or {}).get("executive_run_id") or (doc.data or {}).get("library_form"):
        from bis.services.executive_pipeline import validate_sources
        from bis.services.storage import get_storage

        validate_sources(db, get_storage(), doc)
    doc.status = "approved"
    doc.approved_by_id = user.id
    doc.approved_at = datetime.now(UTC)
    doc.reject_reason = None
    if doc.kind == "ks2":
        from bis.services.works import on_ks2_status

        on_ks2_status(db, doc, "approved")
    audit(db, doc.organization_id, actor_type="user", actor=str(user.id), action="document.approve",
          entity_type="document", entity_id=doc.id)
    return doc


def reject_document(db: Session, doc: Document, user: User, reason: str) -> Document:
    doc.status = "rejected"
    doc.reject_reason = reason
    if doc.kind == "ks2":
        from bis.services.works import on_ks2_status

        on_ks2_status(db, doc, "rejected")
    audit(db, doc.organization_id, actor_type="user", actor=str(user.id), action="document.reject",
          entity_type="document", entity_id=doc.id, details={"reason": reason})
    # Обучение на замечаниях: причина отклонения становится правилом для агента, создавшего черновик.
    if doc.created_by and doc.created_by.startswith("agent:") and reason.strip():
        db.add(OrgMemory(
            organization_id=doc.organization_id, kind="feedback", scope=doc.created_by.split(":", 1)[1], object_id=doc.object_id,
            content=f"Замечание к документу «{doc.title}»: {reason.strip()}", source=f"document:{doc.id}",
        ))
    return doc


def revise_act_dates(db, storage, doc, updates, actor):
    """Correct the same chat draft. The change is local to the act, not a journal entry."""
    from bis.documents.aook import AOOKData, render_aook, validate_aook
    from bis.documents.common import docx_text, fmt_date_long
    from bis.services.library_forms import render
    from bis.services.source_values import value_record

    before = doc.data
    if (doc.status != 'draft' or doc.source != 'generated' or doc.kind not in ('aosr', 'aook')
            or not before.get('investigation_id') or before.get('executive_run_id')
            or not updates or not set(updates) <= {'work_start', 'work_end'}):
        raise ValueError('Изменение допустимо только для дат работ в текущем черновике акта.')
    original = checked_bytes(storage, doc)
    schema, validate, builtin = ((AOSRData, validate_aosr, render_aosr) if doc.kind == 'aosr'
                                  else (AOOKData, validate_aook, render_aook))
    data = schema.model_validate({**before, **updates})
    if date.min in updates.values():
        raise ValueError('Служебная дата не может подтверждать выполнение работы.')
    if any(day > (doc.date or date.today()) or day > date.today() for day in updates.values()):
        raise ValueError('Дата выполнения работ позже даты акта или сегодняшнего дня.')
    if data.work_start and data.work_end and data.work_end < data.work_start:
        raise ValueError('Окончание работ не может быть раньше начала.')
    fields = {key: day.isoformat() for key, day in updates.items() if before.get(key) != day.isoformat()}
    if not fields:
        return False
    if any(f['predicate'] in fields for f in before.get('authoring_facts', [])):
        raise ValueError('Дата взята из источника. Сначала сверьте расхождение с журналом работ.')
    form = before.get('library_form')
    if form:
        try:
            raw = render(db, storage, doc.organization_id, doc.kind, data, doc.object_id, version_id=form['version_id'])
            if db.info.get('used_library_form', {}).get('sha256') != form['sha256']:
                raise ValueError('Изменилась версия исходной формы.')
        finally:
            db.info.pop('used_library_form', None)
    elif before.get('act_renderer') == 'builtin':
        raw = builtin(data)
    else:
        raise ValueError('Нельзя подтвердить исходный шаблон акта. Сохранена прежняя редакция.')
    text = ' '.join(docx_text(raw).split())
    if not all(fmt_date_long(day) in text or fmt_date(day) in text or day.isoformat() in text
               for day in updates.values()):
        raise ValueError('Форма не отобразила указанную дату.')
    evidence = [row for row in before.get('field_evidence', []) if row['field'] not in fields]
    evidence.extend(value_record(field, value, 'document', source_type='user_correction',
                    status='user_confirmed', method='user', source_id=actor) for field, value in fields.items())
    history = [*before.get('revisions', []), {'sha256': hashlib.sha256(original).hexdigest(),
               'actor': f'user:{actor}', 'changed_at': datetime.now(UTC).isoformat(),
               'changed_fields': sorted(fields), 'previous_values': {k: before.get(k) for k in fields}}]
    rendered = {**before, **fields, 'artifact': artifact_metadata(doc.kind, raw),
                'revisions': history, 'field_evidence': evidence}
    rendered.pop('reviewed_rules', None)
    doc.data = review_content(db, doc.organization_id, doc.object_id, doc.contract_id, doc.kind, rendered)
    # Retain engineering and coverage gaps even if both date slots are now filled.
    old_issues = [i.model_dump() for i in validate(schema.model_validate(before)) if i.field in ('work_start', 'work_end')]
    doc.issues = [i for i in doc.issues if i not in old_issues] + [
        i.model_dump() for i in validate(data) if i.field in ('work_start', 'work_end')]
    doc.file_key = storage.put(raw, doc.file_name, prefix=f'documents/{doc.organization_id}')
    audit(db, doc.organization_id, actor_type='user', actor=str(actor), action='document.revise',
          entity_type='document', entity_id=doc.id, details={'changed_fields': sorted(fields)})
    db.flush()
    return True
