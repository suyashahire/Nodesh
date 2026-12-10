import { forceLayout } from "./force-layout";
import { computeBetweennessCentrality, type KnowledgeGraph } from "./graph";

export type GraphWorkerRequest = KnowledgeGraph & (
  { kind: "layout"; width: number; height: number } | { kind: "centrality" }
);

self.onmessage = (event: MessageEvent<GraphWorkerRequest>) => {
  const request = event.data;
  if (request.kind === "layout") {
    self.postMessage(forceLayout(request.nodes, request.edges, request.width, request.height));
  } else {
    self.postMessage(computeBetweennessCentrality(request.nodes, request.edges));
  }
};
