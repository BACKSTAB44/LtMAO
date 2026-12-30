from __future__ import annotations

import argparse
import json
import sys
import statistics
from pathlib import Path

from PIL import Image, ImageChops, ImageStat


def load_manifest(folder: Path) -> dict:
    path = folder / "gui-pages.json"
    if not path.is_file():
        raise SystemExit(f"Missing GUI page report: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--baseline-startup-samples", type=Path)
    parser.add_argument("--candidate-startup-samples", type=Path)
    parser.add_argument(
        "--max-changed-fraction",
        type=float,
        default=0.0,
        help="Maximum proportion of changed pixels accepted per page (0.0 means exact).",
    )
    args = parser.parse_args()
    if not 0.0 <= args.max_changed_fraction <= 1.0:
        raise SystemExit("--max-changed-fraction must be between 0.0 and 1.0.")

    baseline = args.baseline.resolve()
    candidate = args.candidate.resolve()
    left = load_manifest(baseline)
    right = load_manifest(candidate)
    if left.get("failures") or right.get("failures"):
        raise SystemExit("A baseline or candidate GUI page failed to build.")

    left_pages = {str(item["id"]): item for item in left["pages"]}
    right_pages = {str(item["id"]): item for item in right["pages"]}
    if set(left_pages) != set(right_pages):
        raise SystemExit(
            "GUI page ID coverage differs: "
            f"baseline={sorted(left_pages)}, candidate={sorted(right_pages)}"
        )

    rows = []
    failed = []
    def read_startup_samples(path: Path | None, fallback: object) -> list[float]:
        if path is None:
            return [float(fallback)] if isinstance(fallback, (int, float)) else []
        payload = json.loads(path.read_text(encoding="utf-8"))
        values = payload.get("samples_ms") if isinstance(payload, dict) else None
        if not isinstance(values, list) or not values:
            raise SystemExit(f"Startup sample file is empty or invalid: {path}")
        try:
            samples = [float(value) for value in values]
        except (TypeError, ValueError) as error:
            raise SystemExit(f"Invalid startup sample in {path}: {error}")
        if any(value <= 0 for value in samples):
            raise SystemExit(f"Startup samples must all be positive: {path}")
        return samples

    baseline_samples = read_startup_samples(
        args.baseline_startup_samples, left.get("window_visible_ms")
    )
    candidate_samples = read_startup_samples(
        args.candidate_startup_samples, right.get("window_visible_ms")
    )
    baseline_visible_ms = (
        round(statistics.median(baseline_samples), 3) if baseline_samples else None
    )
    candidate_visible_ms = (
        round(statistics.median(candidate_samples), 3) if candidate_samples else None
    )
    startup_delta_ms = None
    startup_delta_percent = None
    if baseline_visible_ms is not None and candidate_visible_ms is not None:
        startup_delta_ms = round(candidate_visible_ms - baseline_visible_ms, 3)
        if baseline_visible_ms > 0:
            startup_delta_percent = round((startup_delta_ms / baseline_visible_ms) * 100, 2)
        print(
            f"First visible window median ({len(baseline_samples)} samples each): "
            f"baseline {baseline_visible_ms:.3f} ms {baseline_samples}, "
            f"Python 3.14 {candidate_visible_ms:.3f} ms {candidate_samples} "
            f"({startup_delta_ms:+.3f} ms, {startup_delta_percent:+.2f}%)"
        )
    for page_id in sorted(left_pages, key=int):
        left_file = left_pages[page_id].get("screenshot")
        right_file = right_pages[page_id].get("screenshot")
        if not left_file or not right_file:
            failed.append(page_id)
            continue

        with Image.open(baseline / left_file) as source:
            before = source.convert("RGBA")
        with Image.open(candidate / right_file) as source:
            after = source.convert("RGBA")

        if before.size != after.size:
            rows.append({
                "page_id": int(page_id),
                "same_size": False,
                "baseline_size": list(before.size),
                "candidate_size": list(after.size),
                "changed_fraction": 1.0,
                "mean_absolute_channel_difference": None,
            })
            failed.append(page_id)
            continue

        difference = ImageChops.difference(before, after)
        changed = difference.convert("L").point(lambda value: 255 if value else 0)
        changed_pixels = sum(1 for value in changed.getdata() if value)
        total_pixels = before.width * before.height
        changed_fraction = changed_pixels / max(1, total_pixels)
        mean_difference = sum(ImageStat.Stat(difference).mean) / 4.0
        passed = changed_fraction <= args.max_changed_fraction
        rows.append({
            "page_id": int(page_id),
            "same_size": True,
            "changed_fraction": changed_fraction,
            "mean_absolute_channel_difference": mean_difference,
            "pass": passed,
        })
        if not passed:
            failed.append(page_id)
        print(
            f"Page {page_id}: changed {changed_fraction:.4%} of pixels "
            f"(mean channel difference {mean_difference:.4f})"
        )

    report = {
        "baseline_python": left.get("python"),
        "candidate_python": right.get("python"),
        "maximum_changed_fraction": args.max_changed_fraction,
        "baseline_window_visible_ms": baseline_visible_ms,
        "candidate_window_visible_ms": candidate_visible_ms,
        "baseline_startup_samples_ms": baseline_samples,
        "candidate_startup_samples_ms": candidate_samples,
        "startup_delta_ms": startup_delta_ms,
        "startup_delta_percent": startup_delta_percent,
        "pages": rows,
        "failed_page_ids": failed,
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")
    if failed:
        print(f"FAIL: visual differences exceeded threshold on pages {failed}.")
        return 1
    print(f"PASS: GUI snapshots remained within the {args.max_changed_fraction:.3%} per-page visual threshold.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
