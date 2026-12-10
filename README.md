<div align="center">

# Nodesh

### Converting your boring files into graphs.

Turn documents into an interactive knowledge graph. Explore the concepts, follow their connections, and trace them back to the source text.

**[Open Nodesh →](https://nodesh.vercel.app)** · [API docs](https://nodesh-api.onrender.com/docs) · [Deployment guide](docs/DEPLOYMENT.md)

No signup · No AI API keys · Statistical NLP

</div>

[![Nodesh workspace showing a document, its concept graph, and the source-text inspector](docs/images/nodesh-preview.png)](https://nodesh.vercel.app)

## From files to connections

Research papers, study notes, and project documents often describe related ideas in different places. Nodesh brings those ideas into one map you can explore.

Upload a document, let the workspace analyze it, then select a concept to see its source sentences and neighbors. Add more files to discover shared concepts and compare what each document contributes.

Nodesh uses classical NLP and graph algorithms. It does not call an LLM, generate answers from a prompt, or require a model download.

## Explore the workspace

| Feature | What you can do |
| --- | --- |
| **Multiple documents** | Add PDF, DOCX, TXT, Markdown, CSV, PNG, and JPEG files or paste text into the same anonymous workspace. |
| **Interactive graph** | Switch between organic and concentric layouts; pan, zoom, and drag concepts. |
| **Concept inspector** | Read extractive summaries, occurrence counts, source filenames, and connected concepts. |
| **Relationship evidence** | Open an original PDF page, text paragraph, Word table cell, or CSV row from the inspector and copy a citation with its location. |
| **Document outline** | Focus the graph on a Markdown or Word heading or a PDF bookmark. |
| **Local OCR** | Read PNG or JPEG notes and selected scanned PDF pages, with coverage shown per document. |
| **Topics and bridges** | Expand a topic to browse and open its concepts. Highlight ideas that connect different parts of the graph. |
| **Connection paths** | Find the shortest path by following directed edges forward and co-occurrence links either way. Inspect the evidence along the way. |
| **Document comparison** | Compare two files side by side, inspect cited agreements and differences, and ask a question to retrieve passages from each file. Concept overlap is available in the same panel. |
| **Upload changes** | See which concepts and relationships a file added and which existing ones gained evidence. |
| **Background analysis** | Keep exploring the current graph during analysis. Check progress, cancel a run, or retry a failure. |
| **Manual merging** | Review likely aliases and merge duplicate concepts. Approved merges survive re-analysis for the life of the workspace. |
| **Search and filters** | Find concepts, focus on a document, adjust connection strength, and control label density. |
| **Passage search** | Use **Find text** to search across documents, filter by file, and jump from a highlighted passage to the PDF page or a related graph concept. |
| **Exports** | Download the graph as JSON or export an image as PNG. |
| **Mobile layout** | Open documents on demand, use touch zoom controls, and inspect concepts in a bottom sheet. |

## Try it

Choose **Try a sample workspace** on the empty graph to explore connections across two preloaded PDFs.

1. Open **[nodesh.vercel.app](https://nodesh.vercel.app)**. A workspace is created automatically.
2. Choose **Add document** and upload a supported file. Analysis runs automatically.
3. Select a node to inspect its concept, or a connection to read its evidence.
4. Add another document to explore overlaps and connections across files.

> **Free demo:** the API may take about a minute to wake after inactivity. Its database and uploaded files are temporary and can disappear when the backend sleeps, restarts, or redeploys. Use non-sensitive sample documents and export anything you want to keep.

## How it works

### 1. Extract readable text

The API validates uploads and reads their text with `pypdf`, `python-docx`, or the text-file reader. Original files and extracted text belong to the workspace.

### 2. Identify concepts

The extractor identifies keywords and phrases, preserves spellings such as `C++` and `Node.js`, and boosts terms in Markdown headings. It ranks concepts using term frequency and exact phrase frequency across passages and documents. An explicitly defined acronym can resolve to its expanded concept. Conflicting definitions stay separate across documents.

### 3. Build connections

Concepts appearing near one another become relationship candidates. PMI and normalized PMI measure their statistical association. The analysis prunes negatively associated co-occurrences when there are enough context blocks. Sentence patterns can produce directed relationships such as `uses`, `built_with`, or `part_of`. A pair of concepts can have multiple relationships when the documents support different types or directions.

### 4. Surface evidence

TextRank ranks sentences that mention the concept or an observed alias. Concept summaries cite each excerpt, and PDF excerpts link to their source pages. Relationship inspectors show the passage that supported each relationship.

### 5. Make the graph explorable

The frontend renders the graph in SVG. It uses force-directed or concentric layouts, weighted label propagation for topic groups, betweenness centrality for bridge concepts, and breadth-first search for connection paths.

**Interpretation matters:** co-occurrence and predicate labels are heuristic signals, not verified semantic facts. The graph can contain disconnected components. Source evidence remains available so you can judge the connections yourself.

## Technology

| Layer | Stack |
| --- | --- |
| Web application | Next.js 15, React 19, TypeScript |
| Graph interface | SVG, custom layout and graph algorithms |
| API | FastAPI, Python 3.11+ |
| Text extraction | pypdf, python-docx |
| Persistence | SQLAlchemy, Alembic; SQLite or PostgreSQL |
| Tests | pytest, Vitest, jsdom |
| Live deployment | Vercel frontend, Render API |

```text
apps/
  api/
    src/nodesh_api/
      routers/       HTTP endpoints
      services/      Extraction, analysis, graph, and comparison logic
      models/        Database models
      schemas/       Request and response contracts
    migrations/      Alembic migrations
    tests/           Backend tests
  web/
    app/             Workspace, graph interface, and styles
    lib/             Typed API clients and graph utilities
docs/                Architecture, privacy, and deployment notes
```

## Run locally

You need **Python 3.11+**, **Node.js 20+**, and npm. SQLite is enough to get started; Docker is optional.

### Backend

From the repository root:

```sh
git clone https://github.com/suyashahire/Nodesh.git
cd Nodesh

python3 -m venv .venv
source .venv/bin/activate
pip install -e './apps/api[dev]'

export DATABASE_URL="sqlite:///$(pwd)/nodesh.db"
export UPLOADS_DIR="$(pwd)/uploads"
export WEB_ORIGIN="http://localhost:3000"

alembic -c apps/api/alembic.ini upgrade head
uvicorn nodesh_api.main:app --host 0.0.0.0 --port 8000 --reload
```

API documentation: **[localhost:8000/docs](http://localhost:8000/docs)**.

Local OCR uses `tesseract` with English language data and `pdftoppm` for scanned PDF pages. Both are included in the Docker images. Python-only installations can provide the binaries on `PATH`. The workspace reports unavailable OCR when the binaries are missing.

### Frontend

Open a second terminal in the repository root:

```sh
npm ci
NEXT_PUBLIC_API_BASE_URL=http://localhost:8000 npm run dev:web
```

Open **[localhost:3000](http://localhost:3000)**.

For PostgreSQL and Docker deployment, see the [deployment guide](docs/DEPLOYMENT.md) and [environment example](.env.example).

Use **Workspace files** to download a Markdown brief with selected citations, save an editable workspace archive, or preview a read-only link. Archives reopen as fresh anonymous workspaces with extracted passages, citations, and graph edits. Original uploaded files stay in the source workspace. Shared links expire after 30 minutes or when the source workspace expires, whichever comes first, and can be revoked early.

## Checks

Run from the repository root with the Python virtual environment activated:

```sh
# Backend unit and API tests
python -m pytest apps/api/tests -q

# Frontend component and utility tests
npm run test:web

# TypeScript
npx tsc -p apps/web/tsconfig.json --noEmit

# Production frontend build
npm run build:web

# Starter engine benchmark against a disposable database
(cd apps/api && python -m benchmarks.run)
```

## Privacy and current limits

**The hosted app processes documents on the server.** It makes no external AI calls, but uploads and extracted text are sent to the Nodesh API. Running both services locally keeps that processing on your own machine.

- No account is required. The tab stores a random workspace ID and a snapshot of document metadata, concepts, and the graph. A refresh can show the cached graph while reconnecting. Anyone with the ID can access the active workspace.
- New workspaces expire about **2 minutes** after a delivered tab-close signal, or **30 minutes** after the last renewal if the signal is lost. The API removes expired records and files on its next cleanup pass while the service is running. Use **Delete workspace** for immediate removal.
- Workspaces created before session expiry was introduced keep their existing manual deletion behavior and browser-local cache.
- Default extraction limits are the first **100 PDF pages** and **300,000 characters** per document. The workspace shows how many PDF pages were processed and labels partial extraction.
- Default OCR limits are **8 scanned pages** per PDF, **45 seconds** per document, and **20 million pixels** per image. The workspace reports native text, OCR results, and unreadable pages when OCR is needed.
- Uploads are limited to **10 MiB per file** and **25 files per workspace**.
- Concept extraction is an English-oriented heuristic baseline. Technical punctuation, word variants, and document formatting can affect results.

Upload safeguards include file-signature checks, DOCX decompression limits, a 250-sentence TextRank cap, and in-process request rate limiting. See the [privacy notes](docs/PRIVACY.md) for more context.

---

Built by **[Suyash Ahire](https://github.com/suyashahire)**.
