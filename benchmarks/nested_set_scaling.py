"""Measure a warmed public set dump separately from allocation and profiling runs."""

from __future__ import annotations

import argparse
import cProfile
import gc
import json
import platform
import statistics
import time
import tracemalloc
from pathlib import Path
from typing import Any

import pydantic
from pydantic import BaseModel

import pydantic_versions
from pydantic_versions import NestedFamily, SchemaFamily, SchemaVersion, matching_labels
from pydantic_versions._runtime_nested import _has_duplicate_payload


class Child(BaseModel, frozen=True):
    value: int


class Parent(BaseModel):
    children: set[Child]


def _measure(family: SchemaFamily[Parent], count: int, repeats: int) -> dict[str, Any]:
    expected = set(range(count))
    model = Parent(children={Child(value=i) for i in expected})

    def dump() -> dict[str, Any]:
        return family.dump(data=model, version="1")

    def check(document: dict[str, Any]) -> None:
        rows = document["children"]
        if (
            document["schema_version"] != "1"
            or len(rows) != count
            or any(row.keys() != {"value"} for row in rows)
            or {row["value"] for row in rows} != expected
        ):
            raise AssertionError("Nested dump changed the values, metadata or set cardinality")

    check(dump())
    samples = []
    for _ in range(repeats):
        gc.collect()
        start = time.perf_counter_ns()
        result = dump()
        samples.append(time.perf_counter_ns() - start)
        check(result)
        del result

    # Report both the complete operation and the isolated scan. Their peaks
    # occur at different points in the operation and should not be added.
    gc.collect()
    tracemalloc.start()
    try:
        document = dump()
        _, dump_peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    check(document)
    rows = document["children"]
    tracemalloc.start()
    try:
        duplicate = _has_duplicate_payload(rows)
        _, scan_peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    if duplicate:
        raise AssertionError("Distinct children were reported as duplicates")

    with cProfile.Profile() as profile:
        profiled = dump()
    check(profiled)
    scan = next(
        entry for entry in profile.getstats() if entry.code is _has_duplicate_payload.__code__
    )
    return {
        "children": count,
        "dump_samples_ns": samples,
        "median_dump_ns": statistics.median(samples),
        "dump_peak_bytes": dump_peak,
        "scan_peak_bytes": scan_peak,
        "profile_scan_calls": scan.callcount,
        "profile_scan_seconds": scan.totaltime,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", type=int, nargs="+", default=[500, 1000, 2000, 4000])
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()
    if args.repeats < 1 or min(args.sizes) < 1:
        parser.error("Sizes and repeats must be positive")
    if tracemalloc.is_tracing():
        parser.error("Disable external tracemalloc before timing dumps")
    versions = (SchemaVersion("1"),)
    child = SchemaFamily(model=Child, name="child", versions=versions)
    parent = SchemaFamily(
        model=Parent,
        name="parent",
        versions=versions,
        nested=(NestedFamily("children", child, matching_labels()),),
    )
    report = {
        "python": platform.python_version(),
        "platform": platform.platform(),
        "pydantic": pydantic.__version__,
        "source_root": str(Path(pydantic_versions.__file__).resolve().parent.parent),
        "repeats": args.repeats,
        "results": [_measure(parent, count, args.repeats) for count in args.sizes],
    }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
