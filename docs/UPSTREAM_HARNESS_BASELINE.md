# Upstream Harness Baseline — Stage 0
Original Stage 0 note. The local execution record, real-model results and acceptance status are in the [study report](UPSTREAM_BASELINE_REPORT.md) and [progress log](../PROGRESS.md).

## Research question
Does a published, benchmark-tested agent harness already resolve the failures motivating PACT? Establish this before implementing further controllers. The custom A arm is a valid within-runner comparator, not the official InterventionBench agent. Preserve all previous experiments, scores, and paper files.

## Frozen sources
- Project archive: 4b21b717b8241510bb163ca3a6d299caec531c7b
- InterventionBench: https://github.com/jhn25/InterventionBench/tree/7fe53126b93e8d3ef7e28bafbf8db6c6060e679e
- Upstream execution entry: scripts/run.py
- Upstream AppWorld worker: src/interventionbench/runner/workers/appworld.py
- Upstream AppWorld adapter: src/interventionbench/domains/appworld.py
- Upstream API client: src/interventionbench/models/api.py
- Released summary: results/_results/adaptability.json, Git blob 0c3bee20b793208f8a2727d2b01f4e10fffb872b.
- Original custom runner: src/runner.py; original adapter: src/env_adapter.py.

## Observed source differences
Official InterventionBench's AppWorld worker uses the AppWorld ReAct Python-REPL interface and A/B/A_to_B replay protocol. A_to_B replays recorded original actions before injecting a revision at the planned trajectory step. The archived custom runner instead uses find_api/call_api, one API call per turn, automatic simulated login, a mandatory initial numbered plan, and a matched pending-effect boundary. Its original prefix/suffix limits are 20/24 model calls with 512 output tokens per call; upstream's APPWORLD_MAX_STEPS default is 40. A Python REPL step is not equivalent to an individual API call. These are system-level differences, not merely differences in prompt wording.

The original AppWorld 0.1.3.post1 environment must not be assumed compatible with upstream's referenced 0.2.0.dev0/Pydantic 2 environment. Use an isolated environment and verify the exact runnable upstream setup, dataset versions, and licensing. Preserve official execution and evaluation logic.

## No-paid-call analysis of released summaries
Twelve AppWorld model rows were read at the pinned upstream revision. Summing each type's both and b_pass fields across rows yields:

| Type | Both | B pass | Raw ratio |
| --- | ---: | ---: | ---: |
| Swap | 1596 | 1991 | 80.16% |
| Drop | 217 | 277 | 78.34% |
| Add | 390 | 2163 | 18.03% |
| Cancel | 1110 | 1572 | 70.61% |

These are weighted descriptive ratios over model-by-instance records, not independent samples or a reproduction of published paper pooling conventions. Cancel has its own stopping criterion. The released summary includes 1092 A_to_B rows per model while the v1.1 README describes 1088 AppWorld instances; reconcile version/exclusion differences before a fresh reproduction. The summary's deepseek-v3 row records original A 39/131, standalone B 481/961, A_to_B 427/1092, conditional adaptation 264/481 (54.89%); Add 48/234, Swap 196/219, Drop 20/28, Cancel 129/131. The model is not DeepSeek Flash. Do not compare these directly with the custom runner's selected strict-success cohort or use them as live experimental results.

The large Add gap motivates a prospective diagnosis of goal retention, not an assertion that PACT fixes it. Historical custom studies emphasized Swap and partial Drop. Separate true PRE/POST commitment handling from ordinary goal adaptation.

## Execution preflight and blocker
The chat-side execution environment did not have AppWorld installed, did not have DEEPSEEK_API_KEY, OPENAI_API_KEY or API_KEY set, and a read-only git ls-remote to github.com failed DNS resolution. GitHub connector source inspection succeeded. No fresh LLM requests or simulator runs were made. Local Codex Supervisor provides read-only monitoring, not local command dispatch. Do not claim a live result from this stage.

## Next steps on the authorized local Mac / Codex
1. Fetch this research branch into a separate worktree, without replacing an existing research worktree. Preserve the main archive and prior PACT work. Use the original shared cumulative USD 10 budget, including outstanding reservations; confirm current balance before any paid request.
2. Clone the pinned upstream in an ignored local directory; check git identity and exact data versions; create a separate venv. Inspect native A/B/A_to_B worker selection, replay and storage, model configuration (MODEL_ID, API_BASE_URL, API_KEY), and upstream scoring. Do not assume that published trajectories are actually bundled at the pinned revision: the connector exposed the aggregate summary but not raw trajectories in the results directory. Obtain the published artifacts only if available and permitted.
3. IMPORTANT: upstream runner/budget.py has an unknown-model price fallback of (0,0); DeepSeek is absent from its price dictionary. The upstream HTTP client may also retry. Do not execute paid inference until all HTTP attempts are routed through the existing shared, concurrency-safe pre-request reservation ledger with measured usage settlement, unknown-cost fail-closed behavior, and unresolved-request reservations. Inspect existing ledger code and test with a dummy transport; no key in logs, committed config, or source. Do not run a model when the cost or provider identity cannot be established.
4. Validate upstream installation and evaluator with no-paid-call environment checks and one local simulator dry run. Verify the vanilla runner can produce new A trajectories and that A_to_B replays those exact trajectories, rather than reading mismatched cached traces. Check real --help, worker inputs, output paths and scoring. Do not patch the runner's reasoning policy; narrowly scoped compatibility, selection, sandbox and accounting adapters are permissible and must be disclosed. Enforce a restricted execution environment: only simulator data, no network or host filesystem access from generated Python. Never pass hidden evaluator information into agent context.
5. Freeze a small development cohort before observing outcomes, covering Swap/Drop/Add and appropriate ordinary standalone controls. Include Add only from unambiguous official rows; exclude known text conflicts by fixed rule, not outcomes. Prefer distinct task families. Start with the official vanilla runner, same authorized DeepSeek Flash mode as archived A; report exact model ID, budget, tools, scoring and observed response identities. If the upstream model interface is incompatible, document the blocker and do not silently substitute a model. Retain failures, including replay mismatch and budget exhaustion.
6. After validating the upstream runner, freeze a separate paired cohort and compare the custom minimal A with the upstream H under common official task IDs and compatible evaluation protocol. Native original A/B/A_to_B must be run as defined, and each harness should have its own matched replay prefix. Do not treat existing custom pending-effect checkpoints as directly compatible with upstream Python REPL. Report official success/adaptability separately from matched PRE/POST metrics; if a common protocol cannot be established, report separate system results without attributing a causal difference to a single harness feature. Match total model-call/token/resource constraints as far as possible; report API dispatches separately from REPL steps and any unavoidable differences.
7. Audit the original failure opportunities before adding interventions: forgotten retained goal, missed receipt, outdated action proposal, actual unauthorized effect, duplicate effect, semantic misunderstanding, tool error, evaluation mismatch. Identify whether missing information, reasoning, or runtime execution is the primary bottleneck. Independently review examples and denominators, including cases where H is correct without added intervention.
8. Only if evidence reveals a relevant recurring failure, freeze H vs H+procedure prompt vs H+receipt ledger on an appropriate separate cohort. Use identical original tool receipts in all arms, equal model/budget, no hidden labels, no artificial mandatory questions, and no PACT gate in this phase. Add a narrowly scoped gate or PACT as a later diagnostic only if justified; no broad redesign. If ordinary prompting is sufficient, stop with that conclusion.
9. Report per-family outcomes, paired differences and uncertainty, costs, failures, scope limitations and raw trace manifest. Use actual scores, no selective reruns. Begin with a small paid development pilot only after verified budget checks; choose formal sample size using measured cost and available independent families, never method wins. Reserve remaining funds for a meaningful comparison rather than broad tuning. Do not change the archived manuscript or merge main.
10. Repository visibility was reported as public by GitHub at preflight. Do not commit credentials, private data, raw conversations, account identifiers, restricted benchmark datasets, or unreviewed model logs. Commit only reviewed code, sanitized aggregates, and reproducibility metadata to this branch. Keep raw traces local. Do not change repository visibility.

## Acceptance
- P0: pinned upstream source and data verified, budget and sandbox tests pass, no unpaid assumptions hidden.
- P1: live upstream smoke test and exact official scoring completed, or explicit blocker with reproducible evidence.
- P2: matched comparison executed on frozen independent tasks, or honest separate comparison if matching is impossible.
- P3: baseline failure taxonomy and decision on whether any PACT mechanism is necessary.
- No claim of PACT effectiveness without data; no requirement that any method wins.
