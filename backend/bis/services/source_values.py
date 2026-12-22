"""Small, source-aware value records shared by document creators and review UI.

These records describe provenance; they do not promote model output into a
confirmed registry fact. Only active, permission-checked entities may be used.
"""

from __future__ import annotations


def value_record(field, value, entity_type, *, source_type, source_id=None, source_version=None,
                 status='needs_review', method='application', page=None, fragment=None, conflicts=None):
    return {'field': field, 'value': value, 'entity_type': entity_type,
            'source': {'type': source_type, 'id': str(source_id) if source_id else None,
                       'version': str(source_version) if source_version else None,
                       'page': page, 'fragment': fragment},
            'status': status, 'current': status not in ('missing', 'conflict') and source_type != 'unresolved', 'conflicts': conflicts or [], 'method': method}


def letter_evidence(org, project, contract, recipient, data, *, recipient_from_model=False,
                    signer_from_model=False, signer_authority=None, signer_conflicts=None, form=None, basis=None):
    """Expose the actual origin and review status of a generated letter's fields."""
    source = org.updated_at.isoformat() if org.updated_at else None
    rows = [value_record('sender', data.sender.name, 'organization', source_type='organization_card',
                         source_id=org.id, source_version=source, status='registry', method='card')]
    for field in ('inn', 'kpp', 'ogrn', 'address'):
        current = getattr(org, field, None)
        if current:
            rows.append(value_record('sender_' + field, current, 'organization', source_type='organization_card',
                                     source_id=org.id, source_version=source, status='registry', method='card'))
    if project:
        rows.append(value_record('project', project.name, 'project', source_type='project_card',
                                 source_id=project.id, source_version=project.updated_at, status='registry', method='card'))
    if contract:
        rows.append(value_record('contract', contract.number, 'contract', source_type='contract_card',
                                 source_id=contract.id, source_version=contract.updated_at,
                                 status='registry', method='card'))
    if recipient_from_model:
        rows.append(value_record('addressee', data.addressee, 'counterparty', source_type='model_proposal',
                                 status='needs_review', method='model'))
    elif recipient:
        sources = recipient.get('sources') or []
        origin = sources[0] if sources else None
        rows.append(value_record('addressee', data.addressee, 'counterparty',
                                 source_type='project_structure', source_id=recipient.get('counterparty_id'),
                                 source_version=origin.get('document_id') if origin else project.updated_at if project else None,
                                 status='registry', method='card'))
    else:
        rows.append(value_record('addressee', data.addressee, 'counterparty', source_type='unresolved',
                                 status='missing', method='application'))
    signer = data.signer_name or ''
    rows.append(value_record('signer', signer, 'person',
                             source_type='model_proposal' if signer_from_model else 'appointment' if signer_authority else
                                         'organization_settings' if not signer.startswith('[') else 'unresolved',
                             source_id=signer_authority.id if signer_authority else
                                       org.id if not signer_from_model and not signer.startswith('[') else None,
                             source_version=signer_authority.order_number if signer_authority else
                                            source if not signer_from_model and not signer.startswith('[') else None,
                             status='confirmed_authority' if signer_authority else
                                    'conflict' if signer_conflicts else
                                    'needs_authority_review' if not signer.startswith('[') else 'missing',
                             method='model' if signer_from_model else 'card' if signer_authority else 'settings',
                             conflicts=signer_conflicts))
    if form:
        rows.append(value_record('form', form['file_name'], 'document', source_type='approved_library_form',
                                 source_id=form['version_id'], source_version=form['sha256'],
                                 status='approved', method='mapping'))
        rows[-1]['source']['level'] = form.get('level')
    elif basis:
        sample = basis.get('sample') or {}
        rows.append(value_record('form', sample.get('title') or basis.get('mode'), 'document',
                                 source_type=basis.get('mode', 'unresolved'), source_id=basis.get('template_id') or sample.get('id'),
                                 source_version=basis.get('sha256'), status='needs_review', method='layout'))
    rows.append(value_record('subject', data.subject, 'document', source_type='draft_request',
                             status='needs_review', method='model'))
    rows.append(value_record('body', data.body, 'document', source_type='draft_request',
                             status='needs_review', method='model'))
    return rows


def aosr_evidence(project, data, *, form=None, participants=None, facts=None):
    """Use the same provenance shape for acts, without upgrading unverified work facts."""
    rows = [value_record('object', data.object_name, 'project', source_type='project_card',
                         source_id=project.id, source_version=project.updated_at,
                         status='registry', method='card')]
    participants = participants or {}
    party_ids = participants.get('party_ids', {})
    for role in ('developer', 'builder', 'designer', 'performer'):
        party = getattr(data, role, None)
        value = party.name if party and party.name else None
        identifier = party_ids.get(role)
        if not value and role == 'designer':
            continue
        rows.append(value_record(role, value, 'counterparty',
                                 source_type='project_structure' if identifier else 'unresolved',
                                 source_id=identifier, source_version=project.updated_at if identifier else None,
                                 status='missing' if not value else 'registry' if identifier and role != 'performer'
                                        else 'needs_review', method='card'))
    for role, person in data.representatives.items():
        assignment = participants.get('appointments', {}).get(role)
        rows.append(value_record('representative_' + role, person.full_name, 'person',
                                 source_type='appointment', source_id=assignment.id if assignment else None,
                                 source_version=assignment.updated_at if assignment else None, fragment=person.order,
                                 status='registry' if assignment else 'needs_authority_review', method='card'))
    for role in participants.get('ambiguous_representative_roles', []):
        rows.append(value_record('representative_' + role, None, 'person', source_type='appointment',
                                 status='conflict', conflicts=['Несколько действующих назначений'], method='card'))
    fields = {'project_ref': 'project_docs', 'material': 'materials'}
    for field in ('works', 'project_docs', 'materials', 'executive_docs', 'work_start', 'work_end', 'norms'):
        value = getattr(data, field)
        value = value.isoformat() if hasattr(value, 'isoformat') else value
        matches = [f for f in facts or [] if fields.get(f['predicate'], f['predicate']) == field]
        for fact in matches:
            row = value_record(field, value, fact['category'], source_type='project_fact',
                               source_id=fact['document_id'], source_version=fact['source_sha256'],
                               page=fact['page'], fragment=fact['quote'], method=fact['method'], status='needs_review')
            row['source'].update(fact_id=fact['id'], snapshot_id=fact['snapshot_id'],
                                 has_file=fact.get('has_file', False), title=fact.get('source_title'))
            rows.append(row)
        if not matches:
            rows.append(value_record(field, value, 'document', source_type='draft_request' if value else 'unresolved',
                                     status='needs_review' if value else 'missing',
                                     method='user' if facts is not None and field == 'works' else 'application'))
    if form:
        rows.append(value_record('form', form['file_name'], 'document', source_type='approved_library_form',
                                 source_id=form['version_id'], source_version=form['sha256'],
                                 status='approved', method='mapping'))
    return rows


def administrative_evidence(org, project, *, subject, paragraphs, fields, signer_name,
                            signer_position, basis):
    """Record the origin of every value in a generic administrative draft.

    Tool arguments are proposals, never confirmed registry facts or authority.
    An archive example contributes layout only.
    """
    rows = [value_record('sender', org.name, 'organization', source_type='organization_card',
                         source_id=org.id, source_version=org.updated_at, status='registry', method='card')]
    if project:
        rows.append(value_record('project', project.name, 'project', source_type='project_card',
                                 source_id=project.id, source_version=project.updated_at,
                                 status='registry', method='card'))
    for field, value in [('subject', subject), ('body', paragraphs), *sorted(fields.items())]:
        rows.append(value_record(field, value, 'document', source_type='draft_request',
                                 status='needs_review', method='model'))
    for field, value in [('signer_name', signer_name), ('signer_position', signer_position)]:
        rows.append(value_record(field, value, 'person',
                                 source_type='draft_request' if value else 'unresolved',
                                 status='needs_authority_review' if value else 'missing',
                                 method='model' if value else 'application'))
    sample = basis.get('sample') or {}
    rows.append(value_record('form', sample.get('title') or basis.get('mode'), 'document',
                             source_type=basis.get('mode', 'unresolved'),
                             source_id=basis.get('template_id') or sample.get('id'),
                             source_version=basis.get('sha256'), status='needs_review', method='layout'))
    return rows
