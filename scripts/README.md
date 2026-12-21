# scripts/

CLI utilities used by reusable workflows at runtime.

| Script | Used by | Description |
|--------|---------|-------------|
| `check_wheel_contents.py` | `test_code.yml`, `release.yml` via `actions/check_wheel_contents` | Inspects every built wheel without extracting or importing it. Fails on reserved reference directories or `.git` metadata anywhere in archive paths, empty builds, unreadable wheels, and Hatch `force-include`, `sources`, `shared-data`, `shared-scripts`, or `extra-metadata` mappings whose source or destination includes those directories. Required runtime assets belong in the PDK package's ordinary runtime directories. Uses Python 3.12 standard-library modules in CI. |
| `check_gdsfactoryplus_dependencies.py <path/to/pyproject.toml>` | `sample-project-test.yml` and the PDK wheel checker | Validates declared SDK requirements. Reports the TOML section containing an exact pin or direct reference and exits nonzero. The wheel checker reuses the same rules for PDK declarations and built wheel metadata. |
| `build_schematics.py` | `sample-project-test.yml` (`schematics` step) | Inventories every committed `.gsch` in the package ZIP, builds each through the editor's direct-to-GDS pipeline in an isolated process, checks recursive polygon geometry, and writes per-path results. Independent of Python factory discovery; any failed or unaccounted-for schematic blocks passed-test evidence. |
| `build_cell.py` | `drc.yml`, `sample-project-test.yml` (DRC steps) | Builds a named PDK cell and writes it to `build/gds/<cell_name>.gds`. Accepts `all_cells` to pack every default-instantiable PDK cell into one GDS, or a specific cell name with rglob fallback for cells not auto-registered in `pdk.cells`. `all_cells` packs cells 100 µm apart unless the PDK sets `[tool.pdk-ci-workflow.drc] pack_spacing` or `--spacing` is given (see `templates/README.md`, "DRC of all_cells"). |
| `drc_project.py` | `drc.yml`, `sample-project-test.yml` (DRC steps) | For gfp 2.x, prints the slug of the CI DRC project after creating it, if missing, with the portal PDK whose package names contain `--distribution` (default: root `pyproject.toml` name). Prints nothing for gfp < 2. Needs `GFP_API_KEY`; standard library only. |
| `drc_rules.py` | `drc.yml` | Resolves optional all-cells rule exclusions against the cloud deck and runs the selected rule IDs using the SDK. Reuses the resolved selection for the head and base layouts. |
| `drc_delta.py` | `drc.yml` | Compares the base and head KLayout DRC reports and writes markdown saying whether the pull request adds or reduces violations, with a per-category table of the counts that moved. Given `--base-gds`/`--head-gds`, it also attributes each marker to the `all_cells` instance whose bounding box holds it and adds one collapsed per-layout table (base, head, red/green change, categories), most added errors first (needs `klayout`; without it, categories only). Item counts match the DRC badge. A missing or unreadable report is unavailable, not zero. |
| `gds_xor_report.py` | `gds-xor.yml` | Pairs up the top cells of two revisions of a GDS file and XORs them layer by layer with KLayout. Writes one `xor/<slug>.gds` whose top cells are the old layout (`*_OLD`), the new layout (`*_NEW`), and the XOR (`*_XOR`), a `report.pdf` with a summary table plus one page per differing layer showing old, new, and XOR side by side, `png/` with that figure and a separate zoomed XOR image (names over 200 characters are truncated with a hash suffix to stay under the filename limit), `comment.md` (the summary plus one collapsed section per layer holding both images, each left as an `IMAGE:<path>` placeholder for the caller to upload and rewrite), and `summary.md` / `summary.json` with the added, removed, and total difference area in um^2 (`summary.md` keeps the `--max-table-rows` largest rows, default 100, inside a character budget so the PR comment stays under GitHub's 65536-character limit; `summary.json` keeps every row). A missing file on either side counts as an empty layout, so added and deleted GDS files are reported too. Needs only `klayout` and `matplotlib`, so the workflow runs it in a throwaway `uv --no-project` env rather than the PDK's. |
| `sample_project_ci.py` | `sample-projects.yml`, `sample-project-test.yml` | Discovers and packages committed projects, resolves PDK distributions/variants, edits extracted pyprojects, runs notebooks collecting failures, parses skipped tests, and renders checks/exclusions summaries. Uses `tomlkit` for edits. |
| `check_model_jittability.py` | `model_regression.yml` | Activates the configured PDK and JITs every registered SAX model with all numeric default parameters. Models that fail with concrete defaults are reported as skipped; trace-only failures identify the affected model and isolate the numeric parameters that trigger them. PDKs can configure `skip_models` and per-model `static_parameters` under `[tool.gdsfactoryplus.pdk.model_jittability]`. |
| `check_model_metadata.py` | `model_regression.yml` | Validates SAX/Circulax factory bindings and detects assignments available only through `PDK.models` or legacy schematic info. Runs configured PDK variants in isolated processes; `model_metadata_cli.py` handles reports and annotations. |

## Sample-project helper interfaces

`sample_project_ci.py` is run with
`uv run --no-project --with tomlkit python <script> <command>`:

| Command | Contract |
|---|---|
| `discover` | From repo root, prints JSON `{slug, project_dir}` entries for `*--sample-projects/*/pyproject.toml`, excluding `.venv` |
| `package <project_dir> --out <dir> --source-repo <owner/repo> --source-sha <sha>` | Reads root/sample pyprojects from HEAD, writes `sample-project.zip` via `git archive --format=zip HEAD:<project_dir>` and `meta.json`; committed files at archive root, nothing stripped |
| `edit-pyproject <path> [--editable-source DIST=PATH] [--gfp-version V]` | Replaces the distribution's uv source with an editable path and/or adds a gdsfactoryplus constraint; only edits the extracted test copy |
| `run-notebooks <project_root> [--out <report.json>]` | Attempts every selected notebook, collects failures, returns nonzero if any failed; default report is `$RUNNER_TEMP/notebooks.json`, falling back to system temp, never the project directory |
| `summary --checks '<JSON object>' [--notebooks <report.json>] [--exclusions <list.json> ...]` | Renders a checks/results/notes table and all exclusions; notebook reports and exclusion string lists have distinct formats |

The schematic helper runs in the extracted project's installed environment,
not a throwaway helper environment:

```bash
uv run --no-sync python /path/to/build_schematics.py \
  --archive /path/to/sample-project.zip --pdk examplepdk \
  --out /path/to/schematics.json
```

The current directory is the extracted project (`--project` can override it).
`--pdk` is the package metadata's `pdk_import_name`; an undotted module name is
resolved as `<module>.PDK`, while a dotted qualified name is passed unchanged.
The SDK must provide `gdsfactoryplus.compile.build_nyancir_gds`, the same
nyancir → DSchematic → GDS pipeline used by the editor. An unavailable pipeline
is a build failure, not a reason to skip schematics.

The ZIP inventory includes all `.gsch` paths without factory/name exclusions.
Each child build gets a fresh process, a distinct indexed output directory under
`schematic-builds/` beside the report, and a 600-second timeout. Old GDS output is
removed before building. A missing GDS or no recursive polygon geometry is an
error; file size and bounding boxes alone are not success criteria. The helper
continues after individual failures and exits nonzero if any failed. The workflow
runs it once, with full dependencies, in each PDK mode and caps the whole step at
30 minutes. These outputs stay in runner temp; they do not modify the shipped ZIP.

`schematics.json` contains `discovered` (sorted ZIP-relative paths) and `results`
(one `{path, status}` entry per attempted schematic, plus `error` on a failed
child invocation). The collector independently re-inventories the ZIP and checks
an exact, duplicate-free match with all statuses `passed`; missing or malformed
reports and interrupted builds fail coverage. An empty inventory is explicit
success only when backed by a readable ZIP and a matching empty report.
The job summary lists every expected path, and passed-test `summary.json`
includes the schematic report alongside checks, exclusions, and notebooks.
Missing helpers or archives preserve collected check outcomes while failing the
gate. The helper and its tests sync to the public mirror; its download uses the
existing authenticated-private / unauthenticated-public marker alternatives.

Notebook reports contain `run`, `excluded`, `failed` lists and a
`skip_execution` map of relative paths to tagged-cell counts. Name patterns
`hfss_|hfss-|matlab_|matlab-|_meep|meep_` are excluded and reported; selected
notebook failures do not stop later notebooks. Summaries include full trimmed
`SKIPPED` lines from `gfp test` and missing DRC fixtures as exclusions.
The workflow runs DRC smoke steps in both modes, but its collector never
requires them. Non-success DRC outcomes emit project/step warnings and are
rendered by `summary` with `(not blocking)`, for example `failed (not blocking)`.
They never fail the job or prevent passed-test evidence and upload when all
non-DRC checks pass.
Metadata includes `project_dir`, `slug`, `pdk_distribution`, `pdk_import_name`,
`tree_sha`, `source_repo`, and `source_sha`.

Public workflows use the shared CI helper to test and publish artifacts only.
A separate private central service uploads eligible passed released artifacts
as unchanged ZIP bytes without executing public source code under its admin
key. The portal strips nothing, including committed `build/`; that service's
optional downstream mirror alone omits top-level `build/`.

## Model metadata validation

Run the checker in the PDK's own installed environment, from its repository:

```bash
uv run --no-sync /path/to/pdk-ci-workflow/scripts/check_model_metadata.py --json /tmp/model-metadata-report.json
```

The default strict check requires SAX/Circulax `metadata.models` for registered
cells that already have a same-name `PDK.models` entry or a SAX/Circulax model
in legacy schematic `info.models`. Generic registry keys
without a corresponding cell are not treated as cell assignments. Cells with
no implemented model do not need invented bindings. Providers must load through
normal PDK initialization; the checker does not import a schematic module on
their behalf or resolve a colliding global short-name factory.

Every declared binding is imported, checked against the built default cell's
terminals and settings, and evaluated (SAX) or constructed (Circulax). Model-only
metadata providers may omit symbol ports; the actual cell interface is used
in that case. Explicit symbol declarations are checked against layout ports.
Errors remain failures rather than silently falling back to `PDK.models`. A Circulax
`port_map` is checked against the model interface; this does not establish that
every consumer applies it. Runtime simulation and physical parity remain
separate checks.

By default, the checker reads the configured PDK name and options from
`pyproject.toml`, deduplicates them, and uses a fresh interpreter for each
variant. One import failure does not prevent checking the remaining variants.
Use `--pdk` to select one import path, `--bindings-only` to
diagnose existing bindings without requiring migration, or repeated
`--expect-cell` arguments to guard discovery of metadata-only assignments.
Exit codes are 0 for a clean check, 1 for findings, and 2 for setup failure.
Reports distinguish `passed`, `failed`, `not-applicable`, and `setup-failed`.
`not-applicable` means no SAX/Circulax metadata binding was validated. In the
default strict mode, legacy assignments produce findings; with `--bindings-only`,
their migration is skipped and their counts remain in the report. SPICE and
other-language bindings are counted separately without
requiring fake SAX/Circulax models. This check cannot discover arbitrary custom
dispatch hidden outside the PDK's factory
metadata, legacy schematic info, and model registry. It checks default cell
settings, not the full parameter domain or foundry-model accuracy.

The shared workflow defaults to a nonblocking audit: warnings, per-PDK step
summaries, and a `model-metadata-report` JSON artifact. Once its PDKs have
migrated, repositories using the canonical caller template can set the GitHub
repository variable `ENFORCE_MODEL_METADATA` to `true`. The template forwards
that setting, so it survives `check-template-drift` syncing the workflow.
Custom callers can enable enforcement directly:

```yaml
with:
  enforce-model-metadata: true
```

`enforce-model-metadata` defaults to `false`. The checker still returns a
nonzero exit code for findings or setup failures; the composite action ignores
that exit code unless enforcement is enabled. (Step-level `continue-on-error`
expressions are not honoured for composite actions, so the action decides.) Existing `PDK.models`
entries can remain as compatibility fallbacks, but do not satisfy the
metadata requirement on their own.

## Model jittability settings

Integer defaults are traced because many physical parameters use integer-valued defaults. Mark integer shape controls and other structural values as static; skip only models that cannot be exercised with defaults:

```toml
[tool.gdsfactoryplus.pdk.model_jittability]
skip_models = ["model_requiring_fixture"]

[tool.gdsfactoryplus.pdk.model_jittability.static_parameters]
"*" = ["nmodes"]
multimode_model = ["npoints"]
```
