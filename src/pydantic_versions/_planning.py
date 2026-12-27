from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel
from pydantic_core import SchemaSerializer, SchemaValidator

from pydantic_versions._compiler import (
    _CompiledDecoratorNestedFamily,
    _CompiledFamily,
    _CompiledField,
    _CompiledNestedFamily,
    _CompiledTransition,
    _CompiledVersion,
    _stable_digest,
)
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
type _ProjectionLoss = Literal["declared", "inferred"] | None


@dataclass(frozen=True)
class _PlanningCatalog:
    inventory: SchemaInventory
    validation_plans: tuple[ConversionPlan, ...]
    render_plans: tuple[ConversionPlan, ...]
    projection_losses: tuple[_ProjectionLoss, ...]


@dataclass(frozen=True)
class _NestedStep:
    transition: PlanStep
    projected: PlanStep
    loss: _ProjectionLoss


class _RenderRoute:
    """Build successive routes without projecting intermediate child labels."""

    def __init__(self, current: PlanStep) -> None:
        self.steps = [current]
        self.projected: dict[str, tuple[int, _NestedStep]] = {}
        self.implicit = True

    def _remove_projection(self, path: str) -> None:
        previous = self.projected.pop(path, None)
        if previous is not None:
            index, child = previous
            self.steps[index] = child.transition

    def extend(self, children: tuple[_NestedStep, ...], edge: PlanStep) -> None:
        if self.implicit and edge.kind == "custom_transition":
            # Parent callbacks can repack a child's fields, even on edges
            # that leave its mapped label unchanged.
            self.implicit = False
            for path, (_, child) in tuple(self.projected.items()):
                if child.loss == "inferred":
                    self._remove_projection(path)
        for child in children:
            path = child.transition.schema_path
            # Only the last change at this path owns the final wire projection.
            # Repeated labels have no step, so their earlier projection stays.
            self._remove_projection(path)
            if child.loss == "declared" or (self.implicit and child.loss == "inferred"):
                self.projected[path] = (len(self.steps), child)
                self.steps.append(child.projected)
            else:
                self.steps.append(child.transition)
        self.steps.append(edge)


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
    render_route = _RenderRoute(_current_validation_step(family, operation="render"))
    projection_losses: list[_ProjectionLoss] = []
    validation_plans: list[ConversionPlan] = []
    render_plans: list[ConversionPlan] = []
    for index in reversed(range(len(versions))):
        if index < len(transitions):
            edge = transitions[index]
            children, upgrade = _edge_steps(
                family, edge, nested, decorator_nested, operation="validate", ordinal=index
            )
            validation_route = (
                *(child.transition for child in children),
                upgrade,
                *validation_route,
            )
            children, downgrade = _edge_steps(
                family, edge, nested, decorator_nested, operation="render", ordinal=index
            )
            render_route.extend(children, downgrade)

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
                tuple(render_route.steps),
                projections=_render_projections(
                    versions[-1],
                    versions[index],
                    version_descriptions[index],
                    implicit_downgrade=render_route.implicit,
                    explicit_body=family.versions[index].wire_model,
                ),
                target_index=index,
            )
        )
        # A parent can reach this label from either direction. Record only
        # losses at the wire boundary, independently of the transitions.
        if versions[index].projection.removed_fields or any(
            child.loss == "declared" for _, child in render_route.projected.values()
        ):
            projection_losses.append("declared")
        elif render_route.projected or (
            versions[index].wire_model_kind == "explicit" and _drops_fields(render_plans[-1])
        ):
            projection_losses.append("inferred")
        else:
            projection_losses.append(None)
    return _PlanningCatalog(
        inventory=inventory,
        validation_plans=tuple(reversed(validation_plans)),
        render_plans=tuple(reversed(render_plans)),
        projection_losses=tuple(reversed(projection_losses)),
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
) -> tuple[tuple[_NestedStep, ...], PlanStep]:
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
    children = (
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
    )
    return (
        children,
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
) -> tuple[ProjectionDescription, ...]:
    """Include implicit field loss in render plans without inventing declared patches."""
    if explicit_body is None:
        return description.projections
    if not implicit_downgrade:
        # A custom downgrade can encode multiple current fields in a single target field.
        return ()
    if not _uses_standard_wire_processing(explicit_body, target.model):
        return ()

    # A computed property can expose an excluded field. Compare resolved
    # output names without running application code.
    outputs = {
        field.alias if field.alias is not None else name
        for name, field in explicit_body.model_computed_fields.items()
    }
    restored = outputs | {
        name
        for name, field in current.model.model_fields.items()
        if field.serialization_alias in outputs
    }

    # Canonical input uses Python names. An explicit body can also consume those
    # names through validation aliases, including choices and nested paths.
    represented: set[str] = set()
    excluded: set[str] = set()
    for name, field in target.model.model_fields.items():
        inputs = {name}
        for path in _alias_paths(field.validation_alias, fallback=field.alias):
            if path and isinstance(path[0], str):
                inputs.add(path[0])
        if (
            field.exclude is True
            and inputs.isdisjoint(restored)
            and field.serialization_alias not in outputs
        ):
            excluded.update(inputs)
        else:
            represented.update(inputs)

    # Allowed extras survive output and forbidden extras fail validation.
    ignores_extras = explicit_body.model_config.get("extra") not in ("allow", "forbid")

    # The generated current wire model already omits application-only fields,
    # including conditional exclusions.
    return tuple(
        ProjectionDescription(
            kind="removed",
            current_field=name,
            historical_field=None,
            has_default=False,
        )
        for name in current.model.model_fields
        if name not in represented and (ignores_extras or name in excluded)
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


def _drops_fields(plan: ConversionPlan) -> bool:
    return any(step.kind == "projection" and step.semantics == "lossy" for step in plan.steps)


def _child_projection_loss(
    route: _CompiledNestedFamily | _CompiledDecoratorNestedFamily,
    child: _CompiledFamily,
    target: str,
    first_parent_index: int,
) -> _ProjectionLoss:
    index = child.index(target)
    loss = child.catalog.projection_losses[index]
    if loss != "inferred" or isinstance(route, _CompiledDecoratorNestedFamily):
        # Decorator routes use matching labels. A declared removal always
        # applies at its target, even if callbacks ran along the way.
        return loss

    # A child can go past the target and return via a custom transition
    # that repacks a field into another key. Inference for an explicit
    # body requires implicit transitions over the entire visited interval.
    first = min(child.index(label) for _, label in route.versions[first_parent_index:])
    if first == index:
        return loss
    if any(edge.downgrade_kind != "implicit_identity" for edge in child.transitions[first:index]):
        return None
    if _drops_fields(child.catalog.render_plans[index]) or any(
        _child_projection_loss(
            nested, nested.family._compiled_family(), nested.child_label(target), first
        )
        for nested in child.nested
    ):
        return loss
    return None


def _nested_step(
    family: SchemaFamily[Any],
    declarations: tuple[_CompiledNestedFamily | _CompiledDecoratorNestedFamily, ...],
    *,
    operation: Literal["validate", "render"],
    source_version: str,
    target_version: str,
    path: tuple[str, ...],
    ordinal: int,
    identity_details: tuple[str, ...],
) -> _NestedStep:
    children = tuple(declaration.family._compiled_family() for declaration in declarations)
    first = children[0]
    direction: Literal["upgrade", "downgrade"] = (
        "upgrade" if first.index(source_version) < first.index(target_version) else "downgrade"
    )
    semantics = _aggregate_semantics(
        tuple(
            _nested_route_semantics(
                child,
                operation=operation,
                source_version=source_version,
                target_version=target_version,
            )
            for child in children
        )
    )

    def build(value: StepSemantics) -> PlanStep:
        return _step(
            family,
            operation=operation,
            direction=direction,
            kind="nested",
            source_version=source_version,
            target_version=target_version,
            schema_path=_schema_path(path),
            semantics=value,
            ordinal=ordinal,
            identity_details=identity_details,
            conditional=True,
        )

    transition = build(semantics)
    loss: _ProjectionLoss = None
    if operation == "render":
        for route, child in zip(declarations, children, strict=True):
            loss = _child_projection_loss(route, child, target_version, ordinal) or loss
            if loss == "declared":
                break
    projected = transition
    if loss is not None and semantics not in ("lossy", "unavailable"):
        projected = build("lossy")
    return _NestedStep(transition, projected, loss)


def _nested_steps(
    family: SchemaFamily[Any],
    nested: tuple[_CompiledNestedFamily, ...],
    *,
    operation: Literal["validate", "render"],
    parent_source_version: str,
    parent_target_version: str,
    edge_ordinal: int,
) -> tuple[_NestedStep, ...]:
    steps: list[_NestedStep] = []
    for nested_ordinal, declaration in enumerate(nested):
        source_version = declaration.child_label(parent_source_version)
        target_version = declaration.child_label(parent_target_version)
        if source_version == target_version:
            continue
        child = declaration.family
        steps.append(
            _nested_step(
                family,
                (declaration,),
                operation=operation,
                source_version=source_version,
                target_version=target_version,
                path=declaration.path,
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
) -> tuple[_NestedStep, ...]:
    steps: list[_NestedStep] = []
    for site_ordinal, declarations in enumerate(_decorator_nested_sites(nested)):
        first = declarations[0]
        identity = tuple(
            component
            for declaration in declarations
            for component in (
                "branch",
                *declaration.identity,
            )
        )
        steps.append(
            _nested_step(
                family,
                declarations,
                operation=operation,
                source_version=first.child_label(parent_source_version),
                target_version=first.child_label(parent_target_version),
                path=first.path,
                ordinal=edge_ordinal,
                identity_details=(
                    "decorator",
                    parent_source_version,
                    parent_target_version,
                    str(site_ordinal),
                    *identity,
                    "conditional",
                ),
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
    operation: Literal["validate", "render"],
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
                    operation=operation,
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
                    operation=operation,
                    parent_source_version=transition.target,
                    parent_target_version=transition.source,
                )
            )
            risks.append(transition.downgrade_semantics)
        # Keep the documented child downgrade description on validation.
        # Render steps account for projections only at the final wire boundary.
        if operation == "validate" and _drops_fields(compiled.catalog.render_plans[target_index]):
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
    operation: Literal["validate", "render"],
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
            operation=operation,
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
                    operation=operation,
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
