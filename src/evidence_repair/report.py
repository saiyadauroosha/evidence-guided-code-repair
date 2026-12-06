"""Redacted exports and a self-contained report with an example viewer."""

import csv
import html
import json
from collections import Counter
from pathlib import Path

from .gemini import TOKEN_FIELDS
from .protocol import extract_code
from .settings import METHOD_STAGES

LABELS = {
    "initial": "Initial solution",
    "self_repair": "Self-repair",
    "critic_ungated": "Critic–Repairer, ungated",
    "critic_gated": "Critic–Repairer, gated",
    "independent_resample": "Independent resampling",
}
CSV_FIELDS = (
    "method", "tasks_scored", "tasks_passed", "pass_rate", "paired_tasks", "successful_repairs",
    "harmful_changes", "any_reserved_case_lost", "any_reserved_case_gained", "reserved_cases_passed",
    "reserved_cases_total", "reserved_case_execution_errors", "reserved_suite_error_count",
    "logical_requests_per_task", "attributed_api_attempts", "attributed_reported_total_tokens",
    "attributed_api_response_seconds", "attributed_reserved_suite_seconds",
)


def passed(result):
    return result is not None and all(value == "pass" for value in result["statuses"])


def totals(attempts):
    token_totals = {field: sum(row["usage"].get(field, 0) for row in attempts)
                    for field in TOKEN_FIELDS if any(field in row["usage"] for row in attempts)}
    return {
        "attempts": len(attempts),
        "response_timing_count": sum(row["elapsed"] is not None for row in attempts),
        "response_seconds": sum(row["elapsed"] or 0 for row in attempts),
        "errors": dict(Counter(row["error"] for row in attempts if row["error"])),
        "finish_reasons": dict(Counter(row["finish_reason"] for row in attempts if row["finish_reason"])),
        "reported_tokens": token_totals,
        "attempts_with_token_metadata": sum(bool(row["usage"]) for row in attempts),
    }


def rolling_peaks(attempts):
    """Peak usage in a trailing minute, measured at each attempt's start."""
    result = {"attempts": 0, "reported_input_tokens": 0, "estimated_input_bytes": 0}
    for attempt in attempts:
        window = [row for row in attempts if 0 <= attempt["started"] - row["started"] < 60]
        result["attempts"] = max(result["attempts"], len(window))
        result["reported_input_tokens"] = max(
            result["reported_input_tokens"], sum(row["usage"].get("promptTokenCount", 0) for row in window),
        )
        result["estimated_input_bytes"] = max(
            result["estimated_input_bytes"], sum(row["input_bytes"] for row in window),
        )
    return result


def method_summary(method, baseline, amounts, attributable):
    observed = [result for result in amounts if result is not None]
    pairs = [(before, after) for before, after in zip(baseline, amounts) if before and after]
    counts = Counter(status for result in observed for status in result["statuses"])
    task_passes = sum(passed(result) for result in observed)
    errors = Counter(result["error"] for result in observed if result["error"])
    api = totals(attributable)
    return {
        "tasks_scored": len(observed),
        "tasks_passed": task_passes,
        "pass_rate": task_passes / len(observed) if observed else None,
        "paired_tasks": len(pairs),
        "successful_repairs": sum(not passed(before) and passed(after) for before, after in pairs),
        "harmful_changes": sum(passed(before) and not passed(after) for before, after in pairs),
        "any_reserved_case_lost": sum(any(a == "pass" and b != "pass"
                                          for a, b in zip(before["statuses"], after["statuses"]))
                                      for before, after in pairs),
        "any_reserved_case_gained": sum(any(a != "pass" and b == "pass"
                                            for a, b in zip(before["statuses"], after["statuses"]))
                                        for before, after in pairs),
        "reserved_cases_passed": counts["pass"],
        "reserved_cases_total": sum(counts.values()),
        "reserved_case_execution_errors": counts["execution_error"],
        "reserved_suite_error_count": sum(errors.values()),
        "reserved_suite_errors": dict(errors),
        "logical_requests_per_task": len(METHOD_STAGES[method]),
        "attributed_api_attempts": api["attempts"],
        "attributed_reported_total_tokens": api["reported_tokens"].get("totalTokenCount"),
        "attributed_api_response_seconds": api["response_seconds"],
        "attributed_api": api,
        "attributed_reserved_suite_seconds": sum(result["seconds"] for result in observed),
    }


def summarize(store):
    manifest = store.get("manifest")
    if manifest is None:
        raise ValueError("Run has no saved manifest")
    synthetic = manifest["mode"] == "synthetic"
    attempts = store.public_attempts()
    real_attempts = [] if synthetic else attempts
    selections, scores = store.results("selections"), store.results("scores")
    baseline = [record["methods"]["initial"] for record in scores.values()]
    methods = {
        method: method_summary(method, baseline, [record["methods"][method] for record in scores.values()],
                               [row for row in real_attempts if row["stage"] in stages])
        for method, stages in METHOD_STAGES.items()
    }
    gate_outcomes = Counter()
    gate_comparison = {"paired_tasks": 0, "gated_pass_ungated_fail": 0,
                       "ungated_pass_gated_fail": 0, "same_pass_outcome": 0}
    for task, record in selections.items():
        decision = record["gate"]
        gate_outcomes["accepted" if decision["accepted"] else "kept_initial_or_unavailable"] += 1
        if task not in scores:
            continue
        scored = scores[task]["methods"]
        initial, proposal = scored["initial"], scored["critic_ungated"]
        gated = scored["critic_gated"]
        if proposal is not None and gated is not None:
            gate_comparison["paired_tasks"] += 1
            if passed(gated) and not passed(proposal):
                gate_comparison["gated_pass_ungated_fail"] += 1
            elif passed(proposal) and not passed(gated):
                gate_comparison["ungated_pass_gated_fail"] += 1
            else:
                gate_comparison["same_pass_outcome"] += 1
        if initial is None or proposal is None:
            continue
        if passed(initial) != passed(proposal):
            improvement = "useful" if passed(proposal) else "harmful"
            action = "accepted" if decision["accepted"] else "rejected"
            gate_outcomes[f"{action}_{improvement}"] += 1
    sessions = [dict(row) for row in store.db.execute("SELECT * FROM sessions ORDER BY rowid")]
    closed_sessions = [row for row in sessions if row["elapsed"] is not None]
    wall_span = (max(row["started"] + row["elapsed"] for row in closed_sessions)
                 - sessions[0]["started"]) if closed_sessions else None
    available_runs = [json.loads(row["value"]) for row in store.db.execute("SELECT value FROM available_runs")]
    return {
        "manifest": manifest,
        "tasks_selected": len(selections),
        "tasks_final_scored": len(scores),
        "methods": methods,
        "gate": dict(gate_outcomes),
        "gate_comparison": gate_comparison,
        "gate_reasons": dict(Counter(row["gate"]["reason"] for row in selections.values())),
        "available_suite_errors": dict(Counter(row["error"] for row in available_runs if row["error"])),
        "available_case_execution_errors": sum(row["statuses"].count("execution_error") for row in available_runs),
        "api": {**totals(real_attempts), "rolling_minute_peaks": rolling_peaks(real_attempts)},
        "scripted_requests": len(attempts) if synthetic else 0,
        "timing": {
            "recorded_elapsed_seconds": sum(row["elapsed"] for row in closed_sessions),
            "wall_span_seconds": wall_span,
            "incomplete_sessions": sum(row["elapsed"] is None for row in sessions),
            "selection_seconds": sum(row["elapsed"] or 0 for row in sessions if row["phase"] == "selection"),
            "scoring_seconds": sum(row["elapsed"] or 0 for row in sessions if row["phase"] == "scoring"),
            "available_suite_seconds": sum(row["seconds"] for row in available_runs),
            "reserved_suite_seconds": sum(row["unique_suite_seconds"] for row in scores.values()),
            "sessions": sessions,
        },
    }


def format_html(store, report):
    esc = html.escape
    synthetic = report["manifest"]["mode"] == "synthetic"
    label = "Synthetic offline demonstration" if synthetic else "Development pilot"
    model = report["manifest"].get("settings", {}).get("model_id") or "Scripted fixtures"
    completed = report["tasks_final_scored"]
    planned = len(report["manifest"]["task_ids"])
    api = report["api"]
    timing = report["timing"]
    gate = report["gate"]
    comparison = report["gate_comparison"]
    methods = report["methods"]
    chart_rows, change_rows, table_rows = [], [], []
    max_change = max(1, *(max(stat["successful_repairs"], stat["harmful_changes"]) for stat in methods.values()))
    for method, stat in methods.items():
        name = esc(LABELS[method])
        rate = stat["pass_rate"]
        denominator = stat["tasks_scored"]
        if rate is None:
            bar = "<span>Pending</span>"
        else:
            bar = (f'<meter min="0" max="1" value="{rate}" aria-label="{name} pass rate"></meter> '
                   f'{stat["tasks_passed"]}/{denominator} ({rate:.0%})')
        chart_rows.append(f"<li><span>{name}</span><div>{bar}</div></li>")
        success, harm = stat["successful_repairs"], stat["harmful_changes"]
        changes = "Pending" if not stat["paired_tasks"] else (
            f'<meter min="0" max="{max_change}" value="{success}" aria-label="{name} gained"></meter> +{success} '
            f'<meter class="loss" min="0" max="{max_change}" value="{harm}" aria-label="{name} lost"></meter> −{harm}'
        )
        change_rows.append(f"<li><span>{name}</span><div>{changes}</div></li>")
        cells = [name, denominator, stat["paired_tasks"], stat["any_reserved_case_lost"],
                 stat["reserved_case_execution_errors"], stat["attributed_api_attempts"],
                 stat["attributed_reported_total_tokens"], f'{stat["attributed_api_response_seconds"]:.2f}']
        table_rows.append("<tr>" + "".join(f"<td>{cell if cell is not None else '—'}</td>" for cell in cells) + "</tr>")

    examples = []
    scores = store.results("scores")
    for task, item in store.results("selections").items():
        comparison_rows = []
        for method, stage in item["selections"].items():
            best_available = item["available"].get(stage)
            visible = "—" if best_available is None else (
                f'{best_available["statuses"].count("pass")}/{len(best_available["statuses"])}'
            )
            result = scores.get(task, {}).get("methods", {}).get(method)
            final = "—" if result is None else f'{result["statuses"].count("pass")}/{len(result["statuses"])}'
            comparison_rows.append(f"<tr><td>{esc(LABELS[method])}</td><td>{esc(stage or 'Unavailable')}</td>"
                                   f"<td>{visible}</td><td>{final}</td></tr>")
        code_blocks = []
        for stage, title in (("initial", "Initial source"), ("critic_repair", "Critic–Repairer proposal")):
            tries = store.stage_attempts(task, stage)
            if tries and tries[-1]["text"] is not None:
                code_blocks.append(f"<h3>{title}</h3><pre><code>{esc(extract_code(tries[-1]['text']))}</code></pre>")
        reason = esc(item["gate"]["reason"].replace("_", " "))
        examples.append(f"""<details><summary>{esc(task)} · {reason}</summary>
<table><thead><tr><th>Method</th><th>Selected source</th><th>Available</th><th>Reserved</th></tr></thead>
<tbody>{''.join(comparison_rows)}</tbody></table>{''.join(code_blocks)}</details>""")
    script_note = ("Scripted replies and fixture outcomes are synthetic. Gemini attempts: zero."
                   if synthetic else f'Gemini attempts: {api["attempts"]}. API response time: {api["response_seconds"]:.2f} s.')
    gate_note = " · ".join(f"{esc(key.replace('_', ' '))} {value}" for key, value in gate.items()) or "Pending"
    return f"""<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{label} | Evidence-Guided Code Repair</title>
<style>
:root{{font:16px/1.5 system-ui;color:#172c25;background:#f2f5ee}}body{{margin:0}}
main{{max-width:960px;margin:auto;padding:3rem 1.25rem}}h1{{letter-spacing:-.04em;font-size:clamp(2rem,6vw,3.75rem);line-height:1.02;margin:.75rem 0}}
h2{{margin:0 0 1rem}}h3{{font-size:1rem}}section{{background:#fff;padding:1.25rem 1.5rem;margin:1rem 0;border:1px solid #ccdad0;border-radius:12px;overflow:auto}}
header p{{color:#405449}}ul{{list-style:none;margin:0;padding:0}}li{{display:grid;grid-template-columns:minmax(10rem,1fr) 2fr;gap:1rem;margin:.45rem 0;align-items:center}}
meter{{width:min(60%,12rem);height:.9rem;vertical-align:middle}}meter::-webkit-meter-optimum-value{{background:#147055}}meter::-moz-meter-bar{{background:#147055}}
li:has(meter.loss) meter{{width:min(24%,7rem)}}meter.loss::-webkit-meter-optimum-value{{background:#b94432}}meter.loss::-moz-meter-bar{{background:#b94432}}
table{{border-collapse:collapse;width:100%;font-size:.9rem}}th,td{{border-bottom:1px solid #dfebe1;text-align:left;padding:.55rem}}
details{{padding:.75rem 0;border-bottom:1px solid #dfebe1}}summary{{cursor:pointer;font-weight:650}}pre{{background:#edf4ef;padding:1rem;overflow:auto}}
@media(max-width:580px){{main{{padding-top:1.5rem}}li{{grid-template-columns:1fr;gap:0}}}}
</style></head>
<body><main><header><b>{label}</b><h1>Evidence-Guided Code Repair</h1>
<p>{esc(model)} · {completed}/{planned} tasks scored · {timing["recorded_elapsed_seconds"]:.2f} s recorded experiment time</p>
<p>{script_note}</p></header>
<section><h2>Tasks passing every reserved case</h2><ul>{''.join(chart_rows)}</ul></section>
<section><h2>Gains and losses against the initial solution</h2><p>Task-level pass transitions on paired, scored outputs.</p><ul>{''.join(change_rows)}</ul></section>
<section><h2>Gate decisions</h2><p>{gate_note}</p>
<p>On {comparison["paired_tasks"]} scored pairs, only the gated arm passed
{comparison["gated_pass_ungated_fail"]} tasks and only the ungated arm passed
{comparison["ungated_pass_gated_fail"]} tasks.</p></section>
<section><h2>Coverage and cost</h2><p>Method-level usage includes shared stages. Global usage appears above.</p>
<table><thead><tr><th>Method</th><th>Scored</th><th>Paired</th><th>Any case lost</th><th>Case errors</th>
<th>API attempts</th><th>Reported tokens</th><th>API seconds</th></tr></thead><tbody>{''.join(table_rows)}</tbody></table></section>
<section><h2>Examples</h2>{''.join(examples) or '<p>No saved selections yet.</p>'}</section>
</main></body></html>
"""


def write_report(store, destination: Path):
    report = summarize(store)
    destination.mkdir(parents=True, exist_ok=True)
    (destination / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    with (destination / "methods.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for method, record in report["methods"].items():
            writer.writerow({"method": method, **record})
    with (destination / "attempts.jsonl").open("w") as handle:
        for attempt in store.public_attempts():
            row = {"mode": report["manifest"]["mode"], **attempt}
            handle.write(json.dumps(row) + "\n")
    (destination / "index.html").write_text(format_html(store, report))
    return report
