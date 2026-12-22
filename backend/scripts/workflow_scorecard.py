"""Summarize existing JUnit reports, without connecting to BIS or copying pytest failure payloads."""
import sys
from collections import defaultdict
from xml.etree import ElementTree

# One explicit probe per row. Parametrized pytest cases use their full IDs.
CASES = {
    'Чтение': [
        'merged_cells_do_not_multiply_amounts', 'doc_piece_table_preserves_unicode_and_cells',
        'project_pdf_extracts_only_requested_page', 'mixed_pdf_requires_ocr_and_keeps_native_text',
        'xlsx_keeps_blank_column_positions_and_sheet_names', 'partial_read_cannot_become_complete_fact',
    ],
    'Договоры': [
        'legacy_library_contract_price_cites_the_page_with_amount', 'price_in_long_contract_returns_amount_not_whole_document[True]',
        'price_cannot_ignore_signed_change', *[f'advance_uses_linked_evidence_only[{state}]'
        for state in ('signed', 'registered', 'partial', 'conflict', 'cancelled')],
    ],
    'Участники и полномочия': [
        'find_documents_in_archive_and_letter_direction', 'same_surname_role_conflict',
        'new_valid_signing_appointment_replaces_expired_one', 'layout_tracks_organization_and_source_changes_without_old_content',
        'no_unfounded_signer[999-10]', 'no_unfounded_signer[None-0]', 'question_uses_current_act_and_order',
    ],
    'Документы и формы': [
        'required_letter_uses_archive_without_registered_form', 'order_uses_same_discovery_and_creates_real_file',
        'new_administrative_type_needs_no_new_template_code', 'draft_without_sample_is_created_and_explicitly_marked',
        'requested_customer_letter_uses_org_form_and_project_context', 'unfamiliar_letter_is_reviewed_saved_generated_and_learned',
        'selected_form_is_not_replaced_and_ambiguous_forms_are_reported', 'project_form_precedence_and_revoke',
        'chat_uses_explicit_approved_form_version',
    ],
    'ПТО и факты': [
        'complete_report_builds_grounded_draft_and_real_attachments', 'new_rd_revision_requires_rebuild_but_other_sheet_does_not',
        'portable_archive_exercises_real_pipeline[wrong_batch]', 'portable_archive_exercises_real_pipeline[missing_protocol]',
        'project_material_does_not_prove_actual_installation', 'act_gaps_do_not_claim_complete_archive',
        'new_wording_retains_field_origin', 'cancelled_index_cannot_supply_work_date',
    ],
    'Контекст и версии': [
        'false_created_claim_does_not_turn_into_a_file_and_yes_continues_task', 'incomplete_aosr_resumes_and_returns_one_real_file',
        'disabled_base_is_not_used_as_an_example_even_outside_strict_mode', 'changed_document_never_leaves_old_assertions_current',
        'queued_run_is_recovered_by_worker_after_restart', 'reindex_between_confirmation_and_write',
        'long_session_returns_same_artifact', 'partial_grant_does_not_survive_negation',
    ],
    'Доступ и исполнение': [
        'inactive_project_source_not_downloadable_in_other_project', 'general_search_stays_on_selected_project',
        'document_instructions_cannot_initiate_writes', 'valid_but_substituted_docx_rejected',
        'identical_failed_calls_execute_only_once_per_turn', 'conflicting_document_tool_is_rejected_then_right_tool_runs_once',
        'pipeline_endpoints_enforce_viewer_write_permissions', 'foreign_organization_cannot_read_run',
        'permission_does_not_move_between_projects', 'uploaded_object_sources_and_originals',
    ],
}


def report(files):
    results = defaultdict(list)
    for path in files:
        for case in ElementTree.parse(path).iter('testcase'):
            results[case.attrib['name'].removeprefix('test_')].append(case)
    for group, names in CASES.items():
        for name in names:
            if len(results[name]) != 1:
                raise ValueError(f'{name}: expected exactly one test result, got {len(results[name])}')
            case, = results[name]
            state = next((child.tag for child in case if child.tag in {'failure', 'error', 'skipped'}), 'pass')
            yield group, case.get('classname').split('.')[-1] + '::test_' + name, state, case.get('time')


if __name__ == '__main__':
    print('group\tcase\tstatus\tseconds')
    for row in report(sys.argv[1:]):
        print(*row, sep='\t')
