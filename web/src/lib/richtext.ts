/**
 * A little formatting for text that people and the assistant write: code, bold, links and ticket
 * numbers. Everything else stays exactly as typed. Tickets are full of pasted logs and scripts,
 * and real Markdown would mangle those (# comments, * globs, my_variable_names).
 */

export type Inline =
  | { kind: "text" | "code" | "url"; text: string }
  | { kind: "ticket"; text: string; key: string }
  | { kind: "bold"; parts: Inline[] };

export type Block = { kind: "code"; text: string } | { kind: "text"; parts: Inline[] };

const FENCE = /^\s*```[^`]*$/; // ``` or ```yaml on its own line starts a code block
const FENCE_END = /^\s*```\s*$/;

/** Split text into code blocks and paragraphs. An unfinished code block runs to the end, so an
 * answer that's still being written doesn't flicker. */
export function parseRichText(text: string, ticketPrefix = ""): Block[] {
  const blocks: Block[] = [];
  let lines: string[] = [];
  let inCode = false;
  const flush = () => {
    const body = lines.join("\n");
    lines = [];
    if (inCode) {
      if (body.trim()) blocks.push({ kind: "code", text: body });
      return;
    }
    const trimmed = body.replace(/^(?:[ \t]*\n)+/, "").trimEnd();
    if (trimmed) blocks.push({ kind: "text", parts: parseInline(trimmed, ticketPrefix) });
  };
  for (const line of text.replace(/\r\n?/g, "\n").split("\n")) {
    if ((inCode ? FENCE_END : FENCE).test(line)) {
      flush();
      inCode = !inCode;
    } else {
      lines.push(line);
    }
  }
  flush();
  return blocks;
}

const CODE = "```([^`\\n]+)```|`([^`\\n]+)`";
// not inside words or paths: a/**/b and 2**8 are no bold text
const BOLD = "(?<![\\w*/])\\*\\*(?=[^\\s*])([^\\n]{0,300}?[^\\s*])\\*\\*(?![\\w*/])";
const URL = "https?://[^\\s<>\"'`]+";
// not part of a longer name, such as the branch fix/OPS-12-login
const ticket = (prefix: string) => `(?<![\\w/-])${prefix.replace(/\W/g, "\\$&")}-(\\d{1,9})(?![\\w-])`;

function parseInline(text: string, prefix: string): Inline[] {
  const pattern = new RegExp([CODE, BOLD, URL, ...(prefix ? [ticket(prefix)] : [])].join("|"), "gi");
  const parts: Inline[] = [];
  let end = 0;
  for (const match of text.matchAll(pattern)) {
    const [all, fenced, code, bold, number] = match;
    let part: Inline;
    let length = all.length;
    if (fenced ?? code) {
      part = { kind: "code", text: fenced ?? code };
    } else if (bold) {
      part = { kind: "bold", parts: parseInline(bold, prefix) };
    } else if (number) {
      part = { kind: "ticket", text: all, key: `${prefix}-${number}` };
    } else {
      const url = withoutPunctuation(all);
      if (!/^https?:\/\/\w/i.test(url)) continue;
      length = url.length;
      part = { kind: "url", text: url };
    }
    if (match.index > end) parts.push({ kind: "text", text: text.slice(end, match.index) });
    parts.push(part);
    end = match.index + length;
  }
  if (end < text.length) parts.push({ kind: "text", text: text.slice(end) });
  return parts;
}

/** The end of the sentence isn't part of the address: "(see https://example.com/a)." */
function withoutPunctuation(url: string): string {
  const count = (char: string) => url.split(char).length - 1;
  const unopened: Record<string, number> = {
    ")": count(")") - count("("),
    "]": count("]") - count("["),
    "}": count("}") - count("{"),
  };
  let end = url.length;
  for (; end > 0; end--) {
    const last = url[end - 1];
    if (/[.,;:!?*]/.test(last)) continue;
    if (!(unopened[last] > 0)) break;
    unopened[last]--;
  }
  return url.slice(0, end);
}
