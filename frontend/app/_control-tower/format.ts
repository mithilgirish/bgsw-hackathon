const NAMES: Record<string, string> = {
  disk_full: "Disk full",
  machine_down: "Machine down",
  network_disconnection: "Network disconnection",
  none: "No failure",
  unclassified: "Unclassified problem",
};

const TTF_REASONS: Record<string, string> = {
  no_upward_trend: "No rising trend in the data",
  insufficient_data: "Not enough data to forecast",
  threshold_exceeded: "Already past the failure threshold",
  forecast: "Forecast from the error trend",
  task_timeout: "From the warning until Hadoop times the silent task out",
};

export function humanize(value: string): string {
  const text = NAMES[value] ?? value.replaceAll("_", " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** Log timestamps carry no time zone, so show them exactly as written. */
export const clock = (timestamp: string) => timestamp.slice(11, 19);
export const day = (timestamp: string) => timestamp.slice(0, 10);

export function duration(seconds: number): string {
  if (seconds < 60) return `${Math.round(seconds)} s`;
  const minutes = Math.floor(seconds / 60);
  const rest = Math.round(seconds % 60);
  return rest ? `${minutes} min ${rest} s` : `${minutes} min`;
}

const WARNING_SOURCES: Record<string, string> = {
  silent_task: "A task went silent",
  model: "Early-warning model",
  baseline: "Rise in warnings and errors",
};
export const warningSource = (source: string | null) => (source ? (WARNING_SOURCES[source] ?? humanize(source)) : "");

/** Positive means the warning came before the failure started. */
export function warningLead(seconds: number | null) {
  if (seconds === null) return "Not measured";
  return seconds >= 0 ? `${duration(seconds)} ahead` : `${duration(-seconds)} after onset`;
}

export const milliseconds = (ms: number) =>
  ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`;

export const percent = (ratio: number) => `${Math.round(ratio * 100)}%`;
export const count = (value: number) => value.toLocaleString("en-US");

export function timeToFailure(seconds: number | null, status: string) {
  const reason = TTF_REASONS[status] ?? humanize(status);
  if (status === "threshold_exceeded") return { value: "Now", reason };
  if (seconds === null) return { value: "No estimate", reason };
  return { value: `~${duration(seconds)}`, reason };
}
