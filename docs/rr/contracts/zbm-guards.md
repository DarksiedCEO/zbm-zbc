# Contract: `zbm_guards` (shared building blocks, ADR 0056)

Sides: `zbm_guards` (provider) and any lane that adopts a block (caller). Checked by
`services/detection-py/tests/test_guards_contract.py`, which reads the `api` and `pinned-by` lines below.

## Public API (the only names a caller may import)

api: zbm_guards.strict_bool: ENV_WIRE REFUSED_PLACEHOLDER StrictBool StrictBoolError WireBool WireSpecError strict_bool wire_bool
api: zbm_guards.env: EnvValueError SWITCH_WIRE env_number env_switch
api: zbm_guards.boundary: BoundaryMisuse DEPENDENCY_RULES ErrorRule UNHANDLED_DETAIL detection_py_rules install_error_boundary verify_error_boundary
api: zbm_guards.deadline: ACCEPT_ENCODING BoundedResponse DECODE_STEP DEFAULT_MAX_BYTES Deadline DeadlineExceeded HOST_GATES HostGates InternalResolver MAX_DEADLINE_S MAX_MAX_BYTES MAX_WIRE_BYTES ResponseDecodeError ResponseRefused ResponseTooLarge StaticResolver abounded_request bounded_request
api: zbm_guards.parity: CHANNELS ISOLATIONS MAIN_BASE MAIN_SERVICE_TREE ParityCapture ParityFixtureError ParityMismatch ParityRecorder Scenario assert_switch_off_parity compare encode landlock_abi load_baseline record_baseline run_scenario scenario_name scenario_source_sha256 verify_baseline

## Promises (provider) and refusals, each pinned by a test

| Block | Provider promises | Provider refuses | Caller must |
|---|---|---|---|
| strict_bool | returns `True`/`False` unchanged; an exact listed wire form maps to its bool; `StrictBool`/`WireBool` hold in every FastAPI parameter style, incl. `= Query(False)` | every other value, with `StrictBoolError` naming the field, never the value; a 422 never echoes it (`REFUSED_PLACEHOLDER`) | list wire forms explicitly; use these types, not pydantic's `StrictBool`, for query/header flags (`devtools/guards_lint.py`) |
| env | absent switch is off; absent number is the default; never `-0.0` | a switch not exactly `"1"`/`"0"`; a number that is not a finite plain decimal whose exact value is in range | read every switch and env number through these functions, at startup |
| boundary | listed errors answer their 4xx/503 (fixed, or the exception's checked own status/detail) from routes, middleware, ExceptionGroups and mounted sub-apps; others a generic 500, no traceback; the app refuses to serve if the boundary is taken over before the first request | rules with 500/502, debug apps, an app that served, a second install, overriding or shadowing (subclass) a rule's handler | install before serving; call `verify_error_boundary` at startup; errors in background tasks and after a stream's first chunk are not covered |
| deadline | the whole call (DNS, connect, TLS, head, every decoded step of the body) ends by the deadline; decoded size never passes `max_bytes` by more than one step and raw (compressed) size never passes `max_wire_bytes`; a caller that gives up frees its DNS name slot at once (abandoned lookups count toward the name's own cap `max_abandoned_per_name` and the global `max_abandoned`, so one stalled name cannot starve the others); names are normalised (case, one trailing dot, IDNA) | `timeout=` arguments, bad `max_bytes`, non-finite or out-of-range deadlines, stacked or unknown content codings, corrupt bodies, unconfigured hosts (StaticResolver/InternalResolver), private or translated hosts (default resolver), a clock stepping back | pass one `Deadline` across retries; hold no lock across the call |
| parity | byte equality across six channels (with request and response headers) for every off form; `verify` re-records from main; every baseline states its isolation (mode, layers, Landlock ABI and rights, seccomp) and the check and `verify` report it; the recording child gets Landlock with every right its ABI offers (fs, TCP net, signal/abstract-socket scope) plus a seccomp socket filter; the parent reads the child's result through one O_NOFOLLOW fd and writes the fixture itself | a baseline not v2 or with no valid isolation record, not from main, for another scenario or an older scenario source, tampered, or empty; JSON folding; a non-deterministic scenario; no kernel isolation (Landlock) unless `isolation="audit"` is named; Landlock ABI < 6 unless `allow_old_landlock=True`; an audit-mode baseline (in the check and `verify`) unless `allow_audit=True`; a child output that is a symlink, FIFO, device, second link or oversize; a relay over any socket; a signal to the parent; a temp dir inside the branch tree; a recording that read outside main's copy (by any route: open, ctypes, listing), wrote outside its temp dir, used ctypes, started a process, imported from outside the copies or changed the copies | record with `record`; run `verify` where main's objects exist; fix clocks and ids in the scenario |

pinned-by: test_guards_strict_bool.py::test_every_non_bool_is_refused_with_a_typed_error
pinned-by: test_guards_strict_bool.py::test_error_text_never_echoes_the_refused_value
pinned-by: test_guards_env.py::test_anything_but_exactly_1_or_0_is_refused_naming_the_switch
pinned-by: test_guards_env.py::test_nan_inf_exponents_spaces_and_garbage_are_refused
pinned-by: test_guards_boundary.py::test_known_errors_are_503_with_a_fixed_detail
pinned-by: test_guards_boundary.py::test_unknown_error_is_a_generic_500_without_traceback
pinned-by: test_guards_boundary.py::test_rule_status_must_be_4xx_or_503
pinned-by: test_guards_boundary.py::test_install_refuses_debug_mode_which_would_return_tracebacks
pinned-by: test_guards_deadline.py::test_overall_deadline_holds_against_a_hostile_server
pinned-by: test_guards_deadline.py::test_the_socket_backend_is_the_store_connectors
pinned-by: test_guards_deadline.py::test_lock_is_not_held_across_the_wait
pinned-by: test_guards_parity.py::test_one_changed_byte_in_any_channel_fails
pinned-by: test_guards_parity.py::test_a_bad_or_foreign_baseline_is_refused
pinned-by: test_guards_parity.py::test_a_non_deterministic_scenario_is_refused_not_blamed_on_main
pinned-by: test_guards_parity.py::test_record_refuses_a_run_that_imported_branch_code
pinned-by: test_guards_parity.py::test_worked_example_switch_off_is_byte_identical_to_main
pinned-by: test_guards_r2_deadline.py::test_stacked_or_unknown_content_codings_are_refused_before_decoding
pinned-by: test_guards_r2_deadline.py::test_deadline_is_checked_per_decoded_step
pinned-by: test_guards_r2_deadline.py::test_stalled_lookups_for_one_name_do_not_starve_other_names
pinned-by: test_guards_r2_boundary.py::test_known_errors_from_http_middleware_are_mapped
pinned-by: test_guards_r2_boundary.py::test_a_later_catch_all_refuses_to_serve_without_leaking
pinned-by: test_guards_r2_boundary.py::test_store_error_answers_its_own_status_and_closed_detail
pinned-by: test_guards_r2_strict_bool_env.py::test_wirebool_query_forms_refuse_non_wire_values
pinned-by: test_guards_r2_parity.py::test_verify_refuses_a_forged_fixture
pinned-by: test_guards_r2_parity.py::test_record_refuses_an_absolute_path_to_the_branch
pinned-by: test_guards_r3_parity.py::test_p42_every_route_is_refused_and_leaves_no_trace
pinned-by: test_guards_r3_parity.py::test_no_kernel_layer_refuses_by_default
pinned-by: test_guards_r3_deadline.py::test_p71_victim_succeeds_after_16_stalled_names_were_abandoned
pinned-by: test_guards_r4_parity.py::test_p201_a_symlinked_output_refuses_the_recording
pinned-by: test_guards_r4_parity.py::test_p202_no_relay_outside_the_sandbox_reaches_the_recording
pinned-by: test_guards_r4_parity.py::test_the_child_cannot_signal_its_parent_or_read_its_environ
pinned-by: test_guards_r4_parity.py::test_every_baseline_states_its_isolation
pinned-by: test_guards_r4_parity.py::test_verify_refuses_audit_mode_unless_allowed_and_reports_the_mode
pinned-by: test_guards_r4_parity.py::test_a_failed_kernel_layer_apply_refuses_the_recording
pinned-by: test_guards_r4_deadline.py::test_p210_eighty_stalls_on_one_name_do_not_starve_other_names
pinned-by: test_guards_r4_deadline.py::test_r2_endless_empty_deflate_blocks_stop_at_the_wire_cap
pinned-by: test_guards_r4_runner_probe.py::test_rt_each_kernel_layer_alone_denies_its_routes
