# Reusable Workflows

Reusable workflows are complete, self-contained workflow definitions triggered via `workflow_call`. When a PDK repo calls a reusable workflow, it delegates the entire job — the workflow controls the runner, permissions, steps, and secret handling. The calling repo just says "run this job for me."

PDK repos create thin wrapper workflows that call these and forward secrets explicitly. See `templates/.github/workflows/` for ready-to-copy wrappers.

The docs workflow accepts an optional `runner` input, defaulting to `ubuntu-latest`. Its wrapper reads the `DOCS_RUNNER` repository variable; set it to an available runner label (for example, `ubuntu-8core`) to select a larger docs build machine.


## Workflows

| Workflow | Jobs | Secrets Used | Description |
|----------|------|-------------|-------------|
| `test_code.yml` | wheel-contents, pre-commit, test_code, test_gfp, test_gfp_no_dev | `GFP_API_KEY` | Builds and checks wheel reference-file exclusion, pre-commit (fetches canonical config), pytest with line coverage (uploads `coverage-xml` when pytest-cov is installed; warns and skips coverage otherwise), GFP validation |
| `sample-projects.yml` | discover, package, test | `GFP_API_KEY` (optional) | PDK entry point: committed ZIP packages → shared suite; never uploads |
| `sample-project-test.yml` | test | `GFP_API_KEY` (optional) | Shared per-project suite with editable or released PDK; publishes passed-test artifacts only |
| `pages.yml` | build-docs | `GFP_API_KEY`, `SIMCLOUD_APIKEY` | Sphinx docs build and Pages artifact upload. The caller's wrapper adds the `deploy-docs` job |
| `claude-pr-review.yml` | review | `ANTHROPIC_API_KEY` | AI code review via Claude Sonnet 4. Auto-runs on PR open/reopen; re-runs only when a human posts `/claude-api review` on the PR. Concurrency is job-level, so other PR events (bot comments, pushes) never cancel a review in progress |
| `drc.yml` | drc | `GFP_API_KEY` | Design Rule Check with badge generation. On a pull request, also runs the base revision and comments whether the change adds or reduces DRC errors |
| `gds-xor.yml` | gds-xor | `GITHUB_TOKEN` | Per-layer XOR of every `*.gds` a PR changes outside `references/` (`exclude` input): uploads one GDS holding the old layout, the new layout, and the XOR, plus a PDF page per differing layer with those three views side by side, and posts a sticky comment with the difference area in um^2. Inline images need an attachment upload, which is attributed to a user account, so with only `GITHUB_TOKEN` the comment links the PDF instead |
| `code-security.yml` | semgrep, trivy | — | Semgrep (`p/ci`, `p/secrets`) and Trivy (vuln, misconfig, secret; HIGH/CRITICAL with a fix available) filesystem scans with public tooling and read-only access. Findings fail the job and are published to the job summary and as artifacts. To accept a finding, use repo-local suppression: `.trivyignore` (CVE IDs), `.semgrepignore` (paths), or inline `# nosemgrep: <rule-id>` |
| `issue.yml` | add-label | `GITHUB_TOKEN` | Auto-labels issues with the `pdk` tag plus a per-repository `pdk:<repo-name>` tag |
| `test_coverage.yml` | coverage | none (the Test code template grants `contents: read`) | The required `coverage / coverage` check. Called by the Test code template as `coverage` (`needs: test`, `if: !cancelled()`), it downloads the `coverage-xml` artifact test_code uploaded in the same run and fails if the tests failed or the report is missing or invalid. A legacy `workflow_run` wrapper (needs `actions: read`, `statuses: write`) still gets the old commit-status report until `check-template-drift` deletes it |
| `model_coverage.yml` | model-coverage | `GFP_API_KEY` | Reports model registrations, with no minimum threshold; publishes the counts as `model-coverage` for the badges workflow |
| `model_regression.yml` | model-regression | `GFP_API_KEY` | JAX and metadata audits; strict metadata enforcement is opt-in via `enforce-model-metadata`. Called by the Test code template as `model-checks`, in parallel with test_code |
| `model_test_results.yml` | model-regression | none (the Test code template grants `contents: read`) | The required `model-regression / model-regression` check. Called by the Test code template as `model-regression` (`needs: [test, model-checks]`, `if: !cancelled()`). test_code's `make test` records every test `-k model` selects, across all pytest runs in the Makefile, and uploads `model-test-results`; this job fails on a failed model test, a collection error, a missing record, or a failed `model-checks`, and passes when there are no model tests. When `make test` fails on other tests first, later model tests may not run; the job then warns instead of failing |
| `update_badges.yml` | badges | `GITHUB_TOKEN` (`actions: read`, `contents: write`) | Generate coverage, model, cell count, issue, and PR badges without installing the PDK. Line and model coverage come from successful `main` workflow artifacts for the exact commit. `cells.svg` counts all registered PDK cells, including cells excluded from the model coverage denominator. If the model report isn't ready when Test code finishes, the previous badge can remain until the nightly retry or a manual dispatch on `main` |
| `build-pdf.yml` | build-pdf | `GFP_API_KEY`, `SIMCLOUD_APIKEY` | Build PDF docs on demand; uploads artifact and optionally attaches to a release |

## Sample-project contract

`sample-projects.yml` discovers `*--sample-projects/*/pyproject.toml`, packages
committed content, then calls `sample-project-test.yml`. Both accept
`pdk_source` (`editable` or `released`), `gfp_version` (empty = latest), and
`script_ref` (default `main`, selects runtime helper downloads). Direct suite
callers supply `projects`, a JSON list of `{slug, project_dir}` objects, and
publish the package artifacts themselves. `slug` replaces `/` with `-` and
strips leading/trailing `-`.

`sample-project-test.yml` also takes `drc_project_per_pdk` (default `false`).
gfp 2.x DRC runs through a project named `ci-<repo>` that keeps the deck of the
PDK it was first created for. A repo that tests several PDKs with one workflow
must set it to `true`, which names the project `ci-<repo>-<pdk distribution>`;
otherwise every PDK after the first runs on the wrong deck.

`drc.yml` runs `all_cells` DRC through its own `ci-<repo>-all-cells` project, so
it never shares a deck with sample-project DRC. The project is created with the
PDK named by the root `pyproject.toml` if it does not exist yet. Both workflows
resolve their project with `scripts/drc_project.py` and pass it to
`gfp check drc --project`; no CI identifier is written to any `pyproject.toml`.
`drc.yml` takes `script_ref` (default `main`) to download that script from
another ref of this repo.

The project fixes the deck; the flavour within the deck (for example a metal
stack or a C/O-band variant) is chosen on every run. Set it in the repo's
`pyproject.toml` (or `GFP_DRC_PROCESS`), the setting gfp itself reads:

```toml
[tool.gdsfactoryplus.drc]
process = "flavour_a"  # one of the flavours the project's deck offers
```

`[tool.gdsfactoryplus.drc] pdk` no longer selects anything in gfp 2.x; the
project does. Before DRC, `drc_project.py --process` reads the deck's flavours
from the DRC service and checks the setting:

| Deck | `process` set | Result |
|---|---|---|
| several flavours, no default | no | error: the deck rejects the run |
| several flavours, with a default | no | warning: the default flavour is checked |
| any | not offered by the deck | error |
| no flavours | yes | error: remove the setting |

Both workflows pass the checked value as `gfp check drc --process`, and the
PR base comparison reuses the head's value, so the delta compares one flavour.
The job summary names the deck and flavour that ran. If the DRC service cannot
be reached, the setting is passed unchecked with a warning.

On a pull request the job runs that check twice: once on the head, then again
on the base revision. It comments the difference in violation count, by
category, and uploads the base report as `drc-base-comparison`. The comparison
is informational. An increase does not add a failure beyond the head run's own
result. The template caller opts in with a `pull_request` trigger; a caller
that only runs on `push` never sees the delta.

The `badges` branch holds one `drc.svg` that every README shows, so only runs
on the default branch publish it, and never cancelled runs. A run on another
branch outside a pull request (a manual run, a push) publishes nothing: its job
summary shows its count next to the published default-branch badge, with the
difference. When a rule reaches the DRC service's per-rule cap (999 markers),
the count is a lower bound and the badge reads `N+`; the job summary names the
capped rules.

| Artifact (7-day retention) | Contents |
|---|---|
| `sample-project-<slug>` | `sample-project.zip` and `meta.json` |
| `sample-project-tested-<pdk_source>-<slug>` | `meta.json`, `installed-version.txt`, `summary.json` (checks, exclusions, per-schematic inventory/results, notebook results); only when every required check and schematic inventory validation passed |
| `sample-project-result-<pdk_source>-<slug>` | `result.json`: the `summary.json` content plus `ok`, `runner_name`, `step_names` (check id to workflow step name) and `excerpts` (last 12 log lines of each failed check that kept a log, i.e. `gfp test`); uploaded on every run, passed or not, so consumers can report failures |

The ZIP is `git archive --format=zip HEAD:<project_dir>`, committed files at
archive root, with nothing stripped. `meta.json` records `project_dir`, `slug`,
`pdk_distribution`, `pdk_import_name`, `tree_sha`, `source_repo`, and `source_sha`.
Packaging reads both root and sample pyprojects from HEAD. The portal ZIP is
never regenerated from the test working directory.

**GDSFactory+ dependency declarations**

Declare `gdsfactoryplus` bare or with a compatibility range such as
`gdsfactoryplus>=2.2,<3`. Both the PDK wheel check and the per-sample
`gfp-dependencies` check reject exact requirements (`==2.2.502` or
`===2.2.502`), direct references (`gdsfactoryplus @ URL`), and uv Git,
URL, or path sources for that package. This covers build requirements,
runtime dependencies, extras, dependency groups, and uv dev dependencies,
constraints (including build constraints), and overrides. Index selection,
wildcard ranges such as `==2.2.*`, and exact versions resolved in `uv.lock`
are allowed. A sample may still pin its PDK distribution.

Open-source PDKs may declare `gdsfactoryplus` as an opt-in
`[project.optional-dependencies] gdsfactoryplus = ["gdsfactoryplus"]` extra so
`pip install <pdk>` never pulls it. The GF+ jobs (`test_gfp`,
`test_gfp_no_dev`, DRC) install all extras, so no dev-group self-reference such
as `"<dist>[gdsfactoryplus]"` is needed. A plain dependency or a `dev` group
entry keeps working.

In both editable and released mode, CI checks the `pyproject.toml` extracted
from each committed sample ZIP before modifying it. A failure appears in the
project's check summary and blocks passed-test evidence for that project.
The workflow input `gfp_version` may select an exact SDK version for a test
run because CI applies it only to the extracted copy after validation.

The suite extracts into `$RUNNER_TEMP/project` outside the checkout:

- **Editable:** checks out the caller PDK, runs `make prepare-<variant>` when
  applicable and available, and replaces the PDK distribution's uv source with
  that editable checkout, even if an entry already exists.
- **Released:** installs from the package index with no source override added
  or ignored. A committed path source is not hidden.
- Both optionally constrain gdsfactoryplus, configure its index with retries,
  install system dependencies, run `uv sync --no-dev` and `gfp test -v`, then
  `uv sync --all-extras --all-groups`, record the installed PDK version, and
  run `gfp test -v` again. These commands cover Python factories, not `.gsch`.
- **Schematics:** one `schematics` step, **Build all shipped schematics**, runs
  after the full-dependency Python tests in this same job, in both PDK modes.
  `build_schematics.py` inventories every `.gsch` entry in the committed ZIP,
  independent of factory registration or SDK file discovery. There are no
  schematic name/path exclusions; a ZIP with none is explicitly reported.
  Each path is built in a fresh process through the editor's
  `gdsfactoryplus.compile.build_nyancir_gds` pipeline. Outputs use distinct
  per-path directories, so matching basenames cannot hide one another.
  Missing output or a GDS with no recursive polygon geometry fails, as do build
  exceptions and timeouts. Every remaining schematic is attempted after a build
  failure. Each build has a 600-second timeout; the entire step has a 30-minute
  limit, so it may stop before all paths finish. The collector compares the
  report with a fresh ZIP inventory and rejects missing, duplicate, unexpected,
  or non-passing results. A missing helper, unreadable archive, malformed report,
  or partial timed-out run cannot publish passed-test evidence. Schematics and
  their statuses appear in the job summary and in `summary.json`; missing-input
  diagnostics preserve check outcomes rather than aborting the collector.
- All selected notebooks are attempted, collecting failures before failing.
  Paths matching `hfss_|hfss-|matlab_|matlab-|_meep|meep_` are excluded and
  listed, as are `skip-execution`-tagged cell counts and full `gfp test`
  `SKIPPED` lines. DRC smoke-tests `sample_drc_errors.py` when present; absence
  is listed as an exclusion. DRC expects errors unless `allow-zero-errors` is
  set, retries the service, and redacts the key from report logs. Fixture lookup,
  cell building, DRC, verification, redaction, and report upload run in both
  modes and are always diagnostic, never required. Non-success outcomes emit
  `::warning::` with the project and step and appear as `failed (not blocking)`,
  `skipped (not blocking)`, or the corresponding outcome in the summary. DRC
  never fails either mode's job or withholds passed-test evidence: passing all
  non-DRC checks in released mode is sufficient for upload eligibility.
- Check steps continue to collect results; the final summary table and
  exclusions determine job failure, rather than silently hiding failures.
  Project matrices do not fail fast, and empty project lists skip consumers.

The public mirror includes the same schematic helper, tests, build step, and
blocking result gate. Public/private sync markers select helper downloads: the
private variant uses authenticated `gh api`; the public variant uses `curl` from
the public mirror and needs no private script-read token. Changes to the source
repository's default branch trigger a sync PR into the public mirror. Validate that projected
tree with the actual sync exclusions and `keep="public"` marker resolution before
relying on the mirror's CI; running only the private suite is not equivalent.

Canonical check names are `test-sample-projects / test / Test <dir>` for the
editable caller and `released / test / Test <dir>` for the released caller.
Only editable checks feed the release gate; released failures are visible red
checks that withhold that project's upload, not a merge gate.

### Public upload boundary

The public entry point has no upload inputs/job and needs no mirror token.
It only tests and publishes artifacts. A private central service polls
allowlisted public repos' passed released-mode artifacts and uploads the exact
ZIP without executing their code under an admin key. Its optional downstream
mirror separately omits top-level `build/`; the portal ZIP strips nothing.

### Caller migration

`check-template-drift` deploys both `sample-projects-editable.yml` and
`sample-projects-released.yml` only when root `*--sample-projects/` exists,
and deletes deprecated `sample-projects.yml` and `sample-project-upload.yml`
callers. The maintainer re-syncs every PDK repo immediately after merge; until
then old callers fail with “workflow not found”. Keep the editable caller's
job id `test-sample-projects` without `name:` so the release gate still matches;
released uses `released`. The gate paginates check runs, fails on missing
editable checks when discoverable sample-project pyprojects exist on main HEAD,
and fails on unfinished matching checks with a retry instruction.


## Example Usage

```yaml
# .github/workflows/test_code.yml (in a PDK repo)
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
```
