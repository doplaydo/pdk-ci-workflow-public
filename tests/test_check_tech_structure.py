"""Tests for check_tech_structure hook."""

from __future__ import annotations

import textwrap
from pathlib import Path

from hooks.check_tech_structure import main


class TestCheckTechStructure:
    def test_valid_tech_passes(self, pdk_root: Path) -> None:
        assert main() == 0

    def test_missing_tech_py_fails(self, pdk_root: Path) -> None:
        (pdk_root / "my_pdk" / "tech.py").unlink()
        assert main() == 1

    def test_missing_layer_fails(self, pdk_root: Path) -> None:
        (pdk_root / "my_pdk" / "tech.py").write_text(
            textwrap.dedent("""\
                import gdsfactory as gf

                LAYER_STACK = gf.typings.LayerStack
                LAYER_VIEWS = gf.typings.LayerViews
                cross_sections = {}
            """)
        )
        assert main() == 1

    def test_missing_layer_stack_fails(self, pdk_root: Path) -> None:
        (pdk_root / "my_pdk" / "tech.py").write_text(
            textwrap.dedent("""\
                import gdsfactory as gf

                LAYER = gf.typings.Layer
                LAYER_VIEWS = gf.typings.LayerViews
                cross_sections = {}
            """)
        )
        assert main() == 1

    def test_missing_layer_views_fails(self, pdk_root: Path) -> None:
        (pdk_root / "my_pdk" / "tech.py").write_text(
            textwrap.dedent("""\
                import gdsfactory as gf

                LAYER = gf.typings.Layer
                LAYER_STACK = gf.typings.LayerStack
                cross_sections = {}
            """)
        )
        assert main() == 1

    def test_missing_cross_sections_fails(self, pdk_root: Path) -> None:
        (pdk_root / "my_pdk" / "tech.py").write_text(
            textwrap.dedent("""\
                import gdsfactory as gf

                LAYER = gf.typings.Layer
                LAYER_STACK = gf.typings.LayerStack
                LAYER_VIEWS = gf.typings.LayerViews
            """)
        )
        assert main() == 1

    def test_missing_routing_strategies_warns(self, pdk_root: Path) -> None:
        """routing_strategies is recommended, not required."""
        (pdk_root / "my_pdk" / "tech.py").write_text(
            textwrap.dedent("""\
                import gdsfactory as gf

                LAYER = gf.typings.Layer
                LAYER_STACK = gf.typings.LayerStack
                LAYER_VIEWS = gf.typings.LayerViews
                cross_sections = {}
            """)
        )
        assert main() == 0

    def test_syntax_error_in_tech_fails(self, pdk_root: Path) -> None:
        (pdk_root / "my_pdk" / "tech.py").write_text("def (:\n")
        assert main() == 1

    def test_imported_names_count(self, pdk_root: Path) -> None:
        """Names imported (not just assigned) should satisfy requirements."""
        (pdk_root / "my_pdk" / "tech.py").write_text(
            textwrap.dedent("""\
                from my_pdk.layers import LAYER
                from my_pdk.stacks import LAYER_STACK, LAYER_VIEWS
                cross_sections = {}
                routing_strategies = {}
            """)
        )
        assert main() == 0

    def test_layers_yaml_consistency_warns(self, pdk_root: Path) -> None:
        """Mismatch between layers.yaml and code should warn but not fail."""
        # Create a layers.yaml with layers not in the code
        (pdk_root / "my_pdk" / "layers.yaml").write_text(
            "WG: [1, 0]\nSLAB: [2, 0]\nEXTRA: [99, 0]\n"
        )
        # Create layers.py with LAYER class
        (pdk_root / "my_pdk" / "layers.py").write_text(
            textwrap.dedent("""\
                class LAYER:
                    WG = (1, 0)
                    SLAB = (2, 0)
            """)
        )
        # Should still pass (mismatches are warnings)
        assert main() == 0

    def test_no_package_dir_warns(
        self, tmp_path: Path, monkeypatch: "pytest.MonkeyPatch"
    ) -> None:
        monkeypatch.chdir(tmp_path)
        assert main() == 0


class TestCheckTechStructureV3:
    """The v3 generation: one TECH declaration, no v2 tech.py object names."""

    def test_valid_v3_kit_passes(self, pdk_root_v3: Path) -> None:
        assert main() == 0

    def test_v2_object_names_are_not_required(self, pdk_root_v3: Path) -> None:
        """LAYER_VIEWS, LAYER_STACK and cross_sections live outside tech.py."""
        assert main() == 0

    def test_missing_tech_declaration_fails(
        self, pdk_root_v3: Path, capsys: "pytest.CaptureFixture[str]"
    ) -> None:
        (pdk_root_v3 / "mykit" / "tech.py").write_text(
            textwrap.dedent("""\
                import gdsfactory as gf

                from mykit.layers import LAYER

                technology = gf.Technology(name="mykit.cband", layers=LAYER)
            """)
        )
        assert main() == 1
        assert "no module-level TECH = gf.Technology(...)" in capsys.readouterr().out

    def test_tech_bound_to_constants_object_fails(
        self, pdk_root_v3: Path, capsys: "pytest.CaptureFixture[str]"
    ) -> None:
        """The trap: the name TECH bound to a constants object, not a Technology."""
        (pdk_root_v3 / "mykit" / "tech.py").write_text(
            textwrap.dedent("""\
                import gdsfactory as gf

                from mykit.layers import LAYER


                class Constants:
                    nm = 0.001


                TECH = Constants()
                technology = gf.Technology(name="mykit.cband", layers=LAYER)
            """)
        )
        assert main() == 1
        out = capsys.readouterr().out
        assert "TECH is bound to Constants" in out
        assert "TECH must be a gf.Technology" in out

    def test_missing_tech_py_fails(self, pdk_root_v3: Path) -> None:
        (pdk_root_v3 / "mykit" / "tech.py").unlink()
        assert main() == 1

    def test_missing_layer_stack_only_warns(
        self, pdk_root_v3: Path, capsys: "pytest.CaptureFixture[str]"
    ) -> None:
        """The physical stack is optional: the 3D view and simulators use it."""
        (pdk_root_v3 / "mykit" / "layers.py").write_text(
            textwrap.dedent("""\
                from gdsfactory.technology import LayerMap

                LAYER = LayerMap(__name__, WG_COR=(37, 4))
            """)
        )
        assert main() == 0
        assert "recommended definition 'LAYER_STACK'" in capsys.readouterr().out

    def test_missing_layer_map_only_warns(
        self, pdk_root_v3: Path, capsys: "pytest.CaptureFixture[str]"
    ) -> None:
        """`layers=` is enforced by check-pdk-object; the name is convention."""
        (pdk_root_v3 / "mykit" / "layers.py").write_text("CONNECTIVITY = []\n")
        assert main() == 0
        assert "recommended definition 'LAYER'" in capsys.readouterr().out

    def test_layers_yaml_consistency_with_layer_map(
        self, pdk_root_v3: Path, capsys: "pytest.CaptureFixture[str]"
    ) -> None:
        """The yaml cross-check reads LayerMap(...) keyword names in v3."""
        (pdk_root_v3 / "mykit" / "layers.yaml").write_text(
            "WG_COR: [37, 4]\nWG_CLD: [37, 5]\nM1_DRW: [41, 0]\nEXTRA: [99, 0]\n"
        )
        assert main() == 0
        assert "only_in_yaml" not in capsys.readouterr().out


class TestTechBoundElsewhere:
    """The wrong-TECH trap is checked in every module, not only tech.py."""

    def test_tech_bound_in_another_module_is_reported(
        self, pdk_root_v3: Path, capsys: "pytest.CaptureFixture[str]"
    ) -> None:
        (pdk_root_v3 / "mykit" / "constants.py").write_text(
            textwrap.dedent("""\
                class Constants:
                    nm = 0.001


                TECH = Constants()
            """)
        )
        assert main() == 1
        out = capsys.readouterr().out
        assert "constants.py" in out
        assert "TECH is bound to Constants" in out
