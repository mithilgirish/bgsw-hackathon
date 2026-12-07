# LogPulse — Model Training: What I Did and Why

*Chaitanya · Bosch LogPulse hackathon · answers for reviewers*

## 30-second pitch

I built the ML "brain" of LogPulse: models that read Hadoop job logs and **(1) detect abnormal behaviour,
(2) predict failure while the log is still being written, (3) name the failure type (disk full / machine down /
network disconnection) and (4) explain why, with the exact log events as evidence.** Everything is packaged as one
Python class plus a FastAPI service, so the agents and dashboard call it directly. Every number below comes from
cross-validation where a job is never in both training and test data.

---

## 1. The data and what I found in it

**Dataset:** `hadoop_loghub` (Loghub Hadoop, pre-parsed by AIT). It has 55 MapReduce jobs: 11 normal and 44 that
ran while a fault was deliberately caused. That gives 978 containers, each a sequence of event-template IDs
(349 templates such as *"Retrying connect to server…"*).

Three findings shaped the whole design:

| Finding | Why it matters | What I did |
|---|---|---|
| **75% of "abnormal" containers (612 / 811) are identical to normal ones** | Labels are per job, not per container; most containers of a faulty job never notice the fault | Evaluated at container level *and* job level; trained on "clean" labels |
| **The per-fault files used an older template list:** 118 sequences are missing events that the normal files have | A model would learn the parsing difference, not the fault | Took sequences from `hadoop_test_abnormal` and used the per-fault files only for labels |
| **No timestamps and no CPU/memory data** in this version | "Predict before failure" can't be based on wall-clock time | Early warning = prediction from the **first part of a log** (10–75%) |

I also found events that **never appear in normal runs**, such as connection retries, "Failed to renew lease" and
thread dumps. These became the human-readable evidence.

---

## 2. What I built and why each choice

| Component | What | Why this and not something else |
|---|---|---|
| **Features** | Count of each of the 349 events per container, plus sequence statistics (length, error-event ratio, longest repeat, distinct event pairs) | The standard representation for log anomaly detection; fast and explainable |
| **Novelty detector** | Flags events or event pairs never seen in normal runs | A 2024 review of these datasets shows simple methods are often as good as deep ones, and it is 100% explainable |
| **PCA, Isolation Forest** | Classic unsupervised baselines | Prove the comparison was done properly; catch unusual volumes |
| **DeepLog (LSTM)** | Predicts the next event from the last 10; an event outside the top 5 predictions is flagged | Learns event *order*, needs no failure labels, and points to the exact position where the log went wrong |
| **LightGBM failure model** | Probability that a container belongs to a failing job | Best choice for small tabular data (978 × 356); trains in seconds; built-in per-prediction explanations |
| **LightGBM early-warning model** | Trained on 25/50/75/100% prefixes of each log | Turns detection into *prediction* while the job is still running |
| **Failure-type models** | Container-level LightGBM and job-level logistic regression | Decide which runbook to recommend |
| **Job models** | Job detector (small LightGBM) and job failure type (logistic regression) | Job labels are clean, so job-level models use the most reliable signal |
| **Risk bands** | High / Medium / Low from cross-validated thresholds | Agents and dashboard need a decision, not a raw score |

**Deliberately not used:** BERT-style log models or LLM fine-tuning. With only 167 normal sequences they would
overfit, and a judge couldn't verify them. The LLM is used where it shines: the Advisor agent explaining our
outputs, using a summary that `summarize_for_llm()` produces.

**Unsupervised plus supervised:** the label-free detectors are the safety net for failure types never seen
before; the supervised models give the accuracy on known types.

---

## 3. How I evaluated (so the numbers can be trusted)

- **5-fold cross-validation grouped by job.** All containers of a job stay on the same side, so there is no
  leakage between near-identical containers.
- **Robustness check:** job-level choices were confirmed over **8 different random job splits** (mean ± std),
  because with only 11 normal jobs a single split is noisy.
- **No labels for unsupervised thresholds.** Each threshold is the 95th percentile of scores on held-out
  *normal* containers.
- **Two views of container metrics:** all containers, and "distinguishable" containers (excluding the 612 that
  are identical to normal ones).
- **Consistency check:** the packaged predictor reproduces the training pipeline exactly (largest difference
  0.00005).

---

## 4. How I improved performance (before → after)

| Step | Change | Before | After |
|---|---|---|---|
| 1 | Used the correct sequence file (template-version fix) | Model would learn a parsing artefact | Clean, consistent data |
| 2 | Anomaly threshold: max of normal scores → 95th percentile | DeepLog F1 0.22 (distinguishable) | **F1 0.65** |
| 3 | Job alarm needs ≥ 2 flagged containers instead of 1 | Almost every normal job flagged | Balanced job alarms |
| 4 | **Clean-label training** (dropped training containers identical to normal ones) | ROC-AUC 0.77, F1 0.76 | **ROC-AUC 0.91, F1 0.86** |
| 5 | Failure type from a **job-level model** instead of averaging containers | 61% (below the 64% baseline) | 82% |
| 6 | Added "share of containers containing each event" features | 82% | **86% ± 3%** |
| 7 | Job detector: max container probability → logistic regression → **LightGBM** | ROC-AUC 0.72 | **0.81 ± 0.03** |
| 8 | Job alarm threshold picked over 8 splits instead of the default 0.5 | 42% of normal jobs flagged | ~20% flagged, ~75% of faulty jobs caught |
| 9 | Evidence shown only when a detector actually fired | Normal jobs showed misleading "evidence" | Clean summaries for the Advisor |

**Tried and rejected** (no gain beyond noise across random splits): event-pair features for the failure model
(+0.007 AUC for 600 extra features), feeding anomaly scores into the failure model (slightly worse), and
averaging two job detectors.

---

## 5. Final results

| What | Result |
|---|---|
| Anomaly detectors, distinguishable containers (ROC-AUC) | Novelty 0.78 · PCA 0.86 · Isolation Forest 0.85 · DeepLog 0.80 |
| DeepLog at ~7% false alarms | Catches 67% of network-disconnection and 53% of machine-down containers |
| Failure model, distinguishable containers | ROC-AUC **0.91**, F1 0.86 |
| Early warning | 25% of log seen: ROC-AUC 0.84 · 75% seen: 52% of faulty containers at High risk with 5% false alarms |
| Failure type per job | **86% ± 3%** (majority baseline 64%) |
| Job failure detection | ROC-AUC **0.81 ± 0.03** |
| Demo | All 4 demo jobs correct (normal → Low; disk, machine, network → High with the correct type) |
| Speed | ~0.5 s per job (15–20 containers) on a laptop CPU |

Example evidence for a network fault: *"Retrying connect to server … Already tried N times"* and *"Connection was
forcibly closed by the remote host"*, events that never appear in normal runs.

---

## 6. Deliverables

- **4 notebooks:** data and EDA → anomaly detection → failure prediction → export and inference. All run end to
  end in about 3–5 minutes.
- **`src/logpulse_inference.py`:** `LogPulsePredictor.analyze_container()` / `analyze_job()` return JSON with
  risk, probability, failure type, evidence, top reasons and recommendations. It also validates inputs.
- **`src/api.py`:** FastAPI service (`/api/analyze/job`, `/api/analyze/container`, `/api/models/info`,
  `/health`).
- **`summarize_for_llm()`:** factual context for the Advisor agent.
- **`models/model_card.json`:** all metrics, library versions and limitations. **`tests/`:** smoke tests.

---

## 7. Likely reviewer questions — short answers

**Why is container-level accuracy on *all* containers low?**
75% of containers in faulty jobs are identical to normal ones, because the labels are per job. No model can
separate identical inputs, so I report job-level metrics and the "distinguishable" subset openly.

**How do you predict *before* failure without timestamps?**
The early-warning model is trained on partial logs. With a quarter of a container's log it already ranks faulty
containers at 0.84 ROC-AUC. With the raw timestamped logs, the same approach extends to time-to-failure.

**Why LightGBM and not deep learning?**
978 rows of tabular counts is LightGBM's home ground: accurate, fast, and explainable per prediction. Deep
learning is used where order matters (DeepLog).

**How do you avoid data leakage?**
Splits are grouped by job, thresholds are set without test labels, and model choices were confirmed over
8 random splits.

**How is it explainable?**
Three layers: events never seen in normal runs, DeepLog's "unexpected at position N, expected X", and LightGBM
feature contributions, all shown as readable template text.

**How does it connect to the agents?**
The Anomaly, Prediction and Root-cause agents call `analyze_job` (or the API). The Advisor LLM receives
`advisor_context` and the runbook recommendations for the predicted failure type.

**What are the limitations?**
- Only 11 normal jobs, so job-level metrics have high variance.
- The labels are noisy.
- There are no metrics or timestamps in this dataset version.
- New log templates require re-parsing.

**What would you do next?**
- Use the raw timestamped Hadoop logs for an event timeline and time-to-failure.
- Add CPU/memory metrics if available.
- Validate on a second dataset (e.g. BGL).
- Retrain as new normal runs are collected.
