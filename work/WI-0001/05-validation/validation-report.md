# Validation report

The skill fills "Test runs". The test-engineer fills the other sections. A person fills
`uat-script.md`. G5 reads the tables below, so keep their columns and their headings.

## Test runs

Run by the skill with the profile's commands. Each run's full output is in `reports/`.

| Check | Command | Result | Report |
| --- | --- | --- | --- |
| Regression (unit and integration) | (to be filled) | | |
| Security tests | | | |
| End-to-end (browser) | | | |
| System (running stack) | | | |
| DAST | | | |
| Container image scan | | | |
| Performance (if required) | | | |

## Test case results

One row for every `security`, `e2e` and `uat` test case in `03-solution-design/test-cases.md`.
`deployment` cases need the real host and are proved at G6.

The Result column holds `pass`, `fail` or `accepted-risk`.

The validation plan wrote every row with Result `planned`, a planning marker. The test-engineer replaces it with the run result, and G5 does not pass while a `planned` row remains.

The Evidence column holds one of these:
- `test: <file>::<test name>`: an automated test tagged with the case's ID;
- `report: <file in reports/>`: a check whose output proves the case;
- `manual: <who>, <date>, <what was done>`: a manual check;
- `uat`: for a `uat` case, whose result is in `uat-script.md`.

| TC | Level | Result | Evidence | Notes |
| --- | --- | --- | --- | --- |
| TC-004 | security | planned | test: tests/test_security_auth.py::test_logout_replay_is_refused_on_every_route | written batch 2: replay of 3 requests; existing logout test covers one GET only |
| TC-006 | security | planned | test: tests/test_accounts_password.py::test_a_password_outside_12_to_128_characters_is_refused | tagged (batch 1) with also accounts_password::test_a_password_of_12_64_and_128_characters_is_accepted; 11 and 129 refused, 12, 64, 128 accepted |
| TC-007 | security | planned | test: tests/test_security_network.py::test_the_five_known_passwords_are_in_the_range_api_and_refused | written batch 4: marker network (TRACKER_NETWORK_TESTS=1, set in the checks job); live range API, prefix of a test password only; a swapped sample is recorded via record_property and the output (SD-20) |
| TC-009 | security | planned | test: tests/test_security_auth.py::test_stored_hashes_name_argon2id_with_the_adr_002_parameters | written batch 2: DB dump of two accounts, parse the strings |
| TC-010 | security | planned | test: tests/test_accounts_login.py::test_five_failures_lock_for_fifteen_minutes_and_a_success_resets | tagged (batch 1); 5 failures, 14:59 refused, 15:01 ok |
| TC-011 | security | planned | test: tests/test_accounts_login.py::test_four_failures_then_a_success_never_lock | tagged (batch 1); counter reset by success |
| TC-012 | security | planned | test: tests/test_accounts_login.py::test_address_throttle_blocks_before_hashing_for_fifteen_minutes | tagged (batch 1); 10 failures, 429, verify 0 calls, Y free, 14:59/15:01 |
| TC-013 | security | planned | test: tests/test_security_stack.py::test_a_forged_forwarded_header_is_ignored_through_the_proxy | written batch 5: stack: direct and proxied logins |
| TC-014 | security | planned | test: tests/test_accounts_login.py::test_wrong_name_wrong_password_locked_disabled_and_expired_look_the_same | tagged (batch 1); five cases, bodies identical |
| TC-015 | security | planned | test: tests/test_security_stack.py::test_login_timing_of_the_four_account_states_differs_by_at_most_50_ms | written batch 5: stack, 200 attempts per case; runner noise risk |
| TC-016 | security | planned | test: tests/test_security_auth.py::test_three_simultaneous_logins_two_hash_and_the_third_is_429 | written batch 2: threads, 2 slots; existing test is sequential |
| TC-017 | security | planned | test: tests/test_security_auth.py::test_a_totp_account_has_no_privileged_session_after_the_password_step | written batch 2: extends existing: GETs with the cookies |
| TC-021 | security | planned | test: tests/test_security_access.py::test_every_url_is_refused_at_each_forced_stage | written batch 2: enumerate routes by GET and POST at 3 stages |
| TC-023 | security | planned | test: tests/test_accounts_login.py::test_login_without_mfa_opens_a_session_and_the_next_page_loads | tagged (batch 1) with also accounts_login::test_an_account_with_totp_is_not_signed_in_by_the_password_alone; REP session, TRI to /login/code |
| TC-024 | security | planned | test: tests/test_accounts_mfa_units.py::test_totp_window_is_plus_or_minus_one_step_and_each_code_works_once | tagged (batch 1) with also accounts_mfa::test_a_totp_code_cannot_be_used_twice; window +-1, replay refused |
| TC-026 | security | planned | test: tests/test_accounts_mfa.py::test_recovery_codes_are_stored_only_as_keyed_hashes | tagged (batch 1) with also accounts_mfa::test_the_ten_recovery_codes_are_shown_once_and_each_works_once; accounts_mfa_units::test_a_recovery_code_has_80_bits_in_groups_of_four; 10 codes, 80 bits, keyed hashes, single use |
| TC-027 | security | planned | test: tests/test_security_auth.py::test_a_wrong_recovery_code_costs_at_most_two_hmacs | written batch 2: count HMAC calls, 0 and 10 codes |
| TC-028 | security | planned | test: tests/test_security_auth.py::test_wrong_totp_codes_lock_and_throttle_at_the_boundaries | written batch 2: 14:59/15:01 and 5-minute window; existing covers part |
| TC-030 | security | planned | test: tests/test_security_auth.py::test_an_mfa_reset_audits_one_entry_and_own_account_requests_are_refused | written batch 2: reset-mfa and reset-password, POST and API-047 |
| TC-031 | security | planned | test: tests/test_security_auth.py::test_an_mfa_reset_by_an_admin_or_the_operator_ends_the_sessions | written batch 2: admin path then operator command |
| TC-032 | security | planned | test: tests/test_security_access.py::test_no_http_route_performs_the_operator_mfa_reset | written batch 2: URL pattern enumeration plus command |
| TC-036 | security | planned | test: tests/test_accounts_mfa_units.py::test_generate_temp_password_gives_16_characters_from_62_and_no_repeats | tagged (batch 1) with also accounts_password::test_a_temporary_password_signs_in_once_and_the_session_can_still_finish_the_change; usermgmt::test_the_create_form_has_no_password_field_and_the_password_is_shown_once; 16 of 62 characters, second use refused; check msg.login_failed |
| TC-039 | security | planned | test: tests/test_security_auth.py::test_five_wrong_current_passwords_leave_the_hash_unchanged | written batch 2: follows CD-05 (VD-04): hash unchanged, locked 15 min, old password works after the lock |
| TC-040 | security | planned | test: tests/test_accounts_password.py::test_change_ends_other_sessions_cycles_the_key_and_audits | tagged (batch 1) with also usermgmt_actions::test_a_password_reset_ends_sessions_and_pending_logins_and_a_busy_slot_keeps_the_token; change and reset end sessions |
| TC-041 | security | planned | test: tests/test_accounts_login.py::test_a_disabled_user_loses_the_session_at_the_next_request | tagged (batch 1) with also usermgmt_actions::test_a_disabled_account_shows_as_disabled_and_its_sessions_end; disable ends sessions |
| TC-042 | security | planned | test: tests/test_security_auth.py::test_a_disabled_totp_account_is_refused_with_the_generic_message | written batch 2: password and right code, disabled |
| TC-047 | security | planned | test: tests/test_security_auth.py::test_an_attacker_cannot_keep_a_victim_locked_after_an_unlock | written batch 2: lock REP, block X, unlock, login elsewhere |
| TC-051 | security | planned | test: tests/test_security_audit.py::test_enabling_an_account_writes_one_user_enable_entry | written batch 3: one entry actor ADM target REP |
| TC-061 | security | planned | test: tests/test_security_static.py::test_no_account_or_default_credential_is_seeded | new: static test (batch 1) plus stack test test_default_logins_are_refused_on_a_fresh_stack (batch 5, fresh stack and built image); both tagged TC-061 |
| TC-062 | security | planned | test: tests/test_security_audit.py::test_first_admin_create_logs_no_password | written batch 3: audit entry exists; caplog has no password |
| TC-063 | security | planned | test: tests/test_security_auth.py::test_the_session_idles_out_after_30_minutes | written batch 2: 29:59 ok, +30:01 refused, frozen clock |
| TC-064 | security | planned | test: tests/test_security_auth.py::test_the_session_ends_12_hours_after_login_though_active | written batch 2: request every 10 min; existing test is unit only |
| TC-065 | security | planned | test: tests/test_security_auth.py::test_the_session_key_changes_at_login_with_and_without_totp | written batch 2: both flows; existing covers password-only |
| TC-066 | security | planned | test: tests/test_security_auth.py::test_1000_session_keys_are_distinct_and_long | written batch 2: 1,000 logins |
| TC-067 | security | planned | test: tests/test_security_stack.py::test_the_session_cookie_attributes_over_https | written batch 5: stack: Set-Cookie of __Host-sessionid |
| TC-068 | security | planned | test: tests/test_security_access.py::test_every_post_route_refuses_a_missing_wrong_or_foreign_csrf_token | written batch 2: enumerate POST routes, three variants |
| TC-070 | security | planned | test: tests/test_security_auth.py::test_every_unsafe_next_value_redirects_home_after_login_and_the_code_step | written batch 2: all 10 values on /login and /login/code |
| TC-071 | security | planned | test: tests/test_security_access.py::test_the_301st_request_in_a_minute_is_429_with_retry_after | written batch 2: existing rate test lacks Retry-After and next minute |
| TC-072 | security | planned | test: tests/test_security_uploads.py::test_30_uploads_in_an_hour_are_accepted_and_the_31st_is_429 | written batch 3: valid images, then after the hour |
| TC-073 | security | planned | test: tests/test_security_access.py::test_every_route_redirects_or_401s_an_anonymous_request | written batch 2: all routes, normal and HX; existing test uses one route |
| TC-075 | security | planned | test: tests/test_security_items.py::test_a_reporter_cannot_change_priority_rank_status_or_assignee_directly | written batch 2: 10 requests on I and J |
| TC-076 | security | planned | test: tests/test_items.py::test_a_reporter_edits_an_own_new_item_and_not_an_item_in_progress | tagged (batch 1) with also items::test_a_reporter_cannot_edit_the_item_of_another_reporter; edit rights J, K refused, I allowed |
| TC-077 | security | planned | test: tests/test_security_items.py::test_the_assignee_cannot_change_priority_rank_assignee_or_edit_a_completed_item | written batch 2: 4 requests refused |
| TC-078 | security | planned | test: tests/test_security_access.py::test_reporter_and_triager_are_refused_on_every_admin_route | written batch 2: REP, TRI, ADM matrix over API-022..032, 047 |
| TC-079 | security | planned | test: tests/test_security_uploads.py::test_attachment_routes_redirect_the_anonymous_and_404_the_rest | written batch 3: 5 steps; existing test is partial |
| TC-080 | security | planned | test: tests/test_security_items.py::test_every_status_pair_outside_the_table_is_403_for_every_role | written batch 2: role by pair matrix; 403 text: msg.transition_refused if the role has some move, else policy msg.err_403 (CD-07) |
| TC-081 | security | planned | test: tests/test_security_items.py::test_a_reporter_and_an_assignee_cannot_send_an_item_back_or_reopen_it | written batch 2: two pairs |
| TC-082 | security | planned | test: tests/test_security_items.py::test_every_invalid_input_names_its_field_or_is_a_400 | written batch 2: inputs (a) to (j) incl. (b) type task |
| TC-083 | security | planned | test: tests/test_security_items.py::test_extra_fields_are_ignored_and_a_reporter_cannot_create_an_admin | written batch 2: extra fields; role=Admin 403 |
| TC-084 | security | planned | test: tests/e2e/test_e2e_ui.py::test_script_payloads_are_shown_as_text_and_open_no_dialog | written batch 6: Chromium and Firefox, payloads in titles, descriptions, bug details and a display name, no dialog; raw HTML escaped; semgrep part: sast-semgrep.txt and test_no_unsafe_markup |
| TC-085 | security | planned | test: tests/test_security_access.py::test_a_sql_injection_string_is_stored_as_text_and_changes_nothing | written batch 2: inputs (a) to (d); static part: test_no_query_in_the_source_is_built_from_strings (batch 2) and bandit, semgrep reports |
| TC-086 | security | planned | test: tests/test_security_stack.py::test_every_response_carries_the_fixed_security_headers | written batch 5: stack: page, redirect, 400..503, attachments |
| TC-087 | e2e | planned | test: tests/e2e/test_e2e_ui.py::test_the_inline_script_is_blocked_and_no_screen_has_a_csp_violation | written batch 6: 17 screens, console read |
| TC-088 | security | planned | test: tests/test_security_static.py::test_no_template_or_own_static_file_has_inline_style_or_bootstrap_data_attributes | new: written batch 1: templates, static; DEFECT: test_every_bootstrap_data_image_... fails (form-select, form-check-input, is-invalid use unoverridden data: images); rendered pages in batch 2 |
| TC-089 | security | planned | test: tests/test_security_static.py::test_a_good_sbom_passes_and_each_of_the_six_bad_variants_fails_naming_the_item | new: moved from existing: 3 of 6 bad variants untested; written in batch 1 |
| TC-090 | security | planned | test: tests/test_security_access.py::test_a_500_a_404_and_a_403_show_only_the_generic_text | written batch 2: forced exception view |
| TC-091 | security | planned | test: tests/test_security_access.py::test_authenticated_responses_are_no_store_and_a_logged_out_cookie_shows_nothing | written batch 2: browser Back part in the e2e file |
| TC-092 | security | planned | test: tests/test_security_stack.py::test_an_unknown_host_is_refused_by_the_app_and_the_proxy | written batch 5: direct to app and through the proxy |
| TC-109 | e2e | planned | test: tests/e2e/test_e2e_ui.py::test_dragging_the_last_row_above_the_first_persists_after_reload | written batch 6: native HTML5 drag (G4 item); Firefox may need dispatched drag events |
| TC-111 | e2e | planned | test: tests/e2e/test_e2e_ui.py::test_arrow_keys_on_the_move_buttons_move_rows_with_and_without_javascript | written batch 6: JS on and off |
| TC-134 | security | planned | test: tests/test_security_uploads.py::test_html_svg_and_pdf_are_refused_and_a_gif_named_exe_is_stored_as_gif | written batch 3: existing tests cover pdf, html, svg only |
| TC-135 | security | planned | test: tests/test_security_uploads.py::test_the_size_limit_at_its_boundary_and_the_sixth_file | written batch 3: 11 MB proxy cut in the stack test test_an_11_mb_upload_is_cut_by_the_proxy_with_the_fixed_headers (batch 5, also tagged TC-135) |
| TC-137 | security | planned | test: tests/test_attachments_upload.py::test_metadata_in_the_upload_is_not_in_the_stored_file | tagged (batch 1) with also imgworker_jobs::test_metadata_is_dropped_from_every_format; imgworker_jobs::test_an_animation_keeps_every_frame_up_to_200_and_a_201st_is_refused; imgworker_jobs::test_anything_that_is_not_an_allowed_image_is_refused; metadata dropped, 3-frame GIF, corrupt refused |
| TC-138 | security | planned | test: tests/test_attachments_upload.py::test_a_hostile_file_name_and_type_never_reach_a_path_or_the_database | tagged (batch 1) with also attachments_upload::test_an_upload_stores_the_re_encoded_file_and_audits_it; generated <aa>/<uuid4> name only |
| TC-139 | security | planned | test: tests/test_attachments_serve.py::test_the_inline_route_sends_the_headers_of_api_019 | tagged (batch 1) with also attachments_serve::test_the_download_route_sends_the_headers_of_api_020_with_a_generated_name; download and inline headers |
| TC-140 | security | planned | test: tests/test_security_uploads.py::test_delivery_needs_a_session_for_normal_and_htmx_requests_and_after_logout | written batch 3: existing covers the anonymous GET only |
| TC-141 | security | planned | test: tests/test_security_stack.py::test_a_25_megapixel_png_decodes_inside_the_worker_memory_limit | written batch 5: ADR-015 OOM check in the real worker container (stack batch); worker cases incl. 9 s and 11 s hooks already in test_security_uploads.py::test_decode_limits_with_the_real_worker (batch 3, also tagged TC-141) |
| TC-142 | security | planned | test: tests/test_security_uploads.py::test_a_misbehaving_worker_gives_503_and_stores_nothing | written batch 3: fake worker, 5 bad replies |
| TC-143 | security | planned | test: tests/test_security_stack.py::test_the_worker_container_is_sealed | written batch 5: docker inspect; NAS confirmation is TC-234 |
| TC-147 | security | planned | test: tests/test_security_uploads.py::test_upload_and_remove_follow_the_rights_table | written batch 3: HTTP matrix incl. uploader dimension |
| TC-149 | security | planned | test: tests/test_security_uploads.py::test_quota_and_free_space_boundaries | written batch 3: also TC-223 to TC-225, TC-320, TC-321 |
| TC-150 | security | planned | test: tests/test_security_ops.py::test_no_delete_route_exists_and_a_removed_file_goes_after_48_hours | written batch 3: 47 h and 49 h |
| TC-151 | security | planned | test: tests/test_security_ops.py::test_bad_queue_rows_are_kept_and_the_maint_account_is_confined | written batch 3: ../ row, non-uuid row, maint on tracker |
| TC-152 | security | planned | test: tests/test_security_audit.py::test_each_login_and_account_event_adds_exactly_its_entries | written batch 3: E1 to E10 |
| TC-153 | security | planned | test: tests/test_security_audit.py::test_audit_entries_hold_ids_and_no_names | written batch 3: search for the failed login name |
| TC-154 | security | planned | test: tests/test_security_stack.py::test_no_secret_or_personal_value_is_in_any_log | written batch 5: app, proxy, audit, docker logs |
| TC-155 | security | planned | test: tests/test_security_stack.py::test_the_app_account_cannot_change_or_delete_audit_rows | written batch 5: real app account on the stack; also TC-190 |
| TC-156 | security | planned | test: tests/test_security_stack.py::test_the_audit_retention_account_deletes_an_old_entry_and_the_app_account_cannot | written batch 5: stack |
| TC-157 | security | planned | test: tests/test_maintenance_jobs.py::test_prune_audit_deletes_entries_over_365_days_old_and_keeps_newer_ones | tagged (batch 1); 365-day prune; CI uses root account, grants are TC-155 |
| TC-158 | security | planned | test: tests/test_items.py::test_capture_writes_one_item_create_entry_with_no_detail_and_ranks_stay_one_to_n | tagged (batch 1) with also items::test_an_edit_writes_one_audit_entry_with_the_changed_field_names_and_no_values; item_create and item_edit entries |
| TC-159 | security | planned | test: tests/test_items_actions.py::test_a_status_change_writes_one_entry_with_the_field_name_and_no_value | tagged (batch 1) with also items_actions::test_a_priority_move_writes_one_entry_naming_the_fields_and_the_same_level_writes_nothing; items_actions::test_an_assignee_change_writes_one_entry_with_the_field_name_only; items_rank::test_a_move_writes_one_entry_naming_the_field_and_only_the_moved_item_changes; one entry per change, four tests |
| TC-160 | security | planned | test: tests/test_security_audit.py::test_a_stale_request_a_refusal_and_a_failed_audit_insert_write_or_change_nothing | written batch 3: existing tests cover parts |
| TC-161 | security | planned | test: tests/test_maintenance_jobs.py::test_prune_audit_deletes_entries_over_365_days_old_and_keeps_newer_ones | tagged (batch 1) with also items_rank::test_a_move_writes_one_entry_naming_the_field_and_only_the_moved_item_changes; prune 364/366 days; move writes one entry |
| TC-162 | security | planned | test: tests/test_security_audit.py::test_own_account_requests_are_refused_and_other_admin_actions_work | written batch 3: extends the SEC-100 existing test |
| TC-163 | security | planned | test: tests/test_security_audit.py::test_anonymise_writes_one_entry_without_the_former_name | written batch 3: one anonymise entry, ids only |
| TC-164 | security | planned | test: tests/test_security_audit.py::test_an_anonymised_account_keeps_no_name_or_credential | written batch 3: dump and schema search |
| TC-165 | security | planned | test: tests/test_security_static.py::test_the_account_model_and_every_user_form_hold_no_contact_data | new: written batch 1: model, forms; db test of the real table |
| TC-166 | security | planned | test: tests/test_security_ops.py::test_the_ledger_holds_id_and_date_and_survives_restore_and_prune | written batch 3: ledger after restore and prune |
| TC-167 | security | planned | test: tests/test_security_ops.py::test_an_older_backup_holds_the_gate_until_post_restore_and_the_name_is_gone | written batch 3: restore simulation |
| TC-168 | security | planned | test: tests/test_security_ops.py::test_a_foreign_ledger_line_holds_the_gate_and_nothing_is_applied_without_confirmation | written batch 3: moved from existing: no test shows nothing is applied before the typed confirmation |
| TC-169 | security | planned | test: tests/test_restore_gate.py::test_a_pending_restore_is_503_with_the_fragment_and_healthz_stays_200 | tagged (batch 1) with also restore_gate::test_begin_restore_sets_pending_manual_and_writes_the_audit_entry; restore_gate::test_an_older_database_closes_the_gate_as_detected_with_one_system_audit_entry; restore_gate::test_no_restore_state_row_closes_the_gate_and_healthz_answers; ops_units::test_the_gate_reconciles_and_detects_at_start_and_detects_every_five_minutes; three closed-gate cases, 5-minute detect |
| TC-170 | security | planned | test: tests/test_security_ops.py::test_post_restore_replays_only_the_rights_removing_events | written batch 3: one scenario, 7 events and forged rows |
| TC-171 | security | planned | test: tests/test_security_ops.py::test_a_wrong_confirmation_or_skip_replay_applies_nothing | written batch 3: moved from existing: wrong confirmation tested with no replayable event |
| TC-175 | security | planned | test: tests/test_backup_job.py::test_retention_keeps_29_days_removes_31_days_and_drops_an_old_chain_only_when_safe | tagged (batch 1); 29-day kept, 31-day removed |
| TC-179 | security | planned | test: tests/test_restore_verify.py::test_a_good_set_passes_and_the_plan_lists_the_chain_base_first | tagged (batch 1) with also restore_verify::test_an_unsigned_file_is_refused; restore_verify::test_a_file_with_one_flipped_byte_is_refused; restore_verify::test_an_altered_manifest_is_refused; restore_verify::test_a_manifest_that_is_missing_from_the_chain_is_out_of_sequence; restore_verify::test_a_missing_attachment_set_makes_the_set_incomplete; restore_verify::test_a_refused_restore_starts_no_sink; good set, five bad sets, no data loaded |
| TC-182 | security | planned | test: tests/test_security_access.py::test_hsts_is_on_every_response | written batch 2: written batch 2; also static test_the_deploy_check_passes_at_warning_level (check --deploy) |
| TC-185 | security | planned | test: tests/test_security_static.py::test_the_compose_file_passes_every_clause_of_the_lint_rules | new: written batch 1/2: read with ADR-007 (db_migrate_password in migrate and db) and ADR-011 (volinit sets ownership) |
| TC-186 | security | planned | test: tests/test_security_stack.py::test_no_container_runs_as_root_or_privileged | written batch 5: docker inspect and id; NAS confirmation TC-234 |
| TC-187 | security | planned | test: tests/test_security_stack.py::test_only_the_app_and_the_proxy_have_a_route_out | written batch 5: outbound TCP from 5 services |
| TC-188 | security | planned | test: tests/test_security_stack.py::test_no_secret_is_in_an_image_the_dump_or_a_backup_set | written batch 5: also gitleaks report (secrets.txt) |
| TC-189 | security | planned | test: tests/test_security_auth.py::test_totp_secrets_are_encrypted_and_rotation_keeps_codes_working | written batch 2: existing rotation tests are partial |
| TC-190 | security | planned | test: tests/test_security_stack.py::test_the_app_account_cannot_change_or_delete_audit_rows | written batch 5: same test as TC-155 (DROP TABLE, CREATE USER, audit UPDATE as the app account); stack job |
| TC-193 | security | planned | report: image_scan-ci.txt | report: trivy: 0 for project images; E-1, E-2 accepted to 2026-12-25; also pip-audit, semgrep, hadolint reports |
| TC-194 | security | planned | test: tests/test_verify_release.py::test_a_changed_tar_fails_before_docker_load | tagged (batch 1) with also verify_release::test_a_different_image_id_fails_after_the_load; verify_release::test_every_service_must_set_pull_policy_never; tar, image ID, pull_policy |
| TC-196 | security | planned | test: tests/test_maintenance_units.py::test_only_rolled_files_older_than_30_days_are_deleted | tagged (batch 1) with also maintenance_units::test_the_proxy_log_command_reports_and_never_touches_the_active_file; 30-day purge of rolled logs |
| TC-204 | e2e | planned | test: tests/e2e/test_e2e_journeys.py::test_the_scripted_suite_of_every_function | written batch 6: Chromium and Firefox in CI count as the evidence; the other targets (Edge, previous majors of Chrome, Firefox and Edge) are an accepted risk under VD-03; Safari stays under SD-19 |
| TC-205 | e2e | planned | test: tests/e2e/test_e2e_a11y.py::test_axe_finds_no_violation_on_any_screen | written batch 6: axe-core from a pinned PyPI package; WCAG 2.0/2.1 A and AA, every screen and state |
| TC-206 | uat | planned | uat | uat: keyboard pass, signed per browser |
| TC-207 | uat | planned | uat | uat: Safari; SD-19, expected accepted-risk |
| TC-209 | e2e | planned | test: tests/e2e/test_e2e_ui.py::test_the_same_instant_shows_in_two_time_zones_and_as_utc_text | written batch 6: two contexts, JS off, DB read |
| TC-215 | uat | planned | uat | uat: capture-to-completed journey |
| TC-216 | uat | planned | uat | uat: account lifecycle journey |
| TC-219 | security | planned | test: tests/test_security_auth.py::test_wrong_recovery_codes_lock_and_throttle_at_the_boundaries | written batch 2: two steps |
| TC-220 | security | planned | test: tests/test_security_auth.py::test_the_address_counting_window_is_five_minutes | written batch 2: X at 5:01, Y 11th |
| TC-221 | security | planned | test: tests/test_security_uploads.py::test_three_simultaneous_uploads_two_run_and_the_third_is_503 | written batch 3: real worker thread; 500 ms timing |
| TC-222 | security | planned | test: tests/test_security_uploads.py::test_a_decode_that_overruns_is_refused_and_the_worker_keeps_running | written batch 3: hook on, hook off |
| TC-223 | security | planned | test: tests/test_security_uploads.py::test_quota_and_free_space_boundaries | written batch 3: one byte over quota |
| TC-224 | security | planned | test: tests/test_security_uploads.py::test_quota_and_free_space_boundaries | written batch 3: at the quota |
| TC-225 | security | planned | test: tests/test_security_uploads.py::test_quota_and_free_space_boundaries | written batch 3: free space 10 GB and below |
| TC-226 | security | planned | test: tests/test_backup_job.py::test_the_space_check_accepts_exactly_the_remaining_space_and_refuses_one_byte_more | tagged (batch 1) with also backup_job::test_too_little_space_exits_non_zero_writes_no_set_and_records_the_failure; restore_gate::test_the_status_screen_and_the_banner_warn_after_a_failure_or_26_hours_and_only_for_admins; 50 GB boundary, failure recorded, warning shown |
| TC-227 | security | planned | test: tests/test_security_items.py::test_nine_routes_for_an_unknown_item_answer_404 | written batch 2: nine requests |
| TC-230 | security | planned | test: tests/test_security_audit.py::test_each_user_event_adds_exactly_its_entry | written batch 3: A1 to A5 |
| TC-231 | security | planned | test: tests/test_security_audit.py::test_each_item_event_adds_exactly_its_entry | written batch 3: I1 to I7 |
| TC-232 | e2e | planned | test: tests/e2e/test_e2e_ui.py::test_a_double_click_on_submit_creates_one_item | written batch 6: two clicks in 50 ms |
| TC-233 | e2e | planned | test: tests/e2e/test_e2e_ui.py::test_select_arrows_and_check_marks_load_from_static | written batch 6: computed background images |
| TC-235 | security | planned | test: tests/test_security_network.py::test_the_breach_check_sends_only_the_hash_prefix | written batch 4: marker network; local TLS stub with a throw-away certificate for api.pwnedpasswords.com: SNI, Host, path, Add-Padding, no cookie |
| TC-236 | security | planned | test: tests/test_security_stack.py::test_the_migrate_secret_and_the_tls_key_volume_are_mounted_only_where_adr_007_says | written batch 5: docker inspect; read as no service other than migrate and db (ADR-007) |
| TC-250 | security | planned | test: tests/test_security_auth.py::test_the_enrolment_page_has_one_inline_svg_whose_qr_matches_the_secret | written batch 2: compare page QR modules with the segno matrix of the same secret (no decoder dependency) |
| TC-272 | e2e | planned | test: tests/e2e/test_e2e_ui.py::test_a_failed_status_request_shows_the_request_failed_notice | written batch 6: HTML 502 run and offline run |
| TC-282 | security | planned | test: tests/test_security_access.py::test_unknown_notice_values_show_nothing | written batch 2: 4 URLs, 6 values |
| TC-283 | security | planned | test: tests/test_security_access.py::test_unknown_reason_and_notice_values_show_nothing_on_the_login_page | written batch 2: 3 values plus notice |
| TC-287 | security | planned | test: tests/test_security_stack.py::test_an_11_mb_upload_is_cut_by_the_proxy_with_the_fixed_headers | written batch 5: through the proxy |
| TC-288 | security | planned | test: tests/test_security_stack.py::test_healthz_through_the_proxy_is_404_with_the_fixed_headers | written batch 5: through the proxy |
| TC-289 | security | planned | test: tests/test_security_stack.py::test_plain_http_is_redirected_with_the_fixed_headers | written batch 5: port 8080 |
| TC-290 | security | planned | test: tests/test_security_stack.py::test_the_proxy_adds_exactly_one_of_each_security_header | written batch 5: inline and list responses |
| TC-309 | security | planned | test: tests/test_security_static.py::test_no_code_updates_an_action_token_or_an_upload_attempt | new: written batch 1: text and AST search of src; semgrep report as support |
| TC-316 | security | planned | test: tests/test_security_items.py::test_the_check_order_authentication_lookup_policy_input_version | written batch 2: seven requests in order; step 4 is read as 400 under VD-06 (D-02, fixed) |
| TC-317 | security | planned | test: tests/test_security_uploads.py::test_each_bad_image_is_400_upload_type_and_counts_one_attempt | written batch 3: inputs (a) to (e) plus control |
| TC-319 | security | planned | test: tests/test_security_audit.py::test_requests_that_change_nothing_add_no_audit_row | written batch 3: requests (a) to (e) add 0 rows, (f) adds one access_denied |
| TC-320 | security | planned | test: tests/test_security_uploads.py::test_quota_and_free_space_boundaries | written batch 3: used space boundaries |
| TC-321 | security | planned | test: tests/test_security_uploads.py::test_quota_and_free_space_boundaries | written batch 3: free space boundaries |
| TC-341 | security | planned | test: tests/test_security_access.py::test_20_parallel_requests_count_exactly_20 | written batch 2: 20 threads |
| TC-342 | security | planned | test: tests/test_security_access.py::test_a_slow_request_does_not_lower_the_rate_counter | written batch 2: R1 stalls, R2 runs |

## Defects

One row per failure found in validation. The Status column holds `open`, `fixed` or `accepted-risk`.

| ID | Test case | Severity | Description | Fix | Status |
| --- | --- | --- | --- | --- | --- |
| D-01 | TC-088 (also TC-233) | medium | `bootstrap.min.css` holds `data:image/svg+xml` URLs that classes used by the templates reach (`.form-select`, `.form-check-input:checked`, `.form-control.is-invalid`, `.form-select.is-invalid`). `app.css` overrides none of them, although the design (ux-design, Bootstrap built-in `data:` images) requires it: the CSP allows images from `'self'` only, so the select arrows, check marks and invalid icons are blocked. Found by `tests/test_security_static.py::test_every_bootstrap_data_image_that_a_used_class_reaches_is_overridden_in_app_css`, run locally (1 failed). | Added six local SVG files `src/static_client/static/img/bs-*.svg` (select-arrow, check, radio-dot, indeterminate, valid, invalid; drawn in this project, no download, fixed stroke colours per the UX table) and overrides in `app.css` for `--bs-form-select-bg-img`, `--bs-form-check-bg-image` (checkbox, radio, indeterminate), `--bs-form-select-bg-icon` and the valid and invalid field `background-image`, with `url("../img/...")`. CSP unchanged; `VENDORED.txt` notes that the files are project files. CI must still rerun. | fixed |
| D-02 | TC-316 | medium | Step 4 of the check-order test: TRI posts `to` = Completed (not in the table) with `version` = "abc"; the TC expects 403, the code answers 400, because `item_status` validates the version before the transition table. The existing test `test_a_bad_value_or_version_is_a_400_before_a_stale_version_is_a_409` asserts the 400 and cites CD-07, but CD-07 only moves the table check behind the stale-version check; it says nothing on a malformed version. Found by reading the code and that assertion; `tests/test_security_items.py::test_the_check_order_authentication_lookup_policy_input_version` is expected to fail on this step, CI confirms. | no code change; TC-316 step 4 is read as 400 under VD-06; the test asserts 400 | fixed |
| D-03 | TC-141 | high | On the real stack the upload of a valid 5000x5000 RGBA PNG (under the 10,000,000 byte cap; the request passed CSRF, rights and rate checks) is answered 503 `msg.upload_down` and the app logs `image worker unavailable: WorkerDown` within a second, while the worker container is healthy and its own ping passes. The in-process and process-level worker tests all pass, so the fault is in how the app and the worker container are connected (socket path, owner or group of `/imgsock/imgworker.sock`, or the volume), or in the worker closing the connection for this job. Found in CI run 45714600149. The test now prints the worker log, the `/imgsock` listing in both containers, the app's groups and a connect attempt from the app when it fails. | Root cause (CI run 45763156559): `volinit` runs `chmod 2770` on `/vol/imgsock` as root with only CHOWN and FOWNER; without the FSETID capability a chmod by a process outside the file's group silently drops the setgid bit, so the socket took the worker's own group 10002 and the app (groups incl. 10123) could not connect. Fix: the worker now sets the socket's group itself after `bind` (`imgworker/sockperm.py`: `chown(path, -1, 10123)` then `chmod 0660`, group from `IMGWORKER_SOCKET_GID`, default 10123; the worker is a member of 10123 through `group_add`), and stops at start if it cannot. Mode stays 0660, no capability added, worker still has no network. `volinit.sh` has a comment on the dropped bit. Local tests `tests/test_imgworker_sockperm.py`. CI must rerun (the stack test proves the connect). | fixed |
| D-04 | TC-188, TC-226 | high | On the real stack the catch-up backup at start fails: `backup: FAILED: the row counts could not be read: --------------` and `the catch-up run failed; see backup.json` (CI run 45714600149, `src/deploy/backup_job.py` `counts()`, the `mariadb` client call as the `backup` account). No backup set is written, so TC-188 (no secret in a backup set) cannot be proved and the backup warning is on from the first run. The error text is cut to a banner by `_short`, so the cause is not visible. | Cause found by elimination, to be confirmed by CI: the grants (SELECT on `tracker.*`) and table names are right and the dump in the same run works, so the SQL error comes from a missing table: `backup` started after `volinit` and `db` only, not after `migrate`, and its start-up catch-up run counted rows before migrate had created `item`, `attachment` and `user_account` (the client echoes the statement between lines of dashes, so `_short` kept only the dashes). Fix: `compose.yaml` `backup` now also waits for `migrate` (`service_completed_successfully`); `backup_job.client_error` now reports the client's `ERROR` line(s) with dash lines dropped, the password and option-file name replaced by `***`, cut at 400 characters (also for the dump). The password still reaches the client only through the 0600 option file. No grant changed. Local tests `tests/test_backup_counts.py`. CI must rerun. | fixed |
| D-05 | TC-188 | low | gitleaks (`generic-api-key`) flagged a fixed fake password literal in `tests/test_backup_counts.py` line 14, added with the D-04 fix in e667689; never a real credential, but tests must use generated values | the test generates its value per run (`secrets.token_urlsafe`, 9fce234); the CI scan runs `--redact --verbose`; the one historic finding is ignored by its exact fingerprint in `.gitleaksignore` with the reason | fixed |
| D-06 | TC-084, TC-087, TC-109, TC-111, TC-204, TC-205, TC-209, TC-232, TC-233, TC-272 (all browser tests) | high | No real browser can log in to the stack or submit any form. The browser sends `Origin: null` on a POST because every response carries `Referrer-Policy: no-referrer` (SEC-034, TC-086), and the Django CSRF check refuses it: the app log of CI run 45771172242 has `Forbidden (Origin checking failed - null does not match any trusted origins.): /login` for Chromium and for Firefox, and the login page never moves on. The stack tests did not see it because their client sends an explicit `Origin`. All 20 browser runs end in the session set-up (login of the seeded Admin). | Fixed under VD-07: `Referrer-Policy: same-origin` in `SecurityHeadersMiddleware`, `SECURE_REFERRER_POLICY` and the Caddyfile `(security_headers)` snippet; `null` is still not trusted. TC-086 and the deploy-file and header tests read `same-origin`. Regression test `tests/test_accounts_login.py::test_a_null_origin_stays_refused_and_the_real_origin_is_accepted` (db, runs in CI). CI must rerun, including the browser tests. | fixed |

## Accepted risks

One row per requirement whose `verified` value is `accepted-risk`. The Decision column names the
user's decision that accepts it, recorded in a `user-decisions.md`.

| Requirement | Decision | Reason | Expires |
| --- | --- | --- | --- |
