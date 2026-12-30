import { describe, expect, it } from "vitest";

import { parseRichText, type Inline } from "./richtext";

/** The parts of a text that is one paragraph. */
function parts(text: string): Inline[] {
  const blocks = parseRichText(text, "OPS");
  expect(blocks).toHaveLength(1);
  if (blocks[0].kind !== "text") throw new Error("expected a paragraph");
  return blocks[0].parts;
}
const urls = (text: string) => parts(text).flatMap((p) => (p.kind === "url" ? [p.text] : []));
const tickets = (text: string) => parts(text).flatMap((p) => (p.kind === "ticket" ? [p.key] : []));

describe("parseRichText", () => {
  it("leaves plain text, logs and scripts exactly as typed", () => {
    for (const text of [
      "Two lines\n  the second one indented",
      "# restart it\nrm -rf ./build/*  && export MY_VAR_NAME=1",
      "cp src/**/*.ts dist/**/ and 2**8 is 256, 2**9 is 512",
      "<div onclick=\"alert(1)\">hi</div>",
      "javascript:alert(1) and ftp://example.com",
      "- one\n- two\n\n1. three",
    ])
      expect(parts(text)).toEqual([{ kind: "text", text }]);
  });

  it("finds links and leaves the punctuation around them alone", () => {
    expect(urls("See https://ci.example.com/job/12, then http://a.example/b?c=d&e=f#g.")).toEqual([
      "https://ci.example.com/job/12",
      "http://a.example/b?c=d&e=f#g",
    ]);
    expect(urls("(more at https://wiki.example.com/Foo_(bar))")).toEqual(["https://wiki.example.com/Foo_(bar)"]);
    expect(parts("see https://a.example.")).toEqual([
      { kind: "text", text: "see " },
      { kind: "url", text: "https://a.example" },
      { kind: "text", text: "." },
    ]);
    expect(urls("https:// is not a link, nor is https://)")).toEqual([]);
  });

  it("finds ticket numbers, but not inside other names", () => {
    expect(tickets("Same as OPS-1042, see also ops-7.")).toEqual(["OPS-1042", "OPS-7"]);
    expect(tickets("branch fix/OPS-1042-login, DEVOPS-12, PLAT-3, OPS-1042b, OPS-")).toEqual([]);
    expect(urls("https://jira.example.com/browse/OPS-12")).toHaveLength(1);
    expect(parseRichText("OPS-1042")).toEqual([{ kind: "text", parts: [{ kind: "text", text: "OPS-1042" }] }]);
  });

  it("formats code and bold", () => {
    expect(parts("Run `kubectl get pods` **now**, or ```make fix```")).toEqual([
      { kind: "text", text: "Run " },
      { kind: "code", text: "kubectl get pods" },
      { kind: "text", text: " " },
      { kind: "bold", parts: [{ kind: "text", text: "now" }] },
      { kind: "text", text: ", or " },
      { kind: "code", text: "make fix" },
    ]);
    expect(parts("**Cause: see `app.log` and OPS-3**")).toEqual([
      {
        kind: "bold",
        parts: [
          { kind: "text", text: "Cause: see " },
          { kind: "code", text: "app.log" },
          { kind: "text", text: " and " },
          { kind: "ticket", text: "OPS-3", key: "OPS-3" },
        ],
      },
    ]);
  });

  it("keeps code blocks as they are", () => {
    const log = "  at **main** (https://a.example)\n\n\tOPS-1 `x`";
    expect(parseRichText(`The log:\n\n\`\`\`text\n${log}\n\`\`\`\n\nThanks`, "OPS")).toEqual([
      { kind: "text", parts: [{ kind: "text", text: "The log:" }] },
      { kind: "code", text: log },
      { kind: "text", parts: [{ kind: "text", text: "Thanks" }] },
    ]);
  });

  it("shows a code block that isn't finished yet as code", () => {
    expect(parseRichText("Try:\n```bash\nkubectl get")).toEqual([
      { kind: "text", parts: [{ kind: "text", text: "Try:" }] },
      { kind: "code", text: "kubectl get" },
    ]);
    expect(parseRichText("Try:\n```")).toHaveLength(1);
  });

  it("stays fast on text made to slow it down", () => {
    const start = performance.now();
    for (const unit of ["https://a" + ")".repeat(20_000), "**a ".repeat(5_000), "`a".repeat(10_000)])
      parseRichText(unit, "OPS");
    expect(performance.now() - start).toBeLessThan(1_000);
  });

  it("copes with Windows line ends and empty text", () => {
    expect(parseRichText("a\r\nb")).toEqual([{ kind: "text", parts: [{ kind: "text", text: "a\nb" }] }]);
    expect(parseRichText("")).toEqual([]);
  });
});
