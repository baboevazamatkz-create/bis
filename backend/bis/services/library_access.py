"""One read policy shared by API, RAG, agents and background executive jobs."""
from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import and_, event, false, func, or_, select
from sqlalchemy.orm import Session, with_loader_criteria

from bis.models import ConstructionObject, Document, KnowledgeChunk, KnowledgeSource, Organization
from bis.models.libraries import LibraryConnection, LibraryFile, LibraryVersion


@dataclass(frozen=True)
class SourceContext:
    organization_id: uuid.UUID
    object_id: uuid.UUID | None
    strict: bool


def strict_enabled(db, org_id):
    org = db.get(Organization, org_id)
    return bool(org and (org.settings or {}).get("libraries_strict"))


def bind_context(db, org_id, object_id=None):
    project = uuid.UUID(str(object_id)) if object_id else None
    if project:
        obj = db.get(ConstructionObject, project)
        if obj is None or obj.organization_id != org_id:
            raise LookupError("Объект не найден")
    scope = SourceContext(org_id, project, strict_enabled(db, org_id))
    db.info["source_context"] = scope
    return scope


def organization_documents(scope):
    """The active connection owns scope, including imports with a legacy project id."""
    return select(LibraryVersion.document_id).join(LibraryFile,
        LibraryFile.active_version_id == LibraryVersion.id).join(LibraryConnection,
        LibraryConnection.id == LibraryFile.connection_id).where(
            LibraryConnection.organization_id == scope.organization_id,
            LibraryConnection.level == 'organization', LibraryConnection.enabled.is_(True),
            LibraryFile.state == 'ready', LibraryVersion.state == 'ready')


def document_predicate(scope, *, legacy=False):
    return and_(Document.organization_id == scope.organization_id, or_(
        Document.object_id == scope.object_id if scope.object_id else false(),
        Document.id.in_(organization_documents(scope)),
        Document.object_id.is_(None) if legacy else false(),
        and_(Document.object_id.is_(None), func.jsonb_extract_path_text(Document.data, "library_scope") == "organization")),
        or_(func.jsonb_extract_path_text(Document.data, "library_version_id").is_(None),
            Document.id.in_(select(LibraryVersion.document_id).where(LibraryVersion.id.in_(active_versions(scope))))))


def connection_predicate(scope):
    return or_(LibraryConnection.level == "knowledge", and_(
        LibraryConnection.organization_id == scope.organization_id, or_(
            LibraryConnection.level == "organization",
            and_(LibraryConnection.level == "project", LibraryConnection.object_id == scope.object_id)
            if scope.object_id else false())))


def project_connection_predicate(scope):
    return and_(LibraryConnection.organization_id == scope.organization_id,
                LibraryConnection.level == "project",
                LibraryConnection.object_id == scope.object_id if scope.object_id else false())


def active_versions(scope, *, project_only=False):
    return select(LibraryVersion.id).join(LibraryFile, LibraryFile.active_version_id == LibraryVersion.id).join(
        LibraryConnection, LibraryConnection.id == LibraryFile.connection_id).where(
            project_connection_predicate(scope) if project_only else connection_predicate(scope),
            LibraryFile.id == LibraryVersion.file_id, LibraryConnection.enabled.is_(True), LibraryFile.state == "ready",
            LibraryVersion.state == "ready")


def project_source_predicate(scope):
    """Restrict direct project searches and originals regardless of the organization policy."""
    current_sources = select(LibraryVersion.source_id).where(LibraryVersion.id.in_(
        active_versions(scope, project_only=True)))
    linked_version = select(LibraryVersion.id).where(or_(
        LibraryVersion.source_id == KnowledgeSource.id,
        LibraryVersion.document_id == KnowledgeSource.document_id)).exists()
    legacy_documents = select(Document.id).where(
        Document.organization_id == scope.organization_id,
        Document.object_id == scope.object_id if scope.object_id else false(),
        Document.status.notin_(["cancelled", "replaced", "rejected"]),
        func.jsonb_extract_path_text(Document.data, "library_version_id").is_(None),
        func.coalesce(func.jsonb_extract_path_text(Document.data, "library_scope"), "project") == "project")
    return and_(
        KnowledgeSource.organization_id == scope.organization_id,
        KnowledgeSource.status == "active",
        or_(KnowledgeSource.id.in_(current_sources), and_(
            ~linked_version, func.jsonb_extract_path_text(KnowledgeSource.meta, "library_version_id").is_(None),
            func.coalesce(func.jsonb_extract_path_text(KnowledgeSource.meta, "level"), "project") == "project",
            KnowledgeSource.document_id.in_(legacy_documents))))


class ProjectSelectionRequired(ValueError):
    def __init__(self):
        super().__init__("Выберите объект для поиска по проекту")


def selected_project(db, organization_id):
    scope = db.info.get("source_context")
    if not scope or scope.organization_id != organization_id or not scope.object_id:
        raise ProjectSelectionRequired()
    return scope


def search_scope_options(db, organization_id, requested_scope, *, include_global=True):
    if requested_scope == "project":
        return {"project_scope": selected_project(db, organization_id), "include_global": False}
    policy = db.info.get("source_context")
    level = {"norms": "knowledge", "organization": "organization"}.get(requested_scope)
    return {"library_level": level if policy and policy.strict else None, "include_global": include_global}


def source_predicate(scope):
    version_sources = select(LibraryVersion.source_id).where(LibraryVersion.id.in_(active_versions(scope)))
    # Legacy/project uploads remain available only in their explicit project; global demo norms never enter strict RAG.
    project_docs = select(Document.id).where(document_predicate(scope),
        Document.status.notin_(["cancelled", "replaced", "rejected"]),
        func.jsonb_extract_path_text(Document.data, "library_version_id").is_(None))
    return or_(KnowledgeSource.id.in_(version_sources), and_(
        KnowledgeSource.organization_id == scope.organization_id, KnowledgeSource.document_id.in_(project_docs)))


@event.listens_for(Session, "do_orm_execute")
def enforce_reads(state):
    scope = state.session.info.get("source_context")
    if not state.is_select or not scope or state.execution_options.get("library_management"):
        return
    # Cache the query expressions only within this Session. Never cache access decisions,
    # query results or a list of allowed IDs. A scope change replaces the whole tuple.
    key = (scope, bool(state.session.info.get('chat_scope')))
    cached = state.session.info.get('bis_read_options')
    if not cached or cached[0] != key:
        cached = (key, _read_options(*key))
        state.session.info['bis_read_options'] = cached
    state.statement = state.statement.options(*cached[1])


def _read_options(scope, chat_scope):
    from bis.models.facts import BrainInvestigation, FactConflict, FactDecision, FactSnapshot, ProjectFact
    from bis.models.project_reading import ProjectReading

    options = []
    for model in (FactSnapshot, ProjectFact, FactConflict, FactDecision, BrainInvestigation, ProjectReading):
        predicate = and_(model.organization_id == scope.organization_id,
            model.object_id == scope.object_id if scope.object_id else false())
        options.append(with_loader_criteria(model, predicate, include_aliases=True))
    # A project selection is a boundary even in installations using built-in forms.
    # Unassigned legacy files and global standards remain readable outside strict mode.
    if not scope.strict and not scope.object_id and not chat_scope:
        return tuple(options)
    from bis.models import (
        Appointment,
        ChatSession,
        Contract,
        ContractObligation,
        DocumentLink,
        IntakeEvent,
        OrgMemory,
        Task,
    )
    from bis.models.works import EstimateItem, MaterialReceipt, MaterialUsage, ScheduleTask, WorkVolume

    docs = document_predicate(scope, legacy=not scope.strict)
    allowed_docs = select(Document.id).where(docs)
    sources = source_predicate(scope)
    if not scope.strict:
        legacy = and_(or_(KnowledgeSource.organization_id == scope.organization_id,
                          KnowledgeSource.organization_id.is_(None)),
                      func.jsonb_extract_path_text(KnowledgeSource.meta, "library_version_id").is_(None),
                      or_(KnowledgeSource.document_id.is_(None), KnowledgeSource.document_id.in_(allowed_docs)))
        sources = or_(sources, legacy)
    allowed_sources = select(KnowledgeSource.id).where(sources,
                                                     KnowledgeSource.status.notin_(["cancelled", "replaced"]))
    options.extend((
        with_loader_criteria(Document, docs, include_aliases=True),
        with_loader_criteria(KnowledgeSource, sources, include_aliases=True),
        with_loader_criteria(KnowledgeChunk, KnowledgeChunk.source_id.in_(allowed_sources), include_aliases=True),
        with_loader_criteria(DocumentLink, and_(DocumentLink.from_document_id.in_(allowed_docs),
            or_(DocumentLink.to_document_id.is_(None), DocumentLink.to_document_id.in_(allowed_docs))), include_aliases=True),
        with_loader_criteria(ChatSession, and_(ChatSession.organization_id == scope.organization_id,
            ChatSession.object_id == scope.object_id if scope.object_id else ChatSession.object_id.is_(None)), include_aliases=True),
        with_loader_criteria(OrgMemory, and_(OrgMemory.organization_id == scope.organization_id,
            or_(OrgMemory.object_id.is_(None), OrgMemory.object_id == scope.object_id) if scope.object_id else OrgMemory.object_id.is_(None)), include_aliases=True)))
    for model in (Contract, Appointment, Task, EstimateItem, ScheduleTask, WorkVolume, MaterialReceipt, MaterialUsage):
        if hasattr(model, "object_id"):
            options.append(with_loader_criteria(model, and_(model.organization_id == scope.organization_id,
                model.object_id == scope.object_id if scope.object_id else false()), include_aliases=True))
    options.append(with_loader_criteria(IntakeEvent, and_(IntakeEvent.organization_id == scope.organization_id,
        or_(IntakeEvent.object_id.is_(None), IntakeEvent.object_id == scope.object_id)
        if scope.object_id else IntakeEvent.object_id.is_(None)), include_aliases=True))
    options.append(with_loader_criteria(ContractObligation,
        ContractObligation.contract_id.in_(select(Contract.id).where(Contract.organization_id == scope.organization_id,
            Contract.object_id == scope.object_id if scope.object_id else false())), include_aliases=True))
    return tuple(options)


def assert_document(db, doc):
    scope = db.info.get("source_context")
    if scope and (scope.strict or scope.object_id or db.info.get("chat_scope")) and doc:
        allowed = db.scalar(select(Document.id).where(Document.id == doc.id, document_predicate(scope, legacy=not scope.strict)))
        if allowed is None:
            raise LookupError("Документ недоступен в выбранном проекте")
