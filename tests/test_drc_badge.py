"""Execute the reusable workflow's report and badge steps without remote DRC."""

import os
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
import yaml
from hooks._utils import apply_sync_markers

WORKFLOW = Path(__file__).resolve().parents[1] / ".github/workflows/drc.yml"


def step_script(name: str, audience: str) -> str:
    data = yaml.safe_load(apply_sync_markers(WORKFLOW.read_text(), keep=audience))
    return next(s["run"] for s in data["jobs"]["drc"]["steps"] if s.get("name") == name)


@pytest.mark.parametrize("audience", ["private", "public"])
@pytest.mark.parametrize(
    "report,value",
    [
        (None, "unavailable"),
        ("", "unavailable"),
        ("<broken>", "unavailable"),
        ("<other><items/></other>", "unavailable"),
        ("<report-database/>", "unavailable"),
        ("<report-database><items/></report-database>", "0"),
        (
            '<report-database><items><item/><item id="2"/></items></report-database>',
            "2",
        ),
        (
            "<report-database><items>"
            + "<item/>" * 12000
            + "</items></report-database>",
            "12000",
        ),
    ],
    ids=[
        "missing",
        "empty",
        "malformed",
        "wrong-root",
        "no-items",
        "clean",
        "compact",
        "large-count",
    ],
)
def test_badge_content(tmp_path, audience, report, value):
    report_path = tmp_path / "build/lyrdb/all_cells.lyrdb"
    report_path.parent.mkdir(parents=True)
    if report is not None:
        report_path.write_text(report)
    summary = tmp_path / "summary.md"
    result = subprocess.run(
        ["bash", "-eo", "pipefail", "-c", step_script("Create DRC badge", audience)],
        cwd=tmp_path,
        env={**os.environ, "GITHUB_STEP_SUMMARY": str(summary)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == (1 if value == "unavailable" else 0)
    svg = ET.parse(tmp_path / "badges/drc.svg").getroot()
    assert svg.attrib["aria-label"] == f"DRC errors: {value}"
    assert f"**{value}**" in summary.read_text()
    assert int(svg.attrib["width"]) >= 80 + len(value) * 7 + 12
    expected_color = (
        "#9f9f9f" if value == "unavailable" else "#4c1" if value == "0" else "#e05d44"
    )
    assert svg.find("{http://www.w3.org/2000/svg}path").attrib["fill"] == expected_color


@pytest.mark.parametrize(
    "exit_code,has_report,expected",
    [(0, True, 0), (1, True, 1), (7, False, 1), (0, False, 1)],
)
def test_drc_logs_and_failure_status(tmp_path, exit_code, has_report, expected):
    if has_report:
        report = tmp_path / "build/lyrdb/all_cells.lyrdb"
        report.parent.mkdir(parents=True)
        report.write_text("<report-database><items/></report-database>")
    # A shell function replaces only the remote command; run the real workflow shell.
    fake_uv = f'uv() {{ echo "remote diagnostic" >&2; return {exit_code}; }}\n'
    result = subprocess.run(
        ["bash", "-eo", "pipefail", "-c", fake_uv + step_script("Run DRC", "private")],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == expected
    assert "remote diagnostic" in (tmp_path / "build/drc.log").read_text()
    if not has_report:
        assert "DRC produced no report" in result.stdout
    if exit_code:
        assert f"DRC command exited with code {exit_code}" in result.stdout


def test_pull_request_compares_base_and_keeps_the_badge_on_the_default_branch():
    template = yaml.safe_load(
        (WORKFLOW.parents[2] / "templates/.github/workflows/drc.yml").read_text()
    )
    triggers = template[True]
    assert "pull_request" in triggers
    assert triggers["push"]["branches"] == ["main"]

    private = {
        s.get("name"): s
        for s in yaml.safe_load(WORKFLOW.read_text())["jobs"]["drc"]["steps"]
    }
    compare = private["Compare DRC against the base revision"]
    assert "drc_delta.py" in compare["run"]
    assert "github.event_name == 'pull_request'" in compare["if"]
    download = private["Download helper scripts"]["run"]
    assert "drc_delta.py" in download
    badge = private["Commit DRC badge"]
    assert "github.event_name != 'pull_request'" in badge["if"]
    comment = private["Comment on DRC error change"]
    assert "drc-delta" in comment["run"]


def test_drc_log_redacts_api_key(tmp_path):
    log = tmp_path / "build/drc.log"
    log.parent.mkdir()
    api_key = "secret/with&characters"
    log.write_text(f"remote diagnostic: {api_key}")
    result = subprocess.run(
        ["bash", "-eo", "pipefail", "-c", step_script("Redact DRC log", "private")],
        cwd=tmp_path,
        env={**os.environ, "GFP_API_KEY": api_key},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert log.read_text() == "remote diagnostic: ***"


@pytest.mark.parametrize("project", ["", "ci-mypdk"])
def test_drc_passes_project(tmp_path, project):
    fake_uv = (
        'uv() { echo "args: $*"; mkdir -p build/lyrdb; '
        'echo "<x/>" > build/lyrdb/all_cells.lyrdb; }\n'
    )
    result = subprocess.run(
        ["bash", "-eo", "pipefail", "-c", fake_uv + step_script("Run DRC", "private")],
        cwd=tmp_path,
        env={**os.environ, "DRC_PROJECT": project},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    args = (tmp_path / "build/drc.log").read_text()
    assert ("--project ci-mypdk" in args) == bool(project)


def _items(rule: str, n: int) -> str:
    return f"<item><category>'{rule}'</category></item>" * n


def test_workflow_runs_filtered_drc_with_the_resolved_selection(tmp_path):
    fake_uv = """uv() {
      printf '%s\n' "$@"
      echo '<report-database><items/></report-database>' > build/lyrdb/all_cells.lyrdb
    }
    """
    selection = tmp_path / "run data" / "selection.json"
    subprocess.run(
        ["bash", "-eo", "pipefail", "-c", fake_uv + step_script("Run DRC", "private")],
        cwd=tmp_path,
        env={
            **os.environ,
            "DRC_PROJECT": "ci-test",
            "DRC_PROCESS": "v1",
            "DRC_RULE_SELECTION": str(selection),
        },
        check=True,
    )
    assert (tmp_path / "build/drc.log").read_text().splitlines() == [
        "run",
        "python",
        "drc_rules.py",
        "run",
        "ci-test",
        "v1",
        str(selection),
        "build/gds/all_cells.gds",
        "build/lyrdb/all_cells.lyrdb",
    ]


@pytest.mark.parametrize("audience", ["private", "public"])
@pytest.mark.parametrize(
    "items,value,capped",
    [
        (_items("S1.A", 999) + _items("S2.B", 3), "1002+", ["S1.A"]),
        (_items("S1.A", 998) + _items("S2.B", 3), "1001", []),
        (_items("S1.A", 999) + _items("S2.B", 1000), "1999+", ["S1.A", "S2.B"]),
    ],
    ids=["one-capped", "below-cap", "two-capped"],
)
def test_badge_marks_capped_counts_as_lower_bound(
    tmp_path, audience, items, value, capped
):
    """A rule at the DRC service's per-rule cap makes the count a lower bound."""
    report = tmp_path / "build/lyrdb/all_cells.lyrdb"
    report.parent.mkdir(parents=True)
    report.write_text(f"<report-database><items>{items}</items></report-database>")
    summary = tmp_path / "summary.md"
    data = yaml.safe_load(apply_sync_markers(WORKFLOW.read_text(), keep=audience))
    step = next(
        s for s in data["jobs"]["drc"]["steps"] if s.get("name") == "Create DRC badge"
    )
    result = subprocess.run(
        ["bash", "-eo", "pipefail", "-c", step["run"]],
        cwd=tmp_path,
        env={
            **os.environ,
            "DRC_RULE_CAP": step["env"]["DRC_RULE_CAP"],
            "GITHUB_STEP_SUMMARY": str(summary),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    svg = ET.parse(tmp_path / "badges/drc.svg").getroot()
    assert svg.attrib["aria-label"] == f"DRC errors: {value}"
    text = summary.read_text()
    assert ("lower bound" in text) == bool(capped)
    for rule in capped:
        assert f"`{rule}`" in text


def test_badge_marks_filtered_zero_as_a_lower_bound(tmp_path):
    report = tmp_path / "build/lyrdb/all_cells.lyrdb"
    report.parent.mkdir(parents=True)
    report.write_text("<report-database><items/></report-database>")
    selection = tmp_path / "selection.json"
    selection.write_text('{"included": ["FAST"], "excluded": ["SLOW"]}')
    summary = tmp_path / "summary.md"
    subprocess.run(
        ["bash", "-eo", "pipefail", "-c", step_script("Create DRC badge", "private")],
        cwd=tmp_path,
        env={
            **os.environ,
            "DRC_RULE_SELECTION": str(selection),
            "GITHUB_STEP_SUMMARY": str(summary),
        },
        check=True,
    )
    svg = ET.parse(tmp_path / "badges/drc.svg").getroot()
    assert svg.attrib["aria-label"] == "DRC errors: 0+"
    assert svg.attrib["data-rule-selection"]
    assert svg.find("{http://www.w3.org/2000/svg}path").attrib["fill"] == "#dfb317"
    assert "selected rule subset" in summary.read_text()


def _steps(audience: str = "private") -> dict:
    data = yaml.safe_load(apply_sync_markers(WORKFLOW.read_text(), keep=audience))
    return {s.get("name"): s for s in data["jobs"]["drc"]["steps"]}


@pytest.mark.parametrize("audience", ["private", "public"])
def test_badge_publishes_only_from_the_default_branch_and_never_on_cancel(audience):
    steps = _steps(audience)
    default = (
        "github.ref == format('refs/heads/{0}', github.event.repository.default_branch)"
    )
    commit = steps["Commit DRC badge"]["if"]
    assert "!cancelled()" in commit and "always()" not in commit
    assert default in commit
    assert "github.event_name != 'pull_request'" in commit
    assert steps["Create DRC badge"]["if"] == "${{ !cancelled() }}"
    compare = steps["Compare DRC with the default branch"]["if"]
    assert default.replace("==", "!=") in compare
    assert (
        "!cancelled()" in compare and "github.event_name != 'pull_request'" in compare
    )


def _git(*args, cwd):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)


def _badge(value: str) -> str:
    return f'<svg aria-label="DRC errors: {value}"></svg>'


@pytest.mark.parametrize(
    "main,branch,expected",
    [
        ("2703", "2708", "Branch `feature`: **2708**; `main` badge: **2703** (+5)."),
        ("2708", "2700", "Branch `feature`: **2700**; `main` badge: **2708** (-8)."),
        ("2708+", "2709+", "(+1), capped counts: the difference is approximate."),
        (
            "unavailable",
            "12",
            "Branch `feature`: **12**; `main` badge: **unavailable**.",
        ),
        (None, "12", "`main` badge: **unavailable**."),
    ],
    ids=["more", "fewer", "capped", "main-unavailable", "no-badges-branch"],
)
def test_branch_run_compares_with_the_default_branch_badge(
    tmp_path, main, branch, expected
):
    """Outside pull requests, other branches print both counts and publish nothing."""
    origin = tmp_path / "origin.git"
    _git("init", "-q", "--bare", str(origin), cwd=tmp_path)
    if main is not None:
        seed = tmp_path / "seed"
        _git("init", "-q", "-b", "badges", str(seed), cwd=tmp_path)
        (seed / "drc.svg").write_text(_badge(main))
        _git("add", "drc.svg", cwd=seed)
        _git(
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@t",
            "commit",
            "-qm",
            "badge",
            cwd=seed,
        )
        _git("push", "-q", str(origin), "badges", cwd=seed)
    work = tmp_path / "work"
    _git("init", "-q", str(work), cwd=tmp_path)
    _git("remote", "add", "origin", str(origin), cwd=work)
    (work / "badges").mkdir()
    (work / "badges/drc.svg").write_text(_badge(branch))
    summary = tmp_path / "summary.md"
    runner_temp = tmp_path / "runner"
    runner_temp.mkdir()
    result = subprocess.run(
        [
            "bash",
            "-eo",
            "pipefail",
            "-c",
            _steps()["Compare DRC with the default branch"]["run"],
        ],
        cwd=work,
        env={
            **os.environ,
            "GITHUB_STEP_SUMMARY": str(summary),
            "RUNNER_TEMP": str(runner_temp),
            "BRANCH": "feature",
            "DEFAULT_BRANCH": "main",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    text = summary.read_text()
    assert expected in text
    assert "published only from the default branch" in text
    assert f"::notice::" in result.stdout
    # Nothing is published: no badges branch is created or changed.
    refs = subprocess.run(
        ["git", "ls-remote", "--heads", str(origin)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert ("refs/heads/badges" in refs) == (main is not None)


@pytest.mark.parametrize("audience", ["private", "public"])
def test_cancelled_runs_do_not_touch_the_pr_comparison(audience):
    """A superseded (cancelled) PR run must not overwrite the delta comment."""
    steps = _steps(audience)
    for name in (
        "Compare DRC against the base revision",
        "Comment on DRC error change",
    ):
        condition = steps[name]["if"]
        assert "!cancelled()" in condition and "always()" not in condition, name
    # Log redaction and artifact uploads stay unconditional.
    assert steps["Redact DRC log"]["if"] == "always()"
