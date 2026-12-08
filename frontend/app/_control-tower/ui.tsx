"use client";

import { useEffect, useRef, type ReactNode } from "react";

export type Risk = "High" | "Medium" | "Low";

const PATHS = {
  high: "M8 2.2 14.5 13.5h-13zM8 6.5v3.2M8 11.4v.2",
  medium: "M8 1.8 14.2 8 8 14.2 1.8 8zM8 5.2v3.4M8 10.5v.2",
  low: "M8 14.2A6.2 6.2 0 1 0 8 1.8a6.2 6.2 0 0 0 0 12.4zM5.2 8.1l1.9 1.9 3.7-3.8",
  close: "M3.5 3.5l9 9M12.5 3.5l-9 9",
  chat: "M2.5 3.5h11v7.5H7l-3 2.5V11H2.5z",
  run: "M13 8a5 5 0 1 1-1.5-3.6M13 2.5v2.4h-2.4",
  arrow: "M3 8h10M9.5 4.5 13 8l-3.5 3.5",
  send: "M2.5 8 13.5 2.8 10.8 13.4 8 9zM8 9l5.5-6.2",
  upload: "M8 10.5v-8M4.8 5.5 8 2.3l3.2 3.2M2.5 10.5v3h11v-3",
};

export function Icon({ name, size = 16 }: { name: keyof typeof PATHS; size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d={PATHS[name]} />
    </svg>
  );
}

export function RiskBadge({ risk }: { risk: Risk }) {
  const icon = risk.toLowerCase() as "high" | "medium" | "low";
  return (
    <span className={`ct-risk ct-risk-${icon}`}>
      <Icon name={icon} size={14} />
      {risk}
    </span>
  );
}

export function Section({
  title,
  note,
  actions,
  children,
}: {
  title: ReactNode;
  note?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="ct-section">
      <header className="ct-section-head">
        <div>
          <h2>{title}</h2>
          {note && <p>{note}</p>}
        </div>
        {actions}
      </header>
      {children}
    </section>
  );
}

/** Buttons that open the raw log lines behind a claim. */
export function Evidence({
  ids,
  onOpen,
  label,
}: {
  ids: string[];
  onOpen: (ids: string[], title: string) => void;
  label: string;
}) {
  if (!ids.length) return <span className="ct-muted">No log lines</span>;
  return (
    <button type="button" className="ct-link" onClick={() => onOpen(ids, label)}>
      {ids.length} log {ids.length === 1 ? "line" : "lines"}
    </button>
  );
}

/** Right-hand sheet on the native dialog element: focus trap and Escape for free. */
export function Sheet({
  open,
  title,
  onClose,
  children,
  footer,
}: {
  open: boolean;
  title: string;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal();
    if (!open && dialog.open) dialog.close();
  }, [open]);

  return (
    <dialog
      ref={ref}
      className="ct-sheet"
      aria-label={title}
      onClose={onClose}
      onClick={(event) => event.target === ref.current && onClose()}
    >
      <div className="ct-sheet-inner">
        <header>
          <h2>{title}</h2>
          <button type="button" className="ct-icon-button" onClick={onClose} aria-label="Close">
            <Icon name="close" />
          </button>
        </header>
        <div className="ct-sheet-body">{children}</div>
        {footer}
      </div>
    </dialog>
  );
}
