# templates/

Copy these files into your PDK repo as-is. No modification needed.

## Workflows

Minimal wrappers — each calls the upstream reusable workflow and forwards secrets explicitly.



| File | Purpose |
|------|---------|
| `.github/workflows/test_code.yml` | Pre-commit, pytest with coverage, GFP validation, model checks, and the required `coverage / coverage` and `model-regression / model-regression` checks (`needs:` jobs in the same run) |
| `.github/workflows/sample-projects-editable.yml` | Shared sample suite against the editable PDK on PRs, pushes to `main`, and dispatch; conditionally deployed when `*--sample-projects/` exists |
| `.github/workflows/pages.yml` | Sphinx docs build + GitHub Pages |
| `.github/workflows/claude-pr-review.yml` | AI code review via Claude — runs once on PR open/reopen; re-run on demand with `/claude-api review` comment |
| `.github/workflows/drc.yml` | Design Rule Check via GFP |
| `.github/workflows/gds-xor.yml` | Per-layer XOR report for GDS files changed by a PR |
| `.github/workflows/issue.yml` | Auto-label PDK issues |
| `.github/workflows/model_coverage.yml` | PDK model-to-cell coverage check |
| `.github/workflows/sample-projects-released.yml` | Shared sample suite against the released PDK on sample changes on `main` or dispatch; no portal upload in this repo; conditionally deployed |
| `.github/workflows/update_badges.yml` | Generate coverage, model, issue, and PR badges after Test code succeeds on `main`, and nightly |
| `.github/workflows/code-security.yml` | SAST (Semgrep) and SCA (Trivy) security scans |

## DRC of all_cells

`drc.yml` runs `scripts/build_cell.py all_cells` and checks `build/gds/all_cells.gds`. The builder first looks for a registered `all_cells` factory, then for an `all_cells.py` in the checkout for the configured PDK. The factory controls which cells to include and how to place them. A build error in the selected factory fails the build step.

When the PDK has no `all_cells` factory, the builder packs the cells it can instantiate with their default arguments. Two optional settings in the PDK repo control that generic layout.

- **`build_cell_skip.txt`** (anywhere in the repo): cell names or globs to leave out, one per line, `#` comments allowed. Use it for cells that only make sense inside other cells, such as cut-only via cells whose metal comes from the via stacks.
- **`[tool.pdk-ci-workflow.drc] pack_spacing`** in `pyproject.toml`: distance between the packed cells, in µm. Default 100. Raise it when the DRC deck has spacing rules longer than 100 µm between separate cells. Otherwise the pack itself creates violations between unrelated cells, for example the 1000 µm dicing-channel (DIAM) spacing in the AIM decks:

  ```toml
  [tool.pdk-ci-workflow.drc]
  pack_spacing = 1000
  ```

  More spacing can only remove violations between neighbouring cells. It also makes the layout larger, which can matter for decks with minimum-density rules or a maximum layout size, so only set it where the deck needs it. `build_cell.py --spacing` overrides it for local runs.

Set `[tool.pdk-ci-workflow.drc] exclude_rules` to a list of measured slow
rule IDs to run a subset in the all-cells workflow. The workflow resolves
the current cloud deck catalog, checks the IDs, and uses the same selection
for both revisions of a pull request. The report log lists the exclusions
and the badge marks the count as a lower bound. Sample checks and other
DRC runs use their normal rule selection.







## Sample-project callers and migration

Both sample templates are thin callers of `sample-projects.yml`, deployed by
`check-template-drift` only when a root `*--sample-projects/` directory exists.
The hook removes the deprecated `sample-projects.yml` and
`sample-project-upload.yml` callers. A maintainer must re-sync every PDK repo
immediately after merge; until then, old callers fail with “workflow not found”.

| Caller | Workflow name | Triggers | Job id / mode |
|---|---|---|---|
| `sample-projects-editable.yml` | Sample projects · editable PDK | PR, push to `main`, dispatch | `test-sample-projects` / `editable` |
| `sample-projects-released.yml` | Sample projects · released PDK | Push to `main` touching `**/*--sample-projects/**`, dispatch | `released` / `released` |

Do not add a `name:` to the editable job: its check names must remain
`test-sample-projects / test / Test <dir>` for the release health gate. Released
checks are `released / test / Test <dir>` and do not gate merging. Editable
mode replaces the PDK source with the checkout; released mode does not mask
committed path sources. Both use the same per-project suite: Python-cell tests
run with minimal and full dependencies, and one **Build all shipped schematics**
step runs with full dependencies in the existing `Test <dir>` job. It inventories
all `.gsch` files in the committed ZIP and uses the editor's GDS pipeline, rather
than relying on Python-only `gfp test` discovery. Build errors, missing/empty
geometry, timeouts, and incomplete or duplicate results fail the job and withhold
passed-test evidence. Every schematic and exclusion is reported; no schematics
is reported explicitly. The step has a 30-minute total limit and a 600-second
per-build limit. Package ZIPs contain committed content, with no `build/`
stripping. This behavior lives in the reusable workflow and its helper, not in
new callers or separate schematic jobs; existing callers inherit it without a
template change. See the [suite contract](../.github/workflows/README.md#sample-project-contract)
for result validation and public-mirror behavior.

Both callers forward only `GFP_API_KEY` (optional in the shared suite).
The public released caller has no upload settings or mirror token. Uploads
are handled by a private central service after passed released tests, subject
to its reviewed repo/portal-PDK allowlist; no admin key belongs in a public
repo. That service uploads the exact tested ZIP; only its optional downstream
mirror omits top-level `build/`.

## Pre-commit Config

`.pre-commit-config.yaml` is the **canonical config** for all PDK repos.

- **Do not commit this file** — add it to `.gitignore`
- **CI fetches it automatically** via the `test_code.yml` workflow
- **Locally**, `make dev` downloads it:

```makefile
dev: install
	curl -sf https://raw.githubusercontent.com/doplaydo/pdk-ci-workflow-public/main/templates/.pre-commit-config.yaml -o .pre-commit-config.yaml
	uv run pre-commit clean
	uv run pre-commit install
```

- **If `git commit` fails with `` `<hook-id>` is not present in repository https://github.com/doplaydo/pdk-ci-workflow-public ``:** your local pre-commit cache predates a hook that was added upstream. Run `pre-commit clean && make dev` — do **not** run `pre-commit autoupdate`, it does not work for the mutable `rev: main` pin and will not fix this.

## Other Config

| File | Purpose |
|------|---------|
| `.github/dependabot.yml` | Monthly pip + github-actions updates |
