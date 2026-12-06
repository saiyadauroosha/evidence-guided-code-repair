import io
import json
import os
import tempfile
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from evidence_repair.cli import main
from evidence_repair.experiment import frozen_choices, request, score_all, select_all
from evidence_repair.gemini import Gemini, Reply
from evidence_repair.report import write_report
from evidence_repair.sandbox import DockerSandbox, IsolationError
from evidence_repair.settings import Settings
from evidence_repair.store import Pause, Store
from evidence_repair.synthetic import FixtureModel, RecordedRunner, fixtures


class WorkflowIntegrationTests(unittest.TestCase):
    def test_frozen_choices_no_leak_shared_calls_and_reports(self):
        tasks, reserved, replies, values = fixtures()
        marker = "UNIQUE_RESERVED_DATA_MARKER"
        reserved["Synthetic/magnitude"]["cases"][0]["expected"] = marker
        settings = replace(Settings(), task_count=4, attempt_cap=24, min_interval_seconds=0)
        model = FixtureModel(replies)
        runner = RecordedRunner(values)
        quiet = lambda _: None
        with tempfile.TemporaryDirectory() as folder, Store(Path(folder), create=True) as store:
            store.freeze_manifest({"mode": "synthetic", "task_ids": list(tasks)})
            with self.assertRaisesRegex(ValueError, "frozen"):
                frozen_choices(store, list(tasks))
            select_all(store, runner, model, settings, tasks, quiet)
            choices = frozen_choices(store, list(tasks))
            self.assertEqual(len(model.prompts), 24)
            self.assertNotIn(marker, "\n".join(model.prompts))
            self.assertEqual(choices["Synthetic/magnitude"]["selections"]["critic_gated"], "critic_repair")
            self.assertEqual(choices["Synthetic/magnitude"]["selections"]["critic_ungated"], "critic_repair")
            self.assertEqual(choices["Synthetic/increment"]["selections"]["critic_gated"], "initial")
            # Score using the original fixture expectations, then verify reports contain no private answers.
            reserved["Synthetic/magnitude"]["cases"][0]["expected"] = 9
            score_all(store, runner, tasks, reserved, choices, quiet)
            select_all(store, runner, model, settings, tasks, quiet)
            score_all(store, runner, tasks, reserved, choices, quiet)
            self.assertEqual(len(model.prompts), 24)
            summary = write_report(store, Path(folder) / "report")
            self.assertEqual(summary["api"]["attempts"], 0)
            self.assertEqual(summary["scripted_requests"], 24)
            self.assertEqual(summary["gate"]["rejected_harmful"], 2)
            self.assertEqual(summary["gate"]["accepted_harmful"], 1)
            self.assertEqual(summary["gate"]["accepted_useful"], 1)
            self.assertEqual(summary["gate_comparison"], {
                "paired_tasks": 4, "gated_pass_ungated_fail": 2,
                "ungated_pass_gated_fail": 0, "same_pass_outcome": 2,
            })
            self.assertEqual(summary["methods"]["critic_ungated"]["tasks_passed"], 1)
            self.assertEqual(summary["methods"]["critic_gated"]["tasks_passed"], 3)
            self.assertEqual(summary["methods"]["independent_resample"]["tasks_passed"], 4)
            html = Path(folder, "report", "index.html").read_text()
            self.assertIn("&lt; 0", html)
            self.assertIn("Synthetic offline demonstration", html)
            self.assertNotIn(marker, html)
            log = Path(folder, "report", "attempts.jsonl").read_text()
            self.assertNotIn("return ", log)
            self.assertNotIn("Implement the Python function", log)
            self.assertTrue(all(json.loads(line)["mode"] == "synthetic" for line in log.splitlines()))

    def test_run_requires_attestation_before_touching_gemini(self):
        with patch("evidence_repair.cli.Gemini") as gemini, redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(main(["run"]), 1)
            gemini.assert_not_called()

    def test_stage_resumes_after_transport_pause_without_reissuing_success(self):
        settings = replace(Settings(), task_count=1, attempt_cap=7, min_interval_seconds=0)
        model = unittest.mock.Mock()
        model.generate.side_effect = [
            Reply(0.1, error="rate_limit", http_status=429, cooldown_seconds=60),
            Reply(0.3, text="source", usage={"totalTokenCount": 20}),
        ]
        with tempfile.TemporaryDirectory() as folder, Store(Path(folder), create=True) as store:
            with self.assertRaises(Pause):
                request(store, model, settings, "a", "initial", "prompt")
            store.put("cooldown_until", 0)
            self.assertEqual(request(store, model, settings, "a", "initial", "prompt"), "source")
            self.assertEqual(request(store, model, settings, "a", "initial", "prompt"), "source")
            self.assertEqual(model.generate.call_count, 2)


class GeminiTransportTests(unittest.TestCase):
    def test_response_records_usage_but_redacts_secret_and_excludes_thoughts(self):
        secret = "fake_generated_test_value"
        transport = Gemini(replace(Settings(), model_id="gemini-example-001"), secret)
        payload = {
            "candidates": [{"finishReason": "STOP", "content": {"parts": [
                {"text": "sensitive model thought", "thought": True}, {"text": f"response {secret}"},
            ]}}],
            "usageMetadata": {"promptTokenCount": 6, "thoughtsTokenCount": 1, "totalTokenCount": 9},
            "modelVersion": "gemini-example-001",
        }
        with patch.object(transport.opener, "open", return_value=io.BytesIO(json.dumps(payload).encode())) as opened:
            reply = transport.generate("task prompt", task="a", stage="initial")
        self.assertEqual(reply.text, "response [redacted]")
        self.assertEqual(reply.usage["totalTokenCount"], 9)
        request_obj = opened.call_args.args[0]
        self.assertNotIn(secret, request_obj.full_url)
        self.assertNotIn(secret, request_obj.data.decode())
        self.assertEqual(request_obj.get_header("X-goog-api-key"), secret)
        self.assertEqual(json.loads(request_obj.data)["generationConfig"], transport.settings.generation)

    def test_one_request_counts_rate_error_without_logging_error_body(self):
        transport = Gemini(replace(Settings(), model_id="gemini-example-001"), "fake_generated_test_value")
        payload = b'{"error":{"message":"sensitive raw error","details":[{"retryDelay":"120s"}]}}'
        failure = HTTPError(transport.url, 429, "rate-limited", {"Retry-After": "100"}, io.BytesIO(payload))
        with patch.object(transport.opener, "open", side_effect=failure) as opened:
            reply = transport.generate("task prompt", task="a", stage="initial")
        self.assertEqual(reply.cooldown_seconds, 120)
        self.assertEqual(reply.error, "rate_limit")
        self.assertNotIn("sensitive raw error", str(reply))
        self.assertEqual(opened.call_count, 1)


class IsolationTests(unittest.TestCase):
    def test_probe_rejects_active_non_loopback_interface(self):
        runner = object.__new__(DockerSandbox)
        data = {"uid": 65534, "active_interfaces": ["eth0", "lo"], "no_new_privileges": True}
        with patch.object(runner, "_run", return_value=(json.dumps(data).encode(), None, 0)):
            with self.assertRaisesRegex(IsolationError, "probe failed"):
                runner.probe()

    def test_create_arguments_have_no_host_mount_or_environment_forwarding(self):
        runner = object.__new__(DockerSandbox)
        runner.command, runner.image_id, runner.worker = ["docker"], "sha256:image", "worker"
        command = runner.create_command("egr-test")
        for option in ("--network=none", "--ipc=none", "--read-only", "--pull=never",
                       "--cap-drop=ALL", "--security-opt=no-new-privileges", "--pids-limit=32",
                       "--memory=256m", "--user=65534:65534"):
            self.assertIn(option, command)
        self.assertFalse(any(flag in command for flag in ("-v", "--volume", "--mount", "--env-file", "--privileged")))

    def test_cleanup_happens_when_attach_times_out(self):
        runner = object.__new__(DockerSandbox)
        with patch.object(runner, "create_command", return_value=["docker", "create"]) as create, \
             patch.object(runner, "_command", return_value="container"), \
             patch.object(runner, "_attach", return_value=(b"", "timeout")), \
             patch.object(runner, "_docker") as docker:
            runner.env = {}
            output = runner.execute("fixture", "f", [[1]])
        docker.assert_called_once_with("rm", "--force", create.call_args.args[0])
        self.assertEqual(output.error, "timeout")

    @unittest.skipUnless(os.environ.get("EGR_TEST_DOCKER"), "requires pinned Docker image")
    def test_docker_isolation_and_error_classification(self):
        with closing(DockerSandbox(4)) as runner:
            self.assertTrue(runner.probe()["python"].startswith("3.12."))
            value = runner.execute(
                "import os\ndef f(x):\n    print('noise')\n    return x * 2", "f", [[3], [5]])
            self.assertEqual(value.outcomes, [{"value": 6}, {"value": 10}])
            missing = runner.execute("def other(x): return x", "f", [[1]])
            self.assertEqual(missing.error, "candidate_init")
            timeout = runner.execute("def f(x):\n    while True: pass", "f", [[1]])
            self.assertEqual(timeout.error, "timeout")
