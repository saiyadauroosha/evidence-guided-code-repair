"""Experiment conditions and selection. No reserved data enters this module."""

import json
import re


def extract_code(text):
    text = text.strip()
    fenced = re.fullmatch(r"```(?:python|py)?[ \t]*\n(.*?)\n```", text, flags=re.S | re.I)
    return (fenced.group(1) if fenced else text) + "\n"


def prompt_for(stage, task, initial=None, feedback=None, critique=None):
    problem = f"Preserve the public entry point {task['entry']!r}.\nSpecification:\n{task['prompt']}"
    code_request = (
        "Return only a complete Python source file including imports and the function definition. "
        "Use only the Python standard library. Do not include markdown or test code.\n"
    )
    if stage in ("initial", "resample_a", "resample_b"):
        return "Implement the Python function.\n" + code_request + problem
    evidence = (f"\nInitial source:\n{initial}\nAvailable execution feedback (JSON):\n"
                f"{json.dumps(feedback, ensure_ascii=True)}")
    if stage == "critic":
        return (
            "Review this implementation for functional bugs. Provide concise plain-text diagnosis "
            "and concrete repair guidance. Do not return a replacement program.\n" + problem + evidence
        )
    instruction = "Revise the initial implementation using the execution feedback when appropriate. "
    review = ""
    if stage == "critic_repair":
        instruction += "Consider the independent review as fallible advice. "
        review = f"\nCritic review:\n{critique}"
    return instruction + "You may return the initial source unchanged.\n" + code_request + problem + evidence + review


def feedback_for(task, statuses):
    failures = []
    for index, (case, status) in enumerate(zip(task["cases"], statuses)):
        if status != "pass" and len(failures) < 5:
            arguments = json.dumps(case["args"], ensure_ascii=True)
            failures.append({"case": index + 1, "args": arguments[:500], "outcome": status})
    return {"passes": statuses.count("pass"), "total": len(statuses), "examples": failures}


def gate(before, after):
    if after is None:
        return False, "proposal_unavailable"
    if len(before) != len(after):
        raise ValueError("Acceptance requires matching available test cases")
    if any(old == "pass" and new != "pass" for old, new in zip(before, after)):
        return False, "lost_available_pass"
    if after.count("pass") <= before.count("pass"):
        return False, "no_available_improvement"
    return True, "preserved_passes_and_improved"


def choose_resample(before, scores):
    """Choose among independently generated alternatives using only available scores."""
    best = "initial"
    best_passes = before.count("pass")
    for stage in ("resample_a", "resample_b"):
        result = scores.get(stage)
        accepted, _ = gate(before, result)
        if accepted and result.count("pass") > best_passes:
            best, best_passes = stage, result.count("pass")
    return best
