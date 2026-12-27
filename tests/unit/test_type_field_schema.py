"""Fields and discriminator values named 'type' are ordinary application data."""

from __future__ import annotations

from enum import Enum
from typing import Annotated, Literal

import pytest
from pydantic import BaseModel, ConfigDict, Field, Tag, ValidationError, field_validator

from pydantic_versions import SchemaFamily, SchemaVersion, field_renamed


def test_type_field_round_trips_current_and_historical_documents() -> None:
    class Event(BaseModel):
        type: str

    family = SchemaFamily(
        model=Event,
        name="event",
        versions=(
            SchemaVersion("1", patches=(field_renamed("type", "kind"),)),
            SchemaVersion("2"),
        ),
    )
    current = Event(type="created")
    for version, key in (("1", "kind"), ("2", "type")):
        document = {"schema_version": version, key: "created"}
        assert family.validate(document).current_model == current
        assert family.dump(data=current, version=version) == document
        assert family.dump(data={"type": "created"}, version=version) == document
        assert key in family.model_for(version).model_json_schema()["properties"]


def test_type_can_name_both_a_discriminator_and_a_union_choice() -> None:
    class TypeEvent(BaseModel):
        type: Literal["type"]
        name: str

    class ValueEvent(BaseModel):
        type: Literal["value"]
        value: int

    class Envelope(BaseModel):
        event: TypeEvent | ValueEvent = Field(discriminator="type")

    family = SchemaFamily(model=Envelope, name="envelope", versions=(SchemaVersion("1"),))
    document = {"event": {"type": "type", "name": "status"}, "schema_version": "1"}
    result = family.validate(document)
    assert isinstance(result.current_model.event, TypeEvent)
    assert family.dump(data=result.current_model, version="1") == document
    with pytest.raises(ValidationError) as error:
        family.validate({"event": {"type": "value"}}, version="1")
    assert error.value.errors()[0]["loc"] == ("event", "value", "value")


def test_explicit_historical_type_field_preserves_union_error_labels() -> None:
    class Historical(BaseModel):
        type: Annotated[int, Tag("code")] | Annotated[str, Tag("name")]

    class Current(BaseModel):
        type: str | int | None

    family = SchemaFamily(
        model=Current,
        name="event",
        versions=(SchemaVersion("1", wire_model=Historical), SchemaVersion("2")),
    )
    assert family.dump(data=Current(type=1), version="1") == {"schema_version": "1", "type": 1}
    with pytest.raises(ValidationError) as error:
        family.dump(data=Current(type=None), version="1")
    assert [item["loc"] for item in error.value.errors()] == [("type", "code"), ("type", "name")]


def test_nested_type_field_preserves_enum_conversion_and_validator_errors() -> None:
    class Kind(Enum):
        active = "active"
        disabled = "disabled"

    class Item(BaseModel):
        model_config = ConfigDict(frozen=True, strict=True, use_enum_values=True)
        type: Kind

        @field_validator("type")
        @classmethod
        def require_active(cls, value: str) -> str:
            if value == "disabled":
                raise ValueError("disabled item")
            return value

    class Batch(BaseModel):
        items: set[Item]

    family = SchemaFamily(model=Batch, name="batch", versions=(SchemaVersion("1"),))
    source = {"items": [{"type": Kind.active}]}
    result = family.validate(source, version="1")
    assert result.current_model == Batch.model_validate(source)
    assert family.dump(data=result.current_model, version="1") == {
        "items": [{"type": "active"}],
        "schema_version": "1",
    }
    with pytest.raises(ValidationError, match="disabled item") as error:
        family.validate({"items": [{"type": Kind.disabled}]}, version="1")
    assert error.value.errors()[0]["loc"] == ("items", 0, "type")
