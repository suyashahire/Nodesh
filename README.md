<div align="center">

# Nodesh

**An interactive map of the ideas in your documents.**

Add a few files, see what connects them, and follow a connection back to the passage it came from.

**[Open Nodesh →](https://nodesh.vercel.app/)**

</div>

[![Nodesh sample workspace showing two community garden PDFs and their knowledge graph](docs/images/Nodesh_image.png)](https://nodesh.vercel.app/)

## Start with two PDFs

Open Nodesh and choose **Try a sample workspace**. It loads a community garden’s water plan and field notes. Search for *rainwater storage* to see where it comes up, then open a connection to read the excerpt that supports it.

You can bring your own files too. Add PDFs, Word documents, plain text, Markdown, CSVs, PNGs, or JPEGs to the same workspace. You can also paste text directly. Analysis runs in the background, so you can keep exploring while another file is processed.

## Read, check, and connect

- **Get your bearings in a long document.** Browse the graph by topic, jump to a PDF bookmark or document heading, or use **Find text** when you remember a phrase but have lost the page.
- **Check what a connection is based on.** Read the supporting excerpt, open the original PDF page, or inspect the relevant paragraph, Word table cell, or CSV row. **Copy citation** keeps the excerpt and its source location together.
- **See how two documents relate.** Compare passages side by side to see where the files agree or differ. You can also enter a question to find relevant passages in both files.
- **Tidy up the graph as you go.** Rename a concept, split apart two meanings of the same term, correct a relationship label, or dismiss a connection. You can preview and undo those edits. You can also merge duplicate concepts.

## Save or share your work

| What you need | What to use |
| --- | --- |
| A summary to put in your notes | Download a Markdown reading brief with the citations you select. |
| A graph for a presentation or another tool | Export a PNG or download the graph as JSON. |
| A workspace you can pick up again | Download an editable archive. It keeps the graph, extracted text, citations, and edits. Keep the original files separately. |
| A quick look for someone else | Create a read-only snapshot with the excerpts you choose. You can revoke the link, and it expires within 30 minutes. |

## How it works

Nodesh does its own text extraction and ranking. It uses term frequency and TF-IDF to pick out concepts, co-occurrence scores and sentence patterns to connect them, and TextRank to choose excerpts for the inspector. It runs without an LLM or an AI API key.

Some connections come from ideas appearing together. Others come from wording such as “uses” or “part of.” The source passage gives you a way to judge how much the text supports each connection. Tesseract reads photos and selected pages in scanned PDFs. The workspace shows when extraction only covered part of a document.

The web app is built with **Next.js, React, and TypeScript**. A **FastAPI** backend handles extraction, background analysis, and storage with **SQLite or PostgreSQL**. See the [architecture notes](docs/ARCHITECTURE.md) and [extraction benchmark](apps/api/benchmarks/run.py).

## What happens to your files

You can start without an account. The hosted demo sends uploads to the Nodesh server for processing and keeps them in a temporary workspace. New workspaces expire within about two minutes if the server receives the tab-close signal, or 30 minutes after the last renewal. **Delete workspace** ends access immediately and starts cleanup.

The demo accepts up to 25 files, with a 10 MiB limit per file. The free backend may take a moment to wake up after inactivity. Export anything you want to keep. See the [privacy notes](docs/PRIVACY.md) for retention and sharing details.

---

Built by [Suyash Ahire](https://github.com/suyashahire).
