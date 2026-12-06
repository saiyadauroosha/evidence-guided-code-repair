# Evidence-Guided Code Repair

Can an AI fix a Python program without making it worse? This paired experiment
measures whether a test-based acceptance rule retains useful patches and avoids
regressions. The current checkpoint includes a synthetic demo and an unrun Gemini
development pilot. See [STATUS.md](STATUS.md) for verification and remaining work.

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
has no third-party runtime dependencies. The demo uses hand-authored replies and
outcomes and makes zero Gemini requests. It produces an HTML report with charts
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
selection. Plus cases that duplicate base inputs are removed and the remaining
plus cases are used only after choices are frozen. The local differential grader
has its own time limits and numeric comparison rules. Its results have a
different meaning from an official EvalPlus leaderboard score. Passing the
available or reserved cases is evidence limited to those cases.

The HumanEval+ release uses the [Apache 2.0 license](https://github.com/evalplus/humanevalplus_release/blob/main/LICENSE).
OpenAI's original [HumanEval repository uses MIT](https://github.com/openai/human-eval/blob/master/LICENSE).
Benchmark data and local run files are excluded from Git. Codex assisted with
research, implementation, tests, and documentation. The synthetic cases were
written for this project. No Gemini study results are reported.

## Pilot setup

Use a running local Docker daemon. Pull the pinned Linux Python image and run
the isolation probe before preparing the benchmark.

```sh
docker pull python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
egr doctor
egr demo --docker --run-dir runs/synthetic-docker
egr prepare
```

The optional Docker demo runs the authored fixture sources inside the same
sandbox used by the pilot. If the dataset download is blocked, download the
pinned release asset and use `egr prepare --archive /path/to/HumanEvalPlus.jsonl.gz`.

After confirming the project and exact model are on the free tier in Google AI
Studio, enter the model ID and per-project request limits in `configs/pilot.json`.
Copy `.env.example` to `.env`, run `chmod 600 .env`, and enter the local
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
