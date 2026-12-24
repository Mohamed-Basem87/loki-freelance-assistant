"""Compare two benchmark result JSON files.

Usage:
    python -m benchmarks.compare baseline.json after.json
    python -m benchmarks.compare baseline.json after.json --out diff.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

KEY_METRICS = (
    "wall_s",
    "cpu_s",
    "tracemalloc_peak_bytes",
    "rss_delta_bytes",
    "disk_bytes_written",
    "snapshot_reads",
    "snapshot_writes",
    "state_saves",
    "state_serializations",
    "loop_lag_max_s",
    "loop_lag_p95_s",
    "jobs_processed",
    "duplicates",
    "missed_jobs",
    "simulated_latency_total_s",
)


def _stat(entry: dict, metric: str) -> float | None:
    return entry.get("metrics", {}).get(metric, {}).get("median")


def compare(before: dict, after: dict) -> dict:
    out = {
        "schema": "loki-benchmark-compare/1",
        "before_mode": before.get("mode"),
        "after_mode": after.get("mode"),
        "scenarios": {},
    }
    for name, before_entry in before.get("scenarios", {}).items():
        after_entry = after.get("scenarios", {}).get(name)
        if after_entry is None:
            continue
        metrics = {}
        for metric in KEY_METRICS:
            b = _stat(before_entry, metric)
            a = _stat(after_entry, metric)
            if b is None or a is None:
                continue
            delta = a - b
            ratio = (a / b) if b else (1.0 if a == 0 else float("inf"))
            metrics[metric] = {
                "baseline": b,
                "after": a,
                "delta": delta,
                "ratio": ratio,
                "change_pct": (ratio - 1.0) * 100.0 if b else None,
            }
        out["scenarios"][name] = {
            "metrics": metrics,
            "baseline_max": {
                m: v["max"]
                for m, v in before_entry.get("metrics", {}).items()
                if m in KEY_METRICS
            },
            "after_max": {
                m: v["max"]
                for m, v in after_entry.get("metrics", {}).items()
                if m in KEY_METRICS
            },
        }
    return out


def _fmt(value: float) -> str:
    if abs(value) >= 1_000_000:
        return f"{value / 1_000_000:.3f}M"
    if abs(value) >= 1_000:
        return f"{value / 1_000:.2f}k"
    return f"{value:.4f}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline")
    parser.add_argument("after")
    parser.add_argument("--out", default=None)
    args = parser.parse_args()

    before = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
    after = json.loads(Path(args.after).read_text(encoding="utf-8"))
    diff = compare(before, after)

    print(
        f"{'scenario':28s} {'metric':26s} {'baseline':>12s} {'after':>12s} "
        f"{'ratio':>8s} {'delta':>12s}"
    )
    for name, entry in diff["scenarios"].items():
        for metric, m in entry["metrics"].items():
            if metric not in ("wall_s", "cpu_s", "disk_bytes_written", "tracemalloc_peak_bytes",
                              "state_serializations", "loop_lag_max_s", "missed_jobs"):
                continue
            ratio = f"{m['ratio']:>7.3f}x" if m["ratio"] != float("inf") else "     n/a"
            print(
                f"{name:28s} {metric:26s} {_fmt(m['baseline']):>12s} "
                f"{_fmt(m['after']):>12s} {ratio} {_fmt(m['delta']):>12s}"
            )

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(diff, indent=2), encoding="utf-8")
        print(f"[compare] wrote {out_path}")


if __name__ == "__main__":
    main()
