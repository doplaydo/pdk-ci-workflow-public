"""Pre-commit hook: validate the kit's technology declaration.

Two generations are enforced, decided per package/band directory by
the kit's `[tool.gdsfactoryplus] generation` declaration:

- **v2** (`Pdk(...)`): `tech.py` defines `LAYER`, `LAYER_STACK`, `LAYER_VIEWS`
  and `cross_sections`; `routing_strategies` is recommended.
- **v3** (`TECH = gf.Technology(...)`, gdsfactory 10): the technology is one
  frozen declaration. `TECH` carries the layer map, and layer views, the layer
  stack and cross-sections are separate declarations (`@gf.xsection`) rather
  than fields of `tech.py`. The hook therefore requires the declaration, not
  the v2 object names, and reports what the core would reject.
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

from hooks._utils import (
    CheckResult,
    called_name,
    find_package_dir,
    find_tech_assignments,
    find_technology_declarations,
    GENERATION_V3,
    get_pdk_subdirs,
    is_technology_call,
    kit_generation,
    package_sources,
    parse_file,
)

REQUIRED_NAMES = {"LAYER", "LAYER_STACK", "LAYER_VIEWS", "cross_sections"}
RECOMMENDED_NAMES = {"routing_strategies"}

# The v3 generation keeps the same split (layer map in layers.py, technology in
# tech.py) but the core requires neither of these names, so they are advice.
# There is deliberately no `cross_sections` entry for tech.py: on this core a
# cross-section is an `@gf.xsection` declaration and the store is the registry,
# so a kit-side dict of them is a container with nothing to enumerate.
V3_RECOMMENDED = {
    "layers.py": ["LAYER", "LAYER_STACK"],
}


def collect_defined_names(tree: ast.Module) -> dict[str, int]:
    """Collect all names defined or imported at module level, with line numbers."""
    found: dict[str, int] = {}

    for node in ast.iter_child_nodes(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    found[target.id] = node.lineno
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            found[node.target.id] = node.lineno
        elif isinstance(node, ast.ClassDef):
            found[node.name] = node.lineno
        elif isinstance(node, ast.FunctionDef):
            found[node.name] = node.lineno
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                if alias.name == "*":
                    continue
                name = alias.asname or alias.name
                found[name] = node.lineno

    return found


def check_tech_file(tech_path: Path, result: CheckResult) -> None:
    """Validate a single tech.py file."""
    tree = parse_file(tech_path)
    if tree is None:
        result.error(f"{tech_path}: could not parse (syntax error)")
        return

    defined = collect_defined_names(tree)

    for name in REQUIRED_NAMES:
        if name not in defined:
            result.error(f"{tech_path}: required definition '{name}' not found")

    for name in RECOMMENDED_NAMES:
        if name not in defined:
            result.warn(f"{tech_path}: recommended definition '{name}' not found")


def check_v3_band(subdir: Path, tech_path: Path, result: CheckResult) -> None:
    """Validate the v3 shape of one package or band directory."""
    declarations: list[tuple[Path, ast.Module]] = []
    for path in package_sources(subdir):
        tree = parse_file(path)
        if tree is None:
            continue
        if find_technology_declarations(tree):
            declarations.append((path, tree))

    if not declarations:
        result.error(
            f"{subdir}: no module-level TECH = gf.Technology(...) declaration found"
        )

    # Trap that costs hours: the name `TECH` bound to something else (a constants
    # object). The core reads a module-level TECH from the kit's modules and
    # raises "TECH must be a gf.Technology". Checked in every module, because the
    # core resolves whichever one binds it.
    for path in package_sources(subdir):
        tree = parse_file(path)
        if tree is None:
            continue
        for node in find_tech_assignments(tree):
            value = getattr(node, "value", None)
            if value is None or is_technology_call(value):
                continue
            if isinstance(value, ast.Call):
                bound_to = called_name(value.func) or "a call"
            elif isinstance(value, ast.Name):
                bound_to = value.id
            else:
                bound_to = type(value).__name__
            result.error(
                f"{path}:{node.lineno} TECH is bound to {bound_to}, which "
                f"the core rejects (\"TECH must be a gf.Technology\"). Name "
                f"constants something else and declare TECH = gf.Technology(...)"
            )

    # `tech.py` is the declaration site by convention; every v3 kit ships one.
    if not tech_path.exists():
        result.error(f"{subdir}: tech.py not found")
    elif parse_file(tech_path) is None:
        result.error(f"{tech_path}: could not parse (syntax error)")

    # Convention, not a core requirement: warn when the split is unidiomatic.
    for filename, names in V3_RECOMMENDED.items():
        path = subdir / filename
        if not path.exists():
            continue
        tree = parse_file(path)
        if tree is None:
            continue
        defined = collect_defined_names(tree)
        for name in names:
            if name not in defined:
                result.warn(f"{path}: recommended definition '{name}' not found")

    check_layers_consistency(subdir, result)


def check_layers_consistency(pkg_dir: Path, result: CheckResult) -> None:
    """Cross-check layers.yaml with the layer map declared in code."""
    yaml_path = None
    for candidate in [pkg_dir / "layers.yaml", pkg_dir / "layers.yml"]:
        if candidate.exists():
            yaml_path = candidate
            break

    if yaml_path is None:
        return

    # Parse layer names from YAML (top-level keys)
    yaml_layers: set[str] = set()
    content = yaml_path.read_text()
    for line in content.split("\n"):
        m = re.match(r"^(\w+)\s*:", line)
        if m:
            yaml_layers.add(m.group(1))

    # Parse the layer names from layers.py or tech.py
    code_layers: set[str] = set()
    for src_name in ["layers.py", "tech.py"]:
        src_path = pkg_dir / src_name
        if not src_path.exists():
            continue
        tree = parse_file(src_path)
        if tree is None:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and "LAYER" in node.name.upper():
                for item in node.body:
                    if isinstance(item, ast.AnnAssign) and isinstance(
                        item.target, ast.Name
                    ):
                        code_layers.add(item.target.id)
                    elif isinstance(item, ast.Assign):
                        for t in item.targets:
                            if isinstance(t, ast.Name):
                                code_layers.add(t.id)
        if not code_layers:
            code_layers = _layer_map_names(tree)

    if not code_layers:
        return

    only_in_code = code_layers - yaml_layers
    only_in_yaml = yaml_layers - code_layers

    if only_in_code:
        result.warn(
            f"{yaml_path.parent}: layers in code but not in layers.yaml: "
            f"{sorted(only_in_code)}"
        )
    if only_in_yaml:
        result.warn(
            f"{yaml_path.parent}: layers in layers.yaml but not in code: "
            f"{sorted(only_in_yaml)}"
        )


def _layer_map_names(tree: ast.Module) -> set[str]:
    """Layer names of the module-level `LAYER = <LayerMap>(...)` binding.

    The v3 generation builds the map by construction (as in
    `LAYER = LayerMap(__name__, WG_COR=(37, 4))`, positional module name first)
    rather than as a class, so the yaml cross-check reads its keyword names.
    Only the `LAYER` binding counts: a helper or a second `LayerMap(...)` call
    elsewhere in the module is not the kit's layer map.
    """
    names: set[str] = set()
    for node in ast.iter_child_nodes(tree):
        if isinstance(node, ast.Assign):
            targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
            value = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            targets = [node.target.id]
            value = node.value
        else:
            continue
        if "LAYER" in targets and isinstance(value, ast.Call):
            if called_name(value.func).endswith("LayerMap"):
                names |= {kw.arg for kw in value.keywords if kw.arg is not None}
    return names


def main() -> int:
    result = CheckResult("check-tech-structure")

    pkg_dir = find_package_dir()
    if pkg_dir is None:
        result.warn("Could not find package directory — skipping.")
        return result.report()

    subdirs = get_pdk_subdirs(pkg_dir)
    generation = kit_generation()

    for subdir in subdirs:
        tech_path = subdir / "tech.py"
        if generation == GENERATION_V3:
            check_v3_band(subdir, tech_path, result)
            continue
        if not tech_path.exists():
            result.error(f"{subdir}: tech.py not found")
            continue
        check_tech_file(tech_path, result)
        check_layers_consistency(subdir, result)

    return result.report()


if __name__ == "__main__":
    sys.exit(main())
