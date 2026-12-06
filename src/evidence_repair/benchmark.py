"""Pinned dataset preparation and host-side value comparisons."""

import gzip
import hashlib
import json
import math
import shutil
import tempfile
from pathlib import Path
from urllib.request import urlopen

from .settings import DATASET, TASK_LIMIT

ARCHIVE_URL = "https://github.com/evalplus/humanevalplus_release/releases/download/v0.1.10/HumanEvalPlus.jsonl.gz"
ARCHIVE_SHA256 = "272720b90ac375502c8ed23cd791c2a93dfb22a911641a494da74a426c09f101"
ARCHIVE_LIMIT = 2 * 1024 * 1024
TASK_IDS = {f"HumanEval/{i}" for i in range(164)}
DEVELOPMENT_IDS = tuple(sorted(
    TASK_IDS, key=lambda task: hashlib.sha256(f"egr-split-v1:{task}".encode()).digest()
)[:TASK_LIMIT])
EVALUATION_IDS = frozenset(TASK_IDS - set(DEVELOPMENT_IDS))


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encoded(value):
    return json.dumps(value, ensure_ascii=True, allow_nan=False, sort_keys=True).encode()


def archive_rows(archive: bytes):
    if digest(archive) != ARCHIVE_SHA256:
        raise ValueError("HumanEval+ archive SHA-256 does not match the v0.1.10 release")
    rows = [json.loads(line) for line in gzip.decompress(archive).splitlines()]
    by_id = {row["task_id"]: row for row in rows}
    if set(by_id) != TASK_IDS or len(rows) != len(by_id):
        raise ValueError("Unexpected HumanEval+ task IDs")
    return by_id


def distinct_cases(cases, excluded=()):
    seen = {encoded(args) for args in excluded}
    unique = []
    for args in cases:
        key = encoded(args)
        if key not in seen:
            seen.add(key)
            unique.append(args)
    return unique


def unpack(value):
    """Decode the worker's tagged built-in types with no object hooks."""
    if type(value) in (type(None), bool, int, float, str):
        return value
    if not isinstance(value, dict) or set(value) != {"kind", "items"} or not isinstance(value["items"], list):
        raise ValueError("Invalid worker result")
    kind, items = value["kind"], value["items"]
    if kind == "dict":
        return {unpack(key): unpack(item) for key, item in items}
    factories = {"list": list, "tuple": tuple, "set": set, "frozenset": frozenset}
    if not isinstance(kind, str) or kind not in factories:
        raise ValueError("Invalid worker result type")
    return factories[kind](unpack(item) for item in items)


def matches(actual, expected, atol):
    if actual == expected:
        return True
    if type(actual) is not type(expected):
        return False
    if isinstance(expected, float):
        return math.isfinite(actual) and abs(actual - expected) <= (atol or 1e-6) + 1e-7 * abs(expected)
    if isinstance(expected, (list, tuple)) and len(actual) == len(expected):
        return all(matches(a, b, atol) for a, b in zip(actual, expected))
    return False


def case_status(case, outcome, entry, atol):
    if set(outcome) != {"value"}:
        return "execution_error"
    try:
        actual = unpack(outcome["value"])
        if entry == "find_zero":
            if type(actual) not in (int, float) or not math.isfinite(actual):
                return "fail"
            # Explicit summation keeps case selection consistent across host Python versions.
            residual = math.fsum(coef * actual ** i for i, coef in enumerate(case["args"][0]))
            passed = abs(residual) <= atol
        else:
            passed = matches(actual, unpack(case["expected"]), atol)
        return "pass" if passed else "fail"
    except (ArithmeticError, TypeError, ValueError, RecursionError):
        return "execution_error"


def materialize(runner, row, args, *, reserved=False):
    task = row["task_id"]
    entry = row["entry_point"]
    run = runner.execute(row["prompt"] + row["canonical_solution"], entry, args)
    if run.error or len(run.outcomes) != len(args) or not args:
        raise ValueError(f"Could not prepare reference outputs for {task} ({run.error or 'case count'})")
    prepared, exclusions = [], 0
    for arguments, outcome in zip(args, run.outcomes):
        case = {"args": arguments, "expected": outcome.get("value")}
        status = case_status(case, outcome, entry, row["atol"])
        # A reserved root case needs a valid reference witness for this oracle.
        if reserved and entry == "find_zero" and status == "fail":
            exclusions += 1
            continue
        if status != "pass":
            raise ValueError(f"Reference output failed oracle validation for {task}")
        prepared.append(case)
    if not prepared:
        raise ValueError(f"No valid reference cases for {task}")
    return prepared, exclusions


def prepare(runner, archive_path, out: Path):
    if out.exists():
        raise ValueError("Prepared data destination already exists. Choose a new directory")
    if archive_path:
        archive = archive_path.read_bytes()
    else:
        with urlopen(ARCHIVE_URL, timeout=30) as response:
            archive = response.read(ARCHIVE_LIMIT + 1)
    rows = archive_rows(archive)
    sandbox = runner.probe()
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=".egr-data-", dir=out.parent))
    try:
        visible, reserved, reserved_exclusions = {}, {}, {}
        for task in DEVELOPMENT_IDS:
            row = rows[task]
            base = distinct_cases(row["base_input"])
            plus = distinct_cases(row["plus_input"], base)
            available_cases, _ = materialize(runner, row, base)
            reserved_cases, exclusions = materialize(runner, row, plus, reserved=True)
            visible[task] = {
                "task_id": task, "prompt": row["prompt"], "entry": row["entry_point"],
                "atol": row["atol"], "cases": available_cases,
            }
            reserved[task] = {"cases": reserved_cases}
            if exclusions:
                reserved_exclusions[task] = exclusions
        manifest = {"dataset": DATASET, "archive_sha256": ARCHIVE_SHA256,
                    "split": "development", "task_ids": list(DEVELOPMENT_IDS), "image": sandbox,
                    "reserved_oracle_exclusions": reserved_exclusions}
        for name, value in (("available", visible), ("reserved", reserved)):
            payload = encoded(value)
            (tmp / f"{name}.json").write_bytes(payload)
            manifest[f"{name}_sha256"] = digest(payload)
        (tmp / "manifest.json").write_bytes(encoded(manifest))
        tmp.rename(out)
    finally:
        if tmp.exists():
            shutil.rmtree(tmp)
    return manifest


def verified_json(directory, manifest, name):
    payload = (directory / f"{name}.json").read_bytes()
    if manifest[f"{name}_sha256"] != digest(payload):
        raise ValueError(f"Prepared {name} data failed checksum verification")
    return json.loads(payload)
