from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path
from typing import Any


def read_reports(folder: Path, pattern: str, minimum: int) -> list[dict[str, Any]]:
    paths = sorted(folder.glob(pattern))
    if len(paths) < minimum:
        raise ValueError(
            f"{folder} contains {len(paths)} profile reports matching {pattern!r}; "
            f"at least {minimum} are required."
        )

    reports: list[dict[str, Any]] = []
    for path in paths:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or payload.get("window_visible") is not True:
            raise ValueError(f"{path} does not record a visible first window.")
        if not isinstance(payload.get("profile_ms"), dict):
            raise ValueError(f"{path} is missing per-stage profile data.")
        reports.append(payload)
    return reports


def summarize(values: list[float]) -> dict[str, float]:
    if not values:
        raise ValueError("Cannot summarize an empty measurement set.")
    ordered = sorted(values)
    median = statistics.median(values)
    return {
        "count": float(len(values)),
        "median_ms": median,
        "mean_ms": statistics.fmean(values),
        "min_ms": ordered[0],
        "p25_ms": statistics.median(ordered[: max(1, len(ordered) // 2)]),
        "p75_ms": statistics.median(ordered[len(ordered) // 2 :]),
        "max_ms": ordered[-1],
        "median_absolute_deviation_ms": statistics.median(
            abs(value - median) for value in values
        ),
    }


def metric_values(reports: list[dict[str, Any]], metric: str) -> list[float]:
    values: list[float] = []
    for report in reports:
        if metric.startswith("profile_ms."):
            value = report["profile_ms"].get(metric.removeprefix("profile_ms."))
        else:
            value = report.get(metric)
        if not isinstance(value, (int, float)):
            raise ValueError(f"Profile report is missing numeric metric {metric!r}.")
        values.append(float(value))
    return values


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline-dir", required=True, type=Path)
    parser.add_argument("--candidate-dir", required=True, type=Path)
    parser.add_argument("--baseline-pattern", default="stage-profile-baseline-*.json")
    parser.add_argument("--candidate-pattern", default="stage-profile-python314-*.json")
    parser.add_argument("--minimum-samples", type=int, default=5)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    baseline = read_reports(args.baseline_dir, args.baseline_pattern, args.minimum_samples)
    candidate = read_reports(args.candidate_dir, args.candidate_pattern, args.minimum_samples)

    metrics = [
        "interpreter_bootstrap_ms",
        "application_startup_ms",
        "profile_ms.first_window_visible_total",
    ]
    common_stages = set.intersection(
        *(set(report["profile_ms"]) for report in baseline + candidate)
    )
    metrics.extend(f"profile_ms.{name}" for name in sorted(common_stages))

    comparisons: dict[str, Any] = {}
    for metric in metrics:
        baseline_summary = summarize(metric_values(baseline, metric))
        candidate_summary = summarize(metric_values(candidate, metric))
        delta = candidate_summary["median_ms"] - baseline_summary["median_ms"]
        delta_percent = (
            delta / baseline_summary["median_ms"] * 100.0
            if baseline_summary["median_ms"] else 0.0
        )
        comparisons[metric] = {
            "baseline": baseline_summary,
            "candidate": candidate_summary,
            "delta_median_ms": delta,
            "delta_median_percent": delta_percent,
        }

    result = {
        "baseline_sample_count": len(baseline),
        "candidate_sample_count": len(candidate),
        "baseline_prewarm_enabled": baseline[0].get("prewarm_enabled"),
        "candidate_prewarm_enabled": candidate[0].get("prewarm_enabled"),
        "metrics": comparisons,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2), encoding="utf-8")

    print(
        f"Stage-profile medians from {len(baseline)} baseline and "
        f"{len(candidate)} candidate runs:"
    )
    for metric, values in sorted(
        comparisons.items(),
        key=lambda item: abs(item[1]["delta_median_ms"]),
        reverse=True,
    ):
        print(
            f"  {metric}: "
            f"{values['baseline']['median_ms']:.3f} -> "
            f"{values['candidate']['median_ms']:.3f} ms "
            f"({values['delta_median_ms']:+.3f} ms, "
            f"{values['delta_median_percent']:+.2f}%)"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
