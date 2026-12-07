import { ApiError, type TokenGetter } from "./api";
import type { Priority } from "./types";

// --- API shapes (api/app/routes/assistant.py) ----------------------------------------------

export interface KnownFix {
  id: string;
  title: string;
  problem: string;
  cause: string;
  fix: string;
  score: number;
  ticket_key: string | null;
}

export interface SuggestResult {
  suggestion_id: number | null;
  items: KnownFix[];
}

export interface ChatMessage {
  id: number | null; // null until the server has saved it
  role: "user" | "assistant";
  content: string;
  rating: "up" | "down" | null;
  sources: KnownFix[];
}

export interface ChatSession {
  id: string;
  title: string;
  messages: (ChatMessage & { created_at: string })[];
}

export interface TicketDraft {
  type: string;
  title: string;
  description: string;
  priority: Priority;
}

export interface KbSummary {
  status: "none" | "pending" | "draft" | "approved" | "failed";
  title: string;
  problem: string;
  cause: string;
  fix: string;
  shareable: boolean;
  last_error: string | null;
  reviewed_by: { name: string } | null;
  reviewed_at: string | null;
  assistant_configured: boolean;
}

export type ChatEvent =
  | { type: "session"; session_id: string }
  | { type: "sources"; sources: KnownFix[] }
  | { type: "delta"; text: string }
  | { type: "replace"; text: string }
  | { type: "done"; message_id: number }
  | { type: "error"; message: string };

// --- helpers -------------------------------------------------------------------------------

/** Lookups wait until there's enough to go on. */
export function worthLookingUp(title: string, description: string): boolean {
  return title.trim().length >= 8 || (title.trim().length >= 3 && description.trim().length >= 20);
}

/** Split an SSE buffer into complete `data:` payloads and the unfinished rest. */
export function parseSse(buffer: string): { events: ChatEvent[]; rest: string } {
  const events: ChatEvent[] = [];
  let rest = buffer.replace(/\r\n/g, "\n");
  let end: number;
  while ((end = rest.indexOf("\n\n")) >= 0) {
    const frame = rest.slice(0, end);
    rest = rest.slice(end + 2);
    const data = frame
      .split("\n")
      .filter((line) => line.startsWith("data:"))
      .map((line) => line.slice(5).trimStart())
      .join("\n");
    if (!data) continue;
    try {
      events.push(JSON.parse(data) as ChatEvent);
    } catch {
      // ignore a malformed frame
    }
  }
  return { events, rest };
}

/** Apply one stream event to the assistant message being written. */
export function applyEvent(message: ChatMessage, event: ChatEvent): ChatMessage {
  switch (event.type) {
    case "sources":
      return { ...message, sources: event.sources };
    case "delta":
      return { ...message, content: message.content + event.text };
    case "replace":
      return { ...message, content: event.text };
    case "done":
      return { ...message, id: event.message_id };
    case "error":
      return { ...message, content: event.message };
    default:
      return message;
  }
}

/** POST /api/assistant/chat and hand each server-sent event to `onEvent`. */
export async function streamChat(
  getToken: TokenGetter,
  body: { message: string; session_id: string | null },
  onEvent: (event: ChatEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const res = await fetch("/api/assistant/chat", {
    method: "POST",
    headers: {
      Authorization: `Bearer ${await getToken()}`,
      "Content-Type": "application/json",
      Accept: "text/event-stream",
    },
    body: JSON.stringify(body),
    signal,
  });
  if (!res.ok || !res.body) {
    let message = `HTTP ${res.status}`;
    try {
      const detail = ((await res.json()) as { detail?: unknown }).detail;
      if (typeof detail === "string") message = detail;
    } catch {
      // not JSON
    }
    throw new ApiError(res.status, message);
  }
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    const parsed = parseSse(buffer + value);
    buffer = parsed.rest;
    parsed.events.forEach(onEvent);
  }
  parseSse(buffer + "\n\n").events.forEach(onEvent);
}
