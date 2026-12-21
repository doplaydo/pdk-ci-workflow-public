"""Pre-commit hook: validate how a kit registers its technology and cells.

The v2 generation of the core registers everything through a `Pdk(...)`
constructor: `name`, `cells`, `layers`, `cross_sections`, with `cells=` filled
by `get_cells()`. gdsfactory 10 removed `Pdk` and `get_active_pdk` outright, so
a kit on that core instead declares

    TECH = gf.Technology(name=..., layers=LAYER, ...)

at module level and registers cells as plain `@gf.cell` factories. Both shapes
are enforced here; which one applies is decided per package/band directory by
the kit's `[tool.gdsfactoryplus] generation` declaration.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

from hooks._utils import (
    CheckResult,
    called_name,
    find_package_dir,
    find_tech_assignments,
    find_technology_declarations,
    get_import_aliases,
    GENERATION_V2,
    GENERATION_V3,
    get_pdk_subdirs,
    kit_generation,
    package_sources,
    parse_file,
)

REQUIRED_KWARGS = {"name", "cells", "layers", "cross_sections"}
RECOMMENDED_KWARGS = {"layer_views", "layer_stack", "routing_strategies"}

# `gf.Technology` has exactly one mandatory field; the display name is optional
# but a kit without one shows up unnamed in every selection error.
TECHNOLOGY_REQUIRED_KWARGS = {"layers"}
TECHNOLOGY_RECOMMENDED_KWARGS = {"name"}

# Fields the core freezes into dotted-string policy (`Technology.routing_strategies`,
# `port_cross_sections`, `layer_transitions`): a callable value raises TypeError.
POLICY_MAP_KWARGS = ("routing_strategies", "port_cross_sections", "layer_transitions")


def _find_get_cells_vars(tree: ast.Module) -> set[str]:
    """Find variable names assigned from get_cells() calls at module level.

    Matches patterns like: _cells = get_cells(cells)
    """
    names: set[str] = set()
    for node in ast.iter_child_nodes(tree):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
            func = node.value.func
            is_get_cells = (isinstance(func, ast.Name) and func.id == "get_cells") or (
                isinstance(func, ast.Attribute) and func.attr == "get_cells"
            )
            if is_get_cells:
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        names.add(target.id)
    return names


def is_pdk_constructor(func_node: ast.expr, aliases: dict[str, str]) -> bool:
    """True for `Pdk(...)`, `gf.Pdk(...)` and imported aliases of the removed class."""
    if isinstance(func_node, ast.Name):
        resolved = aliases.get(func_node.id, func_node.id)
        return func_node.id == "Pdk" or "Pdk" in resolved
    if isinstance(func_node, ast.Attribute):
        return func_node.attr == "Pdk"
    return False


class PdkCallChecker(ast.NodeVisitor):
    """Find and validate Pdk() constructor calls."""

    def __init__(
        self,
        filepath: Path,
        aliases: dict[str, str],
        result: CheckResult,
        get_cells_vars: set[str],
    ) -> None:
        self.filepath = filepath
        self.aliases = aliases
        self.result = result
        self.found_pdk_call = False
        self._get_cells_vars = get_cells_vars

    def visit_Call(self, node: ast.Call) -> None:
        if not self._is_pdk_constructor(node.func):
            self.generic_visit(node)
            return

        self.found_pdk_call = True

        # Collect keyword argument names
        kwarg_names = {kw.arg for kw in node.keywords if kw.arg is not None}

        # Check required kwargs
        missing = REQUIRED_KWARGS - kwarg_names
        if missing:
            self.result.error(
                f"{self.filepath}:{node.lineno} Pdk() missing required kwargs: "
                f"{sorted(missing)}"
            )

        # Check recommended kwargs
        missing_rec = RECOMMENDED_KWARGS - kwarg_names
        if missing_rec:
            self.result.warn(
                f"{self.filepath}:{node.lineno} Pdk() missing recommended kwargs: "
                f"{sorted(missing_rec)}"
            )

        # Check cells= uses get_cells() pattern
        for kw in node.keywords:
            if kw.arg == "cells" and not self._is_get_cells_value(kw.value):
                self.result.warn(
                    f"{self.filepath}:{node.lineno} Pdk(cells=...) should use "
                    f"get_cells() for dynamic cell discovery"
                )

        self.generic_visit(node)

    def _is_pdk_constructor(self, func_node: ast.expr) -> bool:
        return is_pdk_constructor(func_node, self.aliases)

    def _is_get_cells_value(self, value_node: ast.expr) -> bool:
        """Check if value is get_cells() call or a variable assigned from it."""
        # Direct call: get_cells(cells)
        if isinstance(value_node, ast.Call):
            func = value_node.func
            if isinstance(func, ast.Name) and func.id == "get_cells":
                return True
            if isinstance(func, ast.Attribute) and func.attr == "get_cells":
                return True
        # Variable reference: _cells (previously assigned from get_cells)
        if isinstance(value_node, ast.Name):
            return value_node.id in self._get_cells_vars
        return False


def check_technology_call(filepath: Path, call: ast.Call, result: CheckResult) -> None:
    """Validate the kwargs of a `TECH = <Technology>(...)` declaration."""
    kwargs = {kw.arg: kw.value for kw in call.keywords if kw.arg is not None}
    where = f"{filepath}:{call.lineno}"

    for name in sorted(TECHNOLOGY_REQUIRED_KWARGS - kwargs.keys()):
        result.error(f"{where} Technology() missing required kwarg: {name}")

    for name in sorted(TECHNOLOGY_RECOMMENDED_KWARGS - kwargs.keys()):
        result.warn(f"{where} Technology() missing recommended kwarg: {name}")

    # `layers` must be a LayerMap instance: a dict literal raises TypeError.
    layers = kwargs.get("layers")
    if isinstance(layers, ast.Dict):
        result.error(
            f"{where} Technology(layers=...) is a dict literal; pass the kit's "
            f"LayerMap (layers=LAYER) - Technology rejects anything else"
        )

    # Policy fields are frozen to dotted strings; a callable raises TypeError.
    for kw in call.keywords:
        if kw.arg not in POLICY_MAP_KWARGS or not isinstance(kw.value, ast.Dict):
            continue
        for value in kw.value.values:
            if isinstance(value, ast.Lambda):
                result.error(
                    f"{where} Technology({kw.arg}=...) holds a lambda; the core "
                    f"stores dotted-string policy names, and a callable raises "
                    f"TypeError. Name the factory instead."
                )
            elif isinstance(value, ast.Call):
                result.warn(
                    f"{where} Technology({kw.arg}=...) holds a call result; the "
                    f"core stores dotted-string policy names - use a string."
                )


def check_v3_kit(subdir: Path, result: CheckResult) -> None:
    """Validate the v3 shape: one `TECH = gf.Technology(...)`, no `Pdk()`."""
    found_tech = False

    for filepath in package_sources(subdir):
        tree = parse_file(filepath)
        if tree is None:
            continue

        for call in find_technology_declarations(tree):
            found_tech = True
            check_technology_call(filepath, call, result)

        aliases = get_import_aliases(tree)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if is_pdk_constructor(node.func, aliases):
                result.error(
                    f"{filepath}:{node.lineno} Pdk() does not exist on the v3 core "
                    f"(gdsfactory 10); declare TECH = gf.Technology(...) instead"
                )
            elif called_name(node.func) == "get_active_pdk":
                result.error(
                    f"{filepath}:{node.lineno} get_active_pdk() does not exist on the "
                    f"v3 core; the technology is selected by project context "
                    f"(TECH in this package)"
                )

    if not found_tech:
        result.error(
            f"{subdir}: no module-level TECH = gf.Technology(...) declaration found"
        )


def main() -> int:
    result = CheckResult("check-pdk-object")

    pkg_dir = find_package_dir()
    if pkg_dir is None:
        result.warn("Could not find package directory — skipping.")
        return result.report()

    subdirs = get_pdk_subdirs(pkg_dir)

    found_any_pdk = False
    binds_tech = False
    generation = kit_generation()
    for subdir in subdirs:
        if generation == GENERATION_V3:
            check_v3_kit(subdir, result)
            continue

        for filepath in package_sources(subdir):
            tree = parse_file(filepath)
            if tree is None:
                continue

            aliases = get_import_aliases(tree)
            get_cells_vars = _find_get_cells_vars(tree)
            checker = PdkCallChecker(filepath, aliases, result, get_cells_vars)
            checker.visit(tree)
            if checker.found_pdk_call:
                found_any_pdk = True
            if find_tech_assignments(tree):
                binds_tech = True

    # A v3 band has no Pdk() by design; only the v2 shape needs one.
    if generation == GENERATION_V2 and not found_any_pdk:
        message = "No Pdk() constructor call found in any package file"
        if binds_tech:
            message += (
                " - this tree binds TECH, which is the v3 shape: a v3 kit "
                "declares TECH = gf.Technology(...) and no Pdk()"
            )
        result.error(message)

    return result.report()


if __name__ == "__main__":
    sys.exit(main())
