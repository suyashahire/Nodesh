# Privacy and data lifecycle

Nodesh currently uses anonymous, browser-held workspace IDs. It does not implement accounts, analytics, or external AI calls.

## What is stored

- Source documents are stored in the configured `UPLOADS_DIR` under a server-generated workspace directory.
- SQLite or PostgreSQL stores workspace metadata, extracted text, concepts, relationships, and relationship evidence.
- The browser stores the anonymous workspace ID and a graph snapshot containing document metadata, concept labels and scores, graph edges, and available comparison results. The cache excludes original files, full extracted text, and evidence snippets.
- New workspaces use tab session storage. Workspaces created before automatic expiry keep their local storage cache and manual deletion behavior.

## Deletion

With a new workspace, refreshing the page can resume the same session. The page renews the workspace lease while it is running. A delivered tab-close signal shortens the lease to at most two minutes. The lease expires 30 minutes after the last successful renewal if the signal is lost. Clearing browser storage removes local references and the snapshot. Server-side expiry follows the lease.

The API blocks access after expiry. While the API runs, it checks for expired workspaces once a minute and removes their database records and uploaded files. Failed file removal is retried on a later pass.

**Delete workspace** ends access immediately and attempts to delete the records and files during the request. The browser clears its cached workspace data.

## Current limitations

This is a development-stage privacy posture. Before handling sensitive or regulated data in production, add authentication, retention policies, encrypted backups, access logging, rate limits, and an operational incident process.
