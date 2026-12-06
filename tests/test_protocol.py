import json
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from evidence_repair.benchmark import (
    DEVELOPMENT_IDS, EVALUATION_IDS, archive_rows, case_status, distinct_cases, materialize, unpack,
)
from evidence_repair.gemini import Reply
from evidence_repair.protocol import choose_resample, extract_code, feedback_for, gate, prompt_for
from evidence_repair.sandbox import Execution
from evidence_repair.settings import Settings, local_key
from evidence_repair.store import Pause, Store
from evidence_repair.worker import pack


class BenchmarkTests(unittest.TestCase):
    def test_split_matches_saved_manifest(self):
        manifest = json.loads(Path("configs/humanevalplus-split.json").read_text())
        self.assertEqual(list(DEVELOPMENT_IDS), manifest["development"])
        self.assertEqual(len(EVALUATION_IDS), 144)
        self.assertFalse(set(DEVELOPMENT_IDS) & EVALUATION_IDS)

    def test_disjoint_cases_preserve_order(self):
        self.assertEqual(distinct_cases([[1], [2], [1], [3]], [[2]]), [[1], [3]])

    def test_handles_exact_values_float_tolerance_and_polynomial_roots(self):
        value = ({1, 2}, {3: (4, False)})
        self.assertEqual(unpack(pack(value)), value)
        self.assertEqual(case_status({"args": [], "expected": 0.1}, {"value": 0.1000002}, "f", 0), "pass")
        root = {"args": [[-1, 0, 1]], "expected": -1}
        self.assertEqual(case_status(root, {"value": 1}, "find_zero", 1e-6), "pass")
        self.assertEqual(case_status(root, {"value": 0}, "find_zero", 1e-6), "fail")
        cancellation = {"args": [[1e16, 1, -1e16]]}
        self.assertEqual(case_status(cancellation, {"value": 1}, "find_zero", 1e-6), "fail")
        self.assertEqual(case_status(root, {"error": True}, "find_zero", 1e-6), "execution_error")
        self.assertEqual(case_status(root, {"value": {"kind": "untrusted", "items": []}},
                                     "find_zero", 1e-6), "execution_error")

    def test_rejects_archive_mismatch(self):
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            archive_rows(b"tampered input")

    def test_only_reserved_root_cases_can_be_excluded_for_reference_residual(self):
        runner = Mock()
        runner.execute.return_value = Execution([{"value": 1}, {"value": 0}], 0.0)
        row = {"task_id": "fixture", "entry_point": "find_zero", "prompt": "",
               "canonical_solution": "", "atol": 1e-6}
        args = [[[-1, 1]], [[-2, 1]]]
        cases, exclusions = materialize(runner, row, args, reserved=True)
        self.assertEqual(cases, [{"args": args[0], "expected": 1}])
        self.assertEqual(exclusions, 1)
        with self.assertRaisesRegex(ValueError, "oracle validation"):
            materialize(runner, row, args)

    @unittest.skipUnless(os.environ.get("EGR_TEST_ARCHIVE"), "optional pinned archive check")
    def test_real_archive_format_and_overlap(self):
        rows = archive_rows(Path(os.environ["EGR_TEST_ARCHIVE"]).read_bytes())
        self.assertEqual(len(rows), 164)
        self.assertEqual(sum(len(row["base_input"]) for row in rows.values()
                             if row["task_id"] in DEVELOPMENT_IDS), 250)
        overlaps = 0
        for row in rows.values():
            base = distinct_cases(row["base_input"])
            plus = distinct_cases(row["plus_input"], base)
            self.assertTrue(base)
            self.assertTrue(plus)
            overlaps += len(distinct_cases(row["plus_input"])) - len(plus)
        self.assertGreater(overlaps, 0)


class SelectionTests(unittest.TestCase):
    def test_gate_preserves_each_passing_case_and_keeps_ties(self):
        initial = ["pass", "fail", "fail"]
        self.assertEqual(gate(initial, ["fail", "pass", "pass"]), (False, "lost_available_pass"))
        self.assertEqual(gate(initial, initial), (False, "no_available_improvement"))
        self.assertEqual(gate(initial, ["pass", "pass", "execution_error"]),
                         (True, "preserved_passes_and_improved"))
        self.assertEqual(gate(initial, None), (False, "proposal_unavailable"))
        with self.assertRaises(ValueError):
            gate(initial, ["pass"])

    def test_resampling_is_independent_and_uses_a_fixed_tie_break(self):
        task = {"entry": "f", "prompt": "Implement f."}
        prompts = {prompt_for(stage, task, "initial", "feedback") for stage in
                   ("initial", "resample_a", "resample_b")}
        self.assertEqual(len(prompts), 1)
        self.assertEqual(choose_resample(["fail"], {"resample_a": ["pass"], "resample_b": ["pass"]}),
                         "resample_a")
        self.assertEqual(choose_resample(["pass"], {"resample_a": ["pass"]}), "initial")

    def test_feedback_only_uses_available_arguments_and_safe_statuses(self):
        data = {"cases": [{"args": [7], "expected": "private-expectation"}]}
        feedback = feedback_for(data, ["fail"])
        self.assertEqual(feedback["examples"][0]["args"], "[7]")
        self.assertNotIn("private-expectation", str(feedback))
        self.assertEqual(extract_code("```python\ndef f():\n    return 1\n```"),
                         "def f():\n    return 1\n")


class LedgerTests(unittest.TestCase):
    def test_crash_accounts_for_attempt_and_reserves_first_calls(self):
        settings = replace(Settings(), task_count=1, attempt_cap=7, min_interval_seconds=0)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            with Store(path, create=True) as store:
                store.reserve("a", "initial", settings)
            with Store(path) as store:
                self.assertEqual(store.public_attempts()[0]["error"], "interrupted")
                store.finish(store.reserve("a", "initial", settings), Reply(0.3, text="code"))
                store.finish(store.reserve("a", "self_repair", settings), Reply(0.1, error="network"))
                self.assertIsNone(store.reserve("a", "self_repair", settings))
                for stage in ("critic", "critic_repair", "resample_a", "resample_b"):
                    store.finish(store.reserve("a", stage, settings), Reply(0.5, text="ok"))
                self.assertEqual(len(store.public_attempts()), 7)
                with self.assertRaises(Pause):
                    store.reserve("unexpected", "initial", settings)

    def test_resume_must_match_manifest_and_resolved_model_cannot_change(self):
        settings = replace(Settings(), task_count=1, attempt_cap=6, min_interval_seconds=0)
        with tempfile.TemporaryDirectory() as folder, Store(Path(folder), create=True) as store:
            store.freeze_manifest({"mode": "example"})
            with self.assertRaisesRegex(ValueError, "differs"):
                store.freeze_manifest({"mode": "changed"})
            store.finish(store.reserve("a", "initial", settings), Reply(0.1, text="source", model_version="one"))
            reply = store.finish(store.reserve("a", "self_repair", settings),
                                 Reply(0.1, text="source", model_version="two"))
            self.assertIsNone(reply.text)
            self.assertTrue(store.get("model_version_changed"))

    def test_cooldown_and_daily_budget_survive_reopen(self):
        settings = replace(Settings(), task_count=1, attempt_cap=6, min_interval_seconds=0, daily_attempt_limit=1)
        with tempfile.TemporaryDirectory() as folder:
            with Store(Path(folder), create=True) as store:
                store.finish(store.reserve("a", "initial", settings),
                             Reply(0.3, error="rate_limit", cooldown_seconds=120))
            with Store(Path(folder)) as store:
                with self.assertRaisesRegex(Pause, "cooldown"):
                    store.reserve("a", "self_repair", settings)
                store.put("cooldown_until", 0)
                with self.assertRaisesRegex(Pause, "rolling daily"):
                    store.reserve("a", "self_repair", settings)

    def test_concurrent_writer_cannot_open_same_run(self):
        with tempfile.TemporaryDirectory() as folder, Store(Path(folder), create=True):
            with self.assertRaisesRegex(Pause, "already working"):
                with Store(Path(folder)):
                    self.fail("opened a locked run")

    def test_input_pacing_uses_attempts_across_resume(self):
        settings = replace(Settings(), input_bytes_per_minute=1000, min_interval_seconds=0)
        with tempfile.TemporaryDirectory() as folder:
            with Store(Path(folder), create=True) as store:
                store.reserve("a", "initial", settings, 600)
            with Store(Path(folder)) as store, patch("evidence_repair.store.time.sleep") as sleep:
                store.reserve("a", "self_repair", settings, 500)
                self.assertGreater(sleep.call_args.args[0], 59)
                self.assertEqual([row["input_bytes"] for row in store.public_attempts()], [600, 500])

    def test_config_bounds_and_secret_file_permissions(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "config.json")
            for payload in ({"task_count": 21}, {"attempt_cap": 151}, {"attempt_cap": 119},
                            {"temperature": "0.4"}, {"model_id": "models/gemini-example"}):
                path.write_text(json.dumps(payload))
                with self.assertRaises(ValueError):
                    Settings.read(path)
            secret = Path(folder, ".env")
            secret.write_text("GEMINI_API_KEY=" + "x" * 22)
            secret.chmod(0o644)
            with self.assertRaisesRegex(ValueError, "chmod"):
                local_key(secret)
            secret.chmod(0o600)
            self.assertEqual(local_key(secret), "x" * 22)
            secret.write_text("GEMINI_API_KEY=AQ." + "x" * 22)
            self.assertEqual(local_key(secret), "AQ." + "x" * 22)
