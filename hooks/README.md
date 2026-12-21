# hooks/

Pre-commit hook scripts for PDK template compliance. These are referenced by `.pre-commit-hooks.yaml` at the repository root and executed by the [pre-commit](https://pre-commit.com/) framework when consuming repos point to this repository in their `.pre-commit-config.yaml`.

Each hook is a self-contained Python script that validates some aspect of a PDK repository's structure and configuration. Hooks use **errors** for required items (fail the hook) and **warnings** for recommended items (print but pass).

## Available Hooks (16)

### Project Structure

| Hook ID | Source | What it checks |
|---------|--------|---------------|
| `check-required-files` | `check_required_files.py` | README.md, CHANGELOG.md, LICENSE, Makefile, pyproject.toml, .gitignore, .pre-commit-config.yaml, tests/ directory, test workflow; auto-creates missing `__init__.py` in `*--sample-projects/*/*/samples/` |
| `check-pyproject-sections` | `check_pyproject_sections.py` | 11 sub-checks: build-system, project fields, optional deps (dev/docs), ruff config, ruff per-file-ignores, codespell, pytest, package-data, tbump, mypy, towncrier |
| `check-package-init` | `check_package_init.py` | Top-level `__init__.py` defines `__version__` as string literal and `__all__` for public API |
| `check-version-sync` | `check_version_sync.py` | Version consistency across pyproject.toml `[project].version`, `[tool.tbump.version].current`, `__init__.py __version__`, and README.md pip install line |

### Cells & Technology

| Hook ID | Source | What it checks |
|---------|--------|---------------|
| `check-cells-structure` | `check_cells_structure.py` | `@gf.cell` decorators on component functions, Google-style docstrings with `Args:` section, `cells/__init__.py` re-exports all cell modules |
| `check-tech-structure` | `check_tech_structure.py` | **v2**: `tech.py` defines LAYER, LAYER_STACK, LAYER_VIEWS, cross_sections (required) and routing_strategies (recommended). **v3** (gdsfactory 10, declared with `[tool.gdsfactoryplus] generation = 3`): one module-level `TECH = gf.Technology(...)`; the v2 object names are not required, and a `TECH` bound to anything else is reported. Cross-checks with layers.yaml if present |
| `check-pdk-object` | `check_pdk_object.py` | **v2** (the default when nothing is declared): `Pdk()` called with required kwargs (name, cells, layers, cross_sections), recommended kwargs (layer_views, layer_stack, routing_strategies), and `cells=` uses `get_cells()`. **v3**: `TECH = gf.Technology(...)` with a LayerMap `layers=`, no `Pdk()`, no `get_active_pdk()`, and no callable in a frozen policy field |
| `check-no-raw-layers` | `check_no_raw_layers.py` | Flags `(int, int)` tuples in cell files that should use `LAYER.XXX` constants; skips tech.py, layers.py, function defaults, and class attributes |
| `check-no-main-in-cells` | `check_no_main_in_cells.py` | Flags `if __name__ == "__main__"` blocks in cell files |

### Infrastructure

| Hook ID | Source | What it checks |
|---------|--------|---------------|
| `check-test-structure` | `check_test_structure.py` | `tests/` directory exists with test files, GDS reference directories, `difftest()` calls, and `data_regression` usage |
| `check-makefile-targets` | `check_makefile_targets.py` | Required targets: install, test. Recommended: docs, build, test-force, update-pre, dev. Content checks: uv sync in install, pytest in test. Auto-fix: rewrites `dev` target's stale pre-commit-config fetch to `curl` against the public repo (exit 1; re-run exits 0) |
| `check-workflows` | `check_workflows.py` | `.github/workflows/` has test_code.yml (or test.yml) with pre-commit job and test job |
| `check-precommit-config` | `check_precommit_config.py` | `.pre-commit-config.yaml` includes required hooks (end-of-file-fixer, trailing-whitespace, ruff or ruff-lint, ruff-format, pydocstyle) and recommended hooks (nbstripout, codespell) |
| `check-template-drift` | `check_template_drift.py` | Enforces `.github/dependabot.yml` and `.github/workflows/*.yml` thin callers match upstream `templates/`. Ruff-style auto-fix: missing or drifted files are rewritten from the canonical template, exit 1; re-run exits 0. Conditionally enforces `sample-projects-editable.yml` and `sample-projects-released.yml` only in repos containing a `*--sample-projects/` directory. Deletes deprecated templates (listed in `DEPRECATED_TEMPLATES`) if still present. No-ops inside pdk-ci-workflow itself. |
| `check-hook-freshness` | `check_hook_freshness.py` | Detects a stale local pre-commit cache: compares the commit the installed hook checkout was cloned from (via the `.git` directory pre-commit leaves alongside the installed venv) against the current tip of this hook repo's `main`, and fails with instructions to run `pre-commit clean` if they differ. Warns instead of failing when offline or the check can't be determined. No-ops inside pdk-ci-workflow itself. |
| `check-uv-lock-tracked` | `check_uv_lock_tracked.py` | For repos that use uv (Makefile `install` target invokes `uv`, `[tool.uv]` in pyproject.toml, or `uv.lock` already present), `uv.lock` exists and is tracked by git (not gitignored, not simply un-added). Fails if missing, or present but untracked. No-ops for non-uv repos and inside pdk-ci-workflow itself. |
| `check-no-new-changelog-fragments` | `check_no_new_changelog_fragments.py` | Rejects new paths in the root `.changelog.d/`, including renames/copies into it. Allows the exact changelog template and pre-existing paths. Checks the staged index against the default-branch merge base where available; CI compares with the event base. Use PR titles and labels for generated release notes. |
| `check-uv-lock-sync` | `check_uv_lock_sync.py` | Runs `uv lock --check` to verify `uv.lock` still matches `pyproject.toml`. Catches dependency edits committed without re-running `uv lock` — `uv sync` re-locks silently, so the drift otherwise surfaces only when an unrelated PR regenerates the lock. Warns instead of failing when uv can't be run. No-ops when `uv.lock` is absent and inside pdk-ci-workflow itself. |
| `check-zensical-nav` | `check_zensical_nav.py` | Every `nav` entry in `zensical.toml` (root or `docs/`) resolves to a page in `docs_dir`, or to one the repo generates at build time: a tracked file with the same stem (notebook source), the stem spelled out in a Makefile/generator script, or a prefix followed by a template placeholder (`f"models_{band}.md"`). Zensical renders a missing nav target as a 404 link without failing the build, even with `--strict`. Errs towards passing. No-ops without a `zensical.toml`. |

### Multi-band

| Hook ID | Source | What it checks |
|---------|--------|---------------|
| `check-multi-band` | `check_multi_band.py` | For multi-band PDKs (2+ band directories): consistent module sets per band (cells, tech, models), corresponding test files, shared layers at package root. Silently passes for single-band PDKs. |

## Sample-project template migration

`CONDITIONAL_TEMPLATES` in `check_template_drift.py` deploys
`.github/workflows/sample-projects-editable.yml` and
`.github/workflows/sample-projects-released.yml` when a root `*--sample-projects`
directory exists. It does not deploy them into repos without sample directories.
`DEPRECATED_TEMPLATES` removes the old `sample-projects.yml` and
`sample-project-upload.yml` callers even if sample directories are absent.
Creation, rewriting, or deletion exits 1; a second clean run exits 0.

The maintainer must re-sync every PDK repo immediately after merge because
old callers reference deleted reusable workflows and fail with “workflow not
found” until refreshed. Do not inline CI into callers to work around this.
The editable caller retains job id `test-sample-projects` without `name:` so
the release gate sees `test-sample-projects / test / Test <dir>`; released uses
job id `released` and a separate, non-merge-blocking check. Both callers inherit
Python-cell tests and the single **Build all shipped schematics** step from the
shared per-project job. Schematic coverage changes require no extra conditional
template or standalone workflow: update the reusable suite and helper. Failed
builds, empty geometry, or incomplete schematic results block that project's
passed-test evidence in either PDK mode. See the
[suite contract](../.github/workflows/README.md#sample-project-contract).

The public package ships resolved public callers: both forward only the API
key, neither enables upload or forwards a mirror token. The private central
service handles eligible public artifacts without giving public jobs its
admin key. Local caller customizations are overwritten, not preserved.

## Shared Utilities (`_utils.py`)

All hooks share common infrastructure from `_utils.py`:

- **`CheckResult`** - Accumulates errors and warnings, prints a summary, and returns 0 (pass) or 1 (fail)
- **`load_toml()`** / **`load_yaml()`** - Parse pyproject.toml and YAML files with error handling
- **`find_package_dir()`** - Discovers the PDK package directory from pyproject.toml configuration or directory scanning
- **`find_band_dirs()`** - Locates band subdirectories in multi-band PDKs (subdirs with `__init__.py` + `cells/` or `tech.py`)
- **`find_cell_files()`** - Discovers all Python cell files in `cells/` directories
- **`get_pdk_subdirs()`** - Returns band directories for multi-band PDKs, or `[pkg_dir]` for flat PDKs
- **AST helpers** - `parse_file()`, `find_assignments()`, `get_assigned_string()`, `has_if_name_main()`, `get_import_aliases()`, `is_gf_cell_decorator()`, `returns_component()`, `has_google_args_section()`

## Hook Design Pattern

Every hook follows the same structure:

```python
"""Pre-commit hook: <description>."""
from __future__ import annotations
import sys
from hooks._utils import CheckResult

def main() -> int:
    result = CheckResult("hook-name")
    # ... validation logic ...
    result.error("Something required is missing")    # Hard failure
    result.warn("Something recommended is missing")  # Printed but passes
    return result.report()

if __name__ == "__main__":
    sys.exit(main())
```

- Entry points are registered in `pyproject.toml` under `[project.scripts]`
- Hook metadata is registered in `.pre-commit-hooks.yaml` at repo root
- All hooks use `always_run: true` and `pass_filenames: false` (repo-level structural checks)

## Adding a New Hook

1. Create `hooks/check_<name>.py` following the pattern above
2. Add an entry point to `pyproject.toml`:
   ```toml
   check_<name> = "hooks.check_<name>:main"
   ```
3. Register in `.pre-commit-hooks.yaml`:
   ```yaml
   - id: check-<name>
     name: <Human-readable name>
     entry: check_<name>
     language: python
     always_run: true
     pass_filenames: false
     description: >
       <What it checks>
   ```
4. Add the hook ID to `templates/.pre-commit-config.yaml`
5. Test locally:
   ```bash
   pre-commit try-repo . check-<name> --verbose --all-files
   ```
