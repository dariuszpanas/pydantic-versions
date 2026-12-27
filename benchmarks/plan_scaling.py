"""Measure fresh family compilation and eager plan storage for long histories."""

from __future__ import annotations

import argparse
import gc
import hashlib
import json
import platform
import statistics
import sys
import time
import tracemalloc
from pathlib import Path
from typing import Any

import pydantic
from pydantic import BaseModel

import pydantic_versions
from pydantic_versions import PlanStep, SchemaFamily, SchemaVersion


class Payload(BaseModel):
    value: int


def _family(labels: tuple[str, ...]) -> SchemaFamily[Payload]:
    return SchemaFamily(
        model=Payload,
        name="plan_scaling",
        versions=tuple(SchemaVersion(label) for label in labels),
    )


def _measure(count: int, repeats: int) -> dict[str, Any]:
    labels = tuple(map(str, range(count)))
    samples_ns = []
    for _ in range(repeats):
        family = _family(labels)
        gc.collect()
        start = time.perf_counter_ns()
        family.compile()
        samples_ns.append(time.perf_counter_ns() - start)
        del family

    # Trace one separate compile. Keep the family alive while recording the
    # peak, and stop tracing before allocating any measurement structures.
    family = _family(labels)
    gc.collect()
    tracemalloc.start()
    try:
        family.compile()
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    objects: set[int] = set()
    values: set[PlanStep] = set()
    references = 0
    tuple_bytes = 0
    digest = hashlib.sha256()
    for label in labels:
        for plan in (family.plan_validation(label), family.plan_render(label)):
            references += len(plan.steps)
            tuple_bytes += sys.getsizeof(plan.steps)
            objects.update(id(step) for step in plan.steps)
            values.update(plan.steps)
            digest.update(json.dumps(plan.to_dict(), sort_keys=True).encode("utf-8"))
            digest.update(b"\n")
    if references != count * (count + 6) or len(values) != 7 * count:
        raise RuntimeError(f"Unexpected identity-plan shape for {count} labels")
    return {
        "labels": count,
        "compile_samples_ns": samples_ns,
        "median_compile_ns": statistics.median(samples_ns),
        "traced_peak_bytes": peak,
        "step_references": references,
        "distinct_step_objects": len(objects),
        "distinct_step_values": len(values),
        "route_tuple_bytes": tuple_bytes,
        "plans_sha256": digest.hexdigest(),
    }


def _positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return number


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--labels", nargs="+", type=_positive_int, default=[10, 50, 100, 200])
    parser.add_argument("--repeats", type=_positive_int, default=3)
    args = parser.parse_args()
    if tracemalloc.is_tracing():
        parser.error("Disable external tracemalloc before timing compilation")

    # Warm interpreter and dependency initialization, never a measured family.
    _family(("old", "new")).compile()
    report = {
        "python": platform.python_version(),
        "platform": platform.platform(),
        "pydantic": pydantic.__version__,
        "source_root": str(Path(pydantic_versions.__file__).resolve().parent.parent),
        "repeats": args.repeats,
        "results": [_measure(count, args.repeats) for count in args.labels],
    }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
