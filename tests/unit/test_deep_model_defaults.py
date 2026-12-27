"""Model-instance defaults follow the same mapped families as supplied data."""

import pytest
from pydantic import BaseModel, Field

from pydantic_versions import (
    NestedFamily,
    SchemaFamily,
    SchemaVersion,
    UnsupportedWireModelError,
    dump_versioned,
    field_default,
    field_removed,
    field_renamed,
    matching_labels,
    schema_version,
    validate_versioned,
    versioned_schema,
)


def test_deep_defaults_follow_each_mapped_version_and_historical_name() -> None:
    def unexpected_factory() -> int:
        pytest.fail("an explicit default value must not invoke the leaf factory")

    class Leaf(BaseModel):
        value: int = Field(default_factory=unexpected_factory)
        internal: str = Field(default="internal", exclude=True)

    class Branch(BaseModel):
        leaf: Leaf

    class Root(BaseModel):
        branch: Branch = Branch(leaf=Leaf(value=15))

    leaf = SchemaFamily(
        model=Leaf,
        name="leaf",
        versions=(
            SchemaVersion("L1", patches=(field_renamed("value", "amount"),)),
            SchemaVersion("L2"),
        ),
    )
    branch = SchemaFamily(
        model=Branch,
        name="branch",
        versions=(
            SchemaVersion("B1", patches=(field_renamed("leaf", "item"),)),
            SchemaVersion("B2"),
        ),
        nested=(NestedFamily("leaf", leaf, {"B1": "L1", "B2": "L2"}),),
    )
    root = SchemaFamily(
        model=Root,
        name="root",
        versions=(SchemaVersion("R1"), SchemaVersion("R2")),
        nested=(NestedFamily("branch", branch, {"R1": "B1", "R2": "B2"}),),
    ).compile()

    for label, branch_label, leaf_label, child_key, value_key in (
        ("R1", "B1", "L1", "item", "amount"),
        ("R2", "B2", "L2", "leaf", "value"),
    ):
        expected = {"branch": {child_key: {value_key: 15}}, "schema_version": label}
        result = root.validate({}, version=label)
        assert result.current_model == Root()
        assert root.defaults_for(version=label) == expected
        assert root.dump(version=label, data=result.current_model) == expected

        wire = root.model_for(label)
        branch_default = {
            child_key: {value_key: 15, "schema_version": leaf_label},
            "schema_version": branch_label,
        }
        assert result.source_model.model_dump()["branch"] == branch_default
        for mode in ("validation", "serialization"):
            schema = wire.model_json_schema(mode=mode)
            assert schema["properties"]["branch"]["default"] == branch_default


def test_decorator_defaults_project_grandchildren_in_a_collection() -> None:
    @versioned_schema(name="leaf", versions=["1", "2"], current="2")
    @schema_version("1", patches=[field_renamed("value", "old")])
    class Leaf(BaseModel):
        value: int

    @versioned_schema(name="branch", versions=["1", "2"], current="2")
    class Branch(BaseModel):
        leaves: list[Leaf]
        fallback: Leaf = Leaf(value=4)

    @versioned_schema(name="root", versions=["1", "2"], current="2")
    class Root(BaseModel):
        branch: Branch = Branch(leaves=[Leaf(value=2), Leaf(value=1)])

    assert validate_versioned(Root, {}, version="1").current_model == Root()
    assert dump_versioned(Root, version="1") == {
        "branch": {"leaves": [{"old": 2}, {"old": 1}], "fallback": {"old": 4}},
        "schema_version": "1",
    }


@pytest.mark.parametrize("wrong_type", [True, False], ids=["wrong_type", "missing_factory_value"])
def test_unsafe_grandchild_default_fails_before_construction(wrong_type: bool) -> None:
    calls: list[str] = []

    def make_value() -> int:
        calls.append("factory")
        return 42

    class Leaf(BaseModel):
        value: int = 1

    class Branch(BaseModel):
        leaf: Leaf

    class Root(BaseModel):
        branch: Branch = (
            Branch.model_construct(leaf="private input") if wrong_type else Branch(leaf=Leaf())
        )

    versions = (SchemaVersion("1"), SchemaVersion("2"))
    leaf = SchemaFamily(
        model=Leaf,
        name="leaf",
        versions=(
            SchemaVersion("1", patches=(field_default("value", default_factory=make_value),)),
            SchemaVersion("2"),
        ),
    )
    branch = SchemaFamily(
        model=Branch,
        name="branch",
        versions=versions,
        nested=(NestedFamily("leaf", leaf, matching_labels()),),
    )
    root = SchemaFamily(
        model=Root,
        name="root",
        versions=versions,
        nested=(NestedFamily("branch", branch, matching_labels()),),
    )
    reason = "default changed type" if wrong_type else "would execute default factories"
    with pytest.raises(UnsupportedWireModelError, match=reason) as error:
        root.compile()
    assert "private input" not in str(error.value)
    assert calls == []


def test_projecting_a_grandchild_set_default_cannot_merge_distinct_members() -> None:
    class Leaf(BaseModel, frozen=True):
        name: str
        number: int = 0

    class Branch(BaseModel):
        leaves: set[Leaf]

    class Root(BaseModel):
        branch: Branch = Branch(leaves={Leaf(name="a", number=1), Leaf(name="a", number=2)})

    versions = (SchemaVersion("1"), SchemaVersion("2"))
    leaf = SchemaFamily(
        model=Leaf,
        name="leaf",
        versions=(SchemaVersion("1", patches=(field_removed("number"),)), SchemaVersion("2")),
    )
    branch = SchemaFamily(
        model=Branch,
        name="branch",
        versions=versions,
        nested=(NestedFamily("leaves", leaf, matching_labels()),),
    )
    root = SchemaFamily(
        model=Root,
        name="root",
        versions=versions,
        nested=(NestedFamily("branch", branch, matching_labels()),),
    )
    with pytest.raises(UnsupportedWireModelError, match="cannot preserve set cardinality"):
        root.compile()
