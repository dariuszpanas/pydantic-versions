from __future__ import annotations

from typing import Any

import pytest
from pydantic import AliasChoices, AliasPath, BaseModel, ConfigDict, Field, ValidationError

from pydantic_versions import (
    NestedFamily,
    SchemaFamily,
    SchemaVersion,
    VersionMetadata,
    VersionTransition,
    field_renamed,
    matching_labels,
)


class Feature(BaseModel):
    name: str = "deploy"
    enabled: bool = False
    internal: int = Field(0, exclude=True)
    conditional: int = Field(0, exclude_if=lambda value: value == 0)


class LegacyFeature(BaseModel):
    name: str


class Settings(BaseModel):
    feature: Feature


class LegacySettings(BaseModel):
    feature: LegacyFeature


def _family(body: type[BaseModel], nested: tuple[NestedFamily, ...] = ()) -> SchemaFamily[Settings]:
    return SchemaFamily(
        name="settings",
        model=Settings,
        versions=(SchemaVersion("legacy", wire_model=body), SchemaVersion("now")),
        nested=nested,
    )


@pytest.mark.parametrize("mapping", ["none", "stationary", "implicit"])
def test_nested_removal_only_changes_render_projection_steps(mapping: str) -> None:
    nested: tuple[NestedFamily, ...] = ()
    if mapping != "none":
        child = SchemaFamily(
            name="feature",
            model=Feature,
            versions=(SchemaVersion("old"), SchemaVersion("current")),
        )
        historical = "old" if mapping == "implicit" else "current"
        nested = (NestedFamily("feature", child, {"legacy": historical, "now": "current"}),)

    family = _family(LegacySettings, nested)
    original = Settings(feature=Feature(enabled=True))
    plan = family.plan_render("legacy")
    assert plan.semantics == "lossy"
    assert [(s.kind, s.schema_path) for s in plan.steps if s.semantics == "lossy"] == [
        ("projection", "$.feature.enabled")
    ]
    document = family.dump(version="legacy", data=original)
    assert document == {"feature": {"name": "deploy"}, "schema_version": "legacy"}
    assert family.validate(document).current_model == Settings(feature=Feature())

    complete = _family(Settings, nested)
    intact = complete.plan_render("legacy")
    assert intact.semantics == "exact"
    assert tuple(s for s in plan.steps if s.kind != "projection") == intact.steps
    assert family.describe() == complete.describe()
    assert family.plan_validation("legacy") == complete.plan_validation("legacy")
    assert family.plan_render("now") == complete.plan_render("now")
    assert (
        complete.validate(complete.dump(version="legacy", data=original)).current_model == original
    )


def test_stationary_grandchild_metadata_is_not_a_dropped_field() -> None:
    class Parent(BaseModel):
        settings: Settings

    class LegacyParent(BaseModel):
        settings: LegacySettings

    feature = SchemaFamily(name="feature", model=Feature, versions=(SchemaVersion("one"),))
    settings = SchemaFamily(
        name="settings",
        model=Settings,
        versions=(SchemaVersion("one"),),
        nested=(NestedFamily("feature", feature, matching_labels()),),
    )
    family = SchemaFamily(
        name="parent",
        model=Parent,
        versions=(SchemaVersion("legacy", wire_model=LegacyParent), SchemaVersion("now")),
        nested=(NestedFamily("settings", settings, {"legacy": "one", "now": "one"}),),
    )
    plan = family.plan_render("legacy")
    assert [s.schema_path for s in plan.steps if s.kind == "projection"] == [
        "$.settings.feature.enabled"
    ]
    original = Parent(settings=Settings(feature=Feature(enabled=True)))
    assert family.dump(version="legacy", data=original)["settings"] == {
        "feature": {"name": "deploy"}
    }


def test_recursive_siblings_each_get_a_finite_path_after_top_level_removals() -> None:
    class Node(Feature):
        next: Node | None = None

    class OldNode(LegacyFeature):
        next: OldNode | None = None

    class Tree(BaseModel):
        left: Node
        right: Node
        revision: int = 0

    class OldTree(BaseModel):
        left: OldNode
        right: OldNode

    family = SchemaFamily(
        name="tree",
        model=Tree,
        versions=(SchemaVersion("1", wire_model=OldTree), SchemaVersion("2")),
    )
    plan = family.plan_render("1")
    assert [s.schema_path for s in plan.steps if s.kind == "projection"] == [
        "revision",
        "$.left.enabled",
        "$.right.enabled",
    ]
    tree = Tree(left=Node(enabled=True), right=Node(enabled=True, next=Node(enabled=True)))
    payload = family.dump(version="1", data=tree)
    assert payload["left"] == {"name": "deploy", "next": None}
    assert payload["right"] == {"name": "deploy", "next": payload["left"]}


def test_nested_extra_policies_and_unconditional_exclusion() -> None:
    class Open(LegacyFeature):
        model_config = ConfigDict(extra="allow")

    class Closed(LegacyFeature):
        model_config = ConfigDict(extra="forbid")

    class Excluded(Open):
        enabled: bool = Field(False, exclude=True)

    class Allows(BaseModel):
        feature: Open

    class Rejects(BaseModel):
        feature: Closed

    class Excludes(BaseModel):
        feature: Excluded

    original = Settings(feature=Feature(enabled=True))
    allows = _family(Allows)
    assert allows.plan_render("legacy").semantics == "exact"
    assert allows.dump(version="legacy", data=original)["feature"]["enabled"] is True

    rejects = _family(Rejects)
    assert rejects.plan_render("legacy").semantics == "exact"
    with pytest.raises(ValidationError, match="extra_forbidden"):
        rejects.dump(version="legacy", data=original)

    excludes = _family(Excludes)
    plan = excludes.plan_render("legacy")
    assert [s.schema_path for s in plan.steps if s.semantics == "lossy"] == ["$.feature.enabled"]
    assert excludes.dump(version="legacy", data=original)["feature"] == {"name": "deploy"}


def test_whole_model_aliases_and_indirect_inputs() -> None:
    class Renamed(BaseModel):
        model_config = ConfigDict(validate_by_name=True)
        old: LegacyFeature = Field(alias="feature")

    class Aliased(LegacyFeature):
        active: bool = Field(validation_alias=AliasChoices("flag", "enabled"))

    class Preserves(BaseModel):
        feature: Aliased

    class Split(BaseModel):
        model_config = ConfigDict(validate_by_name=True)
        name: str = Field(validation_alias=AliasPath("feature", "name"))
        active: bool = Field(validation_alias=AliasPath("feature", "enabled"))

    original = Settings(feature=Feature(enabled=True))
    renamed = _family(Renamed)
    plan = renamed.plan_render("legacy")
    assert [s.schema_path for s in plan.steps if s.semantics == "lossy"] == ["$.feature.enabled"]
    assert renamed.dump(version="legacy", data=original)["feature"] == {"name": "deploy"}

    preserved = _family(Preserves)
    assert preserved.plan_render("legacy").semantics == "exact"
    assert preserved.dump(version="legacy", data=original)["feature"]["active"] is True
    split = _family(Split)
    assert split.plan_render("legacy").semantics == "exact"
    assert split.dump(version="legacy", data=original)["active"] is True


def test_disabled_alias_does_not_consume_a_retained_extra() -> None:
    class Outer(BaseModel):
        settings: Settings

    class KeepsExtras(BaseModel):
        model_config = ConfigDict(extra="allow", validate_by_alias=False, validate_by_name=True)
        previous: LegacyFeature | None = Field(None, validation_alias="feature")

    class Legacy(BaseModel):
        settings: KeepsExtras

    family = SchemaFamily(
        name="outer",
        model=Outer,
        versions=(SchemaVersion("legacy", wire_model=Legacy), SchemaVersion("now")),
    )
    assert family.plan_render("legacy").semantics == "exact"
    original = Outer(settings=Settings(feature=Feature(enabled=True)))
    document = family.dump(version="legacy", data=original)
    assert document["settings"]["feature"]["enabled"] is True


@pytest.mark.parametrize("metadata", [None, VersionMetadata()])
@pytest.mark.parametrize(
    "config",
    [
        ConfigDict(extra="allow"),
        ConfigDict(extra="allow", validate_by_name=False),
        ConfigDict(extra="allow", validate_by_name=True),
        ConfigDict(extra="allow", populate_by_name=True),
    ],
)
def test_nested_alias_consumes_only_names_accepted_at_render_time(
    metadata: VersionMetadata | None, config: ConfigDict
) -> None:
    class Outer(BaseModel):
        settings: Settings

    class KeepsExtras(BaseModel):
        model_config = config
        feature: LegacyFeature | None = Field(None, alias="unused")

    class Legacy(BaseModel):
        settings: KeepsExtras

    family = SchemaFamily(
        name="outer",
        model=Outer,
        versions=(SchemaVersion("legacy", wire_model=Legacy), SchemaVersion("now")),
        version_metadata=metadata,
    )
    plan = family.plan_render("legacy")
    original = Outer(settings=Settings(feature=Feature(enabled=True)))
    settings = family.dump(version="legacy", data=original)["settings"]
    # Some supported Pydantic versions drop the by_name override when
    # validating through the family-owned metadata wrapper.
    if "feature" in settings:
        assert settings["feature"]["enabled"] is True
        assert settings["unused"] is None
        assert plan.semantics == "exact"
        assert not any(step.kind == "projection" for step in plan.steps)
    else:
        assert settings == {"unused": {"name": "deploy"}}
        assert plan.semantics == "lossy"
        assert [s.schema_path for s in plan.steps if s.semantics == "lossy"] == [
            "$.settings.feature.enabled"
        ]


def test_nested_alias_cannot_consume_a_siblings_canonical_name() -> None:
    class Outer(BaseModel):
        settings: Settings

    class HistoricalSettings(BaseModel):
        model_config = ConfigDict(extra="allow")
        feature: LegacyFeature | None = Field(None, validation_alias="unused")
        unused: bool = False

    class Legacy(BaseModel):
        settings: HistoricalSettings

    family = SchemaFamily(
        name="outer",
        model=Outer,
        versions=(SchemaVersion("legacy", wire_model=Legacy), SchemaVersion("now")),
    )
    original = Outer(settings=Settings(feature=Feature(enabled=True)))
    plan = family.plan_render("legacy")
    assert [s.schema_path for s in plan.steps if s.semantics == "lossy"] == [
        "$.settings.feature.enabled"
    ]
    assert family.dump(version="legacy", data=original)["settings"] == {
        "feature": {"name": "deploy"},
        "unused": False,
    }


def test_nested_factory_can_retain_excluded_input_without_running_at_plan_time() -> None:
    calls: list[bool] = []

    def extract(data: dict[str, Any]) -> bool:
        calls.append(data["enabled"])
        return data["enabled"]

    class Encoded(LegacyFeature):
        enabled: bool = Field(exclude=True)
        active: bool = Field(default_factory=extract)

    class Legacy(BaseModel):
        feature: Encoded

    family = _family(Legacy)
    assert family.plan_render("legacy").semantics == "exact"
    assert not calls
    original = Settings(feature=Feature(enabled=True))
    assert family.dump(version="legacy", data=original)["feature"]["active"] is True
    assert calls == [True]


def test_projected_child_rename_is_not_a_removal_by_the_parent() -> None:
    class Renamed(LegacyFeature):
        active: bool

    class Legacy(BaseModel):
        feature: Renamed

    child = SchemaFamily(
        name="feature",
        model=Feature,
        versions=(
            SchemaVersion("legacy", patches=(field_renamed("enabled", "active"),)),
            SchemaVersion("now"),
        ),
    )
    family = _family(Legacy, (NestedFamily("feature", child, matching_labels()),))
    assert family.plan_render("legacy").semantics == "exact"
    original = Settings(feature=Feature(enabled=True))
    document = family.dump(version="legacy", data=original)
    assert document["feature"] == {"name": "deploy", "active": True}
    assert family.validate(document).current_model == original


@pytest.mark.parametrize("body", [None, LegacyFeature])
def test_custom_child_downgrade_owns_explicit_parent_semantics(
    body: type[BaseModel] | None,
) -> None:
    calls: list[str] = []

    def downgrade(data: dict[str, Any]) -> dict[str, Any]:
        calls.append("downgrade")
        return {"name": f"{data['name']}/{data['enabled']}"}

    def upgrade(data: dict[str, Any]) -> dict[str, Any]:
        name, flag = data["name"].rsplit("/", 1)
        return {"name": name, "enabled": flag == "True"}

    child = SchemaFamily(
        model=Feature,
        name="feature",
        versions=(SchemaVersion("legacy", wire_model=body), SchemaVersion("now")),
        transitions=(
            VersionTransition(
                "legacy", "now", upgrade=upgrade, downgrade=downgrade, downgrade_semantics="exact"
            ),
        ),
    )
    family = _family(LegacySettings, (NestedFamily("feature", child, matching_labels()),))
    assert family.plan_render("legacy").semantics == "exact"
    assert not calls
    original = Settings(feature=Feature(enabled=True))
    document = family.dump(version="legacy", data=original)
    assert document["feature"] == {"name": "deploy/True"}
    assert family.validate(document).current_model == original
    assert calls == ["downgrade"]
