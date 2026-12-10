"use client";

import { useState, type FormEvent } from "react";
import Link from "next/link";

import { importArchive } from "../../lib/portability";
import { WORKSPACE_STORAGE_KEY } from "../../lib/workspace";

export default function WorkspaceImportPage() {
  const [file, setFile] = useState<File | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function openArchive(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!file || busy) return;
    setError("");
    setBusy(true);
    try {
      const api = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";
      const workspace = await importArchive(api, file);
      window.sessionStorage.setItem(WORKSPACE_STORAGE_KEY, workspace.id);
      window.location.replace("/");
    } catch (error) {
      setError(error instanceof Error ? error.message : "Could not open the archive.");
      setBusy(false);
    }
  }

  return (
    <main className="workspace-loading-state">
      <form className="document-tool-fields workspace-file-preview" onSubmit={openArchive}>
        <Link href="/">Nodesh</Link>
        <h1>Open workspace archive</h1>
        <label>Workspace archive
          <input accept=".json,application/json" disabled={busy} required type="file"
            onChange={(event) => setFile(event.target.files?.[0] ?? null)} />
        </label>
        <button className="btn-primary-action" disabled={!file || busy} type="submit">
          {busy ? "Opening archive…" : "Open archive"}
        </button>
        {error && <p role="alert">{error}</p>}
      </form>
    </main>
  );
}
