"use client";

import { useRef, useState, type FormEvent } from "react";
import { apiFor } from "@/lib/logpulse/api";
import type { ChatTurn, Citation, LogLine, ResultPayload } from "@/types/contracts";
import { clock, humanize } from "./format";
import { Icon, Sheet } from "./ui";

export interface Inspection {
  title: string;
  lines: (LogLine | Citation)[];
  missing: number;
}

export function LogInspector({ inspection, onClose }: { inspection: Inspection | null; onClose: () => void }) {
  return (
    <Sheet open={inspection !== null} title={inspection?.title ?? "Log lines"} onClose={onClose}>
      {inspection?.lines.map((line) => (
        <article key={line.event_id} className="ct-log">
          <p className="ct-muted">
            <strong>{line.level}</strong> · {clock(line.timestamp)}
            {"node" in line && ` · ${line.node}`} · {line.event_id}
          </p>
          {/* Log text is untrusted: rendered as text only. */}
          <pre>{line.raw_line}</pre>
          {"stack_trace" in line && line.stack_trace && (
            <details>
              <summary>Stack trace</summary>
              <pre>{line.stack_trace}</pre>
            </details>
          )}
        </article>
      ))}
      {inspection && inspection.missing > 0 && (
        <p className="ct-muted">{inspection.missing} cited lines were not included in the result.</p>
      )}
    </Sheet>
  );
}

interface Message extends ChatTurn {
  citations?: Citation[];
  provider?: string;
  fallback?: boolean;
  failed?: boolean;
}

const STARTERS = ["What is wrong with my logs?", "Which node is most at risk?", "What should I do next?"];

/** Mounted per run, so a new analysis starts a new conversation. */
export function Advisor({
  open,
  result,
  onClose,
  onCite,
}: {
  open: boolean;
  result: ResultPayload;
  onClose: () => void;
  onCite: (citation: Citation) => void;
}) {
  const [messages, setMessages] = useState<Message[]>([]);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const end = useRef<HTMLDivElement>(null);

  const ask = async (question: string) => {
    const message = question.trim();
    if (!message || busy) return;
    // The backend rejects history entries over 4,000 characters.
    const history = messages
      .filter((m) => !m.failed)
      .map(({ role, content }) => ({ role, content: content.slice(0, 4000) }));
    setMessages((list) => [...list, { role: "user", content: message }]);
    setDraft("");
    setBusy(true);
    let reply: Message;
    try {
      const response = await apiFor(result.application_id).chat({ run_id: result.run_id, message, history: history.slice(-8) });
      reply = {
        role: "assistant",
        content: response.answer,
        citations: response.citations,
        provider: response.provider_used,
        fallback: response.fallback_used,
      };
    } catch (error) {
      reply = {
        role: "assistant",
        content: error instanceof Error ? error.message : "The Advisor did not answer.",
        failed: true,
      };
    }
    setMessages((list) => [...list, reply]);
    setBusy(false);
    requestAnimationFrame(() => end.current?.scrollIntoView({ block: "end" }));
  };

  const submit = (event: FormEvent) => {
    event.preventDefault();
    void ask(draft);
  };

  return (
    <Sheet
      open={open}
      title="Ask the Advisor"
      onClose={onClose}
      footer={
        <form className="ct-chat-form" onSubmit={submit}>
          <input
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            placeholder="Ask about this run"
            aria-label="Question for the Advisor"
            maxLength={2000}
          />
          <button type="submit" className="ct-button" disabled={busy || !draft.trim()} aria-label="Send">
            <Icon name="send" />
          </button>
        </form>
      }
    >
      {!messages.length && (
        <div className="ct-starters">
          <p className="ct-muted">
            Answers come from this run&apos;s results and cite the log lines they rely on.
          </p>
          {STARTERS.map((question) => (
            <button key={question} type="button" className="ct-button-quiet" onClick={() => ask(question)}>
              {question}
            </button>
          ))}
        </div>
      )}
      <div aria-live="polite">
        {messages.map((message, index) => (
          <div key={index} className={`ct-message ct-message-${message.role}`}>
            <p className={message.failed ? "ct-inline-error" : undefined}>{message.content}</p>
            {message.citations && message.citations.length > 0 && (
              <ul className="ct-citations">
                {message.citations.map((citation) => (
                  <li key={citation.event_id}>
                    <button type="button" onClick={() => onCite(citation)}>
                      {citation.level} {clock(citation.timestamp)}
                    </button>
                  </li>
                ))}
              </ul>
            )}
            {message.provider && (
              <p className="ct-muted">
                {humanize(message.provider)}
                {message.fallback && " (fallback)"}
              </p>
            )}
          </div>
        ))}
        {busy && <p className="ct-muted">Reading the evidence…</p>}
        <div ref={end} />
      </div>
    </Sheet>
  );
}
