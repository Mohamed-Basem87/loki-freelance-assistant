"""Measure import time and memory of key app modules in fresh subprocesses.

Usage: python -m benchmarks.import_probe [--out benchmarks/import_baseline.json]
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

MODULES = ("app.wiring.composition", "app.infra.healthcheck")

PROBE_CODE = r"""
import importlib, json, sys, time, tracemalloc
import psutil

module = sys.argv[1]
proc = psutil.Process()
rss_before = proc.memory_info().rss
tracemalloc.start()
started = time.perf_counter()
importlib.import_module(module)
elapsed = time.perf_counter() - started
_, peak = tracemalloc.get_traced_memory()
tracemalloc.stop()
rss_after = proc.memory_info().rss
print(json.dumps({
    "module": module,
    "import_wall_s": elapsed,
    "tracemalloc_peak_bytes": peak,
    "rss_before_bytes": rss_before,
    "rss_after_bytes": rss_after,
    "rss_delta_bytes": rss_after - rss_before,
}))
"""


def probe(module: str, repetitions: int = 3, env: dict | None = None) -> dict:
    samples = []
    for _ in range(repetitions):
        result = subprocess.run(
            [sys.executable, "-c", PROBE_CODE, module],
            cwd=str(Path(__file__).resolve().parent.parent),
            capture_output=True,
            text=True,
            env=env,
            check=True,
        )
        samples.append(json.loads(result.stdout.strip().splitlines()[-1]))
    summary = {}
    for key in samples[0]:
        if key == "module":
            continue
        values = sorted(s[key] for s in samples)
        mid = len(values) // 2
        median = values[mid] if len(values) % 2 else (values[mid - 1] + values[mid]) / 2
        summary[key] = {"median": median, "max": values[-1], "samples": values}
    return {"module": module, "repetitions": repetitions, "metrics": summary}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="benchmarks/import_baseline.json")
    parser.add_argument("--repetitions", type=int, default=3)
    args = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="loki_import_probe_") as tmp:
        env = dict(__import__("os").environ)
        env.update(
            {
                "STATE_FILE_PATH": str(Path(tmp) / "state.json"),
                "DATABASE_FILE_PATH": str(Path(tmp) / "loki.db"),
                "HEARTBEAT_FILE_PATH": str(Path(tmp) / "heartbeat.txt"),
                "SCRAPER_DATA_DIR": str(Path(tmp) / "scraper"),
            }
        )
        results = {
            "schema": "loki-import-probe/1",
            "python": sys.version.split()[0],
            "modules": [probe(m, args.repetitions, env=env) for m in MODULES],
        }
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
