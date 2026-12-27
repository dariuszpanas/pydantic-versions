"""Family-owned documents must preserve the explicit body's validated names."""

from typing import Any, cast

import pytest
from pydantic import BaseModel, ConfigDict, Field

from pydantic_versions import SchemaFamily, SchemaVersion, VersionMetadata


def test_explicit_document_consumes_swapped_aliases_only_once() -> None:
    class Current(BaseModel):
        a: int
        b: int

    class Historical(BaseModel):
        a: int = Field(0, alias="b")
        b: int = Field(0, alias="a")

    family = SchemaFamily(
        name="swapped_document_aliases",
        model=Current,
        versions=(SchemaVersion("1", wire_model=Historical), SchemaVersion("2")),
    )
    raw = {"schema_version": "1", "a": 1, "b": 2}
    result = family.validate(raw)
    document = result.source_model
    assert dict(document) == {"a": 2, "b": 1, "schema_version": "1"}
    assert result.current_model == Current(a=2, b=1)
    assert document.model_dump(by_alias=True) == raw
    assert family.dump(version="1", data=result.current_model) == raw
    constructed = family.model_for("1").model_construct(a=1, b=2, schema_version="1")
    assert dict(constructed) == dict(document)


def test_document_alias_chain_preserves_defaults_and_metadata_during_updates() -> None:
    calls: list[str] = []

    def make_default() -> int:
        calls.append("default")
        return 7

    class Current(BaseModel):
        a: int
        b: int

    class Historical(BaseModel):
        model_config = ConfigDict(extra="allow")

        a: int = Field(alias="b")
        b: int = Field(alias="other", default_factory=make_default)

    family = SchemaFamily(
        name="chained_document_aliases",
        model=Current,
        versions=(SchemaVersion("1", wire_model=Historical), SchemaVersion("2")),
        version_metadata=VersionMetadata(("contract", "version"), owner="family"),
    )
    document = cast(Any, family.model_for("1").model_validate({"b": 3, "trace": "ok"}))
    contract = document.contract
    assert contract.version == "1"
    assert document.model_fields_set == {"a", "trace"}
    assert document.model_extra == {"trace": "ok"}
    assert dict(document) == {"a": 3, "b": 7, "trace": "ok", "contract": contract}
    document.a = 5
    copied = document.model_copy(update={"b": 9})
    assert copied.contract is document.contract is contract
    assert family.validate(document, version="1").current_model == Current(a=5, b=7)
    assert family.validate(copied, version="1").current_model == Current(a=5, b=9)
    with pytest.raises(ValueError, match="expected '1'"):
        copied.model_copy(update={"contract": {"version": "2"}})
    del copied.b
    assert dict(copied) == {"a": 5, "trace": "ok", "contract": contract}
    assert calls == ["default"]
