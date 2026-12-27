# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- Added an executable [schema negotiation example](guide/application-exchange.md#select-an-exact-common-version)
  that checks peer identity and tested labels, returns the selected render
  plan and requires explicit consent for lossy output.

### Changed
- Reduced compilation time and memory use for long version histories by
  sharing immutable steps across one family's validation and render plans.
  Step IDs, ordering and serialized plans remain unchanged.
- Made validation and rendering support fields and discriminated union tags
  named `type`, including those in nested models.
- Upgraded YAGA tooling, policies (`required-version = ">=0.7.0"`), and the
  pinned `Commit Messages` GitHub Action to Rust-based YAGA 0.7.0, removing the
  `<0.6.0` upper bound and updating trusted-config policy tests for the native
  Action entry point.
- Updated the development tools to YAGA 0.5.0, using its unified GitHub
  Action, explicit policy compatibility bounds, and strict policy schema
  validation in local, CI, and release checks.
- Isolated policy tooling from the Pydantic compatibility matrix so YAGA's
  dependency requirements do not raise the library's supported minimums.
- Updated ty to 0.0.97 and retained narrow typing exceptions for intentional
  Pydantic runtime fixtures. Policy tests verify that unsigned bot-like commits
  receive normal message validation.
- Canonical validation now preserves each declared field's value when input
  aliases overlap, including swapped names, shared paths and explicit
  historical bodies. Raw input still follows Pydantic's alias policy.
- Reduced duplicate checks when rendering large nested sets by indexing
  plain JSON values. Hash matches still require equality, and custom values
  retain ordered Python comparisons.

### Fixed
- Render plans now account for the final wire projection of each nested
  family when its mapped labels change direction or repeat. Intermediate
  field removals no longer cause spurious loss warnings. Nested steps whose
  semantics change also receive corrected IDs.
- Project model-instance defaults through each nested family's mapped
  version. Omitted input, rendered defaults and JSON Schema now preserve
  values under historical field names even several levels deep.
- Compilation now raises `UnsupportedWireModelError` when a historical rename
  or any component of a family-owned metadata path starts with `_`. Pydantic
  could silently omit those fields. Use a public field with an alias to keep
  wire keys such as `_id`. See [Generated Wire Contracts](guide/generated-wire-contracts.md).
- Updated the typing suppressions in Pydantic test fixtures for the rule
  names used by ty 0.0.103.
- Reject nested `set` and `frozenset` defaults during compilation when
  projecting a version would silently merge distinct members. This also
  protects validation when the input omits the field.
- Repaired grouped Dependabot updates for ty 0.0.97 and Pydantic 2.14.2, and
  audit the complete locked dependency graph without resolving the local
  project again through YAGA.
- Corrected render plans that reported `exact` when an explicit historical
  model ignored or unconditionally excluded current fields on an implicit
  downgrade. Plans now identify dropped fields and propagate `lossy` to parents.

## [1.0.4] - 2026-10-25

### Added
- Documented versioned-schema performance tradeoffs, startup compilation,
  safe family reuse, and representative measurement methods.
- Added a bounded base-versus-head PR benchmark with checked outputs, raw
  measurement artifacts, and an Actions summary. Timing differences are
  informational; correctness and harness failures fail the check.

### Fixed
- Restored canonical version metadata normalization before nested transition
  callbacks, including child routes without field renames and parent edges that
  retain the same child version. Family-owned metadata no longer leaks into
  callbacks that revalidate their payloads with extra fields forbidden.
- Preserved validation and rendering of collections whose `Annotated` element
  metadata is unhashable, without hashing arbitrary annotations in scalar fast
  paths.
- Moved field extraction plans onto their exact model class so recursive
  annotations cannot keep temporary models alive through a process-global
  cache. Plans still refresh when the model's core schema changes, and
  subclasses retain independent plans. Existing runtime optimizations and
  dependency bounds remain in place.

## [1.0.3] - 2026-10-24

### Added
- Added a repository-root `AGENTS.md` guide and enforced it in the committed
  repository tree policy so coding agents retain changelog, documentation
  synchronization, commit policy, worktree, and release validation rules across
  sessions.

### Changed
- Precompiled runtime version and index lookup tables, field rename and removal
  projections, model-owned metadata field resolution, lock-free compiled-family
  schema-identity verification, and schema-keyed `WeakKeyDictionary` caches for
  per-model field alias and field extraction plans.
- Added runtime fast paths for non-nested schema families, uniform `Literal`
  wire discriminators, `BaseModel` annotation and structural path traversal,
  single-key nested preflight metadata checks, and alias normalization without
  nested `AliasPath` declarations while preserving all wire, validation, and
  revalidation contracts.
- Refreshed GitHub Actions workflow dependencies.

## [1.0.2] - 2026-10-10

### Added
- Added Python 3.15 support with CI coverage for locked, minimum, and latest
  Pydantic versions, plus wheel and source-distribution release checks.

### Changed
- Require Pydantic `>=2.14.0,<3.0` on Python 3.15, where Pydantic added support
  for the new interpreter. Python 3.12–3.14 retain `>=2.12.3,<3.0`.
- Updated the locked Pydantic version to 2.14.0 and its required dependencies.
- Adapted dynamic-model typing checks to Pydantic's `TypeForm` annotations and
  made the Python 3.14+ public forward-reference evaluator explicit.

## [1.0.1] - 2026-10-04

### Fixed
- Preserved typed-extra rejection with Python 3.14+ deferred annotations,
  including declarations inherited from mixins and nested wrapper models.
- Corrected generated document-adapter return annotations to use `Self`,
  matching Pydantic's model construction and copy contracts in current type
  checkers. Runtime behavior and the public API are unchanged.
- Restored Read the Docs publishing with a direct uv bootstrap command and
  clarified the separate GitHub validation and Read the Docs publishing paths.

### Changed
- Adopted YAGA for commit policy, workflow validation, and committed repository
  checks, replacing the repository-specific commit parser. Authenticated
  Dependabot PRs skip commit-message rules while retaining all other CI checks.
- Refreshed the development lockfile, including patched Django and urllib3
  versions, and updated GitHub Actions dependencies. Python 3.12+ and Pydantic
  `>=2.12.3,<3.0` remain supported with no migration required.
- Set the development uv requirement to `>=0.12.23`, allowing newer versions.
- Updated the pinned development Python runtime from 3.12.14 to 3.12.15.

## [1.0.0] - 2026-08-23

### Added
- Added a concise `llms.txt` index that directs coding agents to the
  authoritative guides, API reference, compatibility policy, and project
  history without duplicating the documentation corpus.
- Added an explicit stability and compatibility policy plus executable public
  API and typing contract gates that define and enforce the 1.0.0 compatibility
  promise.
- Added cross-release golden compatibility coverage generated by the immutable
  0.3.0 release for persisted payloads, exact and lossy rendering, nested
  families, and serialized inventories and plans.
- Added public-behavior regression coverage for canonical containers, opaque
  values, decorator-discovered nested families, generated schemas, aliases,
  default factories, and invalid declared contracts.
- Added a production-only Vulture gate with rule-specific local exceptions for
  dynamic Pydantic hooks and externally consumed public methods.

### Changed
- Improved decorator-heavy nested migration scaling with call-local route
  selection and reconciliation indexes while preserving callback order and
  wire behavior; added a reproducible, correctness-checked benchmark without a
  CI timing threshold.
- Raised the enforced statement-coverage floor from 90% to 95%, with the
  measured result reported to two decimal places.
- Declared direct runtime dependencies on `annotated-types` and
  `typing-extensions`; `pydantic-core` remains governed by Pydantic's exact
  version coupling.
- Marked the package Production/Stable, activated the 1.x compatibility
  promise, and made release validation enforce matching maturity metadata plus
  finalized Keep a Changelog dates and comparison links.
- Refreshed the pinned Python 3.12 development runtime to the 3.12.14 security
  release and updated uv so CI can provision it.
- Replaced the broad private-helper coverage scaffold with cohesive public
  contract tests and a narrow wire-internals safety suite, consolidating
  overlapping scenarios while retaining distinct error, ordering, identity,
  and integration guarantees.
- Corrected the pre-1.0 rendering contract so `defaults_for()` constructs the
  requested target wire model directly, while `dump(data=None)` delegates to
  it and an empty mapping remains current data. Complete output now defaults to
  JSON serialization aliases and rejects omission, polymorphic, round-trip,
  and unknown options that can weaken the declared target shape.
- Corrected the API reference to document that user transition exceptions
  propagate unchanged while invalid transition return values raise
  `InvalidMigrationError`.

### Fixed
- Stored deliberate default-family selection on the exact model class instead
  of in a permanent process-global registry, so dynamic model/family cycles are
  collectable, subclasses do not inherit defaults, and a rebuilt replacement
  can atomically take over only after the selected family graph contains an
  invalid compiled component.
- Corrected the pre-1.0 canonical callback seam so migrations receive detached,
  validated Python scalars, mapping keys, and exact built-in container kinds;
  secrets no longer become display masks before a transition, strict models
  can validate their own values, and JSON conversion occurs only at final
  target serialization. `use_enum_values=True` repair runs only when the
  stored raw value cannot validate unchanged; enum-bearing unions preserve an
  exact raw-compatible arm or fail closed rather than changing Python type.
  Carrier-backed set and mapping-key equality collapses are rejected at the
  exact canonical before/core collection branch that loses data, even when an
  application wrap validator catches the underlying validation error; valid
  alternate union arms and deliberate application before, plain, after, and
  wrap validator outputs remain Pydantic-owned. Exact-instance revalidation
  now preserves excluded state, allowed extras, nested instance policy, and
  `model_fields_set` before the declared transition projection. Schema-only
  serializer, computed-field, and JSON Schema subtrees cannot activate runtime
  bridges, private hash carriers cannot escape through `Any`, and adapted
  validation fails closed for overridden or wrapped authoritative validation
  entry points. Historical rendering now removes child version metadata
  reliably from decorator-discovered families nested through unordered
  containers, regardless of set iteration order.
- Scoped generated set-element models and cached render validators to their
  owning compiled family, preventing temporary families from accumulating in
  process-global caches while preserving stable identities and thread-safe
  reuse. Families now fail closed if their authoritative Pydantic model is
  forcibly rebuilt after compilation.
- Kept the repository-root and rendered contributor guides synchronized and
  aligned their type-check instructions with the enforced `ty` and mypy gate.
- Completed the stable API reference for every exported frozen record and
  public helper signature, added executable drift checks, and replaced stale
  pre-1.0 contract wording in the migrations guide.
- Preserved opaque `Any` values and mapping keys through canonical rendering
  when Pydantic cannot serialize them directly, without recursive fallback.
- Kept callback-supplied nested wrapper models hashable when projected through
  declared `set` and `frozenset` family boundaries.
- Preserved parent-transition supplied `tuple`, `set`, and `frozenset`
  collections of nested models through subsequent child migrations, including
  exact target collection types and cardinality checks.
- Made generated nested models snapshot their source JSON Schema metadata and
  reject malformed or structurally overriding extras, so family-owned metadata
  cannot be omitted or rewritten.
- Used Python 3.14's public forward-reference evaluator while retaining the
  compatible evaluation path for supported earlier Python releases.
- Made explicit historical wire models with family-owned metadata expose a
  complete document adapter, including safe metadata composition, nested JSON
  Schema definitions, ordinary Pydantic construction/copy/assignment behavior,
  and once-only body validation and serialization. Serializer-controlled
  metadata collisions and unsafe serializer relocation of managed nested
  families now fail closed. These generated adapters are final, reserve complete
  nested metadata envelopes, preflight declared attribute input, and reject
  output-name collisions from allowed extras.
- Preserved structurally divergent explicit nested representations by selecting
  recoverable validated union arms, including bound generic TypedDict shapes.
  Scalar arms remain scalar, while statically owned BaseModel, structural
  dataclass, TypedDict, and exact built-in-container outputs have child metadata
  pruned. Alias-wrapped containers follow the same pruning contract, while
  unambiguous object-shaped scalar output, including mapping-valued enums,
  retains scalar-owned data. Empty tuples and both supported TypedDict providers
  follow the same explicit contract.
- Rejected broad or abstract carriers, serializers affecting managed routes,
  alternate output at an omitted managed route, and runtime-unrecoverable union
  arms. Mapping-enum/structural arms and distinct specializations of one
  runtime-erased generic dataclass origin now fail at compilation when they
  occupy overlapping reachable positions. Serialization exclusions on a
  declared explicit managed route use the effective historical field contract
  and also fail at compilation. This does not change automatic omission of
  current-model `Field(exclude=True)` or `exclude_if` fields.
- Preflighted raw family metadata through every structurally viable arm before
  source-body validators execute. Source validator shape violations now fail
  before migration; target and nested-target violations fail before metadata
  pruning or serialization, with payload-safe diagnostics.
- Rejected foreign model instances returned by explicit wire model validators
  before document-adapter construction, preventing validated user data from
  being replaced by facade defaults during validation or rendering.
- Removed redundant family-owned discriminators from embedded child output
  across built-in and decorator-discovered nested routes while retaining
  model-owned child metadata.
- Repaired the canonical README and guide examples and added an executable
  documentation gate that keeps their behavior and the manual API reference in
  sync with the installed public package.
- Replaced the redirecting Read the Docs badge source with a directly rendered
  Shields endpoint so the documentation status appears on PyPI.
- Rejected nested-family mappings, heterogeneous branches, and child-model
  mismatches during compilation while preserving supported homogeneous
  collection and optional boundaries.
- Made family validation honor each source wire model's configured alias and
  Python-name acceptance policy at the raw input boundary.
- Completed class- and function-preserving annotations for the public decorator
  factories and added downstream `ty` and mypy coverage against the built wheel.
- Made mapping and unrelated-model rendering cross the authoritative
  current-model validation boundary before downgrade execution while honoring
  Pydantic's configured instance-revalidation policy for current-model
  instances, excluding extras and subclass-only fields from the canonical
  payload, detaching caller-owned containers, and enforcing metadata conflicts
  at every accepted input name.
- Made validation and render plans include deterministic nested-family steps,
  propagate child loss or unavailability to the parent route, and reject a
  missing child downgrade before any user transition runs. Nested execution is
  recursive, historical mappings may change child direction independently, and
  each current parent label must map to its child's current label.
- Kept explicit nested-family payloads in canonical current names through parent
  transitions, then projected the complete subtree at the final wire boundary.
  Child metadata is rebased to its mapped label, conflicting raw labels fail
  preflight, and set cardinality is checked again after target wire coercion.
- Completed decorator-discovered child conversion across built-in containers,
  string-key mappings, ordinary wrappers, nested decorator families, and
  authoritative union branches. Child routes now migrate and project before
  parent transitions, reject stale metadata and ambiguous callback mutations,
  participate in deterministic plans, and fail closed for unsupported shapes.

### Removed
- Removed a coverage-masked runtime wrapper with no production caller and two
  undocumented legacy type aliases that were never part of the package-root
  public contract.
- Removed dead compiled-family state and compile-proven internal fallbacks for
  declaration states rejected before execution.
- Removed the unused `VersionedValidationError` placeholder from the public
  package surface before the 1.0.0 contract freeze.

### Security
- Prevented allowed Pydantic extras from reintroducing excluded or historically
  removed fields into migrations and authoritative current models by extracting
  private canonical payloads recursively from declared source fields only.
- Hardened the tag-driven release path with locked dependency and build-backend
  audits, a pinned Python environment, non-editable project installation without
  subsequent dependency synchronization, artifact builds bound to the audited
  environment, strict distribution metadata checks, immutable tags restricted
  to reviewed default-branch commits, private vulnerability reporting, CodeQL,
  secret scanning, and disabled checkout credentials; manual release rehearsals
  do not publish unless a main-branch TestPyPI upload is explicitly requested.

## [0.3.0] - 2026-08-20

### Added
- Added dark-mode documentation support and theme-aware project artwork.
- Added compatibility coverage for nested concrete generics, content
  discriminators, nested exclusions, and validator-to-wire-schema boundaries.
- Added a published Pydantic compatibility matrix.
- Added an application-to-application schema exchange guide and integration
  scenario covering compatibility selection, historical defaults, and version
  metadata ownership.

### Changed
- Omit fields marked with `Field(exclude=True)` or `exclude_if` from generated
  wire projections.
- Refreshed development dependencies and GitHub Actions.

### Security
- Added weekly Dependabot updates and a strict dependency vulnerability audit
  to CI.

## [0.2.0] - 2026-07-23

### Added
- Defined generated current and historical models as object-shaped Pydantic v2
  wire contracts, with explicit preservation and behavior boundaries, exact
  `Literal` version discriminators, deterministic identities, and contextual
  `UnsupportedWireModelError` failures for unsafe automatic projections.
- Added frozen schema inventories and deterministic validation/render plans with
  stable step IDs, visible implicit migrations, JSON-safe serialization, lossy
  projection semantics, and payload-free irreversible-route preflight.
- Added immutable external `SchemaFamily`, `SchemaVersion`, and
  `VersionTransition` declarations so schema history can live outside the
  current model and two isolated families can safely reuse one model.
- Added Python 3.14 package metadata and raised the supported Pydantic v2 floor
  to 2.12.3.
- Added explicit registration-time errors for Pydantic v1 and other models that
  do not inherit from Pydantic v2's `BaseModel`.
- Added release version/changelog validation, isolated wheel and source archive
  tests, and hardened workflow dependencies, credentials, permissions, and gates.
- Expanded commit and PR guidance so every retained logical commit provides a
  portable change record, exact validation evidence, and useful investigation
  context, with a tracked commit-message template for local checkouts.

### Changed
- Made family compilation lazy, thread-safe, collision-resistant, and
  authoritative for generated models, field projections, validation upgrades,
  and rendering projections; unreachable transition declarations now fail.
- Kept decorators and model-first free functions as explicit-default adapters
  to the same compiler, with contextual errors for missing or conflicting
  default-family selection.
- Updated internal typing for compatibility with current `ty` releases.
- Reworked CI to verify the real Python 3.12-3.14 interpreters and the minimum
  and latest supported Pydantic releases.

### Fixed
- Fixed the README hero image URL for rendering on PyPI.

### Security
- Refreshed the development lockfile, including the current Django security fixes.

## [0.1.0] - 2026-05-18

### Added
- Added the initial project scaffold.
- Added the first versioned schema API for decorators, generated historical models, validation, rendering, and upgrade migrations.
- Expanded docs around schema version discovery and legacy unversioned config handling.
- Added nested version-field paths, grouped schema-version patch decorators, and release-oriented guide/reference docs.
- Added an extensive nested config example showing the fragility of plain schema changes and the compatibility workflow.
- Added adoption guidance for schema-version design, compatibility tests, and patch-vs-migration decisions.
- Added Django Ninja compatibility tests and documentation for versioned API schemas.
- Added install and getting-started documentation.

[Unreleased]: https://github.com/dariuszpanas/pydantic-versions/compare/v1.0.4...HEAD
[1.0.4]: https://github.com/dariuszpanas/pydantic-versions/compare/v1.0.3...v1.0.4
[1.0.3]: https://github.com/dariuszpanas/pydantic-versions/compare/v1.0.2...v1.0.3
[1.0.2]: https://github.com/dariuszpanas/pydantic-versions/compare/v1.0.1...v1.0.2
[1.0.1]: https://github.com/dariuszpanas/pydantic-versions/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/dariuszpanas/pydantic-versions/compare/v0.3.0...v1.0.0
[0.3.0]: https://github.com/dariuszpanas/pydantic-versions/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/dariuszpanas/pydantic-versions/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/dariuszpanas/pydantic-versions/releases/tag/v0.1.0
