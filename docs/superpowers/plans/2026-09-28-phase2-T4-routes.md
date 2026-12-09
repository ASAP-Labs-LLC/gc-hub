# Phase 2 / 2A1 T4: route migration and UI to `sample_id` (implementation plan)

> Parent plan: `2026-09-28-phase2-2A1-store-pipeline.md` (T4). Spec: "Route
> migration (2A1)", "Status machine", "Exports", "Processing per instrument".
> Branch `a1/routes` from `feat/phase2`. TDD: red first, per task.

**Goal.** Every route that named a sample by file path names it by
`sample_id` and reads the store. Reports, the dashboard numbers and Export to
LIMS read the **stored revision** and never recompute. The file list is a
store query that never reads a CDF. The scan/rebuild/refresh routes and
their UI controls are gone.

**Not in T4 (T5):** refusing to start without `GC_DATA_DIR`, one startup
function owning the Worker/exporter/backups, deleting the Looker/watcher and
the legacy tests of it, `_NON_ACTIVITY_PATHS` tidy-up (2B1 edits it; the stale
`/api/scan/status` entry is harmless), packaging, docs.

## How the routes reach the store

- `_hub()` → `(data_dir, db_path)`. `HubUnavailable` (→ **503** JSON) when
  `GC_DATA_DIR` is unset or `gc.db` does not exist yet. The app does **not**
  migrate or bootstrap in T4; `instruments.startup` does (T5 wires it; the
  boot tests call it before booting the app).
- `_sample_or_404(sid)` → the `samples` row; `SampleNotFound` → **404** JSON;
  a non-integer id → **400**.
- A revision's files: the trace and curve read the revision's own
  `sample_results.cdf_path` (a1/replace) and the blank file recorded on the
  revision (`pipeline.revision_blank_path`, a1/blankprov), never the
  sample's or blank sample's *current* file.
- A JSON 404 handler for `/api/*` (so a removed route answers
  `{"error": "Not found"}` with 404, not HTML).
- `_gc1()` → the `gc1` instruments row (503 if missing); `_ctx(conf)` =
  `instruments.context(gc1, conf)`, the conf every calibration consumer
  gets (GC_CAL_CDF is never honoured).
- The export/QBench gate is `store.samples.is_gated` (`GATE_SQL`), checked
  on the server by sample id.

## Route-fate table

`tests/test_route_fates.py` parses this table and asserts that the set of
`(path, methods)` the app registers (AST: `@app.route`/`add_url_rule` in
app.py plus the routes of every Blueprint app.py registers) equals every row
whose fate is not `removed`, and that no `removed` path is registered. Paths
are exactly as written in the decorator (module constants resolved).

**Auth** (sign-in, v3.1.0; `web_auth.route_class`, pinned by the same test):
`session` needs a signed-in session (a page redirects to `/login?next=`, an
API answers 401 `{login_required: true}`); `open` needs none (health, the
sign-in routes, the agents' bearer-token paths, which are listed exactly:
`/api/agents` is `session`); `local` needs none only from the hub machine
itself (`netctx.is_local()`: the hub tray), otherwise `/api/admin/hub/*` is
403 and the others need a session; `setup` is open until an admin password
is set and only when not through Cloudflare, else it needs a session. Admin
routes also need the admin password in the body, as before. `—` = removed.

<!-- route-fates:begin -->
| Route | Methods | Fate | Auth | Request → response |
|---|---|---|---|---|
| `/api/files` | GET | migrated | session | query `instrument, status (comma list), q, date_from, date_to, method, backfill (0/1), notsent (1: final and not uploaded to QBench; v5.0.0), limit (default 500, max 5000), offset` → `{samples:[{sample_id, instrument, lab_id, display_name, injection_dt, status, error, flags, best_fit:{label,score}\|null, backfill, released, time_corrected, method_name, current_revision, review_note, qbench_uploaded_at, received_at}], total, limit, offset, instruments:[id], cache_pending}`; never reads a CDF |
| `/api/files/ids` | GET | new | session | v5.0.0 (read-only): the `/api/files` filters (and `notsent=1`) → `{ids, total, capped}`: the matching sample ids in list order, at most 20,000; the Samples page's "Select all N matching this filter" |
| `/api/files/refresh` | POST | removed | — | 404 |
| `/api/metadata/<path:filepath>` | GET | removed | — | 404; see `/api/samples/<int:sample_id>/metadata` |
| `/api/samples/<int:sample_id>/metadata` | GET | new | session | → `{sample_id, instrument, lab_id, sample_name, injection_datetime, injection_dt_source, legacy_injection_dt, time_corrected, method_name, source_name, status, error, review_note, backfill, released_at, current_revision, qbench_revision, qbench_uploaded_at, revisions:[{revision, reason, by, processed_at}]}`; 404 unknown id |
| `/api/trace` | GET | removed | — | 404; see `/api/samples/<int:sample_id>/trace` |
| `/api/samples/<int:sample_id>/trace` | GET | new | session | → `{sample_id, x, y, name}` from the sample's stored CDF; 404 unknown id or no CDF |
| `/api/distillation-curve` | GET | removed | — | 404; see `/api/samples/<int:sample_id>/distillation-curve` |
| `/api/samples/<int:sample_id>/cdf` | GET | new | session | v5.0.0 (read-only): the current revision's stored CDF as an attachment (`<lab_id>.CDF`); 404 unknown id or no CDF |
| `/api/samples/<int:sample_id>/distillation-curve` | GET | new | session | query `revision` (default current) → `{sample_id, revision, percent, temperature, d2887, d86, d86_uncorrected, blank_used, calibration:{cdf, anchors}}`; the curve is rebuilt from **that revision's** `calibration_used` anchors and `blank_used` sample's CDF; the numbers are the revision's `results`/`d86_uncorrected` (never recomputed); 404 unknown id, 409 no revision |
| `/api/table` | GET | migrated | session | → `{columns: CSV_HEADER, rows:[[str...]], sample_ids:[...]}`: the current revision of every sample that has one, oldest injection first, cells as the CSV writes them |
| `/api/calibration` | GET, POST | migrated | session | same shapes; reads/writes the `gc1` row (`calibration_cdf`, `calibration_assignments` list, `calibration_sensitivity`). POST adds `queued` (= `pipeline.on_calibration_saved('gc1')`) |
| `/api/calibration/active` | GET | migrated | session | same shape from the `gc1` context; `mode` is `manual` or `unusable`, plus `problem` |
| `/api/scan` | POST | removed | — | 404 |
| `/api/scan/status` | GET | removed | — | 404 |
| `/api/scan/stream` | GET | removed | — | 404 |
| `/api/stop-scan` | POST | removed | — | 404 |
| `/api/rebuild-db` | POST | removed | — | 404 |
| `/api/library/reindex-times` | POST | removed | — | 404 |
| `/api/reprocess` | POST | migrated | session | `{sample_ids:[int], use_current_blank?, use_current_corrections?, missing?:[str]}` or `{query, instrument}` (a lab-ID selection **requires** `instrument`, else 400) → `{status:'queued', count, sample_ids, job_ids, refused:[{sample_id, error}]}`; 404 if any id is unknown; result-only samples are refused; each queued via `pipeline.request_reprocess` |
| `/api/reprocess/preview` | POST | removed | — | v6.0.0: 404 (only the classic page's reprocess modal used it; `/api/reprocess` `{query, instrument}` resolves lab IDs the same way) |
| `/api/reprocess/status` | GET | removed | — | v6.0.0: 404 (the classic page's reprocess toast; reprocess progress is a task in `/api/live`) |
| `/api/export-lims` | POST | migrated | session | `{sample_ids:[int]}` → `{exported:[{sample_id, revision, seq}], refused:[{sample_id, error}]}`; 200 if any exported, **409** if every one is refused by the gate (`pipeline.export_to_lims`: a new revision `export-lims` + its export row, one txn); 404 if any id is unknown; 400 if none given |
| `/api/qbench-upload` | POST | migrated | session | `{queue:[{sample_id, standard_name, sample_name?, conclusion?, bullets?, overlay_standards?, ranges?}], username?, password?, …}`; 404 any unknown id; **409** `{refused:[…]}` (nothing queued) if any sample fails the gate; the server resolves the CDF and builds the PDF; `pdf_path`/`sample_path` from the client are ignored; after a successful upload `samples.qbench_revision`/`qbench_uploaded_at` are set to the revision the PDF was built from (gate re-checked in the thread) |
| `/api/analysis` | POST | migrated | session | `sample_path` → `sample_id`; the ladder is the current revision's `calibration_used` anchors (else the gc1 context's) |
| `/api/export-analysis-report` | POST | migrated | session | `sample_path` → `sample_id`; `lab_id` comes from the store |
| `/api/export-analysis-reports-zip` | POST | migrated | session | items: `sample_path` → `sample_id`; unknown ids skipped. v3.0.1: → 202 `{job}` at once (the ZIP is built on a thread by `download_jobs`: N PDFs outlasted Cloudflare's 100 s); 400 no/bad items; 409 two builds already running; every item skipped = a failed job |
| `/api/export-analysis-reports-zip/<job_id>` | GET | new | session | v3.0.1: the report ZIP job `{job: {id, state, done, total, result: {written, skipped}, error, download}}` (only the signed-in name that started it; 404 unknown/expired) |
| `/api/export-analysis-reports-zip/<job_id>/download` | GET | new | session | v3.0.1: the finished ZIP (attachment, `Cache-Control: no-store`), streamed once then deleted; 404 unknown/unfinished/fetched; expires 10 minutes after the build |
| `/api/export-pdf` | POST | removed | — | v6.0.0: 404 (the classic page's chromatogram PDF) |
| `/api/export-comparison` | POST | removed | — | v6.0.0: 404 (Comparison Export; Ryan does not use it, dropped from the new design in v5.0.0) |
| `/api/best-fit` | POST | migrated | session | `{sample_id}` → the live classification (`label, best_standard, score, ranking, mix`) plus `recorded:{best_fit, fit_score, revision}` from the stored revision; refreshes `sample_cache` |
| `/api/comparison-standard` | POST | unchanged | session | T5 review: admin (`password`), `{sample_id, name}` only (`source_path` → 400); the standards folder is fixed under the data folder |
| `/api/settings` | GET, POST | unchanged | session | GET shows the gc1 row's `calibration_cdf` and the fixed standards/export folders; POST (JSON only) changes only `settings.OPERATOR_KEYS`, and `settings.ADMIN_KEYS` with the admin `password` (403 without); any other changed key → 400 (T5 review C1) |
| `/api/save-analysis-defaults` | POST | unchanged | session | |
| `/api/notifications` | GET | unchanged | session | |
| `/api/live` | GET | new | session | v3.1 live updates (`live.py`, `static/js/live.js`): `?since=<boot_id>:<seq>` → `{cursor, reset, samples, instruments, agents, notifications_unread, hub: {state, staged_update}}`, answered from memory (the event ring, `hub_control`'s cache, the notification store); never SQLite; not activity |
| `/api/notifications/<notif_id>/dismiss` | POST | unchanged | session | |
| `/api/notifications/dismiss-all` | POST | unchanged | session | |
| `/api/restart` | POST | unchanged | local | |
| `/api/updates/check` | POST | new | session | v10.3: check whether a newer release is staged on ASAPSV1 (`staged.json`) or published on GitHub (`restart_policy.check_for_updates`), writing `check-requested` when staging is needed (10 s cooldown on GitHub poll, re-reads `staged.json` on every click) → `{current, staged, latest, update_available, updater_nudged, error}`; no admin password |
| `/api/admin/hub/rollback` | GET, POST | new | session | v9.0 lane V `rollback_api` (spec D18): GET → `{current, target, reason, busy, blocked, sequences, pending, outcome, last_rollback, pid}` from the updater's `releases.json`; POST admin password `{password, confirm, force?}` (`confirm` = the target version, case-insensitive, with or without the v) writes the updater's `rollback-requested` → 202 `{state: "requested", target}`; 409 `{error, reason}` not available, pending, busy or blocked (as `/api/restart`), restarting; 400 wrong confirm |
| `/vetting` | GET | new | session | v9.0 lane W `vetting_api` (spec D19, §23): the Vetting page (`vetting.html`): each GC's held results in batches by the QC that covers them, the approval pop-up |
| `/api/vetting` | GET | new | session | v9.0 lane W → `vetting.overview()`: `{instruments: [{instrument_id, name, on, since, by, reason, ended_at, waiting, batches, sent_before, lem_machine_uid}], waiting, me: {name, can_approve}}` |
| `/api/samples/<int:sample_id>/vetting` | GET | new | session | v9.0 lane W → `vetting.for_sample`: `{held, waiting, approval: {id, approved_by, approved_at, comment, qc_sample_id, qc_outcome, qc_overridden, count} \| null}`; 404 unknown sample |
| `/api/admin/instruments/<iid>/vetting` | POST | new | session | v9.0 lane W (admin password) `{password, on: bool, reason}` → `vetting.turn_on`/`turn_off` (a reason needed to turn on; off approves nothing) → `{changed, status}`; 400 bad `on`/reason, 404 unknown GC |
| `/api/vetting/approve` | POST | new | session | v9.0 lane W → `vetting.approve`: `{sample_ids, comment, override_qc?}`; **no admin password**: the owner is the signed-in account (403 `{reason: "named-person"}` without one, or for the break-glass session); 400 comment not 3–500 characters, bad ids or more than one batch; 409 `{reason: "qc"}` (QC failed/not judged/none, without `override_qc: true`) or `not-waiting`; 404 unknown sample; the cross-site guard applies |
| `/api/server-status` | GET | unchanged | session | |
| `/api/comparison-standards` | GET | unchanged | session | |
| `/api/comparison-standards/<name>/trace` | GET | new | session | v6.0.0 (read-only): a standard's chromatogram shaped like `/api/samples/<id>/trace` (`sample_id` null, `standard: true`, empty ladder) for the Samples page's stacked chart; 400 bad name, 404 not in the standards folder |
| `/api/comparison-standard/<name>` | DELETE | unchanged | session | T5 review: admin (JSON body with `password`); only inside the standards folder |
| `/api/comparison-standard/rename` | POST | unchanged | session | T5 review: admin (`password`) |
| `/api/qbench-credentials` | GET | unchanged | session | |
| `/api/qbench-upload/stream` | GET | unchanged | session | |
| `/api/qbench-upload-status` | GET | unchanged | session | |
| `/api/qbench-skip-item` | POST | unchanged | session | |
| `/api/qbench-cancel` | POST | unchanged | session | |
| `/api/qbench-update-credentials` | POST | unchanged | session | |
| `/api/qbench-api-credentials` | GET, POST | unchanged | session | |
| `/api/browse` | POST | removed | — | 404 (T5 review: a server-side desktop file picker; no meaning on ASAPSV1) |
| `/api/open-folder` | GET | removed | — | 404 (T5 review: opened a folder on the server's desktop) |
| `/admin/setup` | GET | new | setup | 2B1 `admin_auth` blueprint; unchanged by T4 |
| `/api/admin/setup` | POST | new | setup | 2B1 `admin_auth` blueprint; unchanged by T4 |
| `/api/admin/password` | POST | new | session | 2B1 `admin_auth` blueprint; unchanged by T4 |
| `/api/ingest` | POST | new | open | 2B1 `ingest_api` blueprint; unchanged by T4 |
| `/api/agent/heartbeat` | POST | new | open | 2B1 `ingest_api` blueprint; unchanged by T4 |
| `/api/agent/results` | GET | new | open | 2B1 `ingest_api` blueprint; unchanged by T4 |
| `/api/agent/package` | GET | new | open | 2B1 `ingest_api` blueprint; unchanged by T4 |
| `/api/agent/package.zip` | GET | new | open | 2B1 `ingest_api` blueprint; unchanged by T4 |
| `/api/agents` | GET | new | session | 2B1 `ingest_api` blueprint; unchanged by T4 |
| `/api/admin/instruments/<instrument_id>/installer` | POST | new | session | 2B1 `ingest_api` blueprint; unchanged by T4 |
| `/api/admin/instruments/<instrument_id>/revoke-token` | POST | new | session | 2B1 `ingest_api` blueprint; unchanged by T4 |
| `/api/admin/instruments/<instrument_id>/agent-command` | POST | new | session | 2B1 `ingest_api` blueprint; unchanged by T4 |
| `/api/admin/hub-url` | POST | new | session | 2B1 `ingest_api` blueprint; unchanged by T4 |
| `/api/admin/load-folder` | POST | new | session | T5 `hub_admin` blueprint: `{password, instrument, folder, backfill?}` → 202 `{job}` (the T6 loader in a background thread; the hub Worker processes what it submits); 400 bad folder, 404 unknown instrument, 409 a job is running |
| `/api/admin/jobs/status` | POST | new | session | T5 `hub_admin`: `{password}` → `{job}` (current or last admin job: state, progress, counts, recent files, summary; v3.0.1: `result: {summary}` once finished) |
| `/api/admin/jobs/stop` | POST | new | session | T5 `hub_admin`: `{password}` → `{job}`; asks the running job (load-folder, import-history or its dry run) to stop between batches, by raising from its progress callback; 409 if none is running |
| `/api/admin/import-history/dry-run` | POST | new | session | T5 `hub_admin`: `{password, instrument, processed_dir, results_csv?, aliases?, batch_size?}` → 202 `{job}` at once (v3.0.1; kind `import-history-dry-run` on the same `AdminJobs` runner, one job at a time, stoppable; the finished job carries `result: {summary}`; 2D `jobs.import_history`, `dry_run=True`; nothing written); 400 bad folder/CSV/aliases, 404 unknown instrument (answered before the job), 409 a job is running |
| `/api/admin/import-history/start` | POST | new | session | T5 `hub_admin`: `{password, instrument, processed_dir, results_csv?, aliases?, batch_size?, confirm: true}` → 202 `{job}` (kind `import-history`, the same `AdminJobs` runner as load-folder); 400 missing/false `confirm` or bad folder/CSV/aliases, 404 unknown instrument, 409 a job is running |
| `/api/admin/import-history/last-run` | POST | new | session | T5 `hub_admin`: `{password, instrument}` → `{last_run}` (`jobs.import_history.last_run`; defaults the admin page's form) |
| `/api/admin/purge/preview` | POST | new | session | v3.1 `hub_admin`: `{password, instrument, scope: all\|backfill}` → 200 `{preview}` (`purge.preview`: counts per table, CDFs to move/kept and why, samples already appended, the confirmation text; read-only); 400 bad scope, 404 unknown instrument |
| `/api/purge/status` | GET | new | session | v3.1 `hub_admin`: `{job, journal}` reduced by `purge.public_job`/`public_summary` (state, phase, counts, times, the starter's name; never a path, lab ID, address or warning text): the running or last purge job and the newest journal, so the admin page shows a running purge on load |
| `/api/admin/purge/status` | POST | new | session | v3.1 `hub_admin`: `{password}` → `{job, journal}` in full (backup and purged folder, warnings, files not moved, kept samples/files) |
| `/api/admin/purge/start` | POST | new | session | v3.1 `hub_admin`: `{password, instrument, scope, confirm_text: "PURGE <name>", new_results_path?}` → 202 `{job}` (kind `purge` on `AdminJobs`; `purge.run`: pause the instrument, `VACUUM INTO backups/pre-purge-…`, one delete transaction, CDFs moved to `purged/`); 400 wrong confirmation/scope/path, 404 unknown instrument, 409 another admin job or a path in use |
| `/api/admin/exports` | POST | new | session | T5 `hub_admin`: `{password}` → `{instruments:[HubExporter.status]}`; 503 until the exporter runs |
| `/api/admin/exports/<instrument_id>/adopt` | POST | new | session | T5 `hub_admin`: adopt the export file; 409 `{error, reason}` on a refusal, 404 unknown instrument |
| `/api/admin/exports/<instrument_id>/new-path` | POST | new | session | T5 `hub_admin`: `{password, path}` (absolute `.csv` in an existing folder) |
| `/api/admin/exports/<instrument_id>/write-fresh` | POST | new | session | T5 `hub_admin`: `{password, path}` → `{status, rows}`; 409 `exists`/`in-use` |
| `/api/admin/diagnostics/estimate` | POST | new | session | `hub_admin` diagnostics: `{password}` → `{options:[{key, label, default, bytes, files, note}]}` (uncompressed size per bundle option, cached a minute; the same estimate the bundle's disk check uses); `Cache-Control: no-store`; 403 wrong password |
| `/api/admin/diagnostics/bundle` | POST | new | session | `hub_admin` diagnostics: `{password, options?: {summary, logs, tables, settings, database, exports, reports, problem_cdfs, calibration, updater, environment, all_cdfs: bool}}` → 202 `{job}` at once (v3.0.1; kind `diagnostics-bundle`, its own runner `DIAG_JOBS`; `diagnostics.build_bundle` to `<data>/diagnostics-tmp`; secrets never included, the given password redacted too; the finished job's `result.summary` is `{download, name, size, files, skipped}`; not enough free disk fails the job, 507 before v3.0.1); 400 bad options, 409 a bundle is already being built |
| `/api/admin/diagnostics/status` | POST | new | session | v3.0.1 `hub_admin` diagnostics: `{password}` → `{job}` (the current or last bundle build; `Cache-Control: no-store`) |
| `/api/admin/diagnostics/download/<token>` | GET | new | session | `hub_admin` diagnostics: the built zip (attachment, `Cache-Control: no-store`), streamed once then deleted; the token is random, single-use, 10 minutes; 404 unknown/expired |
| `/admin/hub` | GET | new | session | T5 `hub_admin`: the admin page (load folder, history import, exports, diagnostics) |
| `/api/samples/<int:sample_id>/comments` | GET, POST | new | session | phase 4 `comments_api`: GET → `{comments:[{id, sample_id, revision, text, preset_id, source, t0, t1, initials, created_at}]}` (non-deleted, oldest first; never an IP); POST `{initials, text \| preset_id, t0?, t1?}` (JSON, 64 KiB) → 201 `{comment}`; 400 bad initials (`^[A-Z]{1,4}$` after upper-casing) / text > 500, 404 unknown sample or preset, 409 already 100 comments |
| `/api/samples/<int:sample_id>/comments/<int:comment_id>/delete` | POST | new | session | phase 4 `comments_api`: `{initials}` → `{comment}`; soft delete recording `deleted_by_initials`/`deleted_by_ip`; 404 not this sample's comment, 409 already deleted |
| `/api/comment-presets` | GET | new | session | phase 4 `comments_api`: → `{presets:[{id, text, sort}]}` (active, in order) |
| `/api/admin/comment-presets` | POST | new | session | phase 4 `comments_api` (admin password): `{password, action: list\|create\|update\|reorder\|deactivate\|activate, text?, id?, ids?}` → `{presets, preset?}` (create 201; ≤ 200 chars, ≤ 50 active; reorder names every preset once) |
| `/api/conclusion-presets` | GET | new | session | v6 `comments_api`: the conclusion presets, the same handler and answer as `/api/comment-presets` (kept for v5 pages) |
| `/api/admin/conclusion-presets` | POST | new | session | v6 `comments_api` (admin password): the same handler as `/api/admin/comment-presets` (kept for v5 pages) |
| `/instruments` | GET | new | session | 2A2 `instruments_api` blueprint: the Instruments page; v3.1: the new design (card grid, Add a GC, Activity feed; `templates/instruments_home.html`) |
| `/instruments/classic` | GET | new | session | v6.0.0: 302 to `/instruments/<?instrument>` when that page can open it, else `/instruments` (the 2A2 page is gone; old bookmarks) |
| `/instruments/<iid>` | GET | new | session | v3.1 `instruments_api`: one instrument in the new design (setup checklist, Agent, Calibration, Correction factors, Results file, Methods, Backfill, Conflicts) over the same `/api/` routes; 404 for an unknown id |
| `/setup` | GET | new | session | v3.1 `instruments_api`: the GC setup guide (`?instrument=<id>`, `?new=1` starts at step 1); v9.2.0: a GC's one Setup page, three parts: `#results` (the eight steps), `#live` (live status and alerts: run setup items 1, 2, 3, 5, 6), `#control` (run from the hub; collapsed, never counted while remote control is locked) |
| `/api/instruments/activity` | GET | new | session | v3.1 `instruments_api`: the Activity feed, `?limit=` (default 30, 1–200; 400 if not a number) → `{entries:[{key, kind, at, instrument_id, instrument_name, by, sample_id, lab_id, injection_dt, detail}]}` newest first (`instrument_activity.feed`: `instrument_events` + samples received, corrections saved, reports, results CSV writes, agent check-ins) |
| `/api/instruments/<iid>/setup` | GET | new | session | v3.1 `instruments_api`: the setup guide's steps → `{instrument_id, steps:[{key, n, title, status: done\|current\|waiting\|blocked, detail, blocker, action, done_by, done_at}], summary:{total, done, step, ready}}` (`setup_state`); 404 unknown id |
| `/api/instruments` | GET | new | session | 2A2 `instruments_api` blueprint: every instrument + summary (open read) |
| `/api/instruments/<iid>` | GET | new | session | 2A2 `instruments_api` blueprint: one instrument with corrections/methods/export (open read) |
| `/api/admin/instruments` | POST | new | session | 2A2 `instruments_api` blueprint: admin: create |
| `/api/admin/instruments/<iid>` | POST | new | session | 2A2 `instruments_api` blueprint: admin: edit name/enabled/method/live_since/lem_machine_uid |
| `/api/lem/machines` | GET | new | session | D10 `instruments_api` blueprint: LEM's machine list for the LEM machine dropdown, fetched server-side by `lem_machines` (60 s cache, stale on failure; read-only, never writes to LEM) |
| `/api/admin/instruments/<iid>/export-path` | POST | new | session | 2A2 `instruments_api` blueprint: admin: HubExporter.new_path |
| `/api/admin/instruments/<iid>/export-hub-only` | POST | new | session | v3.1 `instruments_api`: admin: record the explicit choice to keep the hub's own results file (`results/<id>_results.csv`, which LEM does not read) as an `export_hub_only` instrument event; 409 when an export path is set (the setup guide's step 7 needs a path or this choice) |
| `/api/admin/instruments/<iid>/export-adopt` | POST | new | session | 2A2 `instruments_api` blueprint: admin: HubExporter.adopt |
| `/api/instruments/<iid>/calibration` | GET | new | session | 2A2 `instruments_api` blueprint: the Calibration page payload for the instrument |
| `/api/instruments/<iid>/calibration-candidates` | GET | new | session | 2A2 `instruments_api` blueprint: the instrument's own samples (open read) |
| `/api/admin/instruments/<iid>/calibration-cdf` | POST | new | session | 2A2 `instruments_api` blueprint: admin: calibration CDF from a sample or path |
| `/api/admin/instruments/<iid>/calibration` | POST | new | session | 2A2 `instruments_api` blueprint: admin: assignments + sensitivity → on_calibration_saved |
| `/api/instruments/<iid>/corrections` | GET | new | session | 2A2 `instruments_api` blueprint: values, source, audit (open read) |
| `/api/admin/instruments/<iid>/corrections` | POST | new | session | 2A2 `instruments_api` blueprint: admin: the corrections editor (D4b) |
| `/api/admin/instruments/<iid>/corrections/seed` | POST | new | session | 2A2 `instruments_api` blueprint: admin: gc1 once from the phase-1 file |
| `/api/instruments/<iid>/methods` | GET | new | session | 2A2 `instruments_api` blueprint: methods seen (open read) |
| `/api/admin/instruments/<iid>/methods` | POST | new | session | 2A2 `instruments_api` blueprint: admin: map/unmap → on_method_mapped |
| `/api/admin/instruments/<iid>/review-method` | POST | new | session | 2A2 `instruments_api` blueprint: admin: review_method → other_method |
| `/api/instruments/<iid>/backfill` | GET | new | session | 2A2 `instruments_api` blueprint: backfill samples (open read) |
| `/api/admin/instruments/<iid>/backfill/release` | POST | new | session | 2A2 `instruments_api` blueprint: admin: pipeline.release_backfill per id |
| `/api/conflicts` | GET | new | session | 2A2 `instruments_api` blueprint: conflicts with both files' identity (open read) |
| `/api/admin/conflicts/<cid>/keep` | POST | new | session | 2A2 `instruments_api` blueprint: admin: keep existing |
| `/api/admin/conflicts/<cid>/replace` | POST | new | session | 2A2 `instruments_api` blueprint: admin: pipeline.resolve_conflict_replace |
| `/api/standards` | GET | new | session | 2A2 `instruments_api` blueprint: D12 standards, `for_instrument` picker order (open read) |
| `/api/admin/standards/<sid>/instrument` | POST | new | session | 2A2 `instruments_api` blueprint: admin: tag a standard |
| `/api/hub/status` | GET | new | local | hub tray `hub_control`: `status_snapshot()` (version, pid, uptime, state, processing/updater paused, queue sizes, exporter pending rows, CPU %, RSS, staged update); open, read-only, not activity |
| `/api/admin/hub/pause-processing` | POST | new | local | hub tray `hub_control` (loopback only + admin password, JSON, 64 KiB): stop the Worker/exporter/maintenance, persisted in `settings_kv`; ingest keeps queueing |
| `/api/admin/hub/resume-processing` | POST | new | local | hub tray `hub_control` (loopback only + admin password): start them again |
| `/api/admin/hub/stop` | POST | new | local | hub tray `hub_control` (loopback only + admin password): write the updater's `paused` marker, stop the hub, exit without a respawn → 202 |
| `/healthz` | GET | unchanged | open | |
| `/` | GET | migrated | session | v5.0.0: the Samples page (`templates/samples.html`, lane S); `?open=settings\|help` (the old user-menu links) → 302 `/settings` / `/help` |
| `/samples` | GET | new | session | v5.0.0: the Samples page; filters, search and sort in the query (`instrument, status, q, sort, notsent`) |
| `/classic` | GET | new | session | v6.0.0: 302 to `/` with the query kept (the classic main page is gone; old bookmarks) |
| `/classic/lab/<lab_id>` | GET | new | session | v6.0.0 `sample_links`: 302 to `/lab/<lab_id>` (re-quoted) |
| `/classic/samples/<int:sample_id>` | GET | new | session | v6.0.0 `sample_links`: 302 to `/samples/<id>` (query kept) |
| `/classic/samples/<int:sample_id>/compare` | GET | new | session | v6.0.0 `sample_links`: 302 to `/samples/<id>/compare` (`?standard=` kept) |
| `/classic/samples/<int:sample_id>/data` | GET | new | session | v6.0.0 `sample_links`: 302 to `/samples/<id>/data` |
| `/calibration` | GET | unchanged | session | |
| `/lab/<lab_id>` | GET | new | session | v3.1 `sample_links` (sendable links): the lab ID's newest run (latest `injection_dt`, final runs first, any instrument; exact then case-insensitive match; decoded once); v5.0.0: 302 to `/samples/<id>`, whose Overview lists the other runs; 404 friendly "No GC result for lab ID … yet" page |
| `/samples/<int:sample_id>` | GET | new | session | v3.1 `sample_links`; v5.0.0: the Samples page, that run, Overview; 404 friendly page |
| `/samples/<int:sample_id>/compare` | GET | new | session | v3.1 `sample_links`; v5.0.0: as above, Compare; `?standard=<name>` picks the comparison standard |
| `/samples/<int:sample_id>/data` | GET | new | session | v3.1 `sample_links`; v5.0.0: as above, Data |
| `/results` | GET | new | session | v5.0 lane R `results_pages`: every sample's results (grouped D2887/D86 headers from `/api/table` `columns`, key or all points, filters in the query, CSV, curve overlay); reads the existing `/api/` routes only |
| `/settings` | GET | new | session | v5.0 lane R `results_pages`: the settings page (this browser, sample flags, admin tuning behind the unlock, standards, QBench, LEM address, server paths read-only) over `/api/settings` and the existing standards/QBench routes |
| `/help` | GET | new | session | v5.0 lane R `results_pages`: a short plain-language help page |
| `/learn` | GET | new | session | v8.2 `results_pages`: reading a chromatogram, the fuels we test, what we see most, walk-throughs |
| `/api/lab/<lab_id>` | GET | new | session | v3.1 `sample_links`: → `{lab_id, sample_id, runs:[{sample_id, lab_id, instrument, instrument_name, injection_dt, status}]}` (newest first); 404 `{error, lab_id}` |
| `/login` | GET | new | open | the sign-in page (`web_auth`): card, LabLink username/password, and on the LAN the admin-password break-glass; `?next=` (sanitised) where to go after; a signed-in visitor is redirected there |
| `/api/login` | POST | new | open | `{username, password, next?}` → LabCore `POST /api/login`; 200 `{ok, name, method: "password", next}` + the session cookie; 401 wrong, 429 throttled, 503 `{labcore_unavailable}`; through Cloudflare https only |
| `/api/login/card` | POST | new | open | `{code, next?}` (the card code as both LabCore fields) → as `/api/login`, method `card`; the code is never logged |
| `/api/login/admin` | POST | new | open | `{password, next?}` → the break-glass session `Admin (break-glass)`, method `admin`; 403 through Cloudflare; `admin_auth.check` and its throttle |
| `/api/logout` | POST | new | open | revokes the session, clears the cookies → `{ok: true}` |
| `/api/session` | GET | new | session | → `{name, method, link_url}` of the signed-in person (`link_url` = `admin_auth.sendable_hub_url()`, the base of a copied sample link: the hub URL unless it is LAN-only, then https://gc.asaplabs.net) (the gate's 401 otherwise); the SSE stream's check |
| `/api/admin/sessions` | POST | new | session | admin password; `{action: list\|revoke\|revoke-name, id?, name?}` → `{sessions: [{id, name, method, ip, created_at, last_seen, user_agent}]}` (never a token hash) |
| `/api/agent/chemstation/events` | POST | new | open | v9 `chemstation_api` (bearer token, open by prefix): `{events: [{seq, at, kind, from, to, method, data_file, detail}]}` ≤ 500, 256 KiB → `{acked_seq}`; stuck/error/no-injection/external-run pause an active sequence and alert; 401/403, 400, 413 |
| `/api/agent/chemstation/inventory` | POST | new | open | v9 `chemstation_api`: `{methods: [names]}` ≤ 500 (valid `X.M` names kept) → `{count}` |
| `/api/agent/chemstation/control` | GET | new | open | v9 `chemstation_api`: long-poll `?wait=1..25` → 200 `{request: {id, op, args, issued_by, issued_at, expires_at}}` (an abort first) or 204 |
| `/api/agent/chemstation/control/<request_id>` | POST | new | open | v9 `chemstation_api`: `{state: accepted\|done\|refused\|failed, detail, error, status_after}` → `{ok}`; 409 `{error, state}` cancelled/expired ("do not run"); 404 another GC's |
| `/api/agent/chemstation/sequences/<int:seq_id>/next` | POST | new | open | v9 `chemstation_api` → `sequences.next_for_agent`: `{restarted, status}` → `{decision: go\|hold\|stop, reason, run, item, lease, lease_expires_at}`; the go and its lease marked in one transaction; 404 another GC's |
| `/api/agent/chemstation/sequences/<int:seq_id>/table` | POST | new | open | v10.5 `chemstation_api` → `sequences.table_for_agent`: read-only fetch of the block queued by `send-table` → `{decision: go, run, table, lease: [], rev, write_only: true}`; 409 `not-sent`, 404 another GC's |
| `/api/agent/chemstation/runs/<int:run_id>` | POST | new | open | v9 `chemstation_api` → `sequences.report_run`: `{state, at, data_file, error, status_after, offline}` → `{ok, run_state}`; idempotent (a late report for an ended run: 200 with its state); 409 `stale attempt`; a waiting run's current data file accepted (D17; after a voided lease it pauses for a person) |
| `/instruments/<iid>/run` | GET | new | session | v9 `sequences_api`: the run page (`run.html`: `instrument_id`, `instrument_name`, `page`); 404 `instrument_missing.html` |
| `/instruments/<iid>/run-setup` | GET | new | session | v9 `sequences_api`: the run setup page; v9.2.0 (spec §25, one Setup per GC): 302 to `/setup?instrument=<iid>#live` (part 2 of the setup page); 404 `instrument_missing.html` for an unknown id |
| `/api/instruments/<iid>/chemstation` | GET | new | session | v9 `sequences_api` → `cs_status.status`: `{block, seen, age_s, live, state, since, time_in_state_s}` |
| `/api/instruments/<iid>/chemstation/methods` | GET | new | session | v9 lane U `sequences_api`: the GC PC's method names (`cs_inventory`, sorted) and `cs_settings.RESULT_COLUMNS`, for the builder's and run setup's selects → `{instrument_id, methods, result_columns}`; 404 unknown id |
| `/api/instruments/<iid>/chemstation/timeline` | GET | new | session | v9 `sequences_api`: `?since=<local time>&limit=` → `{events}` (`cs_timeline`) |
| `/api/instruments/<iid>/chemstation/requests` | GET | new | session | v9 `sequences_api`: `?limit=` → `{requests}` (`cs_requests`, newest first) |
| `/api/instruments/<iid>/sequences` | GET | new | session | v9 `sequences_api`: `?state=a,b&limit=` → `{sequences, draft_id, active_id}` |
| `/api/sequences/<int:seq_id>` | GET | new | session | v9 `sequences_api` → `sequences.view`: `{sequence, runs (with first verdicts), gate, eta, rack, agent_live, lease}`; read-only |
| `/api/instruments/<iid>/qc` | GET | new | session | v9 `sequences_api` → `qc_check.view`: QC only, verdicts, the failed QC and the samples before it, pairing, limits age, the newest batch, CAL runs |
| `/api/instruments/<iid>/run-setup` | GET | new | session | v9 `sequences_api` → `run_setup.checklist`: `{items, done, total: 10, trial, trial_allowed, control_enabled, settings}` |
| `/api/labvision/samples` | GET | new | session | v9 `sequences_api` → `labvision.samples_for_date`: `?date=YYYY-MM-DD` → `{samples: [{lab_id, tests, already_run}], source, error?}`; read-only from LabVision (8 s, 60 s cache); v10.1: fetched with the caller's own LabVision sign-in (`labvision_session`, bearer, only to the origin that minted it), never without one; else `sign_in: {reason: none\|admin\|expired\|elsewhere, can_sign_in}` with the reason in `error`; v10.2: `&instrument=<id>` asks for that GC's chosen tests (`labvision_choice`; 404 for an unknown GC; without it `D2887_TESTS`, as a pre-v10.2 page asks), one `test=` each, and the answer adds `tests` and `instrument_id` |
| `/api/labvision/tests` | GET | new | session | v10.2 `sequences_api` → `labvision.list_tests`: every test LabVision has recorded (LabCore `GET /api/test-names`) → `{tests, source, error?, sign_in?}`; read-only, with the caller's own LabVision sign-in by the samples' rules (5 min cache) |
| `/api/instruments/<iid>/labvision/tests` | GET, POST | new | session | v10.2 `sequences_api` → `labvision_choice`: GET `{instrument_id, tests, default, saved, by, at}` (D2887 until someone chooses); POST JSON `{tests}` (1 to 20 names, each 1 to 80 printable characters) by any signed-in person, no admin password (it narrows a read-only list), behind the cross-site guard; an `instrument_events` row `labvision_tests` and an app.log line by `web_auth.actor()`; 400 with the reason, 404 unknown GC, 415 not JSON |
| `/api/labvision/sign-in` | POST | new | session | v10.1 `web_auth`: `{username, password}` or `{code}` (a card) → LabCore `POST /api/login`; keeps LabVision's session for the caller's hub session (memory only, `labvision_session`) without touching that session → `{ok, name}`; the sign-in throttle; 401 wrong, 400, 429, 503 LabVision down, 502 no usable session; https through the tunnel; JSON, 64 KiB |
| `/api/instruments/<iid>/tray` | GET | new | session | v10.1 `sequences_api` → `sequences.tray`: the GC's sampler for the Instruments cards and the GC page: `{instrument_id, rack, qc_only, kind: active\|draft\|null, view}` (the run status comes with `/api/live`'s ChemStation summary) (`view` = `sequences.view` of the active sequence, else the draft, else null); read-only; 404 unknown id |
| `/api/sequences/check` | POST | new | session | v9 `sequences_api` → `sequences.check`: `{instrument_id, runs, method}` → `check_runs` + `{method, tray_size, inventory_size}`; no side effects; JSON, 64 KiB |
| `/api/admin/instruments/<iid>/chemstation/settings` | POST | new | session | v9 `sequences_api` (admin password) → `run_setup.save_settings`: `{settings?, control_enabled?}`; the switch on only when items 1–9 are done (409 `checklist`) |
| `/api/admin/instruments/<iid>/run-setup/tick` | POST | new | session | v9 `sequences_api` (admin) → `run_setup.tick_item`: `{item: 7\|9, done}` |
| `/api/admin/instruments/<iid>/run-setup/step` | POST | new | session | v9.4 `sequences_api` (admin) → `run_setup.run_step`: `{step: 1-4\|"restore", person?, confirm?, qc_name?}`; one phase-0 step sent to the GC's agent as a control request (spec §27) |
| `/api/admin/instruments/<iid>/run-setup/macro` | POST | new | session | v9.5 `sequences_api` (admin) → `run_setup.macro_request`: `{action: "check"\|"install"}`; asks the GC's agent to check or install the GC Hub macro in ChemStation (control requests `macro-check` / `install-macro`, an op only; the agent does it only with Allow remote control on at its tray; spec §28) |
| `/api/admin/instruments/<iid>/chemstation/empty-table` | POST | new | session | v9.5.2 `sequences_api` (admin) → `cs_table.empty`: `{expect: {count}}`; asks the GC's agent to keep a copy of someone's table in ChemStation and empty it (control request `empty-table` with the rows the person was shown; the agent checks it is still that table, idle, no window open); once done the hub records who and resumes the sequence (spec §29) |
| `/api/admin/instruments/<iid>/chemstation/put-table-back` | POST | new | session | v9.5.2 `sequences_api` (admin) → `cs_table.put_back`: the copy kept when the table was emptied, back into an empty table (control request `put-table-back`; spec §29) |
| `/api/admin/instruments/<iid>/run-setup/trial` | POST | new | session | v9 `sequences_api` (admin) → `run_setup.trial`: `{confirm: <GC name>, end?}`; 60 minutes |
| `/api/admin/instruments/<iid>/draft` | POST | new | session | v9 `sequences_api` (admin) → `sequences.save_draft`: `{runs, method}` → the draft's view |
| `/api/admin/instruments/<iid>/draft/discard` | POST | new | session | v9 `sequences_api` (admin) → `sequences.discard_draft`; 404 no draft |
| `/api/admin/instruments/<iid>/draft/start` | POST | new | session | v9 `sequences_api` (admin) → `sequences.start`: draft → starting + a wake request; 409 `{error, reason}` |
| `/api/admin/instruments/<iid>/chemstation/abort` | POST | new | session | v9 `sequences_api` (admin) → `cs_control.issue(abort)`: `{confirm: <GC name>}` → `{request}`; supersedes undelivered requests |
| `/api/admin/instruments/<iid>/qc-only/start` | POST | new | session | v9 `sequences_api` (admin) → `qc_check.start_qc_only`: `{reason}` → `{started, qc}` |
| `/api/admin/instruments/<iid>/qc-only/end` | POST | new | session | v9 `sequences_api` (admin) → `qc_check.end_qc_only`: `{resume}`; 409 unless the newest batch all passed |
| `/api/admin/instruments/<iid>/qc-only/run-calibration` | POST | new | session | v9 `sequences_api` (admin) → `qc_check.run_calibration`: `{blank_first}` |
| `/api/admin/instruments/<iid>/qc-only/run-qc` | POST | new | session | v9 `sequences_api` (admin) → `qc_check.run_qc`: `{count: 1..10}` |
| `/api/admin/instruments/<iid>/qc-only/requeue` | POST | new | session | v9 `sequences_api` (admin) → `qc_check.requeue`: `{sample_ids: [..] \| null}` |
| `/api/admin/sequences/<int:seq_id>/pause` | POST | new | session | v9 `sequences_api` (admin) → `sequences.pause` (before the next vial) |
| `/api/admin/sequences/<int:seq_id>/resume` | POST | new | session | v9 `sequences_api` (admin) → `sequences.resume` + a wake request |
| `/api/admin/sequences/<int:seq_id>/send-table` | POST | new | session | v10.5 `sequences_api` (admin) → `sequences.send_table`: assigns data files for the next block without starting and issues `write-table` → `{..., request}` |
| `/api/admin/sequences/<int:seq_id>/resend-table` | POST | new | session | v10.5 `sequences_api` (admin) → `sequences.resend_table`: retries refused/failed runs, voids leases, resumes, and wakes the agent to re-send the table |
| `/api/admin/sequences/<int:seq_id>/cancel` | POST | new | session | v9 `sequences_api` (admin) → `sequences.cancel`: `{confirm: <GC name>}` |
| `/api/admin/sequences/<int:seq_id>/runs` | POST | new | session | v9 `sequences_api` (admin) → `sequences.edit_runs`: one of `{insert: {rows, after?, front?}}`, `{remove: [ids]}`, `{move: [ids]}`; vials frozen; 409 `leased`, `reserved` (another kind's saved vial), `qc-first` (an insert, remove or move leaving a sample it added, moved or took the QC from with no QC before it), `front` (only a blank or a test goes at the front) |
| `/api/admin/sequences/<int:seq_id>/runs/<int:run_id>/resolve` | POST | new | session | v9 `sequences_api` (admin) → `sequences.resolve_run`: `{action: retry\|skip\|ran\|rerun-qc\|treat-as-failed}`; a QC is never passed by hand, and never skipped (409 `qc-skip`) |
| `/api/admin/sequences/<int:seq_id>/reconcile` | POST | new | session | v10.4.0 `sequences_api` (admin) → `sequences.reconcile`: retroactively links and marks active-sequence waiting/failed/unknown runs `ended` when matching completed CDFs exist in `samples` → `{sequence, runs, ..., reconciled}` |
| `/api/admin/sequences/<int:seq_id>/skip-runs` | POST | new | session | v10.4.0 `sequences_api` (admin) → `sequences.skip_runs`: `{run_ids: [ids]}` removes multiple waiting runs at once (including `in_table` runs mid-run when online, waking the agent to reload the table after the current injection) → `{sequence, runs, ..., removed, reloading_table}` |
| `/api/instruments/<iid>/drift` | GET | new | session | v10.4.0 `sequences_api` → `drift.instrument_drift`: recent blank peak heights vs `blank_max_intensity_pa` and judged QC verdicts as `% of half-band` → `{instrument_id, blanks, qcs}` |
| `/wallboard` | GET | new | session | v10.4.0 `sequences_api`: live full-bleed multi-GC lab wallboard page (`wallboard.html`) |
| `/api/admin/alerts/settings` | POST | new | session | v9 `sequences_api` (admin) → `alerts.save_settings`: `{events: {event: bool}}` (since v9.3 the switches only, in `settings_kv["alerts_events"]`; ntfy's server, topic and token are gone: 400) → as `GET /api/alerts/settings` |
| `/api/alerts/settings` | GET | new | session | v9 `sequences_api` → `alerts.settings`: since v9.3 `{events, devices (how many have alerts on), ready (run setup item 6: a test reached a device)}` |
| `/api/admin/alerts/test` | POST | removed | — | 404 since v9.3 (ntfy is gone); a test goes to one device: `POST /api/push/test` |
| `/api/push/key` | GET | new | session | v9.3 `push_api` (spec §26) → `{public_key}`: the hub's VAPID public key (base64url, the browser's `applicationServerKey`), made once in `settings_kv`; the private key is never served |
| `/api/push/devices` | GET | new | session | v9.3 → `{devices: [push_devices.view], me, here}`; `?here=<endpoint_key>` (16 hex: this browser's) → `here`: `{on, mine, id (yours only), user_name, label, last_ok_at, last_error, last_error_at, test_ok_at}` or null (a shared PC: who turned it on), 400 a bad key. `devices`: the signed-in person's own devices, newest first (`id, user_name, label, created_at, updated_at, last_try_at, last_ok_at, last_error, last_error_at, fails, test_ok_at, endpoint_key, service`; never an endpoint or keys) |
| `/api/push/subscribe` | POST | new | session | v9.3 → `push_devices.subscribe`: `PushSubscription.toJSON()` (`{endpoint, keys: {p256dh, auth}, expirationTime?}`) + optional `label` and `take_over` → the device; the same endpoint again is the same device, but another person's only with `take_over: true` (else 409 `owned`, naming the owner; the page confirms first); 400 an endpoint that is not one of the browsers' push services (`push.PUSH_SERVICES`: Google, Microsoft, Apple, Mozilla) or bad keys, 409 `too-many-devices` (10 a person, 200 in all), 403 no signed-in name; JSON, 64 KiB, the cross-site guard applies |
| `/api/push/unsubscribe` | POST | new | session | v9.3 → `{endpoint}` (this browser's) or `{id}` (one of yours) → `{removed}`; 404 another person's id |
| `/api/push/label` | POST | new | session | v9.3 → `{id, label}` (1–40 characters) on one of your devices → the device; 404 another person's |
| `/api/push/test` | POST | new | session | v9.3 → `push_devices.send_test`: one real push to one of your devices now (8 s at most) → `{ok: true, sent_at, device}` (recorded as `test_ok_at`: run setup item 6) or `{ok: false, error, gone?}` (404/410 removes the device); 404 another person's; 429 `{error, retry_after}` + `Retry-After` past one test per device per 15 s or 10 per person per hour (`push_devices.LIMITER`, every try counts) |
| `/api/admin/push/devices` | POST | new | session | v9.3 (admin password) → `{devices}`: every device, with its owner |
| `/api/admin/push/devices/<int:sub_id>/remove` | POST | new | session | v9.3 (admin password) → `{removed}` |
| `/sw.js` | GET | new | open | v9.3 `push_api` (spec §26): the service worker (`static/js/sw.js`) at the root, `Service-Worker-Allowed: /`, `Cache-Control: no-cache`; push → a notification, a click → the hub page; no fetch handler, no caching. Open: worker update checks go on after a session ends |
| `/manifest.webmanifest` | GET | new | open | v9.3: the web app manifest (`application/manifest+json`: name, `start_url`/`scope` `/`, `display: standalone`, icons under `/static/icons/`), for an iPhone's Add to Home Screen (Web Push works there only then). Open: browsers fetch it without cookies |
<!-- route-fates:end -->

## Flags and best-fit (`sample_cache`)

- The list reads `sample_cache` (one connection per request) and the current
  revision's `best_fit`/`fit_score`. `flags` are shown when
  `rules_fingerprint` matches the current rules; `best_fit` from the cache
  when `bestfit_fingerprint` matches, else the revision's recorded label.
- Stale or missing rows are filled by a single-flight background thread
  (`_refresh_sample_cache`), which reads the CDFs off the request path; the
  response says `cache_pending: n` and the UI refetches once.
- The JSON caches (`.sample_flags_cache.json`, `.bestfit_cache.json`) and
  the CSV-built `_files_cache` are no longer read by any route; `_init_app`
  stops loading them. (The watcher code that still updates `_files_cache`
  goes in T5.)

## UI (keep the current look; the redesign is phase 5)

- **All lists** (`static/js/samples.js`, pure, node-tested):
  `fileEntryFromSample(s)` maps a store row to the entry the lists use
  (`uid = String(sample_id)`, `name = lab_id`, …); `statusBadge(s)` gives
  `{text, cls, title}` for every non-`final` status (`awaiting_calibration`,
  `pending_corrections`, `other_method`, `review_method`, `error`,
  `raw_only`, `received`), the title being the hold reason from
  `samples.error`; `timeCorrectedTitle(s)` for the `time_corrected` marker.
  `renderFileList` shows the badge and a small "⏱" marker; the Flagged
  filter and search keep working.
- **Dashboard:** `/api/samples/<id>/trace` and `…/distillation-curve`; the
  D2887/D86 tables are the revision's numbers. A non-final sample with no
  revision shows the chromatogram and a notice with the hold reason.
- **Chromatograms / Distillation curve tabs:** traces keyed by `sample_id`.
- **Analysis tab:** `sample_id` in `/api/analysis`, `/api/best-fit`, both
  report exports (`report_payload.js`: `sample_id` replaces
  `sample_path`), the analysis queue and the QBench queue (`{sample_id, …}`;
  a 409 lists the refused samples).
- **Context menu:** Reprocess and Export to LIMS send `sample_ids`; Export
  shows refused samples. "Set as comparison standard" sends `sample_id`.
- **Re-process modal:** preview/confirm send `instrument` (the list's
  instrument, `gc1` today) and confirm with `sample_ids`; the toast polls
  `/api/reprocess/status?sample_ids=…`.
- **Removed:** the Scan & Parse, Stop Scan and Rebuild DB toolbar buttons,
  the Settings "Re-derive injection times & reorder" block, the scan SSE and
  scan-status polling code, and `/api/files/refresh` in Refresh.
- **Export PDF / comparison:** `sample_id(s)`.

## Tasks (TDD, one commit each)

1. **Route fates.** `tests/test_route_fates.py` (AST vs this table) — red:
   new routes missing, removed ones present. Update `tests/test_app_routes.py`
   to the new surface.
2. **Boot-test harness.** `tests/hub_boot.py`: a hub data folder built with
   `instruments.startup` (worker stopped, jobs run in the test), synthetic
   CDFs from `tests/cdf_fixtures.py`, `settings.json` written, then
   `bootapp.booted`. Samples: final gated, final backfill (unreleased),
   `awaiting_calibration`-style hold, `other_method`.
3. **Read routes:** files, samples/<id>/metadata|trace|distillation-curve,
   table (+ 404s, 503 without a store). Red boot tests, then implement.
4. **Removed routes** answer JSON 404; delete their code and UI controls.
5. **Actions:** reprocess (+preview/status), export-lims (gate), QBench
   queue validation (gate, unknown ids) and revision recording.
6. **Analysis/report routes, best-fit, export-pdf/comparison,
   comparison-standard by `sample_id`.**
7. **Calibration** on the gc1 row, `on_calibration_saved`; settings mirror of
   `calibration_cdf`. Update the AST guards in `test_calibration_ladder.py`.
8. **`sample_cache`** refresher; `_init_app` stops loading JSON caches/file
   cache.
9. **UI** (`samples.js` + node tests, `app.js`, `index.html`,
   `report_payload.js`).
10. Retire the in-process legacy route tests that exercised removed/migrated
    behaviour (`test_scan_stop_sticky`, `test_export_lims_route`,
    `test_reprocess_preview`, `test_reprocess_status`,
    `test_cache_rebuild_throttle`, the reindex AST guards in
    `test_library_reorder`) and adjust `test_startup`/`test_healthz`.
11. Full suite + `node tests/js/run.js`.
