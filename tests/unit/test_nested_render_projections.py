from __future__ import annotations

from typing import Any

import pytest
from pydantic import BaseModel

from pydantic_versions import (
    IrreversibleTransitionError,
    NestedFamily,
    PlanStep,
    SchemaFamily,
    SchemaVersion,
    VersionTransition,
    field_removed,
)


class Feature(BaseModel):
    enabled: bool = False


class Config(BaseModel):
    left: Feature | None = None
    right: Feature | None = None


class Envelope(BaseModel):
    config: Config


def _config_family(
    removed: str,
    *transitions: VersionTransition,
) -> SchemaFamily[Config]:
    child = SchemaFamily(
        model=Feature,
        name="feature",
        versions=tuple(
            SchemaVersion(label, patches=(field_removed("enabled"),) if label == removed else ())
            for label in ("old", "middle", "now")
        ),
        transitions=transitions,
    )
    return SchemaFamily(
        model=Config,
        name="config",
        versions=tuple(SchemaVersion(label) for label in ("a", "b", "c", "d")),
        nested=(
            NestedFamily("left", child, {"a": "middle", "b": "middle", "c": "old", "d": "now"}),
            NestedFamily("right", child, {"a": "now", "b": "old", "c": "now", "d": "now"}),
        ),
    )


def _nested(family: SchemaFamily[Any], label: str) -> list[PlanStep]:
    return [step for step in family.plan_render(label).steps if step.kind == "nested"]


@pytest.mark.parametrize("removed", ["old", "middle"])
def test_only_the_final_projection_of_each_path_contributes_to_render_loss(removed: str) -> None:
    family = _config_family(removed)
    plan = family.plan_render("a")
    final_loss = removed == "middle"
    assert plan.semantics == ("lossy" if final_loss else "exact")
    steps = _nested(family, "a")
    assert [(s.schema_path, s.direction, s.target_version, s.semantics) for s in steps] == [
        ("$.left", "downgrade", "old", "exact"),
        ("$.left", "upgrade", "middle", "lossy" if final_loss else "not_applicable"),
        ("$.right", "downgrade", "old", "exact"),
        ("$.right", "upgrade", "now", "not_applicable"),
    ]
    assert all(step.conditional for step in steps)
    assert steps[1] is _nested(family, "b")[1]  # Only the right path moves after b.
    assert family.plan_render("c").semantics == ("exact" if final_loss else "lossy")
    assert family.plan_render("b").semantics == "lossy"
    assert family.plan_render("d").semantics == "exact"
    assert family.dump(version="a", data=Config())["left"] is None

    original = Config(left=Feature(enabled=True), right=Feature(enabled=True))
    document = family.dump(version="a", data=original)
    assert document["left"] == ({} if final_loss else {"enabled": True})
    assert document["right"] == {"enabled": True}
    assert (family.validate(document).current_model != original) == final_loss

    # A single outer transition can span all of the child's transitions.
    wrapper = SchemaFamily(
        model=Envelope,
        name="wrapper",
        versions=(SchemaVersion("previous"), SchemaVersion("latest")),
        nested=(NestedFamily("config", family, {"previous": "a", "latest": "d"}),),
    )
    assert _nested(wrapper, "previous")[0].semantics == plan.semantics
    wrapped = wrapper.dump(version="previous", data=Envelope(config=original))
    assert (wrapper.validate(wrapped).current_model.config != original) == final_loss


def test_real_transition_loss_survives_an_intermediate_removal() -> None:
    def drop_enabled(data: dict[str, Any]) -> dict[str, Any]:
        data.pop("enabled", None)
        return data

    family = _config_family(
        "old",
        VersionTransition("old", "middle", downgrade=drop_enabled, downgrade_semantics="lossy"),
    )
    assert family.plan_render("a").semantics == "lossy"
    assert _nested(family, "a")[0] is _nested(family, "c")[0]
    assert _nested(family, "a")[0].semantics == "lossy"
    document = family.dump(version="a", data=Config(left=Feature(enabled=True)))
    assert document["left"] == {"enabled": False}


def test_unavailable_transition_precedes_both_final_and_intermediate_loss() -> None:
    family = _config_family("old", VersionTransition("old", "middle", upgrade=lambda data: data))
    for label in ("a", "b", "c"):
        with pytest.raises(IrreversibleTransitionError, match="feature"):
            family.plan_render(label)
    assert family.plan_render("d").semantics == "exact"


def test_explicit_projection_inference_depends_on_callbacks_actually_traversed() -> None:
    class HistoricalFeature(BaseModel):
        stored: bool = False

    class Flags(BaseModel):
        feature: Feature

    calls: list[str] = []

    def encode(data: dict[str, Any]) -> dict[str, Any]:
        calls.append("encode")
        return {**data, "stored": data["enabled"]}

    def decode(data: dict[str, Any]) -> dict[str, Any]:
        calls.append("decode")
        return {"enabled": data.get("stored", data.get("enabled"))}

    child = SchemaFamily(
        model=Feature,
        name="feature",
        versions=(
            SchemaVersion("old"),
            SchemaVersion("middle", wire_model=HistoricalFeature),
            SchemaVersion("now"),
        ),
        transitions=(
            VersionTransition(
                "old", "middle", upgrade=encode, downgrade=decode, downgrade_semantics="exact"
            ),
        ),
    )
    family = SchemaFamily(
        model=Flags,
        name="flags",
        versions=tuple(SchemaVersion(label) for label in ("a", "b", "c", "d")),
        nested=(
            NestedFamily("feature", child, {"a": "middle", "b": "old", "c": "middle", "d": "now"}),
        ),
    )
    assert family.plan_render("c").semantics == "lossy"
    assert family.plan_render("a").semantics == "exact"
    assert calls == []
    original = Flags(feature=Feature(enabled=True))
    assert family.dump(version="c", data=original)["feature"] == {"stored": False}
    document = family.dump(version="a", data=original)
    assert document["feature"] == {"stored": True}
    assert calls == ["decode", "encode"]
    assert family.validate(document).current_model == original


@pytest.mark.parametrize("source", ["old", "middle"])
def test_parent_can_encode_fields_even_when_the_child_label_stays_fixed(source: str) -> None:
    class Stored(BaseModel):
        stored: bool = False

    class Flags(BaseModel):
        feature: Feature

    def encode(data: dict[str, Any]) -> dict[str, Any]:
        return {"feature": {"stored": data["feature"]["enabled"]}}

    def decode(data: dict[str, Any]) -> dict[str, Any]:
        return {"feature": {"enabled": data["feature"]["stored"]}}

    child = SchemaFamily(
        name="feature",
        model=Feature,
        versions=(
            SchemaVersion("old"),
            SchemaVersion("middle", wire_model=Stored),
            SchemaVersion("now"),
        ),
    )
    family = SchemaFamily(
        name="flags",
        model=Flags,
        versions=(SchemaVersion("a"), SchemaVersion("b"), SchemaVersion("c")),
        nested=(NestedFamily("feature", child, {"a": "middle", "b": source, "c": "now"}),),
        transitions=(
            VersionTransition(
                "a", "b", upgrade=decode, downgrade=encode, downgrade_semantics="exact"
            ),
        ),
    )
    assert family.plan_render("b").semantics == ("lossy" if source == "middle" else "exact")
    assert family.plan_render("a").semantics == "exact"
    original = Flags(feature=Feature(enabled=True))
    document = family.dump(version="a", data=original)
    assert document["feature"] == {"stored": True}
    assert family.validate(document).current_model == original


def test_implicit_child_upgrade_propagates_inferred_loss_through_an_outer_family() -> None:
    class Narrow(BaseModel):
        name: str = "legacy"

    child = SchemaFamily(
        name="feature",
        model=Feature,
        versions=(
            SchemaVersion("old"),
            SchemaVersion("middle", wire_model=Narrow),
            SchemaVersion("now"),
        ),
    )
    labels = ("old", "middle", "now")
    config = SchemaFamily(
        name="config",
        model=Config,
        versions=tuple(SchemaVersion(label) for label in labels),
        nested=(NestedFamily("left", child, {label: label for label in labels}),),
    )
    wrapper = SchemaFamily(
        model=Envelope,
        name="wrapper",
        versions=tuple(SchemaVersion(label) for label in ("a", "b", "c")),
        nested=(NestedFamily("config", config, {"a": "middle", "b": "old", "c": "now"}),),
    )
    assert wrapper.plan_render("b").semantics == "exact"
    assert wrapper.plan_render("a").semantics == "lossy"
    original = Envelope(config=Config(left=Feature(enabled=True)))
    document = wrapper.dump(version="a", data=original)
    assert document["config"]["left"] == {"name": "legacy"}
    assert wrapper.validate(document).current_model.config.left == Feature(enabled=False)
