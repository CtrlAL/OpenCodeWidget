# Verification against OpenCode 2.4.2/2.4.3 (2026-11-30)

## Completed evidence

- `widget.py --probe` discovers the running authenticated service. Before the
  service restart it reported 2.4.2; after the restart it reported 2.4.3.
- Python suite with headless Qt: 65 tests, all passing.
- Plugin suite: `npm test --prefix plugin`: 23 tests, all passing.
- `python -m py_compile widget.py` and `git diff --check`: clean.
- GPT review was unavailable due exhausted account quota; the user explicitly
  approved substituting Big Pickle. Final Big Pickle review: PASS, no blocking
  issues after the JSONC and threading fixes.
- Plugin dependency installed as `@opencode/plugin` 2.4.2; its exports
  (`@opencode/plugin/tui`, `@opencode/plugin/rpc`) and the v2.4.2 docs confirm
  the API shape used by the plugin halves.
- Installed runtime at `%USERPROFILE%\.config\opencode\widget` has its own venv
  with PySide6 6.12.0; `--probe` and privacy-safe `--dump-state` work from it.
- The local plugin path was added to OpenCode's `plugins` array and a
  timestamped config backup was kept.
- Strict review found that server-location validation was wrong for shared
  services. Fixed: validation now uses the requested session's own location;
  the emitted `select` event carries the target TUI's registered directory and
  the TUI filters on that. A regression test covers service location not equal
  to TUI directory.
- Python RPC error parsing now accepts OpenCode's tagged top-level
  `RpcError`/`RpcInternalError` shape as well as nested errors, and
  `select_session` requires explicit `acknowledged: true`.
- A repeat-install defect left a stale top-level plugin and created a nested
  `plugin\plugin`. Fixed by removing each runtime directory before copying it;
  a TDD test asserts no nesting and no stale files. After reinstall, the
  installed `rpc.ts` contains `sessionDirectory`, not `locationDirectory`, and
  no nested plugin directory exists.
- Automatic plugin registration now skips `.jsonc` configs instead of stripping
  comments or failing to parse them; the user gets a manual-registration
  message and the config bytes are unchanged. Plain JSON merging remains
  idempotent with backups.
- Navigation now captures an immutable UI-thread snapshot, uses UUID4 request
  IDs, and performs process/window enumeration in the worker thread. The Qt
  thread only activates the resolved HWND and shows the transient message.

## Live exact-navigation evidence

With explicit user permission, the service was restarted once and a second TUI
was opened in the same project (the active TUI was left running). Only routing
metadata was read; no prompts, responses, tool payloads, full paths, secrets, or
environment values were captured.

1. `listTuis` returned two registrations. Routing and process identifiers were
   intentionally omitted from this record.
2. A completed child session with a matching session directory was selected
   from `/api/session`.
3. `selectSession` returned `acknowledged: true`; bounded route verification
   succeeded without recording session or process identifiers.
4. `selectSession` was called again to restore the original session. It
   returned `acknowledged: true` and bounded route verification succeeded.

This confirms exact child-session navigation in an already running TUI, with
acknowledgement and unchanged process identity.

After the threading/installer fixes, the runtime was reinstalled and the same
check was repeated from the installed venv: the selected child was acknowledged,
the route was exact, and the original session was restored. Only routing
metadata was recorded.

## Automated/headless verification for Task 8 (2026-11-30)

No new live manual run was performed for this task. The live exact-navigation
evidence above is retained as historical evidence; everything below is static
or headless automation run in this worktree.

- Python suite with headless Qt (PowerShell):
  `$env:QT_QPA_PLATFORM = "offscreen"; python -m unittest discover -s tests -p "test_*.py" -v`
  — 138 tests, all passing. The new tests distinguish an explicit empty TUI
  scope from an omitted `tuis` argument and check per-server root scoping.
- Plugin suite: `npm test --prefix plugin` — 23 tests, all passing.
- `python -m py_compile widget.py` — exit 0, no output.
- `git diff --check` — exit 0, no output.

Static/automated evidence for the new behavior:

- TUI-scoped open chats (Task 8 behavior; periodic polling now lives in a
  separate `TuiPollWorker`): TUI current session IDs are passed as `root_ids`;
  `bootstrap()` loads the union of `active_ids` and
  those `root_ids`; `visible_rows(tui_roots)` then limits top-level cards to
  live registrations. `visible_rows(None)` keeps legacy retention for older
  callers, while an explicitly empty iterable yields no cards. Roots with a
  known `server_url` are matched by `(server_url, session_id)` so identical
  session IDs on two servers cannot cross over; legacy registrations with an
  empty `server_url` still match by session ID. A `tuis_error` leaves
  `tui_roots` intact. Covered by
  `test_visible_rows_use_tui_current_sessions_as_roots`,
  `test_visible_rows_with_tui_without_current_session_hides_active_sessions`,
  `test_visible_rows_keeps_ancestors_for_tui_on_child_session`,
  `test_bootstrap_fetches_tui_roots_even_when_idle` (idle TUI sessions remain
  visible), `test_visible_rows_distinguishes_explicit_empty_tuis_from_omitted`,
  `test_visible_rows_scopes_tui_root_to_its_server`,
  `test_tuis_error_keeps_known_roots_and_reports_reconnecting`, and
  `test_event_worker_bootstraps_once_and_only_reads_sse`.
- Drop-down and navigation: `SessionStore.active_descendants` plus
  `AuroraWindow.dropdown_rows` keep non-idle descendants and descendants open
  in a TUI. Covered by `test_card_expands_only_active_descendants` and
  `test_current_tui_child_is_not_duplicated_in_parent_dropdown`. Clicks use the
  clicked card's own registration (`test_card_body_click_passes_own_tui_id_and_pid`,
  `test_child_row_click_targets_child_session`); failures stay neutral
  (`test_worker_rejects_empty_tui_id_without_false_success`,
  `test_apply_navigation_reports_fallback_without_exact_switch`).
- Question lifecycle: only `form.created` with `kind == "question"` adds a
  pending question and one signal; reply/cancel clear it without retaining an
  answer. Covered by `test_form_created_emits_question_signal_once`,
  `test_form_replied_clears_question_without_keeping_answer`,
  `test_form_cancelled_clears_question`,
  `test_reduce_event_keeps_only_question_form_metadata`,
  `test_question_status_has_priority_over_busy`, and the offscreen Qt test
  `test_question_status_shows_question_mark_glyph`.
- Sounds: `SOUND_FOR_SIGNAL` maps only `question` and `completed`.
  `_drain_events` requires both a non-empty server-matched `tui_roots` list and
  the event session to be present in `visible_rows(tui_roots)` for that same
  server before playing. Covered by
  `test_question_event_plays_once_for_visible_session`,
  `test_busy_to_idle_plays_completed_for_visible_session`,
  `test_event_without_tui_registration_does_not_play`,
  `test_event_for_registration_of_other_server_does_not_play`,
  `test_event_for_session_outside_open_chats_does_not_play`, and the explicitly
  silent `test_permission_signal_does_not_play`.
- Mute and debounce: the sound player checks mute, a per-`(session, kind)`
  cooldown, WAV existence, and a safe `winsound` fallback. Earlier
  focus-suppression assertions are historical and are not the current
  contract; focus must not suppress either notification.
- Privacy: event reduction drops form answers and payloads, TUI parsing keeps
  only routing metadata, and `safe_snapshot()` adds only boolean `question` and
  count `tui_count`. Covered by
  `test_reduce_event_discards_tool_arguments_and_permission_metadata`,
  `test_reduce_event_keeps_only_question_form_metadata`,
  `test_parse_tui_registrations_keeps_only_routing_metadata`,
  `test_safe_snapshot_reports_question_and_tui_count_without_routing_details`,
  `test_safe_snapshot_counts_tuis_only_for_their_server`, and
  `test_dump_state_uses_fresh_tuis_and_suppresses_rpc_errors`.
- Documentation tests locate the Russian section by distinctive
  open/questions/sounds tokens, assert the `?`/pending-question wording, both
  sound names with their purposes, mute/debounce policy and focus independence,
  subagents, the one-time TUI restart, and the exact neutral navigation
  phrases. They inspect the combined sound bullet and reject `permission` or
  `разреш` there, reject `needs permission` and natural permission-sound
  phrases within 200 characters in the section, and still allow permission as
  a visual status. The snapshot paragraph must contain backticked `question`
  with pending meaning and separate `tui_count`. The privacy line is asserted
  as non-exhaustive routing/status metadata with prompts, tool payloads, and
  permission resources dropped.
- Installer: `Copy-Runtime` copies `assets` with `Copy-Item -Recurse -Force`.
  Static recursion is covered by
  `test_bundles_sounds_and_copies_assets_recursively`; the strengthened
  `test_copy_runtime_replaces_directories_without_nesting_or_stale_files`
  creates `assets/sounds/question.wav` and `assets/sounds/completed.wav` in a
  temporary source, runs the real `Copy-Runtime` via PowerShell, and checks
  both byte payloads under `install/assets/sounds`. `Install-Widget.ps1` was
  not modified in this task.

## Automated/headless verification for routing-state fixes (2026-11-30)

The automated evidence below was collected before the final live sign-off.
The privacy-safe final live results are recorded after this section.

- Python suite with headless Qt: 163 tests, all passing
  (`$env:QT_QPA_PLATFORM="offscreen"; python -m unittest discover -s tests -p "test_*.py" -v`).
  The earlier six targeted RED/GREEN groups covered periodic polling, per-server
  sticky status, server-scoped dropdown/card promotion, question timing/detail,
  status priority, and neutral navigation failure. The next follow-up added
  RED/GREEN checks for the authoritative status order, stale endpoint cleanup,
  per-server `connection` sticky state, and the polling-interval range guard.
  This task adds one RED/GREEN generation-race group; the final documentation
  group only updates wording and counts.
- Plugin suite: `npm test --prefix plugin` — 23 tests, all passing.
- `python -m py_compile widget.py` and `git diff --check` — clean.
- Periodic routing: `TuiPollWorker` owns `listTuis()` with its own
  `OpenCodeClient`, `TUI_POLL_INTERVAL = 5.0`, and `stop_event.wait(interval)`;
  `EventWorker` only calls `bootstrap()` once and reads SSE. `_start_worker`
  starts one of each per endpoint with an endpoint-owned `threading.Event` and
  a shared opaque generation ID, and `close()` stops the global discovery
  event plus every endpoint event.
  The routing signature includes TUI instance ID, PID, current
  session ID, directory, and server URL; bootstrap is emitted on first success,
  on change, and after error recovery. Covered by `TuiPollWorkerTests`,
  `test_event_worker_bootstraps_once_and_only_reads_sse`, and
  `test_start_worker_starts_one_event_and_one_poll_worker_per_endpoint`.
- Disappearing endpoints are retired in the UI thread: `active_service_urls`
  is replaced with the live URL set, stale endpoint events are set, and the
  stale worker/poll-worker/client/stop-event/sticky entries and server-specific
  `tui_roots` are removed while legacy empty-URL registrations are retained.
  Late `tuis`, `tuis_error`, `bootstrap`, `event`, and `connection` payloads
  from inactive servers are ignored; `navigation` payloads are still handled
  neutrally. A rediscovered endpoint gets fresh workers and a fresh stop event.
  Covered by `test_stale_service_retires_workers_clients_sticky_and_roots`,
  `test_late_events_from_retired_server_are_ignored`,
  `test_navigation_from_retired_server_still_reports_neutral_result`,
  `test_reappearing_service_recreates_workers_with_fresh_stop_event`, and
  `test_close_stops_global_and_all_per_endpoint_events`.
- Worker protocol: `EventWorker` and `TuiPollWorker` emit `(kind, server_url,
  payload, generation)` for `tuis`, `tuis_error`, `bootstrap`, `event`, and
  `connection`; both workers on one endpoint share the same generation ID.
  Services, navigation, and UI-local injections keep the three-field form.
  `_drain_events` accepts both forms: a four-field routing/network event is
  handled only when the URL is active and its generation equals
  `worker_generations[server_url]`; a generation-less injection is accepted
  only while the URL is active, so production stale suppression relies on the
  generation ID. Retirement removes it, and re-adding the same URL creates a
  distinct generation ID, so a late event from an old worker is ignored even
  after the URL becomes active again. `navigation`
  stays three-field and is handled independently of worker generation. Covered
  by `TuiPollWorkerTests`, `test_event_worker_bootstraps_once_and_only_reads_sse`,
  `test_start_worker_starts_one_event_and_one_poll_worker_per_endpoint`,
  `test_old_generation_events_are_rejected_after_same_url_reappears`,
  `test_generationless_injection_is_accepted_while_url_is_active`, and
  `test_navigation_queue_stays_three_fields_with_generation_tracking`.
- Sticky connection status is kept per server: a failure on one server no
  longer clears another server's success, an empty TUI list reports
  `Plugin not loaded in any TUI` only for that server, `connection` events set
  that server's `Переподключение…` state through the aggregate refresh, and a
  successful `tuis` poll replaces only that server's sticky state: it clears to
  `""` when registrations exist and reports `Plugin not loaded in any TUI` when
  the list is empty. Covered by
  `test_tuis_error_is_sticky_only_until_that_server_recovers`,
  `test_connection_event_is_sticky_per_server_and_cleared_by_tui_poll`, and the
  existing sticky/bootstrap tests.
- Dropdown and card promotion match current TUI sessions by
  `(server_url, session_id)`, with legacy empty-URL registrations kept as
  compatibility fallbacks. Covered by
  `test_dropdown_current_tui_child_is_scoped_to_its_server` and
  `test_sync_rows_promotes_current_child_only_on_its_server`.
- Question state records the oldest pending `question_started`, keeps it until
  the last form is closed, ignores idle transitions, and shows
  `ожидает ответа` plus a timer on parent and child rows without exposing
  timing in `safe_snapshot()`. Covered by
  `test_question_started_keeps_oldest_wait_until_last_form_is_closed`,
  `test_idle_event_does_not_clear_a_pending_question`,
  `test_safe_snapshot_does_not_expose_question_timing`,
  `test_question_parent_card_shows_wait_text_and_question_timer`, and
  `test_question_child_keeps_title_icon_and_timer`.
- Status priority is `question`, `permission`, `retry`, `busy`, `error`,
  `idle`. `error` + `active`/`tools` stays `busy`, while pure `error` remains
  `error`; a tool failure does not clear `active`. Covered by
  `test_status_priority_is_question_permission_retry_busy_error_idle` and
  `test_tool_events_track_name_without_arguments_and_clear_by_call_id`.
- The polling guard asserts `0 < TUI_POLL_INTERVAL < 10.0`, keeping `5.0`
  strictly below the plugin registry TTL. Covered by
  `test_poll_interval_constant_is_under_registry_ttl`.
- Navigation activation exceptions and `False` returns show only
  `Точный переход недоступен`; the exception text never reaches the UI and
  `_drain_events` keeps processing. Covered by
  `test_apply_navigation_activation_exception_is_neutral`,
  `test_apply_navigation_false_activation_reports_failure`, and
  `test_drain_events_survives_activation_exception`.
- No installer, WAV, or plugin contract changes were needed.

## Final live sign-off (2026-11-30)

The final check used the worktree widget with the installed private virtual
environment against OpenCode 2.4.3. The service exposed two live registered
TUIs. No session IDs, TUI IDs, PIDs, paths, prompts, answers, tool payloads,
credentials, or environment values were recorded.

- After the first routing poll completed, a real `form.created` question showed
  the yellow `?`, the `ожидает ответа` label, and a running timer on the current
  chat. `question.wav` played while the OpenCode window retained focus.
- One registered TUI was switched to an existing child session through
  `selectSession`. The RPC acknowledged the request; bounded route verification
  confirmed the exact child session and an unchanged terminal PID.
- The same TUI was then restored to its original session. The restore RPC was
  acknowledged, bounded verification confirmed the exact original route, and
  the terminal PID remained unchanged.

This completes the live question, sound, and exact-navigation checks required by
the approved design while retaining only boolean verification outcomes.

## Automated verification for Task 7 (2026-12-03)

This subsection records only fresh automated aggregate results. It is separate
from the historical live evidence above; no new live acceptance was performed.

- Python headless suite: **242 tests, 242 passed, 0 failed**.
- Plugin suite: **30 tests, 30 passed, 0 failed**.
- `compileall`: **pass**.
- `git diff --check`: **pass**.
- Documentation contracts: **pass** — open TUI tabs and the tabs-disabled
  fallback, idle/closed-busy lifecycle without history, active/waiting
  dropdown filtering, focus-independent muted/debounced notifications with
  visual-before-sound ordering, subprocess-free click navigation, and
  double-click/ordinary-drag wording are covered.
- Privacy wording preserved: **pass** — no prompts, responses, tool payloads,
  secrets, environment values, or full paths were added to this record.

Reviewed runtime deployment: **pass** — installed `widget.py` hash matched
the reviewed worktree, required assets were present, installed compilation
passed, and the widget was restarted without restarting OpenCode services.
- Live aggregate probe: **pass** — one service and one live TUI registration
  reported one current route and one open-tab entry. No identifiers were
  recorded.
- Manual acceptance of tab lifecycle, notification ordering, click latency/
  process behavior, and drag behavior remains **pending**; these require
  observing the live widget/TUI interaction and are not inferred from the
  aggregate probe.

## Automated and deployment verification for Pin (2026-12-03)

- Fresh Python headless suite: **270 tests, 270 passed, 0 failed**.
- Targeted Pin tests: **11 passed**; drag/manual-position tests: **26 passed**;
  documentation contract tests: **9 passed**.
- Plugin suite: **30 tests, 30 passed, 0 failed**.
- `compileall`: **pass**; `git diff --check`: **pass**.
- Deployment with service restart skipped: **pass** — source/installed widget
  SHA matched, the Pin asset was present, installed compilation passed, and the
  installed runtime was running.
- Privacy-safe aggregate probe: **1 service, 3 registered TUIs**. Raw output
  was suppressed; no identifiers, PIDs, paths, coordinates, prompts,
  responses, or screen contents were recorded.
- Manual one-monitor Pin acceptance: **pending**; no live manual pass claimed.
- Manual two-monitor, negative-coordinate, and work-area-change acceptance:
  **pending**; no live manual pass claimed.
