from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from functools import cache
from types import UnionType
from typing import TYPE_CHECKING, Any, Literal, Union, get_args, get_origin

from pydantic import BaseModel
from pydantic_core import SchemaSerializer, SchemaValidator, core_schema

from pydantic_versions._compiler import (
    _CompiledDecoratorNestedFamily,
    _CompiledFamily,
    _CompiledField,
    _CompiledNestedFamily,
    _CompiledTransition,
    _CompiledVersion,
    _stable_digest,
)
from pydantic_versions._runtime_payload import _field_crosses_wire_boundary
from pydantic_versions._runtime_versioning import _alias_paths
from pydantic_versions._wire_contract import (
    _annotation_contains_runtime_behavior,
    _decorators_have_behavior,
    _first_defining_class,
)
from pydantic_versions.declarations import VersionPath
from pydantic_versions.exceptions import SchemaCompilationError
from pydantic_versions.inspection import (
    ConversionPlan,
    NestedFamilyDescription,
    PlanStep,
    ProjectionDescription,
    SchemaInventory,
    StepKind,
    StepSemantics,
    TransitionDescription,
    VersionDescription,
)

if TYPE_CHECKING:
    from pydantic_versions.family import SchemaFamily

_ROOT_PATH = "$"


@dataclass(frozen=True)
class _PlanningCatalog:
    inventory: SchemaInventory
    validation_plans: tuple[ConversionPlan, ...]
    render_plans: tuple[ConversionPlan, ...]


def _build_planning_catalog(
    family: SchemaFamily[Any],
    versions: tuple[_CompiledVersion, ...],
    transitions: tuple[_CompiledTransition, ...],
    nested: tuple[_CompiledNestedFamily, ...] = (),
    decorator_nested: tuple[_CompiledDecoratorNestedFamily, ...] = (),
) -> _PlanningCatalog:
    version_descriptions = tuple(_describe_version(version) for version in versions)
    transition_descriptions = tuple(_describe_transition(transition) for transition in transitions)
    inventory = SchemaInventory(
        family=family.name,
        model=f"{family.model.__module__}.{family.model.__qualname__}",
        current_version=family.current_version,
        versions=version_descriptions,
        transitions=transition_descriptions,
        nested=tuple(
            _describe_nested_family(nested_family=family_entry) for family_entry in nested
        ),
        version_metadata=family.version_metadata,
    )
    # Walk back from current. Each earlier label adds one edge before the
    # validation route and one after the render route. Only the plan tuples
    # copy references. The frozen steps belong to this compilation alone.
    validation_route = (_current_validation_step(family, operation="validate"),)
    render_route = (_current_validation_step(family, operation="render"),)
    validation_plans: list[ConversionPlan] = []
    render_plans: list[ConversionPlan] = []
    implicit_downgrade = True
    for index in reversed(range(len(versions))):
        if index < len(transitions):
            edge = transitions[index]
            validation_route = (
                _edge_steps(
                    family, edge, nested, decorator_nested, operation="validate", ordinal=index
                )
                + validation_route
            )
            render_route += _edge_steps(
                family, edge, nested, decorator_nested, operation="render", ordinal=index
            )
            implicit_downgrade &= edge.downgrade_kind == "implicit_identity"

        validation_plans.append(
            _build_validation_plan(
                family,
                version_descriptions[index],
                validation_route,
                source_index=index,
            )
        )
        render_plans.append(
            _build_render_plan(
                family,
                versions,
                render_route,
                projections=_render_projections(
                    versions[-1],
                    versions[index],
                    version_descriptions[index],
                    implicit_downgrade=implicit_downgrade,
                    explicit_body=family.versions[index].wire_model,
                    nested=nested + decorator_nested,
                ),
                target_index=index,
            )
        )
    return _PlanningCatalog(
        inventory=inventory,
        validation_plans=tuple(reversed(validation_plans)),
        render_plans=tuple(reversed(render_plans)),
    )


def _describe_nested_family(
    nested_family: _CompiledNestedFamily,
) -> NestedFamilyDescription:
    return NestedFamilyDescription(
        schema_path=_schema_path(nested_family.path),
        family=nested_family.family.name,
        versions=nested_family.versions,
    )


def _describe_version(version: _CompiledVersion) -> VersionDescription:
    ordered: list[tuple[int, ProjectionDescription]] = []
    for field in version.projection.fields:
        description = _describe_projection(field)
        if description is None:
            continue
        if field.patch_ordinal is None:  # pragma: no cover - compiled invariant
            msg = (
                f"Compiled projection {version.projection.label!r} has no declaration "
                f"ordinal for field {field.current_name!r}"
            )
            raise SchemaCompilationError(msg)
        ordered.append((field.patch_ordinal, description))
    ordered.sort(key=lambda item: item[0])
    return VersionDescription(
        label=version.projection.label,
        wire_model=version.wire_model_kind,
        projections=tuple(description for _, description in ordered),
    )


def _describe_projection(field: _CompiledField) -> ProjectionDescription | None:
    if field.version_name is None:
        return ProjectionDescription(
            kind="removed",
            current_field=field.current_name,
            historical_field=None,
            has_default=False,
        )
    if field.version_name != field.current_name:
        return ProjectionDescription(
            kind="renamed",
            current_field=field.current_name,
            historical_field=field.version_name,
            has_default=False,
        )
    if field.default is not None:
        return ProjectionDescription(
            kind="default",
            current_field=field.current_name,
            historical_field=field.version_name,
            has_default=True,
        )
    return None


def _describe_transition(transition: _CompiledTransition) -> TransitionDescription:
    upgrade: Literal["implicit_identity", "custom"] = (
        "implicit_identity" if transition.upgrade_kind == "implicit_identity" else "custom"
    )
    if transition.downgrade_kind == "custom_transition":
        downgrade: Literal["implicit_identity", "custom", "unavailable"] = "custom"
    else:
        downgrade = transition.downgrade_kind
    return TransitionDescription(
        source=transition.source,
        target=transition.target,
        upgrade=upgrade,
        downgrade=downgrade,
        downgrade_semantics=transition.downgrade_semantics,
    )


def _current_validation_step(
    family: SchemaFamily[Any],
    *,
    operation: Literal["validate", "render"],
) -> PlanStep:
    return _step(
        family,
        operation=operation,
        direction="upgrade" if operation == "validate" else "downgrade",
        kind="current_validation",
        source_version=family.current_version,
        target_version=family.current_version,
        schema_path=_ROOT_PATH,
        semantics="not_applicable",
        ordinal=0,
    )


def _edge_steps(
    family: SchemaFamily[Any],
    edge: _CompiledTransition,
    nested: tuple[_CompiledNestedFamily, ...],
    decorator_nested: tuple[_CompiledDecoratorNestedFamily, ...],
    *,
    operation: Literal["validate", "render"],
    ordinal: int,
) -> tuple[PlanStep, ...]:
    kind: StepKind
    semantics: StepSemantics
    identity: tuple[str, ...]
    if operation == "validate":
        source, target = edge.source, edge.target
        kind = edge.upgrade_kind
        semantics = "exact" if kind == "implicit_identity" else "not_applicable"
        identity = (edge.upgrade_kind,)
    else:
        source, target = edge.target, edge.source
        kind = "custom_transition" if edge.downgrade_kind == "unavailable" else edge.downgrade_kind
        semantics = edge.downgrade_semantics
        identity = (edge.downgrade_kind, edge.downgrade_semantics)
    return (
        *_nested_steps(
            family,
            nested,
            operation=operation,
            parent_source_version=source,
            parent_target_version=target,
            edge_ordinal=ordinal,
        ),
        *_decorator_nested_steps(
            family,
            decorator_nested,
            operation=operation,
            parent_source_version=source,
            parent_target_version=target,
            edge_ordinal=ordinal,
        ),
        _step(
            family,
            operation=operation,
            direction="upgrade" if operation == "validate" else "downgrade",
            kind=kind,
            source_version=source,
            target_version=target,
            schema_path=_ROOT_PATH,
            semantics=semantics,
            ordinal=ordinal,
            identity_details=identity,
        ),
    )


def _build_validation_plan(
    family: SchemaFamily[Any],
    source: VersionDescription,
    route: tuple[PlanStep, ...],
    *,
    source_index: int,
) -> ConversionPlan:
    source_label = source.label
    steps: list[PlanStep] = []

    if family.version_metadata is not None:
        metadata_identity = _version_path_identity(family.version_metadata.path)
        steps.append(
            _step(
                family,
                operation="validate",
                direction="upgrade",
                kind="metadata",
                source_version=source_label,
                target_version=source_label,
                schema_path=_schema_path(family.version_metadata.path),
                semantics="not_applicable",
                ordinal=0,
                identity_details=(family.version_metadata.owner, *metadata_identity),
            )
        )
    steps.append(
        _step(
            family,
            operation="validate",
            direction="upgrade",
            kind="wire_validation",
            source_version=source_label,
            target_version=source_label,
            schema_path=_ROOT_PATH,
            semantics="not_applicable",
            ordinal=source_index,
            identity_details=(source.wire_model,),
        )
    )
    steps.extend(
        _projection_steps(
            family,
            operation="validate",
            direction="upgrade",
            source_version=source_label,
            target_version=source_label,
            descriptions=source.projections,
            render=False,
        )
    )
    return ConversionPlan(
        family=family.name,
        source_version=source_label,
        target_version=family.current_version,
        operation="validate",
        semantics="not_applicable",
        steps=tuple(steps) + route,
    )


def _uses_standard_wire_processing(body: type[BaseModel], target: type[BaseModel]) -> bool:
    """Require ordinary Pydantic input and output before inferring a removal."""
    # The explicit body supplies the schema and callbacks. The family-owned
    # document adapter, when present, owns the actual public entry points.
    return (
        _first_defining_class(body, "__get_pydantic_core_schema__") is BaseModel
        and _first_defining_class(body, "__new__") is object
        and _first_defining_class(body, "__getattribute__") is object
        and not body.__pydantic_custom_init__
        and not body.__pydantic_post_init__
        and not _decorators_have_behavior(body)
        and _first_defining_class(target, "model_validate") is BaseModel
        and _first_defining_class(target, "model_dump") is BaseModel
        and type(target.__pydantic_validator__) is SchemaValidator
        and type(target.__pydantic_serializer__) is SchemaSerializer
        and not any(
            field.default_factory_takes_validated_data
            or _annotation_contains_runtime_behavior(field.rebuild_annotation(), seen=set())
            for field in body.model_fields.values()
        )
    )


def _render_projections(
    current: _CompiledVersion,
    target: _CompiledVersion,
    description: VersionDescription,
    *,
    implicit_downgrade: bool,
    explicit_body: type[BaseModel] | None,
    nested: tuple[_CompiledNestedFamily | _CompiledDecoratorNestedFamily, ...],
) -> tuple[ProjectionDescription, ...]:
    """Include implicit field loss in render plans without inventing declared patches."""
    if explicit_body is None:
        return description.projections
    if not implicit_downgrade:
        # A custom downgrade can encode multiple current fields in a single target field.
        return ()
    if not _uses_standard_wire_processing(explicit_body, target.model):
        return ()

    managed = {route.path: _implicit_child_model(route, description.label) for route in nested}
    return tuple(
        ProjectionDescription(
            kind="removed",
            current_field=path[0] if len(path) == 1 else _schema_path(path),
            historical_field=None,
            has_default=False,
        )
        for path in _implicit_removals(
            current.model,
            target.model,
            explicit_body,
            managed,
            by_name=target.model is explicit_body or _wrap_forwards_by_name(),
            path=(),
            active=frozenset(),
        )
    )


@cache
def _wrap_forwards_by_name() -> bool:
    """Check whether the metadata wrapper forwards the canonical name override."""
    # Older pydantic-core releases lose by_name=True when calling a wrap
    # handler. Probe once with a private schema, never an application model.
    fields = core_schema.typed_dict_schema(
        {
            "name": core_schema.typed_dict_field(
                core_schema.int_schema(), validation_alias="alias", required=True
            )
        }
    )
    wrapped = core_schema.no_info_wrap_validator_function(
        lambda value, handler: handler(value), fields
    )
    return SchemaValidator(wrapped).isinstance_python({"name": 1}, by_name=True)


def _implicit_child_model(
    route: _CompiledNestedFamily | _CompiledDecoratorNestedFamily,
    label: str,
) -> type[BaseModel] | None:
    """Return canonical child fields only when they reach the parent unchanged."""
    child = route.family._compiled_family()
    index = child.index(route.child_label(label))
    if isinstance(route, _CompiledNestedFamily):
        # A non-monotonic mapping can also run an upgrade, which isn't
        # reflected in the standalone render plan.
        previous = len(child.versions) - 1
        for parent, child_label in reversed(route.versions):
            current = child.index(child_label)
            if current > previous:
                return None
            previous = current
            if parent == label:
                break
    if child.versions[index].wire_model_kind == "explicit" or any(
        step.kind in ("custom_transition", "nested", "projection")
        for step in child.catalog.render_plans[index].steps
    ):
        return None
    # Generated document models can introduce synthetic metadata at
    # multiple depths. The authoritative model has only application fields.
    return child.model


def _plain_model(annotation: Any) -> type[BaseModel] | None:
    """Only inspect direct model types and unambiguous optional branches."""
    if get_origin(annotation) in (Union, UnionType):
        concrete = tuple(arg for arg in get_args(annotation) if arg is not type(None))
        if len(concrete) != 1:
            return None
        annotation = concrete[0]
    if (
        isinstance(annotation, type)
        and issubclass(annotation, BaseModel)
        and not annotation.__pydantic_root_model__
    ):
        return annotation
    return None


def _implicit_removals(
    current: type[BaseModel],
    target: type[BaseModel],
    body: type[BaseModel],
    managed: dict[tuple[str, ...], type[BaseModel] | None],
    *,
    by_name: bool,
    path: tuple[str, ...],
    active: frozenset[tuple[int, int]],
) -> Iterator[tuple[str, ...]]:
    # Keep the recursion guard local to this branch so repeated siblings
    # using the same pair of model classes each get their own paths.
    pair = (id(current), id(target))
    if pair in active:
        return
    active = active | {pair}
    fields = {
        name: field
        for name, field in current.model_fields.items()
        if _field_crosses_wire_boundary(field)
    }

    # A computed property can expose an excluded field. Compare resolved
    # output names without running application code.
    outputs = {
        field.alias if field.alias is not None else name
        for name, field in body.model_computed_fields.items()
    }
    restored = outputs | {
        name for name, field in fields.items() if field.serialization_alias in outputs
    }

    # Canonical input uses Python names. An explicit body can also consume those
    # names through validation aliases, including choices and nested paths.
    represented: set[str] = set()
    excluded: set[str] = set()
    children: dict[str, type[BaseModel] | None] = {}
    # Only the outer wire payload undergoes explicit alias normalization.
    use_aliases = not path or body.model_config.get("validate_by_alias") is not False
    use_names = (
        not path
        or by_name
        or body.model_config.get(
            "validate_by_name", body.model_config.get("populate_by_name", False)
        )
    )
    for name, field in target.model_fields.items():
        indirect: set[str] = set()
        aliases = _alias_paths(field.validation_alias, fallback=field.alias) if use_aliases else ()
        if path and aliases:
            # Mirror _protect_canonical_names on the nested validation schema.
            aliases = tuple(
                alias
                for alias in aliases
                if alias == (name,) or alias[0] not in target.model_fields
            )
        inputs = {name} if use_names or not aliases else set()
        for alias in aliases:
            if alias and isinstance(alias[0], str):
                inputs.add(alias[0])
                if len(alias) > 1:
                    indirect.add(alias[0])
        if (
            field.exclude is True
            and inputs.isdisjoint(restored)
            and field.serialization_alias not in outputs
        ):
            excluded.update(inputs)
        else:
            represented.update(inputs)

        # Follow only one-to-one whole-model inputs. Another consumer
        # (including an alias path) could preserve a value independently.
        matches = {key for key in inputs if key in fields}
        for match in matches:
            if len(matches) != 1 or match in children or match in indirect or field.exclude is True:
                children[match] = None
            else:
                children[match] = _plain_model(field.annotation)

    # Allowed extras survive output and forbidden extras fail validation.
    ignores_extras = body.model_config.get("extra") not in ("allow", "forbid")

    # Emit existing top-level removals first to preserve their step ordinals.
    for name in fields:
        if name not in represented and (ignores_extras or name in excluded):
            yield (*path, name)

    for name, field in fields.items():
        child = children.get(name)
        if child is None:
            continue
        source = _plain_model(field.annotation)
        if source is None:
            continue
        child_path = (*path, name)
        source = managed.get(child_path, source)
        if source is not None and _uses_standard_wire_processing(child, child):
            yield from _implicit_removals(
                source, child, child, managed, by_name=by_name, path=child_path, active=active
            )


def _build_render_plan(
    family: SchemaFamily[Any],
    versions: tuple[_CompiledVersion, ...],
    route: tuple[PlanStep, ...],
    *,
    projections: tuple[ProjectionDescription, ...],
    target_index: int,
) -> ConversionPlan:
    current_label = versions[-1].projection.label
    target = versions[target_index]
    target_label = target.projection.label
    steps = list(
        _projection_steps(
            family,
            operation="render",
            direction="downgrade",
            source_version=target_label,
            target_version=target_label,
            descriptions=projections,
            render=True,
        )
    )
    if family.version_metadata is not None:
        metadata_identity = _version_path_identity(family.version_metadata.path)
        steps.append(
            _step(
                family,
                operation="render",
                direction="downgrade",
                kind="metadata",
                source_version=target_label,
                target_version=target_label,
                schema_path=_schema_path(family.version_metadata.path),
                semantics="not_applicable",
                ordinal=0,
                identity_details=(family.version_metadata.owner, *metadata_identity),
            )
        )
    steps.extend(
        (
            _step(
                family,
                operation="render",
                direction="downgrade",
                kind="wire_validation",
                source_version=target_label,
                target_version=target_label,
                schema_path=_ROOT_PATH,
                semantics="not_applicable",
                ordinal=target_index,
                identity_details=(target.wire_model_kind,),
            ),
            _step(
                family,
                operation="render",
                direction="downgrade",
                kind="serialization",
                source_version=target_label,
                target_version=target_label,
                schema_path=_ROOT_PATH,
                semantics="not_applicable",
                ordinal=0,
            ),
        )
    )
    plan_steps = route + tuple(steps)
    semantics: StepSemantics = "exact"
    if any(step.semantics == "unavailable" for step in plan_steps):
        semantics = "unavailable"
    elif any(step.semantics == "lossy" for step in plan_steps):
        semantics = "lossy"
    return ConversionPlan(
        family=family.name,
        source_version=current_label,
        target_version=target_label,
        operation="render",
        semantics=semantics,
        steps=plan_steps,
    )


def _nested_steps(
    family: SchemaFamily[Any],
    nested: tuple[_CompiledNestedFamily, ...],
    *,
    operation: Literal["validate", "render"],
    parent_source_version: str,
    parent_target_version: str,
    edge_ordinal: int,
) -> tuple[PlanStep, ...]:
    steps: list[PlanStep] = []
    for nested_ordinal, declaration in enumerate(nested):
        source_version = declaration.child_label(parent_source_version)
        target_version = declaration.child_label(parent_target_version)
        if source_version == target_version:
            continue
        child = declaration.family
        child_compiled = child._compiled_family()
        direction: Literal["upgrade", "downgrade"] = (
            "upgrade"
            if child_compiled.index(source_version) < child_compiled.index(target_version)
            else "downgrade"
        )
        steps.append(
            _step(
                family,
                operation=operation,
                direction=direction,
                kind="nested",
                source_version=source_version,
                target_version=target_version,
                schema_path=_schema_path(declaration.path),
                semantics=_nested_route_semantics(
                    child_compiled,
                    source_version=source_version,
                    target_version=target_version,
                ),
                ordinal=edge_ordinal,
                identity_details=(
                    child.model.__module__,
                    child.model.__qualname__,
                    child.name,
                    parent_source_version,
                    parent_target_version,
                    str(nested_ordinal),
                    "conditional",
                ),
                conditional=True,
            )
        )
    return tuple(steps)


def _decorator_nested_steps(
    family: SchemaFamily[Any],
    nested: tuple[_CompiledDecoratorNestedFamily, ...],
    *,
    operation: Literal["validate", "render"],
    parent_source_version: str,
    parent_target_version: str,
    edge_ordinal: int,
) -> tuple[PlanStep, ...]:
    steps: list[PlanStep] = []
    for site_ordinal, declarations in enumerate(_decorator_nested_sites(nested)):
        first = declarations[0]
        source_version = first.child_label(parent_source_version)
        target_version = first.child_label(parent_target_version)
        semantics = _aggregate_semantics(
            tuple(
                _nested_route_semantics(
                    declaration.family._compiled_family(),
                    source_version=source_version,
                    target_version=target_version,
                )
                for declaration in declarations
            )
        )
        child_compiled = first.family._compiled_family()
        direction: Literal["upgrade", "downgrade"] = (
            "upgrade"
            if child_compiled.index(source_version) < child_compiled.index(target_version)
            else "downgrade"
        )
        identity = tuple(
            component
            for declaration in declarations
            for component in (
                "branch",
                *declaration.identity,
            )
        )
        steps.append(
            _step(
                family,
                operation=operation,
                direction=direction,
                kind="nested",
                source_version=source_version,
                target_version=target_version,
                schema_path=_schema_path(first.path),
                semantics=semantics,
                ordinal=edge_ordinal,
                identity_details=(
                    "decorator",
                    parent_source_version,
                    parent_target_version,
                    str(site_ordinal),
                    *identity,
                    "conditional",
                ),
                conditional=True,
            )
        )
    return tuple(steps)


def _decorator_nested_sites(
    nested: tuple[_CompiledDecoratorNestedFamily, ...],
) -> tuple[tuple[_CompiledDecoratorNestedFamily, ...], ...]:
    paths: list[tuple[str, ...]] = []
    grouped: list[list[_CompiledDecoratorNestedFamily]] = []
    for declaration in nested:
        if declaration.path not in paths:
            paths.append(declaration.path)
            grouped.append([])
        grouped[paths.index(declaration.path)].append(declaration)
    return tuple(tuple(site) for site in grouped)


def _aggregate_semantics(values: tuple[StepSemantics, ...]) -> StepSemantics:
    if "unavailable" in values:
        return "unavailable"
    if "lossy" in values:
        return "lossy"
    if "exact" in values:
        return "exact"
    return "not_applicable"


def _nested_route_semantics(
    compiled: _CompiledFamily,
    *,
    source_version: str,
    target_version: str,
) -> StepSemantics:
    source_index = compiled.index(source_version)
    target_index = compiled.index(target_version)

    risks: list[StepSemantics] = []
    if source_index < target_index:
        route = compiled.transitions[source_index:target_index]
        for transition in route:
            risks.extend(
                _nested_route_risks(
                    compiled.nested,
                    compiled.decorator_nested,
                    parent_source_version=transition.source,
                    parent_target_version=transition.target,
                )
            )
        default: StepSemantics = "not_applicable"
    else:
        route = tuple(
            compiled.transitions[edge_index]
            for edge_index in range(source_index - 1, target_index - 1, -1)
        )
        for transition in route:
            risks.extend(
                _nested_route_risks(
                    compiled.nested,
                    compiled.decorator_nested,
                    parent_source_version=transition.target,
                    parent_target_version=transition.source,
                )
            )
            risks.append(transition.downgrade_semantics)
        # Reuse the child's target projection, separate from transition risks
        # above because a nested route can start at an intermediate version.
        if any(
            step.kind == "projection" and step.semantics == "lossy"
            for step in compiled.catalog.render_plans[target_index].steps
        ):
            risks.append("lossy")
        default = "exact"

    if "unavailable" in risks:
        return "unavailable"
    if "lossy" in risks:
        return "lossy"
    return default


def _nested_route_risks(
    nested: tuple[_CompiledNestedFamily, ...],
    decorator_nested: tuple[_CompiledDecoratorNestedFamily, ...],
    *,
    parent_source_version: str,
    parent_target_version: str,
) -> tuple[StepSemantics, ...]:
    risks: list[StepSemantics] = []
    for declaration in nested:
        source_version = declaration.child_label(parent_source_version)
        target_version = declaration.child_label(parent_target_version)
        if source_version == target_version:
            continue
        semantics = _nested_route_semantics(
            declaration.family._compiled_family(),
            source_version=source_version,
            target_version=target_version,
        )
        if semantics in ("lossy", "unavailable"):
            risks.append(semantics)
    for declarations in _decorator_nested_sites(decorator_nested):
        semantics = _aggregate_semantics(
            tuple(
                _nested_route_semantics(
                    declaration.family._compiled_family(),
                    source_version=declaration.child_label(parent_source_version),
                    target_version=declaration.child_label(parent_target_version),
                )
                for declaration in declarations
                if declaration.child_label(parent_source_version)
                != declaration.child_label(parent_target_version)
            )
        )
        if semantics in ("lossy", "unavailable"):
            risks.append(semantics)
    return tuple(risks)


def _projection_steps(
    family: SchemaFamily[Any],
    *,
    operation: Literal["validate", "render"],
    direction: Literal["upgrade", "downgrade"],
    source_version: str,
    target_version: str,
    descriptions: tuple[ProjectionDescription, ...],
    render: bool,
) -> tuple[PlanStep, ...]:
    steps: list[PlanStep] = []
    for ordinal, description in enumerate(descriptions):
        semantics: StepSemantics = "not_applicable"
        if render:
            semantics = "lossy" if description.kind == "removed" else "exact"
        steps.append(
            _step(
                family,
                operation=operation,
                direction=direction,
                kind="projection",
                source_version=source_version,
                target_version=target_version,
                schema_path=description.current_field,
                semantics=semantics,
                ordinal=ordinal,
                identity_details=(
                    description.kind,
                    description.historical_field or "",
                    "default" if description.has_default else "required",
                ),
            )
        )
    return tuple(steps)


def _step(
    family: SchemaFamily[Any],
    *,
    operation: Literal["validate", "render"],
    direction: Literal["upgrade", "downgrade"],
    kind: StepKind,
    source_version: str,
    target_version: str,
    schema_path: str,
    semantics: StepSemantics,
    ordinal: int,
    identity_details: tuple[str, ...] = (),
    conditional: bool = False,
) -> PlanStep:
    components = (
        family.model.__module__,
        family.model.__qualname__,
        family.name,
        operation,
        direction,
        kind,
        source_version,
        target_version,
        schema_path,
        semantics,
        str(ordinal),
        *identity_details,
    )
    return PlanStep(
        id=f"pv1-{_stable_digest(components)}",
        family=family.name,
        source_version=source_version,
        target_version=target_version,
        operation=operation,
        direction=direction,
        kind=kind,
        schema_path=schema_path,
        semantics=semantics,
        conditional=conditional,
    )


def _schema_path(path: VersionPath) -> str:
    if isinstance(path, str):
        return path if path.isidentifier() else f"$[{json.dumps(path, ensure_ascii=False)}]"
    return "$" + "".join(
        f".{part}" if part.isidentifier() else f"[{json.dumps(part, ensure_ascii=False)}]"
        for part in path
    )


def _version_path_identity(path: VersionPath) -> tuple[str, ...]:
    if isinstance(path, str):
        return ("field", path)
    return ("nested", *path)
