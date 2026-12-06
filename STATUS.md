# Status

**December 6, 2026 · Local release verified. Gemini and GitHub access pending.**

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
  smoke test, and full development-data preparation. The workflow is local and
  awaits its first GitHub run.
- Completed [ARCHITECTURE.md](ARCHITECTURE.md) and [WALKTHROUGH.md](WALKTHROUGH.md).
  Updated the [README](README.md) to distinguish the verified synthetic demo
  from the future Gemini pilot and the held-out evaluation.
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
| Docker verification | `egr doctor`, `egr demo --docker`, and the full suite with archive and Docker checks passed. 23 tests passed with no skips |
| Gemini | Zero API attempts and zero model-generated results |
| GitHub | Verified GitHub CLI 2.106.1 in a temporary folder. `gh auth status` found no login. Publishing awaits browser authorization |

The local demo report is at `runs/synthetic/report/index.html`. Its four cases
use authored replies and outcomes. In these fixtures the ungated and gated
Critic–Repairer arms pass 1/4 and 3/4 tasks respectively. The gate blocks two
regressions and also accepts one regression. These examples verify the report
and illustrate how an acceptance rule can still admit harm.

The [Docker synthetic demo](runs/synthetic-docker/report/index.html) ran the
authored fixture programs inside containers and used zero Gemini requests.
The prepared data and demo output are stored locally and ignored by Git.

## Remaining work

1. Wait for explicit confirmation of the free-tier project and exact model ID.
   Set it in `configs/pilot.json` and use the ignored local `.env` with mode
   600. Verify the request plan against project quotas before starting the
   bounded development pilot. Save its real report and leave the held-out
   evaluation unfinished.
2. Complete GitHub browser authorization via
   `/tmp/egr-gh-2.106.1/gh_2.106.1_macOS_arm64/bin/gh auth login --hostname github.com --git-protocol https --web`.
   Then verify authentication, publish the checked local release to the
   requested public repository, and check CI.
   [GitHub CLI authentication](https://cli.github.com/manual/gh_auth_login)

Optional interface work is deferred.
