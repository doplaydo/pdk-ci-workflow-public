# pdk-ci-workflow

Centralized CI/CD workflows, pre-commit hooks, and GitHub Actions standards for [GDSFactory](https://github.com/gdsfactory) PDK projects.

## Overview

This repository provides reusable automation tooling for Process Design Kit (PDK) repositories in the GDSFactory ecosystem. It centralizes CI/CD standards, code quality checks, and release management across multiple PDK projects, ensuring consistency and reducing maintenance overhead.

**Who should use this:** Maintainers of GDSFactory PDK repositories who want to standardize their development workflows without duplicating configuration across repos.

**Key benefits:**
- Standardized testing, linting, and type checking across all PDKs
- Automated documentation builds and deployments
- AI-powered code reviews via Claude
- 15 pre-commit hooks enforcing PDK structural compliance
- Semantic versioning and automated release notes
- Template files for onboarding new PDK repos

## Features

This repository provides four complementary automation patterns:

- **Reusable GitHub Actions Workflows** - Complete CI/CD jobs for testing, docs, releases, and code review
- **Pre-commit Hooks** - 18 PDK compliance checks plus 11 third-party tool wrappers (ruff, pydocstyle, codespell, etc.) with centrally controlled versions
- **Templates** - Reference configuration files for onboarding new PDK repos
- **Composite Actions** - Shared step sequences for flexible workflow composition (in development)

Additional capabilities:
- Automated release management with semantic versioning
- AI code review powered by Claude Sonnet 4
- GitHub Pages deployment for Sphinx documentation
- Dependency update automation via Dependabot

## Architecture

This repository uses three distinct GitHub Actions patterns, each suited for different use cases:

### Reusable Workflows
**Location:** `.github/workflows/*.yml`
**Pattern:** `workflow_call`
**Use when:** You want to delegate an entire job with standardized behavior

Reusable workflows are complete, self-contained workflow definitions triggered via `workflow_call`. When a PDK repo calls a reusable workflow, it delegates the entire job — the workflow controls the runner, permissions, steps, and secret handling. The calling repo just says "run this job for me" and passes inputs. This is ideal for enforcing standardized processes where teams shouldn't customize internals.

### Composite Actions
**Location:** `actions/*/action.yml`
**Pattern:** `uses: org/repo/path/to/action@ref`
**Use when:** You want to share step sequences but retain job-level control

Composite actions are bundles of steps packaged with an `action.yml` file. They execute within a job at the step level, using the calling job's runner. The calling repo retains full control over job definition (runner, permissions, surrounding steps) and drops the composite action in as a convenience. This is ideal for sharing common step sequences (like toolchain setup) while leaving teams free to structure their own jobs.

### Pre-commit Hooks
**Location:** `hooks/*.py`
**Pattern:** Referenced via `.pre-commit-config.yaml`
**Use when:** You want local validation before code is committed

Pre-commit hooks run locally on developer machines before commits are created. They validate repository compliance against organizational standards — for example, verifying required files exist, checking field formats, or enforcing naming conventions. Hooks can auto-fix issues and fail the commit for manual review.

## Quick Start

### 1. Copy workflow templates

Copy all files from `templates/.github/workflows/` into your repo. Each is a thin wrapper that delegates to this repo and forwards the required secrets explicitly:

```yaml
# .github/workflows/test_code.yml
name: Test code
on:
  pull_request:
  push:
    branches: [main]

jobs:
  test:
    uses: doplaydo/pdk-ci-workflow-public/.github/workflows/test_code.yml@main
    secrets:
      GFP_API_KEY: ${{ secrets.GFP_API_KEY }}
  coverage:
    needs: test
    if: ${{ !cancelled() }}
    permissions:
      contents: read
    uses: doplaydo/pdk-ci-workflow-public/.github/workflows/test_coverage.yml@main
  model-checks:
    uses: doplaydo/pdk-ci-workflow-public/.github/workflows/model_regression.yml@main
    with:
      enforce-model-metadata: ${{ vars.ENFORCE_MODEL_METADATA == 'true' }}
    secrets:
      GFP_API_KEY: ${{ secrets.GFP_API_KEY }}
  model-regression:
    needs: [test, model-checks]
    if: ${{ !cancelled() }}
    permissions:
      contents: read
    uses: doplaydo/pdk-ci-workflow-public/.github/workflows/model_test_results.yml@main
    with:
      checks-result: ${{ needs.model-checks.result }}
```

The `coverage` job is the required `coverage / coverage` check. `if: ${{ !cancelled() }}` matters: a plain `needs:` job is *skipped* when a test job fails, and a skipped required check counts as passing.

The `model-regression` job is the required `model-regression / model-regression` check. The numerical model tests (those `-k model` selects) run once, in test_code's `make test`, which records their results; `model-regression` reads them and fails on a failed model test, as the old separate rerun did. The JAX traceability and model metadata checks run in parallel as `model-checks`, and their failure also fails `model-regression`.


### 2. Set up pre-commit

Add to your `Makefile`:
```makefile
dev: install
	curl -sf https://raw.githubusercontent.com/doplaydo/pdk-ci-workflow-public/main/templates/.pre-commit-config.yaml -o .pre-commit-config.yaml
	uv run pre-commit clean
	uv run pre-commit install
```

Add to your `.gitignore`:
```
.pre-commit-config.yaml
```

Then run `make dev`.

### How pre-commit works

- **The config is never committed to PDK repos.** It lives in this repo at `templates/.pre-commit-config.yaml` and is always fetched from upstream.
- **In CI:** The `test_code.yml` reusable workflow fetches the canonical config automatically before running `pre-commit run --all-files`. No setup needed in the PDK repo.
- **Locally:** `make dev` downloads the config and installs the git hooks. Pre-commit then runs automatically on every `git commit`.
- **Versions of all tools** (ruff, codespell, nbstripout, pretty-format-toml, etc.) are controlled centrally in this repo via `additional_dependencies`. Bumping a version here propagates to all PDK repos — no downstream PRs needed.
- **PDK-specific overrides** (e.g. custom `check-yaml` excludes): keep a committed `.pre-commit-config.yaml` instead, still referencing pdk-ci-workflow as the only repo.
- **If `git commit` fails with `` `<hook-id>` is not present in repository https://github.com/doplaydo/pdk-ci-workflow-public ``:** your local pre-commit cache predates a hook that was added upstream. Run `pre-commit clean && make dev` — do **not** run `pre-commit autoupdate`, it does not work for the mutable `rev: main` pin and will not fix this.

## Reusable Workflows

PDK repos reference these workflows via `workflow_call`. Create thin wrapper workflows in your repo's `.github/workflows/` directory.

### Available Workflows

| Workflow | Jobs | Description |
|----------|------|-------------|
| `test_code.yml` | wheel-contents, pre-commit, test_code, test_gfp, test_gfp_no_dev | Wheel reference-file exclusion, pre-commit (canonical config), pytest with line coverage (uploads `coverage-xml`), GFP validation |
| `sample-projects.yml` | discover, package, test | PDK entry point: packages committed ZIPs and calls the shared suite; no upload |
| `sample-project-test.yml` | test | One shared suite in editable or released mode, with one `Test <project_dir>` job per project |
| `pages.yml` | build-docs | Sphinx docs build and Pages artifact upload. The caller's wrapper supplies the `deploy-docs` job that publishes to GitHub Pages |
| `claude-pr-review.yml` | review | AI code review via Claude Sonnet 4. Runs once on PR open/reopen; re-run on demand by commenting `/claude-api review` |
| `drc.yml` | drc | Design Rule Check with GFP and badge generation. Pull requests also check the base revision and comment whether the change adds or reduces DRC errors |
| `gds-xor.yml` | gds-xor | Per-layer XOR of every `*.gds` changed by a PR: one GDS holding the old layout, the new layout, and the XOR, plus a PDF page per differing layer with those three views side by side |
| `issue.yml` | add-label | Auto-labels issues with "pdk" tag |
| `test_coverage.yml` | coverage | Line coverage check for a Test code run, read from its `coverage-xml` artifact (no second test run); called as the `coverage` job of the Test code template and fails on failed tests or a missing/invalid report |
| `model_coverage.yml` | model-coverage | PDK model-to-cell coverage check |
| `model_regression.yml` | model-regression | JAX audit and metadata audit with opt-in enforcement; called as the `model-checks` job of the Test code template |
| `model_test_results.yml` | model-regression | The required model regression check: reads the model test results test_code recorded during `make test` (no second test run) and the `model-checks` result; called as the `model-regression` job of the Test code template |
| `update_badges.yml` | badges | Generate coverage, model, issue, and PR badges; coverage comes from Test code's `coverage-xml` artifact |

PDK repos call these workflows from thin wrapper files in `.github/workflows/`, passing secrets explicitly. See `templates/.github/workflows/` for ready-to-copy wrappers.

### Sample-project CI

Two thin callers use the same suite: **Sample projects · editable PDK** runs
on PRs, pushes to `main`, and dispatch; **Sample projects · released PDK** runs
on sample-directory changes on `main` and dispatch. Editable mode replaces the
PDK source with the checkout and feeds the release health gate. Released mode
uses the package index without adding or ignoring source overrides: a committed
path source can fail just as it would for a downloader. It is a separate red
check on failure, not a merge gate. In both modes the existing per-project job
runs Python-cell tests in minimal and full dependency environments, then a single
**Build all shipped schematics** step with full dependencies. `gfp test` discovers
Python factories, not `.gsch` files: the schematic step independently inventories
every shipped `.gsch` in the committed ZIP and builds it through the editor's GDS
pipeline. Build errors, missing output, empty recursive geometry, incomplete or
duplicate results, and timeouts fail the job and withhold passed-test evidence.
Every schematic is reported; an empty archive inventory is explicitly reported
as no schematics. The step has a 30-minute overall limit and a 600-second limit
per build. Both modes also run the `sample_drc_errors` DRC smoke test when a
fixture is present. In both modes, non-success DRC
outcomes emit project/step warnings and appear with `(not blocking)` in the
summary. DRC never fails the job or withholds passed-test evidence: a sample
that passes all non-DRC checks on the released PDK is eligible for upload.

In both modes, each sample's committed `pyproject.toml` must allow a range of
GDSFactory+ versions or declare the package bare. An exact pin or direct
reference fails the sample check. Use the workflow input `gfp_version` to test
one SDK version. Samples may pin their PDK distribution and commit `uv.lock`.

Packages are committed `git archive` ZIPs, tested after extraction outside the
checkout. The portal receives those exact ZIP bytes: nothing is stripped,
including committed `build/`. Each project has its own job and summary of required
checks, schematic results, and exclusions; only passing projects publish
passed-test evidence. Missing schematic helpers, archives, or reports fail coverage
without discarding the collector's check outcomes. The public mirror runs the same
schematic coverage; only helper-download authentication differs. See
[the workflow contract](.github/workflows/README.md#sample-project-contract)
for inputs, artifacts, exclusions, and upload safety.

Public callers test only: they have no upload job or admin upload secrets.
Eligible passed released-mode artifacts are uploaded by a separate private
central service whose maintainers review the source-repo/portal-PDK allowlist.
No mirror token is needed. That service uploads the exact tested ZIP;
its optional downstream mirror separately omits top-level `build/`.

**Migration:** `check-template-drift` conditionally creates
`sample-projects-editable.yml` and `sample-projects-released.yml` when a root
`*--sample-projects/` directory exists, and deletes the deprecated callers
`sample-projects.yml` and `sample-project-upload.yml`. The maintainer must
re-sync every PDK repo immediately after this change merges: old callers fail
with “workflow not found” until re-synced. Sample PDK dependencies should pin
with `==` or `~=`; merging the release bump PR updates those pins and triggers
released CI. Until that merge, the portal retains the previous sample version;
unpinned samples are not re-uploaded on release unless their folder changes.

### Wheel reference-file exclusion

Routine `test_code.yml` CI builds a wheel in a separate `wheel-contents` job
and checks its contents. `release.yml` applies the same check to every
cibuildwheel platform wheel before uploading artifacts or publishing them.
Both checks fail on reference directories (including nested directories such
as `<package>/data/references/`) and `.git` metadata. Empty wheel directories
and unreadable wheels also fail. Hatch `force-include`, `sources`,
`shared-data`, `shared-scripts`, and `extra-metadata` mappings cannot copy or
rename reference directories into wheels, even under a different destination
name. The list form of `sources` is checked too. The wheel check also rejects exact
`gdsfactoryplus` pins and direct references in the root `pyproject.toml` and
the wheel's `Requires-Dist` metadata.

Keep vendor reference fixtures outside the distributed package and exclude
them from builds. When files are needed at runtime, move the required files
into the PDK package or one of its runtime subdirectories, such as
`<package>/gds/` or `<package>/models/data/`, and update the readers. Keep
comparison-only fixtures and vendor documentation in the reference directory.
Runtime GDS, model spreadsheets, and other assets in ordinary package
directories are allowed; file extensions alone do not determine whether a
file is a reference fixture. The check has no per-PDK opt-out.

Run the same check locally after building:

```sh
python scripts/check_wheel_contents.py --pyproject pyproject.toml wheelhouse
```

The script accepts wheel files or directories. See
[`actions/check_wheel_contents/action.yml`](actions/check_wheel_contents/action.yml)
for the shared action and [`scripts/README.md`](scripts/README.md) for its CLI.


### Required Secrets

PDK repos must have these secrets configured and forwarded explicitly in their wrapper workflows:

| Secret | Used by |
|--------|---------|
| `GFP_API_KEY` | test_code, sample-projects, sample-project-test (optional for the suite), pages, drc, model_coverage, model_regression, update_badges; public sample workflows test only, without portal upload credentials |
| `ANTHROPIC_API_KEY` | claude-pr-review |
| `SIMCLOUD_APIKEY` | pages |
| `GITHUB_TOKEN` | issue, update_badges (automatic) |

### Repository Variables

Read from `vars.` in the wrapper, set per PDK repo. Not secrets, and not forwarded through the `secrets:` block:

| Variable | Used by | Description |
|----------|---------|-------------|
| `DOCS_RUNNER` | pages | Runner label for the docs build (for example, `ubuntu-8core`). Unset or empty uses `ubuntu-latest`. |

## Pre-commit Hooks

Two types of hooks are defined in `.pre-commit-hooks.yaml`:

- **PDK compliance hooks** (`hooks/*.py`) — validate repo structure, cells, tech, tests, etc.
- **Third-party wrapper hooks** — ruff, pydocstyle, codespell, nbstripout, trailing-whitespace, etc. with versions pinned via `additional_dependencies` so they're controlled centrally

All hooks use `always_run: true` and `pass_filenames: false` (repo-level checks). Errors = failure, warnings = pass but alert.

See [`hooks/README.md`](hooks/README.md) for detailed documentation.

### Available Hooks

#### Project Structure

| Hook ID | What it checks |
|---------|---------------|
| `check-required-files` | README.md, CHANGELOG.md, LICENSE, Makefile, pyproject.toml, .gitignore, .pre-commit-config.yaml, tests/, test workflow; auto-creates missing `__init__.py` in `*--sample-projects/*/*/samples/` |
| `check-pyproject-sections` | Deep validation of pyproject.toml: build-system, project fields, ruff, codespell, pytest, tbump, mypy, towncrier, package-data (11 sub-checks) |
| `check-package-init` | `__version__` defined as string literal, `__all__` defined in package `__init__.py` |
| `check-version-sync` | Version consistency across pyproject.toml, tbump config, `__init__.py`, and README.md |

#### Cells & Technology

| Hook ID | What it checks |
|---------|---------------|
| `check-cells-structure` | `@gf.cell` decorators on component functions, Google-style docstrings with Args, `cells/__init__.py` re-exports |
| `check-tech-structure` | `tech.py` defines LAYER, LAYER_STACK, LAYER_VIEWS, cross_sections; a v3 kit (gdsfactory 10, declaring `[tool.gdsfactoryplus] generation = 3`) instead declares one `TECH = gf.Technology(...)`; optional layers.yaml cross-check |
| `check-pdk-object` | `Pdk()` constructor has required kwargs (name, cells, layers, cross_sections) and uses `get_cells()`; a v3 kit declares `TECH` with a LayerMap `layers=` and no `Pdk()`; a kit that declares nothing is v2 |
| `check-no-raw-layers` | Flags `(int, int)` tuples in cell files that should use `LAYER.XXX` constants |
| `check-no-main-in-cells` | Flags `if __name__ == "__main__"` blocks in cell files |

#### Infrastructure

| Hook ID | What it checks |
|---------|---------------|
| `check-test-structure` | `tests/` directory with test files, GDS reference dirs, `difftest()` calls, `data_regression` usage |
| `check-makefile-targets` | Required targets (install, test) and recommended targets (docs, build, test-force, update-pre, dev). Auto-fix: rewrites `dev` target's stale pre-commit-config fetch to `curl` against the public repo (exit 1; re-run exits 0) |
| `check-workflows` | `.github/workflows/` has test_code.yml with pre-commit and test jobs |
| `check-precommit-config` | `.pre-commit-config.yaml` includes required hooks (trailing-whitespace, end-of-file-fixer, ruff or ruff-lint, ruff-format, pydocstyle) |
| `check-no-new-changelog-fragments` | Rejects new entries in the root `.changelog.d/`, except the canonical template. Existing entries are not rejected; release notes use PR titles and labels. |
| `check-template-drift` | `.github/dependabot.yml` and `.github/workflows/*.yml` thin callers match upstream templates. Auto-fixes by rewriting or creating files. Conditionally deploys `sample-projects-editable.yml` and `sample-projects-released.yml` in repos containing `*--sample-projects/` directories. Deletes deprecated templates (listed in `DEPRECATED_TEMPLATES`) if still present. |

#### Multi-band

| Hook ID | What it checks |
|---------|---------------|
| `check-multi-band` | For multi-band PDKs: consistent module sets per band, corresponding tests, shared layers |

## Templates

Reference configuration files are provided in `templates/` for onboarding new PDK repos. Copy these files into your repo as-is — they use `@main` and forward secrets explicitly, no inline CI logic needed.

### Template Files

| Template | Purpose |
|----------|---------|
| `.pre-commit-config.yaml` | Canonical pre-commit config (PDK hooks + third-party tools with centralized versions) |
| `.github/workflows/test_code.yml` | Pre-commit, pytest with coverage, GFP validation, model checks, and the required `coverage / coverage` and `model-regression / model-regression` checks (`needs:` jobs in the same run) |
| `.github/workflows/sample-projects-editable.yml` | Shared sample suite against the editable PDK on PRs, pushes to `main`, and dispatch; conditionally deployed when `*--sample-projects/` exists |
| `.github/workflows/pages.yml` | Sphinx docs build and GitHub Pages deployment |
| `.github/workflows/claude-pr-review.yml` | AI code review via Claude — runs once on PR open/reopen; re-run on demand with `/claude-api review` comment |
| `.github/workflows/drc.yml` | Design Rule Check via GFP, including a pull-request comparison against the base revision |
| `.github/workflows/gds-xor.yml` | Per-layer XOR report for GDS files changed by a PR, with old, new, and XOR in one file |
| `.github/workflows/issue.yml` | Auto-label PDK issues |
| `.github/workflows/model_coverage.yml` | PDK model-to-cell coverage check |
| `.github/workflows/sample-projects-released.yml` | Shared sample suite against the released PDK on sample changes on `main` or dispatch; no portal upload in this repo; conditionally deployed |
| `.github/workflows/update_badges.yml` | Generate coverage, model, issue, and PR badges after Test code succeeds on `main`, and nightly |
| `.github/workflows/code-security.yml` | SAST (Semgrep) and SCA (Trivy) security scans |
| `.github/dependabot.yml` | Monthly pip and github-actions dependency updates |

## Composite Actions

**Status:** In development

Composite actions provide reusable step sequences that can be embedded within jobs. Unlike reusable workflows, they execute on the calling job's runner and give the caller full control over the job context.

**Planned actions:**
- `setup_environment` - Set up Python, uv, and install dependencies

**Location:** `actions/*/action.yml`

Check back for updates as composite actions are added to this repository.

## Configuration Files

Some configuration files **cannot** be referenced remotely and must live directly in each PDK repository:

- `.github/dependabot.yml` - Dependency update configuration (template provided)
- `.github/CODEOWNERS` - Code ownership rules (no template — repo-specific)
- `Makefile` - Build targets: `install`, `test`, `docs`, `dev` (no template — repo-specific)

## Requirements

PDK repositories consuming these workflows need:

### Software
- **Python:** 3.12 (minimum 3.9 supported)
- **uv:** [Astral package manager](https://github.com/astral-sh/uv)
- **Makefile:** Must define `install`, `test`, and `docs` targets

### GitHub Secrets

For PDK repositories (passed explicitly in each wrapper workflow):
- `GFP_API_KEY` - GDSFactory Platform validation and package-index configuration (test_code, sample-projects, sample-project-test, pages, drc, model_coverage, model_regression, update_badges)
- `ANTHROPIC_API_KEY` - Claude code reviews (claude-pr-review)
- `SIMCLOUD_APIKEY` - Simulation cloud access (pages)

### GitHub Pages (for documentation)
Enable GitHub Pages in your repository settings:
- Source: GitHub Actions
- Branch: Leave as default (workflow controls deployment)


## Contributing

### Adding a New Workflow

1. Create workflow file in `.github/workflows/`
2. Use `workflow_call` trigger with defined inputs/secrets
3. Add a corresponding thin wrapper template in `templates/.github/workflows/`
4. Document in this README under "Reusable Workflows"
5. Test in a PDK repository before tagging a release

### Adding a New Pre-commit Hook

1. Create Python script in `hooks/` directory
2. Add entry point to `pyproject.toml` under `[project.scripts]`
3. Register hook in `.pre-commit-hooks.yaml` with unique ID
4. Add the hook to `templates/.pre-commit-config.yaml`
5. Document in `hooks/README.md`
6. Test locally: `pre-commit try-repo . <hook-id> --verbose --all-files`

### Adding a New Template

1. Create the template file in `templates/` mirroring the target path
2. Use `@main` to reference the upstream reusable workflow and forward only its declared secrets explicitly

### Versioning

This repository uses semantic versioning:
- **Major (v2.0.0):** Breaking changes to workflow inputs/outputs
- **Minor (v1.1.0):** New workflows, hooks, or backward-compatible features
- **Patch (v1.0.1):** Bug fixes, documentation updates

PDK repositories currently reference `@main` for all workflows and pre-commit hooks.

## Repository Structure

```
pdk-ci-workflow/
├── .github/
│   ├── workflows/          # Reusable workflows
│   └── README.md
├── hooks/                  # Pre-commit hook implementations
│   ├── _utils.py           # Shared utilities (TOML/YAML, AST, CheckResult)
│   ├── check_*.py          # Individual hook scripts (15 total)
│   └── README.md
├── templates/              # Config templates synced to PDK repos
│   ├── .pre-commit-config.yaml
│   ├── .github/
│   └── README.md
├── scripts/                # Local CLI utilities
│   └── README.md
├── actions/                # Composite actions (in development)
│   └── README.md
├── .pre-commit-hooks.yaml  # Hook registration for pre-commit framework
└── pyproject.toml          # Package config and hook entry points
```

## Related Projects

- [GDSFactory](https://github.com/gdsfactory/gdsfactory) - Python library for integrated circuit design
- [GDSFactory Documentation](https://gdsfactory.github.io/gdsfactory/)

## License

This project is open source. Check the repository for license details.
