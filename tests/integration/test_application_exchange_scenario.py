from __future__ import annotations

import inspect
import json
from pathlib import Path
from typing import Annotated, Any

import pytest
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, ValidationError

from pydantic_versions import (
    ConversionPlan,
    IrreversibleTransitionError,
    NestedFamily,
    SchemaCompilationError,
    SchemaFamily,
    SchemaVersion,
    VersionTransition,
    field_default,
    field_removed,
    field_renamed,
    matching_labels,
)

SCHEMA_ID = "com.example.pipeline-config"
VERIFIED_LABELS = frozenset({"1", "2"})


class ProducerConfig(BaseModel):
    endpoint: str
    timeout: int = 30
    retry_limit: int = 3
    telemetry: bool = True


PRODUCER_SCHEMA = SchemaFamily(
    model=ProducerConfig,
    name=SCHEMA_ID,
    versions=(
        SchemaVersion(
            "1",
            patches=(
                field_default("timeout", 5),
                field_renamed("retry_limit", "attempts"),
                field_removed("telemetry"),
            ),
        ),
        SchemaVersion(
            "2",
            patches=(
                field_default("timeout", 10),
                field_renamed("retry_limit", "retries"),
            ),
        ),
        SchemaVersion("3"),
    ),
)


class ConsumerConfig(BaseModel):
    endpoint: str
    timeout: int = 10
    retries: int = 3
    telemetry: bool = True


CONSUMER_SCHEMA = SchemaFamily(
    model=ConsumerConfig,
    name=SCHEMA_ID,
    versions=(
        SchemaVersion(
            "1",
            patches=(
                field_default("timeout", 5),
                field_renamed("retries", "attempts"),
                field_removed("telemetry"),
            ),
        ),
        SchemaVersion("2"),
    ),
)


Label = Annotated[str, Field(min_length=1)]


class ConsumerCapabilities(BaseModel, strict=True, frozen=True):
    schema_id: Label = Field(alias="schema")
    accepts: tuple[Label, ...]


class NoCompatibleSchemaVersionError(RuntimeError):
    pass


def select_render_plan(
    producer: SchemaFamily[Any],
    consumer: ConsumerCapabilities,
    *,
    verified: frozenset[str],
    allow_lossy: bool = False,
) -> ConversionPlan:
    if not isinstance(allow_lossy, bool):
        raise TypeError("allow_lossy must be a boolean")
    if consumer.schema_id != producer.name:
        raise NoCompatibleSchemaVersionError("Different schema identity")

    candidates = verified.intersection(consumer.accepts)
    for declaration in reversed(producer.versions):
        if declaration.label not in candidates:
            continue
        try:
            plan = producer.plan_render(declaration.label)
        except IrreversibleTransitionError:
            continue
        if plan.semantics == "exact" or (allow_lossy and plan.semantics == "lossy"):
            return plan
    raise NoCompatibleSchemaVersionError("No eligible common version")


def _consumer_capabilities(
    accepts: tuple[str, ...] = ("1", "2"), *, schema: str = SCHEMA_ID
) -> ConsumerCapabilities:
    return ConsumerCapabilities.model_validate_json(
        json.dumps({"schema": schema, "accepts": accepts})
    )


def test_exchange_guide_uses_the_selector_exercised_by_these_scenarios() -> None:
    guide = Path(__file__).resolve().parents[2] / "docs/guide/application-exchange.md"
    text = guide.read_text(encoding="utf-8")
    for definition in (ConsumerCapabilities, select_render_plan):
        assert inspect.getsource(definition) in text


def test_independent_applications_exchange_the_newest_exact_common_version(tmp_path) -> None:
    historical_input = {
        "schema_version": "1",
        "endpoint": "https://worker.example",
        "attempts": 4,
    }
    normalized = PRODUCER_SCHEMA.validate(historical_input).current_model
    plan = select_render_plan(PRODUCER_SCHEMA, _consumer_capabilities(), verified=VERIFIED_LABELS)

    assert plan.target_version == "2"
    assert plan.semantics == "exact"
    assert normalized.timeout == 5
    assert normalized.retry_limit == 4
    assert normalized.telemetry is True

    outgoing = PRODUCER_SCHEMA.dump(version=plan.target_version, data=normalized)
    exchange_path = tmp_path / "pipeline-config.json"
    exchange_path.write_text(json.dumps(outgoing), encoding="utf-8")

    serialized = json.loads(exchange_path.read_text(encoding="utf-8"))
    received = CONSUMER_SCHEMA.validate(serialized)

    assert serialized == {
        "endpoint": "https://worker.example",
        "timeout": 5,
        "retries": 4,
        "telemetry": True,
        "schema_version": "2",
    }
    assert type(received.current_model) is ConsumerConfig
    assert received.current_model == ConsumerConfig(
        endpoint="https://worker.example",
        timeout=5,
        retries=4,
        telemetry=True,
    )


@pytest.mark.parametrize("accepts", ["12", None, [1], ["1", ""], ["2", False]])
def test_exchange_rejects_malformed_advertisements(accepts: object) -> None:
    with pytest.raises(ValidationError):
        ConsumerCapabilities.model_validate_json(
            json.dumps({"schema": SCHEMA_ID, "accepts": accepts})
        )


@pytest.mark.parametrize(
    "peer",
    [
        _consumer_capabilities(()),
        _consumer_capabilities(("unknown",)),
        _consumer_capabilities(("3",)),  # Declared, but unverified for this consumer.
        _consumer_capabilities(schema="com.example.other"),
    ],
)
def test_exchange_requires_a_verified_common_contract(peer: ConsumerCapabilities) -> None:
    with pytest.raises(NoCompatibleSchemaVersionError):
        select_render_plan(PRODUCER_SCHEMA, peer, verified=VERIFIED_LABELS, allow_lossy=True)


def test_exchange_requires_explicit_local_consent_for_lossy_output() -> None:
    version_one_only = _consumer_capabilities(("1",))

    with pytest.raises(NoCompatibleSchemaVersionError):
        select_render_plan(PRODUCER_SCHEMA, version_one_only, verified=VERIFIED_LABELS)

    invalid_policy: Any = "false"
    with pytest.raises(TypeError):
        select_render_plan(
            PRODUCER_SCHEMA, version_one_only, verified=VERIFIED_LABELS, allow_lossy=invalid_policy
        )

    plan = select_render_plan(
        PRODUCER_SCHEMA, version_one_only, verified=VERIFIED_LABELS, allow_lossy=True
    )
    assert (plan.target_version, plan.semantics) == ("1", "lossy")
    original = ProducerConfig(endpoint="worker", telemetry=False)
    document = PRODUCER_SCHEMA.dump(version=plan.target_version, data=original)
    assert "telemetry" not in document
    assert CONSUMER_SCHEMA.validate(document).current_model.telemetry is True


@pytest.mark.parametrize("accepts", [("v10", "v9"), ("v9", "other", "v10", "v9")])
@pytest.mark.parametrize("lossy", [False, True])
def test_exchange_uses_newest_permitted_declaration(accepts: tuple[str, ...], lossy: bool) -> None:
    producer = SchemaFamily(
        model=ProducerConfig,
        name=SCHEMA_ID,
        versions=(
            SchemaVersion("v9"),
            SchemaVersion("v10", patches=(field_removed("telemetry"),) if lossy else ()),
            SchemaVersion("current"),
        ),
        missing_version="v9",
    )
    verified = frozenset({"v9", "v10"})
    peer = _consumer_capabilities(accepts)
    exact = select_render_plan(producer, peer, verified=verified)
    assert exact.target_version == ("v9" if lossy else "v10")
    assert exact.semantics == "exact"

    permitted = select_render_plan(producer, peer, verified=verified, allow_lossy=True)
    assert permitted.target_version == "v10"
    assert permitted.semantics == ("lossy" if lossy else "exact")

    with pytest.raises(NoCompatibleSchemaVersionError):
        select_render_plan(producer, _consumer_capabilities(("V9", "other")), verified=verified)


def test_exchange_selector_accounts_for_nested_loss() -> None:
    class ProducerCredentials(BaseModel):
        token: str
        current_scope: str = "write"

    credentials = SchemaFamily(
        model=ProducerCredentials,
        name="com.example.nested-exchange.credentials",
        versions=(
            SchemaVersion("1", patches=(field_removed("current_scope"),)),
            SchemaVersion("2"),
        ),
    )

    class NestedProducerConfig(BaseModel):
        credentials: ProducerCredentials

    producer = SchemaFamily(
        model=NestedProducerConfig,
        name="com.example.nested-exchange",
        versions=(SchemaVersion("1"), SchemaVersion("2")),
        nested=(NestedFamily("credentials", credentials, matching_labels()),),
    )
    version_one_only = _consumer_capabilities(("1",), schema=producer.name)

    plan = producer.plan_render("1")
    nested_step = next(step for step in plan.steps if step.kind == "nested")
    assert nested_step.schema_path == "$.credentials"
    assert nested_step.semantics == "lossy"
    assert plan.semantics == "lossy"

    with pytest.raises(NoCompatibleSchemaVersionError):
        select_render_plan(producer, version_one_only, verified=VERIFIED_LABELS)
    assert (
        select_render_plan(producer, version_one_only, verified=VERIFIED_LABELS, allow_lossy=True)
        == plan
    )


@pytest.mark.parametrize("allow_lossy", [False, True])
def test_exchange_rejects_unavailable_optional_child_without_running_callbacks(
    allow_lossy: bool,
) -> None:
    class Feature(BaseModel):
        enabled: bool

    class Config(BaseModel):
        feature: Feature | None = None

    def upgrade(data: dict[str, Any]) -> dict[str, Any]:
        raise AssertionError("Selection must not run migrations")

    versions = (SchemaVersion("1"), SchemaVersion("2"))
    child = SchemaFamily(
        model=Feature,
        name="feature",
        versions=versions,
        transitions=(VersionTransition("1", "2", upgrade=upgrade),),
    )
    producer = SchemaFamily(
        model=Config,
        name=SCHEMA_ID,
        versions=versions,
        nested=(NestedFamily("feature", child, matching_labels()),),
    )
    with pytest.raises(NoCompatibleSchemaVersionError):
        select_render_plan(
            producer,
            _consumer_capabilities(("1",)),
            verified=VERIFIED_LABELS,
            allow_lossy=allow_lossy,
        )
    with pytest.raises(IrreversibleTransitionError):
        producer.dump(version="1", data=Config())


def test_exchange_detects_final_child_loss_after_a_change_of_direction() -> None:
    class Feature(BaseModel):
        enabled: bool = False

    class Config(BaseModel):
        feature: Feature

    child = SchemaFamily(
        model=Feature,
        name="feature",
        versions=(
            SchemaVersion("old"),
            SchemaVersion("middle", patches=(field_removed("enabled"),)),
            SchemaVersion("now"),
        ),
    )
    producer = SchemaFamily(
        model=Config,
        name=SCHEMA_ID,
        versions=(SchemaVersion("legacy"), SchemaVersion("stable"), SchemaVersion("current")),
        nested=(
            NestedFamily("feature", child, {"legacy": "middle", "stable": "old", "current": "now"}),
        ),
    )
    peer = _consumer_capabilities(("legacy",))
    verified = frozenset({"legacy"})
    with pytest.raises(NoCompatibleSchemaVersionError):
        select_render_plan(producer, peer, verified=verified)

    plan = select_render_plan(producer, peer, verified=verified, allow_lossy=True)
    assert (plan.target_version, plan.semantics) == ("legacy", "lossy")
    original = Config(feature=Feature(enabled=True))
    document = producer.dump(version=plan.target_version, data=original)
    assert document == {"schema_version": "legacy", "feature": {}}
    assert producer.validate(document).current_model.feature.enabled is False


def test_exchange_propagates_compilation_errors() -> None:
    broken = SchemaFamily(
        model=ProducerConfig,
        name=SCHEMA_ID,
        versions=(SchemaVersion("1"), SchemaVersion("2")),
        nested=(NestedFamily("absent", CONSUMER_SCHEMA, matching_labels()),),
    )
    with pytest.raises(SchemaCompilationError):
        select_render_plan(broken, _consumer_capabilities(), verified=VERIFIED_LABELS)


def test_consumer_omits_labels_with_an_unavailable_nested_validation_step() -> None:
    class Feature(BaseModel):
        enabled: bool

    class Config(BaseModel):
        feature: Feature

    child = SchemaFamily(
        model=Feature,
        name="feature",
        versions=(SchemaVersion("old"), SchemaVersion("new")),
        transitions=(VersionTransition("old", "new", upgrade=lambda data: data),),
    )
    consumer = SchemaFamily(
        model=Config,
        name=SCHEMA_ID,
        versions=(SchemaVersion("1"), SchemaVersion("2"), SchemaVersion("3")),
        nested=(NestedFamily("feature", child, {"1": "new", "2": "old", "3": "new"}),),
    )
    assert consumer.plan_validation("1").semantics == "not_applicable"
    accepted = tuple(
        label
        for label in ("1", "2", "3")
        if all(step.semantics != "unavailable" for step in consumer.plan_validation(label).steps)
    )
    assert accepted == ("2", "3")
    with pytest.raises(IrreversibleTransitionError):
        consumer.validate({"feature": {"enabled": True}}, version="1")


def test_exchange_supports_transport_owned_version_metadata() -> None:
    normalized = ProducerConfig(
        endpoint="https://worker.example",
        timeout=12,
        retry_limit=6,
    )
    payload = PRODUCER_SCHEMA.dump(
        version="2",
        data=normalized,
        include_version=False,
    )

    assert "schema_version" not in payload
    received = CONSUMER_SCHEMA.validate(payload, version="2")
    assert received.current_model.retries == 6
    assert received.current_model.timeout == 12


def test_exchange_uses_serialization_aliases_and_requires_a_matching_consumer_location() -> None:
    class AliasedProducer(BaseModel):
        model_config = ConfigDict(validate_by_alias=True, validate_by_name=False)

        worker_name: str = Field(
            validation_alias="producerInput",
            serialization_alias="worker",
        )

    producer = SchemaFamily(
        model=AliasedProducer,
        name="com.example.aliased-exchange",
        versions=(SchemaVersion("1"),),
        version_metadata=None,
    )

    class StrictConsumer(BaseModel):
        model_config = ConfigDict(validate_by_alias=True, validate_by_name=False)

        name: str = Field(validation_alias="worker")

    strict_consumer = SchemaFamily(
        model=StrictConsumer,
        name=producer.name,
        versions=(SchemaVersion("1"),),
        version_metadata=None,
    )
    current = AliasedProducer.model_validate({"producerInput": "alpha"})

    outgoing = producer.dump(version="1", data=current)
    transported = json.loads(json.dumps(outgoing))

    assert transported == {"worker": "alpha"}
    assert strict_consumer.validate(transported, version="1").current_model.name == "alpha"

    name_output = producer.dump(version="1", data=current, by_alias=False)
    assert name_output == {"worker_name": "alpha"}
    with pytest.raises(ValidationError):
        strict_consumer.validate(name_output, version="1")

    class CompatibleConsumer(BaseModel):
        model_config = ConfigDict(validate_by_alias=True, validate_by_name=False)

        name: str = Field(validation_alias=AliasChoices("worker", "worker_name"))

    compatible_consumer = SchemaFamily(
        model=CompatibleConsumer,
        name=producer.name,
        versions=(SchemaVersion("1"),),
        version_metadata=None,
    )
    assert (
        compatible_consumer.validate(
            name_output,
            version="1",
        ).current_model.name
        == "alpha"
    )
