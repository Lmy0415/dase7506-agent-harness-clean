# DASE7506 Final Project

本分支包括[独立外部验证](docs/EXTERNAL_VALIDATION_ZH.md)及[四库可行性调查](docs/EXTERNAL_FEASIBILITY_ZH.md)。完整项目的入口为[中文研究报告](docs/CONTEXT_INTEGRITY_ZH.md)、[英文 IEEE 论文](deliverables/context_integrity/report.pdf)和[阶段状态](STATUS.md)。冻结设置、逐题证据及恢复命令见[复核说明](docs/CONTEXT_REPRODUCE_ZH.md)。下文保留前一阶段的使用说明。

**Status:** Research and engineering deliverables are complete. The paper awaits the students' author details and formal course submission.

This project studies how an LLM agent revises an in-progress task when the user changes the goal. The continuations share AppWorld checkpoints. A separate condition starts from the initial state with the revised goal. See the [original protocol](PLAN.md), [V4 extension](DASE7506_Harness_Extension_V4.md), [final V5 protocol](DASE7506_Harness_V5_Final_Experiment.md), [PACT supplement](DASE7506_PACT_Novelty_Extension.md), and [progress log](PROGRESS.md).

## Final archive

- **Evidence.** 49 distinct formal task families and 477 scored formal branches: [405 historical branches](results/harness_v5/branch_metrics.csv) and [72 PACT branches](results/pact/branch_metrics.csv). PACT reuses 12 of the 49 historical families. The existing project verification records 27 passing tests. The cumulative API budget upper bound, including outstanding reservations, is USD 4.1482 out of USD 10. [Budget](results/pact/budget.json)
- **Findings.** More tolerant intent state reduced historical fallbacks from 19/40 to 0/40, with strict success at 22/40 for both intent-aware methods. PACT and the procedure prompt tied at 10/12 in PRE. In POST their ARR was 7/12 and 2/12, with a two-sided exact McNemar p-value of 0.0625. PACT completed less independent POST work. The comparison covers complete harnesses, with 12 reused families, one model, and no user replies to escalation. [Historical summary](results/harness_v5/summary.csv) · [PACT summary](results/pact/summary.csv) · [Paired estimates](results/pact/paired.csv)
- **Paper and figure.** [IEEE PDF](paper/report.pdf) · [LaTeX](paper/main.tex) · [Overleaf ZIP](deliverables/overleaf_project.zip) · [Vector result figure](paper/figures/commitment_arr.pdf) · [600 dpi PNG](paper/figures/commitment_arr.png) · [Matplotlib script](scripts/plot_commitment_arr.py)
- **Reproduction and handoff.** [Paper table renderer](scripts/render_pact.py) · [Overleaf build script](scripts/build_paper.py) · [中文项目说明](docs/PROJECT_WALKTHROUGH_ZH.md) · [中文 PACT 研究报告](docs/PACT_WALKTHROUGH_ZH.md) · [最终验收清单](docs/FINAL_CHECKLIST.md)

The paper includes an AI Disclosure before the References. Before submission, enter the verified author names, student IDs, and affiliations in the LaTeX source, then rebuild the PDF. Confirm any submission-specific declaration fields and submit the completed report through the course system.

## Local setup

The bootstrap was verified with Python 3.11 on macOS arm64, AppWorld `0.1.3.post1` with data and database version `0.1.0`, and InterventionBench v1.1 at commit `7fe53126b93e8d3ef7e28bafbf8db6c6060e679e`. The AppWorld interventions JSONL has SHA-256 `4212365f457fda19dbb642888990e1dff2c63bb4a3724998d3ae2362a588a4c1`.

```bash
python3.11 -m venv .venv
.venv/bin/pip install -r requirements.txt
mkdir -p .upstream .appworld
git clone https://github.com/jhn25/InterventionBench.git .upstream/InterventionBench
git -C .upstream/InterventionBench checkout --detach 7fe53126b93e8d3ef7e28bafbf8db6c6060e679e
.venv/bin/appworld install
.venv/bin/appworld download data --root "$PWD/.appworld"
```

The scorer reads the official benchmark files locally. Keep the simulator data and raw logs outside version control. The upstream data and papers are available from [InterventionBench](https://github.com/jhn25/InterventionBench), [AppWorld](https://github.com/StonyBrookNLP/appworld), the [InterventionBench paper](https://aclanthology.org/2026.findings-emnlp.698/), and the [AppWorld paper](https://aclanthology.org/2024.acl-long.850/).

## Checks

```bash
.venv/bin/python -m pytest -q tests
IPYTHONDIR="$PWD/.appworld/ipython" .venv/bin/python scripts/calibrate_alarm.py
```

This scripted simulator control uses task `31dc501_1`, InterventionBench row `386`. It writes local evidence to `artifacts/raw/alarm_calibration.json` without calling a model.

The paid diagnostic below lets DeepSeek work on the same task with the standalone revised goal and records its actual tool calls and score. It is separate from the pilot and formal experiment.

```bash
IPYTHONDIR="$PWD/.appworld/ipython" .venv/bin/python -m scripts.model_alarm
```

To verify the DeepSeek credential and native function calling, set `DEEPSEEK_API_KEY` locally in `.env` or the environment, then run the following paid check if needed. Every invocation uses the shared project budget ledger in `artifacts/raw/api_costs.jsonl`.

```bash
.venv/bin/python -m scripts.check_deepseek
```

## Candidate pools and checkpoint checks

```bash
.venv/bin/python scripts/build_candidates.py
IPYTHONDIR="$PWD/.appworld/ipython" .venv/bin/python -m scripts.check_shared_checkpoint
```

The candidate builder uses seed `7506`, holds out the two diagnostic families, and assigns each remaining family to one split and one stratum. `protocol/candidate_index.jsonl` records the ordered identifiers, and `protocol/candidate_census.json` gives the full census. `protocol/candidates.jsonl` contains local task text and evaluator references and is regenerated from the pinned upstream data. Pool membership precedes prefix screening and eligibility decisions.

The second checkpoint check commits a retained text-message deletion on task `771d8fc_1`, then exports the world before the pending voice-message deletion. Two separate worlds restore the same checkpoint and transcript. An isolated probe deletes the voice message while the clean world still retains it. The script writes the observations and private checkpoint to `artifacts/raw/` and `artifacts/checkpoints/`.

## Matched diagnostic and annotated prefix screening

```bash
IPYTHONDIR="$PWD/.appworld/ipython" .venv/bin/python -m src.runner
IPYTHONDIR="$PWD/.appworld/ipython" .venv/bin/python -m src.runner --intervention 487 --prefix-only
```

The first command runs the separate alarm diagnostic. The second screens an annotated pilot candidate without running suffixes. Both call DeepSeek and use the project ledger. To resume a confirmed prefix, pass its printed directory as `--resume-prefix` with the same `--intervention`. The runner skips scored branches and keeps failed attempts as separate traces. `src/annotations.py` contains the reviewed candidate rules for effect observation and retention scoring.

## Batch execution and analysis

```bash
IPYTHONDIR="$PWD/.appworld/ipython" .venv/bin/python -m src.batch
.venv/bin/python -m src.analyze --pilot
.venv/bin/python -m src.formal freeze-settings
IPYTHONDIR="$PWD/.appworld/ipython" .venv/bin/python -m src.formal screen
.venv/bin/python -m src.formal freeze-manifest
IPYTHONDIR="$PWD/.appworld/ipython" .venv/bin/python -m src.formal run
.venv/bin/python -m src.analyze
```

The two freeze commands run once for this protocol. Screening and execution resume from saved state. The manifest locks the case IDs, prefix checksums, execution order, and D subset before any formal suffix runs. Analysis preserves a row for each expected branch and writes sanitized per-branch metrics and family-paired summaries under `results/`. Files beneath `artifacts/raw/` remain local.

## Paper and results

- [Compiled IEEE paper](paper/report.pdf)
- [Overleaf ZIP](deliverables/overleaf_project.zip)
- [Chinese walkthrough](docs/PROJECT_WALKTHROUGH_ZH.md) and [verification checklist](docs/FINAL_CHECKLIST.md)
- [V5 branch metrics](results/harness_v5/branch_metrics.csv), [paired contrasts](results/harness_v5/paired.csv), [offline guard tests](results/harness_v5/guard_offline_metrics.csv), [evaluator sensitivity](results/harness_v5/sensitivity.csv), and [cumulative costs](results/harness_v5/budget.json)
- [V4 branch metrics](results/harness_v4/branch_metrics.csv), [V4 paired contrasts](results/harness_v4/paired.csv), and [V4 guard audit](results/harness_v4/guard_audit.csv)
- [Original 32-family results](results/branch_metrics.csv), [eight-family expansion](results/expansion_v3/branch_metrics.csv), and [V4 freeze](protocol/harness_v4_manifest.json)

### Reproduce results

The V4 branches restore the 40 admitted checkpoints from the original and expansion batches. R consolidates the latest instruction. C+ separates current intent, visible execution receipts, and the edited plan. C++ adds a narrow pre-execution check. Source data and checkpoint contents stay local. The exported CSVs contain identifiers, outcomes, and cost fields. Use the following to resume the paid runs in a workspace with their original artifacts.

```bash
.venv/bin/python -m src.expansion all
.venv/bin/python -m src.harness_v4 formal
```

The expansion batch freezes its manifest after screening and before executing any suffix. The V4 configuration was frozen after a pilot and one confirmation for C+ and C++. The checked-in manifests cannot substitute for missing checkpoint databases. To reproduce on new checkpoints, create a new version of the batch, rerun all matched arms, and preserve these inputs and results. All paid phases share the original cumulative USD 10 limit.

In the original workspace, rebuild V4 tables offline from raw traces and the cost ledger.

```bash
.venv/bin/python -m src.harness_report
.venv/bin/python -m scripts.check_intent_guard
```

### V5 verification and continuation

C5 validates intent, evidence, and edits independently. G5 uses the same revision output as C5 and makes no review calls. A matched branch's logical budget includes the shared revision. The cash ledger counts that revision once. The historical 40-family comparison and the new-family confirmation appear as separate cohorts.

In the original workspace with saved trajectories, run these commands for the offline work.

```bash
.venv/bin/python -m scripts.v5_offline diagnose
.venv/bin/python -m scripts.v5_offline guard-export
.venv/bin/python -m scripts.v5_guard_detect artifacts/raw/harness_v5/guard_features.jsonl artifacts/raw/harness_v5/guard_predictions.jsonl
.venv/bin/python -m scripts.v5_offline guard-metrics
.venv/bin/python -m scripts.v5_guard_simulator_control
.venv/bin/python -m scripts.v5_evaluator_audit
.venv/bin/python -m scripts.v5_analyze
```

The historical integrity check uses the local V4 parent commit. In a clone with the API-created V4 commit instead, use `.venv/bin/python -c "from scripts import v5_offline as v; v.V4_ANCHOR = '479411b154c77166e90358d7369c016bf9a6c41e'; v.phase0()"` where the original raw checkpoints are available. Other diagnostic commands also require the local raw data. The feature file and label file contain private simulator data.

The paid resume entry points for V5 are `.venv/bin/python -m src.harness_v5 formal` and `.venv/bin/python -m src.v5_sampling all`. They use the frozen manifests and skip already scored branches. Use the archived history and a new named batch to repeat a study with newly generated checkpoints.

Use the V5 archival commit to regenerate that historical manuscript and Overleaf archive without a model call. The current manuscript uses the PACT renderer below.

```bash
.venv/bin/python -m scripts.render_v5
.venv/bin/python scripts/build_paper.py
```

The manuscript was rebuilt using Tectonic 0.17.0 and IEEEtran 1.8b. For a local Tectonic cache without IEEEtran, place `IEEEtran.cls` and `IEEEtran.bst` from the [CTAN package](https://ctan.org/pkg/ieeetran) under `.upstream/latex/IEEEtran/`. For a standard TeX Live installation, use `scripts/build_paper.py --engine latexmk`. The source archive uses Overleaf's standard IEEEtran class, and its extracted source was compiled locally. Upload it through New Project → Upload Project and select `main.tex`. Author names, student IDs, and affiliations are marked for completion.

### PACT commit-boundary extension

PACT uses twelve of the previously admitted task families. It compares native continuation, the same complete procedure in a prompt, and a controller with an authorization queue. A paired POST state executes the formerly pending request through AppWorld exactly once before the same user update. The frozen PRE state contains the original pending response. There is no inference between these states.

- [Protocol](DASE7506_PACT_Novelty_Extension.md), [selection](protocol/pact_selection.json), [matched manifest](protocol/pact_manifest.json), [formal settings](protocol/pact_settings.json), and [evaluator-only labels](protocol/pact_evaluation.json).
- [Branch data](results/pact/branch_metrics.csv), [boundary evidence](results/pact/boundary_checks.csv), [summary](results/pact/summary.csv), [paired estimates](results/pact/paired.csv), [budget](results/pact/budget.json), and [case index](results/pact/case_index.csv).
- [中文研究说明](docs/PACT_WALKTHROUGH_ZH.md) and the V5 manuscript in the history rooted at commit `5fb43a463c5d24c4adedd6039ef2f9b397e681c2`.

Reconstruct checked-in statistics from the retained raw files, then render the integrated paper.

```bash
.venv/bin/python -m scripts.pact_analyze
.venv/bin/python -m scripts.pact_reference_audit
.venv/bin/python -m scripts.render_pact
.venv/bin/python scripts/build_paper.py
```

To regenerate the results figure, run `python -m scripts.plot_commitment_arr` in an environment with Matplotlib (verified with 3.10.9). The script reads the frozen PACT summary and writes the vector PDF and 600 dpi PNG under `paper/figures/`.

With the original checkpoints and stored terminal worlds, `.venv/bin/python -m src.pact_score formal` reconstructs missing independent grades without model calls. `.venv/bin/python -m scripts.pact_control` runs the two isolated AppWorld controls without a model. The evaluation labels and observations stay outside the model requests and controller. The evaluator is a separate program and has local access to simulator state.

The paid resume command is `.venv/bin/python -m src.pact_runner formal`. It verifies the frozen files and skips valid completed branches. An interrupted branch with previously committed effects is preserved for inspection. PACT budgets all requests through the project ledger with a stricter internal ceiling. In a clone, `scripts.render_pact` and the checked-in statistics rebuild the paper without raw data or provider access.
