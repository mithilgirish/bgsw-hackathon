import Link from "next/link";
import "./_control-tower/control-tower.css";

export default function NotFound() {
  return (
    <div className="ct">
      <main className="ct-wrap">
        <div className="ct-failure">
          <h1>Page not found</h1>
          <p>
            Go to the <Link href="/" className="ct-link">Dashboard</Link>.
          </p>
        </div>
      </main>
    </div>
  );
}
