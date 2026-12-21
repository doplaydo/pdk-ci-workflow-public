import importlib
import json
import sys
from pathlib import Path
from types import ModuleType

import httpx
import pytest


@pytest.fixture
def rules_script(monkeypatch, tmp_path):
    scripts = Path(__file__).resolve().parents[1] / "scripts"
    monkeypatch.syspath_prepend(str(scripts))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GFP_API_KEY", "key")
    monkeypatch.delenv("GFP_API_HOST", raising=False)
    return importlib.import_module("drc_rules")


@pytest.mark.parametrize("configured", ["", "exclude_rules = []"])
def test_empty_config_keeps_full_drc(rules_script, monkeypatch, configured):
    Path("pyproject.toml").write_text(f"[tool.pdk-ci-workflow.drc]\n{configured}")
    selection = Path("selection.json")
    selection.touch()
    monkeypatch.setattr(
        rules_script, "project_deck", lambda _: pytest.fail("Unexpected portal lookup")
    )
    rules_script.prepare("", "", selection)
    assert not selection.exists()


@pytest.mark.parametrize(
    "excluded, error",
    [
        (["SLOW"], None),
        (["UNKNOWN"], "absent"),
        (["FAST", "SLOW"], "every rule"),
    ],
)
def test_prepare_validates_exact_catalog_ids(
    rules_script, monkeypatch, excluded, error
):
    Path("pyproject.toml").write_text(
        f"[tool.pdk-ci-workflow.drc]\nexclude_rules = {json.dumps(excluded)}\n"
    )
    selection = Path("selection.json")
    monkeypatch.setattr(rules_script, "project_deck", lambda project: "photonic")

    def get(url, **kwargs):
        assert kwargs["params"] == {"deck": "photonic", "process": "v1"}
        return httpx.Response(
            200,
            request=httpx.Request("GET", url),
            json={"rules": [{"name": "FAST"}, {"name": "SLOW"}]},
        )

    monkeypatch.setattr(httpx, "get", get)
    if error:
        with pytest.raises(ValueError, match=error):
            rules_script.prepare("ci-test", "v1", selection)
        assert not selection.exists()
    else:
        rules_script.prepare("ci-test", "v1", selection)
        assert json.loads(selection.read_text()) == {
            "included": ["FAST"],
            "excluded": ["SLOW"],
        }


def test_run_passes_selection_and_writes_completed_report(rules_script, monkeypatch):
    selection = Path("selection.json")
    selection.write_text('{"included": ["FAST"], "excluded": ["SLOW"]}')
    check = ModuleType("gdsfactoryplus.check")
    cli = ModuleType("gdsfactoryplus.cli.check")
    submission = {"status": "processing"}

    def submit(layout, project, key, *, process, builtin_rule_names):
        assert (layout, project, key, process) == ("all.gds", "ci-test", "key", "v1")
        assert builtin_rule_names == ["FAST"]
        return submission

    def wait(client, record, project, *, timeout):
        assert client.headers["x-api-key"] == "key"
        assert record is submission and project == "ci-test"
        assert timeout == 3600
        return b"<report-database><items/></report-database>"

    check.check_drc = submit
    cli.DEFAULT_TIMEOUT_SECONDS = 3600
    cli.wait_for_drc_report = wait
    monkeypatch.setitem(sys.modules, check.__name__, check)
    monkeypatch.setitem(sys.modules, cli.__name__, cli)
    output = Path("build/report.lyrdb")
    rules_script.run("ci-test", "v1", selection, Path("all.gds"), output)
    assert output.read_bytes() == b"<report-database><items/></report-database>"
