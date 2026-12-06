"""Resumable selection and final scoring in two separate phases."""

import time

from .benchmark import case_status, digest, encoded
from .gemini import PAUSING, RETRYABLE, request_payload
from .protocol import choose_resample, extract_code, feedback_for, gate, prompt_for
from .settings import METHOD_STAGES, STAGES
from .store import Pause


def request(store, model, settings, task, stage, prompt):
    if store.get("model_version_changed"):
        raise Pause("The provider changed the resolved model version. This run is frozen")
    attempts = store.stage_attempts(task, stage)
    if attempts:
        last = attempts[-1]
        if last["text"] is not None:
            return last["text"]
        if last["error"] not in RETRYABLE or len(attempts) >= 2:
            return None
    while True:
        key = store.reserve(task, stage, settings, len(request_payload(prompt, settings)) + 512)
        if key is None:
            return None
        reply = store.finish(key, model.generate(prompt, task=task, stage=stage))
        if reply.error == "model_version_changed":
            raise Pause("The provider changed the resolved model version. This run is frozen")
        if reply.error in PAUSING:
            if reply.error == "rate_limit":
                raise Pause("Gemini returned HTTP 429. Resume after the recorded cooldown and confirm project quota")
            raise Pause(f"Gemini returned HTTP {reply.http_status}. Check the configured model and local project key")
        if reply.error not in RETRYABLE:
            return reply.text


def grade(runner, task, source):
    cases = task["cases"]
    execution = runner.execute(source, task["entry"], [case["args"] for case in cases])
    if execution.error:
        statuses = ["execution_error"] * len(cases)
    else:
        if len(execution.outcomes) != len(cases):
            raise ValueError("Runner returned the wrong number of test results")
        statuses = [case_status(case, outcome, task["entry"], task["atol"])
                    for case, outcome in zip(cases, execution.outcomes)]
    return {"statuses": statuses, "seconds": execution.seconds, "error": execution.error}


def select_task(store, runner, model, settings, task):
    started = time.monotonic()
    task_id = task["task_id"]
    sources, visible = {}, {}
    critique = None
    feedback = None
    for stage in STAGES:
        if stage in ("self_repair", "critic", "critic_repair") and "initial" not in sources:
            continue
        if stage == "critic_repair" and critique is None:
            continue
        prompt = prompt_for(stage, task, sources.get("initial"), feedback, critique)
        text = request(store, model, settings, task_id, stage, prompt)
        if text is None:
            continue
        if stage == "critic":
            critique = text
            continue
        source = sources[stage] = extract_code(text)
        source_hash = digest(source.encode("utf-8", errors="surrogatepass"))
        visible[stage] = store.available(task_id, source_hash, lambda: grade(runner, task, source))
        if stage == "initial":
            feedback = feedback_for(task, visible[stage]["statuses"])
    before = visible["initial"]["statuses"] if "initial" in visible else None
    after = visible["critic_repair"]["statuses"] if "critic_repair" in visible else None
    accepted, reason = gate(before, after) if before is not None else (False, "initial_unavailable")
    candidates = {
        "initial": "initial",
        "self_repair": "self_repair",
        "critic_ungated": "critic_repair",
        "critic_gated": "critic_repair" if accepted else "initial",
        "independent_resample": choose_resample(
            before if before is not None else ["fail"] * len(task["cases"]),
            {stage: item["statuses"] for stage, item in visible.items()},
        ),
    }
    store.record("selections", task_id, {
        "selections": {method: stage if stage in sources else None for method, stage in candidates.items()},
        "gate": {"accepted": accepted, "reason": reason},
        "available": visible,
        "selection_seconds": time.monotonic() - started,
    })


def select_all(store, runner, model, settings, tasks, progress):
    with store.session("selection"):
        done = store.results("selections")
        for task_id, task in tasks.items():
            if task_id not in done:
                select_task(store, runner, model, settings, task)
                progress(f"Saved selection for {task_id}")
        store.put("frozen_choices_sha256", digest(encoded(store.results("selections"))))


def frozen_choices(store, task_ids):
    choices = store.results("selections")
    if set(choices) != set(task_ids) or store.get("frozen_choices_sha256") != digest(encoded(choices)):
        raise ValueError("Final scoring requires all candidate choices to be frozen")
    return choices


def score_all(store, runner, context, reserved, choices, progress):
    with store.session("scoring"):
        done = store.results("scores")
        for task_id, task in context.items():
            if task_id in done:
                continue
            scoring_task = {"entry": task["entry"], "atol": task["atol"], "cases": reserved[task_id]["cases"]}
            shared = {}
            results = {}
            for method in METHOD_STAGES:
                stage = choices[task_id]["selections"][method]
                if stage is None:
                    results[method] = None
                    continue
                attempts = store.stage_attempts(task_id, stage)
                source = extract_code(attempts[-1]["text"])
                if source not in shared:
                    shared[source] = grade(runner, scoring_task, source)
                results[method] = {
                    "statuses": shared[source]["statuses"],
                    "error": shared[source]["error"],
                    "seconds": shared[source]["seconds"],
                }
            store.record("scores", task_id, {
                "methods": results, "unique_suite_seconds": sum(item["seconds"] for item in shared.values()),
            })
            progress(f"Saved final score for {task_id}")
