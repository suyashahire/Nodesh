import { expect, it } from "vitest";
import { serializeGraphSvg } from "./graph-image";

it("carries edge CSS into a standalone image without editing the original graph", () => {
  const style = document.createElement("style");
  style.textContent = ".graph-edge { stroke: rgb(180, 80, 9); stroke-width: 2; }";
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const edge = document.createElementNS(svg.namespaceURI, "line");
  edge.setAttribute("class", "graph-edge");
  edge.setAttribute("marker-end", "url(#arrow)");
  svg.append(edge);
  document.head.append(style);
  document.body.append(svg);
  try {
    const source = serializeGraphSvg(svg, 100, 50);
    const parsed = new DOMParser().parseFromString(source, "image/svg+xml");
    expect(parsed.documentElement.getAttribute("width")).toBe("100");
    expect(parsed.querySelector("line")?.getAttribute("style")).toContain("stroke: rgb(180, 80, 9)");
    expect(parsed.querySelector("line")?.getAttribute("marker-end")).toBe("url(#arrow)");
    expect(edge.getAttribute("style")).toBeNull();
  } finally {
    svg.remove();
    style.remove();
  }
});
