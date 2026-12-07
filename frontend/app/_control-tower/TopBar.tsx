"use client";

import Link from "next/link";
import type { ReactNode } from "react";
import { api } from "@/lib/logpulse/api";

const PAGES = [
  { href: "/", label: "Control Tower" },
  { href: "/evaluation", label: "Evaluation" },
] as const;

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
            <strong>LogPulse</strong> {PAGES.find((page) => page.href === current)?.label}
          </p>
          <nav aria-label="Pages">
            {PAGES.map((page) => (
              <Link key={page.href} href={page.href} aria-current={page.href === current ? "page" : undefined}>
                {page.label}
              </Link>
            ))}
          </nav>
          <span className={`ct-source ct-source-${api.mode}`}>
            {api.mode === "live" ? "Live backend" : "Sample data"}
          </span>
          {children}
        </div>
      </header>
    </>
  );
}
