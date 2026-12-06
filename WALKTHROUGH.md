# Walkthrough

This guide starts with a synthetic example you can reproduce on your Mac.
The separate [real Gemini pilot](PILOT_RESULTS.md) is complete. The example uses written-in-advance
programs and test outcomes, with zero Gemini requests.

## Open the demo

In a terminal at the project folder, run these commands with Python 3.10 or
newer. A virtual environment keeps the project's Python tools in `.venv`.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
egr demo
open runs/synthetic/report/index.html
```

Installation may download a build dependency. Once installed, the default demo
runs with no network service or Docker. It writes four files in
`runs/synthetic/report/`.

| File | What to use it for |
| --- | --- |
| `index.html` | Open the charts and expand individual examples to see the initial source and proposal |
| `report.json` | Check exact counts, whether the run was synthetic, and timing details |
| `methods.csv` | Open the comparison table in a spreadsheet |
| `attempts.jsonl` | Inspect one structured stage record per line. In the demo these records are scripted |

Run `egr report --run-dir runs/synthetic` to rebuild the report from the
saved database. Run `egr plan` to print the separate, future pilot budget.
Both commands operate locally.

## Follow one repair

Expand **Synthetic/clamp_nonnegative**. The task says to return `x` if it
is nonnegative and zero otherwise. The initial source and the critic's
proposed replacement are both fixtures.

```python
# Initial source
def clamp_nonnegative(x):
    return 0 if x == 2 else max(0, x)

# Critic–Repairer proposal
def clamp_nonnegative(x):
    return x
```

The available cases are tried first. Both programs get `0` right. The
proposal also gets `2` right, so the count improves from one to two without
losing an available pass. The gate accepts the proposal. Both Critic–Repairer
arms therefore select the same source.

| Stage | Input | Expected | Initial returns | Proposal returns |
| --- | ---: | ---: | ---: | ---: |
| Available | 0 | 0 | 0 | 0 |
| Available | 2 | 2 | 0 | 2 |
| Reserved | −2 | 0 | 0 | −2 |
| Reserved | 5 | 5 | 5 | 5 |

On the reserved cases, the initial solution passes both and the proposal
fails one. The report counts a harmful change because the selected program
went from passing the entire reserved suite to failing it. The available
tests contained no negative input, so the gate had no evidence about that
part of the specification.

The other examples show a useful patch and two regressions the gate blocks.
In this set of four fixtures, the ungated Critic–Repairer passes 1/4 tasks and
the gated version passes 3/4. Those numbers describe the authored examples.
Measured Gemini results are in [PILOT_RESULTS.md](PILOT_RESULTS.md).

## How the pieces fit

1. **CLI and settings.** `cli.py` translates commands like `demo` or
   `plan` into actions. `settings.py` checks values such as task count,
   request limits, and model ID. `configs/pilot.json` holds the pilot
   settings without credentials. `.env.example` shows the one key name a
   future run will read from your ignored local `.env`.
2. **Benchmark.** `benchmark.py` pins the dataset and prepares expected outputs.
   The task's function and description identify what to implement. The base
   inputs supply available cases, and the unique plus inputs left after
   removing base duplicates supply reserved cases. The
   [split file](configs/humanevalplus-split.json) separately identifies which
   tasks are development tasks. A development task can have reserved cases
   while still belonging to the development split.
3. **Model and protocol.** `gemini.py` handles the HTTPS calls.
   `protocol.py` builds the prompts and implements the gate. For each task,
   one initial solution feeds both repair workflows. Self-repair gets a
   single chance to revise using test feedback. Critic–Repairer first asks
   for a diagnosis, then asks for one patch. The gated and ungated arms use
   the same patch. Independent resampling asks the original question twice
   more and uses available results to pick a candidate.
4. **Runner and worker.** In a real pilot, `sandbox.py` starts a limited,
   network-disabled Docker container and sends work to `worker.py` inside
   it. The worker calls the candidate function and returns values or errors.
   The controller checks those values against answers held outside the
   container. The default synthetic mode uses authored replies and outcomes
   from `synthetic.py`. The optional Docker demo still uses authored replies,
   but runs their source in a container to exercise that execution path.
5. **Experiment and checkpoints.** `experiment.py` coordinates the steps.
   `store.py` keeps a SQLite record of requests, test outcomes, choices, and
   final scores. Before any future request is sent, the ledger books a slot
   for it, so an interrupted or failed request still counts against the cap.
   The controller freezes the choices before scoring any reserved cases.
6. **Report and tests.** `report.py` assembles the outputs from the database.
   The tests under `tests/` check behavior such as rejecting a patch that
   loses an available pass, preserving a request already made, and keeping
   reserved test information out of prompts. The
   [CI workflow](.github/workflows/ci.yml) defines offline jobs and a Docker
   job. The integration test passed on local Docker Desktop, and the first
   [hosted GitHub workflow](https://github.com/saiyadauroosha/evidence-guided-code-repair/actions/runs/47684559763)
   passed all three jobs.

## Read the real pilot report

Compare the gated and ungated Critic–Repairer rows first. These rows isolate
the effect of the gate on the same set of proposals. Compare each method to
the initial row to see how many tasks moved from fail to pass or pass to
fail. Look at the paired-task count before comparing gains or losses. If a
request yields no candidate, that task may be missing from a comparison.

The global API count records physical requests, including failures and
retries. Per-method counts can attribute the same initial request to multiple
rows. API response time measures time spent on requests. Recorded elapsed
time also includes experiment activity such as waiting between requests and
running tests. The measured results describe a small development pilot, even though its
final scores use reserved cases. The 144-task held-out evaluation has not run.

For the exact data boundaries and recovery behavior, see
[ARCHITECTURE.md](ARCHITECTURE.md). For work completed and remaining, see
[STATUS.md](STATUS.md).
