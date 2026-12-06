"""Docker-only execution transport. There is no fallback to host Python."""

import json
import os
import selectors
import shutil
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

# The manifest digest pins the official Linux Python image on arm64 and amd64.
IMAGE = "python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016"
OUTPUT_LIMIT = 8 * 1024 * 1024


class IsolationError(RuntimeError):
    pass


@dataclass(frozen=True)
class Execution:
    outcomes: list[dict]
    seconds: float
    error: str | None = None


class DockerSandbox:
    def __init__(self, timeout: float):
        binary = shutil.which("docker")
        if binary is None:
            raise IsolationError("Docker CLI missing. Install and start Docker Desktop, then run egr doctor")
        context_env = {key: value for key, value in os.environ.items()
                       if key in ("PATH", "HOME", "DOCKER_CONFIG", "DOCKER_CONTEXT", "DOCKER_HOST")}
        host = context_env.get("DOCKER_HOST") if not context_env.get("DOCKER_CONTEXT") else None
        if not host:
            host = self._command(
                [binary, "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"],
                env=context_env,
            ).strip()
        if not host.startswith("unix:///") or not Path(host.removeprefix("unix://")).is_socket():
            raise IsolationError("Select a running local Docker Unix socket, then run egr doctor")
        self._config = tempfile.TemporaryDirectory(prefix="egr-docker-")
        self.command = [binary, "--config", self._config.name, "--host", host]
        self.env = {"PATH": os.defpath}
        self.timeout = timeout
        try:
            self.image_id = self._docker("image", "inspect", "--format", "{{.Id}}", IMAGE).strip()
            if not self.image_id.startswith("sha256:"):
                raise IsolationError("Docker did not return a content-addressed image ID")
        except IsolationError:
            self.close()
            raise IsolationError(f"Local Docker image missing or daemon unavailable. Run docker pull {IMAGE}") from None
        self.worker = Path(__file__).with_name("worker.py").read_text()

    def close(self):
        self._config.cleanup()

    @staticmethod
    def _command(command, env):
        try:
            return subprocess.run(command, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, text=True, timeout=20, check=True).stdout
        except (OSError, subprocess.SubprocessError):
            raise IsolationError("Docker command failed. Check the daemon with docker info") from None

    def _docker(self, *args):
        return self._command([*self.command, *args], self.env)

    def create_command(self, name):
        return [*self.command, "create", "--name", name, "--interactive", "--pull=never",
                "--network=none", "--ipc=none", "--read-only", "--cap-drop=ALL",
                "--security-opt=no-new-privileges", "--user=65534:65534",
                "--memory=256m", "--memory-swap=256m", "--cpus=1", "--pids-limit=32",
                "--ulimit=nofile=64:64", "--ulimit=core=0:0", "--log-driver=none",
                "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=16m,mode=1777",
                "--env=HOME=/nonexistent", "--entrypoint=/usr/local/bin/python3",
                self.image_id, "-I", "-B", "-c", self.worker]

    def _attach(self, name, job):
        with tempfile.TemporaryFile() as payload:
            payload.write(json.dumps(job, allow_nan=False).encode())
            payload.seek(0)
            command = [*self.command, "start", "--attach", "--interactive", name]
            with subprocess.Popen(command, env=self.env, stdin=payload, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL) as process, selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                deadline = time.monotonic() + self.timeout
                result = bytearray()
                try:
                    while True:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0 or not selector.select(remaining):
                            return b"", "timeout"
                        block = os.read(process.stdout.fileno(), 65536)
                        if not block:
                            break
                        result.extend(block)
                        if len(result) > OUTPUT_LIMIT:
                            return b"", "output_limit"
                    if process.wait(timeout=max(0.01, deadline - time.monotonic())) != 0:
                        status = self._docker("inspect", "--format", "{{.State.Status}}", name).strip()
                        if status != "exited":
                            raise IsolationError("Docker could not start the isolated worker")
                        return b"", "worker_exit"
                    return bytes(result), None
                except subprocess.TimeoutExpired:
                    return b"", "timeout"
                finally:
                    if process.poll() is None:
                        process.kill()

    def _run(self, job):
        name = f"egr-{uuid.uuid4().hex}"
        started = time.monotonic()
        self._command(self.create_command(name), self.env)
        try:
            output, error = self._attach(name, job)
        finally:
            self._docker("rm", "--force", name)
        return output, error, time.monotonic() - started

    def probe(self):
        raw, error, _ = self._run({"probe": True})
        try:
            data = json.loads(raw) if not error else {}
        except (ValueError, UnicodeError):
            data = {}
        if (data.get("uid"), data.get("active_interfaces"), data.get("no_new_privileges")) != (65534, ["lo"], True):
            raise IsolationError("The container isolation probe failed")
        return {"image": IMAGE, "image_id": self.image_id, "python": data["python"]}

    def execute(self, code, entry, args):
        raw, error, seconds = self._run({"code": code, "entry": entry, "args": args})
        if error:
            return Execution([], seconds, error)
        try:
            output = [json.loads(line) for line in raw.splitlines()]
            if output == [{"init_error": True}]:
                return Execution([], seconds, "candidate_init")
            if len(output) != len(args) or any(
                not isinstance(row, dict) or set(row) not in ({"value"}, {"error"}) for row in output
            ):
                raise ValueError
        except (ValueError, UnicodeError, RecursionError):
            return Execution([], seconds, "worker_protocol")
        return Execution(output, seconds)
