import { useMemo, useState } from "react";

/** The page sizes every list offers ("Show: 25 / 50 / 100"). */
export const PAGE_SIZES = [25, 50, 100] as const;

export function pageCount(total: number, pageSize: number): number {
  return Math.max(1, Math.ceil(total / pageSize));
}

/** "Showing 1–25 of 132" (or "Showing 0 of 0"). */
export function rangeText(page: number, pageSize: number, total: number): string {
  if (total === 0) return "Showing 0 of 0";
  const first = (page - 1) * pageSize + 1;
  const last = Math.min(page * pageSize, total);
  return `Showing ${first}–${last} of ${total}`;
}

/** "3 of 3 items" (what is on screen of what matches). */
export function summaryText(shown: number, total: number, noun = "items"): string {
  return `${shown} of ${total} ${noun}`;
}

/** Lower-cased text search over a few fields of each item. */
export function matches(query: string, ...fields: (string | null | undefined)[]): boolean {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  return fields.some((f) => f?.toLowerCase().includes(q));
}

/** Search + page size + page over a list the server returns whole (small admin lists). */
export function useClientList<T>(items: T[] | undefined, fields: (item: T) => (string | null | undefined)[]) {
  const [query, setQuery] = useState("");
  const [pageSize, setPageSize] = useState<number>(PAGE_SIZES[0]);
  const [page, setPage] = useState(1);
  const filtered = useMemo(
    () => (items ?? []).filter((item) => matches(query, ...fields(item))),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [items, query],
  );
  const pages = pageCount(filtered.length, pageSize);
  const current = Math.min(page, pages);
  const visible = filtered.slice((current - 1) * pageSize, current * pageSize);
  return {
    query,
    setQuery: (q: string) => {
      setQuery(q);
      setPage(1);
    },
    pageSize,
    setPageSize: (n: number) => {
      setPageSize(n);
      setPage(1);
    },
    page: current,
    setPage,
    total: filtered.length,
    visible,
  };
}
