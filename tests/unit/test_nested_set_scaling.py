"""Exercise the local benchmark on both sides of the indexing threshold."""

import json
import os
import subprocess
import sys
from pathlib import Path


def test_set_scaling_checks_outputs_and_reports_separate_measurements(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    env = {**os.environ, "PYTHONPATH": str(root / "src")}
    env.pop("PYTHONTRACEMALLOC", None)
    result = subprocess.run(
        [
            sys.executable,
            str(root / "benchmarks" / "nested_set_scaling.py"),
            "--sizes",
            "8",
            "64",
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
    assert [case["children"] for case in report["results"]] == [8, 64]
    for case in report["results"]:
        assert case["dump_samples_ns"] == [case["median_dump_ns"]]
        assert case["dump_peak_bytes"] > 0
        assert case["scan_peak_bytes"] > 0
        assert case["profile_scan_calls"] == 1
