import { expect, test, type Page } from "@playwright/test";

import { signInAs } from "./helpers";

// A layout guard: on the key pages, at desktop, tablet and phone widths, nothing makes the page
// scroll sideways, the sidebar's pieces don't sit on top of each other, and the floating
// assistant button never hides a control once you've scrolled to the bottom.

const PAGES = [
  "/",
  "/tickets",
  "/queue?tab=open", // the tab with the most filters
  "/dashboard",
  "/admin/ticket-types",
  "/admin/users",
  "/admin/memory",
  "/admin/connectors",
  "/settings",
];
const WIDTHS = [1440, 1280, 1024, 390];

async function problems(page: Page, wide: boolean) {
  return page.evaluate((wide) => {
    const found: string[] = [];
    const shown = (el: Element) => {
      const r = el.getBoundingClientRect();
      const s = getComputedStyle(el);
      return r.width > 0 && r.height > 0 && s.visibility !== "hidden" && s.display !== "none";
    };
    const name = (el: Element) =>
      `${el.tagName.toLowerCase()} "${(el.getAttribute("aria-label") ?? (el as HTMLElement).innerText ?? "").trim().slice(0, 40)}"`;

    if (document.documentElement.scrollWidth > window.innerWidth + 1) {
      found.push(`page scrolls sideways (${document.documentElement.scrollWidth}px > ${window.innerWidth}px)`);
    }

    // siblings in the sidebar / top bar rows must not overlap
    for (const row of document.querySelectorAll("aside *, header *")) {
      if (!shown(row) || !getComputedStyle(row).display.includes("flex")) continue;
      const kids = [...row.children].filter(
        (k) => shown(k) && !["absolute", "fixed"].includes(getComputedStyle(k).position),
      );
      for (let i = 0; i < kids.length; i++)
        for (let j = i + 1; j < kids.length; j++) {
          const a = kids[i].getBoundingClientRect();
          const b = kids[j].getBoundingClientRect();
          const x = Math.min(a.right, b.right) - Math.max(a.left, b.left);
          const y = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
          if (x > 1 && y > 1) found.push(`${name(kids[i])} overlaps ${name(kids[j])}`);
        }
    }

    // the floating assistant button must not cover a control in the page
    const fab = document.querySelector('[aria-label="Ask the DevOps assistant"]');
    if (fab) {
      const f = fab.getBoundingClientRect();
      for (const el of document.querySelectorAll("main a, main button, main input, main select, main textarea")) {
        if (!shown(el)) continue;
        const r = el.getBoundingClientRect();
        const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
        if (hit && fab.contains(hit) && r.bottom <= window.innerHeight && r.top >= 0 && r.left < f.right)
          found.push(`the assistant button covers ${name(el)}`);
      }
    }
    // on a laptop screen or wider, tables fit without scrolling sideways
    if (wide) {
      for (const box of document.querySelectorAll("main .overflow-x-auto")) {
        if (shown(box) && box.querySelector("table") && box.scrollWidth > box.clientWidth + 1)
          found.push(`a table scrolls sideways (${box.scrollWidth}px in ${box.clientWidth}px)`);
      }
    }
    return found;
  }, wide);
}

for (const width of WIDTHS) {
  test(`nothing overlaps at ${width}px`, async ({ page }) => {
    test.setTimeout(120_000);
    await page.setViewportSize({ width, height: 900 });
    const issues: string[] = [];
    if (width >= 768) {
      await signInAs(page, "Ada Admin");
    } else {
      // phones: the sidebar (and the name) sits in the drawer
      await page.goto("/");
      await page.getByRole("button", { name: /Ada Admin/ }).click();
      await page.getByRole("button", { name: "Open menu" }).click();
      await expect(page.getByTestId("current-user").filter({ visible: true })).toHaveText("Ada Admin");
      issues.push(...(await problems(page, false)).map((p) => `drawer: ${p}`));
      await page.getByRole("button", { name: "Close menu" }).click();
    }
    for (const path of PAGES) {
      await page.goto(path);
      await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible();
      await page.waitForTimeout(400);
      // at the very bottom: the last row must clear the floating assistant button
      // (lists can still be growing, so scroll until the bottom stays put)
      let bottom = -1;
      for (let i = 0; i < 10; i++) {
        const now = await page.evaluate(() => {
          window.scrollTo(0, document.documentElement.scrollHeight);
          return document.documentElement.scrollHeight;
        });
        if (now === bottom) break;
        bottom = now;
        await page.waitForTimeout(400);
      }
      issues.push(...(await problems(page, width >= 1280)).map((p) => `${path}: ${p}`));
    }
    expect(issues).toEqual([]);
  });
}
