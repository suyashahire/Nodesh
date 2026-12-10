import React from "react";
import type { Metadata } from "next";

import { SharedGraph } from "./shared-graph";

export const metadata: Metadata = {
  title: "Shared graph | Nodesh",
  robots: { index: false, follow: false },
  referrer: "no-referrer",
};

export default function SharedGraphPage() {
  return <SharedGraph />;
}
