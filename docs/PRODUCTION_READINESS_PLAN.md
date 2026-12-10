# Nodesh production readiness plan

The first production release is an anonymous, session-scoped service with no account requirement. Use the existing Docker and PostgreSQL deployment as the reference, with a private database, persistent uploads volume, and HTTPS at the reverse proxy. Start with one API replica and its existing background worker and expiry sweeper. Use the same release artifacts in staging and production. Treat the free Render setup as a demo deployment.

The audit baseline is 99 passing API tests, 58 passing frontend tests, seven passing benchmark cases, passing lint, and a passing production web build. The baseline also has 12 known findings. Native PostgreSQL and Docker verification, staging browser coverage, and operational recovery are release gates. Existing workspaces, saved graph edits, and version 1 archives are compatibility fixtures.

## Work and dependencies

| Phase | Work | Exit condition |
|---|---|---|
| 0. Establish the baseline | Capture the current working-tree baseline, add focused reproductions, and set up a real PostgreSQL CI service. | The 12 findings have acceptance checks and the team can reproduce the baseline from a clean checkout. |
| 1. Protect user data | Fix document deletion, PDF extraction, long identifiers, and archive import behavior. | A failed operation preserves source access, and valid source data can be analyzed and exported. |
| 2. Fix workflow recovery and export | Fix upload-to-analysis handoff, CSV parsing, partial extraction feedback, shared-link recovery, and PNG export. | A real browser can complete and recover the main workflows, and exported data matches what the UI claims. |
| 3. Harden the deployment | Fix migrations, API docs, and Render OCR. Add production configuration, readiness, monitoring, and recovery procedures. | The production images and populated database migration pass on native PostgreSQL, and staging is observable and recoverable. |
| 4. Verify and release | Run the staging checklist, load and failure checks, and a rollback rehearsal. | All release gates pass, a maintainer signs off, and post-release checks confirm the new version is healthy. |

Start CI and the migration URL fix in phase 0 so native PostgreSQL can validate the schema work in phase 1. Land the deletion and upload transactions in separate changes to make failure handling easier to review. The PDF and CSV parser changes share an extraction-version update and a compatibility check. Browser export and API docs work can proceed independently.

## Phase 0. Reproduce and protect the baseline

- Record the starting commit and existing uncommitted upgrade changes. Incorporate those changes in the review baseline and preserve them throughout the fix series.
- Add small synthetic fixtures that capture the expected behavior for each issue. Pair each fix with its regression test. Use disposable database instances, workspaces, and upload directories for failure injection.
- Add CI for SQLite and PostgreSQL 16, the frontend tests, lint, TypeScript, the production web build, and the starter benchmark. Match CI runtimes to the production images. Run the native PostgreSQL migrations on both an empty database and a populated database from the current revision. Build both Docker images in CI.
- Record baseline timings for upload, OCR extraction, analysis, search, graph load, and archive export using the same small and large fixtures planned for staging.

## Phase 1. Protect files, extracted data, and archives

### 1. Document deletion can lose the source on rollback

Move physical cleanup after the database commit. Write a durable cleanup record containing the generated storage key in the same transaction that deletes the document row, refreshes graph aggregates, and advances revisions. Keep the cleanup record independent of document cascades. Try removal after commit and let the existing periodic cleanup process retry failures and resume after restart. Reuse storage path validation. Make repeated removal safe and account for document deletion racing workspace expiry.

**Acceptance.** A forced transaction rollback leaves the source downloadable and the document and graph intact. A successful transaction blocks new source reads immediately. Forced unlink failures, repeated cleanup, and a restart converge to a consistent database and filesystem. Deleting an archived document without an original file also succeeds.

**Primary code** `services/documents.py`, `services/workspaces.py`, `storage.py`, and an Alembic migration.

### 2. PDF margin removal drops distinct numeric content

Keep exact text matching for repeated lines in genuine margin positions where coordinates are available. Recognize page numbers using explicit patterns and page position. When location data is weak, prefer retaining ambiguous lines. Keep saved passage IDs and citation anchors on existing workspaces. Apply the new behavior to new extraction and provide a deliberate re-extraction path for affected PDFs whose originals are still available. Refresh search, analysis, and citation offsets together when re-extracting. Make existing saved edits and unresolved citations visible if a source anchor needs review.

**Acceptance.** Preserve all three differing tank-volume lines and find them through passage search. Suppress ordinary repeating page numbers and boilerplate. Verify native and scanned PDFs, a 70-page document with evidence on page 64, and the associated source highlight. Existing saved citations continue to resolve after the application deploys.

**Primary code** `services/pdf_extraction.py`, source passage and search indexing, and the extraction benchmark.

### 3. Long concept labels break PostgreSQL and export

Define one graph-label contract shared by extraction, storage, aliases, edits, and portability. Raise the technical label bound to 512 characters as the initial target and verify the indexed database fields and archive size limits with worst-case Unicode fixtures. Preserve full names within the bound. Above the bound, use a deterministic shortened graph representation with a suffix derived from the full identity, and preserve the exact string in source evidence. Audit references used by aliases, split assignments, and saved edits before writing the migration.

Widen storage before enabling longer writes. Preserve concept IDs and relationships in a populated migration. Check existing SQLite data for labels over the new bound and handle their references consistently. Keep reading version 1 archives. Continue writing version 1 for compatible payloads and write version 2 for archives that require larger labels. Align archive preview and actual export validation. Return an explicit error when the importer receives an unsupported archive version.

**Acceptance.** The 211-character identifier analyzes and rounds-trips in an archive on native PostgreSQL and SQLite. Two large identifiers with the same prefix remain distinct. Test aliases, edits, non-ASCII labels, the maximum supported label, and an older archive with saved graph edits.

**Primary code** `services/concepts.py`, `models/concept.py`, `schemas/portability.py`, graph edit validation, and archive import/export.

### 4. Archive import can expire the workspace already open

Make **Open archive in a new tab** the default. Open a dedicated import entry point through the user’s click, choose and import the file in that tab, and establish its own workspace lease after import. Keep the previous tab and lease active. In browsers that block opening the tab, offer an explicit same-tab replacement flow that explains session expiry and that archives exclude original uploads. Confirm replacement before importing.

**Acceptance.** The original tab and its files remain usable after a new-tab import. A failed or canceled import leaves the current workspace intact. Verify separate session state, refresh, and the same-tab confirmation in desktop and mobile browsers.

**Primary code** `app/workspace-files.tsx`, `app/workspace-status.tsx`, and the existing workspace lease helpers.

## Phase 2. Fix workflow recovery, feedback, and exports

### 5. Upload can succeed without scheduling analysis

Add an optional auto-analysis flag to the upload endpoint for the web client and retain existing upload-only API behavior. After parsing, use the existing workspace write lock and job submission service to commit the document, revision updates, and queued job together. Keep the response compatible. Resume polling the current run when the browser reconnects. Retain explicit retry for terminal failures and cancellation. Use a client-generated request ID scoped to the workspace and request intent so a retry after a dropped response returns the original result without creating a duplicate. Define error behavior when the same request ID is reused for a different upload.

**Acceptance.** Drop the response after the upload commits, reopen the workspace, and verify one document and one current analysis run. Concurrent uploads and graph edits publish the latest revision. API-only uploads, cancellation, retry, and job recovery after a worker restart still work.

**Primary code** `routers/documents.py`, `services/analysis_queue.py`, `app/workspace-status.tsx`, and the web upload client.

### 6. Headerless CSV loses the first record

Add **Auto**, **First row is a header**, and **No header** for CSV uploads. Recognize supported relationship header pairs and other well-supported header patterns in Auto. Preserve the first record when detection is ambiguous. Store the selected mode wherever an original file can be re-extracted. Keep logical row locators consistent with source rows.

**Acceptance.** Detect both contacts in the headerless roster. Check explicit headers and no headers, quoted fields, embedded line breaks, blank lines, a one-row file, multiple delimiters, and a source-target-relationship CSV. Search and graph citations point to the correct record.

**Primary code** `services/extraction.py`, the document upload endpoint, and the upload UI.

### 7. Partial extraction is hidden for non-paginated files

Render **Partial** from the extraction flag independently of page count. Explain the applicable character, page, or OCR limit where the API knows it. Keep the warning visible after reload. Explain in the source panel that passage search and graph results cover the extracted portion.

**Acceptance.** Truncated TXT, CSV, DOCX, and Markdown show a warning. An untruncated document has no warning. PDF and image coverage still display page and OCR information where available.

**Primary code** `app/workspace-status.tsx`, document response schema, and source panel.

### 8. A temporary failure stops shared-graph recovery

Preserve response status in the share client. Use a terminal state for a confirmed expiry, revocation, or invalid link. Retry transient network, server, and rate-limit errors with bounded backoff and the server’s retry timing when present. Show reconnecting status and a manual retry action. Clear displayed share content after its known expiry, and after confirmation of revocation. During a verification outage, bound how long an already loaded snapshot remains visible. Cancel obsolete requests and timers when navigating.

**Acceptance.** A valid share recovers from an initial 503 and from a 503 during polling. Confirmed revocation and expiry clear displayed graph data. Verify offline recovery, rate-limit recovery, and timer cleanup.

**Primary code** `lib/portability.ts` and `app/shared/shared-graph.tsx`.

### 9. PNG export drops connection lines

Clone the SVG and include the computed styles used by edges, labels, nodes, and markers before rasterizing. Preserve the visible graph viewport and theme. Handle serialization, image, and canvas failures with a clear export error and release object URLs on every path.

**Acceptance.** Download a real PNG in Chromium and WebKit. Check for connection lines, arrowheads, node labels, background, and expected behavior in a zoomed view. Confirm the JSON export continues to work.

**Primary code** `app/knowledge-graph.tsx` and `app/styles.css`.

## Phase 3. Harden the deployment

### 10. Escaped database credentials prevent migration

Give Alembic the existing SQLAlchemy connection or a parsed database URL without passing raw credentials through interpolated configuration. Cover both online migration and offline SQL generation. Accept a complete, required database URL from the production secret configuration and stop building it from raw password text in the production Compose file. Ensure migration logs omit credentials. Run migrations as a release step that must succeed before serving traffic.

**Acceptance.** Native PostgreSQL starts and migrates with a synthetic password containing reserved URL characters. Offline SQL generation succeeds. Missing or invalid production configuration fails with an actionable error and no credentials in logs.

**Primary code** `apps/api/migrations/env.py`, production Compose, and release startup.

### 11. The API docs page loads blank

Serve pinned Swagger assets locally and initialize the page through a local script or a route-specific nonce. Keep the API-wide Content Security Policy strict. Provide an explicit production configuration choice for exposing interactive docs.

**Acceptance.** A browser renders the operations and loads the OpenAPI schema, including behind the staging proxy. Verify response headers on other routes and test the disabled-docs configuration.

**Primary code** `apps/api/src/nodesh_api/main.py` and API package assets.

### 12. The Render blueprint lacks OCR dependencies

Point the Render demo blueprint at the existing API Docker image build, which provisions Tesseract, English language data, and Poppler. Keep its demo storage behavior documented, and update the stale Python-only setup instructions in the deployment guide. Verify the executable versions and an actual image and scanned-PDF upload inside the release image. Surface a missing required binary as a deployment failure when OCR is enabled.

**Acceptance.** Both OCR fixtures return extracted text and accurate UI coverage on the built image and on the Render demo before declaring that deployment fixed.

**Primary code** `render.yaml`, `apps/api/Dockerfile`, health checks, and deployment documentation.

### Production operations

- **Configuration and readiness.** Require explicit HTTPS origins, a valid database connection, a writable uploads volume, and strong credentials in the production profile. Keep PostgreSQL on a private network. Retain a process liveness route and add readiness for database reachability, migration compatibility, writable storage, and required OCR tools. Run containers with non-root users and verify volume ownership in staging.
- **Capacity and request limits.** Apply route-appropriate request size limits and timeouts at the proxy, consistent with the API’s upload and archive limits. Bound parallel OCR and extraction so uploads cannot starve analysis or health checks. Use bounded rate-limit state at the edge. Verify trusted origin behavior, workspace isolation, share expiry, and resource limits with defensive integration tests.
- **Monitoring.** Add request correlation, route and status counts, and timing for extraction, queue wait, analysis, and export. Monitor worker heartbeat, oldest queued job, disk space, and retrying cleanup. Keep document text, filenames, database URLs, workspace access IDs, and share tokens out of logs and metrics. Add alerts with an assignee and a documented recovery step.
- **Retention and recovery.** Keep the documented workspace and share expiry behavior. Decide before launch whether storage backups include workspace contents. If they do, align backup expiration with the published policy, encrypt backups, and demonstrate that restoring them cannot reactivate expired or deleted sessions. Test restarting the API with active workspaces and queued jobs. Document which data can be recovered and what happens when the host or volume is lost.
- **Release artifacts.** Make API dependency resolution reproducible, build versioned API and web images, and run dependency and image scans from CI. Record the image versions, database revision, and deploy procedure. Resolve findings that affect the release profile before promotion.

## Phase 4. Release gates and rollout

| Gate | Evidence required |
|---|---|
| All 12 findings | Regression checks pass, with native PostgreSQL for the migration and label limits and a real browser for import, recovery, docs, and PNG export. |
| Compatibility | Empty and populated migrations pass. Existing workspace graph, evidence, share expiry, and archive v1 fixtures work. SQLite development remains usable. |
| Integrated workflows | In staging, upload TXT, headerless CSV, DOCX, Markdown, an image, and a scanned PDF. Verify graph, search, comparison, citation, graph edit and undo, JSON and PNG export, archive round-trip, shared link expiry, refresh, deletion, and mobile layout. |
| Failure and restart | Recover from an interrupted upload response, worker restart, temporary database outage, failed unlink, and temporary share fetch failure. Check for duplicate documents or stale graph publication. |
| Capacity | Exercise the configured workspace limits and a representative long PDF, with concurrent uploads and analysis. Record p95 timings, queue age, memory, and disk use. Use an initial p95 regression budget of 20% against the same-machine baseline and require zero unexpected failures in the deterministic workflow suite. Set and document absolute queue and latency targets for the supported staging workload before promotion. |
| Operational readiness | Readiness and alerts behave correctly. Restore or recovery procedure is rehearsed. Rollback succeeds with current schema and supported live data. A maintainer records sign-off. |

1. Deploy the additive schema migration and candidate images in staging. Validate on a synthetic populated database and a fresh database. During rollout, confirm the previous app can run against the widened schema. Enable longer labels and version 2 writes only after the deployed API and frontends can handle them.
2. Run staging smoke tests and a sustained run covering multiple workspace lease, share expiry, and cleanup cycles. Record the results and retain the previous image versions and migration revision.
3. Release to a limited audience first. Check upload success, queue latency, exports, OCR, cleanup, and frontend API/origin configuration from the deployed URL before broad rollout.
4. Pause or revert on verified source loss, failed migrations, broken workspace access, sustained queue buildup, or correlated spikes in request failures. Revert the application images against the compatible expanded schema where possible. Keep the widened schema in place if narrowing it would drop new labels. If the previous release cannot safely read newly written data, disable affected writes and forward-fix, or use the rehearsed maintenance recovery procedure.
5. Promote after checks pass, watch metrics through the first day, and record the release evidence and outstanding operating limits in the deployment runbook.
