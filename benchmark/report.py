"""Write the benchmark table into README.md from the raw results.

uv run python -m benchmark.report
"""

import json
from collections import defaultdict
from pathlib import Path
from statistics import median
from typing import Any

from benchmark.run import RESULTS, SITES

README = Path(__file__).parent.parent / "README.md"
START, END = "<!-- benchmark:start -->", "<!-- benchmark:end -->"
AGENTS = {"heuristic": "Heuristic", "ollama": "Ollama", "gemini": "Gemini"}
Run = dict[str, Any]


def _load() -> dict[tuple[str, int, str], list[Run]]:
    groups: dict[tuple[str, int, str], list[Run]] = defaultdict(list)
    for path in sorted(RESULTS.glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            run = json.loads(line)
            groups[run["site"], run["max_steps"], run["agent"]].append(run)
    return groups


def _spread(values: list[float], suffix: str = "") -> str:
    middle, low, high = median(values), min(values), max(values)
    text = f"{middle:g}{suffix}"
    return text if low == high else f"{text} ({low:g} to {high:g})"


def _row(site: str, steps: int, agent: str, runs: list[Run]) -> str:
    if not runs:
        return f"| {site} | {steps} | {AGENTS[agent]} | pending | pending | pending | pending | 0 |"
    scores = [run["score"] for run in runs]
    name = (runs[-1]["model"] or AGENTS[agent]).split("/")[-1]
    label = name if agent == "heuristic" else f"{AGENTS[agent]} `{name}`"
    found = _spread([score["found"] for score in scores])
    false = _spread([len(score["false_positives"]) for score in scores])
    accuracy = [
        round(100 * score["fields_correct"] / score["fields_expected"], 1)
        for score in scores
        if score["fields_expected"]
    ]
    fields = _spread(accuracy, "%") if accuracy else "nothing to compare"
    seconds = _spread([round(run["seconds"]) for run in runs], " s")
    return (
        f"| {site} | {steps} | {label} | {found} of {scores[0]['expected']} | {false} | "
        f"{fields} | {seconds} | {len(runs)} |"
    )


def render() -> str:
    groups = _load()
    budgets = sorted({steps for _, steps, _ in groups})
    lines = [
        "| Site | Step limit | Explorer | Endpoints found | False positives | Correct fields | "
        "Time | Runs |",
        "|---|---|---|---|---|---|---|---|",
    ]
    lines += [
        _row(site, steps, agent, groups.get((site, steps, agent), []))
        for site in SITES
        for steps in budgets
        for agent in AGENTS
    ]
    commits = sorted({run["commit"] for runs in groups.values() for run in runs})
    lines += [
        "",
        f"Median, with the range when runs differ. Measured at commit {', '.join(commits)}.",
    ]
    return "\n".join(lines)


def main() -> None:
    text = README.read_text(encoding="utf-8")
    before, _, rest = text.partition(START)
    _, _, after = rest.partition(END)
    if not after:
        raise SystemExit(f"README.md needs the markers {START} and {END}")
    README.write_text(f"{before}{START}\n{render()}\n{END}{after}", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
