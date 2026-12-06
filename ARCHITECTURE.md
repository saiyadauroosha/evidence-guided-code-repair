# Architecture

The experiment asks whether a gate based on available tests changes the effect
of a proposed repair. The gated and ungated Critic–Repairer arms share the same
initial source and the same patch. Their only difference is whether the gate
gets to choose between the two. The [status log](STATUS.md) records which parts
have been verified.

## Data and execution flow

```mermaid
flowchart LR
    A["Pinned HumanEval+ archive"] --> P["Prepare reference outputs in Docker"]
    P --> V["Available base cases"]
    P --> H["Reserved plus cases"]
    V --> R["Run generation and selection"]
    M["Gemini"] <--> R
    R --> F["Freeze candidate choices in SQLite"]
    F --> S["Score frozen choices"]
    H --> S
    S --> O["Export report, charts, and examples"]
```

1. **Prepare.** `egr prepare` verifies the [HumanEval+ v0.1.10 release](https://github.com/evalplus/humanevalplus_release/releases/tag/v0.1.10)
   against SHA-256 `272720b90ac375502c8ed23cd791c2a93dfb22a911641a494da74a426c09f101`.
   It checks the 164 task IDs and prepares all 20 development tasks. The
   [fixed split](configs/humanevalplus-split.json) ranks IDs by the SHA-256 of
   `egr-split-v1:<task_id>` and reserves the remaining 144 IDs for later
   evaluation. The benchmark archive supplies the specification, function
   name, reference implementation, positional inputs, and numeric tolerance.
   Preparation runs the reference separately in Docker to compute expected
   outputs. It writes `available.json` and `reserved.json` with their hashes in
   `manifest.json`. Duplicate inputs within each suite and exact base-input
   duplicates in the plus suite are removed. The prepared files omit reference
   source. The polynomial-root oracle uses `math.fsum` to give consistent
   summation across supported host Python versions. When the reference returns a
   root that fails this oracle on a reserved case, preparation excludes the case
   and logs the count by task in the manifest. Preparation verified 241 available
   and 16,810 reserved cases, with seven reserved `HumanEval/32` exclusions.
2. **Select.** `egr run` reads available cases and verifies the prepared-data
   manifest. The initial and resample prompts contain the specification and
   entry point. Repair prompts add the initial source and bounded available
   feedback, including the pass count and up to five failing input examples.
   Critic–Repairer also passes its critique to the repair call. The host compares
   results to expected outputs and gives the model test statuses and inputs
   without the expected outputs, raw execution logs, or reserved cases.
3. **Freeze and score.** The controller writes each task's method choices and
   gate reason to SQLite. After all task choices are recorded, it saves their
   digest. `egr score` checks that digest and the original runner identity
   before reading the reserved cases. It executes each distinct chosen source
   once per task on the reserved suite and records the results for every method
   that chose it. Scoring uses Docker and makes zero model requests.

The base/plus boundary separates the evidence used for a decision from the
evidence used to measure it. The development/evaluation ID boundary serves a
different purpose. A pilot scored on reserved plus cases still uses development
tasks. Public task descriptions may include examples, and public benchmark
material may have appeared in model training.

## Methods and acceptance

| Arm | How its output is chosen | Logical requests per task |
| --- | --- | ---: |
| Initial | Retain the shared initial sample | 1 |
| Self-repair | Use one revision generated with available execution feedback | 2 |
| Critic–Repairer, ungated | Use the patch produced from the feedback and a separate critique | 3 |
| Critic–Repairer, gated | Use that same patch if it passes the gate, otherwise keep the initial source when available | 3 |
| Independent resampling | Sample twice more using the original prompt. Retain the improving candidate with the most available passes, subject to preserving the initial passes | 3 |

The gate compares case-level statuses. If a previously passing case stops
passing, it rejects the patch even if the total improves. Otherwise the patch
must add at least one pass. A tie retains the initial source. Resampling also
preserves the initial passes and breaks ties between improving resamples in
generation order. Missing outputs from failed requests are recorded as
unavailable. A returned program that errors in execution is scored as a program
with execution errors.

One round permits one self-repair proposal and one Critic–Repairer proposal.
The critique and revision are separate calls within that round. The shared
initial call, self-repair, critique, Critic–Repairer revision, and two fresh
samples total six distinct first attempts per task. At 20 tasks that is 120
planned first attempts plus at most 30 retries. Method-attributed calls and
tokens overlap. The resampling and Critic–Repairer workflows have the same
logical request count, with potentially different prompt lengths, output
lengths, and latency.

## Runtime and persistence

| Component | Responsibility |
| --- | --- |
| [`cli.py`](src/evidence_repair/cli.py) and [`settings.py`](src/evidence_repair/settings.py) | Command entry points, fixed protocol and budget, configuration validation, and local key loading |
| [`benchmark.py`](src/evidence_repair/benchmark.py) | Dataset checks, oracle preparation, and host-side comparison, including numeric tolerance and a polynomial-root check for `find_zero` |
| [`sandbox.py`](src/evidence_repair/sandbox.py) and [`worker.py`](src/evidence_repair/worker.py) | Docker lifecycle and execution. The worker gets source, entry point, and positional arguments. It sends bounded JSON values or error markers back to the host |
| [`protocol.py`](src/evidence_repair/protocol.py) and [`experiment.py`](src/evidence_repair/experiment.py) | Prompt construction, acceptance, resume orchestration, checkpoints, and final scoring |
| [`gemini.py`](src/evidence_repair/gemini.py) | One explicit HTTPS request per attempt, exact configured model and generation settings, response metadata, and error classification |
| [`store.py`](src/evidence_repair/store.py) | Run manifest, file lock, durable attempt ledger, available test cache, frozen decisions, and final scores |
| [`report.py`](src/evidence_repair/report.py) and [`synthetic.py`](src/evidence_repair/synthetic.py) | Reports and the hand-authored offline fixtures |

The container uses a digest-pinned Linux Python image and a local Docker Unix
socket. It runs as UID 65534, with networking disabled, a read-only root
filesystem, a bounded temporary filesystem, dropped capabilities, and
no-new-privileges. It receives no host file mounts, Docker socket, or project
credentials. The runner limits CPU, memory, process count, output, and wall
time, and removes the container when execution ends. Candidate output is
decoded as plain data. Answer keys stay on the host. One process evaluates
each suite, so mutable program state can affect subsequent cases. Timeouts
are suite-level. Docker isolation depends on the local daemon and its host
security. The local Docker isolation probe, integration test, and synthetic
Docker demo passed.

The live command requires explicit free-tier confirmation and an exact model
ID in the saved config. The key is read from the ignored local `.env` and sent
in an HTTPS header. Resume requires the original settings and data manifest,
and a change in the provider-reported model version freezes further requests.
The controller commits an attempt before opening the connection. Failed
requests, retries, and interrupted attempts consume slots. First attempts
have reserved capacity within the cap, with at most one retry at a stage.
Requests are serial, with local pacing, a rolling daily limit, and a persisted
cooldown on rate-limit responses. The development pilot spaces requests by at
least five seconds and allows 150 total attempts. A rolling estimator budgets
the serialized input's byte length plus overhead before sending, with
240,000 bytes per minute as headroom against the project's 250,000 input
tokens per minute. The report records observed provider input tokens
separately. The run directory must be kept for the cap and checkpoints to
survive a restart.

## Reading results

The HTML and JSON/CSV exports give task passes, paired gains and regressions,
reserved case losses, gate decisions, execution and API errors, and reported
token usage. A task passes when all of its reserved cases pass. A successful
repair is a task-level transition from initial fail to final pass. A harmful
change is the reverse. The report also counts tasks that lost any reserved
case, which can reveal damage even when both candidate versions fail the task.
Paired counts exclude missing outputs and report their own denominators.
The gate comparison also gives paired counts directly between the gated and
ungated arms.

API response duration covers timed requests. Recorded elapsed time covers
completed selection and scoring sessions including local work and pacing.
The wall-span field can also include time between sessions. Hard interruptions
can leave untimed attempts and incomplete sessions. Token totals include only
provider-reported values. The redacted attempt log contains stage metadata
and timing. The local database and viewer can contain candidate source, so
run artifacts are ignored by Git.

## Limits and prior work

A patch can pass more available cases while breaking behavior those cases
omit. A useful repair can also tie on the available suite and be rejected.
The local grader has its own timing, numeric, and serialization rules. Results
are therefore specific to this protocol and cannot be read as an official
EvalPlus leaderboard score. A 20-task development pilot can check feasibility
and describe observed transitions. It leaves the wider held-out evaluation
and any general claim about repair effectiveness open.

- Chen et al. use execution evidence to help models debug generated code.
  This project includes an execution-feedback arm in the same line of work.
  [Teaching Large Language Models to Self-Debug](https://proceedings.iclr.cc/paper_files/paper/2024/hash/2460396f2d0d421885997dd1612ac56b-Abstract-Conference.html)
- Olausson et al. study self-repair and independent sampling under inference
  budgets. The resampling arm here makes that comparison explicit, with
  candidate selection based on available tests.
  [Is Self-Repair a Silver Bullet for Code Generation?](https://arxiv.org/abs/2306.09896)
- Kim compares one-round methods that refine the same initial candidate and
  reports gains and regressions with diagnostic and final tests. This project
  focuses on applying an individual-case preservation rule to an identical
  Critic–Repairer proposal.
  [Reassessing One-Round Test-Time Refinement for Code Generation](https://doi.org/10.3390/ai7090353)
- EvalPlus introduces the stronger suite this project uses. Its release is
  Apache 2.0 and the original HumanEval repository uses MIT.
  [EvalPlus paper](https://arxiv.org/abs/2305.01210)
  [HumanEval+ license](https://github.com/evalplus/humanevalplus_release/blob/main/LICENSE)
  [HumanEval license](https://github.com/openai/human-eval/blob/master/LICENSE)

The comparison builds on prior work and makes no novelty claim. Codex assisted
with research, implementation, tests, and documentation.
