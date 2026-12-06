"""Command-line entry points for setup, selection, scoring, and reporting."""

import argparse
import json
import os
import sqlite3
import sys
from contextlib import closing
from dataclasses import asdict, replace
from pathlib import Path
from urllib.error import URLError

from .benchmark import ARCHIVE_SHA256, DEVELOPMENT_IDS, prepare, verified_json
from .experiment import frozen_choices, score_all, select_all
from .gemini import Gemini
from .report import write_report
from .sandbox import DockerSandbox, IsolationError
from .settings import DATASET, METHOD_STAGES, PROTOCOL, Settings, local_key
from .store import Pause, Store
from .synthetic import FixtureModel, RecordedRunner, fixtures

CONFIG = Path("configs/pilot.json")
DATA_DIR = Path("data/humanevalplus-v0.1.10")
RUN_DIR = Path("runs/pilot")


def progress(message):
    print(message, flush=True)


def read_data_manifest(folder):
    manifest = json.loads((folder / "manifest.json").read_text())
    if (manifest.get("dataset") != DATASET or manifest.get("split") != "development"
            or manifest.get("task_ids") != list(DEVELOPMENT_IDS)
            or manifest.get("archive_sha256") != ARCHIVE_SHA256):
        raise ValueError("Expected prepared HumanEval+ v0.1.10 development data. Run egr prepare")
    return manifest


def read_tasks(directory, manifest, task_ids):
    available = verified_json(directory, manifest, "available")
    return {task_id: available[task_id] for task_id in task_ids}


def plan(settings):
    return {
        "dataset": DATASET, "split": "development",
        "task_ids": list(DEVELOPMENT_IDS[:settings.task_count]),
        "model_id": settings.model_id or None,
        "logical_requests_per_task": {m: len(stages) for m, stages in METHOD_STAGES.items()},
        "planned_unique_first_attempts": settings.planned,
        "maximum_retry_attempts": settings.attempt_cap - settings.planned,
        "max_total_api_attempts": settings.attempt_cap,
        "min_interval_seconds": settings.min_interval_seconds,
        "rolling_input_bytes_per_minute": settings.input_bytes_per_minute,
        "rolling_daily_attempt_limit": settings.daily_attempt_limit,
    }


def run_pilot(args):
    settings = Settings.read(args.config)
    progress(json.dumps(plan(settings), indent=2))
    if not args.confirm_free_tier:
        raise ValueError("Confirm the free-tier project and exact model before using --confirm-free-tier")
    if not settings.model_id:
        raise ValueError("Set model_id to the exact free-tier model confirmed in Google AI Studio")
    key = local_key(Path(".env"))
    data = read_data_manifest(args.data_dir)
    if not (args.data_dir / "reserved.json").is_file():
        raise ValueError("Reserved data file missing. Run egr prepare before using Gemini")
    with closing(DockerSandbox(settings.suite_timeout_seconds)) as runner:
        image = runner.probe()
        if image != data["image"]:
            raise ValueError("Container differs from data preparation. Prepare data with this image")
        task_ids = list(DEVELOPMENT_IDS[:settings.task_count])
        tasks = read_tasks(args.data_dir, data, task_ids)
        manifest = {"mode": "development_pilot", "protocol": PROTOCOL, "dataset": DATASET,
                    "data": data, "settings": asdict(settings), "task_ids": task_ids,
                    "free_tier_confirmed": True}
        with Store(RUN_DIR, create=True) as store:
            store.freeze_manifest(manifest)
            select_all(store, runner, Gemini(settings, key), settings, tasks, progress)
    progress(f"Frozen selections saved in {RUN_DIR}. Run egr score with the same data directory.")


def score(args):
    with Store(RUN_DIR) as store:
        manifest = store.get("manifest")
        if manifest is None or manifest["mode"] != "development_pilot" or manifest["protocol"] != PROTOCOL:
            raise ValueError("Expected a development-pilot run from this protocol")
        task_ids = manifest["task_ids"]
        choices = frozen_choices(store, task_ids)
        data = read_data_manifest(args.data_dir)
        if data != manifest["data"]:
            raise ValueError("Prepared data differs from the saved run manifest")
        with closing(DockerSandbox(manifest["settings"]["suite_timeout_seconds"])) as runner:
            if runner.probe() != data["image"]:
                raise ValueError("Scoring requires the same container used during selection")
            context = read_tasks(args.data_dir, data, task_ids)
            reserved = verified_json(args.data_dir, data, "reserved")
            score_all(store, runner, context, reserved, choices, progress)
        write_report(store, RUN_DIR / "report")
    progress(str(RUN_DIR / "report" / "index.html"))


def demo(args):
    tasks, reserved, replies, outcomes = fixtures()
    settings = replace(Settings(), task_count=len(tasks), attempt_cap=2 * len(replies), min_interval_seconds=0)
    runner = DockerSandbox(settings.suite_timeout_seconds) if args.docker else RecordedRunner(outcomes)
    try:
        image = runner.probe() if args.docker else None
        with Store(args.run_dir, create=True) as store:
            store.freeze_manifest({"mode": "synthetic", "protocol": PROTOCOL, "task_ids": list(tasks),
                                   "dataset": "Hand-authored fixtures", "image": image})
            select_all(store, runner, FixtureModel(replies), settings, tasks, progress)
            choices = frozen_choices(store, tasks)
            score_all(store, runner, tasks, reserved, choices, progress)
            report = write_report(store, args.run_dir / "report")
        progress(f"Synthetic demonstration. Gemini attempts: {report['api']['attempts']}.")
        progress(str(args.run_dir / "report" / "index.html"))
    finally:
        if args.docker:
            runner.close()


def arguments(argv):
    parser = argparse.ArgumentParser(prog="egr", description="Evidence-Guided Code Repair")
    sub = parser.add_subparsers(dest="command", required=True)
    budget = sub.add_parser("plan", help="print the pilot request budget without calling Gemini")
    budget.add_argument("--config", type=Path, default=CONFIG)
    sub.add_parser("doctor", help="check the pinned Docker runner and isolation settings")
    data = sub.add_parser("prepare", help="prepare the fixed development split without calling Gemini")
    data.add_argument("--archive", type=Path, help="use an already downloaded, checksum-pinned archive")
    data.add_argument("--data-dir", type=Path, default=DATA_DIR)
    pilot = sub.add_parser("run", help="run or resume pilot generation and freeze selections")
    pilot.add_argument("--config", type=Path, default=CONFIG)
    pilot.add_argument("--confirm-free-tier", action="store_true",
                       help="attest that the configured project and exact model are free-tier")
    final = sub.add_parser("score", help="score frozen selections against reserved tests")
    for command in (pilot, final):
        command.add_argument("--data-dir", type=Path, default=DATA_DIR)
    synthetic = sub.add_parser("demo", help="run the synthetic demo with zero Gemini requests")
    synthetic.add_argument("--run-dir", type=Path, default=Path("runs/synthetic"))
    synthetic.add_argument("--docker", action="store_true", help="execute the synthetic sources in Docker")
    report = sub.add_parser("report", help="export a saved or partial run without scoring it")
    report.add_argument("--run-dir", type=Path, default=RUN_DIR)
    report.add_argument("--out", type=Path)
    return parser.parse_args(argv)


def main(argv=None):
    args = arguments(argv)
    # Keep local run databases and exported files private by default.
    previous_mask = os.umask(0o077)
    try:
        if args.command == "plan":
            progress(json.dumps(plan(Settings.read(args.config)), indent=2))
        elif args.command == "doctor":
            with closing(DockerSandbox(15.0)) as runner:
                progress(json.dumps(runner.probe(), indent=2))
        elif args.command == "prepare":
            with closing(DockerSandbox(30.0)) as runner:
                manifest = prepare(runner, args.archive, args.data_dir)
                progress(f"Prepared {len(manifest['task_ids'])} development tasks in {args.data_dir}")
        elif args.command == "run":
            run_pilot(args)
        elif args.command == "score":
            score(args)
        elif args.command == "demo":
            demo(args)
        elif args.command == "report":
            destination = args.out or args.run_dir / "report"
            with Store(args.run_dir) as store:
                write_report(store, destination)
            progress(str(destination / "index.html"))
        return 0
    except Pause as error:
        print(f"Paused. {error}", file=sys.stderr)
        return 75
    except KeyboardInterrupt:
        print("Interrupted. Completed checkpoints and reserved attempt slots are saved.", file=sys.stderr)
        return 130
    except URLError:
        print("Could not download the pinned dataset. Download the release archive and use egr prepare --archive.", file=sys.stderr)
        return 1
    except (IsolationError, OSError, ValueError, sqlite3.Error) as error:
        print(f"Error. {error}", file=sys.stderr)
        return 1
    finally:
        os.umask(previous_mask)
