# Safety: every risk in PLAN §5 and the tests that cover it

Each row names the protection and the tests that would fail if it broke. Test references are
`file::function`; `tests/structural/test_docs.py` checks that every one of them exists.
Tier D (real filesystems, run by the user with `tests/fsmatrix/run.sh`) is listed separately.

## Invariants (§5.1)

| Invariant | Protection | Tests |
|---|---|---|
| I1 rename-only | AST rules: only `executor.py` calls the primitive; only writer modules write; deleting is banned except our own journal / pending-plan files | `tests/structural/test_structure.py::test_engine_has_no_violations`, `tests/structural/test_structure.py::test_checker_catches_forbidden_code`, `tests/structural/test_structure.py::test_only_history_may_unlink_and_only_via_os_unlink`, `tests/structural/test_structure.py::test_writer_modules_may_write_but_never_delete`, `tests/structural/test_structure.py::test_front_ends_change_files_only_through_the_engine`, `tests/structural/test_structure.py::test_frontend_checker_catches_file_changes` |
| I2 kernel no-clobber on measured filesystems | `renameat2(RENAME_NOREPLACE)` only; allowlist with committed evidence | `tests/unit/test_sysops.py::test_existing_target_is_never_replaced`, `tests/unit/test_sysops.py::test_renameat2_flag_constant`, `tests/structural/test_structure.py::test_every_allowlist_entry_cites_committed_evidence`, `tests/unit/test_scan.py::test_fsinfo_refuses_unlisted_type`, `tests/unit/test_validate.py::test_fs_not_allowlisted` |
| I3 write-ahead | plan section + directory fsynced before step 1; no record, no rename | `tests/unit/test_journal.py::test_plan_section_is_synced_before_the_journal_is_returned`, `tests/unit/test_executor.py::test_enospc_on_any_record_write_never_leads_to_a_rename` |
| I4 disk plus log | recovery folds the family's logs and verifies every item on disk | `tests/faults/test_kill.py::test_crash_forward`, `tests/unit/test_recovery.py::test_op_log_truncated_at_every_byte_offset`, `tests/unit/test_recovery.py::test_real_sigkill_then_recover` |
| I5 one mechanism | forward, rollback, finish, undo all go through the generic planner and one executor | `tests/unit/test_recovery.py::test_crash_during_rollback_is_one_family`, `tests/unit/test_history.py::test_undo_redo_and_double_undo_refused`, `tests/property/test_recovery_props.py::test_stateful_machine` |
| I6 all-or-nothing by default | ERROR blocks the batch; failures roll back | `tests/unit/test_planner.py::test_build_plan_refuses_errors_unvalidated_and_unacked`, `tests/property/test_planner_props.py::test_p1_p2_valid_plans_execute_exactly_and_errors_never_plan`, `tests/faults/test_exhaustive_errno.py::test_errno_at_every_point_and_op` |
| I7 explainable end states | per-item report checked against the disk | `tests/faults/test_exhaustive_errno.py::test_errno_at_every_point_and_op`, `tests/property/test_executor_props.py::test_p6_adversary_files_always_survive_in_place` |
| I8 never touch a stranger | identity checked before every rename and after; unrecognised entries are left in place | `tests/property/test_executor_props.py::test_p6_adversary_files_always_survive_in_place`, `tests/unit/test_executor.py::test_wrong_file_after_rename_is_left_alone_and_reported`, `tests/unit/test_executor.py::test_real_adversary_takes_target_and_old_names_mid_run`, `tests/unit/test_recovery.py::test_stranger_at_an_old_name_blocks_undo_then_restore_safe`, `tests/unit/test_executor.py::test_altered_name_never_resolved_to_an_untouched_hard_link`, `tests/unit/test_history.py::test_stranger_sharing_a_key_with_a_batch_item_still_blocks_undo` |

## Validation before anything runs (§5.2)

| Risk | Tests |
|---|---|
| two items get the same name, also by case or Unicode form | `tests/unit/test_validate.py::test_two_batch_items_same_key_mark_each_other`, `tests/unit/test_validate.py::test_duplicate_on_insensitive_directory_by_key`, `tests/property/test_planner_props.py::test_p5_validator_agrees_with_brute_force_oracle` |
| target is an item that stays | `tests/unit/test_validate.py::test_target_equals_entry_that_stays` |
| invalid names (empty, `/`, NUL, too long, Windows rules) | `tests/unit/test_validate.py::test_empty_dot_dotdot`, `tests/unit/test_validate.py::test_slash_or_nul`, `tests/unit/test_validate.py::test_name_max_in_bytes`, `tests/unit/test_validate.py::test_windows_rules_directory`, `tests/unit/test_validate.py::test_full_path_over_4095` |
| protected places (and the folders that contain the app's own state) | `tests/unit/test_protected.py::test_table`, `tests/unit/test_protected.py::test_parent_of_app_state_is_never_overridable`, `tests/unit/test_validate.py::test_protected_source_and_result_paths`, `tests/unit/test_validate.py::test_allow_protected_turns_overridable_errors_into_acks_but_never_app_state` |
| permissions, read-only, immutable | `tests/unit/test_validate.py::test_directory_permissions`, `tests/unit/test_validate.py::test_read_only_mount_and_immutable_item` |
| validation reads nothing from disk | `tests/unit/test_validate.py::test_validate_reads_no_disk` |
| ambiguous old names on a folding directory | `tests/unit/test_validate.py::test_ambiguous_old_names_on_folding_key_directory` |
| an item path spelled differently from the disk (case-insensitive folder) | `tests/unit/test_scan.py::test_items_path_spelled_differently_from_disk_is_refused` |

## Order of renames: chains, cycles, same-key (§5.4)

| Risk | Tests |
|---|---|
| a rename lands on a name still in use | `tests/unit/test_planner.py::test_path_runs_from_free_end`, `tests/unit/test_planner.py::test_cycle_uses_one_temp_first_member_in_visible_order` |
| case-only rename on a folding filesystem | `tests/unit/test_planner.py::test_self_cycle_same_key`, `tests/unit/test_executor.py::test_case_only_on_folding_fs` |
| temp name clashes | `tests/unit/test_planner.py::test_temp_name_clash_gets_deterministic_suffix`, `tests/unit/test_executor.py::test_preflight_temp_name_in_use` |
| folders renamed before their contents | `tests/unit/test_planner.py::test_research_2_10_folders_with_contents_deepest_first`, `tests/unit/test_executor.py::test_nested_folders` |

## Stale list, verification, failures (§5.6, §5.7, §5.9)

| Risk | Tests |
|---|---|
| files changed between preview and run | `tests/unit/test_executor.py::test_preflight_refuses_stale_list_and_touches_nothing`, `tests/unit/test_executor.py::test_preflight_symlink_retargeted`, `tests/unit/test_executor.py::test_preflight_dir_count_when_count_tag_used` |
| filesystem stores a different name than asked | `tests/unit/test_executor.py::test_name_altering_filesystem_detected_byte_exactly` |
| error in the middle (every errno point, every op, both policies) | `tests/faults/test_exhaustive_errno.py::test_errno_at_every_point_and_op`, `tests/faults/test_exhaustive_errno.py::test_second_fault_during_unwinding_or_rollback`, `tests/property/test_executor_props.py::test_p3_random_errno_then_rollback_equals_original` |
| a half-done swap after a failure | `tests/unit/test_executor.py::test_errno_mid_cycle_unwinds_then_rolls_back`, `tests/unit/test_executor.py::test_stop_policy_keeps_whole_cycles_only` |
| a stranger appears at a target mid-run | `tests/unit/test_executor.py::test_eexist_from_a_stranger_mid_run_never_overwrites`, `tests/property/test_executor_props.py::test_p6_adversary_files_always_survive_in_place` |

## Journal and recovery (§5.10)

| Risk | Tests |
|---|---|
| crash at any point of any op (forward, unwinding, rollback, recovery runs), with and without a power cut | `tests/faults/test_kill.py::test_crash_forward`, `tests/faults/test_kill.py::test_crash_while_unwinding_or_rolling_back`, `tests/faults/test_kill.py::test_crash_during_recovery`, `tests/property/test_recovery_props.py::test_p3_kill_at_random_op_then_recover` |
| torn or damaged journal | `tests/unit/test_journal.py::test_torn_tail_is_ignored_but_mid_file_damage_is_not`, `tests/unit/test_recovery.py::test_op_log_truncated_at_every_byte_offset`, `tests/unit/test_recovery.py::test_corrupt_op_log_with_only_fast_items_is_recovered_by_identity`, `tests/unit/test_recovery.py::test_corrupt_op_log_with_weak_items_is_inconsistent_and_touches_nothing`, `tests/unit/test_recovery.py::test_corrupt_plan_section_is_unrecoverable_and_blocks_until_set_aside` |
| journal never got past its plan | `tests/unit/test_recovery.py::test_no_plan_end_is_abandoned_and_never_blocks` |
| look-alike files on WEAK filesystems | `tests/faults/test_kill.py::test_crash_forward` (weak batches), `tests/unit/test_recovery.py::test_weak_remount_renumbers_inodes_and_the_log_still_places_items`, `tests/unit/test_history.py::test_weak_double_undo_of_lookalike_swap_is_refused` |
| hard links (two names, one inode) | `tests/faults/test_kill.py::test_crash_forward` (hardlink_chain) |
| directory at its temp name with children | `tests/unit/test_recovery.py::test_directory_at_its_temp_name_with_children` |
| outside changes before recovery | `tests/unit/test_recovery.py::test_stranger_at_an_old_name_blocks_undo_then_restore_safe`, `tests/unit/test_recovery.py::test_restore_safe_never_does_half_a_swap`, `tests/unit/test_recovery.py::test_missing_item_is_reported_not_guessed` |
| wrong drive at the same place | `tests/unit/test_recovery.py::test_wrong_volume_is_detected`, `tests/unit/test_history.py::test_wrong_volume_refused` |
| device numbers change after remount | `tests/unit/test_recovery.py::test_remount_changes_device_numbers_and_recovery_still_works` |
| a new batch while one is unresolved | `tests/unit/test_recovery.py::test_unresolved_batch_blocks_new_batches_until_set_aside`, `tests/unit/test_history.py::test_undo_is_blocked_while_another_batch_is_unresolved`, `tests/e2e/test_cli.py::test_sigkill_blocks_new_batches_until_recovered` |
| the final state record cannot be written | `tests/unit/test_recovery.py::test_final_state_write_failure_is_classified_done_and_finish_marks_it` |
| a real SIGKILL on real folders | `tests/unit/test_recovery.py::test_real_sigkill_then_recover`, `tests/e2e/test_cli.py::test_sigkill_blocks_new_batches_until_recovered` |

## Signals, concurrency, the GUI channel (§5.11, §5.13, §3.3)

| Risk | Tests |
|---|---|
| Ctrl-C / SIGTERM mid-run | `tests/unit/test_executor.py::test_sigint_interrupts_without_rollback`, `tests/e2e/test_cli.py::test_signal_stops_at_a_safe_point_exit_4` |
| two runs at once | `tests/unit/test_executor.py::test_real_exec_lock`, `tests/unit/test_recovery.py::test_running_batch_is_not_offered` |
| a plan runs twice | `tests/unit/test_executor.py::test_batch_id_never_runs_twice`, `tests/e2e/test_cli.py::test_exec_never_runs_a_batch_twice` |
| a tampered or foreign plan file | `tests/e2e/test_cli.py::test_exec_refuses_a_tampered_or_foreign_plan` |
| the GUI dies or stops answering | `tests/e2e/test_cli.py::test_exec_control_channel_lost_means_rollback`, `tests/e2e/test_cli.py::test_exec_survives_its_reader_going_away`, `tests/unit/test_executor.py::test_decide_stop_and_control_channel_lost` |

## Scanning and paths (§5.12)

| Risk | Tests |
|---|---|
| following symlinks, loops, other mounts, automounts | `tests/unit/test_scan.py::test_recursion_never_follows_symlinks_and_guards_loops`, `tests/unit/test_userns.py::test_mount_points_are_flagged_and_never_entered`, `tests/unit/test_strace_scan.py::test_scan_opens_only_directories_and_never_automounts` |
| non-UTF-8 names | `tests/unit/test_scan.py::test_non_utf8_names_round_trip`, `tests/unit/test_journal.py::test_names_utf8_or_base64`, `tests/e2e/test_cli.py::test_export_sh_undo_equals_engine_undo` |

## Undo (§5.15)

| Risk | Tests |
|---|---|
| undo restores exactly; outside changes refuse or restore only matching items | `tests/property/test_recovery_props.py::test_p4_undo_restores_or_refuses`, `tests/unit/test_history.py::test_changed_item_refuses_whole_undo_then_only_matching` |
| half a swap undone | `tests/unit/test_history.py::test_only_matching_never_undoes_half_a_swap` |
| double undo | `tests/unit/test_history.py::test_undo_redo_and_double_undo_refused`, `tests/unit/test_history.py::test_weak_double_undo_of_lookalike_swap_is_refused` |
| undo in a fresh process, after a remount, nested folders | `tests/unit/test_history.py::test_undo_from_a_fresh_process_on_real_folders`, `tests/unit/test_history.py::test_undo_after_remount`, `tests/unit/test_history.py::test_undo_nested_folders` |
| a name whose other Unicode spelling coexisted | `tests/unit/test_history.py::test_undo_back_to_a_name_whose_other_spelling_coexisted` |
| crash during undo | `tests/unit/test_history.py::test_crash_during_undo_is_recovered` |
| a plain undo after recovery picks the wrong batch | `tests/e2e/test_cli.py::test_plain_undo_after_recovery_undoes_the_users_last_batch` |
| retention deletes something it should not | `tests/unit/test_history.py::test_prune_keeps_recent_and_unresolved` |
| hand-run script moves into a folder or carries on after a skip | `tests/e2e/test_cli.py::test_export_sh_never_moves_into_an_existing_folder`, `tests/e2e/test_cli.py::test_export_sh_of_a_swap_uses_the_temp_name` |

## Tier D: real filesystems (run by the user)

`tests/fsmatrix/run.sh e2e` mounts ext4, ext4 casefold, xfs, f2fs, btrfs, vfat (two drives at
one place), exfat and ntfs3 images and runs `tests/fsmatrix/e2e_suite.py` on each: rename /
undo / redo, swaps through a temp name, case-only renames, Windows name rules, SIGKILL then
recovery both ways, SIGTERM, a read-only folder, the hand-run undo script, recovery and undo
after a real remount, undo refused on a different drive at the same place and working when
the right one is back, and an immutable file (`chattr +i`) on ext4. Results:
`tests/fsmatrix/results/<run>/summary.md`; `docs/fs-support.md` is generated from them.

## M6 review fixes

| Risk | Tests |
|---|---|
| "retry" after a failed name check marks a batch complete; "retry" after the rename took effect repeats it | `tests/unit/test_executor.py::test_retry_after_a_failed_name_check_is_refused_never_marked_complete`, `tests/unit/test_executor.py::test_retry_after_the_rename_took_effect_is_not_offered`, `tests/unit/test_executor.py::test_retry_before_the_rename_is_still_offered` |
| an interrupted recovery attempt keeps blocking after a later attempt succeeds | `tests/unit/test_recovery.py::test_interrupted_recovery_attempt_is_superseded_when_a_later_one_succeeds` |
| "rolled_back" or another final state recorded before the renames are durable | `tests/unit/test_executor.py::test_rolled_back_is_only_written_once_the_rollback_is_durable`, `tests/unit/test_executor.py::test_no_final_state_when_a_folder_cannot_be_synced` |
| "rolled_back" reported although a stranger was moved and an item lost | `tests/unit/test_executor.py::test_wrong_file_after_rename_is_left_alone_and_reported` |
| recovery's mark fused with a torn last line and lost | `tests/unit/test_recovery.py::test_marking_after_a_torn_last_line_is_not_lost` |
| a journal without a readable header silently dropped | `tests/unit/test_recovery.py::test_unreadable_journal_is_reported` |
| a plan naming an unresolved batch as its parent slipping past the block | `tests/unit/test_recovery.py::test_a_parent_batch_id_does_not_bypass_the_block` |
| a pending plan file with a name that is not one path component | `tests/unit/test_pending.py::test_a_step_name_that_is_not_one_component_is_refused` |
| the journal file deleted, moved or replaced while a batch runs | `tests/unit/test_executor.py::test_deleted_journal_refuses_every_later_forward_rename`, `tests/unit/test_executor.py::test_deleted_journal_with_rollback_puts_everything_back`, `tests/unit/test_history.py::test_deleted_journal_of_a_finished_batch_refuses_undo_plainly_and_blocks_nothing`, `tests/unit/test_history.py::test_rollback_whose_parent_journal_vanished_blocks_nothing` |
| state disk full: half a journal left behind, the disk stays full | `tests/unit/test_executor.py::test_journal_that_could_not_be_created_is_not_left_behind`, `tests/unit/test_executor.py::test_existing_journal_is_never_discarded`, `tests/unit/test_executor.py::test_failed_rollback_journal_is_discarded_and_the_parent_records_why`, `tests/unit/test_userns_state.py` (tiny tmpfs: too small, filled mid-batch, full when a rollback is needed) |
| a file being written during the batch | `tests/unit/test_executor.py::test_real_file_written_after_preview_is_stale_and_nothing_moves`, `tests/unit/test_executor.py::test_real_writer_starting_mid_batch_is_never_moved_and_loses_nothing` |
| bind mounts and mounts below renamed folders | `tests/unit/test_userns.py::test_same_folder_named_through_a_bind_mount_is_one_folder_and_no_mount_point`, `tests/unit/test_userns.py::test_cli_rename_through_a_bind_mount_alias_and_undo`, `tests/unit/test_userns.py::test_cli_folder_with_a_mount_inside_needs_ack_and_the_mount_moves_with_it`, `tests/unit/test_userns.py::test_cli_mount_point_item_is_refused_and_nothing_moves` |
| unusual names (NFC/NFD, bidi, non-UTF-8, 255 bytes, Windows names...) | `tests/corpus/test_corpus.py::test_every_transform_over_the_corpus`, `tests/corpus/test_corpus.py::test_execute_and_undo_cycle_over_the_corpus` |
| hard links on real filesystems | `tests/fsmatrix/e2e_suite.py::test_swapping_two_links_to_one_file_goes_through_a_temp_name`, `tests/fsmatrix/e2e_suite.py::test_chain_over_two_links_to_one_file`, `tests/fsmatrix/e2e_suite.py::test_link_outside_the_batch_is_never_touched` |
