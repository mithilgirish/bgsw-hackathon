"use client";

import "./_control-tower/control-tower.css";

export default function Error({ retry }: { error: Error & { digest?: string }; retry: () => void }) {
  return (
    <div className="ct">
      <main className="ct-wrap">
        <div className="ct-failure" role="alert">
          <h1>This page could not be shown</h1>
          <p>Something in the page failed to render. Try again, or reload the page.</p>
          <button type="button" className="ct-button" onClick={() => retry()}>Try again</button>
        </div>
      </main>
    </div>
  );
}
