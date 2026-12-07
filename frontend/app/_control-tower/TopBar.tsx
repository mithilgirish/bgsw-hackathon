"use client";

import Image from "next/image";
import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";
import { api, type BackendStatus } from "@/lib/logpulse/api";
import logoIcon from "../icon.svg";

const PAGES = [
  { href: "/", label: "Dashboard" },
  { href: "/evaluation", label: "Evaluation" },
] as const;

const SOURCES: Record<BackendStatus | "checking", string> = {
  checking: "Connecting",
  ready: "Live backend",
  no_data: "Backend has no data",
  offline: "Backend offline",
};
const CHECK_EVERY_MS = 15_000;

/** What the page is showing: sample data, or the live backend and whether it can be reached. */
function Source() {
  const [status, setStatus] = useState<BackendStatus | "checking">("checking");

  useEffect(() => {
    if (api.mode === "sample") return;
    const controller = new AbortController();
    const check = () =>
      void api.status(controller.signal).then((next) => {
        if (!controller.signal.aborted) setStatus(next);
      });
    check();
    const timer = setInterval(check, CHECK_EVERY_MS);
    return () => {
      controller.abort();
      clearInterval(timer);
    };
  }, []);

  if (api.mode === "sample") return <span className="ct-source ct-source-sample">Sample data</span>;
  return (
    <span className={`ct-source ct-source-${status}`} role="status">
      {SOURCES[status]}
    </span>
  );
}

export function TopBar({
  current,
  children,
}: {
  current: (typeof PAGES)[number]["href"];
  children?: ReactNode;
}) {
  return (
    <>
      <div className="ct-supergraphic" aria-hidden="true" />
      <header className="ct-topbar">
        <div className="ct-wrap">
          <p className="ct-brand">
            <Image src={logoIcon} alt="LogPulse" width={28} height={28} />
            {PAGES.find((page) => page.href === current)?.label}
          </p>
          <nav aria-label="Pages">
            {PAGES.map((page) => (
              <Link key={page.href} href={page.href} aria-current={page.href === current ? "page" : undefined}>
                {page.label}
              </Link>
            ))}
          </nav>
          <Source />
          {children}
        </div>
      </header>
    </>
  );
}
