"""Bounded projection of existing registries for a single authoring request."""
import uuid

from sqlalchemy import or_, select

from bis.models import (
    Contract,
    ContractObligation,
    Document,
    DocumentLink,
    FactConflict,
    FactSnapshot,
    ProjectFact,
)
from bis.security import has_scope
from bis.services.library_access import document_predicate
from bis.services.project_facts import current_query, work_key
from bis.services.project_participants import INACTIVE, current_contract_source
from bis.services.source_values import value_record


def linked_values(ctx, scope, request):
    project = scope.object_id
    if scope.organization_id != ctx.org_id or not has_scope(ctx.user.role, 'documents:read'):
        return [], []
    rows, candidates = [], []
    permitted = select(Document.id).where(document_predicate(scope), Document.status.notin_(INACTIVE),
        or_(Document.source != 'generated', Document.status.in_(['approved', 'signed'])))
    if project and has_scope(ctx.user.role, 'registry:read') and (ctx.draft_task or {}).get('kind') not in ('aosr', 'aook'):
        contracts = ctx.db.scalars(select(Contract).where(Contract.organization_id == ctx.org_id,
            Contract.object_id == project, Contract.status == 'active',
            current_contract_source(scope))
            .order_by(Contract.updated_at.desc(), Contract.id).limit(8)).all()
        for c in contracts:
            rows.append(value_record('contract', {'number': c.number, 'subject': c.subject,
                'counterparty_id': str(c.counterparty_id) if c.counterparty_id else None,
                'end_date': c.end_date.isoformat() if c.end_date else None}, 'contract',
                source_type='contract_card', source_id=c.id, source_version=c.updated_at,
                status='registry', method='card'))
            if c.document_id:
                candidates.append(c.document_id)
        ids = [c.id for c in contracts]
        obligations = ctx.db.scalars(select(ContractObligation).where(
            ContractObligation.organization_id == ctx.org_id, ContractObligation.contract_id.in_(ids),
            ContractObligation.status.in_(['open', 'overdue']))
            .order_by(ContractObligation.due_date, ContractObligation.id).limit(12))
        for item in obligations:
            rows.append(value_record('obligation', {'contract_id': str(item.contract_id),
                'description': item.description[:500], 'party': item.party,
                'due': item.due_date.isoformat() if item.due_date else item.due_text},
                'obligation', source_type='contract_obligation', source_id=item.id,
                source_version=item.updated_at, fragment=item.source_clause,
                method=item.extracted_by or 'card'))
        candidates.extend(ctx.db.scalars(permitted.where(Document.contract_id.in_(ids),
            Document.kind.in_(['incoming_letter', 'letter', 'contract']))
            .order_by(Document.date.desc().nulls_last(), Document.id).limit(6)))
    if ctx.selected_document:
        selected = ctx.db.scalar(permitted.where(Document.id == uuid.UUID(str(ctx.selected_document))))
        if selected:
            candidates.insert(0, selected)
    relations, paths = document_paths(ctx, scope, candidates)
    rows.extend(relations)
    candidates = list(paths)
    key = work_key(request)
    if project and (key or candidates):
        facts = current_query(ctx, project).where(or_(ProjectFact.work_key == key if key else False,
            FactSnapshot.document_id.in_(candidates))).order_by(FactSnapshot.created_at.desc(), ProjectFact.id).limit(12)
        pairs = ctx.db.execute(facts).all()
        conflicts = ctx.db.scalars(select(FactConflict).where(FactConflict.organization_id == ctx.org_id,
            FactConflict.object_id == project, FactConflict.state == 'open',
            or_(*(FactConflict.fact_ids.contains([str(f.id)]) for f, _ in pairs)))).all() if pairs else []
        for fact, snapshot in pairs:
            problems = [c.message for c in conflicts if str(fact.id) in c.fact_ids]
            rows.append(value_record(fact.predicate, fact.value, fact.category, source_type='project_fact',
                source_id=snapshot.id, source_version=snapshot.file_sha256 or snapshot.text_sha256,
                page=fact.page, fragment=(fact.quote or '')[:300], method=snapshot.method,
                status='conflict' if problems else 'needs_review', conflicts=problems))
    # Give each depth a reading slot, even when there are many direct neighbours.
    representatives = {}
    for node, path in paths.items():
        representatives.setdefault(len(path), node)
    return rows, list(dict.fromkeys([*representatives.values(), *candidates]))[:6]


def document_paths(ctx, scope, seeds):
    if not seeds or scope.organization_id != ctx.org_id or not has_scope(ctx.user.role, 'documents:read'):
        return [], {}
    permitted = select(Document.id).where(document_predicate(scope), Document.status.notin_(INACTIVE),
        or_(Document.source != 'generated', Document.status.in_(['approved', 'signed'])))
    allowed = set(ctx.db.scalars(permitted.where(Document.id.in_(seeds))))
    candidates = [node for node in seeds if node in allowed]
    rows = []
    # Breadth first, retaining the shortest path and the original edge direction.
    paths = {node: [node] for node in candidates}
    frontier = list(paths)
    seen = set()
    for depth in range(1, 5):
        if not frontier or len(seen) >= 32:
            break
        ctx.check_cancelled()
        links = ctx.db.scalars(select(DocumentLink).where(DocumentLink.organization_id == ctx.org_id,
            DocumentLink.from_document_id.in_(permitted), DocumentLink.to_document_id.in_(permitted),
            DocumentLink.id.notin_(seen),
            or_(DocumentLink.from_document_id.in_(frontier), DocumentLink.to_document_id.in_(frontier)))
            .order_by(DocumentLink.updated_at.desc(), DocumentLink.id).limit(32 - len(seen)))
        following = []
        for link in links:
            seen.add(link.id)
            start, end = link.from_document_id, link.to_document_id
            parent, child = (start, end) if start in frontier else (end, start)
            path = [*paths[parent], child]
            if child not in paths:
                paths[child] = path
                following.append(child)
            rows.append(value_record('relation', {'from': str(start), 'to': str(end),
                'relation': link.relation, 'depth': depth, 'path': list(map(str, path))},
                'document', source_type='document_link', source_id=link.id,
                source_version=link.updated_at, method='index'))
        frontier = following
    candidates = list(paths)
    if seen:
        titles = dict(ctx.db.execute(select(Document.id, Document.title).where(
            Document.id.in_(candidates), Document.id.in_(permitted))).all())
        for row in rows:
            if row['field'] == 'relation':
                row['value']['titles'] = [titles.get(uuid.UUID(node), 'Недоступно') for node in row['value']['path']]
    return rows, paths
