# ADR 0004 — Selecting a schema version for a peer

- **Status** Proposed
- **Tracking issue** [#208](https://github.com/dariuszpanas/pydantic-versions/issues/208)

## Decision

Keep selection in the [application exchange recipe](../../docs/guide/application-exchange.md).
Return the existing frozen `ConversionPlan`. Its `target_version` identifies
the chosen label and its steps explain the route. The producer can check
the plan before it sends anything. A new result type would duplicate that
information.

## Why the application decides

[ADR 0002](0002-0.3-beta-and-application-exchange-boundary.md) asks for
repeated application needs before adding a negotiation API. The guide and
file exchange test exercise one deployment policy. The reusable library
operations are already public.

| Question | Owner |
| --- | --- |
| Which labels does the producer declare, in what order? | `SchemaFamily.versions` |
| Can it render a particular label, and which steps could lose data? | `plan_render(label)` |
| Can the consumer traverse its input route? | The consumer inspects `plan_validation(label).steps` and tests real documents. |
| Do the two applications mean the same thing by that label? | Shared protocol identity and producer/consumer exchange tests |
| Should a newer lossy label beat an older exact one? | Deployment policy |
| What happens on no match or a failed exchange? | Application error handling |

A `SchemaFamily` method would centralize candidate iteration and handling of
unavailable routes. It would also give one preference order, consent rule
and failure contract to every caller. A standalone helper would have the
same policy choices. Under the [1.x stability policy](../../docs/reference/stability-policy.md)
either addition would be a minor release commitment covering typing, call
signatures and any new exception hierarchy. The current example needs
neither an additional library operation nor a shared transport format.

## Worked decision

Suppose a producer declares `v9`, `v10`, `current`. The consumer advertises
`v9` and `v10`. Both historical contracts have passed exchange tests.
`v10` drops `telemetry` while `v9` preserves it.

1. Validate the advertisement and check the schema identity. Intersect
   advertised labels with the producer's locally verified labels for that
   peer. Match opaque strings exactly. Duplicates and peer order do not
   affect preference.
2. Scan producer declarations in reverse. Skip `current` because the peer
   has not advertised it. The first candidate is `v10` regardless of string
   sorting.
3. By default skip the lossy plan and return the exact `v9` plan. With
   explicit producer consent, return the first permitted plan, `v10`.
   A deployment preferring exact output under all circumstances could
   instead keep the first lossy plan as a fallback.
4. Skip only `IrreversibleTransitionError` from route inspection. A missing
   child downgrade blocks a route even when the particular payload omits
   the child. A broken declaration should surface to the application.
5. If no plan qualifies, raise a local compatibility error. Do not guess
   from `missing_version` or retry a failed dump with another label.

## Limits and reasons to revisit

The producer cannot infer consumer behavior from a label. An `exact` plan
also cannot establish value preservation for every payload. Test non-default
values in both directions, particularly with application callbacks, aliases,
[nonmonotonic child mappings](https://github.com/dariuszpanas/pydantic-versions/issues/223)
and [narrower explicit child models](https://github.com/dariuszpanas/pydantic-versions/issues/224).
Exclude any route whose observed loss differs from its plan.

Revisit a transport-independent selector if independent integrations repeat
the same ranking and failure rules. Use the exchange scenarios as acceptance
tests and check nested loss against real rendered documents before promoting
the policy to a supported API.
