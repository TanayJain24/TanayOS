"use client";

import { memo } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { openSite, projectForUrl } from "@/lib/launch";

// Dark, compact markdown for assistant replies. Raw HTML is not rendered (react-markdown default).
const components: Components = {
  p: ({ children }) => <p className="my-1.5 first:mt-0 last:mb-0">{children}</p>,
  strong: ({ children }) => <strong className="font-medium text-white">{children}</strong>,
  em: ({ children }) => <em className="text-white/85">{children}</em>,
  a: ({ href, children }) => (
    <a
      href={href}
      target="_blank"
      rel="noreferrer"
      onClick={(e) => {
        // a link to a project's site goes through /launch (starts the dev server if it's down, waits for it)
        const pid = href ? projectForUrl(href) : null;
        if (!pid || e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
        e.preventDefault();
        openSite(href, pid);
      }}
      className="text-[#a5b8ff] underline decoration-white/20 underline-offset-2 hover:decoration-[#a5b8ff]">
      {children}
    </a>
  ),
  h1: ({ children }) => <h3 className="mt-3 mb-1.5 text-[15px] font-medium text-white first:mt-0">{children}</h3>,
  h2: ({ children }) => <h3 className="mt-3 mb-1.5 text-[14px] font-medium text-white first:mt-0">{children}</h3>,
  h3: ({ children }) => <h4 className="mt-2.5 mb-1 text-[13px] font-medium text-white/90 first:mt-0">{children}</h4>,
  h4: ({ children }) => <h4 className="mt-2 mb-1 text-[13px] font-medium text-white/85 first:mt-0">{children}</h4>,
  ul: ({ children, className }) =>
    className?.includes("contains-task-list") ? (
      <ul className="my-2 space-y-1 first:mt-0 last:mb-0">{children}</ul>
    ) : (
      <ul className="my-1.5 list-disc space-y-0.5 pl-5 marker:text-white/25 first:mt-0 last:mb-0">{children}</ul>
    ),
  ol: ({ children }) => <ol className="my-1.5 list-decimal space-y-0.5 pl-5 marker:text-white/35 first:mt-0 last:mb-0">{children}</ol>,
  li: ({ children, className }) =>
    className?.includes("task-list-item") ? (
      <li className="list-none rounded-md border border-white/[0.05] bg-white/[0.02] py-1 pr-2 pl-[30px] -indent-[22px] [&>ul]:indent-0">{children}</li>
    ) : (
      <li className="pl-0.5">{children}</li>
    ),
  // GFM task-list checkboxes (read-only in chat)
  input: ({ type, checked }) =>
    type === "checkbox" ? (
      <span
        aria-hidden
        className={`mr-2 inline-flex size-3.5 translate-y-[2px] items-center justify-center rounded-[4px] border indent-0 align-baseline ${
          checked ? "border-transparent bg-[#4ade80]" : "border-white/30"
        }`}
      >
        {checked && (
          <svg viewBox="0 0 12 12" className="size-2.5" fill="none" stroke="black" strokeWidth={2.4} strokeLinecap="round" strokeLinejoin="round">
            <path d="M2.5 6.2 5 8.5 9.5 3.5" />
          </svg>
        )}
      </span>
    ) : null,
  blockquote: ({ children }) => <blockquote className="my-2 border-l-2 border-white/15 pl-3 text-white/60">{children}</blockquote>,
  hr: () => <hr className="my-3 border-white/[0.08]" />,
  pre: ({ children }) => (
    <pre className="my-2 overflow-x-auto rounded-lg border border-white/[0.06] bg-black/40 p-3 font-mono text-[12px] leading-relaxed text-white/80 [&>code]:bg-transparent [&>code]:p-0">
      {children}
    </pre>
  ),
  code: ({ children, className }) => (
    <code className={`${className ?? ""} rounded bg-white/[0.07] px-1 py-px font-mono text-[0.86em] text-white/85`}>{children}</code>
  ),
  table: ({ children }) => (
    <div className="my-2 max-w-full overflow-x-auto rounded-lg border border-white/[0.07]">
      <table className="w-full border-collapse text-left font-mono text-[11.5px]">{children}</table>
    </div>
  ),
  thead: ({ children }) => <thead className="bg-white/[0.04] text-white/50">{children}</thead>,
  th: ({ children, style }) => (
    <th style={style} className="px-2.5 py-1.5 font-normal whitespace-nowrap">
      {children}
    </th>
  ),
  td: ({ children, style }) => (
    <td style={style} className="border-t border-white/[0.05] px-2.5 py-1.5 whitespace-nowrap text-white/75 tabular-nums">
      {children}
    </td>
  ),
};

export const Markdown = memo(function Markdown({ text }: { text: string }) {
  return (
    <ReactMarkdown remarkPlugins={[remarkGfm]} components={components}>
      {text}
    </ReactMarkdown>
  );
});
