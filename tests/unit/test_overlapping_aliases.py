"""Canonical field names already own their values after source validation."""

from dataclasses import dataclass
from typing import Annotated, Any, TypedDict, cast

import pytest
from pydantic import (
    AliasChoices,
    AliasPath,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    ValidationError,
    ValidationInfo,
)

from pydantic_versions import (
    NestedFamily,
    SchemaFamily,
    SchemaVersion,
    UnsupportedWireModelError,
    VersionTransition,
    field_removed,
    field_renamed,
    matching_labels,
)


def test_same_root_alias_path_preserves_validated_value() -> None:
    class Account(BaseModel):
        model_config = ConfigDict(extra="forbid")

        account: int = Field(0, validation_alias=AliasPath("account", "id"))
        detail: dict[str, int] = Field(validation_alias=AliasPath("detail", "record"))

    family = SchemaFamily(model=Account, name="account", versions=(SchemaVersion("1"),))
    raw = {"account": {"id": 47}, "detail": {"record": {"record": 11}}}
    result = family.validate(raw, version="1")
    assert (
        result.source_model.model_dump(exclude={"schema_version"})
        == Account.model_validate(raw).model_dump()
    )
    assert result.current_model.model_dump() == {"account": 47, "detail": {"record": 11}}
    assert (
        family.dump(version="1", data=raw, include_version=False)
        == result.current_model.model_dump()
    )
    assert raw == {"account": {"id": 47}, "detail": {"record": {"record": 11}}}


def test_fallback_choice_does_not_erase_another_fields_input() -> None:
    class Account(BaseModel):
        identifier: int = Field(0, validation_alias="id")
        legacy: int = Field(0, validation_alias=AliasChoices("old", "id"))

    family = SchemaFamily(model=Account, name="account", versions=(SchemaVersion("1"),))
    raw = {"id": 42, "old": 20}
    assert family.validate(raw, version="1").current_model.model_dump() == {
        "identifier": 42,
        "legacy": 20,
    }


def test_alias_path_does_not_write_into_another_fields_alias() -> None:
    class Account(BaseModel):
        details: dict[str, int] = Field(validation_alias=AliasChoices("box", "a"))
        identifier: int = Field(validation_alias=AliasChoices(AliasPath("box", "id"), "b"))

    family = SchemaFamily(model=Account, name="account", versions=(SchemaVersion("1"),))
    raw = {"a": {"id": 222}, "b": 111}
    result = family.validate(raw, version="1")
    assert result.current_model.model_dump() == {"details": {"id": 222}, "identifier": 111}
    assert raw == {"a": {"id": 222}, "b": 111}


@pytest.mark.parametrize("envelope", ["occupied", {"value": -1}])
def test_upgrade_canonical_value_survives_alias_cleanup(envelope: object) -> None:
    class Account(BaseModel):
        value: int = Field(0, validation_alias=AliasPath("envelope", "value"))

    family = SchemaFamily(
        model=Account,
        name="account",
        versions=(SchemaVersion("1"), SchemaVersion("2")),
        transitions=(
            VersionTransition("1", "2", upgrade=lambda data: {**data, "envelope": envelope}),
        ),
    )
    result = family.validate({"envelope": {"value": 42}}, version="1")
    assert result.current_model.value == 42
    assert envelope == "occupied" or envelope == {"value": -1}


class _Price(BaseModel):
    model_config = ConfigDict(extra="forbid")

    price: int = Field(alias="cost")
    cost: int = Field(alias="price")


class _ReversedPrice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cost: int = Field(alias="price")
    price: int = Field(alias="cost")


class _PriceDict(TypedDict):
    price: Annotated[int, Field(alias="cost")]
    cost: Annotated[int, Field(alias="price")]


@dataclass
class _PriceRecord:
    price: Annotated[int, Field(alias="cost")]
    cost: Annotated[int, Field(alias="price")]


def test_nested_records_are_validated_from_canonical_names() -> None:
    class Parent(BaseModel):
        record: _PriceRecord
        mapping: _PriceDict

    family = SchemaFamily(model=Parent, name="price", versions=(SchemaVersion("1"),))
    raw = {"record": {"price": 10, "cost": 20}, "mapping": {"price": 30, "cost": 40}}
    current = family.validate(raw, version="1").current_model
    assert current.record == _PriceRecord(20, 10)
    assert current.mapping == {"price": 40, "cost": 30}
    assert family.dump(data=current, version="1", include_version=False) == raw
    assert Parent.model_validate(raw) == current


def test_revalidated_parent_accepts_a_native_nested_instance() -> None:
    class Parent(BaseModel):
        model_config = ConfigDict(revalidate_instances="always")

        item: _Price

    family = SchemaFamily(model=Parent, name="price", versions=(SchemaVersion("1"),))
    raw = {"item": {"price": 10, "cost": 20}}
    current = Parent.model_validate(raw)
    assert family.validate(raw, version="1").current_model == current
    assert family.dump(data=current, version="1", include_version=False) == raw
    assert family.validate(raw, version="1").current_model == current


def test_nested_defaults_do_not_resolve_aliases_again_or_run_factories() -> None:
    calls: list[int] = []

    def make_default() -> int:
        calls.append(1)
        return 0

    class Price(BaseModel):
        price: int = Field(alias="cost")
        cost: int = Field(alias="price", default_factory=make_default)

    class Cart(BaseModel):
        item: Price = Price.model_validate({"price": 10, "cost": 20})

    versions = (SchemaVersion("1"), SchemaVersion("2"))
    child = SchemaFamily(
        model=Price,
        name="price",
        versions=(SchemaVersion("1", wire_model=_Price), SchemaVersion("2")),
    )
    family = SchemaFamily(
        model=Cart,
        name="cart",
        versions=versions,
        nested=(NestedFamily("item", child, matching_labels()),),
    )
    for label in ("1", "2"):
        result = family.validate({}, version=label)
        assert result.current_model == Cart()
        assert result.current_model.item.model_dump() == {"price": 20, "cost": 10}
        assert family.dump(data=result.current_model, version=label, include_version=False) == {
            "item": {"price": 10, "cost": 20}
        }
    assert not calls


def test_newly_validated_defaults_still_use_raw_aliases() -> None:
    calls: list[int] = []

    def make_default() -> dict[str, int]:
        calls.append(1)
        return {"price": 3, "cost": 4}

    class Cart(BaseModel):
        model_config = ConfigDict(validate_default=True)

        supplied: _Price
        first: _Price = Field(default={"price": 1, "cost": 2}, validate_default=True)
        second: _Price = Field(default_factory=cast(Any, make_default))
        third: _Price = _Price.model_validate({"price": 5, "cost": 6})

    family = SchemaFamily(
        model=Cart,
        name="cart",
        versions=(
            SchemaVersion(
                "1", patches=tuple(field_removed(n) for n in ("first", "second", "third"))
            ),
            SchemaVersion("2"),
        ),
    )
    raw = {"supplied": {"price": 7, "cost": 8}}
    result = family.validate(raw, version="1").current_model
    assert calls == [1]
    assert result == Cart.model_validate(raw)
    assert result.model_fields_set == {"supplied"}
    assert result.first.price == 2
    assert result.second.price == 4
    assert result.third.price == 6
    assert result.supplied.price == 8
    assert family.validate(raw, version="2").current_model == result


def test_raw_default_errors_keep_the_native_field_location() -> None:
    class Cart(BaseModel):
        item: _Price = Field(default={"price": 9, "cost": "invalid"}, validate_default=True)

    family = SchemaFamily(
        model=Cart,
        name="cart",
        versions=(SchemaVersion("1", patches=(field_removed("item"),)), SchemaVersion("2")),
    )
    with pytest.raises(ValidationError) as expected:
        Cart.model_validate({})
    with pytest.raises(ValidationError) as actual:
        family.validate({}, version="1")
    assert expected.value.errors()[0]["loc"] == ("item", "cost")
    assert actual.value.errors() == expected.value.errors()


@pytest.mark.parametrize("as_list", [False, True])
def test_raw_default_keeps_native_union_scoring(as_list: bool) -> None:
    class PriceOnly(BaseModel):
        price: int

    class Cart(BaseModel):
        item: PriceOnly | _Price = Field(default={"price": 1, "cost": 2}, validate_default=True)

    class Basket(BaseModel):
        item: list[PriceOnly | _Price] = Field(
            default=[{"price": 1, "cost": 2}], validate_default=True
        )

    model = Basket if as_list else Cart
    family = SchemaFamily(
        model=model,
        name="price_union",
        versions=(SchemaVersion("1", patches=(field_removed("item"),)), SchemaVersion("2")),
    )
    expected = model.model_validate({})
    item = expected.item[0] if isinstance(expected, Basket) else expected.item
    assert isinstance(item, _Price)
    assert item.model_dump() == {"price": 2, "cost": 1}
    for label in ("1", "2"):
        assert family.validate({}, version=label).current_model == expected


def test_raw_default_union_respects_parent_strictness() -> None:
    class Cart(BaseModel):
        model_config = ConfigDict(strict=True)
        item: int | _Price = Field(default="123", validate_default=True)

    family = SchemaFamily(
        model=Cart,
        name="cart_strict",
        versions=(SchemaVersion("1", patches=(field_removed("item"),)), SchemaVersion("2")),
    )
    with pytest.raises(ValidationError) as expected:
        Cart.model_validate({})
    with pytest.raises(ValidationError) as actual:
        family.validate({}, version="1")
    assert actual.value.errors() == expected.value.errors()


def test_raw_default_union_retains_sibling_data() -> None:
    def add_seed(value: int, info: ValidationInfo) -> int:
        return value + info.data["seed"]

    class Cart(BaseModel):
        seed: int = 10
        item: Annotated[int, BeforeValidator(add_seed)] | _Price = Field(
            default=1, validate_default=True
        )

    family = SchemaFamily(
        model=Cart,
        name="cart_sibling",
        versions=(SchemaVersion("1", patches=(field_removed("item"),)), SchemaVersion("2")),
    )
    assert family.validate({}, version="1").current_model == Cart.model_validate({})
    assert family.validate({"seed": 3}, version="1").current_model.item == 4


def test_partial_raw_default_does_not_populate_a_sibling_by_name() -> None:
    class Child(BaseModel):
        first: int = Field(0, alias="second")
        second: int = Field(0, alias="other")

    class Parent(BaseModel):
        child: Child = Field(default={"second": 1}, validate_default=True)

    family = SchemaFamily(
        model=Parent,
        name="parent",
        versions=(SchemaVersion("1", patches=(field_removed("child"),)), SchemaVersion("2")),
    )
    result = family.validate({}, version="1").current_model
    assert result == Parent.model_validate({})
    assert result.child.model_dump() == {"first": 1, "second": 0}


def test_default_alias_policy_is_independent_of_an_unrelated_supplied_alias() -> None:
    class Discount(BaseModel):
        percent: int = Field(alias="discount")

    class Parent(BaseModel):
        offer: Discount
        price: _Price = Field(default={"price": 1, "cost": 2}, validate_default=True)

    family = SchemaFamily(
        model=Parent,
        name="offers",
        versions=(SchemaVersion("1", patches=(field_removed("price"),)), SchemaVersion("2")),
    )
    raw = {"offer": {"discount": 12}}
    result = family.validate(raw, version="1").current_model
    assert result == Parent.model_validate(raw)
    assert family.dump(data=result, version="1", include_version=False) == raw
    with pytest.raises(ValidationError):
        family.validate({"offer": {"percent": 12}}, version="1")


def test_ambiguous_nested_default_does_not_bypass_post_init() -> None:
    class Historical(_Price):
        def model_post_init(self, context: object) -> None:
            raise AssertionError("must not execute hooks at compile time")

    class Cart(BaseModel):
        item: _Price = _Price.model_validate({"price": 10, "cost": 20})

    child = SchemaFamily(
        model=_Price,
        name="price",
        versions=(SchemaVersion("1", wire_model=Historical), SchemaVersion("2")),
        version_metadata=None,
    )
    family = SchemaFamily(
        model=Cart,
        name="cart",
        versions=(SchemaVersion("1"), SchemaVersion("2")),
        nested=(NestedFamily("item", child, matching_labels()),),
    )
    with pytest.raises(UnsupportedWireModelError, match="overlapping aliases"):
        family.compile()


@pytest.mark.parametrize("model", [_Price, _ReversedPrice])
@pytest.mark.parametrize("label", ["1", "2"])
def test_swapped_aliases_are_independent_of_field_order(model: type[BaseModel], label: str) -> None:
    family = SchemaFamily(
        model=model,
        name="price",
        versions=(SchemaVersion("1"), SchemaVersion("2")),
    )
    raw = {"price": 10, "cost": 20}
    current = model.model_validate(raw)
    result = family.validate(raw, version=label)
    assert result.current_model == current
    assert current.model_dump() == {"price": 20, "cost": 10}
    for value in (raw, current, family.model_for("2").model_validate(raw)):
        assert family.dump(data=value, version=label, include_version=False) == raw
        assert (
            family.dump(data=value, version=label, include_version=False, by_alias=False)
            == current.model_dump()
        )
    assert raw == {"price": 10, "cost": 20}


def test_nested_alias_chain_keeps_sibling_and_respects_input_policy() -> None:
    class Item(BaseModel):
        model_config = ConfigDict(extra="forbid", validate_by_name=False)

        first: int = Field(0, validation_alias=AliasChoices("second", "fallback"))
        second: int = Field(0, alias="other")

    class Parent(BaseModel):
        item: Item

    versions = (SchemaVersion("1"),)
    child = SchemaFamily(model=Item, name="item", versions=versions)
    family = SchemaFamily(
        model=Parent,
        name="parent",
        versions=versions,
        nested=(NestedFamily("item", child, matching_labels()),),
    )
    for key in ("second", "fallback"):
        raw = {"item": {key: 1, "other": 2}}
        assert family.validate(raw, version="1").current_model.item.model_dump() == {
            "first": 1,
            "second": 2,
        }
        assert family.dump(version="1", data=raw, include_version=False) == {
            "item": {"first": 1, "other": 2}
        }
    with pytest.raises(ValidationError):
        family.validate({"item": {"first": 1, "other": 2}}, version="1")


def test_historical_projection_owns_names_before_alias_cleanup() -> None:
    class Item(BaseModel):
        first: int = Field(0, alias="second")
        second: int = Field(0, alias="other")

    family = SchemaFamily(
        model=Item,
        name="item",
        versions=(
            SchemaVersion("1", patches=(field_removed("first"),)),
            SchemaVersion("2", patches=(field_renamed("second", "legacy"),)),
            SchemaVersion("3"),
        ),
    )
    assert family.validate({"other": 2}, version="1").current_model.model_dump() == {
        "first": 0,
        "second": 2,
    }
    current = Item.model_validate({"second": 1, "other": 2})
    assert family.dump(data=current, version="2", include_version=False) == {
        "second": 1,
        "legacy": 2,
    }
    assert family.dump(data=current, version="3", include_version=False) == {
        "second": 1,
        "other": 2,
    }
