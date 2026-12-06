# Status

**December 6, 2026 · Development pilot complete and project published.**

## Completed

- Implemented the Python CLI, fixed development split, Docker-only candidate
  runner, separate selection and scoring phases, Gemini transport, SQLite
  checkpoints, and redacted report exports.
- Implemented all five study arms. The two Critic–Repairer arms share one proposal.
  The 20-task plan allows 120 unique first attempts and at most 30 retries.
- Verified the official HumanEval+ v0.1.10 archive and its 164-task format.
  SHA-256 is `272720b90ac375502c8ed23cd791c2a93dfb22a911641a494da74a426c09f101`.
  The first 20 IDs in the fixed split are development tasks. The other 144 are
  reserved for a later held-out evaluation. Available and reserved cases on the
  development tasks also have disjoint exact inputs.
- Added offline tests and GitHub Actions jobs for Python 3.10 and 3.13, a Docker
  smoke test, and full development-data preparation.
- Completed [ARCHITECTURE.md](ARCHITECTURE.md) and [WALKTHROUGH.md](WALKTHROUGH.md).
  Updated the [README](README.md) to distinguish the verified synthetic demo
  from the real Gemini pilot and the held-out evaluation.
- Pulled the exact README image and verified container Python 3.12.16. Docker
  Desktop creates some inactive tunnel interfaces in its isolated namespace.
  The probe now checks that loopback is the only interface up and continues
  to check the unprivileged UID and no-new-privileges.
- Prepared all 20 development tasks at `data/humanevalplus-v0.1.10`. The files
  were byte-identical when prepared from Docker on Python 3.10 and 3.13.
  Verified both hashes and exact input separation across 241 available and
  16,810 reserved cases. The manifest records seven reserved `HumanEval/32`
  cases excluded because the reference did not satisfy the polynomial residual
  oracle. No candidate or Gemini output contributed to this decision.

## Verified locally

| Check | Result |
| --- | --- |
| Fresh virtual environments on Python 3.10 and 3.13 | Installed the package from the checkout with a verified, cached build wheel and network disabled |
| Test suite on both versions, including the real archive checks | 20 passed and 1 Docker integration test skipped per interpreter |
| Installed CLI | Ran `egr plan`, `egr demo`, repeated the demo to verify resumption, and regenerated its report |
| Documentation checkpoint | Checked local links and the walkthrough against the saved synthetic report. The offline suite passed again with 20 passes and one Docker skip |
| Docker verification | `egr doctor`, `egr demo --docker`, and the full suite with archive and Docker checks passed. 24 tests passed with no skips |
| Gemini pilot | All 20 tasks scored. 120 attempts, zero retries or API errors, and 63,946 reported tokens |
| GitHub | Published `main` and `v0.1.0` in the [public repository](https://github.com/saiyadauroosha/evidence-guided-code-repair). Verified that all published commit snapshots exclude the local key, benchmark files, and raw runs |
| Hosted CI | The [first workflow run](https://github.com/saiyadauroosha/evidence-guided-code-repair/actions/runs/47684559763) passed the Python 3.10, Python 3.13, and Docker jobs. The workflow now pins Node 24 actions |

The local demo report is at `runs/synthetic/report/index.html`. Its four cases
use authored replies and outcomes. In these fixtures the ungated and gated
Critic–Repairer arms pass 1/4 and 3/4 tasks respectively. The gate blocks two
regressions and also accepts one regression. These examples verify the report
and illustrate how an acceptance rule can still admit harm.

The [Docker synthetic demo](runs/synthetic-docker/report/index.html) ran the
authored fixture programs inside containers and used zero Gemini requests.
The prepared data and demo output are stored locally and ignored by Git.

## Real development pilot

The free-tier `gemini-3.1-flash-lite` pilot is complete. The configured key was
available with mode 600, ignored by Git, and absent from all exported reports.
The three observed API limits were respected. No billing was enabled. See
[PILOT_RESULTS.md](PILOT_RESULTS.md) for results, timings, and interpretation.
The local HTML report is `runs/pilot/report/index.html`. The 144-task held-out
evaluation has not run.

## Remaining work

The 144-task held-out evaluation and any broader experiments remain unfinished.
