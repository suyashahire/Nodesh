import type { GraphEdge, GraphNode, PositionedNode } from "./graph";

export function forceLayout(nodes: GraphNode[], edges: GraphEdge[], width: number, height: number, iterations = 90): PositionedNode[] {
  const centerX = width / 2;
  const centerY = height / 2;
  if (nodes.length === 0) return [];
  if (nodes.length === 1) {
    return [{ ...nodes[0], x: centerX, y: centerY }];
  }

  const positioned: (PositionedNode & { vx: number; vy: number })[] = nodes.map((node, i) => {
    const angle = i * 2.399963;
    const r = Math.min(width, height) * 0.36 * Math.sqrt((i + 0.5) / Math.max(nodes.length, 1));
    return {
      ...node,
      x: centerX + Math.cos(angle) * r,
      y: centerY + Math.sin(angle) * r,
      vx: 0,
      vy: 0,
    };
  });

  const nodeIndex = new Map(positioned.map((n, i) => [n.id, i]));
  const deg = new Array(nodes.length).fill(0);
  for (const edge of edges) {
    const si = nodeIndex.get(edge.source);
    const ti = nodeIndex.get(edge.target);
    if (si !== undefined && ti !== undefined) {
      deg[si]++;
      deg[ti]++;
    }
  }

  const minDist = 110;

  for (let iter = 0; iter < iterations; iter++) {
    const alpha = Math.max(0.04, 1 - iter / iterations);

    // Repulsion
    for (let i = 0; i < positioned.length; i++) {
      for (let j = i + 1; j < positioned.length; j++) {
        const dx = positioned[j].x - positioned[i].x;
        const dy = positioned[j].y - positioned[i].y;
        const dist = Math.max(Math.hypot(dx, dy), 1);
        const force = (45000 / (dist * dist)) * alpha;
        const fx = (dx / dist) * force;
        const fy = (dy / dist) * force;
        positioned[i].vx -= fx;
        positioned[i].vy -= fy;
        positioned[j].vx += fx;
        positioned[j].vy += fy;

        if (dist < minDist) {
          const overlap = (minDist - dist) / dist;
          const push = overlap * 0.45 * alpha;
          positioned[i].vx -= dx * push;
          positioned[i].vy -= dy * push;
          positioned[j].vx += dx * push;
          positioned[j].vy += dy * push;

          if (iter > iterations * 0.5) {
            const hardPush = (minDist - dist) * 0.25;
            const nx = dx / dist;
            const ny = dy / dist;
            positioned[i].x -= nx * hardPush;
            positioned[i].y -= ny * hardPush;
            positioned[j].x += nx * hardPush;
            positioned[j].y += ny * hardPush;
          }
        }
      }
    }

    // Springs
    for (const edge of edges) {
      const si = nodeIndex.get(edge.source);
      const ti = nodeIndex.get(edge.target);
      if (si === undefined || ti === undefined) continue;
      const dx = positioned[ti].x - positioned[si].x;
      const dy = positioned[ti].y - positioned[si].y;
      const dist = Math.max(Math.hypot(dx, dy), 1);
      const targetDist = 180;
      const degreeFactor = Math.sqrt(Math.max(deg[si], 1) * Math.max(deg[ti], 1));
      const kSpring = (0.06 / Math.max(1, degreeFactor * 0.35)) * alpha;
      const spring = (dist - targetDist) * kSpring;
      const fx = (dx / dist) * spring;
      const fy = (dy / dist) * spring;
      positioned[si].vx += fx;
      positioned[si].vy += fy;
      positioned[ti].vx -= fx;
      positioned[ti].vy -= fy;
    }

    // Centering gravity
    for (const node of positioned) {
      node.vx += (centerX - node.x) * 0.006 * alpha;
      node.vy += (centerY - node.y) * 0.006 * alpha;
    }

    // Bounds & velocity damping
    for (const node of positioned) {
      node.x = Math.max(80, Math.min(width - 80, node.x + node.vx));
      node.y = Math.max(70, Math.min(height - 70, node.y + node.vy));
      node.vx *= 0.65;
      node.vy *= 0.65;
    }
  }

  return nodes.map((node, index) => ({ ...node, x: positioned[index].x, y: positioned[index].y }));
}
