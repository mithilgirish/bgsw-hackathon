export default function EvaluationPage() {
  return (
    <div className="min-h-screen bg-slate-950 px-4 py-6 sm:px-6">
      <div className="mx-auto max-w-7xl space-y-6">
        <div>
          <h1 className="text-xl font-semibold text-white">
            Model Benchmarks &amp; Parallel Speedup
          </h1>
          <p className="text-sm text-slate-400">
            Offline ML metrics from <code>evaluation_report.json</code> and execution latency comparison.
          </p>
        </div>

        <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
          <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
            <p className="text-xs text-slate-400">Anomaly Classifier (Macro-F1)</p>
            <p className="mt-1 text-2xl font-semibold text-cyan-400">--</p>
          </div>
          <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
            <p className="text-xs text-slate-400">Early-Warning Lead Time</p>
            <p className="mt-1 text-2xl font-semibold text-amber-400">--</p>
          </div>
          <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
            <p className="text-xs text-slate-400">Parallel Speedup</p>
            <p className="mt-1 text-2xl font-semibold text-emerald-400">--</p>
          </div>
        </div>

        <div className="flex h-64 items-center justify-center rounded-xl border border-slate-800 bg-slate-900 p-4 text-xs text-slate-500">
          Confusion matrix &amp; sequential vs. parallel runtime chart placeholder
        </div>
      </div>
    </div>
  );
}
