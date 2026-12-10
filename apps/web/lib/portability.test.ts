import { describe, expect, it } from "vitest";

import { readingBrief } from "./portability";

describe("readingBrief", () => {
  it("preserves selected quotes and offline source locations while escaping Markdown", () => {
    const brief = readingBrief({
      graph: {
        nodes: [
          { id: "one", label: "Falcon", document_count: 1, total_occurrences: 1 },
          { id: "two", label: "Harbor", document_count: 1, total_occurrences: 2 },
        ],
        edges: [{ id: "edge", source: "one", target: "two", relationship_type: "uses", strength: 2, document_count: 1 }],
      },
      citations: [{ relationship_id: "edge", quote: "Falcon uses Harbor.\n<Sample>", filename: "Report [Draft].pdf", locator: "page 4" }],
    });
    expect(brief).toContain("## Main topics");
    expect(brief).toContain("### Falcon uses Harbor");
    expect(brief).toContain("> Falcon uses Harbor\\. \\<Sample\\>");
    expect(brief).toContain("Report \\[Draft\\]\\.pdf, page 4");
  });
});
