"use client";

// Lazy entry for the diff sheet: the sheet + highlighter only download the first time someone opens a diff.

import { useState } from "react";
import dynamic from "next/dynamic";
import type { DiffSheetProps } from "./diff-sheet";

const Sheet = dynamic(() => import("./diff-sheet").then((m) => m.DiffSheet), { ssr: false });

export function LazyDiffSheet(props: DiffSheetProps) {
  // don't even load the chunk until it's first opened (then keep it mounted so the exit animation runs)
  const [seen, setSeen] = useState(false);
  if (props.open && !seen) setSeen(true);
  if (!seen) return null;
  return <Sheet {...props} />;
}
