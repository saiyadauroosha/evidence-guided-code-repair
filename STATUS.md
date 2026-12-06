# Status

**December 6, 2026 · Paused at the offline checkpoint.**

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

## Verified locally

| Check | Result |
| --- | --- |
| Fresh virtual environments on Python 3.10 and 3.13 | Installed the package from the checkout with a verified, cached build wheel and network disabled |
| Test suite on both versions, including the real archive checks | 20 passed and 1 Docker integration test skipped per interpreter |
| Installed CLI | Ran `egr plan`, `egr demo`, repeated the demo to verify resumption, and regenerated its report |
| Docker probe | The Docker CLI is absent on this Mac |
| Gemini | Zero API attempts and zero model-generated results |
| GitHub | No available CLI login or stored GitHub HTTPS credential was found. Publishing is deferred |

The local demo report is at `runs/synthetic/report/index.html`. Its four cases
use authored replies and outcomes. In these fixtures the ungated and gated
Critic–Repairer arms pass 1/4 and 3/4 tasks respectively. The gate blocks two
regressions and also accepts one regression. These examples verify the report
and illustrate how an acceptance rule can still admit harm.

## Resume after the checkpoint

1. Install and start Docker Desktop for Apple silicon. Pull the exact image
   listed in the README, then run `egr doctor`, the Docker demo, and the Docker
   integration test. Run `egr prepare` to exercise both suites for all 20
   development tasks. [Docker Desktop installation](https://docs.docker.com/desktop/setup/install/mac-install/)
2. Finish `ARCHITECTURE.md` and the beginner-friendly `WALKTHROUGH.md`, including
   the verified setup, data boundaries, study limitations, and related work.
   Chen et al. use execution evidence for self-debugging. Olausson et al. compare
   repair with independent sampling under inference budgets. Kim studies
   one-round paired refinement, correctness regressions, and candidate retention
   using diagnostic results. This project tests a gate that preserves individual
   visible passes and requires an improvement on the same already-generated
   Critic–Repairer proposal. That is a study comparison, with no novelty claim.
   [Chen et al.](https://proceedings.iclr.cc/paper_files/paper/2024/hash/2460396f2d0d421885997dd1612ac56b-Abstract-Conference.html)
   [Olausson et al.](https://arxiv.org/abs/2306.09896)
   [Kim](https://doi.org/10.3390/ai7090353)
3. Wait for explicit confirmation of the free-tier project and exact model ID.
   Set it in `configs/pilot.json` and use the ignored local `.env` with mode
   600. Verify the request plan against project quotas before starting the
   bounded development pilot. Save its real report and leave the held-out
   evaluation unfinished.
4. When publishing resumes, install GitHub CLI and run
   `gh auth login --hostname github.com --git-protocol https --web`, then verify
   with `gh auth status`. Publish the checked local release to the requested
   public repository and confirm CI. [GitHub CLI authentication](https://cli.github.com/manual/gh_auth_login)

Optional interface work is deferred.
