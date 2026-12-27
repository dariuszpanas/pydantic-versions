from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path


def test_scaling_report_counts_references_and_distinct_steps(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    env = {**os.environ, "PYTHONPATH": str(root / "src")}
    env.pop("PYTHONTRACEMALLOC", None)
    result = subprocess.run(
        [
            sys.executable,
            str(root / "benchmarks" / "plan_scaling.py"),
            "--labels",
            "1",
            "10",
            "--repeats",
            "1",
        ],
        cwd=tmp_path,
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    report = json.loads(result.stdout)
    assert Path(report["source_root"]) == root / "src"
    assert [case["labels"] for case in report["results"]] == [1, 10]
    for case in report["results"]:
        count = case["labels"]
        assert case["step_references"] == count * (count + 6)
        assert case["distinct_step_objects"] == case["distinct_step_values"] == 7 * count
        assert case["route_tuple_bytes"] > 0
        assert case["traced_peak_bytes"] > 0
        assert case["compile_samples_ns"] == [case["median_compile_ns"]]
        assert len(case["plans_sha256"]) == 64
