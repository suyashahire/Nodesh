"use client";

import React, { useEffect, useRef, useState } from "react";

import { compareEvidence, type ComparisonEvidence, type ComparisonPair } from "../lib/comparison";
import type { ConceptExcerpt, WorkspaceConcept } from "../lib/concepts";
import type { StoredDocument, WorkspaceDocumentComparison } from "../lib/documents";
import type { KnowledgeGraph } from "../lib/graph";
import { formatPredicate } from "../lib/relationships";
import { RelationshipSource } from "./relationship-source";

const FINDING_LABELS: Record<ComparisonPair["kind"], string> = {
  agreement: "Agreement", difference: "Difference", qualification: "Qualification", related: "Related evidence",
};

function ConceptOverlap({ overview }: { overview: WorkspaceDocumentComparison }) {
  return (
    <details className="comparison-overlap-details">
      <summary>Concept overlap</summary>
      {overview.pairwise_overlap?.length > 0 && (
        <section className="comparison-section">
          <h4>Document Pair Similarity (Jaccard Overlap)</h4>
          <div className="overlap-cards">
            {overview.pairwise_overlap.map((pair) => (
              <div className="overlap-card" key={`${pair.doc_a_id}/${pair.doc_b_id}`}>
                <div className="overlap-card-title">
                  <span>{pair.doc_a_name} ↔ {pair.doc_b_name}</span>
                  <span className="overlap-jaccard">{Math.round(pair.jaccard_similarity * 100)}% match</span>
                </div>
                <span className="overlap-shared-list">
                  {pair.shared_concept_count} shared {pair.shared_concept_count === 1 ? "concept" : "concepts"}
                  {pair.shared_concepts.length > 0 && ` · ${pair.shared_concepts.slice(0, 4).join(", ")}`}
                  {pair.shared_concepts.length > 4 && "…"}
                </span>
              </div>
            ))}
          </div>
        </section>
      )}
      <section className="comparison-section">
        <h4>Shared Concepts Across Documents ({overview.shared_concepts?.length ?? 0})</h4>
        <div className="shared-concept-tags">
          {overview.shared_concepts?.map((concept) => (
            <span className="shared-concept-tag" key={concept.id} title={`Appears in ${concept.document_names.join(", ")}`}>
              {concept.name} <small>({concept.document_count} docs)</small>
            </span>
          ))}
          {!overview.shared_concepts?.length && <p className="document-empty">No shared concepts found across documents yet.</p>}
        </div>
      </section>
      {overview.documents?.length > 0 && (
        <section className="comparison-section">
          <h4>Distinct Concepts by Document</h4>
          <div className="overlap-cards">
            {overview.documents.map((document) => (
              <div className="doc-breakdown-card" key={document.document_id}>
                <span className="doc-breakdown-title">{document.filename}</span>
                <small className="mention-stat">{document.total_concepts} total concepts · {document.unique_concept_count} unique</small>
                <div className="shared-concept-tags">
                  {document.unique_concepts.map((name) => <span className="unique-tag" key={name}>{name}</span>)}
                </div>
              </div>
            ))}
          </div>
        </section>
      )}
    </details>
  );
}

function CitedExcerpt({ excerpt, filename, apiBaseUrl, workspaceId }: {
  excerpt: ConceptExcerpt;
  filename: string;
  apiBaseUrl: string;
  workspaceId: string;
}) {
  return (
    <div className="evidence-card">
      <span className="doc-source-tag">
        {filename}{excerpt.page_number != null ? ` · Page ${excerpt.page_number}` : " · Extracted text"}
      </span>
      <blockquote className="passage-result-quote">{excerpt.quote}</blockquote>
      <RelationshipSource apiBaseUrl={apiBaseUrl} workspaceId={workspaceId} quote={excerpt.quote} evidence={excerpt} />
    </div>
  );
}

export function ComparisonDialog({ apiBaseUrl, workspaceId, documents, overview, concepts, graph, relationshipId, onClose }: {
  apiBaseUrl: string;
  workspaceId: string;
  documents: StoredDocument[];
  overview: WorkspaceDocumentComparison | null;
  concepts: WorkspaceConcept[];
  graph: KnowledgeGraph | null;
  relationshipId?: string;
  onClose: () => void;
}) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [left, setLeft] = useState(documents[0].id);
  const [right, setRight] = useState(documents[1].id);
  const [conceptId, setConceptId] = useState("");
  const [predicate, setPredicate] = useState("");
  const [question, setQuestion] = useState("");
  const [askedQuestion, setAskedQuestion] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<{ key: string; evidence: ComparisonEvidence | null } | null>(null);
  const requestKey = JSON.stringify([apiBaseUrl, workspaceId, left, right, conceptId, predicate, askedQuestion, relationshipId, attempt]);
  const current = result?.key === requestKey ? result : null;

  useEffect(() => {
    const dialog = dialogRef.current;
    const previousFocus = document.activeElement;
    if (dialog?.showModal) dialog.showModal();
    else dialog?.setAttribute("open", "");
    dialog?.querySelector("select")?.focus();
    return () => {
      dialog?.close?.();
      if (previousFocus instanceof HTMLElement) previousFocus.focus();
    };
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    const request = { documentIds: [left, right], question: askedQuestion, conceptId, predicate, relationshipId };
    compareEvidence(apiBaseUrl, workspaceId, request, controller.signal)
      .then((evidence) => {
        if (!controller.signal.aborted) setResult({ key: requestKey, evidence });
      })
      .catch(() => {
        if (!controller.signal.aborted) setResult({ key: requestKey, evidence: null });
      });
    return () => controller.abort();
  }, [apiBaseUrl, workspaceId, left, right, conceptId, predicate, askedQuestion, relationshipId, requestKey]);

  const filenames = new Map(documents.map((document) => {
    const duplicates = documents.filter((item) => item.original_filename === document.original_filename);
    return [document.id, document.original_filename + (duplicates.length > 1 ? ` (${duplicates.indexOf(document) + 1} of ${duplicates.length})` : "")];
  }));
  const predicates = Array.from(new Set(["reports", ...(graph?.edges.map((edge) => edge.relationship_type) ?? [])])).sort();
  const edge = graph?.edges.find((item) => item.id === relationshipId);
  const label = (id: string) => graph?.nodes.find((node) => node.id === id)?.label;
  const excerpts = (evidence: ConceptExcerpt) => (
    <CitedExcerpt excerpt={evidence} filename={filenames.get(evidence.document_id) ?? evidence.original_filename}
      apiBaseUrl={apiBaseUrl} workspaceId={workspaceId} />
  );

  return (
    <dialog aria-labelledby="comparison-title" className="comparison-modal passage-search-dialog evidence-comparison-dialog"
      onCancel={(event) => { event.preventDefault(); onClose(); }}
      onKeyDown={(event) => {
        event.stopPropagation();
        if (event.key === "Escape") {
          event.preventDefault();
          onClose();
        }
      }} ref={dialogRef}>
      <div className="comparison-modal-header">
        <h3 id="comparison-title">Document Comparison</h3>
        <button aria-label="Close document comparison" className="inspector-close" onClick={onClose} type="button">×</button>
      </div>
      <div className="comparison-modal-body">
        <div className="passage-search-fields comparison-fields">
          <label>First document
            <select value={left} onChange={(event) => setLeft(event.target.value)}>
              {documents.map((doc) => <option key={doc.id} value={doc.id} disabled={doc.id === right}>{filenames.get(doc.id)}</option>)}
            </select>
          </label>
          <label>Second document
            <select value={right} onChange={(event) => setRight(event.target.value)}>
              {documents.map((doc) => <option key={doc.id} value={doc.id} disabled={doc.id === left}>{filenames.get(doc.id)}</option>)}
            </select>
          </label>
          {edge ? (
            <p className="inspector-meta-line">Relationship · {label(edge.source)} {formatPredicate(edge.relationship_type)} {label(edge.target)}</p>
          ) : (
            <>
              <label>Concept
                <select value={conceptId} onChange={(event) => setConceptId(event.target.value)}>
                  <option value="">All concepts</option>
                  {concepts.map((concept) => <option key={concept.id} value={concept.id}>{concept.name}</option>)}
                </select>
              </label>
              <label>Relationship type
                <select value={predicate} onChange={(event) => setPredicate(event.target.value)}>
                  <option value="">All relationship types</option>
                  {predicates.map((item) => <option key={item} value={item}>{item === "reports" ? "Reported values" : formatPredicate(item)}</option>)}
                </select>
              </label>
            </>
          )}
        </div>
        <form className="comparison-question passage-search-fields" onSubmit={(event) => {
          event.preventDefault();
          setAskedQuestion(question.trim());
          setAttempt((value) => value + 1);
        }}>
          <label>Ask across documents
            <input type="search" maxLength={160} placeholder="Where do the papers differ on evaluation?"
              value={question} onChange={(event) => setQuestion(event.target.value)} />
          </label>
          <button className="btn-quiet-action" type="submit">{question.trim() ? "Find evidence" : "Compare evidence"}</button>
        </form>
        {!current && <p className="inspector-meta-line" role="status">Comparing documents…</p>}
        {current && !current.evidence && (
          <div className="source-passage-actions" role="alert">
            Document comparison is unavailable.
            <button className="btn-quiet-action" onClick={() => setAttempt((value) => value + 1)} type="button">Retry</button>
          </div>
        )}
        {current?.evidence && (
          <>
            {askedQuestion && <p className="inspector-meta-line">Evidence for “{askedQuestion}”</p>}
            {current.evidence.pairs.length === 0 && <p className="document-empty">No comparable claims found for this selection.</p>}
            {current.evidence.pairs.map((pair, index) => (
              <section className="comparison-finding" key={index}>
                <h4>{FINDING_LABELS[pair.kind]}</h4>
                <p className="inspector-meta-line">{pair.reason}</p>
                <div className="comparison-evidence-columns">{excerpts(pair.left)}{excerpts(pair.right)}</div>
              </section>
            ))}
            <section className="comparison-section">
              <h4>{askedQuestion ? "Ranked passages by document" : "Passages by document"}</h4>
              <div className="comparison-evidence-columns">
                {current.evidence.documents.map((document) => (
                  <div className="comparison-document-evidence" key={document.document_id}>
                    <h5>{filenames.get(document.document_id) ?? document.filename}</h5>
                    {document.passages.length === 0 && <p className="document-empty">No matching passages.</p>}
                    {document.passages.map((excerpt, index) => <React.Fragment key={index}>{excerpts(excerpt)}</React.Fragment>)}
                  </div>
                ))}
              </div>
            </section>
          </>
        )}
        {overview && <ConceptOverlap overview={overview} />}
      </div>
    </dialog>
  );
}
