# Nodesh engine upgrade plan

Nodesh helps users understand a long document, verify what it says, and see how it connects to other documents. A 70-page PDF should be a normal workflow. Adding a second document should show what it contributes while the first graph stays available. A sample workspace should make that workflow easy to try, and users should be able to take their work with them when the session ends.

Nodesh keeps its single-page workspace, anonymous sessions, and automatic expiry. The default pipeline runs locally or on the existing backend without a paid model API. SQLite remains the single-instance option and PostgreSQL supports deployments that need several workers.

## Phase map

| Phase | Work | Status in the working tree | Release gate |
| --- | --- | --- | --- |
| 0 | Benchmark and quality baseline | Starter benchmark implemented | A held-out, mixed-format corpus measures concept quality, evidence accuracy, coverage, and cost |
| 1 | PDF provenance, citations, relationship safeguards, and sample workspace | Sample walkthrough implemented. Real-PDF browser and quality checks pending | A user can open a sample, verify and copy cited evidence, and see coverage for a long real PDF |
| 2 | Concept identity and exploration | Core implemented | Approved merges survive re-analysis, aliases resolve conservatively, and topics open into concepts and evidence |
| 3 | Passage search | Implemented. Live PostgreSQL and browser checks pending | Searches find and highlight the right passages across files, with document filtering and workspace isolation |
| 4 | Evidence-based comparison and cross-document questions | Core implemented. Held-out comparison quality and live checks pending | A user can see what an upload changed and find comparable claims with citations, including by asking a question |
| 5 | Incremental background analysis | Implemented and verified on SQLite. Live PostgreSQL and browser checks pending | Uploads reuse existing document work, retries are safe, and stale jobs cannot publish deleted data |
| 6 | Format coverage, section navigation, and OCR | Core implemented. Live OCR, PDF layout quality, and browser checks pending | An outline focuses the graph, citations open precise locations, and scans and photographed notes report OCR coverage |
| 7 | Graph editing and disambiguation | Implemented with API and UI tests. Live browser and PostgreSQL checks pending | User edits remain durable and undoable, and ambiguous concepts can be separated |
| 8 | Keyboard and mobile access, performance, rollout, and optional models | Local release candidate verified. Full browser journey, native PostgreSQL, expanded quality gates, and hosted rollout pending | Browser, migration, quality, latency, and expiry checks pass on the release candidate |
| 9 | Reading briefs, portable workspaces, and read-only sharing | Implemented. Archive and sharing verified through the API and component tests | Users can export cited work, reopen an archive, or preview and share a read-only snapshot |

| Product area | Phases |
| --- | --- |
| Trust the graph | 0 for benchmarks, 1 and 6 for evidence and citations, 7 for corrections |
| Explore long documents | 2 for topics, 3 for passage search, 5 for progress and recovery, 6 for section navigation and formats |
| Connect multiple documents | 2 and 7 for alias review, 4 for comparison and questions, 5 for revision-based upload changes |
| Try Nodesh and take work with you | 1 for the sample workspace, 8 for keyboard and mobile access, 9 for export, reopening, and sharing |

## Phase 0 — Benchmark and quality baseline

The starter benchmark in [apps/api/benchmarks](../apps/api/benchmarks) exercises seven synthetic cases, including a 70-page PDF with evidence on page 64, negation, technical names, and an explicitly defined acronym. It verifies page coverage and the exact stored highlight, and exits with a failing status if a labeled check regresses. Measure production accuracy and latency on the expanded corpus.

1. Build a 25–30 document evaluation corpus from public and synthetic material. Include two long text PDFs, a two-column PDF, a mixed text-and-scan PDF, structured and unstructured DOCX files, Markdown notes, and CSV files with explicit edges and ordinary attribute tables.
2. Build at least six multi-document cases. Include shared terminology, different terms for the same concept, ambiguous acronyms, contradictory wording with different scope, and genuine differences under comparable conditions.
3. Label important concepts, acceptable aliases, directed relationships, prohibited false positives, exact source locations, expected search results, and meaningful comparisons. Cover negation, speculation, reverse direction, boilerplate, duplicate mentions, and table headers.
4. Hold out whole documents and workspaces. Record the engine version, configuration, machine, and database for each run. Keep the quick benchmark in the normal verification suite and run the larger corpus before each phase ships.

| Measure | Initial gate |
| --- | --- |
| Displayed typed edges | At least 90% supported by the cited evidence on the held-out corpus |
| Citation accuracy | At least 95% of extractable citations land on the correct page, paragraph, or row. Every displayed highlight must match the stored offsets |
| Concept quality | Track relevance in the top ten and coverage of labeled core concepts. Require an improvement against the baseline without a material loss of coverage |
| Search | Track top-five retrieval on labeled queries and report phrase, acronym, and document-filter cases separately |
| Comparison | Require supporting citations on both sides for any potential disagreement. Test differing units, dates, cohorts, and definitions |
| Performance | Record warmed p50 and p95 for upload, search, analysis, and graph opening, plus peak worker memory. Set latency ceilings after profiling the real corpus on a fixed machine |

Report typed-edge coverage alongside precision to catch regressions caused by excessive filtering. Review failures by format and document length.

## Phase 1 — PDF provenance, relationship safeguards, and sample workspace

**Sample walkthrough implemented.** The passage migration stores readable PDF pages, coverage, and truncation. The inspector highlights the extracted quote, links to the original PDF page, and copies the filename, page, and excerpt. The empty workspace opens two authored PDFs with a graph built by the existing extractor. API tests verify the same relationship against both PDFs on page 2. Current defaults allow up to 100 pages and 300,000 extracted characters. Basic checks suppress some negated or conditional claims.

1. Verify the full flow with two real PDFs, including a 70-page file, in a browser. Check upload coverage, page navigation, excerpts spanning soft line breaks, and highlighting near Unicode characters.
2. Use stable passage identities based on document version and source location. Store raw text alongside normalized analysis text and retain the offset mapping. Highlight the passage in the original PDF viewer when the page coordinates can be verified. Use the PDF page link and the highlighted extracted quote when coordinates are unavailable.
3. Preserve relationship direction, polarity, and qualification at the evidence level. Keep reciprocal edges separate. Show the supporting passage and distinct-document count for each labeled connection. Distinguish support counts from evidence quality and statistical association. Treat co-occurrence as its own link type.
4. Lazily reprocess older PDFs when their originals are available. Preserve filename and legacy quotes when originals are missing. Expose unknown page locations as unavailable.
5. **Implemented.** Add **Copy citation** to source excerpts and relationship evidence. Reuse the same citation format for DOCX and pasted paragraphs, CSV rows and columns, and reading briefs as those features ship.
6. **Implemented.** Open a pre-analyzed sample from the empty state. Each sample starts in a fresh anonymous workspace with the usual lease and expiry. Users can explore a topic, open evidence, and copy a citation.

**Acceptance.** The long PDF reaches and cites content beyond page 50. The graph never displays an affirmative edge for a benchmarked negated claim. The original PDF links and supported highlights work in the browser. From the empty state, a user opens the sample with one click, follows a relationship to a source, and copies a complete citation. Existing graph APIs keep returning their current fields.

## Phase 2 — Concept identity, summaries, and topic exploration

**Implemented.** The current engine preserves technical spellings, gives Markdown headings more weight, and recognizes explicitly defined acronyms. User-approved aliases survive re-analysis and feed graph search and relationship matching. Concept summaries cite their excerpts, and topic expansion reveals navigable concepts.

1. Verify that entity, heading, and phrase ranking improves on long documents. Keep current lexical and TextRank paths as comparison baselines.
2. Separate stable concept identity from display labels. Keep confirmed aliases workspace-scoped and retain the original terms per document. A local definition takes precedence. Conflicting automatic definitions require context or user review.
3. Show possible aliases such as “retrieval-augmented generation” and “RAG” for review when they remain separate concepts. Let users confirm a merge once for the workspace. Test re-analysis, upload, document removal, and re-upload so approved identities survive changes in the active graph.
4. Prefer summary excerpts that add distinct information, carry evidence, and match a recognized concept or alias. Verify both the exact citation and the readable text in the inspector.
5. Start with a compact overview of the main topics on the real 70-page PDF. Expand a topic into its concepts and supporting evidence. Retain stable topic membership when the user adjusts an edge-strength filter. Add section-based topic ordering once section extraction is available in Phase 6.

**Acceptance.** Existing tests for technical names, aliases, cited summaries, and topic navigation pass. Held-out concept quality meets Phase 0 gates. Approvals already recorded in the alias model survive rebuilds. Earlier merges made before alias persistence can only be restored when their original mappings are available.

## Phase 3 — Passage search

**Goal.** Find an exact passage across a workspace and open its evidence or related graph concepts.

**Implemented.** A portable database index stores tokens for overlapping chunks. Search orders literal phrases, approved alias phrases, then other term matches. **Find text** shows highlighted excerpts, file filters, PDF links, and available graph concepts. Uploads update the index in the same transaction as extraction. Existing documents are indexed on their first search, and database cascades remove their index entries on deletion or workspace cleanup. SQLite tests and the starter benchmark cover the page 64 search case. Live PostgreSQL, browser, and held-out retrieval quality checks remain open.

1. Add a workspace-scoped search service over PDF passages and bounded text chunks derived from existing TXT, Markdown, DOCX, and CSV extraction. Preserve the parent source location so a result has a stable highlight. Until Phase 6 adds source-specific locators, show the filename and extracted text for formats with coarse locations.
2. Add a compact index over normalized tokens, phrases, document IDs, and resolved aliases. Use database-native indexing behind a common interface where available, with a bounded fallback for supported local installations. Rank exact phrases ahead of scattered term matches. Use term frequency, coverage, and verified alias expansion as secondary signals, with deterministic tie-breaking.
3. Add `GET /api/v1/workspaces/{workspace_id}/search` with query, document filters, and a paginated result. Return document ID, passage ID or text-chunk locator, quote, match offsets, and any known concept IDs.
4. Add a search mode in the existing workspace. Debounce requests, ignore outdated responses, support keyboard navigation, and show source previews and graph jumps. Keep raw excerpts out of the persistent browser cache.
5. Update or remove index entries when a document is added, reprocessed, deleted, or expired. Give older files a lazy indexing path. Keep search and evidence access bound to the active workspace.

**Acceptance.** An exact phrase finds the correct page in a 70-page PDF. A query using an approved alias finds its original wording. Duplicate filenames remain distinguishable. Filters, punctuation, Unicode, empty results, deletion, and expiry behave consistently across SQLite and PostgreSQL. A workspace cannot return another workspace's text or highlights.

## Phase 4 — Evidence-based document comparison and questions

**Goal.** Explain which concepts, relationships, and evidence each document contributes.

**Implemented.** The workspace shows what changed after an upload and compares two selected files. The cited comparison API accepts two to four files with optional concept, relationship, and predicate filters. It aligns explicit English-language relationship and measurement sentences, applies approved aliases, and preserves the original wording and PDF links. Matched claims are checked against stated scope, units, polarity, and hedges. Questions return extractive evidence grouped by document. The initial alignment rules use scope written in the claim sentence. Evaluating indirect claims and retrieval quality on held-out documents remains open, along with live browser and PostgreSQL checks.

1. Keep the existing overlap summary and use resolved concept IDs as the comparison keys. Add evidence queries for a selected concept or relationship.
2. After an upload is analyzed, show **What changed with this upload**. Highlight new concepts, new relationships, and new evidence for existing ideas. Compare with the graph immediately before the upload. Start with the current analysis flow and use published graph revisions once Phase 5 is available.
3. Define claim alignment using the subject, predicate, object or metric, polarity, and relevant context. Compare units, timeframes, populations, and definitions where present. Put unmatched but relevant passages in a related-evidence view.
4. Present source excerpts side by side, with both citations visible. Surface agreement, differences, or qualifications when the passages address the same claim in comparable contexts. Keep hedges and scope in the display.
5. Add a bounded comparison API for selected document IDs and optional concept or predicate filters. Reuse Phase 3 passage ranking and navigation.
6. Add **Ask across documents**. For a question such as “Where do these papers disagree on evaluation?”, retrieve and rank passages with citations and group relevant evidence by document. Reuse the claim alignment rules to offer paired evidence. Evaluate generated answers in Phase 8 once the retrieval experience can be measured.

**Acceptance.** A new upload highlights what changed. Users can ask where selected papers differ, open ranked cited excerpts, and verify the finding in both sources. Values from different years or cohorts appear as related evidence with their distinct contexts.

## Phase 5 — Incremental background analysis

**Goal.** Keep the current graph usable while the engine processes new or edited data.

**Implemented.** The workspace submits durable jobs and polls their stage. Each API process runs one worker. It reuses versioned document profiles and relationship observations, stages graph changes outside the publication transaction, and commits them only if the lease and workspace revisions still match. The last graph remains usable while the job runs. Users can cancel an active run or retry a failed one. An interrupted process can resume the job as a new attempt after its lease expires. The synchronous analysis endpoint remains available. SQLite checks cover concurrent claiming, a populated migration, cache reuse, and stale publication after deletion, merge, cancellation, and expiry.

1. Add a monotonic workspace input revision and an `AnalysisRun` record for the input revision, engine version, state, stage progress, attempts, timing, and failures. Add a published graph revision pointer.
2. Save reusable document-local outputs keyed by document version, parser version, and extractor version. Reuse passages, mentions, and candidate relationship observations when a second document is added. Recompute workspace-level ranking and aggregation as the corpus changes.
3. Create a database-backed job flow with atomic claiming, lease recovery, retry bounds, cancellation, and duplicate-request coalescing. Start with a bounded worker and scale after profiling. Ensure workers can read the same uploads as the API.
4. Process expensive work outside long database write transactions. Stage the results and publish them together only when the workspace is active and its input revision still matches. Increment the revision on document or concept edits. Invalidate access to deleted sources immediately.
5. Preserve the synchronous `/analyze` contract for current callers while adding asynchronous submission and status endpoints. Move the frontend to the new flow once both paths agree. Show queued, processing, complete, and retry states while retaining the last usable graph.
6. Delete jobs, search entries, passages, and staged results when their workspace expires. An expired workspace cannot be revived by a worker or an automatic retry.

**Acceptance.** Adding a second document does not parse the first one again. A worker restart safely resumes or retries. Duplicate submissions produce one published revision. Delete, edit, cancel, and expiry races cannot restore obsolete graph nodes or passages.

## Phase 6 — Richer formats and OCR

**Implemented.** Paste text through the document upload workflow. Citations open TXT and Markdown paragraphs by line, Word paragraphs and table cells by heading path, and original CSV records with their supporting columns. The outline uses Markdown headings, Word headings, and PDF bookmarks to focus the graph on a section. PDF extraction handles common two-column layouts, aligned numeric tables, and recurring headers and footers. Local OCR uses Tesseract for PNG and JPEG images and Poppler to render selected PDF pages with sparse native text. It records normalized line boxes and reports OCR and unreadable coverage. Docker includes both binaries. Parser, citation, and OCR integration tests exercise synthetic documents, including fixture output from the OCR commands. Live OCR quality and real PDF layout checks remain open.

1. Add pasted text as a source using the existing upload and workspace lifecycle. Preserve paragraph and line locations for pasted text, TXT, and Markdown. Open pasted excerpts directly at the supporting paragraph.
2. Traverse DOCX headings, paragraphs, lists, and tables in document order. Open the cited heading path, paragraph, or table cell in the source viewer. Use section metadata to group related concepts by source section.
3. Preserve CSV logical row and column locations, including quoted multiline fields. Keep explicit source/predicate/target rows as structured edges. Open the original row and highlight the supporting columns. Record numeric values and units where they are part of the evidence.
4. Improve PDF reading order for columns, repeated headers, tables, and footnotes. Persist section and page information separately so both can be navigated.
5. Run local OCR on scanned PDF pages without usable native text and on uploaded images such as photographed notes. Preserve PDF page references and image coordinates when available. Show readable, OCR-processed, and unreadable coverage. Bound processing time and image size, and keep OCR results inside the workspace lifecycle.
6. Add a document outline to the workspace. Selecting a chapter or section focuses the graph on concepts or connections with evidence there. Let users copy citations with the new paragraph, section, row, and column locators.

**Acceptance.** The correct CSV record, DOCX cell, and pasted paragraph open from citations. Selecting an outline section focuses the graph on that section. A mixed PDF uses native text on readable pages and OCR on selected scanned pages. A photographed note can enter the same workflow. Partial coverage is visible, and unusually expensive documents fail or pause with a useful status.

## Phase 7 — Graph editing and disambiguation

The concept and relationship inspectors offer an edit preview with affected document and connection counts. Undo restores edits in reverse order within the workspace. A split records all matching mentions in the selected source passages under a new concept ID. Unassigned passages and new documents use the original concept until a user assigns them. Rename, hide, dismiss, and predicate correction update the graph projection. Splits and their undo rebuild concept and relationship analysis so citations stay attached to the right sense.

1. Store rename, hide, split, dismiss, and relationship corrections as explicit workspace edits, extending the existing approved-alias behavior. Keep display labels independent of stable IDs.
2. Add a mention-level mapping to distinguish senses that share a normalized term. Start with explicit context or user confirmation, such as **Java the language** and **Java the island**. Keep ambiguous mentions inspectable.
3. Store enough information to preview and undo edits. Reassign selected mentions and their evidence during splits. Reject stale edits using the workspace revision so later actions are not accidentally overwritten.
4. Rebuild only affected outputs where practical. Apply the same edit state to search, comparison, summaries, and the graph.
5. Start the UI with rename and hide, then add split, relationship correction, and undo. Explain consequences using a preview of impacted concepts and evidence.

**Acceptance.** Edits survive re-analysis and adding a file. Undo restores the affected graph and source links. An ambiguous term can appear as separate concepts, and documents with different meanings do not falsely inflate overlap.

## Phase 8 — Keyboard and mobile access, performance, rollout, and optional models

Keyboard navigation uses one tab stop for the graph. Arrow keys move among nodes and connections, Enter opens the inspector, and Escape returns focus to the selected item. The mobile toolbar wraps, and the document drawer moves focus into its controls. The browser computes clusters once per graph and runs force placement and connection scoring in a worker for graphs with at least 100 concepts. Document comparison now reads concept observations in one query.

The local production build processed all 44 pages of the [NASA Plant Science guide](https://www.nasa.gov/science-research/for-researchers/a-researchers-guide-to-plant-science/) and a second PDF, then verified a search citation against the saved passage. Across 30 warmed HTTP reads per endpoint, p95 was 6.1 ms for the graph, 3.5 ms for document comparison, and 44.1 ms for passage search on that workspace. Before moving layout off-thread, the synthetic 400-concept graph took 449 ms for force placement and 128 ms for connection scoring. Six simultaneous workspaces passed upload, analysis, isolation, and deletion checks.

Populated migration and portability tests passed on SQLite and the PGlite PostgreSQL runtime. The native PostgreSQL 16 process could not initialize shared memory in the test environment. The browser disconnected during file upload. The starter benchmark remains the checked-in quality gate. The broader held-out evaluation and hosted rollout are still pending. The engine continues to use local extraction and ranking.

1. Profile CPU, memory, query time, and browser interaction across small and large workspaces. Batch graph reads, paginate large result sets, and compute topic membership once per published revision. Move layout work off the browser's main thread if profiling shows jank.
2. Test additive migrations against populated SQLite and PostgreSQL databases. Confirm a rolling release can read older records and that an interrupted backfill can resume. Keep old response fields stable and version cacheable search and graph shapes when needed.
3. Run the full browser journey with a real long PDF and multiple documents. Verify upload coverage, topic expansion, search highlighting, evidence comparison, job progress, edits, expiry, and deletion. Support moving between topics, results, graph nodes, and source passages by keyboard and touch. Check visible focus, focus return when a panel closes, and usable graph and source controls on narrow screens.
4. Test retention across originals, extracted passages, OCR output, indexes, staged analyses, graph revisions, and browser caches. Keep private text out of logs and telemetry. Test concurrent access from several workspaces and production resource caps.
5. Trial a compact local dependency parser or embedding model only for a measured failure, such as low relationship recall or weak passage retrieval. Compare against the same held-out fixtures. Test generated answers for **Ask across documents** only if they improve on ranked cited passages. Check claim-level citations and measure added latency and cost. Keep the lease, citation, and deletion rules identical.
6. Roll out on a small deployment first. Record failure rate, p95 latency, memory, and quality regression results. Keep a rollback path that can serve the last supported revision and preserve documents and user decisions.

**Acceptance.** The held-out quality gates pass, PostgreSQL and SQLite migrations pass with realistic data, and the live browser journey works. A user can go from an anonymous workspace to a reliable topic graph, find evidence across files, and understand what another document adds. The engine also passes restart, concurrent edit, cancellation, and expiry checks.

## Phase 9 — Reading briefs, portable workspaces, and read-only sharing

Nodesh already exports a graph as JSON or an image as PNG. This phase adds cited outputs and a way to carry an anonymous workspace forward.

**Workspace files** offers the reading brief, archive preview and download, archive reopening, and share management. A version 1 archive carries extracted passages, source locations, approved aliases, graph corrections, and active undo history. Imports give records fresh IDs and rebuild the passage index on demand. The original PDFs, images, and other uploaded files stay with the original workspace. A shared graph contains the visible graph plus the explicitly chosen excerpts. It remains available for up to 30 minutes while the workspace is active.

1. Export a **Markdown reading brief** with main topics, selected connections, and citations. Preserve the filename, source location, and supporting quote so the brief remains readable after expiry.
2. Export a versioned **workspace archive** with the graph, citations and supporting excerpts, and user edits. Preview the archive contents before export. Reopening the file creates a fresh anonymous workspace, restores the editable graph and saved citations, and remaps references to the imported workspace.
3. Let users explicitly create a **read-only graph snapshot**. Preview exactly which graph data and selected citations recipients can see. Give the snapshot its own revocable link and apply the anonymous workspace expiry rules. Start with graph data and user-selected excerpts as the shareable payload.
4. Run desktop, narrow-screen, and keyboard checks for export, import, preview, and read-only navigation as part of the release validation.

**Acceptance.** A reading brief preserves its source references offline. An exported workspace reopens with its graph, citations, and edits after the original expires. A read-only recipient sees the previewed snapshot and can explore it. Revocation or expiry ends access to the shared view.

## Implementation order and effort

| Next delivery | Estimated engineering time | Dependency |
| --- | --- | --- |
| PDF viewer verification, copy citation, and one-click sample | 2–3 days | Existing PDF evidence and starter benchmark |
| Passage search and real-document topic walkthrough | 3–5 days | Existing PDF passages, citations, and topic map |
| Side-by-side comparison and cited questions | 4–6 days | Search and resolved concept IDs |
| Incremental analysis and jobs | 6–9 days | Passage and comparison contracts |
| Richer formats and OCR | 6–10 days | Bounded background processing |
| Advanced graph edits and disambiguation | 4–6 days | Versioned analysis and mention evidence |
| Release validation and profiling | 4–6 days | Runs throughout the earlier phases and closes the rollout |
| Reading briefs, portable workspaces, and read-only sharing | 4–7 days | Stable citations, graph edits, and workspace expiry |

These are the original planning estimates for one developer. The phase map records current implementation and verification status.

The first public walkthrough combines the PDF source viewer, one-click sample workspace, and extraction benchmark. Then validate the expandable topic map on a real 70-page PDF and add passage search across two documents. Ship side-by-side comparison after users can reliably go from a topic or search result to the passage that supports it.
