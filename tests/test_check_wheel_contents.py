"""Regression tests for the shared PDK wheel checks."""

from __future__ import annotations

import importlib
import sys
import zipfile
from pathlib import Path

import pytest
import yaml

from hooks._utils import apply_sync_markers

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

checker = importlib.import_module("check_wheel_contents")


def build_wheel(directory: Path, paths: list[str], name: str = "pdk.whl") -> Path:
    wheel = directory / name
    with zipfile.ZipFile(wheel, "w") as archive:
        for path in paths:
            archive.writestr(path, b"fixture")
    return wheel


@pytest.mark.parametrize(
    "path",
    [
        "references/vendor.gds",
        "tps/references/gds/wg_cross_CDNS_7294944683378.gds",
        "ph18da/data/references/ph18da_all_device_sample_v3.7.gds",
        "pdk/Refs/vendor.pdf",
        "pdk/pdk-reference-files/vendor.zip",
        "pdk/gds_ref/cell.gds",
        "pdk\\references\\vendor.gds",
        "sky130/src/sky130_fd_pr/.git",
        "pdk/.git/config",
        "pdk/references/",
    ],
)
def test_rejects_reference_and_git_paths(tmp_path: Path, path: str) -> None:
    wheel = build_wheel(tmp_path, [path])
    assert checker.main([str(wheel)]) == 1
    assert path in checker.check_wheel(wheel)[0]


def test_allows_runtime_assets_inside_pdk(tmp_path: Path) -> None:
    wheel = build_wheel(
        tmp_path,
        [
            "pdk/gds/cell.gds",
            "pdk/models/data/model.xlsx",
            "pdk/models/data/straight_modes.csv.gz",
            "pdk/data/reference_models.json",
            "pdk/layers.yaml",
            "pdk-1.0.dist-info/RECORD",
            "pdk--sample-projects/demo/build/models.nyanlib",
        ],
    )
    assert checker.main([str(wheel)]) == 0


def test_checks_every_platform_wheel(tmp_path: Path) -> None:
    build_wheel(tmp_path, ["pdk/gds/cell.gds"], "pdk-linux.whl")
    build_wheel(tmp_path, ["pdk/references/vendor.gds"], "pdk-windows.whl")
    assert checker.main([str(tmp_path)]) == 1


def test_requires_a_built_wheel(tmp_path: Path) -> None:
    assert checker.main([str(tmp_path)]) == 1
    assert checker.main([str(tmp_path / "missing.whl")]) == 1


def test_corrupt_wheel_fails(tmp_path: Path) -> None:
    wheel = tmp_path / "corrupt.whl"
    wheel.write_bytes(b"not a zip archive")
    assert checker.main([str(wheel)]) == 1


@pytest.mark.parametrize(
    "section", ["tool.hatch.build", "tool.hatch.build.targets.wheel"]
)
@pytest.mark.parametrize(
    "mapping_name",
    ["force-include", "sources", "shared-data", "shared-scripts", "extra-metadata"],
)
@pytest.mark.parametrize(
    ("source", "destination"),
    [
        ("references/gds", "pdk/gds"),
        ("pdk/gds", "pdk/references/gds"),
        ("vendor/.git", "pdk/data"),
    ],
)
def test_rejects_build_mapping_remapping(
    tmp_path: Path, section: str, mapping_name: str, source: str, destination: str
) -> None:
    config = tmp_path / "pyproject.toml"
    config.write_text(f'[{section}.{mapping_name}]\n"{source}" = "{destination}"\n')
    wheel = build_wheel(tmp_path, ["pdk/gds/cell.gds"])
    assert checker.main(["--pyproject", str(config), str(wheel)]) == 1


@pytest.mark.parametrize(
    "section", ["tool.hatch.build", "tool.hatch.build.targets.wheel"]
)
@pytest.mark.parametrize(
    ("sources", "exit_code"), [('["src"]', 0), ('["references"]', 1)]
)
def test_handles_source_prefix_list(
    tmp_path: Path, section: str, sources: str, exit_code: int
) -> None:
    config = tmp_path / "pyproject.toml"
    config.write_text(f"[{section}]\nsources = {sources}\n")
    wheel = build_wheel(tmp_path, ["pdk/gds/cell.gds"])
    assert checker.main(["--pyproject", str(config), str(wheel)]) == exit_code


def test_allows_runtime_force_include(tmp_path: Path) -> None:
    config = tmp_path / "pyproject.toml"
    config.write_text(
        '[tool.hatch.build.targets.wheel.force-include]\n"pdk/gds" = "pdk/gds"\n'
    )
    wheel = build_wheel(tmp_path, ["pdk/gds/cell.gds"])
    assert checker.main(["--pyproject", str(config), str(wheel)]) == 0


@pytest.mark.parametrize(
    ("section", "key"),
    [
        ("build-system", "requires"),
        ("project", "dependencies"),
        ("project.optional-dependencies", "docs"),
        ("dependency-groups", "dev"),
        ("tool.uv", "build-constraint-dependencies"),
        ("tool.uv", "constraint-dependencies"),
        ("tool.uv", "override-dependencies"),
        ("tool.uv", "dev-dependencies"),
    ],
)
def test_rejects_gdsfactoryplus_pin_in_pyproject(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], section: str, key: str
) -> None:
    config = tmp_path / "pyproject.toml"
    config.write_text(f'[{section}]\n{key} = ["gdsfactoryplus==2.2.502"]\n')
    wheel = build_wheel(tmp_path, ["pdk/gds/cell.gds"])

    assert checker.main(["--pyproject", str(config), str(wheel)]) == 1
    assert (
        f"{section}.{key}: gdsfactoryplus must be unpinned" in capsys.readouterr().err
    )


def test_allows_compatible_declarations_and_resolved_lockfile(tmp_path: Path) -> None:
    config = tmp_path / "pyproject.toml"
    config.write_text(
        '[project]\ndependencies = ["gdsfactoryplus>=2.2,<2.4"]\n'
        '[dependency-groups]\nbase = ["gdsfactoryplus"]\n'
        'dev = [{include-group = "base"}, "gdsfactory==9.51.0"]\n'
    )
    (tmp_path / "uv.lock").write_text(
        '[[package]]\nname = "gdsfactoryplus"\nversion = "2.2.502"\n'
    )
    wheel = build_wheel(tmp_path, ["pdk/gds/cell.gds"])

    assert checker.main(["--pyproject", str(config), str(wheel)]) == 0


@pytest.mark.parametrize(
    ("source", "exit_code"),
    [
        ('{git = "https://example.com/gfp", rev = "abc123"}', 1),
        ('{url = "https://example.com/gfp.whl"}', 1),
        ('{path = "../gdsfactoryplus"}', 1),
        (
            '[{git = "https://example.com/gfp", marker = "sys_platform == \'linux\'"}]',
            1,
        ),
        ('{index = "sdk"}', 0),
        ("{workspace = true}", 0),
    ],
)
def test_checks_uv_source_overrides(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], source: str, exit_code: int
) -> None:
    config = tmp_path / "pyproject.toml"
    config.write_text(
        '[project]\ndependencies = ["gdsfactoryplus"]\n'
        f"[tool.uv.sources]\nGdsFactoryPlus = {source}\n"
        'gdsfactory = {path = "../gdsfactory"}\n'
    )
    wheel = build_wheel(tmp_path, ["pdk/gds/cell.gds"])

    assert checker.main(["--pyproject", str(config), str(wheel)]) == exit_code
    if exit_code:
        assert "tool.uv.sources.GdsFactoryPlus:" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("requirement", "exit_code"),
    [
        ("gdsfactoryplus==2.2.502", 1),
        ("GdsFactoryPlus[extra] (>=2, ==2.2.502); python_version == '3.12'", 1),
        ("gdsfactoryplus===2.2.502", 1),
        ("gdsfactoryplus @ https://example.com/gfp.whl", 1),
        ("gdsfactoryplus", 0),
        ("gdsfactoryplus>=2.2,<2.4; python_version == '3.12'", 0),
        ("gdsfactoryplus==2.2.*", 0),
        ("gdsfactoryplus!=2.2.502", 0),
        ("gdsfactoryplus-addon==2.2.502", 0),
    ],
)
def test_checks_gdsfactoryplus_requirement_in_built_metadata(
    tmp_path: Path, requirement: str, exit_code: int
) -> None:
    wheel = tmp_path / "pdk.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr(
            "pdk-1.0.dist-info/METADATA",
            "Metadata-Version: 2.4\nRequires-Dist: gdsfactory==9.51.0\n"
            f"Requires-Dist: {requirement}\n",
        )

    assert checker.main([str(wheel)]) == exit_code


def test_invalid_config_fails(tmp_path: Path) -> None:
    config = tmp_path / "pyproject.toml"
    config.write_text("[invalid")
    wheel = build_wheel(tmp_path, ["pdk/gds/cell.gds"])
    assert checker.main(["--pyproject", str(config), str(wheel)]) == 1


@pytest.mark.parametrize("audience", ["private", "public"])
def test_routine_ci_builds_and_checks_wheel_without_skipping(audience: str) -> None:
    source = ROOT / ".github" / "workflows" / "test_code.yml"
    workflow = yaml.safe_load(apply_sync_markers(source.read_text(), keep=audience))
    job = workflow["jobs"]["wheel-contents"]
    assert "if" not in job
    steps = job["steps"]
    build = next(
        index
        for index, step in enumerate(steps)
        if step.get("run", "").startswith("uv build")
    )
    check = next(
        index
        for index, step in enumerate(steps)
        if "actions/check_wheel_contents@" in step.get("uses", "")
    )
    assert build < check
    assert "continue-on-error" not in steps[check]
    assert "if" not in steps[check]


