import { Bot, FilePlus2, LoaderCircle, MessageCircleQuestion, Send, ThumbsDown, ThumbsUp, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router";

import { useAuth } from "../auth/AuthContext";
import { useApi } from "../auth/useMe";
import { jsonBody } from "../lib/api";
import { applyEvent, streamChat, type ChatMessage, type TicketDraft } from "../lib/assistant";
import { cn } from "../lib/cn";
import { useAssistantStatus } from "./KnownFixes";
import { RichText } from "./RichText";
import { Button } from "./ui";

const GREETING =
  "Hi! Describe the DevOps problem you're seeing and I'll check how the team fixed it before. " +
  "If it's new, I can turn our chat into a ticket.";

/** The floating "Ask the assistant" button and chat panel, on every page. */
export function ChatWidget() {
  const status = useAssistantStatus().data;
  const [open, setOpen] = useState(false);
  // mounted on first open and kept, so it can animate closed and keeps the conversation
  const [mounted, setMounted] = useState(false);
  if (!status?.chat) return null;
  return (
    <>
      {mounted && <ChatPanel open={open} onClose={() => setOpen(false)} />}
      <button
        type="button"
        onClick={() => {
          setMounted(true);
          setOpen((o) => !o);
        }}
        aria-expanded={open}
        className={cn(
          "fixed right-5 bottom-5 z-50 flex items-center gap-2 rounded-full bg-brand-700 px-4 py-3 text-sm font-medium text-white shadow-lg transition-[background-color,transform] duration-200 hover:bg-brand-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand-600 active:scale-95",
          open && "max-sm:hidden",
        )}
        aria-label={open ? "Hide the assistant" : "Ask the DevOps assistant"}
      >
        {/* the two icons cross-fade and rotate into each other */}
        <span className="relative size-5" aria-hidden>
          <MessageCircleQuestion
            className={cn("absolute inset-0 size-5 transition-all duration-200", open ? "scale-50 rotate-90 opacity-0" : "opacity-100")}
          />
          <X className={cn("absolute inset-0 size-5 transition-all duration-200", open ? "opacity-100" : "scale-50 -rotate-90 opacity-0")} />
        </span>
        <span className="hidden sm:inline">{open ? "Close" : "Ask the assistant"}</span>
      </button>
    </>
  );
}

function ChatPanel({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { getToken } = useAuth();
  const api = useApi();
  const navigate = useNavigate();
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState<"answer" | "draft" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const bottom = useRef<HTMLDivElement>(null);
  const abort = useRef<AbortController | null>(null);

  useEffect(() => {
    bottom.current?.scrollIntoView({ block: "end" }); // may return a promise: not a cleanup
  }, [messages]);
  useEffect(() => () => abort.current?.abort(), []);

  async function send(e: React.FormEvent) {
    e.preventDefault();
    const text = input.trim();
    if (!text || busy) return;
    setInput("");
    setError(null);
    setBusy("answer");
    const blank: ChatMessage = { id: null, role: "assistant", content: "", rating: null, sources: [] };
    setMessages((m) => [...m, { id: null, role: "user", content: text, rating: null, sources: [] }, blank]);
    abort.current = new AbortController();
    try {
      await streamChat(
        getToken,
        { message: text, session_id: sessionId },
        (event) => {
          if (event.type === "session") setSessionId(event.session_id);
          setMessages((m) => [...m.slice(0, -1), applyEvent(m[m.length - 1], event)]);
        },
        abort.current.signal,
      );
    } catch (err) {
      setMessages((m) => m.slice(0, -1));
      setError(err instanceof Error ? err.message : "The assistant didn't answer. Try again.");
    } finally {
      setBusy(null);
    }
  }

  async function rate(index: number, rating: "up" | "down") {
    const msg = messages[index];
    if (msg.id === null) return;
    const next = msg.rating === rating ? null : rating;
    setMessages((m) => m.map((x, i) => (i === index ? { ...x, rating: next } : x)));
    await api(`/api/assistant/chat/messages/${msg.id}/rating`, jsonBody({ rating: next }));
  }

  async function toTicket() {
    if (!sessionId) return;
    setBusy("draft");
    setError(null);
    try {
      const draft = await api<TicketDraft>(`/api/assistant/chat/${sessionId}/ticket-draft`, jsonBody({}));
      onClose();
      navigate(`/requests/new?type=${encodeURIComponent(draft.type)}`, { state: { draft } });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Couldn't draft the ticket.");
    } finally {
      setBusy(null);
    }
  }

  return (
    <section
      aria-label="DevOps assistant"
      data-state={open ? "open" : "closed"}
      inert={!open}
      className="chat-panel fixed right-0 bottom-0 z-40 flex h-[min(36rem,100dvh)] w-full flex-col bg-white shadow-2xl ring-1 ring-slate-200 sm:right-5 sm:bottom-20 sm:h-[min(36rem,calc(100dvh-6rem))] sm:w-96 sm:rounded-2xl"
    >
      <header className="flex items-center gap-2 border-b border-slate-100 px-4 py-3">
        <span className="rounded-lg bg-brand-50 p-1.5 text-brand-700">
          <Bot className="size-4" aria-hidden />
        </span>
        <div className="min-w-0 flex-1">
          <h2 className="text-sm font-semibold text-slate-900">DevOps assistant</h2>
          <p className="text-xs text-slate-500">Answers from past tickets. It can be wrong.</p>
        </div>
        <button
          type="button"
          onClick={onClose}
          className="rounded-md p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
          aria-label="Close the assistant"
        >
          <X className="size-4" aria-hidden />
        </button>
      </header>

      <div className="flex-1 space-y-3 overflow-y-auto px-4 py-4" data-testid="chat-log">
        <Bubble role="assistant">{GREETING}</Bubble>
        {messages.map((m, i) => (
          <div key={i}>
            <Bubble role={m.role}>
              {(m.role === "assistant" && m.content ? <RichText text={m.content} /> : m.content) || (busy === "answer" && i === messages.length - 1 ? (
                <LoaderCircle className="size-4 animate-spin text-slate-400" aria-label="Thinking" />
              ) : null)}
            </Bubble>
            {m.role === "assistant" && m.content && (
              <div className="mt-1 flex flex-wrap items-center gap-2 pl-1 text-xs text-slate-500">
                {m.sources.length > 0 && (
                  <span>
                    From:{" "}
                    {m.sources.map((s, j) => (
                      <span key={s.id}>
                        {j > 0 && ", "}
                        <span className="text-slate-700">{s.title}</span>
                      </span>
                    ))}
                  </span>
                )}
                {m.id !== null && (
                  <span className="ml-auto flex gap-1">
                    <RateButton active={m.rating === "up"} label="Helpful" onClick={() => void rate(i, "up")}>
                      <ThumbsUp className="size-3.5" aria-hidden />
                    </RateButton>
                    <RateButton active={m.rating === "down"} label="Not helpful" onClick={() => void rate(i, "down")}>
                      <ThumbsDown className="size-3.5" aria-hidden />
                    </RateButton>
                  </span>
                )}
              </div>
            )}
          </div>
        ))}
        {error && <p className="text-xs text-rose-700" role="alert">{error}</p>}
        <div ref={bottom} />
      </div>

      <div className="border-t border-slate-100 p-3">
        {sessionId && (
          <Button
            variant="secondary"
            size="sm"
            className="mb-2 w-full"
            busy={busy === "draft"}
            disabled={busy === "answer"}
            onClick={() => void toTicket()}
          >
            <FilePlus2 className="size-3.5" aria-hidden /> Turn this into a ticket
          </Button>
        )}
        <form onSubmit={send} className="flex gap-2">
          <input
            value={input}
            onChange={(e) => setInput(e.target.value)}
            maxLength={4000}
            placeholder="e.g. my deploy hangs at the migration step"
            aria-label="Message"
            className="min-w-0 flex-1 rounded-lg border-0 px-3 py-2 text-sm shadow-sm ring-1 ring-slate-300 ring-inset placeholder:text-slate-400 focus:ring-2 focus:ring-brand-600 focus:outline-none"
          />
          <Button type="submit" size="sm" disabled={!input.trim() || busy !== null} aria-label="Send">
            <Send className="size-4" aria-hidden />
          </Button>
        </form>
      </div>
    </section>
  );
}

function Bubble({ role, children }: { role: "user" | "assistant"; children: React.ReactNode }) {
  return (
    <div className={cn("animate-rise-in flex", role === "user" && "justify-end")}>
      <div
        className={cn(
          "max-w-[85%] rounded-2xl px-3.5 py-2 text-sm whitespace-pre-wrap",
          role === "user" ? "bg-brand-700 text-white" : "bg-slate-100 text-slate-800",
        )}
        data-role={role}
      >
        {children}
      </div>
    </div>
  );
}

function RateButton({
  active,
  label,
  onClick,
  children,
}: {
  active: boolean;
  label: string;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={active}
      aria-label={label}
      title={label}
      className={cn(
        "rounded p-1 hover:bg-slate-100",
        active ? "text-brand-700" : "text-slate-400 hover:text-slate-700",
      )}
    >
      {children}
    </button>
  );
}
