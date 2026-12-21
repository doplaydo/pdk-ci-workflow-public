"""Build a cell and write it to build/gds/<cell_name>.gds.

When cell_name is "all_cells", use the PDK's registered factory or a matching
all_cells.py in the checkout. If neither exists, pack the PDK-owned cells that
can be instantiated with default arguments into a single GDS.
Cells from installed packages (site-packages / .venv), cells located
under a ``samples/`` directory (demo/tapeout cells that reuse BB cells
and would cause cellname collisions), cells whose names start with "_",
and cells that require positional arguments are excluded from the generic pack.

In the generic pack, use ``--skip cell1 cell2 ...`` to skip cells by name or
glob pattern (e.g. ``--skip "TEMPLATE_*"`` skips all cells starting
with ``TEMPLATE_``).

The generic pack places cells 100 um apart. A PDK whose DRC deck has
longer-range spacing rules between separate cells (for example a 1000 um
dicing-channel spacing) can raise this in its pyproject.toml, so the pack
does not create violations between unrelated cells::

    [tool.pdk-ci-workflow.drc]
    pack_spacing = 1000

``--spacing`` overrides the setting.
"""

import argparse
import fnmatch
import importlib.util
import inspect
import math
import os
import sys
import tomllib
from pathlib import Path

from gdsfactoryplus import get_pdk

DEFAULT_PACK_SPACING = 100.0


def project_pdk_name(directory: Path) -> str | None:
    """Read the PDK variant from the nearest project configuration."""
    for parent in (directory, *directory.parents):
        pyproject = parent / "pyproject.toml"
        if pyproject.is_file():
            config = tomllib.loads(pyproject.read_text(encoding="utf-8"))
            gfp = config.get("tool", {}).get("gdsfactoryplus", {})
            return gfp.get("pdk", {}).get("name")
    return None


def load_cell_module(path: Path):
    """Load the factory in its package so relative imports work."""
    import_root = path.parent
    module_parts = [path.stem]
    while (import_root / "__init__.py").is_file():
        module_parts.insert(0, import_root.name)
        import_root = import_root.parent

    # Keep the import root available for imports made when the factory is called.
    sys.path.insert(0, str(import_root))
    if len(module_parts) > 1:
        return importlib.import_module(".".join(module_parts))

    spec = importlib.util.spec_from_file_location(path.stem, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load cell module from {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def find_project_all_cells(project: Path):
    """Find a checkout factory for the same configured PDK variant."""
    pdk_name = project_pdk_name(project)
    ignored_dirs = {
        "__pycache__",
        "build",
        "dist",
        "node_modules",
        "site-packages",
        "tests",
    }
    sources = []
    for directory, subdirs, files in os.walk(project):
        subdirs[:] = [
            name
            for name in subdirs
            if not name.startswith(".") and name not in ignored_dirs
        ]
        if "all_cells.py" in files:
            sources.append(Path(directory) / "all_cells.py")

    # Prefer a factory in the active PDK package over a sample project copy.
    package = Path(*(pdk_name or "").split("."))

    def source_priority(path: Path):
        relative = path.relative_to(project)
        in_package = relative.is_relative_to(package) or relative.is_relative_to(
            Path("src") / package
        )
        return not in_package, len(relative.parts), relative

    for source in sorted(sources, key=source_priority):
        if project_pdk_name(source.parent) not in (None, pdk_name):
            continue
        module = load_cell_module(source)
        factory = getattr(module, "all_cells", None)
        if callable(factory):
            print(f"Using all_cells factory from {source.relative_to(project)}")
            return factory
    return None


def is_valid_spacing(value: object) -> bool:
    """Return True for a finite, positive int or float (bool excluded)."""
    return (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value > 0
    )


def configured_pack_spacing(start: Path) -> float:
    """Return [tool.pdk-ci-workflow.drc] pack_spacing from the nearest pyproject.toml.

    Falls back to DEFAULT_PACK_SPACING when the nearest pyproject.toml has no
    such setting. Exits on a value that is not a finite positive number.
    """
    for directory in (start, *start.parents):
        pyproject = directory / "pyproject.toml"
        if pyproject.is_file():
            config = tomllib.loads(pyproject.read_text(encoding="utf-8"))
            value = (
                config.get("tool", {})
                .get("pdk-ci-workflow", {})
                .get("drc", {})
                .get("pack_spacing", DEFAULT_PACK_SPACING)
            )
            if not is_valid_spacing(value):
                sys.exit(
                    f"Error: [tool.pdk-ci-workflow.drc] pack_spacing in {pyproject} "
                    f"must be a finite positive number, got {value!r}"
                )
            return float(value)
    return DEFAULT_PACK_SPACING


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("cell_name", help="Cell to build, or 'all_cells'")
parser.add_argument(
    "--skip",
    nargs="*",
    default=[],
    help="Cell names to skip in the generic all_cells pack",
)
parser.add_argument(
    "--spacing",
    type=float,
    default=None,
    help="Spacing between cells in the generic all_cells pack, in um (default: "
    "[tool.pdk-ci-workflow.drc] pack_spacing, else 100)",
)
args = parser.parse_args()

cell_name = args.cell_name
skip_cells = set(args.skip)

# Resolve and validate the pack spacing before the slow step of building
# every cell, so a bad setting fails fast.
if cell_name == "all_cells":
    if args.spacing is not None:
        if not is_valid_spacing(args.spacing):
            sys.exit(
                f"Error: --spacing must be a finite positive number, got {args.spacing}"
            )
        spacing = args.spacing
    else:
        spacing = configured_pack_spacing(Path.cwd())

Path("build/gds").mkdir(parents=True, exist_ok=True)
pdk = get_pdk()

all_cells_factory = None
if cell_name == "all_cells":
    all_cells_factory = pdk.cells.get("all_cells") or pdk.cells.get("_all_cells")
    if all_cells_factory is None:
        all_cells_factory = find_project_all_cells(Path.cwd())
    else:
        print("Using the registered PDK all_cells factory")

if all_cells_factory is not None:
    if skip_cells or spacing != DEFAULT_PACK_SPACING:
        print(
            "The PDK factory controls cell selection and spacing. Generic pack options do not apply."
        )
    all_cells_factory().write_gds(f"build/gds/{cell_name}.gds")
elif cell_name == "all_cells":
    import gdsfactory as gf

    components = []
    for name, func in sorted(pdk.cells.items()):
        if any(fnmatch.fnmatchcase(name, pat) for pat in skip_cells):
            print(f"Skipping {name}: matches --skip pattern")
            continue

        if name.startswith("_"):
            print(f"Skipping {name}: starts with '_'")
            continue

        # Skip cells from installed packages (not PDK-owned)
        try:
            src = inspect.getfile(inspect.unwrap(func))
        except TypeError:
            continue
        if ".venv" in src or "site-packages" in src:
            continue

        # Skip demo/tapeout cells under a samples/ directory: they reuse BB
        # cells already registered as top-level PDK cells, which would cause
        # cellname collisions when packed together.
        if "/samples/" in src or src.endswith("/samples"):
            print(f"Skipping {name}: in samples/")
            continue

        # Skip cells that require positional arguments
        sig = inspect.signature(func)
        required = [
            p
            for p in sig.parameters.values()
            if p.default is inspect.Parameter.empty
            and p.kind not in (p.VAR_POSITIONAL, p.VAR_KEYWORD)
        ]
        if required:
            print(f"Skipping {name}: requires arguments {[p.name for p in required]}")
            continue

        try:
            components.append(func())
        except Exception as e:  # noqa: BLE001
            print(f"Error instantiating cell {name}: {e}")

    if spacing != DEFAULT_PACK_SPACING:
        print(f"Packing all_cells with spacing {spacing:g} um")

    if components:
        c = gf.pack(components, spacing=spacing)[0]
        c.name = "all_cells"
    else:
        c = gf.Component("all_cells")

    try:
        c.write_gds(f"build/gds/{cell_name}.gds")
    except RuntimeError as e:
        # This string is raised by kfactory's `KCell.write` path in
        # `src/kfactory/kcell.py`, where it delegates to
        # `self._base.kdb_cell.write(...)` for the actual save.
        if "more than one cell" not in str(e):
            raise
        print(f"Warning: {e}")
        print("Flattening to resolve duplicate subcell names...")
        c.flatten()
        c.write_gds(f"build/gds/{cell_name}.gds")
else:
    candidate_names = [cell_name, f"_{cell_name}"]
    cell_func = None

    for candidate_name in candidate_names:
        cell_func = pdk.cells.get(candidate_name)
        if cell_func:
            break

    if cell_func is None:
        # Cell not auto-discovered (e.g. nested in a samples/ subpackage or a
        # directory with hyphens that aren't valid Python identifiers).
        for py_file in sorted(Path(".").rglob(f"{cell_name}.py")):
            spec = importlib.util.spec_from_file_location(cell_name, py_file)
            if spec is None or spec.loader is None:
                continue
            try:
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
            except Exception:  # noqa: BLE001
                continue
            for candidate_name in candidate_names:
                cell_func = getattr(mod, candidate_name, None)
                if cell_func:
                    break
            if cell_func:
                break

    if cell_func is None:
        print(f"Error: cell '{cell_name}' not found", file=sys.stderr)
        sys.exit(1)

    c = cell_func()
    c.write_gds(f"build/gds/{cell_name}.gds")
