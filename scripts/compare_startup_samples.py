from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path


def load_samples(path: Path) -> list[float]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    samples = payload.get("samples_ms")
    if not isinstance(samples, list) or len(samples) < 9:
        raise ValueError(f"{path} must contain at least 9 startup samples.")
    values = [float(value) for value in samples]
    if any(value <= 0 for value in values):
        raise ValueError(f"{path} contains a non-positive startup measurement.")
    return values


def summarize(samples: list[float]) -> dict[str, float]:
    ordered = sorted(samples)
    return {
        "count": float(len(samples)),
        "median_ms": statistics.median(samples),
        "mean_ms": statistics.fmean(samples),
        "min_ms": ordered[0],
        "p25_ms": statistics.median(ordered[:len(ordered) // 2]),
        "p75_ms": statistics.median(ordered[(len(ordered) + 1) // 2:]),
        "max_ms": ordered[-1],
        "median_absolute_deviation_ms": statistics.median(
            abs(value - statistics.median(samples)) for value in samples
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--candidate", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    baseline = load_samples(args.baseline)
    candidate = load_samples(args.candidate)
    baseline_summary = summarize(baseline)
    candidate_summary = summarize(candidate)
    delta_ms = candidate_summary["median_ms"] - baseline_summary["median_ms"]
    delta_percent = delta_ms / baseline_summary["median_ms"] * 100.0

    result = {
        "baseline_samples_ms": baseline,
        "candidate_samples_ms": candidate,
        "baseline": baseline_summary,
        "candidate": candidate_summary,
        "delta_median_ms": delta_ms,
        "delta_median_percent": delta_percent,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2), encoding="utf-8")

    print("Python 3.13 baseline:")
    for key, value in baseline_summary.items():
        print(f"  {key}: {value:.3f}")
    print("Python 3.14 candidate:")
    for key, value in candidate_summary.items():
        print(f"  {key}: {value:.3f}")
    print(
        f"Median startup difference: {delta_ms:+.3f} ms "
        f"({delta_percent:+.2f}%)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
