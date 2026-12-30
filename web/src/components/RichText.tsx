import { useContext, useMemo } from "react";
import { Link } from "react-router";

import { MeContext } from "../auth/useMe";
import { cn } from "../lib/cn";
import { parseRichText, type Inline } from "../lib/richtext";

const LINK = "text-brand-700 underline decoration-brand-700/40 underline-offset-2 hover:decoration-brand-700";

/** Text written by people or the assistant, with code, bold, links and ticket numbers formatted
 * (see lib/richtext.ts). Use it wherever such text is shown. */
export function RichText({ text, className }: { text: string; className?: string }) {
  const prefix = useContext(MeContext)?.features.ticket_prefix;
  const blocks = useMemo(() => parseRichText(text, prefix), [text, prefix]);
  return (
    <div className={cn("space-y-2 text-sm break-words text-slate-800", className)}>
      {blocks.map((block, i) =>
        block.kind === "code" ? (
          <pre
            key={i}
            className="max-h-96 overflow-auto rounded-lg bg-[#101014] p-3 font-mono text-xs leading-relaxed text-[#e6e6ec] ring-1 ring-white/10"
          >
            {block.text}
          </pre>
        ) : (
          <p key={i} className="whitespace-pre-wrap">
            <Parts parts={block.parts} />
          </p>
        ),
      )}
    </div>
  );
}

function Parts({ parts }: { parts: Inline[] }) {
  return parts.map((part, i) => {
    switch (part.kind) {
      case "code":
        return (
          <code key={i} className="rounded bg-slate-100 px-1 py-0.5 font-mono text-[0.85em] text-slate-900">
            {part.text}
          </code>
        );
      case "bold":
        return (
          <strong key={i} className="font-semibold text-slate-900">
            <Parts parts={part.parts} />
          </strong>
        );
      case "url":
        return (
          <a key={i} href={part.text} target="_blank" rel="noopener noreferrer" className={cn(LINK, "break-all")}>
            {part.text}
          </a>
        );
      case "ticket":
        return (
          <Link key={i} to={`/tickets/${part.key}`} className={cn(LINK, "whitespace-nowrap")}>
            {part.text}
          </Link>
        );
      default:
        return part.text;
    }
  });
}
