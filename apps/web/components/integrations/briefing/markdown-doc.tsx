"use client";

import { memo } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";

// Reading typography for briefings and weekly summaries (roomier than chat). Raw HTML is never rendered.
const components: Components = {
  h1: ({ children }) => <h2 className="mb-3 text-[19px] font-medium tracking-tight text-white">{children}</h2>,
  h2: ({ children }) => <h3 className="mt-6 mb-2 text-[15px] font-medium text-white first:mt-0">{children}</h3>,
  h3: ({ children }) => (
    <h4 className="mt-5 mb-1.5 font-mono text-[10.5px] tracking-[0.16em] text-[#a5b8ff]/80 uppercase first:mt-0">{children}</h4>
  ),
  h4: ({ children }) => <h5 className="mt-3 mb-1 text-[13px] font-medium text-white/85">{children}</h5>,
  p: ({ children }) => <p className="my-2 text-[13.5px] leading-[1.7] text-white/75 first:mt-0 last:mb-0">{children}</p>,
  strong: ({ children }) => <strong className="font-medium text-white">{children}</strong>,
  em: ({ children }) => <em className="text-white/55 not-italic">{children}</em>,
  a: ({ href, children }) => (
    <a href={href} target="_blank" rel="noreferrer" className="text-[#a5b8ff] underline decoration-white/20 underline-offset-2 hover:decoration-[#a5b8ff]">
      {children}
    </a>
  ),
  ul: ({ children }) => <ul className="my-2 list-disc space-y-1 pl-5 text-[13.5px] leading-[1.65] text-white/75 marker:text-white/25">{children}</ul>,
  ol: ({ children }) => (
    <ol className="my-2 list-decimal space-y-2 pl-5 text-[13.5px] leading-[1.65] text-white/75 marker:font-mono marker:text-[11px] marker:text-[#a5b8ff]/70">
      {children}
    </ol>
  ),
  li: ({ children }) => <li className="pl-1">{children}</li>,
  blockquote: ({ children }) => <blockquote className="my-3 border-l-2 border-[#7c9cff]/40 pl-3 text-white/60">{children}</blockquote>,
  hr: () => <hr className="my-5 border-white/[0.07]" />,
  code: ({ children, className }) => (
    <code className={`${className ?? ""} rounded bg-white/[0.07] px-1 py-px font-mono text-[0.84em] text-white/85`}>{children}</code>
  ),
  pre: ({ children }) => (
    <pre className="my-3 overflow-x-auto rounded-lg border border-white/[0.06] bg-black/40 p-3 font-mono text-[12px] leading-relaxed text-white/80 [&>code]:bg-transparent [&>code]:p-0">
      {children}
    </pre>
  ),
  table: ({ children }) => (
    <div className="my-3 max-w-full overflow-x-auto rounded-lg border border-white/[0.07]">
      <table className="w-full border-collapse text-left text-[12.5px]">{children}</table>
    </div>
  ),
  thead: ({ children }) => <thead className="bg-white/[0.04] text-white/55">{children}</thead>,
  th: ({ children }) => <th className="px-3 py-1.5 font-normal">{children}</th>,
  td: ({ children }) => <td className="border-t border-white/[0.05] px-3 py-1.5 text-white/75">{children}</td>,
};

export const MarkdownDoc = memo(function MarkdownDoc({ children }: { children: string }) {
  return (
    <div className="min-w-0 break-words">
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={components}>
        {children}
      </ReactMarkdown>
    </div>
  );
});

/** Split a summary into its preamble (title + meta line) and `## ` sections (one per project, plus Glossary). */
export function splitSections(md: string): { preamble: string; sections: { title: string; body: string }[] } {
  const lines = md.split("\n");
  const pre: string[] = [];
  const sections: { title: string; body: string[] }[] = [];
  let inFence = false;
  for (const ln of lines) {
    if (/^```/.test(ln)) inFence = !inFence;
    const m = !inFence && /^##\s+(.+?)\s*$/.exec(ln);
    if (m) {
      sections.push({ title: m[1], body: [] });
    } else if (sections.length) {
      sections[sections.length - 1].body.push(ln);
    } else {
      pre.push(ln);
    }
  }
  // a trailing "_No activity: …_" line belongs to the page, not the last section
  let trailer = "";
  const last = sections[sections.length - 1];
  if (last) {
    const i = last.body.map((l) => l.trim()).lastIndexOf(last.body.map((l) => l.trim()).filter(Boolean).pop() ?? "");
    if (i >= 0 && /^_No activity:/.test(last.body[i].trim())) {
      trailer = last.body[i].trim();
      last.body.splice(i, 1);
    }
  }
  return {
    preamble: pre.join("\n").trim() + (trailer ? `\n\n${trailer}` : ""),
    sections: sections.map((s) => ({ title: s.title, body: s.body.join("\n").trim() })),
  };
}
