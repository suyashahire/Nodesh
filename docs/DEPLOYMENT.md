# Deploy Nodesh

## Free demo: Render API + Vercel frontend

The free Render service uses temporary SQLite and uploads. Data is lost when the
service restarts, redeploys, or spins down after inactivity. Cold starts can take
about a minute. New workspaces use the session leases described in the
[privacy notes](PRIVACY.md). Physical cleanup runs while the API is running.

### 1. Push the repository

Push the deployment changes to `main` at https://github.com/suyashahire/Nodesh.
Do not upload `.env`, local databases, or uploaded documents.

### 2. Deploy the API

Open https://dashboard.render.com/select-repo?type=blueprint and select Nodesh.
Render reads `render.yaml`; choose the Free plan. Enter `http://localhost:3000`
for `WEB_ORIGIN` initially, then replace it with the frontend origin in step 4.
No separate database is needed for this demo.

For manual Web Service setup:

| Setting | Value |
| --- | --- |
| Runtime | Docker |
| Docker context | Repository root |
| Dockerfile | `apps/api/Dockerfile` |
| Start command | Dockerfile default |
| Health check | `/readyz` |
| Plan | Free |
| `REQUIRE_OCR` | `1` |
| `DATABASE_URL` | `sqlite:////tmp/nodesh.db` |
| `UPLOADS_DIR` | `/tmp/nodesh-uploads` |
| `WEB_ORIGIN` | Actual frontend origin, no trailing slash |

Wait for Live, then open the actual API URL followed by `/healthz`.
Expected response: `{"status":"ok","service":"nodesh-api"}`.

### 3. Deploy the frontend

Open https://vercel.com/new and import Nodesh.

| Setting | Value |
| --- | --- |
| Framework | Next.js |
| Root directory | `apps/web` |
| Build/install commands | Framework defaults |
| `NEXT_PUBLIC_API_BASE_URL` | Actual Render URL, including `https://` |

### 4. Connect and verify

Set Render's `WEB_ORIGIN` to the actual Vercel origin and redeploy the API.
Trusted origins can be comma-separated; avoid `*` for the public deployment.
If the API URL changes, update the Vercel variable and rebuild the frontend.

Open the frontend, upload two small documents, and confirm automatic graph
analysis, concept summaries, relationship evidence, document comparison, refresh
and resume, and JSON/PNG exports. Verify that a refreshed tab displays its cached
graph while reconnecting and that a closed tab's workspace expires.

Workspace IDs grant access to their data. Do not share them or upload confidential
files to the public demo. Use the workspace deletion control when finished.

## Production deployment

Use the standalone production Compose file on a Docker host. Start with one API
replica so the worker, cleanup loop, and local upload volume have a common owner.
Terminate HTTPS at the host reverse proxy. The app ports bind to loopback and
PostgreSQL is reachable only from the Compose network. Configure the proxy's
trusted forwarding chain, request timeouts, and per-route limits for uploads,
analysis, and archive imports. Set body limits to accommodate upload multipart
overhead and the API's 64 MiB archive limit.

Set these values in a private environment file or the deployment secret store.

| Variable | Production value |
| --- | --- |
| `POSTGRES_PASSWORD` | Dedicated database password |
| `DATABASE_URL` | Complete `postgresql+psycopg` URL on host `db`, with credentials percent-encoded |
| `WEB_ORIGIN` | Exact external HTTPS web origin, without a trailing slash |
| `NEXT_PUBLIC_API_BASE_URL` | External HTTPS API origin compiled into the web image |
| `NODESH_RELEASE` | Candidate commit or release identifier used to tag both images |
| `ENABLE_API_DOCS` | `0` by default. Set to `1` to expose locally served Swagger assets. |

Keep the production host's PostgreSQL and upload volumes attached during replacement.
When moving from the previous Compose profile, map the existing volumes to the
standalone file or use a supported migration. Check which volume the API is about
to mount and ensure its root is writable by container UID 10001 before startup.
Avoid composing the production file with the development file.

```sh
docker compose --env-file .env.production -f compose.production.yaml config --quiet
docker compose --env-file .env.production -f compose.production.yaml build
docker compose --env-file .env.production -f compose.production.yaml up -d
```

The one-shot migration service must exit successfully before the API starts.
Check `/healthz` for process liveness and `/readyz` for database revision, writable
uploads, and required OCR executables. Run the staging gates in the
[production readiness plan](PRODUCTION_READINESS_PLAN.md) before public rollout.
Verify graph and archive workflows from the public web origin and exercise OCR
with both an image and scanned PDF.

### Observe and recover

- Capture readiness and HTTP error rates, p95 route timing, and database and
  upload-volume free space. Application request logs group by route template and
  include a generated request ID. Keep reverse-proxy logs free of workspace IDs,
  share tokens, query strings, filenames, and request bodies.
- Alert on growing analysis queues, repeated worker failure, or persistent
  cleanup backlog. The production sweep logs queue depth, age of the oldest
  queued job, pending document cleanup, and available upload storage. Inspect
  queued jobs by age and the `document_cleanup` row count
  using an operator-only database account. Check worker logs, database availability,
  and disk volume permissions before restarting a stuck service.
- Set a retention policy before enabling database or volume backups that contain
  user documents. Restore into isolated staging first and verify expired or
  deleted sessions remain inaccessible before serving traffic.
- Retain previous image tags. If delivery fails, pause new traffic and switch
  to the previous compatible images. Keep the widened columns in place after
  longer labels are written. Rehearse this on a populated staging database
  and prefer a forward fix when the preceding API cannot read new data.
- Existing PDF passages and citations are preserved during release. To recover
  text omitted by the previous margin heuristic, upload the original PDF as a
  fresh document and inspect its new evidence before removing the earlier one.

## References

- https://render.com/docs/free
- https://render.com/docs/blueprint-spec
- https://vercel.com/docs/monorepos

The root Dockerfile and `app.py` are alternative backend entrypoints. Check current
Hugging Face account requirements before deploying there; the previous claim that
Gradio compute is always free was inaccurate.
