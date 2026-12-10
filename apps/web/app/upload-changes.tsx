import React from "react";

import type { UploadChanges } from "../lib/analyze";
import type { KnowledgeGraph } from "../lib/graph";
import { formatPredicate } from "../lib/relationships";

export function UploadChangesNotice({ changes, filename, graph, onDismiss }: {
  changes: UploadChanges;
  filename: string;
  graph: KnowledgeGraph;
  onDismiss: () => void;
}) {
  const concepts = new Map(graph.nodes.map((node) => [node.id, node.label]));
  const relationships = new Map(graph.edges.map((edge) => [edge.id,
    `${concepts.get(edge.source)} ${formatPredicate(edge.relationship_type)} ${concepts.get(edge.target)}`,
  ]));
  const groups = [
    { title: "New concepts", ids: changes.new_concept_ids, labels: concepts },
    { title: "New relationships", ids: changes.new_relationship_ids, labels: relationships },
    { title: "Existing concepts with new evidence", ids: changes.concept_ids_with_new_evidence, labels: concepts },
    { title: "Existing relationships with new evidence", ids: changes.relationship_ids_with_new_evidence, labels: relationships },
  ].filter(({ ids }) => ids.length > 0);

  return (
    <section aria-label="Upload changes" className="upload-changes-notice">
      <details>
        <summary>What changed with this upload <span>· {filename}</span></summary>
        <div className="upload-changes-groups">
          {groups.length === 0 && <p>No new concepts, relationships, or evidence were found in this upload.</p>}
          {groups.map(({ title, ids, labels }) => (
            <div key={title}>
              <h4>{title} ({ids.length})</h4>
              <ul>{ids.map((id) => labels.has(id) && <li key={id}>{labels.get(id)}</li>)}</ul>
            </div>
          ))}
        </div>
      </details>
      <button aria-label="Dismiss upload changes" className="inspector-close" onClick={onDismiss} type="button">×</button>
    </section>
  );
}
