"""Tests for the MathJax step in the reusable ``pages.yml`` workflow."""

from __future__ import annotations

import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
PAGES = REPO_ROOT / ".github" / "workflows" / "pages.yml"
MATHJAX_URL = "https://unpkg.com/mathjax@3/es5/tex-mml-chtml.js"


def _step_script() -> str:
    steps = yaml.safe_load(PAGES.read_text())["jobs"]["build-docs"]["steps"]
    (step,) = [s for s in steps if s.get("name") == "Enable MathJax in docs"]
    assert step["shell"] == "python"
    return step["run"]


def _run(tmp_path: Path, config: str, where: str = "docs/zensical.toml") -> dict:
    cfg = tmp_path / where
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(config)
    subprocess.run([sys.executable, "-c", _step_script()], cwd=tmp_path, check=True)
    return tomllib.loads(cfg.read_text())


def _paths(project: dict) -> list[str]:
    return [e if isinstance(e, str) else e["path"] for e in project["extra_javascript"]]


@pytest.mark.parametrize(
    ("config", "existing"),
    [
        (
            '[project]\ndocs_dir = "."\nsite_name = "X"\n\n[project.theme]\nname = "material"\n',
            [],
        ),
        ('[project]\ndocs_dir = "."\nextra_javascript = ["a.js"]\n', ["a.js"]),
        ('[project]\ndocs_dir = "."\nextra_javascript = [\n  "a.js",\n]\n', ["a.js"]),
        ('[project]\ndocs_dir = "."\nextra_javascript = []\n', []),
    ],
)
@pytest.mark.parametrize("where", ["docs/zensical.toml", "zensical.toml"])
def test_adds_mathjax(
    tmp_path: Path, config: str, existing: list[str], where: str
) -> None:
    project = _run(tmp_path, config, where)["project"]
    assert _paths(project) == [MATHJAX_URL, *existing]
    assert project["extra_javascript"][0]["async"] is True


def test_leaves_existing_mathjax_alone(tmp_path: Path) -> None:
    config = f'[project]\nextra_javascript = [\n  "javascripts/mathjax.js",\n  "{MATHJAX_URL}",\n]\n'
    _run(tmp_path, config)
    assert (tmp_path / "docs" / "zensical.toml").read_text() == config


def test_no_zensical_config(tmp_path: Path) -> None:
    subprocess.run([sys.executable, "-c", _step_script()], cwd=tmp_path, check=True)
    assert list(tmp_path.iterdir()) == []
