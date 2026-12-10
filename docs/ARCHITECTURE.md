# Architecture

Nodesh begins as a modular monolith: one repository and deployable API, with clearly bounded modules that can evolve independently when justified.

```text
apps/
  api/       FastAPI application and future domain modules
  web/       Next.js user interface
docs/        Product and architecture documentation
compose.yaml Local PostgreSQL only
```

## Milestone 0 scope

- FastAPI application with a versioned health contract.
- Next.js TypeScript application shell.
- PostgreSQL service for local development; persistence is deliberately not wired into the health endpoint.
- Shared environment-variable convention through `.env.example`.

No IDE-specific configuration or agent-specific behavior is required to work in this repository.

## Milestone 1: anonymous workspaces

The API owns a `workspaces` table in SQLite or PostgreSQL, managed through Alembic migrations. A randomly generated UUID grants access to an anonymous workspace.

New workspaces use tab session storage. Refresh can immediately display a cached snapshot of document metadata, concepts, and the graph while the API confirms the workspace. Successful uploads, analyses, merges, and deletions update that snapshot. A missing or expired workspace clears its snapshot and creates a new workspace. Existing workspaces keep their local storage and manual deletion behavior.

The API uses an expiring lease tied to a page instance. Refresh renews it with a new page ID, which protects the current page from a delayed close signal sent by the old page. Workspace mutations and expiry cleanup serialize on the workspace database row. The cleanup task removes expired data and retries failed file removals.

## Milestone 2: document ingestion

Documents belong to one workspace and are stored on the local filesystem under a server-generated UUID filename. The original user filename is metadata only and is never used as a storage path. The API accepts PDF, DOCX, UTF-8 text, Markdown, CSV, PNG, and JPEG. Pasted text uses the same upload path. Extraction runs before the workspace write lock. The API checks workspace lifetime and quotas again before storing the document record and its passages.

PDF extraction records total pages, processed pages, readable pages, and truncation. Each readable page has a persisted source passage. Text paragraphs retain line locations. Word passages retain heading paths, list membership, and table coordinates. CSV passages pair a logical record and its original cells with the spans used for graph evidence. Re-analysis adds locations to older documents when their originals are available.

OCR uses Tesseract for images and Poppler to rasterize selected scanned PDF pages. Time, pixel, and page limits bound each document. Parsed OCR excerpts carry normalized line boxes, and originals and OCR text follow the workspace retention policy.

## Milestone 3: topics and concepts

Nodesh uses a deterministic, English-language extractor. It removes common stop words, deduplicates phrase components, and ranks candidates with normalized token and phrase counts across passages and documents. Explicit expansions and Markdown headings add ranking signals.

Concepts are aggregated per workspace and linked to every source document that produced them. Re-running analysis replaces prior links for each document and recomputes the workspace aggregates, so the operation is idempotent. This creates a clean seam for richer NLP methods in later milestones without coupling the application to a specific model.

Approved merges are stored as workspace aliases. Per-document links keep the observed aliases, which lets relationship extraction and cited summaries match the wording used in each document. A document's explicit acronym definition takes precedence in that document. A workspace-wide definition is reused for an uppercase acronym when only one expansion is supported.

The topic overview uses the full graph, so changing the minimum edge strength leaves topic membership intact. Opening a topic reveals a list of its concepts for direct navigation.

## Milestone 4: relationship extraction and resolution

Typed relationships use the ordered source, target, and predicate as their identity. Undirected `co_occurs_with` edges use one canonical endpoint order. Opposite directions and distinct predicates retain separate edges. Each edge's evidence includes document occurrence counts and, when available, the passage that produced the inference.

PDF relationships are inferred within page boundaries. Their evidence can include a passage ID, page number, and character offsets into the original extracted page text. The inspector fetches that text on demand for highlighting and links to the PDF page. Initial checks suppress affirmative typed edges for common negated, modal, and conditional wording.

Analysis replaces evidence and recomputes graph scores in one transaction. PMI and NPMI measure how often the concepts occur together. The graph and relationship endpoints return the same scores. The browser's path finder follows typed arrows forward and can traverse co-occurrence edges in either direction.

## Background analysis

`POST /analyze/runs` queues analysis for the current workspace input revision. The API claims one run at a time per process with a renewable database lease. It computes source and corpus outputs outside the write transaction, then verifies the lease, input revision, graph revision, and workspace lifetime before committing. Duplicate requests for the same inputs and parameters share a run. Abandoned leases can be reclaimed, and each run has a bounded number of attempts.

The worker caches document profiles by extraction revision, parser version, and analysis engine version. Relationship observations can also be reused when the ranked concepts and their aliases and counts match. The worker recomputes workspace-wide concept and relationship scores before publication. Workers on different instances need access to the same uploaded files when backfilling source passages.
