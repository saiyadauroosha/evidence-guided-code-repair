"""Hand-authored fixtures for the offline demonstration."""

from .gemini import Reply
from .sandbox import Execution
from .settings import STAGES

# Each fixture supplies source bodies and explicit outcomes for the individual inputs.
FIXTURES = [
    {
        "entry": "magnitude", "spec": "Return the absolute value of x.",
        "inputs": (5, -2, -9, 0), "expected": (5, 2, 9, 0),
        "initial": ("x", (5, -2, -9, 0)),
        "self_repair": ("abs(x)", (5, 2, 9, 0)),
        "critic": "Negative inputs should become positive.",
        "critic_repair": ("-x if x < 0 else x", (5, 2, 9, 0)),
        "resample_a": ("abs(x)", (5, 2, 9, 0)),
        "resample_b": ("0", (0, 0, 0, 0)),
    },
    {
        "entry": "increment", "spec": "Add one to x.",
        "inputs": (1, -1, 50, 0), "expected": (2, 0, 51, 1),
        "initial": ("x + 1", (2, 0, 51, 1)),
        "self_repair": ("x + 1", (2, 0, 51, 1)),
        "critic": "Incorrect example critique: add two instead.",
        "critic_repair": ("x + 2", (3, 1, 52, 2)),
        "resample_a": ("1 + x", (2, 0, 51, 1)),
        "resample_b": ("x + 2", (3, 1, 52, 2)),
    },
    {
        "entry": "is_even", "spec": "Return whether x is even, including negative numbers.",
        "inputs": (1, 2, -2, -3), "expected": (False, True, True, False),
        "initial": ("x % 2 == 0", (False, True, True, False)),
        "self_repair": ("not x % 2", (False, True, True, False)),
        "critic": "Incorrect example critique: exclude all negative numbers.",
        "critic_repair": ("x >= 0 and x % 2 == 0", (False, True, False, False)),
        "resample_a": ("x % 2 == 0", (False, True, True, False)),
        "resample_b": ("x % 2 == 1", (True, False, False, True)),
    },
    {
        "entry": "clamp_nonnegative", "spec": "Return x when x is nonnegative and zero otherwise.",
        "inputs": (0, 2, -2, 5), "expected": (0, 2, 0, 5),
        "initial": ("0 if x == 2 else max(0, x)", (0, 0, 0, 5)),
        "self_repair": ("max(0, x)", (0, 2, 0, 5)),
        "critic": "The special case for two is incorrect. Incorrect example advice: return x directly.",
        "critic_repair": ("x", (0, 2, -2, 5)),
        "resample_a": ("0 if x < 0 else x", (0, 2, 0, 5)),
        "resample_b": ("0", (0, 0, 0, 0)),
    },
]


def fixtures():
    available, reserved, replies, outcomes = {}, {}, {}, {}
    for fixture in FIXTURES:
        task = "Synthetic/" + fixture["entry"]
        entry = fixture["entry"]
        inputs = fixture["inputs"]
        cases = [{"args": [x], "expected": expected} for x, expected in zip(inputs, fixture["expected"])]
        available[task] = {"task_id": task, "entry": entry, "prompt": fixture["spec"],
                           "atol": 0, "cases": cases[:2]}
        reserved[task] = {"cases": cases[2:]}
        for stage in STAGES:
            if stage == "critic":
                replies[task, stage] = fixture[stage]
                continue
            body, results = fixture[stage]
            source = f"def {entry}(x):\n    return {body}"
            replies[task, stage] = source
            outcomes[source + "\n"] = dict(zip(inputs, results))
    return available, reserved, replies, outcomes


class FixtureModel:
    def __init__(self, replies):
        self.replies = replies
        self.prompts = []

    def generate(self, prompt, *, task, stage):
        self.prompts.append(prompt)
        return Reply(0.0, text=self.replies[task, stage])


class RecordedRunner:
    """Return hand-authored outcomes; no source is executed by this class."""

    def __init__(self, outcomes):
        self.outcomes = outcomes

    def execute(self, code, entry, args):
        return Execution([{"value": self.outcomes[code][x]} for (x,) in args], 0.0)
