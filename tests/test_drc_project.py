"""scripts/drc_project.py against a fake portal, and its use in the DRC workflows."""

import importlib.util
import io
import json
import urllib.error
from pathlib import Path

import pytest
import yaml

from hooks._utils import apply_sync_markers

REPO_ROOT = Path(__file__).parents[1]
SPEC = importlib.util.spec_from_file_location(
    "drc_project", REPO_ROOT / "scripts/drc_project.py"
)
drc_project = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(drc_project)


class FakePortal:
    def __init__(self, projects=(), pdks=(), create_ok=True, decks=None, schemas=None):
        self.projects = set(projects)
        self.pdks = list(pdks)
        self.create_ok = create_ok
        self.created = []
        # slug -> DRC deck, and deck -> config schema (None: service unreachable).
        self.decks = decks or {}
        self.schemas = schemas or {}

    def urlopen(self, request, timeout):
        assert request.get_header("X-api-key") == "key"
        url = request.full_url
        if url.endswith("/config-schema"):
            deck = url.split("/v2/decks/", 1)[1].rsplit("/", 1)[0]
            if self.schemas.get(deck) is None:
                raise urllib.error.URLError("unreachable")
            return io.BytesIO(
                json.dumps({"deck": deck, "schema": self.schemas[deck]}).encode()
            )
        if "get_by_slug" in url:
            slug = url.rsplit("slug=", 1)[1]
            if slug not in self.projects:
                raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
            data = {"slug": slug}
            if slug in self.decks:
                data["pdk_settings"] = {"drc_name": self.decks[slug]}
            return io.BytesIO(json.dumps({"data": data}).encode())
        if url.endswith("v1/pdks/list"):
            return io.BytesIO(json.dumps({"data": self.pdks}).encode())
        if url.endswith("v2/projects/create"):
            body = json.loads(request.data)
            self.created.append(body)
            if not self.create_ok:
                raise urllib.error.HTTPError(
                    url, 422, "Unprocessable", {}, io.BytesIO(b"denied")
                )
            self.projects.add(body["slug"])
            return io.BytesIO(b"{}")
        raise AssertionError(url)


def run(
    monkeypatch, tmp_path, capsys, portal, *args, gfp="2.3.0", key="key", pyproject=""
):
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "My_PDK"\n' + pyproject)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GFP_API_KEY", key)
    monkeypatch.delenv("GFP_DRC_PROCESS", raising=False)
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary.md"))
    monkeypatch.setattr(drc_project.importlib.metadata, "version", lambda _: gfp)
    monkeypatch.setattr(drc_project.urllib.request, "urlopen", portal.urlopen)
    monkeypatch.setattr("sys.argv", ["drc_project.py", *args])
    code = 0
    try:
        drc_project.main()
    except SystemExit as exit:
        code = exit.code
    out, err = capsys.readouterr()
    # rstrip only newlines: --process ends in a tab when the process is empty.
    return code, out.rstrip("\n"), err


def test_skipped_before_gfp2(monkeypatch, tmp_path, capsys):
    portal = FakePortal()
    code, out, _ = run(
        monkeypatch, tmp_path, capsys, portal, "--slug", "ci-x", gfp="1.8.24"
    )
    assert (code, out, portal.created) == (0, "", [])


def test_reuses_existing_project(monkeypatch, tmp_path, capsys):
    portal = FakePortal(projects={"ci-my-pdk-all-cells"})
    code, out, _ = run(
        monkeypatch, tmp_path, capsys, portal, "--slug", "ci-My-PDK-all-cells"
    )
    assert (code, out, portal.created) == (0, "ci-my-pdk-all-cells", [])


@pytest.mark.parametrize(
    "args,package",
    [((), "my_pdk"), (("--distribution", "my-pdk-variant"), "My.Pdk_Variant")],
)
def test_creates_project_for_distribution(monkeypatch, tmp_path, capsys, args, package):
    portal = FakePortal(
        pdks=[
            {"id": "other", "package_names": ["x"]},
            {"id": "p1", "package_names": [package]},
        ]
    )
    code, out, _ = run(monkeypatch, tmp_path, capsys, portal, "--slug", "ci-a", *args)
    assert (code, out) == (0, "ci-a")
    assert portal.created == [{"name": "ci-a", "slug": "ci-a", "pdk_id": "p1"}]


@pytest.mark.parametrize(
    "pdks,create_ok,key,error",
    [
        ([], True, "key", "No DRC PDK for My_PDK is available"),
        (
            [{"id": "p1", "package_names": ["my-pdk"]}],
            False,
            "key",
            "Creating DRC project ci-a failed: denied",
        ),
        ([], True, "", "GFP_API_KEY is not set"),
    ],
    ids=["no-pdk", "create-refused", "no-key"],
)
def test_errors(monkeypatch, tmp_path, capsys, pdks, create_ok, key, error):
    portal = FakePortal(pdks=pdks, create_ok=create_ok)
    code, out, err = run(
        monkeypatch, tmp_path, capsys, portal, "--slug", "ci-a", key=key
    )
    assert (code, out) == (1, "")
    assert f"::error::{error}" in err


FLAVOURED = {
    "$defs": {"Process": {"enum": ["a", "b"], "type": "string"}},
    "properties": {"process": {"$ref": "#/$defs/Process", "default": "a"}},
}
REQUIRED = {
    "$defs": {"Process": {"enum": ["x", "y"], "type": "string"}},
    "properties": {"process": {"$ref": "#/$defs/Process"}},
    "required": ["process"],
}
SINGLE = {"properties": {"process": {"enum": ["only"], "default": "only"}}}
PLAIN = {"properties": {}}
SETTING = '[tool.gdsfactoryplus.drc]\nprocess = "{}"\n'


def process_run(monkeypatch, tmp_path, capsys, schema, process=None):
    portal = FakePortal(
        projects={"ci-a"}, decks={"ci-a": "deck"}, schemas={"deck": schema}
    )
    pyproject = SETTING.format(process) if process else ""
    code, out, err = run(
        monkeypatch,
        tmp_path,
        capsys,
        portal,
        "--slug",
        "ci-a",
        "--process",
        pyproject=pyproject,
    )
    summary = tmp_path / "summary.md"
    return code, out, err, summary.read_text() if summary.exists() else ""


def test_process_prints_a_configured_flavour(monkeypatch, tmp_path, capsys):
    code, out, err, summary = process_run(monkeypatch, tmp_path, capsys, FLAVOURED, "b")
    assert (code, out) == (0, "ci-a\tb")
    assert "::warning::" not in err
    assert "DRC deck `deck`, process `b`." in summary


def test_process_warns_when_a_flavoured_deck_falls_back(monkeypatch, tmp_path, capsys):
    code, out, err, summary = process_run(monkeypatch, tmp_path, capsys, FLAVOURED)
    assert (code, out) == (0, "ci-a\t")
    assert "::warning::DRC deck 'deck' has several flavours (a, b)" in err
    assert "its default 'a'" in err
    assert "process `a (deck default)`" in summary


@pytest.mark.parametrize(
    "schema", [SINGLE, PLAIN], ids=["single-flavour", "no-flavours"]
)
def test_process_is_quiet_without_a_choice(monkeypatch, tmp_path, capsys, schema):
    code, out, err, _ = process_run(monkeypatch, tmp_path, capsys, schema)
    assert (code, out) == (0, "ci-a\t")
    assert "::" not in err


@pytest.mark.parametrize(
    "schema,process,error",
    [
        (
            REQUIRED,
            None,
            "DRC deck 'deck' needs a process. Set [tool.gdsfactoryplus.drc] process to one of: x, y",
        ),
        (
            FLAVOURED,
            "c",
            "DRC process 'c' ([tool.gdsfactoryplus.drc] process) is not offered by deck 'deck'. Choose one of: a, b",
        ),
        (PLAIN, "x", "DRC deck 'deck' has no process option"),
    ],
    ids=["required-missing", "unknown", "no-option"],
)
def test_process_errors(monkeypatch, tmp_path, capsys, schema, process, error):
    code, out, err, _ = process_run(monkeypatch, tmp_path, capsys, schema, process)
    assert (code, out) == (1, "")
    assert f"::error::{error}" in err


def test_process_env_overrides_pyproject(monkeypatch, tmp_path, capsys):
    portal = FakePortal(
        projects={"ci-a"}, decks={"ci-a": "deck"}, schemas={"deck": FLAVOURED}
    )
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "p"\n' + SETTING.format("a")
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GFP_API_KEY", "key")
    monkeypatch.setenv("GFP_DRC_PROCESS", "b")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setattr(drc_project.importlib.metadata, "version", lambda _: "2.3.0")
    monkeypatch.setattr(drc_project.urllib.request, "urlopen", portal.urlopen)
    monkeypatch.setattr("sys.argv", ["drc_project.py", "--slug", "ci-a", "--process"])
    drc_project.main()
    assert capsys.readouterr().out == "ci-a\tb\n"


def test_process_runs_unchecked_when_the_deck_is_unreachable(
    monkeypatch, tmp_path, capsys
):
    code, out, err, summary = process_run(monkeypatch, tmp_path, capsys, None, "b")
    assert (code, out) == (0, "ci-a\tb")
    assert "::warning::Could not read the DRC deck of ci-a" in err
    assert "(unchecked)" in summary


@pytest.mark.parametrize(
    "body",
    [
        b"null",
        b"{}",
        b"[]",
        b'{"schema": []}',
        b'{"schema": {"properties": []}}',
        b'{"schema": {"properties": {"process": {"anyOf": "x"}}}}',
        b'{"schema": {"properties": {"process": {"$ref": "#/$defs/P"}}, "$defs": {"P": {"enum": "ab"}}}}',
        b"not json",
    ],
    ids=[
        "null",
        "no-schema",
        "list",
        "schema-list",
        "properties-list",
        "anyof-str",
        "enum-str",
        "not-json",
    ],
)
def test_process_malformed_schema_runs_unchecked(monkeypatch, tmp_path, capsys, body):
    """Any unexpected deck response falls back to the unchecked warning, no traceback."""
    portal = FakePortal(projects={"ci-a"}, decks={"ci-a": "deck"})
    served = []
    portal_urlopen = portal.urlopen

    def urlopen(request, timeout):
        if request.full_url.endswith("/config-schema"):
            served.append(body)
            return io.BytesIO(body)
        return portal_urlopen(request, timeout)

    portal.urlopen = urlopen  # run() installs portal.urlopen
    code, out, err = run(
        monkeypatch,
        tmp_path,
        capsys,
        portal,
        "--slug",
        "ci-a",
        "--process",
        pyproject=SETTING.format("b"),
    )
    assert served == [body]
    assert (code, out) == (0, "ci-a\tb")
    assert "::warning::Could not read the DRC deck of ci-a" in err
    assert "Traceback" not in err


def steps(workflow: str, job: str, keep: str) -> dict:
    path = REPO_ROOT / ".github/workflows" / workflow
    text = apply_sync_markers(path.read_text(), keep=keep)
    return {
        s.get("id") or s.get("name"): s
        for s in yaml.safe_load(text)["jobs"][job]["steps"]
    }


@pytest.mark.parametrize("keep", ["private", "public"])
def test_workflows_use_shared_script(keep):
    drc = steps("drc.yml", "drc", keep)
    assert "drc_project.py" in drc["Download helper scripts"]["run"]
    assert '--slug "ci-${GITHUB_REPOSITORY#*/}-all-cells"' in drc["drc-project"]["run"]
    sample = steps("sample-project-test.yml", "test", keep)
    assert "drc_project.py" in sample["scripts"]["run"]
    assert '"$RUNNER_TEMP/drc_project.py"' in sample["drc"]["run"]
    for run in (drc["drc-project"]["run"], sample["drc"]["run"]):
        assert "api.gdsfactory.com" not in run


@pytest.mark.parametrize("keep", ["private", "public"])
def test_workflows_pass_the_checked_process(keep):
    """Head, base and sample DRC all run the flavour drc_project.py checked."""
    drc = steps("drc.yml", "drc", keep)
    assert '-all-cells" --process)' in drc["drc-project"]["run"]
    assert "slug=${out%%$'\\t'*}" in drc["drc-project"]["run"]
    assert drc["drc-project"]["run"].count("drc_project.py") == 1
    assert 'echo "process=$process" >> "$GITHUB_OUTPUT"' in drc["drc-project"]["run"]
    for name in ("Run DRC", "Compare DRC against the base revision"):
        step = drc[name]
        assert step["env"]["DRC_PROCESS"] == "${{ steps.drc-project.outputs.process }}"
        assert '(--process "$DRC_PROCESS")' in step["run"]
    sample = steps("sample-project-test.yml", "test", keep)
    assert '--distribution "$dist" --process)' in sample["drc"]["run"]
    assert sample["drc"]["run"].count("drc_project.py") == 1
    assert 'project+=(--process "$process")' in sample["drc"]["run"]
