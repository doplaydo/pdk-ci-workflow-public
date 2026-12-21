"""Tests for workflow YAML validity and conventions.

Validates that all ``.yml`` files in ``.github/workflows/`` and
``templates/.github/workflows/`` are well-formed YAML, follow naming
conventions, and — for templates — act as thin callers into the centralised
reusable workflows.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

from hooks._utils import apply_sync_markers

# Repo root is two levels up from tests/
REPO_ROOT = Path(__file__).resolve().parent.parent

WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"
TEMPLATES_DIR = REPO_ROOT / "templates" / ".github" / "workflows"


def _load_yaml(path: Path) -> Any:
    """Load a YAML file and return its parsed content."""
    with open(path) as f:
        return yaml.safe_load(f)


def _all_workflow_files(directory: Path) -> list[Path]:
    """Return all .yml files in *directory*, sorted by name."""
    if not directory.is_dir():
        return []
    return sorted(directory.glob("*.yml"))


# ── Centralised workflows (.github/workflows/) ─────────────────────


class TestCentralWorkflowYaml:
    """Validate YAML files in .github/workflows/."""

    def test_workflows_dir_exists(self) -> None:
        assert WORKFLOWS_DIR.is_dir(), f"{WORKFLOWS_DIR} does not exist"

    def test_all_files_are_valid_yaml(self) -> None:
        for path in _all_workflow_files(WORKFLOWS_DIR):
            data = _load_yaml(path)
            assert data is not None, f"{path.name} parsed as empty/null"

    def test_reusable_workflows_have_workflow_call(self) -> None:
        """Reusable workflows (called by templates) must trigger on
        ``workflow_call``."""
        for path in _all_workflow_files(WORKFLOWS_DIR):
            data = _load_yaml(path)
            if data is None:
                continue
            on = data.get("on") or data.get(True)  # YAML parses `on:` as True
            if on is None:
                continue
            # If the workflow has workflow_call, verify it's valid
            if isinstance(on, dict) and "workflow_call" in on:
                # workflow_call can be None or a dict — both are acceptable
                assert isinstance(on["workflow_call"], (type(None), dict)), (
                    f"{path.name}: workflow_call value must be null or a mapping"
                )

    def test_every_workflow_has_name(self) -> None:
        for path in _all_workflow_files(WORKFLOWS_DIR):
            if path.name == "README.md":
                continue
            data = _load_yaml(path)
            assert data is not None, f"{path.name} parsed as empty"
            assert "name" in data, f"{path.name} is missing a 'name' field"

    def test_every_workflow_has_on_trigger(self) -> None:
        for path in _all_workflow_files(WORKFLOWS_DIR):
            data = _load_yaml(path)
            if data is None:
                continue
            on = data.get("on") or data.get(True)
            assert on is not None, f"{path.name} is missing an 'on' trigger"


# ── Template workflows (templates/.github/workflows/) ──────────────


class TestTemplateWorkflowYaml:
    """Validate YAML files in templates/.github/workflows/."""

    def test_templates_dir_exists(self) -> None:
        assert TEMPLATES_DIR.is_dir(), f"{TEMPLATES_DIR} does not exist"

    def test_all_templates_are_valid_yaml(self) -> None:
        for path in _all_workflow_files(TEMPLATES_DIR):
            data = _load_yaml(path)
            assert data is not None, f"{path.name} parsed as empty/null"

    def test_every_template_has_name(self) -> None:
        for path in _all_workflow_files(TEMPLATES_DIR):
            data = _load_yaml(path)
            assert data is not None, f"{path.name} parsed as empty"
            assert "name" in data, f"{path.name} is missing a 'name' field"

    def test_templates_use_uses_directive(self) -> None:
        """Template workflows should be thin callers that delegate via
        ``uses:`` in their job definitions."""
        for path in _all_workflow_files(TEMPLATES_DIR):
            data = _load_yaml(path)
            if data is None or "jobs" not in data:
                continue
            jobs = data["jobs"]
            has_uses = any(
                "uses" in job for job in jobs.values() if isinstance(job, dict)
            )
            assert has_uses, (
                f"{path.name} has no job with 'uses:' — templates should be "
                f"thin callers into centralised reusable workflows"
            )

    def test_templates_reference_pdk_ci_workflow(self) -> None:
        """Template ``uses:`` values should reference the central CI
        workflows repo or ``doplaydo/infra``."""
        allowed_orgs = ("doplaydo/pdk-ci-workflow-public", "doplaydo/infra")
        for path in _all_workflow_files(TEMPLATES_DIR):
            data = _load_yaml(path)
            if data is None or "jobs" not in data:
                continue
            for job_name, job in data["jobs"].items():
                if not isinstance(job, dict):
                    continue
                uses = job.get("uses", "")
                if not uses:
                    continue
                assert any(uses.startswith(org) for org in allowed_orgs), (
                    f"{path.name} job '{job_name}' uses '{uses}' which does "
                    f"not reference {allowed_orgs}"
                )


# ── Marker resolution ──────────────────────────────────────────────


@pytest.mark.parametrize("keep", ["private", "public"])
@pytest.mark.parametrize(
    "path",
    _all_workflow_files(WORKFLOWS_DIR) + _all_workflow_files(TEMPLATES_DIR),
    ids=lambda p: f"{p.parent.parent.parent.name}-{p.name}",
)
def test_workflows_stay_valid_yaml_after_marker_resolution(
    path: Path, keep: str
) -> None:
    """A workflow that parses in this repo can still be broken for the other
    audience: wrapping only the *entries* under a mapping key (``secrets:``,
    ``with:``) in SYNC-PRIVATE leaves that key dangling once the region is
    dropped. Wrap the key itself in that case.
    """
    resolved = apply_sync_markers(path.read_text(), keep=keep)
    # Only the marker syntax must be gone; prose that merely names the markers
    # (as release.yml does in a comment) is fine.
    markers = (
        "SYNC-PRIVATE:begin",
        "SYNC-PRIVATE:end",
        "SYNC-PUBLIC:begin",
        "SYNC-PUBLIC:end",
    )
    leftover = [marker for marker in markers if marker in resolved]
    assert not leftover, (
        f"{path.name}: {leftover} survived resolution for the {keep} audience"
    )
    try:
        data = yaml.safe_load(resolved)
    except yaml.YAMLError as error:  # pragma: no cover - failure path
        raise AssertionError(
            f"{path.name} is not valid YAML for the {keep} audience: {error}"
        ) from error
    assert data is not None, (
        f"{path.name} resolved to an empty document for the {keep} audience"
    )




def test_badge_push_fetch_is_guarded_against_missing_remote_branch() -> None:
    """The badge-push retry loop's ``git fetch origin badges`` must not
    abort the whole step under GitHub Actions' default errexit shell when
    the ``badges`` branch doesn't exist yet on the remote (first-ever run
    for a repo) -- see #249.

    ``git fetch origin badges`` exits 128 if the remote ref is missing.
    Only ``2>/dev/null`` (stderr) was ever redirected -- the exit code was
    not -- so under ``set -e`` the script aborted on that line before the
    next line's ``git rev-parse --verify origin/badges`` fallback check
    (which already correctly distinguishes "branch exists" from "branch
    missing") ever ran. ``|| true`` on the fetch is the fix; the fallback
    logic below it needs no change.
    """
    affected_files = (
        WORKFLOWS_DIR / "drc.yml",
        WORKFLOWS_DIR / "update_badges.yml",
    )
    for path in affected_files:
        text = path.read_text()
        assert "git fetch origin badges 2>/dev/null || true" in text, (
            f"{path.name} is missing the `|| true` guard on "
            "`git fetch origin badges` -- errexit will abort the badge-push "
            "step on a repo's first-ever run, before the orphan-branch "
            "fallback ever executes (see #249)"
        )


def test_badge_push_fetch_guard_survives_errexit(tmp_path: Path) -> None:
    """Execute the actual guarded fetch line under GitHub Actions' default
    errexit shell (`bash -eo pipefail`) against a scratch remote with no
    `badges` ref, proving the fix survives real bash semantics -- not just
    a substring match in the YAML text (see #249 review discussion)."""
    remote = tmp_path / "remote.git"
    work = tmp_path / "work"
    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
    subprocess.run(["git", "clone", "-q", str(remote), str(work)], check=True)
    subprocess.run(
        ["git", "config", "user.email", "test@test.com"], cwd=work, check=True
    )
    subprocess.run(["git", "config", "user.name", "Test"], cwd=work, check=True)
    subprocess.run(
        ["git", "commit", "--allow-empty", "-q", "-m", "init"], cwd=work, check=True
    )
    subprocess.run(["git", "push", "-q", "origin", "HEAD:main"], cwd=work, check=True)

    snippet = """
git fetch origin badges 2>/dev/null || true
echo "reached rev-parse check"
if git rev-parse --verify origin/badges >/dev/null 2>&1; then
  echo "branch exists"
else
  echo "branch missing -- would create orphan"
fi
"""
    result = subprocess.run(
        ["bash", "-eo", "pipefail", "-c", snippet],
        cwd=work,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    assert "reached rev-parse check" in result.stdout
    assert "branch missing" in result.stdout


def test_editable_caller_job_matches_release_gate() -> None:
    data = _load_yaml(TEMPLATES_DIR / "sample-projects-editable.yml")
    job = data["jobs"]["test-sample-projects"]
    assert "name" not in job
    assert job["with"]["pdk_source"] == "editable"
    assert data["name"] == "Sample projects · editable PDK"


def test_released_caller_does_not_match_release_gate() -> None:
    data = _load_yaml(TEMPLATES_DIR / "sample-projects-released.yml")
    assert list(data["jobs"]) == ["released"]
    assert data["jobs"]["released"]["with"]["pdk_source"] == "released"
    assert data["name"] == "Sample projects · released PDK"


def test_public_sample_projects_has_no_upload_job() -> None:
    text = apply_sync_markers(
        (WORKFLOWS_DIR / "sample-projects.yml").read_text(), keep="public"
    )
    data = yaml.safe_load(text)
    assert "upload" not in data["jobs"]
    assert "upload" not in data[True]["workflow_call"]["inputs"]
    assert "upload_dry_run" not in data[True]["workflow_call"]["inputs"]
    assert "PDK_CI_WORKFLOW_TOKEN" not in text




def test_shared_suite_collects_checks_before_passed_artifact() -> None:
    data = _load_yaml(WORKFLOWS_DIR / "sample-project-test.yml")
    job = data["jobs"]["test"]
    assert job["if"] == "inputs.projects != '[]'"
    assert job["strategy"]["fail-fast"] is False
    assert job["name"] == "Test ${{ matrix.project.project_dir }}"
    steps = job["steps"]
    result = next(step for step in steps if step.get("id") == "result")
    passed = next(step for step in steps if step.get("id") == "passed")
    assert steps.index(result) < steps.index(passed)
    assert "steps.result.outputs.ok == 'true'" in passed["if"]
    assert passed["with"]["retention-days"] == 7
    assert 'sample_project_ci.py" summary' in steps[-1]["run"]
    for step in steps[: steps.index(result)]:
        if "id" in step:
            assert step.get("continue-on-error") is True, step
    assert "--no-sources" not in (WORKFLOWS_DIR / "sample-project-test.yml").read_text()


@pytest.mark.parametrize("pdk_source", ["editable", "released"])
@pytest.mark.parametrize("fixture", ["true", "false"])
def test_sample_project_suite_result_gate_and_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pdk_source: str, fixture: str
) -> None:
    """Run the actual collector/final shell; every required failure closes the gate."""
    import json
    import os
    import shutil

    steps = _load_yaml(WORKFLOWS_DIR / "sample-project-test.yml")["jobs"]["test"][
        "steps"
    ]
    collector = next(step for step in steps if step.get("id") == "result")
    final = steps[-1]
    shutil.copy(REPO_ROOT / "scripts/sample_project_ci.py", tmp_path)
    shutil.copy(REPO_ROOT / "scripts/build_schematics.py", tmp_path)
    import zipfile

    (tmp_path / "package").mkdir()
    with zipfile.ZipFile(tmp_path / "package/sample-project.zip", "w") as archive:
        archive.writestr("nested/demo.gsch", "{}")
    (tmp_path / "schematics.json").write_text(
        json.dumps(
            {
                "discovered": ["nested/demo.gsch"],
                "results": [{"path": "nested/demo.gsch", "status": "passed"}],
            }
        )
    )
    (tmp_path / "tested").mkdir()
    (tmp_path / "bin").mkdir()
    uv = tmp_path / "bin/uv"
    uv.write_text(
        '#!/bin/bash\nshift 4\nexec "' + shutil.which("python3") + '" "${@:2}"\n'
    )
    uv.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path / "bin") + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    monkeypatch.setenv("PDK_SOURCE", pdk_source)
    monkeypatch.setenv("PROJECT_DIR", "examplepdk--sample-projects/demo")
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "output"))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary"))
    outcomes = {
        step["id"]: {"outcome": "success"}
        for step in steps[: steps.index(collector)]
        if "id" in step
    }
    outcomes["drc-fixture"]["outputs"] = {"present": fixture}
    if pdk_source == "released":
        for name in ("checkout", "editable"):
            outcomes[name]["outcome"] = "skipped"
    if fixture == "false":
        for name in ("build-cell", "drc", "drc-verify", "drc-report"):
            outcomes[name]["outcome"] = "skipped"
    (tmp_path / "test-all.log").write_text("  SKIPPED cell_requires_args  \n")
    (tmp_path / "notebooks.json").write_text(
        json.dumps(
            {
                "run": ["demo.ipynb"],
                "excluded": ["hfss_demo.ipynb"],
                "failed": [],
                "skip_execution": {"demo.ipynb": 2},
            }
        )
    )

    collector_stdout = []

    def collect() -> dict:
        monkeypatch.setenv("STEPS", json.dumps(outcomes))
        result = subprocess.run(
            ["bash", "-eo", "pipefail", "-c", collector["run"]],
            cwd=tmp_path,
            check=False,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stderr
        collector_stdout.append(result.stdout)
        return json.loads((tmp_path / "tested/summary.json").read_text())

    report = collect()
    assert (tmp_path / "output").read_text().endswith("ok=true\n")
    assert "SKIPPED cell_requires_args" in report["exclusions"]
    assert ("DRC: no sample_drc_errors.py fixture" in report["exclusions"]) == (
        fixture == "false"
    )
    drc_checks = {"drc-fixture", "redact"}
    if fixture == "true":
        drc_checks.update({"build-cell", "drc", "drc-verify", "drc-report"})
    assert drc_checks <= report["checks"].keys()
    passed = next(step for step in steps if step.get("id") == "passed")
    assert "steps.result.outputs.ok == 'true'" in passed["if"]
    for name in sorted(drc_checks):
        for outcome in ("failure", "skipped", "missing"):
            if outcome == "missing":
                saved = outcomes.pop(name)
            else:
                outcomes[name]["outcome"] = outcome
            failed_report = collect()
            # This is the same output that enables passed-test artifact publication.
            assert (tmp_path / "output").read_text().endswith("ok=true\n"), name
            label = "failed" if outcome == "failure" else outcome
            assert failed_report["checks"][name] == f"{label} (not blocking)"
            warning = collector_stdout[-1]
            assert "::warning::examplepdk--sample-projects/demo" in warning
            assert f"DRC step {name}: {label} (not blocking)" in warning
            monkeypatch.setenv("OK", "true")
            monkeypatch.setenv("PUBLISHED", "success")
            result = subprocess.run(
                ["bash", "-eo", "pipefail", "-c", final["run"]],
                cwd=tmp_path,
                check=False,
                capture_output=True,
                text=True,
            )
            assert result.returncode == 0, result.stderr
            assert (
                f"| {name} | {label} (not blocking) |"
                in (tmp_path / "summary").read_text()
            )
            if outcome == "missing":
                outcomes[name] = saved
            outcomes[name]["outcome"] = "success"
    for name in report["checks"]:
        if name in drc_checks or name == "schematic-inventory":
            continue
        for failure in ("failure", "skipped"):
            outcomes[name]["outcome"] = failure
            collect()
            assert (tmp_path / "output").read_text().endswith("ok=false\n"), name
        outcomes[name]["outcome"] = "success"
        missing = outcomes.pop(name)
        collect()
        assert (tmp_path / "output").read_text().endswith("ok=false\n"), name
        outcomes[name] = missing
    path = tmp_path / "schematics.json"
    original = path.read_text()
    for broken in (
        "{}",
        '{"discovered": ["nested/demo.gsch"], "results": []}',
        '{"results": null}',
    ):
        path.write_text(broken)
        collect()
        assert (tmp_path / "output").read_text().endswith("ok=false\n")
    path.unlink()
    collect()
    assert (tmp_path / "output").read_text().endswith("ok=false\n")
    path.write_text(original)
    for missing in (
        "build_schematics.py",
        "package/sample-project.zip",
        "sample_project_ci.py",
    ):
        path = tmp_path / missing
        content = path.read_bytes()
        path.unlink()
        # Avoid Python's timestamp/size-based bytecode cache hiding a missing helper.
        shutil.rmtree(tmp_path / "__pycache__", ignore_errors=True)
        outcomes["scripts"]["outcome"] = "failure"
        report = collect()
        assert (tmp_path / "output").read_text().endswith("ok=false\n")
        assert report["checks"]["scripts"] == "failure"
        assert (tmp_path / "checks.json").is_file()
        if missing != "sample_project_ci.py":
            assert report["checks"]["schematic-inventory"] == "failure"
        path.write_bytes(content)
        outcomes["scripts"]["outcome"] = "success"
    collect()
    for ok, published, expected in [
        ("true", "success", 0),
        ("false", "skipped", 1),
        ("true", "failure", 1),
    ]:
        monkeypatch.setenv("OK", ok)
        monkeypatch.setenv("PUBLISHED", published)
        result = subprocess.run(
            ["bash", "-eo", "pipefail", "-c", final["run"]], cwd=tmp_path, check=False
        )
        assert result.returncode == expected
    summary = (tmp_path / "summary").read_text()
    assert "hfss_demo.ipynb" in summary
    assert "demo.ipynb: 2 skip-execution cells" in summary
    assert "SKIPPED cell_requires_args" in summary


SAMPLE_PROJECT_AUDIENCES = ["public"]


@pytest.mark.parametrize("keep", SAMPLE_PROJECT_AUDIENCES)
def test_sample_project_drc_steps_run_in_both_modes(keep: str) -> None:
    text = apply_sync_markers(
        (WORKFLOWS_DIR / "sample-project-test.yml").read_text(), keep=keep
    )
    steps = {
        step["id"]: step
        for step in yaml.safe_load(text)["jobs"]["test"]["steps"]
        if "id" in step
    }
    for name in (
        "drc-fixture",
        "build-cell",
        "drc",
        "drc-verify",
        "redact",
        "drc-report",
    ):
        assert "pdk_source" not in steps[name].get("if", "")
        assert "PDK_SOURCE" not in steps[name].get("if", "")
        assert steps[name]["continue-on-error"] is True


def test_sample_project_suite_install_modes_and_runtime_pins() -> None:
    text = (WORKFLOWS_DIR / "sample-project-test.yml").read_text()
    data = yaml.safe_load(text)
    steps = {step["id"]: step for step in data["jobs"]["test"]["steps"] if "id" in step}
    assert steps["checkout"]["with"]["ref"] == "${{ github.sha }}"
    assert steps["checkout"]["if"] == "inputs.pdk_source == 'editable'"
    assert steps["editable"]["if"] == "inputs.pdk_source == 'editable'"
    assert "meta['pdk_distribution']}={checkout}" in steps["editable"]["run"]
    assert "uv sync --no-dev" in steps["install-minimal"]["run"]
    assert "uv sync --all-extras --all-groups" in steps["install-all"]["run"]
    assert steps["test-minimal"]["run"].startswith("uv run --no-sync gfp test -v")
    assert steps["test-all"]["run"].startswith("uv run --no-sync gfp test -v")
    assert '--out "$RUNNER_TEMP/notebooks.json"' in steps["notebooks"]["run"]
    for keep in SAMPLE_PROJECT_AUDIENCES:
        resolved = apply_sync_markers(text, keep=keep)
        public_steps = {
            step["id"]: step
            for step in yaml.safe_load(resolved)["jobs"]["test"]["steps"]
            if "id" in step
        }
        assert [name for name in public_steps if name.startswith("schematics")] == [
            "schematics"
        ]
        assert public_steps["schematics"]["timeout-minutes"] == 30
        assert "build_schematics.py" in public_steps["scripts"]["run"]
        assert (
            "validate_report(expected, schematic_report)"
            in public_steps["result"]["run"]
        )
        assert "'schematics'" in public_steps["result"]["run"]
        assert "$SCRIPT_REF" in resolved
        if keep == "private":
            assert "?ref=$SCRIPT_REF" in resolved
        else:
            assert "PDK_CI_WORKFLOW_TOKEN" not in resolved
            assert "/$SCRIPT_REF/scripts/$script" in resolved


@pytest.mark.parametrize(
    ("requirement", "exit_code"),
    [
        ("gdsfactoryplus==2.2.502", 1),
        ("gdsfactoryplus @ https://example.com/gfp.whl", 1),
        ("gdsfactoryplus>=2.2,<3", 0),
        ("gdsfactoryplus", 0),
    ],
)
def test_sample_project_checks_shipped_requirements_before_ci_edits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, requirement: str, exit_code: int
) -> None:
    import shutil

    workflow = _load_yaml(WORKFLOWS_DIR / "sample-project-test.yml")
    steps = {
        step["id"]: step for step in workflow["jobs"]["test"]["steps"] if "id" in step
    }
    check = steps["gfp-dependencies"]
    position = list(steps).index
    assert position("extract") < position("scripts") < position("gfp-dependencies")
    assert position("gfp-dependencies") < min(
        position("editable"), position("constraint")
    )
    assert "if" not in check
    assert "'gfp-dependencies'" in steps["result"]["run"]
    assert check["working-directory"] == "${{ runner.temp }}"

    helper = "check_gdsfactoryplus_dependencies.py"
    assert helper in steps["scripts"]["run"]
    shutil.copy(REPO_ROOT / "scripts" / helper, tmp_path)
    project = tmp_path / "project"
    project.mkdir()
    (project / "pyproject.toml").write_text(
        f'[project]\ndependencies = ["acme==1.0", "{requirement}"]\n'
    )
    (project / "uv.lock").write_text(
        '[[package]]\nname = "gdsfactoryplus"\nversion = "2.2.502"\n'
    )
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    result = subprocess.run(
        ["bash", "-ec", check["run"]],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == exit_code, result.stderr
    if exit_code:
        assert "project.dependencies: gdsfactoryplus must be unpinned" in result.stderr


def test_sample_project_suite_prepares_variant_and_replaces_its_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json
    import os
    import shutil

    import tomllib

    steps = _load_yaml(WORKFLOWS_DIR / "sample-project-test.yml")["jobs"]["test"][
        "steps"
    ]
    editable = next(step for step in steps if step.get("id") == "editable")
    checkout = tmp_path / "pdk"
    checkout.mkdir()
    (checkout / "pyproject.toml").write_text('[project]\nname = "examplepdk"\n')
    (checkout / "Makefile").write_text(
        "prepare-cband:\n\tprintf '[project]\\nname = \"examplepdk-cband\"\\n' > pyproject.toml\n"
    )
    (tmp_path / "package").mkdir()
    (tmp_path / "package/meta.json").write_text(
        json.dumps({"pdk_distribution": "examplepdk-cband"})
    )
    project = tmp_path / "project"
    project.mkdir()
    (project / "pyproject.toml").write_text(
        '[project]\nname = "demo"\n[tool.uv.sources]\n'
        'examplepdk-cband = {path = "../.."}\nother = {path = "untouched"}\n'
    )
    shutil.copy(REPO_ROOT / "scripts/sample_project_ci.py", tmp_path)
    (tmp_path / "bin").mkdir()
    uv = tmp_path / "bin/uv"
    uv.write_text(
        '#!/bin/bash\nshift 4\nexec "' + shutil.which("python3") + '" "${@:2}"\n'
    )
    uv.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path / "bin") + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    monkeypatch.setenv("GITHUB_WORKSPACE", str(tmp_path))
    result = subprocess.run(
        ["bash", "-eo", "pipefail", "-c", editable["run"]],
        cwd=project,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert (
        tomllib.loads((checkout / "pyproject.toml").read_text())["project"]["name"]
        == "examplepdk-cband"
    )
    sources = tomllib.loads((project / "pyproject.toml").read_text())["tool"]["uv"][
        "sources"
    ]
    assert sources["examplepdk-cband"] == {"path": str(checkout), "editable": True}
    assert sources["other"] == {"path": "untouched"}


@pytest.mark.parametrize("keep", SAMPLE_PROJECT_AUDIENCES)
def test_sample_project_secrets_match_contract(keep: str) -> None:
    private = keep == "private"
    for filename in ("sample-project-test.yml", "sample-projects.yml"):
        data = yaml.safe_load(
            apply_sync_markers((WORKFLOWS_DIR / filename).read_text(), keep=keep)
        )
        secrets = data[True]["workflow_call"]["secrets"]
        expected = {"GFP_API_KEY": {"required": False}}
        if private:
            expected["PDK_CI_WORKFLOW_TOKEN"] = {"required": False}
            if filename == "sample-projects.yml":
                expected["GSP_SYNC_TOKEN"] = {"required": False}
            expected["GH_APP_PDK_WORKFLOW_PRIVATE_KEY"] = {"required": False}
        assert secrets == expected
    for mode, job_id in [
        ("editable", "test-sample-projects"),
        ("released", "released"),
    ]:
        data = yaml.safe_load(
            apply_sync_markers(
                (TEMPLATES_DIR / f"sample-projects-{mode}.yml").read_text(), keep=keep
            )
        )
        job = data["jobs"][job_id]
        expected = {"GFP_API_KEY": "${{ secrets.GFP_API_KEY }}"}
        if private:
            expected["PDK_CI_WORKFLOW_TOKEN"] = "${{ secrets.PDK_CI_WORKFLOW_TOKEN }}"
            expected["GH_APP_PDK_WORKFLOW_PRIVATE_KEY"] = (
                "${{ secrets.GH_APP_PDK_WORKFLOW_PRIVATE_KEY }}"
            )
            if mode == "released":
                expected["GSP_SYNC_TOKEN"] = "${{ secrets.PDK_CI_WORKFLOW_TOKEN }}"
        assert job["secrets"] == expected
        assert job["with"].get("upload", False) == (private and mode == "released")


@pytest.mark.parametrize(
    "items,allow_zero,expected",
    [(None, False, 1), (0, False, 1), (0, True, 0), (2, False, 0)],
)
def test_sample_project_drc_verification_and_log_redaction(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    items: int | None,
    allow_zero: bool,
    expected: int,
) -> None:
    steps = {
        step["id"]: step
        for step in _load_yaml(WORKFLOWS_DIR / "sample-project-test.yml")["jobs"][
            "test"
        ]["steps"]
        if "id" in step
    }
    (tmp_path / "build/lyrdb").mkdir(parents=True)
    if items is not None:
        (tmp_path / "build/lyrdb/sample_drc_errors.lyrdb").write_text(
            "<item>\n" * items
        )
    (tmp_path / "pyproject.toml").write_text(
        "[tool.gdsfactoryplus.drc]\nallow-zero-errors = "
        + str(allow_zero).lower()
        + "\n"
    )
    result = subprocess.run(
        ["bash", "-eo", "pipefail", "-c", steps["drc-verify"]["run"]],
        cwd=tmp_path,
        check=False,
    )
    assert result.returncode == expected
    monkeypatch.setenv("GFP_API_KEY", "test-only-secret")
    log = tmp_path / "build/drc_attempt_1.log"
    log.write_text("request test-only-secret response")
    result = subprocess.run(
        ["bash", "-eo", "pipefail", "-c", steps["redact"]["run"]],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "test-only-secret" not in result.stdout
    assert log.read_text() == "request *** response"
    assert "steps.redact.outcome == 'success'" in steps["drc-report"]["if"]



def test_claude_review_tolerates_refused_api_key() -> None:
    """A refused ANTHROPIC_API_KEY must warn, not fail the review job."""
    data = _load_yaml(WORKFLOWS_DIR / "claude-pr-review.yml")
    steps = data["jobs"]["review"]["steps"]
    claude = next(s for s in steps if "claude-code-action" in s.get("uses", ""))
    assert claude["id"] == "claude"
    assert claude["continue-on-error"] is True
    gate = steps[-1]
    assert gate["if"] == "steps.claude.outcome == 'failure'"
    assert "total_cost_usd" in gate["run"]
    assert "exit 1" in gate["run"]
    assert "::warning::" in gate["run"]
    assert "gh pr comment" in gate["run"]



def test_claude_review_concurrency_ignores_skipped_events() -> None:
    """Only real review runs may cancel a review in progress.

    Workflow-level concurrency applies before the job's ``if``, so a bot comment
    or a push would cancel the review started on PR open and then skip itself.
    """
    data = _load_yaml(WORKFLOWS_DIR / "claude-pr-review.yml")
    assert "concurrency" not in data
    job = data["jobs"]["review"]
    assert job["concurrency"]["cancel-in-progress"] is True
    assert "claude-pr-review" in job["concurrency"]["group"]

# ── Coverage from the single test_code run ─────────────────────────


def _template(name: str) -> dict:
    return _load_yaml(TEMPLATES_DIR / name)


def _on(data: dict) -> dict:
    return data.get("on") or data.get(True)


def _steps(path: Path, job: str) -> list[dict]:
    return _load_yaml(path)["jobs"][job]["steps"]


def _step(steps: list[dict], name: str) -> dict:
    return next(s for s in steps if s.get("name") == name)


def test_gfp_jobs_opt_in_to_the_gdsfactoryplus_extra() -> None:
    """Open-source PDKs ship gdsfactoryplus as an opt-in extra; the GF+ jobs
    install all extras instead of requiring a dev-group self-reference."""
    path = WORKFLOWS_DIR / "test_code.yml"
    run = _step(_steps(path, "test_gfp"), "Test with pytest")["run"]
    assert run == "uv run --all-extras gfp test"
    run = _step(_steps(path, "test_gfp_no_dev"), "Install gdsfactoryplus")["run"]
    assert "uv export --frozen --no-hashes --all-extras" in run
    # `xargs` would split an environment marker into separate arguments.
    assert "xargs" not in run
    assert run.endswith("uv pip install -r -")


def test_test_code_uploads_coverage_from_its_own_run() -> None:
    """``make test`` runs once with coverage and uploads ``coverage.xml``;
    the coverage and badge workflows consume that artifact."""
    steps = _steps(WORKFLOWS_DIR / "test_code.yml", "test_code")
    names = [s.get("name") for s in steps]
    assert names.index("Enable coverage") < names.index("Test with pytest")
    assert names.index("Test with pytest") < names.index("Upload coverage report")

    enable = _step(steps, "Enable coverage")["run"]
    assert 'import pytest_cov' in enable
    assert "::warning::" in enable, "missing pytest-cov must warn, not fail"
    assert "--cov-append" in enable and "--cov-report=xml" in enable
    assert "PYTEST_ADDOPTS=" in enable and "GITHUB_ENV" in enable
    assert "--cov-append -q" not in enable, "must not change the required check's output"

    upload = _step(steps, "Upload coverage report")
    assert upload["if"] == "steps.cov.outputs.enabled == 'true'"
    assert upload["with"]["name"] == "coverage-xml"
    assert upload["with"]["path"] == "coverage.xml"


def test_enable_coverage_skips_without_pytest_cov(tmp_path: Path) -> None:
    """Run the real step with a ``uv`` stub whose environment lacks
    pytest-cov: it must exit 0, warn, and leave PYTEST_ADDOPTS unset."""
    run = _step(_steps(WORKFLOWS_DIR / "test_code.yml", "test_code"), "Enable coverage")[
        "run"
    ]
    bindir = tmp_path / "bin"
    bindir.mkdir()
    uv = bindir / "uv"
    uv.write_text("#!/bin/sh\nexit 1\n")
    uv.chmod(0o755)
    env_file, out_file = tmp_path / "env", tmp_path / "out"
    env_file.touch()
    out_file.touch()
    proc = subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", run],
        cwd=tmp_path,
        env={
            "PATH": f"{bindir}:/usr/bin:/bin",
            "GITHUB_ENV": str(env_file),
            "GITHUB_OUTPUT": str(out_file),
        },
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert "::warning::pytest-cov" in proc.stdout
    assert env_file.read_text() == ""
    assert out_file.read_text() == ""


def test_enable_coverage_skips_without_pdk_name(tmp_path: Path) -> None:
    """With pytest-cov present but no ``[tool.gdsfactoryplus.pdk].name``,
    the step must warn and skip instead of emitting a bare ``--cov=``."""
    run = _step(_steps(WORKFLOWS_DIR / "test_code.yml", "test_code"), "Enable coverage")[
        "run"
    ]
    bindir = tmp_path / "bin"
    bindir.mkdir()
    uv = bindir / "uv"
    # `uv run --no-sync python -c ...` succeeds; the pkg lookup prints nothing.
    uv.write_text("#!/bin/sh\nexit 0\n")
    uv.chmod(0o755)
    env_file, out_file = tmp_path / "env", tmp_path / "out"
    env_file.touch()
    out_file.touch()
    proc = subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", run],
        cwd=tmp_path,
        env={
            "PATH": f"{bindir}:/usr/bin:/bin",
            "GITHUB_ENV": str(env_file),
            "GITHUB_OUTPUT": str(out_file),
        },
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert "::warning::[tool.gdsfactoryplus.pdk].name" in proc.stdout
    assert env_file.read_text() == ""
    assert out_file.read_text() == ""


def test_coverage_is_a_needs_job_of_test_code() -> None:
    """The required ``coverage / coverage`` check is the ``coverage`` job of
    the Test code run itself: caller job ``coverage`` calling a workflow whose
    job is ``coverage``, after ``test``, with a read-only token."""
    data = _template("test_code.yml")
    job = data["jobs"]["coverage"]
    assert job["needs"] == "test"
    # A plain needs: job is skipped when a test job fails, and a skipped
    # required check passes. It must run and fail instead.
    assert job["if"] == "${{ !cancelled() }}"
    assert job["permissions"] == {"contents": "read"}
    assert job["uses"].endswith("/.github/workflows/test_coverage.yml@main")
    assert "coverage" in _load_yaml(WORKFLOWS_DIR / "test_coverage.yml")["jobs"]
    assert set(data["jobs"]) == {"test", "coverage", "model-checks", "model-regression"}


def test_standalone_coverage_wrapper_is_retired() -> None:
    from hooks.check_template_drift import DEPRECATED_TEMPLATES, TEMPLATES

    rel = ".github/workflows/test_coverage.yml"
    assert not (TEMPLATES_DIR / "test_coverage.yml").exists()
    assert rel not in TEMPLATES
    assert rel in DEPRECATED_TEMPLATES


def test_coverage_reusable_downloads_from_the_same_run() -> None:
    path = WORKFLOWS_DIR / "test_coverage.yml"
    data = _load_yaml(path)
    assert "permissions" not in data, (
        "a called workflow asking for more than its caller grants fails to "
        "start; inherit the caller's token instead"
    )
    group = data["concurrency"]["group"]
    assert "github.event.workflow_run.id" in group, (
        "legacy wrapper: workflow_run always has the default branch as its "
        "ref; a ref-keyed group would let different PRs' reports cancel each other"
    )
    steps = data["jobs"]["coverage"]["steps"]
    assert not any(
        line.strip().startswith("make ")
        for st in steps
        for line in str(st.get("run", "")).splitlines()
    ), (
        "coverage reuses test_code's report; it never re-runs the suite"
    )
    download = _step(steps, "Download coverage report from test_code")
    assert download["uses"].startswith("actions/download-artifact@")
    assert download["with"] == {"name": "coverage-xml"}
    assert download["if"] == "github.event_name != 'workflow_run'"
    assert download["continue-on-error"] is True, (
        "a missing artifact must reach the check step's explicit error"
    )
    assert "github-token" not in download.get("with", {})
    # Status writes are confined to the legacy workflow_run wrapper.
    for step in steps:
        if "statuses" in str(step.get("run", "")):
            assert "github.event_name == 'workflow_run'" in step["if"]


@pytest.mark.parametrize(
    ("report", "event", "code", "out"),
    [
        ('<coverage line-rate="0.425"/>', "pull_request", 0, "Line coverage: 42.5%"),
        (None, "pull_request", 1, "::error::No coverage report"),
        ("not xml", "push", 1, "::error::Invalid coverage report (ParseError"),
        ('<coverage branch-rate="1"/>', "pull_request", 1, "::error::Invalid coverage report (KeyError"),
        ('<coverage line-rate="nan"/>', "pull_request", 1, "::error::Invalid coverage report"),
        ('<coverage line-rate="1.5"/>', "pull_request", 1, "outside [0, 1]"),
        ('<report line-rate="0.5"/>', "pull_request", 1, "not <coverage>"),
        # Legacy workflow_run wrapper: the verdict is in the commit status,
        # the run on the default branch must not go red.
        (None, "workflow_run", 0, "::warning::No coverage report"),
    ],
)
@pytest.mark.parametrize("download", ["success", "failure"])
def test_coverage_check_fails_on_missing_or_invalid_report(
    tmp_path: Path, report: str | None, event: str, code: int, out: str, download: str
) -> None:
    step = _step(
        _steps(WORKFLOWS_DIR / "test_coverage.yml", "coverage"), "Check coverage report"
    )
    assert step["if"] == "always()"
    assert step["shell"] == "python3 {0}"
    if report is not None:
        (tmp_path / "coverage.xml").write_text(report)
    summary = tmp_path / "summary.md"
    script = tmp_path / "check.py"
    script.write_text(step["run"])
    proc = subprocess.run(
        ["python3", str(script)],
        cwd=tmp_path,
        env={
            "GITHUB_EVENT_NAME": event,
            "GITHUB_STEP_SUMMARY": str(summary),
            "DOWNLOAD_OUTCOME": download,
        },
        capture_output=True,
        text=True,
    )
    assert proc.returncode == code, proc.stdout + proc.stderr
    assert out in proc.stdout
    assert summary.read_text().startswith("## Test Coverage")
    # A failed download is surfaced, not silently reported as failed tests.
    hint = "The download step failed"
    assert (hint in proc.stdout) == (report is None and download == "failure")


@pytest.mark.parametrize(
    ("report", "conclusion", "state", "description"),
    [
        ('<coverage line-rate="0.425"/>', "failure", "success", "Line coverage: 42.5%"),
        ("not xml", "success", "success", "Coverage report unreadable"),
        (None, "success", "success", "No coverage report from Test code"),
        (None, "failure", "failure", "Test code failure, no coverage report"),
    ],
)
def test_legacy_wrapper_still_reports_required_status(
    tmp_path: Path,
    report: str | None,
    conclusion: str,
    state: str,
    description: str,
) -> None:
    """Transition path: a PDK repo still carrying the workflow_run wrapper
    keeps getting ``coverage / coverage`` as a commit status until
    check-template-drift deletes the wrapper. Run with a ``gh`` stub."""
    steps = _steps(WORKFLOWS_DIR / "test_coverage.yml", "coverage")
    step = _step(steps, "Report coverage status on the tested commit")
    assert step["if"] == "always() && github.event_name == 'workflow_run'"
    bindir = tmp_path / "bin"
    bindir.mkdir()
    gh = bindir / "gh"
    log = tmp_path / "gh.log"
    gh.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > {log}\n')
    gh.chmod(0o755)
    if report is not None:
        (tmp_path / "coverage.xml").write_text(report)
    proc = subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", step["run"]],
        cwd=tmp_path,
        env={
            "PATH": f"{bindir}:/usr/bin:/bin",
            "GITHUB_REPOSITORY": "org/pdk",
            "HEAD_SHA": "abc123",
            "CONCLUSION": conclusion,
            "TARGET_URL": "https://example.invalid/run",
        },
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    args = log.read_text().splitlines()
    assert "repos/org/pdk/statuses/abc123" in args
    assert "context=coverage / coverage" in args
    assert f"state={state}" in args
    assert f"description={description}" in args


def test_coverage_status_soft_fails_without_statuses_permission(
    tmp_path: Path,
) -> None:
    """Transition path: a legacy wrapper that predates ``statuses: write``
    must still get its coverage summary; a refused post warns, not fails."""
    steps = _steps(WORKFLOWS_DIR / "test_coverage.yml", "coverage")
    run = _step(steps, "Report coverage status on the tested commit")["run"]
    bindir = tmp_path / "bin"
    bindir.mkdir()
    gh = bindir / "gh"
    gh.write_text("#!/bin/sh\necho 'HTTP 403' >&2\nexit 1\n")
    gh.chmod(0o755)
    proc = subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", run],
        cwd=tmp_path,
        env={
            "PATH": f"{bindir}:/usr/bin:/bin",
            "GITHUB_REPOSITORY": "org/pdk",
            "HEAD_SHA": "abc123",
            "CONCLUSION": "success",
            "TARGET_URL": "https://example.invalid/run",
        },
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert "::warning::Could not post the coverage status" in proc.stdout


def test_badges_template_follows_test_code_and_keeps_cron() -> None:
    test_code_name = _template("test_code.yml")["name"]
    on = _on(_template("update_badges.yml"))
    assert on["workflow_run"] == {
        "workflows": [test_code_name],
        "types": ["completed"],
    }
    assert "schedule" in on and "workflow_dispatch" in on
    assert "push" not in on, "push races Test code and reads the previous artifact"
    perms = _template("update_badges.yml")["jobs"]["badges"]["permissions"]
    assert perms["actions"] == "read" and perms["contents"] == "write"


def test_badges_publish_only_main_push_runs() -> None:
    data = _load_yaml(WORKFLOWS_DIR / "update_badges.yml")
    assert data["permissions"]["actions"] == "read"
    cond = data["jobs"]["badges"]["if"]
    for clause in (
        "github.event_name != 'workflow_run'",
        "github.event.workflow_run.conclusion == 'success'",
        "github.event.workflow_run.event == 'push'",
        "github.event.workflow_run.head_branch == 'main'",
        "github.event.workflow_run.head_repository.full_name == github.repository",
    ):
        assert clause in cond, f"badges job condition is missing {clause!r}"


def test_badges_concurrency_keeps_pr_runs_out_of_the_main_group() -> None:
    """On workflow_run the ref is always the default branch; runs that can't
    publish must not share (and cancel) the main badge run's group."""
    data = _load_yaml(WORKFLOWS_DIR / "update_badges.yml")
    group, cond = data["concurrency"]["group"], data["jobs"]["badges"]["if"]
    assert "github.event.workflow_run.id" in group
    # Only a run that will actually publish may join (and cancel within) the
    # ref group, so the group mirrors every clause of the job condition.
    for clause in (
        "github.event_name != 'workflow_run'",
        "github.event.workflow_run.conclusion == 'success'",
        "github.event.workflow_run.event == 'push'",
        "github.event.workflow_run.head_branch == 'main'",
        "github.event.workflow_run.head_repository.full_name == github.repository",
    ):
        assert clause in cond and clause in group, clause


def test_badges_do_not_rerun_the_suite() -> None:
    text = (WORKFLOWS_DIR / "update_badges.yml").read_text()
    assert "make test" not in text
    fetch = _step(
        _steps(WORKFLOWS_DIR / "update_badges.yml", "badges"),
        "Fetch coverage report from Test code",
    )["run"]
    assert "--workflow test_code.yml" in fetch
    assert "--branch main" in fetch and "--status success" in fetch
    assert "gh run download" in fetch


def test_badges_keep_filenames_and_previous_coverage() -> None:
    """Downstream scrapers read these exact filenames from the badges
    branch; a missing coverage report must leave the old coverage.svg
    rather than publish 0%."""
    steps = _steps(WORKFLOWS_DIR / "update_badges.yml", "badges")
    gen = _step(steps, "Generate all badges")["run"]
    for name in ("coverage.svg", "model_coverage.svg", "cells.svg", "issues.svg", "prs.svg"):
        assert f'"{name}"' in gen
    assert "rate = 0\n" not in gen
    push = _step(steps, "Push badges to badges branch")["run"]
    assert 'cp badges/issues.svg badges/prs.svg "$tmp/"' in push
    assert 'for badge in coverage model_coverage cells; do' in push
    assert 'if [ -f "badges/$badge.svg" ]; then cp "badges/$badge.svg" "$tmp/"; fi' in push


def test_model_checks_do_not_rerun_pytest() -> None:
    steps = _steps(WORKFLOWS_DIR / 'model_regression.yml', 'model-regression')
    assert _step(steps, 'Check model JAX jittability')
    assert _step(steps, 'Check model metadata')
    assert not any('make test' in step.get('run', '') for step in steps)


@pytest.mark.parametrize('rate, succeeds', [('0.42', True), ('nan', False), ('1.1', False), (None, False)])
def test_pytest_job_validates_coverage_before_upload(
    tmp_path: Path, rate: str | None, succeeds: bool
) -> None:
    steps = _steps(WORKFLOWS_DIR / 'test_code.yml', 'test_code')
    validate = _step(steps, 'Validate line coverage')
    assert steps.index(validate) < steps.index(_step(steps, 'Upload coverage report'))
    if rate is not None:
        (tmp_path / 'coverage.xml').write_text(f'<coverage line-rate="{rate}"/>')
    summary = tmp_path / 'summary.md'
    result = subprocess.run(
        [sys.executable, '-c', validate['run']], cwd=tmp_path,
        env={**os.environ, 'GITHUB_STEP_SUMMARY': str(summary)}, capture_output=True, text=True,
    )
    assert (result.returncode == 0) is succeeds
    if succeeds:
        assert 'Line coverage: 42.0%' in summary.read_text()
    else:
        assert 'Invalid coverage report' in result.stderr


def test_model_badge_reuses_reporting_artifact_for_same_commit() -> None:
    producer = _steps(WORKFLOWS_DIR / 'model_coverage.yml', 'model-coverage')
    assert _step(producer, 'Upload model coverage data')['with']['name'] == 'model-coverage'
    badges = _steps(WORKFLOWS_DIR / 'update_badges.yml', 'badges')
    fetch = _step(badges, 'Fetch model coverage for this commit')['run']
    assert '--commit "$sha"' in fetch
    assert '--name model-coverage' in fetch
    assert any('model-coverage.json' in step.get('run', '') for step in badges)
    assert not any('make install' in step.get('run', '') for step in badges)


@pytest.mark.parametrize('counts', [None, '{"registered_cells": 20, "relevant_cells": 8, "with_model": 2}'])
def test_model_badge_renders_report_or_leaves_existing_badge_alone(
    tmp_path: Path, counts: str | None
) -> None:
    reports = tmp_path / 'pdk-metrics'
    reports.mkdir()
    if counts is not None:
        (reports / 'model-coverage.json').write_text(counts)
    script = _step(_steps(WORKFLOWS_DIR / 'update_badges.yml', 'badges'), 'Generate all badges')
    subprocess.run(
        [sys.executable, '-c', script['run']], cwd=tmp_path, check=True,
        env={**os.environ, 'RUNNER_TEMP': str(tmp_path), 'PATH': ''},
    )
    badge_dir = tmp_path / 'badges'
    if counts is None:
        assert not (badge_dir / 'model_coverage.svg').exists()
        assert not (badge_dir / 'cells.svg').exists()
    else:
        assert '>25%</text>' in (badge_dir / 'model_coverage.svg').read_text()
        assert '>20</text>' in (badge_dir / 'cells.svg').read_text()


# ── Model regression reads test_code's model test results ──────────


def test_model_regression_is_a_needs_job_of_test_code() -> None:
    """The required ``model-regression / model-regression`` check is a job of
    the Test code run: it waits for test_code and the parallel model-checks
    job and reads their results instead of running the tests again."""
    data = _template("test_code.yml")
    checks = data["jobs"]["model-checks"]
    assert "needs" not in checks, "JAX and metadata checks run in parallel with test_code"
    assert checks["uses"].endswith("/.github/workflows/model_regression.yml@main")
    job = data["jobs"]["model-regression"]
    assert job["needs"] == ["test", "model-checks"]
    # A skipped required check passes; it must run and fail instead.
    assert job["if"] == "${{ !cancelled() }}"
    assert job["permissions"] == {"contents": "read"}
    assert job["uses"].endswith("/.github/workflows/model_test_results.yml@main")
    assert job["with"]["checks-result"] == "${{ needs.model-checks.result }}"
    assert "model-regression" in _load_yaml(WORKFLOWS_DIR / "model_test_results.yml")["jobs"]


def test_standalone_model_regression_wrapper_is_retired() -> None:
    from hooks.check_template_drift import DEPRECATED_TEMPLATES, TEMPLATES

    rel = ".github/workflows/model_regression.yml"
    assert not (TEMPLATES_DIR / "model_regression.yml").exists()
    assert rel not in TEMPLATES
    assert rel in DEPRECATED_TEMPLATES


def test_test_code_records_and_uploads_model_results() -> None:
    steps = _steps(WORKFLOWS_DIR / "test_code.yml", "test_code")
    names = [s.get("name") for s in steps]
    record = names.index("Record model test results")
    assert record < names.index("Test with pytest") < names.index("Upload model test results")
    upload = _step(steps, "Upload model test results")
    assert upload["if"] == "${{ !cancelled() }}"
    assert upload["with"]["name"] == "model-test-results"


def _model_plugin(tmp_path: Path) -> Path:
    import textwrap

    run = _step(_steps(WORKFLOWS_DIR / "test_code.yml", "test_code"), "Record model test results")["run"]
    plugin = run.split("<< 'PYEOF'\n", 1)[1].split("PYEOF\n", 1)[0]
    plugin_dir = tmp_path / "plugin"
    plugin_dir.mkdir()
    (plugin_dir / "pdk_ci_model_results.py").write_text(textwrap.dedent(plugin))
    return plugin_dir


def _run_model_suite(tmp_path: Path, tests: str, make_test: str = "success") -> Path:
    """Run pytest on *tests* with the recording plugin, like test_code does."""
    plugin_dir = _model_plugin(tmp_path)
    project = tmp_path / "project"
    project.mkdir()
    (project / "test_suite.py").write_text(tests)
    results = tmp_path / "out" / "model-test-results"
    results.mkdir(parents=True)
    env = {
        **os.environ,
        "PYTHONPATH": str(plugin_dir),
        "PYTEST_ADDOPTS": "-p pdk_ci_model_results -p no:cacheprovider",
        "PDK_CI_MODEL_RESULTS": str(results / "results.jsonl"),
    }
    subprocess.run([sys.executable, "-m", "pytest", "-q", "test_suite.py"], cwd=project, env=env, capture_output=True)
    (results / "status.json").write_text(f'{{"make_test": "{make_test}"}}')
    return tmp_path / "out"


def _check_model_results(out: Path, checks: str = "success") -> subprocess.CompletedProcess:
    step = _step(_steps(WORKFLOWS_DIR / "model_test_results.yml", "model-regression"), "Check model test results")
    env = {**os.environ, "CHECKS_RESULT": checks, "GITHUB_STEP_SUMMARY": str(out / "summary.md")}
    return subprocess.run([sys.executable, "-c", step["run"]], cwd=out, env=env, capture_output=True, text=True)


MODEL_SUITE = """
import pytest
def test_model_ok(): pass
def test_other(): assert {other}
def test_model_value(): assert {model}
@pytest.fixture
def broken():
    yield
    raise RuntimeError("teardown")
def test_model_teardown({fixture}): pass
"""


@pytest.mark.parametrize(
    "model, fixture, other, make_test, fails",
    [
        ("True", "", "True", "success", None),
        ("False", "", "True", "failure", "test_model_value"),
        ("True", "broken", "True", "failure", "test_model_teardown"),
        # A non-model failure does not fail model-regression.
        ("True", "", "False", "failure", None),
    ],
)
def test_model_regression_fails_only_on_model_test_failures(
    tmp_path: Path, model: str, fixture: str, other: str, make_test: str, fails: str | None
) -> None:
    out = _run_model_suite(tmp_path, MODEL_SUITE.format(model=model, fixture=fixture, other=other), make_test)
    result = _check_model_results(out)
    assert (result.returncode == 0) is (fails is None), result.stdout
    if fails:
        assert f"Model test failed: `test_suite.py::{fails}`" in result.stdout
    summary = (out / "summary.md").read_text()
    assert "3 ran" in summary, "-k model selects the three model tests, not test_other"


def test_model_regression_passes_without_model_tests(tmp_path: Path) -> None:
    out = _run_model_suite(tmp_path, "def test_plain(): pass\n")
    result = _check_model_results(out)
    assert result.returncode == 0
    assert "No model tests found" in result.stdout


@pytest.mark.parametrize(
    "setup, checks, message",
    [
        ("none", "success", "uploaded no model test results"),
        ("skipped", "success", "`make test` did not run"),
        ("success", "failure", "model-checks (JAX traceability and model metadata) failure"),
        ("success", "skipped", "model-checks (JAX traceability and model metadata) skipped"),
    ],
)
def test_model_regression_fails_without_complete_results(
    tmp_path: Path, setup: str, checks: str, message: str
) -> None:
    out = tmp_path / "out"
    results = out / "model-test-results"
    results.mkdir(parents=True)
    if setup != "none":
        (results / "status.json").write_text(f'{{"make_test": "{setup}"}}')
        (results / "results.jsonl").write_text("")
    result = _check_model_results(out, checks)
    assert result.returncode == 1
    assert message in result.stdout
