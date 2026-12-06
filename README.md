# Evidence-Guided Code Repair

Can an AI fix a Python program without making it worse? This paired experiment
measures whether a test-based acceptance rule retains useful patches and avoids
regressions.

**Current status.** The synthetic demos, Docker isolation probe, and test suite
passed locally. The Gemini development pilot scored all 20 tasks using 120
API attempts. The gated Critic–Repairer passed 18/20 tasks and the ungated arm
passed 15/20. The 144-task held-out evaluation has not run.
[Real pilot results](PILOT_RESULTS.md)
[Public repository](https://github.com/saiyadauroosha/evidence-guided-code-repair)

Start with the [walkthrough](WALKTHROUGH.md) for a worked example. See
[architecture](ARCHITECTURE.md) for data and execution boundaries and
[status](STATUS.md) for verification and remaining work.

## Run the offline demo

From the checkout, use Python 3.10 or newer.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
python -m unittest discover -s tests -v
egr plan
egr demo
open runs/synthetic/report/index.html
```

Installation may download the pinned build dependency. The installed package
has no third-party runtime dependencies. The default demo uses hand-authored
replies and outcomes without Docker. It makes zero Gemini requests. Its
results describe the fixtures. It produces an HTML report with charts
and examples, a JSON summary, a CSV comparison, and a redacted JSONL attempt log.
Use `egr report --run-dir runs/synthetic` to rebuild them.

## Experiment

All repair methods start from one generated Python program per task. The
Critic–Repairer arms share the exact same proposal. The gated arm accepts that
proposal only when each previously passing available test still passes and at
least one additional test passes. Ties retain the initial program. Independent
resampling adds two fresh generations without feedback and chooses among the
three using available tests.

| Method | Logical requests per task |
| --- | ---: |
| Initial solution | 1 |
| Self-repair with execution feedback | 2 |
| Critic–Repairer ungated | 3 |
| Critic–Repairer gated | 3 |
| Independent resampling | 3 |

A complete 20-task development pilot plans 120 distinct first attempts and
allows up to 30 retries within the 150-attempt cap. Method totals include shared
requests and cannot be added to get the actual usage. Request counts are
comparable for resampling and Critic–Repairer. Their prompts and token costs can
differ. The initial and self-repair arms use fewer requests.

The project pins [HumanEval+ v0.1.10](https://github.com/evalplus/humanevalplus_release/releases/tag/v0.1.10)
by SHA-256. The [split](configs/humanevalplus-split.json) fixes 20 development tasks
and leaves 144 evaluation tasks untouched. Base cases provide feedback and guide
selection. Plus cases that duplicate base inputs are removed. Preparation also
excludes seven reserved `find_zero` cases whose reference output fails the
polynomial residual check. Reserved cases are scored only after choices are
frozen. The local differential grader
has its own time limits and numeric comparison rules. Its results have a
different meaning from an official EvalPlus leaderboard score. Passing the
available or reserved cases is evidence limited to those cases.

The HumanEval+ release uses the [Apache 2.0 license](https://github.com/evalplus/humanevalplus_release/blob/main/LICENSE).
OpenAI's original [HumanEval repository uses MIT](https://github.com/openai/human-eval/blob/master/LICENSE).
Benchmark data and local run files are excluded from Git. Codex assisted with
research, implementation, tests, and documentation. The synthetic cases were
written for this project. The separate [pilot results](PILOT_RESULTS.md) were measured with Gemini.

## Development pilot commands

The steps below document how the completed pilot was run.
The reserved-case scores from a pilot will describe the development tasks.
The held-out evaluation uses the 144 separate task IDs.

Use a running local Docker daemon. Pull the pinned Linux Python image and run
the isolation probe before preparing the benchmark.

```sh
docker pull python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
egr doctor
egr demo --docker --run-dir runs/synthetic-docker
egr prepare
```

Use the verified data already in `data/humanevalplus-v0.1.10` if it exists. To
prepare a separate copy, pass a new directory with `--data-dir`.

The optional Docker demo runs the authored fixture sources inside the same
sandbox used by the pilot and still makes zero Gemini requests. If the dataset
download is blocked, download the pinned release asset and use
`egr prepare --archive /path/to/HumanEvalPlus.jsonl.gz`.

The pilot configuration uses `gemini-3.1-flash-lite` for the confirmed
free-tier project. The configured five-second spacing and rolling input
estimate leave headroom beneath the project's 15 RPM and 250,000 input TPM.
The pilot's 150-attempt cap is lower than the confirmed limit of 500 RPD.

A new live run requires a confirmed free-tier project and exact model in
Google AI Studio. Keep the existing `runs/pilot` ledger for this study. Copy `.env.example` to `.env`, run `chmod 600 .env`, and enter the local
`GEMINI_API_KEY` value in the file. Keep the key out of the terminal command,
chat, and Git.

```sh
egr plan
egr run --confirm-free-tier
egr score
open runs/pilot/report/index.html
```

Use the same command and configuration to resume. Keep the `runs/pilot`
directory, which contains the attempt ledger. A Gemini quota pause or
interruption saves progress. `egr report` can show progress before scoring.
The broader evaluation is unfinished. [Gemini rate limits](https://ai.google.dev/gemini-api/docs/rate-limits)
