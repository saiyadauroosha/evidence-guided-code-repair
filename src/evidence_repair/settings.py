"""Validated, non-secret settings and the fixed comparison budget."""

import json
import math
import re
from dataclasses import dataclass, fields
from pathlib import Path

DATASET = "HumanEval+ v0.1.10"
TASK_LIMIT = 20
ATTEMPT_LIMIT = 150
PROTOCOL = 1
STAGES = ("initial", "self_repair", "critic", "critic_repair", "resample_a", "resample_b")
METHOD_STAGES = {
    "initial": ("initial",),
    "self_repair": ("initial", "self_repair"),
    "critic_ungated": ("initial", "critic", "critic_repair"),
    "critic_gated": ("initial", "critic", "critic_repair"),
    "independent_resample": ("initial", "resample_a", "resample_b"),
}


@dataclass(frozen=True)
class Settings:
    model_id: str = ""
    task_count: int = TASK_LIMIT
    attempt_cap: int = ATTEMPT_LIMIT
    min_interval_seconds: float = 15.0
    daily_attempt_limit: int = ATTEMPT_LIMIT
    input_bytes_per_minute: int = 240000
    api_timeout_seconds: float = 60.0
    suite_timeout_seconds: float = 15.0
    temperature: float = 0.4
    top_p: float = 0.95
    max_output_tokens: int = 4096

    @classmethod
    def read(cls, path: Path):
        raw = json.loads(path.read_text())
        if not isinstance(raw, dict) or set(raw) - {field.name for field in fields(cls)}:
            raise ValueError("Configuration contains unknown settings")
        settings = cls(**raw)
        for name, low, high in (
            ("task_count", 1, TASK_LIMIT), ("attempt_cap", 1, ATTEMPT_LIMIT),
            ("daily_attempt_limit", 1, ATTEMPT_LIMIT), ("max_output_tokens", 128, 8192),
            ("input_bytes_per_minute", 1000, 240000),
        ):
            value = getattr(settings, name)
            if type(value) is not int or not low <= value <= high:
                raise ValueError(f"{name} must be an integer from {low} through {high}")
        for name, low, high in (
            ("min_interval_seconds", 1, 3600), ("api_timeout_seconds", 1, 180),
            ("suite_timeout_seconds", 1, 90), ("temperature", 0, 2), ("top_p", 0.01, 1),
        ):
            value = getattr(settings, name)
            if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
                raise ValueError(f"{name} must be a number from {low} through {high}")
        if settings.planned > settings.attempt_cap:
            raise ValueError(f"attempt_cap must cover {settings.planned} first attempts")
        if not isinstance(settings.model_id, str) or (
            settings.model_id and not re.fullmatch(r"gemini-[a-z0-9][a-z0-9.-]{1,95}", settings.model_id)
        ):
            raise ValueError("model_id must be an exact Gemini model ID, without a models/ prefix")
        return settings

    @property
    def planned(self):
        return self.task_count * len(STAGES)

    @property
    def generation(self):
        return {"temperature": self.temperature, "topP": self.top_p,
                "maxOutputTokens": self.max_output_tokens, "candidateCount": 1}


def local_key(path: Path):
    """Read a single, literal assignment without sourcing executable shell code."""
    if not path.is_file():
        raise ValueError("Create the local .env from .env.example and set GEMINI_API_KEY")
    if path.stat().st_mode & 0o077:
        raise ValueError("Set local credential file permissions with chmod 600 .env")
    keys = [line.split("=", 1)[1].strip() for line in path.read_text().splitlines()
            if line.startswith("GEMINI_API_KEY=")]
    if len(keys) != 1 or not re.fullmatch(r"(?:AQ\.)?[A-Za-z0-9_-]{20,200}", keys[0]):
        raise ValueError("Set one literal GEMINI_API_KEY assignment in the local .env")
    return keys[0]
