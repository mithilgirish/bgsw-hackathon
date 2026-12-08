/** `model_card.json`, written by the training notebooks next to the models. */
import type { TrainedModelSection } from "@/types/evaluation";

export interface Scores {
  precision: number;
  recall: number;
  f1: number;
  roc_auc: number;
  pr_auc: number;
}

export type ModelRow = Scores & { model: string; level: string };

export interface ModelCard {
  name: string;
  dataset: string;
  evaluation: string;
  models: Record<string, string>;
  limitations: string[];
  metrics: {
    anomaly_detectors: ModelRow[];
    failure_prediction: ModelRow[];
    failure_type_container: { container_macro_f1: number; container_accuracy: number; job_accuracy: number; n_jobs: number };
    job_level: {
      job_detector_main_split: Scores;
      job_detector_roc_auc_mean: number;
      job_type_accuracy_main_split: number;
      job_type_accuracy_mean: number;
      job_type_accuracy_std: number;
      job_type_macro_f1_mean: number;
      majority_baseline: number;
      n_jobs: number;
      n_normal_jobs: number;
    };
  };
}

/** The card, or null when there is none to show. */
export async function modelCard(signal?: AbortSignal): Promise<ModelCard | null> {
  const response = await fetch("/model-card", { signal, cache: "no-store" });
  if (!response.ok) return null;
  const card = (await response.json()) as ModelCard;
  const m = card?.metrics;
  const complete =
    Array.isArray(card?.limitations) &&
    Array.isArray(m?.anomaly_detectors) &&
    Array.isArray(m.failure_prediction) &&
    m.failure_type_container &&
    m.job_level?.job_detector_main_split;
  return complete ? card : null;
}

/** Whether the card describes the same training run as the backend's report. */
export function matches(card: ModelCard, report: TrainedModelSection) {
  const job = card.metrics.job_level;
  return (
    Math.abs(job.job_type_accuracy_mean - report.failure_type_accuracy) < 0.001 &&
    Math.abs(job.job_detector_roc_auc_mean - report.job_detector_roc_auc) < 0.001
  );
}
