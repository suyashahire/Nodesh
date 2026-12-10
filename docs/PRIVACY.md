# Privacy and data lifecycle

Nodesh currently uses anonymous, browser-held workspace IDs. It does not implement accounts, analytics, or external AI calls.

## What is stored

- Source documents are stored in the configured `UPLOADS_DIR` under a server-generated workspace directory.
- SQLite or PostgreSQL stores workspace metadata, extracted text, the passage search index, concepts, approved aliases, relationships, and relationship evidence. The search index expires with the source documents. Approved aliases belong to the workspace and persist across document re-analysis and removal.
- Background job records expire with the workspace. Cached analysis statistics and observations expire with their source documents.
- Graph edits and undo history expire with the workspace. Split assignments store offsets into source passages and expire when their source passages are deleted.
- Downloaded workspace archives contain extracted text, source locations, and graph edits. The local copy stays available after the server removes the workspace.
- A read-only link provides an immutable copy of the visible graph and the excerpts chosen in the share preview. It grants access to those excerpts and graph details to anyone with the link while the workspace and link are active. Links are revocable and expire after at most 30 minutes. The server removes expired snapshots.
- The browser stores the anonymous workspace ID and a graph snapshot containing document metadata, concept labels and scores, graph edges, and the concept overlap summary. Cited comparisons, question results, and passage search responses use `no-store` and stay outside the browser snapshot.
- New workspaces use tab session storage. Workspaces created before automatic expiry keep their local storage cache and manual deletion behavior.

## Deletion

With a new workspace, refreshing the page can resume the same session. The page renews the workspace lease while it is running. A delivered tab-close signal shortens the lease to at most two minutes. The lease expires 30 minutes after the last successful renewal if the signal is lost. Clearing browser storage removes local references and the snapshot. Server-side expiry follows the lease.

The API blocks access after expiry. While the API runs, it checks for expired workspaces once a minute and removes their database records and uploaded files. Failed file removal is retried on a later pass.

**Delete workspace** ends access immediately and attempts to delete the records and files during the request. The browser clears its cached workspace data.

## Current limitations

This is a development-stage privacy posture. Before handling sensitive or regulated data in production, add authentication, retention policies, encrypted backups, access logging, rate limits, and an operational incident process.
