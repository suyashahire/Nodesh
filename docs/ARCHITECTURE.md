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

Documents belong to one workspace and are stored on the local filesystem under a server-generated UUID filename. The original user filename is metadata only and is never used as a storage path. The API accepts PDF, DOCX, UTF-8 text, Markdown, and CSV files, extracts readable content synchronously, and persists it with document metadata. CSV edge lists and attribute tables can supply relationship candidates.

This milestone intentionally excludes OCR, semantic analysis, topic extraction, and external AI services. Scanned PDFs can be uploaded but may produce no text until a later OCR capability is introduced.

## Milestone 3: topics and concepts

Nodesh uses a deterministic, English-language extractor. It removes common stop words, ranks keywords and repeated two- and three-word phrases with TF-IDF, and deduplicates phrase components.

Concepts are aggregated per workspace and linked to every source document that produced them. Re-running analysis replaces prior links for each document and recomputes the workspace aggregates, so the operation is idempotent. This creates a clean seam for richer NLP methods in later milestones without coupling the application to a specific model.

## Milestone 4: relationship extraction and resolution

Typed relationships use the ordered source, target, and predicate as their identity. Undirected `co_occurs_with` edges use one canonical endpoint order. Opposite directions and distinct predicates retain separate edges. Each edge's evidence includes document occurrence counts and, when available, the passage that produced the inference.

Analysis replaces evidence and recomputes graph scores in one transaction. PMI and NPMI measure how often the concepts occur together. The graph and relationship endpoints return the same scores. The browser's path finder follows typed arrows forward and can traverse co-occurrence edges in either direction.
