# Gemini development pilot

**December 6, 2026 · 20 development tasks · 20 scored · 120 API attempts**

The gate prevented three task-level regressions on shared Critic–Repairer
proposals. The gated arm passed 18/20 tasks. The ungated arm passed 15/20, and
the initial solution passed 18/20. The gate accepted one proposal that improved
reserved-case coverage while leaving the task short of an all-case pass.

These are real Gemini results from the fixed development split. The synthetic
demo is separate. The **144-task held-out evaluation has not run**.

## Reserved test results

A task passes when all its reserved cases pass. A repair is a transition from
initial fail to final pass. A regression is a transition from initial pass to
final fail. All five methods have 20 paired observations against the initial
solution.

| Method | Tasks passed | Repairs | Regressions | Tasks losing any reserved case | Reserved cases passed | Case execution errors |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Initial solution | 18/20 (90%) | 0 | 0 | 0 | 16,792/16,810 | 7 |
| Self-repair | 18/20 (90%) | 0 | 0 | 1 | 16,783/16,810 | 15 |
| Critic–Repairer, ungated | 15/20 (75%) | 0 | 3 | 3 | 16,201/16,810 | 0 |
| Critic–Repairer, gated | 18/20 (90%) | 0 | 0 | 0 | 16,803/16,810 | 0 |
| Independent resampling | 18/20 (90%) | 0 | 0 | 0 | 16,792/16,810 | 7 |

No method turned an initially failing task into a full reserved-suite pass.
Self-repair's task pass count stayed level even though one task lost case
coverage. Resampling generated two fresh programs for every task and selected
the initial program on all 20 under the available-test rule.

## What changed with the gate

- The gate rejected three proposals that lost an available pass. All three
  would have turned an initially passing task into a reserved-suite failure.
  The gated arm passed three tasks the ungated arm failed, a paired difference
  of 15 percentage points. The ungated arm passed zero tasks the gated arm
  failed. The other 17 task outcomes agreed.
- The gate kept the initial source on 16 proposals that supplied no available
  improvement. None of those proposals would have produced a full repair.
- The accepted `HumanEval/32` proposal increased reserved passes from
  764/780 to 775/780. It eliminated the initial seven case execution errors,
  gained 11 case passes, and lost none. The five remaining failures kept the
  task from passing overall.

Large suites contribute more to the aggregate case pass counts. The task-level
comparison gives each task equal weight. This is one run on a small development split
with a single model and one repair round. The result gives evidence for
regression prevention under this gate and these tests. It leaves generalization
to the held-out evaluation and leaves behavior beyond the tests unmeasured.

## Usage and timing

The pilot used the free-tier `gemini-3.1-flash-lite` model for all 120
requests. Every attempt was a first attempt and returned HTTP 200 with a
`STOP` finish reason. There were zero retries and zero API errors. Reported
usage was 41,183 input tokens and 22,763 output tokens, totaling 63,946.
Observed peaks were 12 attempts and 6,549 reported input tokens in a trailing
minute. These stayed below the confirmed limits of 15 RPM and 250,000 input
TPM. The 120 attempts also stayed below both the 150-attempt study cap and the
project's 500 RPD limit.

| Method | Attributed attempts | Reported tokens | API response time |
| --- | ---: | ---: | ---: |
| Initial solution | 20 | 7,421 | 34.1 s |
| Self-repair | 40 | 20,007 | 72.2 s |
| Critic–Repairer, ungated | 60 | 36,686 | 167.5 s |
| Critic–Repairer, gated | 60 | 36,686 | 167.5 s |
| Independent resampling | 60 | 22,095 | 121.9 s |

Method rows attribute shared requests to each workflow that uses them. Global
API response time was 293.3 seconds for the 120 unique attempts. Recorded
selection and scoring elapsed time was 711.1 seconds, including 703.3 seconds
for selection and 7.8 seconds for scoring. Wall time between the first
selection session and the end of scoring was 721.7 seconds. Data preparation
and report export are outside these timings.

## Data and reproducibility

The prepared HumanEval+ v0.1.10 development data contains 241 available
cases and 16,810 reserved cases after exact-input deduplication and seven
reserved `find_zero` exclusions for `HumanEval/32`. The reference failed the
polynomial residual check on those seven cases. They were removed during
preparation, before any Gemini request. The accepted patch's five remaining
reserved failures are on cases that stayed in the suite.

The [pilot configuration](configs/pilot.json) and [architecture](ARCHITECTURE.md)
describe the procedure. The local HTML, JSON, CSV, and JSONL reports live under
`runs/pilot/report/`. They can be rebuilt from the local database with
`egr report`, which uses no Gemini calls. This summary contains aggregate
results and public task IDs. The local files retain candidate code and
per-attempt detail and are excluded from Git.
