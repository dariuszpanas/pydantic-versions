# Application-to-Application Exchange

`pydantic-versions` can sit at the boundary between applications that share a
configuration contract but deploy different software releases. The schema
version describes the exchanged document independently of either application's
package version.

Consider a producer that understands schema versions `1`, `2`, and `3`, while a
consumer still accepts only `1` and `2`. The producer can validate old input
into its current model and render version `2` for the consumer. The applications
exchange serialized data. Each side owns its own Python models.

## Give the shared contract an identity

Both applications need an agreed protocol identity and immutable version
labels. Here they share a configuration identifier.

<!-- pv-doc-test: application-exchange -->
```python
PIPELINE_CONFIG_SCHEMA = "com.example.pipeline-config"
```

`SchemaFamily.name` can carry that value, but the library does not register or
resolve names globally. The applications establish the identity through their
own API, deployment configuration, message metadata, or file convention.

Once published, a label such as `2` must keep the same fields, aliases,
constraints, and defaults. An incompatible contract change receives a new
schema label.

## Declare independent application models

The producer owns its current application model and history.

<!-- pv-doc-test: application-exchange -->
```python
from pydantic import BaseModel
from pydantic_versions import (
    SchemaFamily,
    SchemaVersion,
    field_default,
    field_removed,
    field_renamed,
)


class ProducerConfig(BaseModel):
    endpoint: str
    timeout: int = 30
    retry_limit: int = 3
    telemetry: bool = True


PRODUCER_SCHEMA = SchemaFamily(
    model=ProducerConfig,
    name=PIPELINE_CONFIG_SCHEMA,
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
```

The consumer declares the same shared wire versions against its own model. It
does not import `ProducerConfig` or `PRODUCER_SCHEMA`.

<!-- pv-doc-test: application-exchange -->
```python
class ConsumerConfig(BaseModel):
    endpoint: str
    timeout: int = 10
    retries: int = 3
    telemetry: bool = True


CONSUMER_SCHEMA = SchemaFamily(
    model=ConsumerConfig,
    name=PIPELINE_CONFIG_SCHEMA,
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
```

The declarations for each shared label must describe the same wire contract,
even though the applications' current Python field names can differ.

Serialization and validation aliases can also differ in Pydantic. Versioned
output defaults to `by_alias=True`, so a producer emits each target field's
serialization alias (or ordinary alias). The consumer must accept that exact
location as a field name, alias, or `AliasChoices` entry. Do not assume the
producer's validation-only alias is its output name. Use `by_alias=False` only
when both sides deliberately share Python field names, and cover that mode with
an exchange test.

## Advertise accepted versions

The consumer starts with the labels it has tested for incoming documents.
It filters out any label with an `unavailable` validation step. Inspect
individual steps because the overall validation plan says `not_applicable`
even when a nested downgrade blocks that route.

<!-- pv-doc-test: application-exchange -->
```python
tested_inputs = ("1", "2")
accepted = tuple(
    label
    for label in tested_inputs
    if all(step.semantics != "unavailable" for step in CONSUMER_SCHEMA.plan_validation(label).steps)
)
```

The consumer can send these labels in an HTTP response, message header or
sidecar file. The applications agree on a format for that document. Here
Pydantic requires a JSON array of non-empty strings. A malformed value such
as `"accepts": "12"` raises `ValidationError` before selection.

<!-- pv-doc-test: application-exchange -->
```python
import json
from typing import Annotated

from pydantic import Field


Label = Annotated[str, Field(min_length=1)]


class ConsumerCapabilities(BaseModel, strict=True, frozen=True):
    schema_id: Label = Field(alias="schema")
    accepts: tuple[Label, ...]


capabilities = ConsumerCapabilities(schema=CONSUMER_SCHEMA.name, accepts=accepted)
advertisement = capabilities.model_dump_json(by_alias=True)
assert json.loads(advertisement) == {
    "schema": "com.example.pipeline-config",
    "accepts": ["1", "2"],
}
```

## Select an exact common version

The producer keeps a local set of labels verified against this consumer.
For each shared label it compares the emitted document with what the consumer
actually reads, including aliases, defaults and non-default nested values.
Keep a label out of this set if the observed loss differs from the plan.

The following application function returns the [render plan](migrations.md#preflight-rendering).
Its `target_version` is the chosen label. The caller can inspect the steps
and decide whether to send the document before running any transitions.

<!-- pv-doc-test: application-exchange -->
```python
from typing import Any

from pydantic_versions import ConversionPlan, IrreversibleTransitionError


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


peer = ConsumerCapabilities.model_validate_json(advertisement)
verified_labels = frozenset({"1", "2"})
plan = select_render_plan(PRODUCER_SCHEMA, peer, verified=verified_labels)
assert (plan.target_version, plan.semantics) == ("2", "exact")
```

The producer scans its declarations from last to first. Labels are opaque,
case-sensitive strings. Consumer order, duplicates and unknown labels have
no effect. An unavailable route is skipped even with loss enabled. Declaration
and compilation errors propagate.

Version `1` omits `telemetry`. If a consumer accepts only that label, the
default call raises `NoCompatibleSchemaVersionError`. The producer can opt
in locally when that loss is acceptable.

<!-- pv-doc-test: application-exchange -->
```python
legacy_peer = ConsumerCapabilities.model_validate_json(
    '{"schema": "com.example.pipeline-config", "accepts": ["1"]}'
)
legacy_plan = select_render_plan(
    PRODUCER_SCHEMA, legacy_peer, verified=verified_labels, allow_lossy=True
)
assert (legacy_plan.target_version, legacy_plan.semantics) == ("1", "lossy")

source = ProducerConfig(endpoint="https://worker.example", telemetry=False)
legacy = PRODUCER_SCHEMA.dump(version=legacy_plan.target_version, data=source)
assert "telemetry" not in legacy
assert CONSUMER_SCHEMA.validate(legacy).current_model.telemetry is True
```

Here the consumer restores its default of `True` even though the producer
disabled telemetry. If that change is unacceptable, refuse the exchange.

Opting in makes the newest permitted label win, even over an older exact
one. For example, suppose the producer declares `v9`, `v10`, then `current`,
and both historical labels are verified.

| Consumer accepts | Producer plans | Default | With `allow_lossy=True` |
| --- | --- | --- | --- |
| `v10`, `v9` | Both exact | `v10` | `v10` |
| `v9`, `v10` | `v9` exact, `v10` lossy | `v9` | `v10` |
| `v10` | Required child downgrade unavailable | Error | Error |
| `V9`, `other` | No matching label | Error | Error |

Child loss reported by the parent plan requires the same opt-in. An
unavailable child blocks the route even for an absent optional value or an
empty collection. Selection never inspects the payload.

An `exact` plan describes the producer's declared route. It cannot certify
what a peer will receive. In particular, test explicit bodies with narrower
nested models and mappings that move a child backward and then forward.
Compare non-default values after exchange, since defaults can mask omissions.

## Normalize before sending

Do not forward the original dictionary directly. Validate it into the
producer's authoritative current model, then render the selected target.

<!-- pv-doc-test: application-exchange -->
```python
historical_input = {
    "schema_version": "1",
    "endpoint": "https://worker.example",
    "attempts": 4,
}

normalized = PRODUCER_SCHEMA.validate(historical_input).current_model
target = plan.target_version
outgoing = PRODUCER_SCHEMA.dump(version=target, data=normalized)
message = json.dumps(outgoing)
```

The outgoing version `2` document contains the effective historical timeout of
`5`, the `retries` wire name, and the current value of `telemetry`. Validation
followed by rendering makes defaults explicit under the selected contract
instead of letting two applications independently guess what an omitted value
means.

The consumer reads the serialized document.

<!-- pv-doc-test: application-exchange -->
```python
received = CONSUMER_SCHEMA.validate(json.loads(message))
config = received.current_model

assert received.source_version == "2"
assert config.timeout == 5
assert config.retries == 4
assert config.telemetry is True
```

## Carry version metadata in one place

The default document includes `schema_version`. If the transport already owns
that metadata, render without it and supply the selected version explicitly at
the consumer boundary.

<!-- pv-doc-test: application-exchange -->
```python
payload = PRODUCER_SCHEMA.dump(
    version=target,
    data=normalized,
    include_version=False,
)
received = CONSUMER_SCHEMA.validate(payload, version=target)
assert received.current_model == config
```

When both transport and document metadata are present, they must agree. The
library validates the selected wire contract rather than silently replacing a
conflicting embedded label.

Transport-owned metadata requires family-owned version metadata. A
model-owned discriminator is a declared body field and cannot be removed with
`include_version=False`.

## Fail when there is no safe overlap

A producer must not guess when the applications share no usable version.
Return a compatibility error, stop the deployment, or require an explicit
upgrade. Do not substitute the producer's current version or use
`missing_version` as negotiation fallback.

`missing_version` is only for a known legacy document population whose absent
metadata has one deliberate meaning.

If rendering or consumer validation fails after selection, surface that
failure. Automatically trying an older label can repeat callbacks and hide
a contract mismatch.

## Decide who owns unknown fields

Version conversion does not define a multi-writer merge protocol. A consumer
that ignores unknown fields can destroy another application's data if it reads,
modifies, and rewrites a larger shared document.

Choose an explicit ownership model:

- one application owns the complete configuration and others consume it;
- each application owns a namespaced section;
- every partial consumer uses and tests suitable Pydantic extra-field behavior;
  or
- a separate envelope preserves opaque application extensions.

Do not claim transparent relay behavior without a round-trip test for the exact
models and Pydantic configuration in use.

`extra="allow"` on a wire model retains unknown values on the returned
`source_model` for inspection, but those extras are not migration input and are
not promoted into the authoritative current model. Family conversion extracts
declared fields recursively so omitted application state cannot be restored by
an alias-shaped extra. Use a declared namespaced extension mapping or a separate
envelope when opaque values must cross that boundary.

## Useful operating modes

The same primitives support several deployments:

- **File import:** a new application validates and upgrades an old user file.
- **Compatibility output:** a new producer renders a format accepted by an old
  application.
- **Translator:** a gateway validates any supported input and renders a chosen
  target version.
- **Fan-out:** one current model is rendered separately for consumers with
  different supported windows.
- **Rolling deployment:** old and new instances exchange the newest exact
  version shared during the rollout.

The integration suite runs this recipe and tests a file exchange between
independent producer and consumer models. Applications own peer identity,
tested labels, preference order and permission to lose data. The library
provides the ordered declarations and conversion plans.
