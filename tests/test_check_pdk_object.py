"""Tests for check_pdk_object hook."""

from __future__ import annotations

import textwrap
from pathlib import Path

from hooks.check_pdk_object import main


class TestCheckPdkObject:
    def test_valid_pdk_passes(self, pdk_root: Path) -> None:
        assert main() == 0

    def test_no_pdk_call_fails(self, pdk_root: Path) -> None:
        (pdk_root / "my_pdk" / "pdk.py").write_text(
            "# No Pdk() call here\nx = 1\n"
        )
        # Also clear __init__.py to ensure no other Pdk call
        (pdk_root / "my_pdk" / "__init__.py").write_text(
            '__version__ = "0.1.0"\n__all__ = ["cells"]\n'
        )
        assert main() == 1

    def test_missing_required_kwargs_fails(self, pdk_root: Path) -> None:
        (pdk_root / "my_pdk" / "pdk.py").write_text(
            textwrap.dedent("""\
                from gdsfactory import Pdk
                PDK = Pdk(name="my_pdk")
            """)
        )
        assert main() == 1

    def test_missing_name_kwarg_fails(self, pdk_root: Path) -> None:
        (pdk_root / "my_pdk" / "pdk.py").write_text(
            textwrap.dedent("""\
                from gdsfactory import Pdk
                PDK = Pdk(cells={}, layers={}, cross_sections={})
            """)
        )
        assert main() == 1

    def test_missing_recommended_kwargs_only_warns(
        self, pdk_root: Path
    ) -> None:
        """Missing layer_views/layer_stack/routing_strategies should warn,
        not error."""
        (pdk_root / "my_pdk" / "pdk.py").write_text(
            textwrap.dedent("""\
                from gdsfactory import Pdk
                from gdsfactory.get_factories import get_cells
                from my_pdk.cells import waveguides

                _cells = get_cells([waveguides])
                PDK = Pdk(
                    name="my_pdk",
                    cells=_cells,
                    layers={},
                    cross_sections={},
                )
            """)
        )
        assert main() == 0

    def test_cells_without_get_cells_warns(self, pdk_root: Path) -> None:
        """cells= not using get_cells() should produce a warning, not error."""
        (pdk_root / "my_pdk" / "pdk.py").write_text(
            textwrap.dedent("""\
                from gdsfactory import Pdk
                PDK = Pdk(
                    name="my_pdk",
                    cells={"waveguide": lambda: None},
                    layers={},
                    cross_sections={},
                    layer_views=None,
                    layer_stack=None,
                    routing_strategies={},
                )
            """)
        )
        assert main() == 0

    def test_get_cells_via_variable_passes(self, pdk_root: Path) -> None:
        """get_cells() result stored in a variable should satisfy the check."""
        # This is the pattern in the default fixture; just verify it passes
        assert main() == 0

    def test_pdk_in_init_detected(self, pdk_root: Path) -> None:
        """Pdk() call in __init__.py should be detected."""
        (pdk_root / "my_pdk" / "pdk.py").write_text("# empty\n")
        (pdk_root / "my_pdk" / "__init__.py").write_text(
            textwrap.dedent("""\
                from gdsfactory import Pdk
                from gdsfactory.get_factories import get_cells

                __version__ = "0.1.0"
                __all__ = ["cells"]

                _cells = get_cells([])
                PDK = Pdk(
                    name="my_pdk",
                    cells=_cells,
                    layers={},
                    cross_sections={},
                    layer_views=None,
                    layer_stack=None,
                    routing_strategies={},
                )
            """)
        )
        assert main() == 0

    def test_gf_pdk_attribute_style_detected(self, pdk_root: Path) -> None:
        """gf.Pdk() style should also be detected."""
        (pdk_root / "my_pdk" / "pdk.py").write_text(
            textwrap.dedent("""\
                import gdsfactory as gf
                from gdsfactory.get_factories import get_cells

                _cells = get_cells([])
                PDK = gf.Pdk(
                    name="my_pdk",
                    cells=_cells,
                    layers={},
                    cross_sections={},
                    layer_views=None,
                    layer_stack=None,
                    routing_strategies={},
                )
            """)
        )
        assert main() == 0

    def test_no_package_dir_warns(
        self, tmp_path: Path, monkeypatch: "pytest.MonkeyPatch"
    ) -> None:
        monkeypatch.chdir(tmp_path)
        assert main() == 0


class TestCheckPdkObjectV3:
    """The v3 generation: `TECH = gf.Technology(...)` and no `Pdk()`."""

    def test_valid_v3_kit_passes(self, pdk_root_v3: Path) -> None:
        assert main() == 0

    def test_pdk_construction_is_rejected(
        self, pdk_root_v3: Path, capsys: "pytest.CaptureFixture[str]"
    ) -> None:
        (pdk_root_v3 / "mykit" / "pdk.py").write_text(
            textwrap.dedent("""\
                from gdsfactory import Pdk

                PDK = Pdk(name="mykit", cells={}, layers={}, cross_sections={})
            """)
        )
        assert main() == 1
        assert "Pdk() does not exist on the v3 core" in capsys.readouterr().out

    def test_get_active_pdk_is_rejected(self, pdk_root_v3: Path) -> None:
        (pdk_root_v3 / "mykit" / "pdk.py").write_text(
            textwrap.dedent("""\
                import gdsfactory as gf

                PDK = gf.get_active_pdk()
            """)
        )
        assert main() == 1

    def test_tech_bound_to_constants_object_fails(
        self, pdk_root_v3: Path, capsys: "pytest.CaptureFixture[str]"
    ) -> None:
        """A declared v3 kit whose TECH is a constants object fails as v3.

        It does not fall back to the v2 shape and complain about LAYER_VIEWS -
        the declaration in pyproject is what decides, not the source.
        """
        (pdk_root_v3 / "mykit" / "tech.py").write_text(
            textwrap.dedent("""\
                class Constants:
                    nm = 0.001

                TECH = Constants()
            """)
        )
        assert main() == 1
        message = capsys.readouterr().out
        assert "no module-level TECH = gf.Technology(...) declaration" in message
        assert "Pdk()" not in message

    def test_missing_layers_kwarg_fails(self, pdk_root_v3: Path) -> None:
        (pdk_root_v3 / "mykit" / "tech.py").write_text(
            textwrap.dedent("""\
                import gdsfactory as gf

                TECH = gf.Technology(name="mykit.cband")
            """)
        )
        assert main() == 1

    def test_missing_name_only_warns(
        self, pdk_root_v3: Path, capsys: "pytest.CaptureFixture[str]"
    ) -> None:
        (pdk_root_v3 / "mykit" / "tech.py").write_text(
            textwrap.dedent("""\
                import gdsfactory as gf

                from mykit.layers import LAYER

                TECH = gf.Technology(layers=LAYER)
            """)
        )
        assert main() == 0
        assert "recommended kwarg: name" in capsys.readouterr().out

    def test_layers_dict_literal_fails(
        self, pdk_root_v3: Path, capsys: "pytest.CaptureFixture[str]"
    ) -> None:
        """`Technology.layers` must be a LayerMap; a dict raises TypeError."""
        (pdk_root_v3 / "mykit" / "tech.py").write_text(
            textwrap.dedent("""\
                import gdsfactory as gf

                TECH = gf.Technology(name="mykit.cband", layers={"WG_COR": (37, 4)})
            """)
        )
        assert main() == 1
        assert "is a dict literal" in capsys.readouterr().out

    def test_lambda_in_policy_map_fails(self, pdk_root_v3: Path) -> None:
        """A frozen policy field stores dotted strings; a callable raises."""
        (pdk_root_v3 / "mykit" / "tech.py").write_text(
            textwrap.dedent("""\
                import gdsfactory as gf

                from mykit.layers import LAYER

                TECH = gf.Technology(
                    name="mykit.cband",
                    layers=LAYER,
                    routing_strategies={"route_bundle": lambda *a, **k: None},
                )
            """)
        )
        assert main() == 1

    def test_call_in_policy_map_only_warns(
        self, pdk_root_v3: Path, capsys: "pytest.CaptureFixture[str]"
    ) -> None:
        (pdk_root_v3 / "mykit" / "tech.py").write_text(
            textwrap.dedent("""\
                import gdsfactory as gf

                from mykit.layers import LAYER

                def _route_name() -> str:
                    return "mykit.routing.route_bundle"

                TECH = gf.Technology(
                    name="mykit.cband",
                    layers=LAYER,
                    routing_strategies={"route_bundle": _route_name()},
                )
            """)
        )
        assert main() == 0
        assert "dotted-string policy names" in capsys.readouterr().out

    def test_technology_in_band_directory_passes(self, pdk_root_v3: Path) -> None:
        """A multi-band kit declares its technology per band."""
        band = pdk_root_v3 / "mykit" / "cband"
        band.mkdir()
        (band / "__init__.py").write_text("")
        (band / "layers.py").write_text(
            (pdk_root_v3 / "mykit" / "layers.py").read_text()
        )
        (band / "tech.py").write_text(
            textwrap.dedent("""\
                import gdsfactory as gf

                from mykit.layers import LAYER

                TECH = gf.Technology(name="mykit.cband", layers=LAYER)
            """)
        )
        assert main() == 0


class TestGenerationDetection:
    """A v2 kit that happens to bind a name called TECH stays on the v2 path."""

    def test_v2_kit_with_tech_constants_object_keeps_v2_path(
        self, pdk_root: Path
    ) -> None:
        (pdk_root / "my_pdk" / "constants.py").write_text(
            textwrap.dedent("""\
                class Tech:
                    nm = 0.001

                TECH = Tech()
            """)
        )
        # The v2 Pdk() fixture is untouched, so the v2 shape must still pass.
        assert main() == 0
